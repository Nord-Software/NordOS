#include "components/bluetooth_presentation.h"
#include "components/network_presentation.h"
#include "core/system_request.h"
#include "core/system_response.h"

#include <cstdlib>
#include <iostream>

using namespace nord::shell;
using nord::base::json::Value;

void require(bool condition)
{
    if (!condition) {
        std::cerr << "System protocol assertion failed\n";
        std::exit(1);
    }
}

int main()
{
    {
        const auto packet = Value::parse(SystemRequest::readBluetoothState(8));
        require(packet && (*packet)["id"].toInt() == 8);
        const auto& body = (*packet)["request"];
        require(body.size() == 2 && body["version"].toInt() == 1);
        require(body["operation"].toString() == "bluetooth.state.read");

        auto decode = [](const char* json) {
            const auto value = Value::parse(json);
            require(value.has_value());
            return SystemResponse{8, true, *value, {}}.bluetoothState();
        };
        const auto missing = decode(R"({"adapters":null,"powered":null})");
        require(missing && !missing->adapters);
        require(bluetoothPresentation(missing).summary == "Unavailable");
        require(bluetoothPresentation(missing).detail
                != bluetoothPresentation(std::nullopt).detail);
        const auto empty = decode(R"({"adapters":0,"powered":null})");
        require(bluetoothPresentation(empty).summary == "No adapter");
        const auto unknown = decode(R"({"adapters":1,"powered":null})");
        require(bluetoothPresentation(unknown).summary == "Detected");
        const auto off = decode(R"({"adapters":1,"powered":false})");
        require(bluetoothPresentation(off).summary == "Off");
        require(!bluetoothPresentation(off).illuminated);
        const auto on = decode(R"({"adapters":2,"powered":true})");
        require(on && on->adapters == 2 && on->powered == true);
        require(bluetoothPresentation(on).summary == "On");
        require(bluetoothPresentation(on).illuminated);
        for (const auto* invalid : {
            R"({"adapters":1})",
            R"({"adapters":-1,"powered":null})",
            R"({"adapters":1.5,"powered":true})",
            R"({"adapters":65537,"powered":true})",
            R"({"adapters":true,"powered":true})",
            R"({"adapters":0,"powered":false})",
            R"({"adapters":null,"powered":true})",
            R"({"adapters":1,"powered":1})",
            R"({"adapters":1,"powered":true,"address":"extra"})"
        }) {
            require(!decode(invalid));
        }
    }

    {
        const auto network = Value::parse(SystemRequest::readNetworkState(7));
        require(network.has_value());
        require((*network)["id"].toInt() == 7);
        const auto& body = (*network)["request"];
        require(body.size() == 2 && body["version"].toInt() == 1);
        require(body["operation"].toString() == "network.state.read");

        auto decode = [](const char* json) {
            auto value = Value::parse(json);
            require(value.has_value());
            return SystemResponse{7, true, *value, {}}.networkState();
        };
        auto empty = decode(R"({"wifi":"absent","ethernet":"absent"})");
        require(empty && empty->wifi == NetworkLink::Absent);
        require(std::string_view(networkPresentation(empty).summary) == "No adapters");
        require(std::string_view(networkPresentation(std::nullopt).summary) == "Unavailable");
        auto wired = decode(R"({"wifi":"down","ethernet":"up"})");
        require(wired && wired->ethernet == NetworkLink::Up);
        require(std::string_view(networkPresentation(wired).summary) == "Ethernet linked");
        auto wifi = decode(R"({"wifi":"up","ethernet":"unknown"})");
        require(wifi && wifi->ethernet == NetworkLink::Unknown);
        require(std::string_view(networkPresentation(wifi).summary) == "Wi-Fi linked");
        auto waiting = decode(R"({"wifi":"dormant","ethernet":"down"})");
        require(waiting && waiting->wifi == NetworkLink::Dormant);
        require(std::string_view(networkPresentation(waiting).wifi) == "Waiting");
        for (const auto* invalid : {
            R"({"wifi":"up"})",
            R"({"wifi":"up","ethernet":false})",
            R"({"wifi":null,"ethernet":"absent"})",
            R"({"wifi":"online","ethernet":"up"})",
            R"({"wifi":"down","ethernet":"up","ssid":"extra"})",
            R"({"wifi":"up","other":"up"})",
            R"([])"
        })
            require(!decode(invalid));
    }

    auto discovery = Value::parse(SystemRequest::discover(1));

    require(discovery.has_value());
    require((*discovery)["id"].toInt() == 1);
    require((*discovery)["request"]["operation"].toString()
        == "applications.discover");

    auto launch = Value::parse(
        SystemRequest::launch(2, "org.nord.Write"));

    require(launch.has_value());
    require((*launch)["request"]["application"].toString()
        == "org.nord.Write");

    for (const auto* invalid : {
        "", "../write", "/usr/bin/write", "write --help"
    }) {
        bool rejected = false;

        try {
            SystemRequest::launch(3, invalid);
        } catch (const std::invalid_argument&) {
            rejected = true;
        }

        require(rejected);
    }

    auto readPins = Value::parse(
        SystemRequest::readDockPins(4));

    require(readPins.has_value());
    require((*readPins)["id"].toInt() == 4);
    require((*readPins)["request"]["operation"].toString()
        == "preferences.dock.read");

    auto writePins = Value::parse(
        SystemRequest::writeDockPins(
            5, {"nord-gallery", "nord-write"}));

    require(writePins.has_value());
    require((*writePins)["request"]["operation"].toString()
        == "preferences.dock.write");

    const auto& pins = (*writePins)["request"]["pins"];

    require(pins.isArray());
    require(pins.size() == 2);
    require(pins.toArray()[0].toString() == "nord-gallery");
    require(pins.toArray()[1].toString() == "nord-write");

    auto emptyPins = Value::parse(
        SystemRequest::writeDockPins(6, {}));

    require(emptyPins.has_value());
    require((*emptyPins)["request"]["pins"].isArray());
    require((*emptyPins)["request"]["pins"].size() == 0);

    for (const auto& invalid :
        std::vector<std::vector<std::string>>{
            {"../invalid"},
            {"/bin/sh"},
            {"nord-write", "nord-write"},
            std::vector<std::string>(257, "nord-write")
        }) {
        bool rejected = false;

        try {
            SystemRequest::writeDockPins(7, invalid);
        } catch (const std::invalid_argument&) {
            rejected = true;
        }

        require(rejected);
    }

    auto volume = Value::parse(
        SystemRequest::setAudioVolume(8, 0.65));

    require(volume.has_value());
    require((*volume)["request"]["operation"].toString()
        == "audio.output.volume.set");
    require((*volume)["request"]["volume"].toDouble() == 0.65);

    auto mute = Value::parse(
        SystemRequest::setAudioMuted(9, true));

    require(mute.has_value());
    require((*mute)["request"]["muted"].toBool());

    auto audio = SystemResponse::decode(
        R"({"version":1,"id":8,"ok":true,"result":{"volume":0.65,"muted":true}})");

    require(audio.has_value());
    auto state = audio->audioOutputState();
    require(state.has_value());
    require(state->volume == 0.65 && state->muted);

    auto malformed = SystemResponse::decode(
        R"({"version":1,"id":8,"ok":true,"result":{"volume":true,"muted":false}})");

    require(malformed.has_value());
    require(!malformed->audioOutputState().has_value());

    auto batteryRequest = Value::parse(
        SystemRequest::readBatteryState(10));

    require(batteryRequest.has_value());
    require((*batteryRequest)["request"]["operation"].toString()
        == "battery.state.read");

    auto batteryResponse = SystemResponse::decode(
        R"({"version":1,"id":10,"ok":true,"result":{"external_power":true,"batteries":[{"id":"BAT1","percentage":96,"status":"not_charging","remaining_seconds":null}]}})");

    require(batteryResponse.has_value());

    auto battery = batteryResponse->batteryState();

    require(battery.has_value());
    require(battery->externalPower.value_or(false));
    require(battery->batteries.size() == 1);
    require(battery->batteries[0].percentage == 96);
    require(battery->batteries[0].status == "not_charging");
    require(!battery->batteries[0].remainingSeconds.has_value());

    auto desktop = SystemResponse::decode(
        R"({"version":1,"id":11,"ok":true,"result":{"external_power":null,"batteries":[]}})");

    require(desktop.has_value());
    require(desktop->batteryState().has_value());
    require(desktop->batteryState()->batteries.empty());
    require(!desktop->batteryState()->externalPower.has_value());

    auto discharging = SystemResponse::decode(
        R"({"version":1,"id":12,"ok":true,"result":{"external_power":false,"batteries":[{"id":"BAT0","percentage":50,"status":"discharging","remaining_seconds":7200}]}})");

    require(discharging.has_value());
    require(discharging->batteryState().has_value());
    require(discharging->batteryState()->externalPower == false);
    require(discharging->batteryState()->batteries[0]
        .remainingSeconds == 7200);

    for (const auto* invalidBattery : {
        R"({"external_power":true,"batteries":[{"id":"BAT0","percentage":101,"status":"full","remaining_seconds":null}]})",
        R"({"external_power":true,"batteries":[{"id":"BAT0","percentage":50.5,"status":"charging","remaining_seconds":null}]})",
        R"({"external_power":true,"batteries":[{"id":"BAT0","percentage":50,"status":"invalid","remaining_seconds":null}]})",
        R"({"external_power":true,"batteries":[{"id":"BAT0","percentage":50,"status":"charging","remaining_seconds":-1}]})",
        R"({"external_power":1,"batteries":[]})",
        R"({"external_power":true,"batteries":{}})",
        R"({"external_power":true,"batteries":[{"id":"BAT0","percentage":50,"status":"charging"}]})"
    }) {
        auto value = Value::parse(invalidBattery);
        require(value.has_value());

        SystemResponse invalid{
            13, true, *value, {}
        };

        require(!invalid.batteryState().has_value());
    }

    auto success = SystemResponse::decode(
        R"({"version":1,"id":1,"ok":true,"result":[]})");

    require(success.has_value());
    require(success->id == 1);
    require(success->ok);
    require(success->result.isArray());

    auto failure = SystemResponse::decode(
        R"({"version":1,"id":2,"ok":false,"error":"Denied"})");

    require(failure.has_value());
    require(!failure->ok);
    require(failure->error == "Denied");

    for (const auto* invalid : {
        "",
        "{}",
        "[]",
        R"({"version":2,"id":1,"ok":true,"result":[]})",
        R"({"version":1,"id":0,"ok":true,"result":[]})",
        R"({"version":1,"id":1.5,"ok":true,"result":[]})",
        R"({"version":1,"id":true,"ok":true,"result":[]})",
        R"({"version":1,"id":1,"ok":1,"result":[]})",
        R"({"version":1,"id":1,"ok":true,"error":"Denied"})",
        R"({"version":1,"id":1,"ok":false,"result":[]})",
        R"({"version":1,"id":1,"ok":false,"error":""})"
    }) {
        require(!SystemResponse::decode(invalid).has_value());
    }

    std::cout << "PASS: NordShell system API protocol\n";
}
