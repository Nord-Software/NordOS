#pragma once

#include "core/system_client.h"
#include "ui/drop_down_popup.h"
#include "ui/icon.h"
#include "ui/view.h"

#include <array>
#include <memory>
#include <optional>

namespace nord::ui {
class Label;
class RotaryKnob;
class Switch;
}

namespace nord::shell {

class SystemSettingsPill final : public ui::View
{
public:
    explicit SystemSettingsPill(SystemClient* client = nullptr);

    ui::SizeF sizeHint() const override;
    void layout() override;
    void paint(ui::Painter& painter) override;

private:
    void toggleVolumePopup();
    void refreshAudio();
    void submitAudio();
    void completeAudio(std::optional<AudioOutputState> state);
    void updateAudioPresentation();

    SystemClient* m_client = nullptr;
    std::array<ui::Icon*, 4> m_icons{};

    ui::DropDownPopup m_volumePopup;
    ui::RotaryKnob* m_knob = nullptr;
    ui::Switch* m_mute = nullptr;
    ui::Label* m_volumeLabel = nullptr;

    std::optional<AudioOutputState> m_audioState;
    std::optional<double> m_pendingVolume;
    std::optional<bool> m_pendingMute;

    bool m_audioBusy = false;
    bool m_refreshPending = false;

    std::shared_ptr<int> m_lifetime = std::make_shared<int>(0);
};

} // namespace nord::shell
