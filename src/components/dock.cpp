#include "components/dock.h"

#include "ui/application.h"
#include "ui/button.h"
#include "ui/label.h"
#include "ui/layout.h"

namespace nord::shell {

std::unique_ptr<ui::View> createDockPreview()
{
    auto dock = std::make_unique<ui::Column>();

    dock->setMargins({12, 12, 12, 12});
    dock->setSpacing(10);

    auto* title = dock->addChild<ui::Label>("Nord Shell");
    title->setWeight(600);
    title->setTextAlignment(
        ui::Label::TextAlignment::Center);

    dock->addStretch();

    auto* close = dock->addChild<ui::Button>("Close preview");

    close->setLayoutHints({
        .fillWidth = true
    });

    close->onClicked = [] {
        ui::Application::instance()->quit();
    };

    return dock;
}

}
