#include "core/dock_pins.h"
#include "core/system_client.h"

#include <fstream>
#include <sys/socket.h>
#include <unistd.h>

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

static void testAuthenticatedPins()
{
    nord::base::EventLoop loop;

    int endpoints[2];

    check(socketpair(
        AF_UNIX,
        SOCK_SEQPACKET | SOCK_CLOEXEC,
        0, endpoints) == 0,
        "create authenticated preference channel");

    SystemClient client(endpoints[0], loop);
    DockPins pins(&client);

    int changes = 0;
    int errors = 0;

    pins.onChanged = [&] { ++changes; };
    pins.onError = [&] { ++errors; };

    auto request = [&](const char* operation, int id) {
        char buffer[65536];

        const auto count = recv(
            endpoints[1], buffer, sizeof(buffer),
            MSG_DONTWAIT);

        check(count > 0, "receive preference request");

        auto value = nord::base::json::Value::parse(
            std::string_view(buffer, count));

        check(value.has_value(), "parse preference request");
        check((*value)["id"].toInt() == id,
              "validate request identifier");
        check((*value)["request"]["operation"].toString()
                  == operation,
              "validate preference operation");

        return (*value)["request"];
    };

    auto respond = [&](std::string_view packet) {
        check(send(endpoints[1], packet.data(),
                   packet.size(), MSG_NOSIGNAL)
                  == static_cast<ssize_t>(packet.size()),
              "send preference response");

        loop.dispatch();
    };

    check(!pins.ready(), "await initial preferences");
    check(pins.entries().empty(), "no assumed default pins");
    check(!pins.add("nord-write"),
          "reject writes before initialization");

    check(pins.refresh(), "request initial preferences");
    request("preferences.dock.read", 1);

    check(!pins.refresh(), "reject overlapping reads");

    respond(
        R"({"version":1,"id":1,"ok":true,"result":["nord-write"]})");

    check(pins.ready(), "preferences initialized");
    check(pins.contains("nord-write"), "restore confirmed pin");
    check(changes == 1, "notify initial preference load");

    check(pins.add("nord-files"), "submit preference write");

    auto write = request("preferences.dock.write", 2);

    check(write["pins"].isArray(), "serialize pin list");
    check(write["pins"].size() == 2, "serialize both pins");
    check(!pins.contains("nord-files"),
          "do not apply unconfirmed changes");
    check(!pins.ready(), "block overlapping modifications");
    check(!pins.remove("nord-write"),
          "reject overlapping removal");

    respond(
        R"({"version":1,"id":2,"ok":true,"result":["nord-write","nord-files"]})");

    check(pins.ready(), "confirmed write completes");
    check(pins.contains("nord-files"), "apply confirmed pin");
    check(changes == 2, "notify confirmed write");

    check(pins.remove("nord-write"), "submit removal");
    request("preferences.dock.write", 3);

    respond(
        R"({"version":1,"id":3,"ok":false,"error":"Denied"})");

    check(!pins.ready(), "failed write requires reconciliation");
    check(pins.contains("nord-write"),
          "preserve last confirmed preferences");
    check(errors == 1, "report failed write");

    check(!pins.add("nord-gallery"),
          "reject writes before reconciliation");

    check(pins.refresh(), "reconcile preferences");
    request("preferences.dock.read", 4);

    respond(
        R"({"version":1,"id":4,"ok":true,"result":["nord-files"]})");

    check(pins.ready(), "restore preference availability");
    check(!pins.contains("nord-write"),
          "reconcile authoritative persisted state");

    check(pins.refresh(), "request preference refresh");
    request("preferences.dock.read", 5);

    respond(
        R"({"version":1,"id":5,"ok":true,"result":["nord-files","nord-files"]})");

    check(!pins.ready(), "reject duplicate response entries");
    check(errors == 2, "report malformed preferences");
    check(pins.entries().size() == 1,
          "preserve last confirmed state");

    check(pins.refresh(), "recover from malformed response");
    request("preferences.dock.read", 6);

    respond(
        R"({"version":1,"id":6,"ok":true,"result":[]})");

    check(pins.ready(), "accept empty preferences");
    check(pins.entries().empty(), "allow empty authenticated Dock");

    check(pins.add("nord-write"), "submit final write");
    request("preferences.dock.write", 7);

    respond(
        R"({"version":1,"id":7,"ok":true,"result":["nord-files"]})");

    check(!pins.ready(), "reject mismatched write confirmation");
    check(pins.entries().empty(),
          "do not apply mismatched confirmation");
    check(errors == 3, "report mismatched confirmation");

    check(pins.refresh(), "submit final reconciliation");
    request("preferences.dock.read", 8);

    close(endpoints[1]);
    loop.dispatch();

    check(!pins.ready(), "invalidate disconnected preferences");
    check(errors == 4, "report connection failure");

    std::puts("PASS: Authenticated Dock preference lifecycle");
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

    testAuthenticatedPins();
}
