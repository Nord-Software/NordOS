#pragma once

#include "base/json.h"

#include <cstdint>
#include <cmath>
#include <optional>
#include <string>
#include <string_view>
#include <vector>
#include <utility>

namespace nord::shell {

struct BluetoothState final
{
    std::optional<int> adapters;
    std::optional<bool> powered;
};

enum class NetworkLink { Absent, Down, Dormant, Up, Unknown };

struct NetworkState final
{
    NetworkLink wifi;
    NetworkLink ethernet;
};

struct BatteryInfo final
{
    std::string id;
    std::optional<int> percentage;
    std::string status;
    std::optional<int64_t> remainingSeconds;
};

struct BatteryState final
{
    std::optional<bool> externalPower;
    std::vector<BatteryInfo> batteries;
};

struct AudioOutputState final
{
    double volume;
    bool muted;
};

struct SystemResponse final
{
    int64_t id;
    bool ok;
    base::json::Value result;
    std::string error;

    std::optional<BluetoothState> bluetoothState() const
    {
        if (!ok || !result.isObject() || result.size() != 2
            || !result.contains("adapters") || !result.contains("powered"))
            return std::nullopt;

        BluetoothState state;
        const auto& count = result["adapters"];
        if (!count.isNull()) {
            if (!count.isNumber())
                return std::nullopt;
            const double n = count.toDouble();
            if (!std::isfinite(n) || n < 0 || n > 65536 || std::floor(n) != n)
                return std::nullopt;
            state.adapters = static_cast<int>(n);
        }

        const auto& power = result["powered"];
        if (!power.isNull()) {
            if (!power.isBool() || state.adapters.value_or(0) == 0)
                return std::nullopt;
            state.powered = power.toBool();
        }
        return state;
    }

    std::optional<NetworkState> networkState() const
    {
        if (!ok || !result.isObject() || result.size() != 2
            || !result["wifi"].isString() || !result["ethernet"].isString())
            return std::nullopt;

        auto decodeLink = [](std::string_view value) -> std::optional<NetworkLink> {
            if (value == "absent") return NetworkLink::Absent;
            if (value == "down") return NetworkLink::Down;
            if (value == "dormant") return NetworkLink::Dormant;
            if (value == "up") return NetworkLink::Up;
            if (value == "unknown") return NetworkLink::Unknown;
            return std::nullopt;
        };
        const auto wifi = decodeLink(result["wifi"].toString());
        const auto ethernet = decodeLink(result["ethernet"].toString());
        if (!wifi || !ethernet)
            return std::nullopt;
        return NetworkState{*wifi, *ethernet};
    }

    std::optional<BatteryState> batteryState() const
    {
        if (!ok || !result.isObject() || result.size() != 2
            || !result.contains("external_power")
            || !result["batteries"].isArray())
            return std::nullopt;

        BatteryState state;

        const auto& external = result["external_power"];

        if (external.isBool())
            state.externalPower = external.toBool();
        else if (!external.isNull())
            return std::nullopt;

        const auto& batteries = result["batteries"];

        if (batteries.size() > 64)
            return std::nullopt;

        for (const auto& entry : batteries.toArray()) {
            if (!entry.isObject() || entry.size() != 4
                || !entry["id"].isString()
                || !entry["status"].isString()
                || !entry.contains("percentage")
                || !entry.contains("remaining_seconds"))
                return std::nullopt;

            BatteryInfo battery;
            battery.id = entry["id"].toString();
            battery.status = entry["status"].toString();

            if (battery.id.empty() || battery.id.size() > 128)
                return std::nullopt;

            if (battery.status != "charging"
                && battery.status != "discharging"
                && battery.status != "full"
                && battery.status != "not_charging"
                && battery.status != "unknown")
                return std::nullopt;

            const auto& percentage = entry["percentage"];

            if (!percentage.isNull()) {
                if (!percentage.isNumber())
                    return std::nullopt;

                const double value = percentage.toDouble();

                if (!std::isfinite(value)
                    || value < 0. || value > 100.
                    || std::floor(value) != value)
                    return std::nullopt;

                battery.percentage = static_cast<int>(value);
            }

            const auto& remaining = entry["remaining_seconds"];

            if (!remaining.isNull()) {
                if (!remaining.isNumber())
                    return std::nullopt;

                const double value = remaining.toDouble();

                if (!std::isfinite(value)
                    || value < 0.
                    || value > 9007199254740991.0
                    || std::floor(value) != value)
                    return std::nullopt;

                battery.remainingSeconds =
                    static_cast<int64_t>(value);
            }

            for (const auto& existing : state.batteries) {
                if (existing.id == battery.id)
                    return std::nullopt;
            }

            state.batteries.push_back(std::move(battery));
        }

        return state;
    }

    std::optional<AudioOutputState> audioOutputState() const
    {
        if (!ok || !result.isObject() || result.size() != 2
            || !result["volume"].isNumber()
            || !result["muted"].isBool())
            return std::nullopt;

        const double volume = result["volume"].toDouble();

        if (!std::isfinite(volume) || volume < 0.)
            return std::nullopt;

        return AudioOutputState{
            volume, result["muted"].toBool()
        };
    }

    static std::optional<SystemResponse> decode(
        std::string_view packet)
    {
        constexpr std::size_t maxBytes = 32 * 1024 * 1024;

        if (packet.empty() || packet.size() > maxBytes)
            return std::nullopt;

        const auto value = base::json::Value::parse(packet);

        if (!value || !value->isObject())
            return std::nullopt;

        if (value->size() != 4
            || (*value)["version"].toDouble() != 1
            || !(*value)["id"].isNumber()
            || !(*value)["ok"].isBool())
            return std::nullopt;

        const double id = (*value)["id"].toDouble();

        if (!std::isfinite(id)
            || id < 1
            || id > 2147483647
            || std::floor(id) != id)
            return std::nullopt;

        const bool ok = (*value)["ok"].toBool();

        if (ok) {
            if (!value->contains("result")
                || value->contains("error"))
                return std::nullopt;

            return SystemResponse{
                static_cast<int64_t>(id),
                true,
                (*value)["result"],
                {}
            };
        }

        if (!(*value)["error"].isString()
            || value->contains("result"))
            return std::nullopt;

        auto error = (*value)["error"].toString();

        if (error.empty() || error.size() > 4096)
            return std::nullopt;

        return SystemResponse{
            static_cast<int64_t>(id),
            false,
            {},
            std::move(error)
        };
    }
};

} // namespace nord::shell
