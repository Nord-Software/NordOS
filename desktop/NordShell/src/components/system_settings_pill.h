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

    ~SystemSettingsPill() override;

    ui::SizeF sizeHint() const override;
    void layout() override;
    void paint(ui::Painter& painter) override;

private:
    bool togglePopup(ui::DropDownPopup& popup);
    void toggleBluetoothPopup();
    void refreshBluetooth();
    void showBluetooth(std::optional<BluetoothState> state);

    void toggleNetworkPopup();
    void refreshNetwork();
    void showNetwork(std::optional<NetworkState> state);

    void toggleBatteryPopup();
    void refreshBattery();
    void updateBatteryPresentation();

    void toggleVolumePopup();
    void refreshAudio();
    void submitAudio();
    void completeAudio(std::optional<AudioOutputState> state);
    void updateAudioPresentation();

    SystemClient* m_client = nullptr;
    std::array<ui::Icon*, 4> m_icons{};

    base::EventLoop* m_statusLoop = nullptr;
    int m_statusRefreshTimer = 0;

    ui::DropDownPopup m_bluetoothPopup;
    ui::Label* m_bluetoothSummary = nullptr;
    ui::Label* m_bluetoothDetail = nullptr;
    bool m_bluetoothBusy = false;

    ui::DropDownPopup m_networkPopup;
    ui::Label* m_networkSummary = nullptr;
    ui::Label* m_wifiStatus = nullptr;
    ui::Label* m_ethernetStatus = nullptr;
    bool m_networkBusy = false;

    ui::DropDownPopup m_batteryPopup;
    ui::Label* m_batteryAmount = nullptr;
    ui::Label* m_batteryStatus = nullptr;
    ui::Label* m_batteryTime = nullptr;
    ui::Label* m_externalPower = nullptr;

    std::optional<BatteryState> m_batteryState;
    bool m_batteryBusy = false;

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
