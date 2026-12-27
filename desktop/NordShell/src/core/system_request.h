#pragma once

#include "base/json.h"

#include <cstdint>
#include <cmath>
#include <stdexcept>
#include <string>
#include <string_view>
#include <set>
#include <vector>

namespace nord::shell {

class SystemRequest final
{
public:
    static std::string discover(int64_t id)
    {
        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "applications.discover"}
        }));
    }

    static std::string discoverDocuments(int64_t id)
    {
        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "documents.discover"}
        }));
    }

    static std::string launch(
        int64_t id, std::string_view application)
    {
        validateIdentifier(application);

        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "applications.launch"},
            {"application", application}
        }));
    }

    static std::string readDockPins(int64_t id)
    {
        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "preferences.dock.read"}
        }));
    }

    static std::string writeDockPins(
        int64_t id,
        const std::vector<std::string>& pins)
    {
        if (pins.size() > 256)
            throw std::invalid_argument(
                "Too many pinned applications");

        std::set<std::string> unique;
        base::json::Value entries(base::json::Value::Array{});

        for (const auto& pin : pins) {
            validateIdentifier(pin);

            if (!unique.insert(pin).second)
                throw std::invalid_argument(
                    "Duplicate pinned application");

            entries.append(base::json::Value(pin));
        }

        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "preferences.dock.write"},
            {"pins", std::move(entries)}
        }));
    }

    static std::string readBluetoothState(int64_t id)
    {
        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "bluetooth.state.read"}
        }));
    }

    static std::string readNetworkState(int64_t id)
    {
        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "network.state.read"}
        }));
    }

    static std::string readBatteryState(int64_t id)
    {
        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "battery.state.read"}
        }));
    }

    static std::string readAudioOutput(int64_t id)
    {
        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "audio.output.read"}
        }));
    }

    static std::string setAudioVolume(int64_t id, double volume)
    {
        if (!std::isfinite(volume) || volume < 0. || volume > 1.)
            throw std::invalid_argument("Invalid output volume");

        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "audio.output.volume.set"},
            {"volume", volume}
        }));
    }

    static std::string setAudioMuted(int64_t id, bool muted)
    {
        return encode(id, base::json::Value::object({
            {"version", 1},
            {"operation", "audio.output.mute.set"},
            {"muted", muted}
        }));
    }

private:
    static void validateIdentifier(
        std::string_view application)
    {
        constexpr std::string_view allowed =
            "abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            "0123456789._-";

        if (application.empty()
            || application.size() > 128
            || application.front() == '.'
            || application.front() == '_'
            || application.front() == '-'
            || application.find_first_not_of(allowed)
                != std::string_view::npos)
            throw std::invalid_argument(
                "Invalid application identifier");

    }

    static std::string encode(
        int64_t id, base::json::Value request)
    {
        if (id < 1 || id > 2147483647)
            throw std::invalid_argument(
                "Invalid system request identifier");

        return base::json::Value::object({
            {"id", id},
            {"request", std::move(request)}
        }).serialize();
    }
};

} // namespace nord::shell
