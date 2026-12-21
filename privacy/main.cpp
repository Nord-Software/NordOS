// SPDX-FileCopyrightText: 2026 Reion Wong <reionwong@gmail.com>
// SPDX-License-Identifier: BSD-3-Clause

#include "privacyservice.h"

#include "base/dbus.h"
#include "base/event_loop.h"
#include "base/logging.h"

// The udev rules test the files in here; systemd's StateDirectory creates it.
// Keep the state directory shared with the existing udev rules across upgrades.
static constexpr char kStateDirectory[] = "/var/lib/cutefish-privacy";

int main(int argc, char *argv[])
{
    (void)argc;
    (void)argv;

    nord::base::EventLoop loop;
    static const nord::base::LogCategory log("nord.privacy");

    PrivacyService service(kStateDirectory);

    nord::base::dbus::Connection *bus = nord::base::dbus::Connection::system(&loop);
    if (!bus || !service.exportTo(bus) || !bus->requestName("org.cutefish.Privacy")) {
        CF_WARNING(log) << "nord-privacy: cannot register on the system bus";
        return 1;
    }

    service.onIdle = [&loop] {
        loop.quit();
    };

    return loop.run();
}
