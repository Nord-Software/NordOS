#pragma once

#include "base/json.h"

#include <optional>
#include <string_view>

namespace nord::shell {

enum class SystemEvent {
    ApplicationsChanged
};

inline std::optional<SystemEvent> decodeSystemEvent(
    std::string_view packet)
{
    if (packet.empty() || packet.size() > 1024)
        return std::nullopt;

    const auto value = base::json::Value::parse(packet);

    if (!value || !value->isObject()
        || value->size() != 2
        || !(*value)["version"].isNumber()
        || (*value)["version"].toDouble() != 1
        || !(*value)["event"].isString())
        return std::nullopt;

    if ((*value)["event"].toString()
        != "applications.changed")
        return std::nullopt;

    return SystemEvent::ApplicationsChanged;
}

} // namespace nord::shell
