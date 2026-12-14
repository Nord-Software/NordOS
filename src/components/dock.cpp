#include "components/dock.h"
#include "components/dock_item.h"
#include "components/application_grid.h"

#include "ui/application.h"
#include "ui/button.h"
#include "ui/layout.h"

namespace nord::shell {

DockView::DockView()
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

        // Retain the existing visual state preview.
        item->onClicked = [item] {
            switch (item->state()) {
            case DockState::Closed:
                item->setState(DockState::Running);
                break;
            case DockState::Running:
                item->setState(DockState::Focused);
                break;
            case DockState::Focused:
                item->setState(DockState::Closed);
                break;
            }
        };

        return item;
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

    addItem(
        "Nord Browser",
        DockGlyph::Browser,
        Color::rgb(0x4CCAB6),
        DockState::Closed);

    addItem(
        "Nord Write",
        DockGlyph::Write,
        Color::rgb(0xD4AC79),
        DockState::Running);

    addItem(
        "Toolkit Gallery",
        DockGlyph::Gallery,
        Color::rgb(0x79AEED),
        DockState::Focused);

    m_rail->addStretch();

    addItem(
        "Nord Spaces",
        DockGlyph::Spaces,
        Color::rgb(0xA9A1E0),
        DockState::Closed);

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

    m_grid->onSelected = [this] {
        setExpanded(false);
    };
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
    }
    m_grid->setDashboardOpen(expanded);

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
