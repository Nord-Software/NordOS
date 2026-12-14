#include "components/dock.h"
#include "components/dock_item.h"
#include "components/application_grid.h"

#include "ui/application.h"
#include "ui/button.h"
#include "ui/layout.h"

namespace nord::shell {

namespace {
// The User API ID selects a registration. Only the Wayland ID groups windows.
constexpr char writeId[] = "nord-write";
constexpr char writeWindowId[] = "org.nordos.write";
} // namespace

DockView::DockView(ui::TrustedConnection& trusted)
{
    using namespace ui;

    setClipsChildren(true);

    m_rail = addChild<Column>();

    m_rail->setMargins(Margins::all(10));
    m_rail->setSpacing(5);

    auto addItem = [&](const char* name,
                       DockGlyph glyph,
                       Color accent,
                       DockState state) {
        auto* item = m_rail->addChild<DockItem>(
            name, glyph, accent, state);

        item->setLayoutHints({
            .alignment = Alignment::Center,
            .margins = {}
        });

        return item;
    };

    auto addPreview = [&](const char* name, DockGlyph glyph, Color accent) {
        auto* item = addItem(name, glyph, accent, DockState::Closed);
        item->onClicked = [item] {
            switch (item->state()) {
            case DockState::Closed:
                item->setState(DockState::Running);
                break;
            case DockState::Running:
            case DockState::Minimized:
                item->setState(DockState::Focused);
                break;
            case DockState::Focused:
                item->setState(DockState::Closed);
                break;
            }
        };
    };

    m_launcher = addItem(
        "Dashboard",
        DockGlyph::Mountain,
        Color::rgb(0x77B8DB),
        DockState::Closed);

    m_launcher->setToolTip("Show Dashboard");

    m_launcher->onClicked = [this] {
        setExpanded(!m_expanded);
    };

    addPreview(
        "Nord Browser",
        DockGlyph::Browser,
        Color::rgb(0x4CCAB6));

    m_write = addItem(
        "Nord Write",
        DockGlyph::Write,
        Color::rgb(0xD4AC79),
        DockState::Closed);
    m_write->onClicked = [this] { activateApplication(writeId, true); };

    addPreview(
        "Toolkit Gallery",
        DockGlyph::Gallery,
        Color::rgb(0x79AEED));

    m_rail->addStretch();

    addPreview(
        "Nord Spaces",
        DockGlyph::Spaces,
        Color::rgb(0xA9A1E0));

    auto* close =
        m_rail->addChild<Button>("Close");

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
    m_writeWindows = trusted.watchDockApplication(writeWindowId, [this](DockApplication::State state) {
        m_writeState = state;
        updateWritePin();
    });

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

void DockView::updateWritePin()
{
    using State = DockApplication::State;
    switch (m_writeState) {
    case State::Focused:
        m_write->setApplicationState(DockState::Focused, "Focused. Click to minimize");
        break;
    case State::Minimized:
        m_write->setApplicationState(DockState::Minimized, "Minimized. Click to restore");
        break;
    case State::Running:
        m_write->setApplicationState(DockState::Running, "Running. Click to focus");
        break;
    case State::Closed:
        if (m_catalog.hasSession(writeId))
            m_write->setApplicationState(DockState::Running, m_writeWindows ? "Starting" : "Running");
        else if (m_catalog.available(writeId))
            m_write->setApplicationState(DockState::Closed, "Click to open");
        else if (m_catalog.state() == ApplicationCatalog::State::Loading)
            m_write->setApplicationState(DockState::Closed, "Checking availability", false);
        else
            m_write->setApplicationState(DockState::Closed, "Unavailable for this account", false);
        break;
    }
}

void DockView::activateApplication(const std::string& id, bool fromPin)
{
    using State = DockApplication::State;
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
        if (id == writeId && m_writeWindows)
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
