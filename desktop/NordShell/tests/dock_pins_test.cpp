#include "core/dock_pins.h"

#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <string>
#include <vector>

using namespace nord::shell;

static void check(bool condition, const char* description)
{
    if (!condition) {
        std::fprintf(stderr, "FAIL: %s\n", description);
        std::exit(1);
    }
}

int main()
{
    char directory[] = "/tmp/nord-dock-pins-XXXXXX";

    check(mkdtemp(directory) != nullptr,
          "create private test directory");

    const auto path =
        std::filesystem::path(directory) / "dock.conf";

    {
        DockPins pins(path.string());

        check(pins.contains("nord-write"),
              "default Nord Write pin");

        check(pins.add("nord-calculator"),
              "add Calculator");

        check(pins.add("nord-files"),
              "add Files");

        check(pins.add("nord-calculator"),
              "duplicate add is harmless");

        check(pins.entries().size() == 3,
              "prevent duplicate pins");

        check(!pins.add("../invalid"),
              "reject traversal");

        check(!pins.add("/usr/bin/program"),
              "reject executable path");

        check(!pins.add(""),
              "reject empty identifier");

        check(!pins.add("invalid identifier"),
              "reject whitespace");

        check(!pins.add(std::string(129, 'a')),
              "reject oversized identifier");
    }

    {
        DockPins pins(path.string());

        check(
            pins.entries() == std::vector<std::string>{
                "nord-write",
                "nord-calculator",
                "nord-files"
            },
            "restore pins in their original order"
        );

        check(pins.remove("nord-calculator"),
              "remove Calculator");

        check(!pins.contains("nord-calculator"),
              "removed pin is absent");

        check(pins.remove("nord-calculator"),
              "duplicate removal is harmless");
    }

    {
        DockPins pins(path.string());

        check(
            pins.entries() == std::vector<std::string>{
                "nord-write",
                "nord-files"
            },
            "persist removal"
        );

        check(pins.remove("nord-write"),
              "remove default pin");

        check(pins.remove("nord-files"),
              "remove final pin");

        check(pins.entries().empty(),
              "allow an empty Dock");
    }

    {
        DockPins pins(path.string());

        check(pins.entries().empty(),
              "empty Dock remains empty after restart");
    }

    std::filesystem::remove_all(directory);

    std::puts("PASS: Dock pinning and persistence");
}
