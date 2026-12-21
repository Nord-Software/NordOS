// SPDX-FileCopyrightText: 2026 Reion Wong <reionwong@gmail.com>
// SPDX-License-Identifier: BSD-3-Clause

#include "log.h"

namespace services {

const nord::base::LogCategory &log()
{
    static const nord::base::LogCategory category("nord.services");
    return category;
}

} // namespace services
