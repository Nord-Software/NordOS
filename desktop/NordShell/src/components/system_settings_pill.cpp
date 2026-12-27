#include "components/system_settings_pill.h"
#include "components/bluetooth_presentation.h"
#include "components/network_presentation.h"

#include "ui/painter.h"
#include "ui/label.h"
#include "ui/rotary_knob.h"
#include "ui/switch.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <functional>
#include <string>
#include "ui/softglass_material.h"
#include "ui/theme.h"

namespace nord::shell {

namespace {

class SettingsIcon final : public ui::Icon
{
public:
    SettingsIcon(const char* name, std::function<void()> clicked)
        : ui::Icon(name, 24.0)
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

class BluetoothPanel final : public ui::View
{
public:
    BluetoothPanel()
    {
        title = addChild<ui::Label>("Bluetooth");
        title->setFontSize(16);
        title->setWeight(600);
        summary = addChild<ui::Label>("Checking…");
        summary->setFontSize(24);
        summary->setWeight(600);
        detail = addChild<ui::Label>("");
        for (auto* label : {title, summary, detail})
            label->setVerticallyCentered(true);
    }

    ui::SizeF sizeHint() const override { return {280, 126}; }

    ui::Label* summary;
    ui::Label* detail;

protected:
    void layout() override
    {
        title->setGeometry({16, 12, 248, 28});
        summary->setGeometry({16, 42, 248, 38});
        detail->setGeometry({16, 84, 248, 26});
    }

private:
    ui::Label* title;
};

class NetworkPanel final : public ui::View
{
public:
    NetworkPanel()
    {
        title = addChild<ui::Label>("Network");
        title->setFontSize(16);
        title->setWeight(600);
        summary = addChild<ui::Label>("Checking…");
        summary->setFontSize(24);
        summary->setWeight(600);

        wifi = addChild<ui::Label>("Wi-Fi");
        ethernet = addChild<ui::Label>("Ethernet");
        wifiState = addChild<ui::Label>("…");
        ethernetState = addChild<ui::Label>("…");
        for (auto* label : {title, summary, wifi, ethernet, wifiState, ethernetState})
            label->setVerticallyCentered(true);
        for (auto* label : {wifiState, ethernetState}) {
            label->setTextAlignment(ui::Label::TextAlignment::Right);
            label->setWeight(600);
        }
    }

    ui::SizeF sizeHint() const override { return {280, 164}; }

    ui::Label* summary;
    ui::Label* wifiState;
    ui::Label* ethernetState;

protected:
    void layout() override
    {
        title->setGeometry({16, 12, 248, 28});
        summary->setGeometry({16, 42, 248, 38});
        wifi->setGeometry({16, 88, 108, 28});
        wifiState->setGeometry({124, 88, 140, 28});
        ethernet->setGeometry({16, 120, 108, 28});
        ethernetState->setGeometry({124, 120, 140, 28});
    }

private:
    ui::Label* title;
    ui::Label* wifi;
    ui::Label* ethernet;
};

class BatteryPanel final : public ui::View
{
public:
    BatteryPanel()
    {
        title = addChild<ui::Label>("Battery");
        title->setFontSize(16);
        title->setWeight(600);

        amount = addChild<ui::Label>("Unavailable");
        amount->setFontSize(28);
        amount->setWeight(600);

        status = addChild<ui::Label>("Reading battery...");
        time = addChild<ui::Label>("");
        external = addChild<ui::Label>("");

        for (auto* label : {title, amount, status, time, external})
            label->setVerticallyCentered(true);
    }

    ui::SizeF sizeHint() const override
    {
        return {280, 180};
    }

protected:
    void layout() override
    {
        title->setGeometry({16, 12, 248, 28});
        amount->setGeometry({16, 42, 248, 44});
        status->setGeometry({16, 88, 248, 24});
        time->setGeometry({16, 114, 248, 24});
        external->setGeometry({16, 140, 248, 24});
    }

public:
    ui::Label* title;
    ui::Label* amount;
    ui::Label* status;
    ui::Label* time;
    ui::Label* external;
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

    for (int level = 0; level <= 10; ++level) {
        const auto name =
            "nord-settings-battery-" + std::to_string(level);

        const auto fill = level == 0 ? std::string{} :
            "<rect x='5' y='9' width='" +
            std::to_string(level * 1.2) +
            "' height='6' rx='1' fill='#000000'/>";

        ui::Icon::registerGlyph(
            name,
            std::string(
                "<svg xmlns='http://www.w3.org/2000/svg' "
                "width='24' height='24' viewBox='0 0 24 24'>"
                "<rect x='2' y='6' width='18' height='12' rx='3' "
                "fill='none' stroke='#000000' stroke-width='2'/>"
                "<rect x='21' y='9' width='2' height='6' rx='1' "
                "fill='#000000'/>")
            + fill + "</svg>");
    }

