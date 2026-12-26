#pragma once

#include "base/json.h"

#include <cstdint>
#include <cmath>
#include <optional>
#include <string>
#include <string_view>

namespace nord::shell {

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
