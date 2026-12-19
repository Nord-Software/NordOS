// SPDX-License-Identifier: BSD-3-Clause
#pragma once

#include "core/scoped_fd.h"

#include <cerrno>
#include <utility>
#include <unistd.h>

namespace nord::core {

// The isolated launcher accepts a single 'R'. A provisional output is
// cleared during the initial probe, so it cannot host an authorization UI.
class StartupNotification
{
public:
    enum class Result { Inactive, Waiting, Sent, Failed };

    explicit StartupNotification(int fd = -1) : m_fd(fd) {}

    Result update(bool settling, bool succeeded, bool hasOutput)
    {
        if (!m_fd.isValid())
            return Result::Inactive;
        if (settling)
            return Result::Waiting;

        // Consume the descriptor even on failure. A later hotplug must not
        // revive a failed launch or write to a recycled descriptor number.
        ScopedFd fd(std::move(m_fd));
        if (!succeeded || !hasOutput)
            return Result::Failed;
        ssize_t n;
        do {
            n = ::write(fd.get(), "R", 1);
        } while (n < 0 && errno == EINTR);
        return n == 1 ? Result::Sent : Result::Failed;
    }

private:
    ScopedFd m_fd;
};

} // namespace nord::core
