#include "ui/softglass_material.h"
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
// Registered applications use trusted execution identities.
constexpr char writeId[] = "nord-write";
constexpr char writeWindowId[] = "org.nordos.write";
const DockKey writeKey = DockKey::forRegistration(writeId);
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

DockView::DockView(
    ui::TrustedConnection& trusted,
    ui::Window& window,
    SystemClient* systemClient)
    : m_catalog(systemClient
        ? ApplicationCatalog(*systemClient)
        : ApplicationCatalog()),
      m_pins(systemClient)
{
    using namespace ui;

    m_window = &window;
    m_systemClient = systemClient;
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
    m_write->onContextRequested = [this](PointF position) {
        showApplicationMenu(writeId, position, *m_window);
    };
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
    m_grid->onApplicationContextRequested =
        [this, &window](const std::string& id, PointF position) {
            showApplicationMenu(id, position, window);
        };

    m_tasks = trusted.watchIdentifiedDockTasks(
        window,
        [this](uint32_t token,
               const std::string& appId,
               const std::string& registrationId,
               DockApplication::State state) {
            taskChanged(token, appId, registrationId, state);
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
        synchronizePins();
    };
    m_catalog.onExited = [this](const std::string& id, bool success) {
        if (!success)
            m_grid->reportLaunchError("Application " + id + " exited with an error.");
        updatePinnedApplications();
        updateWritePin();
    };
    m_pins.onChanged = [this] {
        synchronizePins();
    };

    m_pins.onError = [this] {
        m_grid->reportLaunchError(
            "Could not access Dock preferences through the User API.");
    };

    synchronizePins();

    if (!m_pins.refresh())
        m_pins.onError();

    m_catalog.open();
}

void DockView::showApplicationMenu(
    const std::string& id,
    ui::PointF position,
    ui::Window& window)
{
    m_applicationMenu.close();
    m_applicationMenu.clear();

    if (!m_pins.ready()) {
        m_grid->showMessage(
            "Dock preferences are unavailable or being updated.");
        return;
    }

    const bool pinned = m_pins.contains(id);

    m_applicationMenu.addItem(
        pinned ? "Remove from Dock" : "Add to Dock",
        [this, id, pinned] {
            const bool saved = pinned
                ? m_pins.remove(id)
                : m_pins.add(id);

            if (!saved) {
                m_grid->reportLaunchError(
                    "Could not save Dock preferences.");
                return;
            }

            synchronizePins();
        });

    m_applicationMenu.popup(&window, position);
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
        // Unverified Wayland IDs must never initiate application launches.
        if (controlGroup(key, true, cycle))
            return;
        if (key == galleryKey && m_gallery) {
            setExpanded(false);
            if (send(m_galleryRequest, "G", 1, MSG_DONTWAIT | MSG_NOSIGNAL) != 1)
                m_gallery->setApplicationState(DockState::Closed, "Toolkit Gallery unavailable");
            return;
        }
        if (key.registered)
            activateApplication(key.appId, true);
    };

    if (key.registered) {
        item->onContextRequested = [this, key](ui::PointF position) {
            showApplicationMenu(key.appId, position, *m_window);
        };
    }

    return item;
}

void DockView::taskChanged(
    uint32_t token,
    const std::string& appId,
    const std::string& registrationId,
    DockApplication::State state)
{
    const DockKey key = DockKey::forIdentifiedTask(
        appId, registrationId, token);

    if (state == DockApplication::State::Closed
        && !m_groups.contains(key))
        return;

    auto& group = m_groups[key];

    if (!group.item) {
        if (key == writeKey) {
            group.item = m_write;
        } else if (key == galleryKey && m_gallery) {
            group.item = m_gallery;
        } else if (key.registered) {
            auto it = m_pinnedItems.find(key.appId);
            if (it == m_pinnedItems.end()) {
                auto* item = addTaskItem(key);
                it = m_pinnedItems.emplace(key.appId, item).first;
            }
            group.item = it->second;
        } else {
            group.item = addTaskItem(key);
        }
    }

    group.windows.change(token, state);
    const auto& tasks = group.windows.tasks();

    if (tasks.empty()) {
        auto* item = group.item;
        m_groups.erase(key);

        if (item == m_gallery) {
            item->setWindowCount(0);
            item->setApplicationState(
                DockState::Closed, "Open Toolkit Gallery");
        } else if (!key.registered && item != m_write) {
            m_taskList->takeChild(item);
        }

        synchronizePins();
        return;
    }

    group.item->setVisible(true);
    showTaskState(
        *group.item,
        group.windows.selected().state,
        tasks.size());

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
    const bool running = m_groups.contains(writeKey)
        || m_writeState != State::Closed
        || m_catalog.hasSession(writeId);

    const bool pinned = m_pins.contains(writeId);
    const bool available = m_catalog.available(writeId);

    m_write->setVisible(
        running || (pinned && (!m_gallery || available)));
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

void DockView::synchronizePins()
{
    for (auto it = m_pinnedItems.begin(); it != m_pinnedItems.end();) {
        const auto key = DockKey::forRegistration(it->first);

        if (!m_pins.contains(it->first)
            && !m_groups.contains(key)) {
            auto* item = it->second;
            it = m_pinnedItems.erase(it);
            m_taskList->takeChild(item);
        } else {
            ++it;
        }
    }

    for (const auto& id : m_pins.entries()) {
        if (id == writeId || m_pinnedItems.contains(id))
            continue;

        auto* item = addTaskItem(DockKey::forRegistration(id));
        m_pinnedItems.emplace(id, item);
    }

    updatePinnedApplications();
    updateWritePin();
    m_taskList->requestLayout();
}

void DockView::updatePinnedApplications()
{
    for (const auto& [id, item] : m_pinnedItems) {
        for (const auto& app : m_catalog.entries()) {
            if (app.id == id) {
                item->setApplicationName(app.name);
                item->setApplicationIcon(app.icon);
                break;
            }
        }

        const auto group = m_groups.find(
            DockKey::forRegistration(id));

        if (group != m_groups.end()) {
            showTaskState(
                *item,
                group->second.windows.selected().state,
                group->second.windows.tasks().size());
            continue;
        }

        item->setWindowCount(0);

        if (m_catalog.hasSession(id)) {
            item->setApplicationState(
                DockState::Running, "Open or starting");
        } else if (m_catalog.available(id)) {
            item->setApplicationState(
                DockState::Closed, "Click to open");
        } else if (m_catalog.state() == ApplicationCatalog::State::Loading) {
            item->setApplicationState(
                DockState::Closed, "Checking availability", false);
        } else {
            item->setApplicationState(
                DockState::Closed, "Unavailable for this account", false);
        }
    }
}

void DockView::activateApplication(const std::string& id, bool fromPin)
{
    using State = DockApplication::State;
    if (controlGroup(DockKey::forRegistration(id), fromPin, false))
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
        updatePinnedApplications();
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
        m_grid->refreshDocuments(m_systemClient);

        if (!m_pins.ready())
            m_pins.refresh();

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

    ui::paintSoftGlassMaterial(
        painter,
        {0, 0, m_revealWidth, localRect().height},
        0.0,
        ui::SoftGlassMaterial::Resin,
        theme);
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