    ui::Icon::registerGlyph(
        "nord-network-wifi",
        R"svg(<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">
            <path d="M2 8Q12 -1 22 8M5.5 12Q12 6 18.5 12M9 16Q12 13 15 16"
                fill="none" stroke="#000" stroke-width="2.2" stroke-linecap="round"/>
            <circle cx="12" cy="19.5" r="1.5" fill="#000"/>
        </svg>)svg");
    ui::Icon::registerGlyph(
        "nord-network-idle",
        R"svg(<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">
            <path d="M3 3L21 21M2 8Q3 7 4.5 6M9 4Q16 3 22 8M5.5 12Q7 10.5 9 10M14 9.5Q17 10 18.5 12M9 16Q12 13 15 16"
                fill="none" stroke="#000" stroke-width="2" stroke-linecap="round"/>
            <circle cx="12" cy="19.5" r="1.5" fill="#000"/>
        </svg>)svg");
    ui::Icon::registerGlyph(
        "nord-network-wired",
        R"svg(<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">
            <path d="M4 4H20V15H16V19H8V15H4ZM8 4V9M12 4V9M16 4V9"
                fill="none" stroke="#000" stroke-width="2" stroke-linejoin="round"/>
        </svg>)svg");

    m_icons[0] = addChild<SettingsIcon>(
        "nord-network-idle", [this] { toggleNetworkPopup(); });
    m_icons[1] = addChild<SettingsIcon>(
        "nord-settings-bluetooth", [this] { toggleBluetoothPopup(); });
    m_icons[2] = addChild<SettingsIcon>(
        "audio-volume-high", [this] { toggleVolumePopup(); });
    m_icons[3] = addChild<SettingsIcon>(
        "nord-settings-battery", [this] { toggleBatteryPopup(); });
    for (auto* icon : m_icons) {
        icon->setRecessed(true);
        icon->setIllumination(0.0);
    }

    auto* bluetooth = m_bluetoothPopup.setContent<BluetoothPanel>();
    m_bluetoothSummary = bluetooth->summary;
    m_bluetoothDetail = bluetooth->detail;

    auto* network = m_networkPopup.setContent<NetworkPanel>();
    m_networkSummary = network->summary;
    m_wifiStatus = network->wifiState;
    m_ethernetStatus = network->ethernetState;

    auto* batteryPanel =
        m_batteryPopup.setContent<BatteryPanel>();

    m_batteryAmount = batteryPanel->amount;
    m_batteryStatus = batteryPanel->status;
    m_batteryTime = batteryPanel->time;
    m_externalPower = batteryPanel->external;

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

    updateBatteryPresentation();
    refreshBattery();
    refreshNetwork();
    refreshBluetooth();

    m_statusLoop = base::EventLoop::current();

