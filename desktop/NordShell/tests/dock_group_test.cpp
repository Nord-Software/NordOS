#include "core/dock_group.h"

#include <cstdio>
#include <cstdlib>

using namespace nord::shell;
using State = DockGroup::State;

static void check(bool condition, const char* description)
{
    if (!condition) {
        std::fprintf(stderr, "FAIL: %s\n", description);
        std::exit(1);
    }
}

int main()
{
    check(DockKey::forTask("editor", 12) == DockKey::forTask("editor", 17), "group by app ID");
    check(DockKey::forTask("", 12) != DockKey::forTask("", 17), "separate anonymous windows");

    check(
        DockKey::forIdentifiedTask("editor", "nord-write", 12)
            == DockKey::forIdentifiedTask("different-id", "nord-write", 17),
        "verified registration groups multiple windows");

    check(
        DockKey::forRegistration("nord-write")
            != DockKey::forTask("nord-write", 12),
        "unverified client cannot impersonate registered application");

    check(
        DockKey::forIdentifiedTask("editor", "app-one", 12)
            != DockKey::forIdentifiedTask("editor", "app-two", 17),
        "distinct registrations remain separate");

    check(
        DockKey::forIdentifiedTask("editor", "", 12)
            == DockKey::forTask("editor", 12),
        "unidentified clients retain ordinary window grouping");

    DockGroup group;
    check(group.selected().state == State::Closed, "initially closed");
    group.change(12, State::Running);
    group.change(17, State::Focused);
    check(group.selected().token == 17 && group.selected(true).token == 12, "cycle from focused window");
    group.change(17, State::Running);
    check(group.selected().token == 17, "prefer previously focused window");
    group.change(17, State::Minimized);
    check(group.selected().token == 12, "prefer a visible window");
    group.change(12, State::Minimized);
    check(group.selected().state == State::Minimized && group.selected().token == 17, "all minimized");
    group.change(17, State::Closed);
    group.change(17, State::Closed);
    check(group.tasks().size() == 1 && group.selected(true).token == 12, "remove only the old window");
    group.change(12, State::Closed);
    check(group.selected().state == State::Closed, "remove last window");
    std::puts("PASS: Dock task grouping and cycling");
}
