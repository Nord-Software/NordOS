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
