#include "components/dock.h"
#include "components/dock_item.h"

#include "ui/application.h"
#include "ui/button.h"
#include "ui/layout.h"

namespace nord::shell {

decltype(createDockPreview()) createDockPreview()
{
    using namespace ui;

    auto column = std::make_unique<Column>();

    column->setMargins(Margins::all(10));
    column->setSpacing(5);

    auto addItem = [&](const char* name,
                       DockGlyph glyph,
                       Color accent,
                       DockState state) {
        auto* item = column->addChild<DockItem>(
            name, glyph, accent, state);

        item->setLayoutHints({
            .alignment = Alignment::Center
        });

        // Development preview only:
        // cycle material states independently.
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

    addItem(
        "Nord Launcher",
        DockGlyph::Mountain,
        Color::rgb(0x77B8DB),
        DockState::Closed);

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

    column->addStretch();

    addItem(
        "Nord Spaces",
        DockGlyph::Spaces,
        Color::rgb(0xA9A1E0),
        DockState::Closed);

    auto* close = column->addChild<Button>("Close");

    close->setLayoutHints({
        .fillWidth = true
    });

    close->onClicked = [] {
        Application::instance()->quit();
    };

    return column;
}

} // namespace nord::shell