    if (m_statusLoop && m_client) {
        m_statusRefreshTimer = m_statusLoop->startTimer(
            std::chrono::seconds(30), true,
            [this] {
                refreshBattery();
                refreshNetwork();
                refreshBluetooth();
            });
    }
}

SystemSettingsPill::~SystemSettingsPill()
{
    m_lifetime.reset();

    if (m_statusLoop && m_statusRefreshTimer)
        m_statusLoop->stopTimer(m_statusRefreshTimer);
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
        m_icons[i]->setGeometry({12.0 + cell * i, 0., cell, bounds.height});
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


bool SystemSettingsPill::togglePopup(ui::DropDownPopup& popup)
{
    if (popup.isOpen()) {
        popup.close();
        return false;
    }

    for (auto* other : {&m_networkPopup, &m_bluetoothPopup,
                        &m_volumePopup, &m_batteryPopup}) {
        if (other != &popup && other->isOpen())
            other->close();
    }
    popup.popupFor(this, 8.);
    return true;
}

void SystemSettingsPill::toggleBluetoothPopup()
{
    if (togglePopup(m_bluetoothPopup))
        refreshBluetooth();
}

void SystemSettingsPill::refreshBluetooth()
{
    if (m_bluetoothBusy)
        return;

    m_bluetoothBusy = m_client && m_client->readBluetoothState(
        [this, lifetime = std::weak_ptr<int>(m_lifetime)]
        (std::optional<SystemResponse> response) {
            if (lifetime.expired())
                return;
            m_bluetoothBusy = false;
            showBluetooth(response ? response->bluetoothState() : std::nullopt);
        });
    if (!m_bluetoothBusy)
        showBluetooth(std::nullopt);
}

void SystemSettingsPill::showBluetooth(std::optional<BluetoothState> state)
{
    const auto display = bluetoothPresentation(state);
    m_icons[1]->setIllumination(display.illuminated ? 1.0 : 0.0);
    m_icons[1]->setToolTip("Bluetooth · " + display.summary);
    m_bluetoothSummary->setText(display.summary);
    m_bluetoothDetail->setText(display.detail);
}

void SystemSettingsPill::toggleNetworkPopup()
{
    if (togglePopup(m_networkPopup))
        refreshNetwork();
}

void SystemSettingsPill::refreshNetwork()
{
    if (m_networkBusy)
        return;

    m_networkBusy = m_client && m_client->readNetworkState(
        [this, lifetime = std::weak_ptr<int>(m_lifetime)]
        (std::optional<SystemResponse> response) {
            if (lifetime.expired())
                return;
            m_networkBusy = false;
            showNetwork(response ? response->networkState() : std::nullopt);
        });
    if (!m_networkBusy)
        showNetwork(std::nullopt);
}

void SystemSettingsPill::showNetwork(std::optional<NetworkState> state)
{
    const auto display = networkPresentation(state);
    m_icons[0]->setIconName(display.icon);
    m_icons[0]->setToolTip(std::string("Network · ") + display.summary);
    m_networkSummary->setText(display.summary);
    m_wifiStatus->setText(display.wifi);
    m_ethernetStatus->setText(display.ethernet);
}

void SystemSettingsPill::toggleVolumePopup()
{
    if (togglePopup(m_volumePopup))
        refreshAudio();
}

void SystemSettingsPill::toggleBatteryPopup()
{
    if (togglePopup(m_batteryPopup))
        refreshBattery();
}

void SystemSettingsPill::refreshBattery()
{
    if (m_batteryBusy)
        return;

    if (!m_client) {
        m_batteryState.reset();
        updateBatteryPresentation();
        return;
    }

    m_batteryBusy = true;

    const bool accepted = m_client->readBatteryState(
        [this, lifetime = std::weak_ptr<int>(m_lifetime)]
        (std::optional<SystemResponse> response) {
            if (lifetime.expired())
                return;

            m_batteryBusy = false;
            m_batteryState = response
                ? response->batteryState()
                : std::nullopt;

            updateBatteryPresentation();
        });

    if (!accepted) {
        m_batteryBusy = false;
        m_batteryState.reset();
        updateBatteryPresentation();
    }
}

void SystemSettingsPill::updateBatteryPresentation()
{
    m_icons[3]->setIconName("nord-settings-battery");
    m_batteryAmount->setText("Unavailable");
    m_batteryStatus->setText("Battery information unavailable");
    m_batteryTime->setText("");
    m_externalPower->setText("");
    m_icons[3]->setToolTip("Battery information unavailable");

    if (!m_batteryState)
        return;

    const auto& state = *m_batteryState;

    if (state.externalPower.has_value()) {
        m_externalPower->setText(*state.externalPower
            ? "External power connected"
            : "External power disconnected");
    } else {
        m_externalPower->setText("External power unknown");
    }

    if (state.batteries.empty()) {
        m_batteryAmount->setText("No battery");
        m_batteryStatus->setText("No system battery detected");
        m_icons[3]->setToolTip("No system battery detected");
        return;
    }

    if (state.batteries.size() > 1) {
        const auto count = std::to_string(state.batteries.size());
        m_batteryAmount->setText(count + " batteries");
        m_batteryStatus->setText("Multiple system batteries");
        m_icons[3]->setToolTip(count + " system batteries");
        return;
    }

    const auto& battery = state.batteries.front();

    if (battery.percentage) {
        const auto percentage =
            std::to_string(*battery.percentage) + "%";

        m_batteryAmount->setText(percentage);
        m_icons[3]->setToolTip("Battery " + percentage);

        const int level = *battery.percentage == 0
            ? 0 : (*battery.percentage + 9) / 10;

        m_icons[3]->setIconName(
            "nord-settings-battery-" + std::to_string(level));
    }

    std::string status = "Status unknown";

    if (battery.status == "charging")
        status = "Charging";
    else if (battery.status == "discharging")
        status = "Discharging";
    else if (battery.status == "full")
        status = "Fully charged";
    else if (battery.status == "not_charging")
        status = "Not charging";

    m_batteryStatus->setText(status);

    if (battery.remainingSeconds
        && (battery.status == "charging"
            || battery.status == "discharging")) {

        const auto minutes = *battery.remainingSeconds / 60;
        const auto hours = minutes / 60;

        std::string duration;

        if (minutes == 0)
            duration = "Under 1 min";
        else if (hours > 0)
            duration = std::to_string(hours) + "h "
                + std::to_string(minutes % 60) + "m";
        else
            duration = std::to_string(minutes) + " min";

        m_batteryTime->setText(duration +
            (battery.status == "charging"
                ? " until full" : " remaining"));
    }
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
