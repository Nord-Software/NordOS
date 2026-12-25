#include "components/system_settings_pill.h"

#include "ui/painter.h"
#include "ui/softglass_material.h"
#include "ui/theme.h"

namespace nord::shell {

SystemSettingsPill::SystemSettingsPill()
{
    ui::Icon::registerGlyph(
        "nord-settings-bluetooth",
        R"svg(<svg xmlns="http://www.w3.org/2000/svg"
            width="24" height="24" viewBox="0 0 24 24">
            <path d="M12 3V21L18 15L6 7M12 3L18 9L6 17"
                fill="none" stroke="#000000" stroke-width="2"
                stroke-linecap="round" stroke-linejoin="round"/>
        </svg>)svg");

    ui::Icon::registerGlyph(
        "nord-settings-battery",
        R"svg(<svg xmlns="http://www.w3.org/2000/svg"
            width="24" height="24" viewBox="0 0 24 24">
            <rect x="2" y="6" width="18" height="12" rx="3"
                fill="none" stroke="#000000" stroke-width="2"/>
            <rect x="21" y="9" width="2" height="6" rx="1"
                fill="#000000"/>
        </svg>)svg");

    constexpr std::array<const char*, 4> names{
        "network-wireless-connected-100",
        "nord-settings-bluetooth",
        "audio-volume-high",
        "nord-settings-battery"
    };

    for (std::size_t i = 0; i < names.size(); ++i) {
        m_icons[i] = addChild<ui::Icon>(names[i], 24.0);
        m_icons[i]->setRecessed(true);
        m_icons[i]->setIllumination(0.0);
    }
}

ui::SizeF SystemSettingsPill::sizeHint() const
{
    return {240.0, 56.0};
}

void SystemSettingsPill::layout()
{
    const auto bounds = localRect();
    const double cell = (bounds.width - 24.0) / m_icons.size();

    for (std::size_t i = 0; i < m_icons.size(); ++i) {
        m_icons[i]->setGeometry({
            12.0 + cell * i + (cell - 24.0) / 2.0,
            (bounds.height - 24.0) / 2.0,
            24.0,
            24.0
        });
    }
}

void SystemSettingsPill::paint(ui::Painter& painter)
{
    ui::paintSoftGlassMaterial(
        painter,
        localRect(),
        localRect().height / 2.0,
        ui::SoftGlassMaterial::Resin,
        ui::Theme::current()
    );
}

}
