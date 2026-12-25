#pragma once

#include "ui/icon.h"
#include "ui/view.h"

#include <array>

namespace nord::shell {

class SystemSettingsPill final : public ui::View {
public:
    SystemSettingsPill();

    ui::SizeF sizeHint() const override;
    void layout() override;
    void paint(ui::Painter& painter) override;

private:
    std::array<ui::Icon*, 4> m_icons{};
};

}
