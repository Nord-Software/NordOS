#pragma once

#include "core/system_response.h"

namespace nord::shell {

struct NetworkPresentation final
{
    const char* icon;
    const char* summary;
    const char* wifi;
    const char* ethernet;
};

inline NetworkPresentation networkPresentation(const std::optional<NetworkState>& state)
{
    constexpr auto idle = "nord-network-idle";
    if (!state)
        return {idle, "Unavailable", "Unavailable", "Unavailable"};

    auto text = [](NetworkLink link) {
        switch (link) {
        case NetworkLink::Absent: return "No adapter";
        case NetworkLink::Down: return "No link";
        case NetworkLink::Dormant: return "Waiting";
        case NetworkLink::Up: return "Link up";
        case NetworkLink::Unknown: return "Unknown";
        }
        return "Unknown";
    };

    const auto wifi = state->wifi;
    const auto wired = state->ethernet;
    NetworkPresentation result{idle, "No active link", text(wifi), text(wired)};
    if (wifi == NetworkLink::Up) {
        result.icon = "nord-network-wifi";
        result.summary = wired == NetworkLink::Up ? "Both links up" : "Wi-Fi linked";
    } else if (wired == NetworkLink::Up) {
        result.icon = "nord-network-wired";
        result.summary = "Ethernet linked";
    } else if (wifi == NetworkLink::Absent && wired == NetworkLink::Absent) {
        result.summary = "No adapters";
    } else if (wifi == NetworkLink::Dormant || wired == NetworkLink::Dormant) {
        result.summary = "Waiting for link";
    } else if (wifi == NetworkLink::Unknown || wired == NetworkLink::Unknown) {
        result.summary = "Status unknown";
    }
    return result;
}

} // namespace nord::shell
