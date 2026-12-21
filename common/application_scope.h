#pragma once

#include <string_view>

namespace nord::core {

// Only new scopes use the Nord prefix. The runtime can encounter a scope from
// before an upgrade, and the journal can retain it across multiple reboots.
inline constexpr char applicationScopePrefix[] = "app-nord-";
inline constexpr char legacyScopePrefix[] = "app-cutefish-";

inline std::string_view scopeInstance(std::string_view unit)
{
    if (unit.starts_with(applicationScopePrefix))
        unit.remove_prefix(sizeof(applicationScopePrefix) - 1);
    else if (unit.starts_with(legacyScopePrefix))
        unit.remove_prefix(sizeof(legacyScopePrefix) - 1);
    else
        return {};

    constexpr std::string_view suffix = ".scope";
    if (!unit.ends_with(suffix))
        return {};
    unit.remove_suffix(suffix.size());
    return unit;
}

} // namespace nord::core
