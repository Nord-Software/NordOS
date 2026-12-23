// SPDX-License-Identifier: BSD-3-Clause
#pragma once
#include <memory>

namespace nord::base { class EventLoop; }
namespace nord::input { class XkbTracker; }
namespace nord::session {
class SessionController;
class SessionObserver;

std::unique_ptr<SessionObserver> installLiveLock(SessionController &, const input::XkbTracker &,
                                                 base::EventLoop &, bool accelerated);
} // namespace nord::session
