#include "components/dock.h"
#include "components/dock_item.h"
#include "components/application_grid.h"

#include "ui/application.h"
#include "ui/button.h"
#include "ui/layout.h"
#include "ui/scroll_view.h"
#include "ui/window.h"

#include <cmath>
#include <cstdlib>
#include <charconv>
#include <sys/socket.h>

namespace nord::shell {

namespace {
// The User API ID selects a registration. Only the Wayland ID groups windows.
constexpr char writeId[] = "nord-write";
constexpr char writeWindowId[] = "org.nordos.write";
const DockKey writeKey{writeWindowId};
const DockKey galleryKey{"org.nordos.toolkit-gallery"};

class TaskList final : public ui::Column
{
public:
    std::function<void()> onPositioned;

private:
    void layout() override
    {
        Column::layout();
        if (onPositioned)
            onPositioned();
    }
};

void showTaskState(DockItem& item, DockGroup::State state, std::size_t count)
{
    using State = DockGroup::State;
    const std::string suffix = count > 1
        ? ". " + std::to_string(count) + " windows. Shift-click to cycle" : "";
    item.setWindowCount(count);
    switch (state) {
    case State::Focused:
        item.setApplicationState(DockState::Focused, "Focused. Click to minimize" + suffix);
        break;
    case State::Minimized:
        item.setApplicationState(DockState::Minimized, "Minimized. Click to restore" + suffix);
        break;
    case State::Running:
        item.setApplicationState(DockState::Running, "Running. Click to focus" + suffix);
        break;
    case State::Closed:
        break;
    }
}
} // namespace

DockView::DockView(ui::TrustedConnection& trusted, ui::Window& window)
{
    using namespace ui;

    setClipsChildren(true);
    m_rail = addChild<Column>();
    m_rail->setMargins(Margins::all(10));
    m_rail->setSpacing(5);

    m_launcher = m_rail->addChild<DockItem>(
        "Dashboard", DockGlyph::Mountain, Color::rgb(0x77B8DB));
    m_launcher->setLayoutHints({.alignment = Alignment::Center, .margins = {}});
    m_launcher->setToolTip("Show Dashboard");
    m_launcher->onClicked = [this](bool) { setExpanded(!m_expanded); };

    auto* scroll = m_rail->addChild<ScrollView>();
    scroll->setLayoutHints({.fillWidth = true, .fillHeight = true, .margins = {}});
    scroll->setElastic(false);
    auto* list = scroll->setContent<TaskList>();
    list->setSpacing(5);
    list->onPositioned = [this] { updateTargets(); };
    scroll->onScrolled = [this] { updateTargets(); };
    m_taskList = list;
    m_write = addTaskItem(writeKey);
    // The disposable ISO supplies an endpoint for its built-in system gallery.
    // No application ID or executable path is sent over it.
    if (const char *value = std::getenv("NORD_LIVE_GALLERY_FD")) {
        const std::string_view number(value);
        auto [end, error] = std::from_chars(number.begin(), number.end(), m_galleryRequest);
        if (error == std::errc() && end == number.end() && m_galleryRequest >= 3) {
            m_gallery = addTaskItem(galleryKey);
            m_gallery->setApplicationState(DockState::Closed, "Open Toolkit Gallery");
        }
    }

    auto* close =
        m_rail->addChild<Button>("Close");

    if (m_gallery) {
        close->setText("Exit");
        close->setToolTip("Shut down this live session");
    }
    close->setLayoutHints({
        .fillWidth = true,
        .margins = {}
    });

    close->onClicked = [] {
        Application::instance()->quit();
    };

    // The grid lives inside the same retained view tree.

    m_gridClip = addChild<View>();
    m_gridClip->setClipsChildren(true);

    m_grid = m_gridClip->addChild<ApplicationGrid>();
    m_grid->setVisible(false);

    m_grid->onApplicationActivated = [this](const std::string& id) {
        activateApplication(id, false);
    };
    m_tasks = trusted.watchDockTasks(window, [this](uint32_t token, const std::string& appId,
                                                   DockApplication::State state) {
        taskChanged(token, appId, state);
    });
    if (!m_tasks) {
        // A version 4 compositor can still track the default pin.
        m_writeWindows = trusted.watchDockApplication(writeWindowId, [this](DockApplication::State state) {
            m_writeState = state;
            updateWritePin();
        });
    }

    // Both entry points use the same registration and in-flight request.
    // Keep following catalog revisions even when the grid is collapsed.
    m_catalog.onChanged = [this] {
        if (m_expanded)
            m_grid->updateApplications(m_catalog);
        updateWritePin();
    };
    m_catalog.onExited = [this](const std::string& id, bool success) {
        if (!success)
            m_grid->reportLaunchError("Application " + id + " exited with an error.");
        if (id == writeId)
            updateWritePin();
    };
    m_catalog.open();
}

DockItem* DockView::addTaskItem(const DockKey& key)
{
    const bool write = key == writeKey;
    const bool gallery = key.appId == "org.nordos.toolkit-gallery";
    std::string label = key.appId;
    if (label.empty() || label.size() > 128
        || label.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
            != std::string::npos)
        label = "Application window";
    for (const auto& app : m_catalog.entries())
        if (app.id == key.appId)
            label = app.name;
    auto* item = m_taskList->addChild<DockItem>(
        write ? "Nord Write" : gallery ? "Toolkit Gallery" : label,
        write ? DockGlyph::Write : gallery ? DockGlyph::Gallery : DockGlyph::Window,
        ui::Color::rgb(write ? 0xD4AC79 : gallery ? 0x79AEED : 0x4CCAB6));
    item->setLayoutHints({.alignment = ui::Alignment::Center, .margins = {}});
    item->onClicked = [this, key](bool cycle) {
        // Only the default pin can initiate a launch. A window ID is a hint.
        if (controlGroup(key, true, cycle))
            return;
        if (key == galleryKey && m_gallery) {
            setExpanded(false);
            if (send(m_galleryRequest, "G", 1, MSG_DONTWAIT | MSG_NOSIGNAL) != 1)
                m_gallery->setApplicationState(DockState::Closed, "Toolkit Gallery unavailable");
            return;
        }
        if (key == writeKey)
            activateApplication(writeId, true);
    };
    return item;
}

void DockView::taskChanged(uint32_t token, const std::string& appId, DockApplication::State state)
{
    const DockKey key = DockKey::forTask(appId, token);
    if (state == DockApplication::State::Closed && !m_groups.contains(key))
        return;
    auto& group = m_groups[key];
    if (!group.item)
        group.item = key == writeKey ? m_write
                : key == galleryKey && m_gallery ? m_gallery : addTaskItem(key);
    group.windows.change(token, state);
    const auto& tasks = group.windows.tasks();
    if (tasks.empty()) {
        if (group.item == m_gallery) {
            m_gallery->setWindowCount(0);
            m_gallery->setApplicationState(DockState::Closed, "Open Toolkit Gallery");
        } else if (group.item != m_write)
            m_taskList->takeChild(group.item);
        m_groups.erase(key);
        if (key == writeKey)
            updateWritePin();
        return;
    }
    showTaskState(*group.item, group.windows.selected().state, tasks.size());
    // New windows can join a group whose icon is already laid out.
    m_taskList->requestLayout();
}

void DockView::updateTargets()
{
    if (!m_tasks)
        return;
    for (const auto& [key, group] : m_groups) {
        const auto size = group.item->localRect();
        // The scroll view can move before the new item has its first layout.
        // TaskList::layout sends the measured bounds after positioning it.
        if (size.width <= 8. || size.height <= 8.)
            continue;
        const auto origin = group.item->mapToWindow({4., 4.});
        const int y = std::clamp<int>(std::lround(origin.y), 0,
            std::max(0, int(localRect().height - size.height)));
        for (const auto& task : group.windows.tasks())
            m_tasks->setTarget(task.token, std::lround(origin.x), y,
                               std::lround(size.width - 8), std::lround(size.height - 8));
    }
}

bool DockView::controlGroup(const DockKey& key, bool toggle, bool cycle)
{
    const auto it = m_groups.find(key);
    if (!m_tasks || it == m_groups.end())
        return false;
    const auto task = it->second.windows.selected(cycle);
    if (toggle && !cycle && task.state == DockApplication::State::Focused)
        m_tasks->minimize(task.token);
    else
        m_tasks->activate(task.token);
    setExpanded(false);
    return true;
}

void DockView::updateWritePin()
{
    using State = DockApplication::State;
    if (m_gallery)
        m_write->setVisible(m_groups.contains(writeKey) || m_catalog.available(writeId));
    if (m_groups.contains(writeKey))
        return;
    if (m_writeState != State::Closed) {
        showTaskState(*m_write, m_writeState, 1);
        return;
    }
    m_write->setWindowCount(0);
    if (m_catalog.hasSession(writeId))
        m_write->setApplicationState(DockState::Running, m_tasks || m_writeWindows ? "Starting" : "Running");
    else if (m_catalog.available(writeId))
        m_write->setApplicationState(DockState::Closed, "Click to open");
    else if (m_catalog.state() == ApplicationCatalog::State::Loading)
        m_write->setApplicationState(DockState::Closed, "Checking availability", false);
    else
        m_write->setApplicationState(DockState::Closed, "Unavailable for this account", false);
}

void DockView::activateApplication(const std::string& id, bool fromPin)
{
    using State = DockApplication::State;
    if (id == writeId && controlGroup(writeKey, fromPin, false))
        return;
    if (id == writeId && m_writeWindows && m_writeState != State::Closed) {
        if (fromPin && m_writeState == State::Focused)
            m_writeWindows->minimize();
        else
            m_writeWindows->activate();
        setExpanded(false);
        return;
    }

    using Launch = ApplicationCatalog::Launch;
    switch (m_catalog.launch(id)) {
    case Launch::Started:
        updateWritePin();
        setExpanded(false);
        break;
    case Launch::Active:
        if (id == writeId && (m_tasks || m_writeWindows))
            setExpanded(false);
        else
            m_grid->showMessage("This application is already open or starting.");
        break;
    case Launch::Unavailable:
        m_grid->reportLaunchError("This application is unavailable.");
        break;
    case Launch::Failed:
        m_grid->reportLaunchError("Could not start the User API.");
        break;
    }
}

void DockView::setExpanded(bool expanded)
{
    if (m_expanded == expanded)
        return;

    m_expanded = expanded;

    m_launcher->setState(
        expanded
            ? DockState::Focused
            : DockState::Closed);

    m_launcher->setToolTip(
        expanded
            ? "Hide Dashboard"
            : "Show Dashboard");

    if (expanded) {
        m_grid->setVisible(true);
        m_grid->resetSearch();
        m_catalog.refresh();
    }

    requestLayout();
    requestPaint();

    if (onExpansionChanged)
        onExpansionChanged(expanded);

    if (expanded)
        m_grid->focusSearch();
}

void DockView::setGridExtent(double width)
{
    width = std::max(0.0, width);

    if (m_gridExtent == width)
        return;

    m_gridExtent = width;
    requestLayout();
}

void DockView::setRevealWidth(double width)
{
    if (m_revealWidth == width)
        return;

    m_revealWidth = width;

    requestLayout();
    requestPaint();
}

void DockView::finishCollapse()
{
    if (m_expanded)
        return;

    m_grid->setVisible(false);
    m_grid->resetSearch();

    requestLayout();
    requestPaint();
}

void DockView::paint(ui::Painter& painter)
{
    const auto& theme = ui::Theme::current();

    painter.fillRect(
        {0, 0, m_revealWidth, localRect().height},
        theme.background.withAlpha(
            theme.reduceTransparency ? 1.0 : 0.65));
}

void DockView::layout()
{
    const auto bounds = localRect();

    const double railWidth =
        std::min(96.0, bounds.width);

    m_rail->setGeometry({
        0, 0, railWidth, bounds.height
    });

    m_gridClip->setGeometry({
        railWidth, 0,
        std::max(0.0, m_revealWidth - railWidth),
        bounds.height
    });

    m_grid->setGeometry({
        0, 0,
        m_gridExtent,
        bounds.height
    });
}

}
