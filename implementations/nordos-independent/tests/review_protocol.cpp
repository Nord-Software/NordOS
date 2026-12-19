// SPDX-License-Identifier: BSD-3-Clause
// Standalone host bridge for Thor's protocol and the compositor's page gate.
#include "session/authorization_review.h"
#include "core/startup_notification.h"
#include <fcntl.h>
#include <cassert>
#include <iostream>
#include <iterator>

using namespace nord::session;

// Use the same sizing and pagination policy as SecureContainer. Model
// wrapped lines conservatively. The real compositor uses measured label sizes.
static void testDisplay(int w, int h, const AuthorizationDetails &details)
{
    const auto panel = AuthorizationReviewLayout::forOutput(w, h);
    assert(panel && panel->width + 32 <= w && panel->height + 32 <= h);
    const std::string description = "Application   " + details.application
            + "\nPublisher   " + details.publisher + "\nVersion   " + details.version + "      x86_64";
    auto measured = [&](const std::string &text) {
        const size_t columns = (panel->width - 48) / 9;
        size_t lines = 1, column = 0;
        for (char c : text) {
            if (c == '\n') {
                ++lines;
                column = 0;
            } else if (++column > columns) {
                ++lines;
                column = 1;
            }
        }
        return 18. * lines + 4;
    };
    const double info = measured(description);
    assert(panel->navigationY(info) + 36 < panel->rowsY(info));
    assert(panel->room(info) >= 160);
    assert(panel->rowsY(info) + panel->room(info) < panel->height - 144);
    assert(panel->summaryWidth() + 24 < panel->width - 268);
    auto rows = panel->rows(info, description, details.entries);
    if (w == 640 && h == 480) {
        assert(panel->width == 608 && panel->height == 448 && panel->compact(info));
        assert(panel->room(info) == 174);
        assert(rows.size() == details.entries.size() + 3);
        assert(rows[0] + "\n" + rows[1] + "\n" + rows[2] == description);
    } else if (!panel->compact(info)) {
        assert(rows == details.entries);
    }
    AuthorizationPages pages;
    assert(pages.layout(rows, [&](const auto &s) { return measured(s) <= panel->room(info); }));
    assert(!pages.ready());
    std::string rendered;
    for (;;) {
        assert(!pages.move(true));
        assert(measured(pages.current()) <= panel->room(info));
        rendered += pages.current() + "\n";
        pages.painted();
        if (pages.ready())
            break;
        assert(pages.move(true));
    }
    for (const auto &row : rows)
        assert(rendered.find(row) != std::string::npos);
}

static void testStartup()
{
    using Notification = nord::core::StartupNotification;
    using Result = Notification::Result;
    Notification absent;
    assert(absent.update(true, true, true) == Result::Inactive);
    for (bool deferred : {false, true}) {
        for (bool succeeded : {false, true}) {
            for (bool output : {false, true}) {
                int ends[2];
                assert(pipe(ends) == 0);
                assert(fcntl(ends[0], F_SETFL, O_NONBLOCK) == 0);
                Notification notification;
                notification = Notification(ends[1]);
                char byte = 0;
                if (deferred) {
                    // Provisional layout, cleared outputs, then a superseded
                    // configuration. None may release the launcher.
                    assert(notification.update(true, true, true) == Result::Waiting);
                    assert(notification.update(true, true, false) == Result::Waiting);
                    assert(notification.update(true, false, true) == Result::Waiting);
                    assert(read(ends[0], &byte, 1) < 0 && errno == EAGAIN);
                }
                const bool ready = succeeded && output;
                assert(notification.update(false, succeeded, output)
                        == (ready ? Result::Sent : Result::Failed));
                if (ready)
                    assert(read(ends[0], &byte, 1) == 1 && byte == 'R');
                assert(read(ends[0], &byte, 1) == 0);
                assert(notification.update(false, true, true) == Result::Inactive);
                close(ends[0]);
            }
        }
    }
    Notification unwritable(open("/dev/null", O_RDONLY));
    assert(unwritable.update(false, true, true) == Result::Failed);
    assert(unwritable.update(false, true, true) == Result::Inactive);
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    if (std::string(argv[1]) == "startup") {
        testStartup();
        return 0;
    }
    if (std::string(argv[1]) == "geometry") {
        assert(!AuthorizationReviewLayout::forOutput(320, 240));
        assert(!AuthorizationReviewLayout::forOutput(640, 471));
        assert(!AuthorizationReviewLayout::forOutput(631, 480));
        const auto normal = AuthorizationReviewLayout::forOutput(1440, 900);
        assert(normal && normal->width == 736 && normal->height == 680);
        assert(!normal->compact(64));
        assert(normal->compact(250));
        for (int h = 472; h <= 800; ++h) {
            const auto panel = AuthorizationReviewLayout::forOutput(640, h);
            assert(panel);
            for (int info = 42; info <= 400; ++info) {
                assert(panel->room(info) >= 160);
                assert(panel->rowsY(info) + panel->room(info) + 12 == panel->height - 144);
            }
        }
        return 0;
    }
    const bool preview = std::string(argv[1]) == "preview";
    const std::string bytes(std::istreambuf_iterator<char>(std::cin), {});
    const auto request = decodeAuthorization(bytes, preview);
    if (!request)
        return 2;
    const auto &d = request->details;
    assert(d.preview == preview);
    if (!d.entries.empty()) {
        testDisplay(640, 480, d);
        testDisplay(800, 600, d);
        testDisplay(1440, 900, d);
        AuthorizationPages pages;
        assert(!pages.ready() && !pages.move(true));
        assert(!pages.layout(d.entries, [](const auto &) { return false; }));
        assert(!pages.ready());
        assert(pages.layout(d.entries, [](const auto &) { return true; }));
        assert(pages.count() == 1 && !pages.ready());
        pages.painted();
        assert(pages.ready());
        // At a narrow width, exercise both directions and the redraw barrier.
        assert(pages.layout(d.entries, [](const auto &s) { return s.find("\n\n") == std::string::npos; }));
        assert(pages.count() == d.entries.size());
        for (size_t i = 0; i < pages.count(); ++i) {
            assert(!pages.ready() && !pages.move(true));
            assert(pages.index() == i && pages.current() == d.entries[i]);
            pages.painted();
            if (pages.last()) {
                assert(pages.ready() && !pages.move(true));
            } else {
                assert(!pages.ready() && pages.move(true));
            }
        }
        assert(pages.move(false) && !pages.ready());
        assert(!pages.move(true));
        pages.painted();
        assert(pages.move(true) && !pages.ready());
        pages.painted();
        assert(pages.ready());
    }
    std::cout << request->response << d.account << '\n' << d.application << '\n'
              << d.publisher << '\n' << d.version << '\n' << d.summary << '\n';
    for (const auto &row : d.entries)
        std::cout << row << '\n';
}
