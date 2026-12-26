#include "components/system_settings_pill.h"

#include "ui/painter.h"
#include "ui/label.h"
#include "ui/rotary_knob.h"
#include "ui/switch.h"

#include <algorithm>
#include <cmath>
#include <functional>
#include <string>
#include "ui/softglass_material.h"
#include "ui/theme.h"

namespace nord::shell {

namespace {

class VolumeIcon final : public ui::Icon
{
public:
    explicit VolumeIcon(std::function<void()> clicked)
        : ui::Icon("audio-volume-high", 24.0)
        , m_clicked(std::move(clicked))
    {}

    bool acceptsPointer() const override { return true; }

protected:
    void pointerPress(const ui::PointerEvent& event) override
    {
        m_pressed = event.button == ui::MouseButton::Left;
    }

    void pointerRelease(const ui::PointerEvent& event) override
    {
        const bool activate = m_pressed
            && localRect().contains(event.position);

        m_pressed = false;

        if (activate && m_clicked)
            m_clicked();
    }

private:
    std::function<void()> m_clicked;
    bool m_pressed = false;
};

class VolumePanel final : public ui::View
{
public:
    VolumePanel()
    {
        title = addChild<ui::Label>("Sound");
        title->setFontSize(16);
        title->setWeight(600);
        title->setVerticallyCentered(true);

        amount = addChild<ui::Label>("Unavailable");
        amount->setTextAlignment(ui::Label::TextAlignment::Right);
        amount->setVerticallyCentered(true);

        knob = addChild<ui::RotaryKnob>();
        mute = addChild<ui::Switch>("Mute");
    }

    ui::SizeF sizeHint() const override
    {
        return {240, 184};
    }

protected:
    void layout() override
    {
        title->setGeometry({16, 12, 108, 28});
        amount->setGeometry({124, 12, 100, 28});
        knob->setGeometry({70, 42, 100, 100});
        mute->setGeometry({16, 146, 208, 30});
    }

public:
    ui::Label* title;
    ui::Label* amount;
    ui::RotaryKnob* knob;
    ui::Switch* mute;
};

std::string volumeText(double volume)
{
    if (volume > 1.)
        return "100%+";

    return std::to_string(std::lround(volume * 100.)) + "%";
}

} // namespace

SystemSettingsPill::SystemSettingsPill(SystemClient* client)
    : m_client(client)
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
        if (i == 2) {
            m_icons[i] = addChild<VolumeIcon>(
                [this] { toggleVolumePopup(); });
        } else {
            m_icons[i] = addChild<ui::Icon>(names[i], 24.0);
        }
        m_icons[i]->setRecessed(true);
        m_icons[i]->setIllumination(0.0);
    }

    auto* panel = m_volumePopup.setContent<VolumePanel>();

    m_knob = panel->knob;
    m_mute = panel->mute;
    m_volumeLabel = panel->amount;

    m_knob->onMoved = [this](double value) {
        if (!m_audioState || !m_knob->isEnabled())
            return;

        m_pendingVolume = value;
        m_volumeLabel->setText(volumeText(value) + "...");
        submitAudio();
    };

    m_mute->onToggled = [this](bool muted) {
        if (!m_audioState)
            return;

        m_pendingMute = muted;
        m_knob->setEnabled(!muted);
        m_volumeLabel->setText(
            muted ? "Muted" : volumeText(m_knob->value()));
        submitAudio();
    };

    updateAudioPresentation();
    refreshAudio();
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
        if (i == 2) {
            m_icons[i]->setGeometry({
                12.0 + cell * i, 0., cell, bounds.height
            });
            continue;
        }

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


void SystemSettingsPill::toggleVolumePopup()
{
    if (m_volumePopup.isOpen()) {
        m_volumePopup.close();
        return;
    }

    m_volumePopup.popupFor(this, 8.);
    refreshAudio();
}

void SystemSettingsPill::refreshAudio()
{
    m_refreshPending = true;
    submitAudio();
}

void SystemSettingsPill::submitAudio()
{
    if (m_audioBusy)
        return;

    if (!m_client) {
        completeAudio(std::nullopt);
        return;
    }

    auto callback = [
        this, lifetime = std::weak_ptr<int>(m_lifetime)
    ](std::optional<AudioOutputState> state) {
        if (!lifetime.expired())
            completeAudio(state);
    };

    bool accepted = false;
    m_audioBusy = true;

    if (m_pendingMute) {
        const bool muted = *m_pendingMute;
        m_pendingMute.reset();
        accepted = m_client->setAudioMuted(muted, callback);
    } else if (m_pendingVolume) {
        const double volume = *m_pendingVolume;
        m_pendingVolume.reset();
        accepted = m_client->setAudioVolume(volume, callback);
    } else if (m_refreshPending) {
        m_refreshPending = false;
        accepted = m_client->readAudioOutput(callback);
    } else {
        m_audioBusy = false;
        return;
    }

    if (!accepted)
        completeAudio(std::nullopt);
}

void SystemSettingsPill::completeAudio(
    std::optional<AudioOutputState> state)
{
    m_audioBusy = false;
    m_audioState = state;

    if (!state) {
        m_pendingVolume.reset();
        m_pendingMute.reset();
        m_refreshPending = false;
    }

    updateAudioPresentation();

    if (state)
        submitAudio();
}

void SystemSettingsPill::updateAudioPresentation()
{
    const bool available = m_audioState.has_value();
    const bool muted = available
        && m_pendingMute.value_or(m_audioState->muted);

    m_knob->setEnabled(available && !muted);
    m_mute->setEnabled(available);

    if (!available) {
        m_volumeLabel->setText("Unavailable");
        m_icons[2]->setToolTip("Sound unavailable");
        m_icons[2]->setIconName("audio-volume-high");
        return;
    }

    const auto state = *m_audioState;

    m_knob->setValue(
        std::clamp(m_pendingVolume.value_or(state.volume), 0., 1.));

    m_mute->setChecked(muted);

    m_volumeLabel->setText(
        muted ? "Muted"
              : volumeText(m_pendingVolume.value_or(state.volume)));

    m_icons[2]->setIconName(
        state.muted || state.volume == 0.
            ? "audio-volume-zero"
            : "audio-volume-high");

    m_icons[2]->setToolTip(
        state.muted ? "Sound muted" : "Volume " + volumeText(state.volume));
}

} // namespace nord::shell
