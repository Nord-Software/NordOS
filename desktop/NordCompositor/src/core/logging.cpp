// Copyright 2026 Reion Wong <reionwong@gmail.com>
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "core/logging.h"

#include <string>

namespace nord::core {

void setLoggingRules(std::string_view rules)
{
    // Keep existing --log-rules selections working, including wildcards.
    std::string translated(rules);
    constexpr std::string_view legacy = "cutefish.";
    for (size_t pos = 0; pos < translated.size();) {
        pos = translated.find_first_not_of(" \t\r\n;", pos);
        if (pos == std::string::npos)
            break;
        if (translated.compare(pos, legacy.size(), legacy) == 0)
            translated.replace(pos, legacy.size(), "nord.");
        pos = translated.find_first_of(";\n", pos);
    }
    base::logging::setRules(translated);
}

} // namespace nord::core

const nord::core::LogCategory cfWayland("nord.wayland");
const nord::core::LogCategory cfSession("nord.session");
const nord::core::LogCategory cfDrm("nord.drm");
const nord::core::LogCategory cfRender("nord.render");
const nord::core::LogCategory cfScene("nord.scene");
const nord::core::LogCategory cfCompositor("nord.compositor");
const nord::core::LogCategory cfInput("nord.input");
const nord::core::LogCategory cfInputTransitions("nord.input.transitions");
const nord::core::LogCategory cfCursorTransitions("nord.cursor.transitions");
