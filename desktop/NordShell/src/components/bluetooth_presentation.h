#pragma once

#include "core/system_response.h"

namespace nord::shell {

struct BluetoothPresentation final
{
    std::string summary;
    std::string detail;
    bool illuminated = false;
};

inline BluetoothPresentation bluetoothPresentation(
    const std::optional<BluetoothState>& state)
{
    if (!state)
        return {"Unavailable", "Unable to read Bluetooth status"};
    if (!state->adapters)
        return {"Unavailable", "Bluetooth support unavailable"};
    const int count = *state->adapters;
    if (count == 0)
        return {"No adapter", "No Bluetooth adapter detected"};

    const auto devices = count == 1
        ? std::string("1 adapter") : std::to_string(count) + " adapters";
    if (!state->powered.has_value())
        return {"Detected", devices + " · Power unknown"};

    return {*state->powered ? "On" : "Off", devices + " detected", *state->powered};
}

} // namespace nord::shell
