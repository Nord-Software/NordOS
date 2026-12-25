#include "core/application_catalog.h"
#include "core/system_client.h"

#include "base/event_loop.h"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#include <string_view>
#include <thread>

namespace {

using nord::shell::ApplicationCatalog;
using State = ApplicationCatalog::State;
using Launch = ApplicationCatalog::Launch;

void check(bool condition, const char* message)
{
    if (!condition) {
        std::fprintf(stderr, "FAIL: %s\n", message);
        std::exit(1);
    }
}

// Re-exec this test as a stand-in for the CLI. Verify the actual argv
// received by the child, including the absence of display names or paths.
int fakeUserApi(int argc, char** argv)
{
    const std::string_view command(argv[1]);
    if (argc == 2 && command == "discover") {
        const char* reply = std::getenv("TEST_DISCOVERY");
        if (!reply)
            return 1;
        if (std::string_view(reply) == "oversized") {
            // An otherwise valid response must still respect the byte limit.
            std::puts(R"({"version":1,"ok":true,"result":[]})");
            std::puts(std::string(4 * 1024 * 1024, ' ').c_str());
            return 0;
        }
        std::puts(reply);
        return 0;
    }
    if (argc == 3 && command == "launch"
        && std::string_view(argv[2]) == "org.nord.Write-1_0")
        return 0;
    return 1;
}

constexpr char catalog[] = R"({
    "version": 1, "ok": true, "result": [
        {"id":"org.nord.Write-1_0","name":"Write --draft","icon":"accessories-text-editor",
         "status":"installed","runtime_available":true,"command":"/untrusted"},
        {"id":"org.nord.Write-1_0","name":"Duplicate","status":"installed","runtime_available":true},
        {"id":"unavailable","name":"Offline","icon":"/UserSpace/a.svg","status":"installed","runtime_available":false},
        {"id":"other","name":"Write --draft","icon":"/ApplicationSpace/Other/mark.svg",
         "status":"installed","runtime_available":true},
        {"id":"incomplete","name":" ","icon":"/ApplicationSpace/../UserSpace/icon.svg",
         "status":"installed","runtime_available":"true"},
        {"id":"--help","status":"installed","runtime_available":true},
        {"id":"bad/path","status":"installed","runtime_available":true},
        {"id":"bad\u0000name","status":"installed","runtime_available":true},
        {"id":"not-installed","status":"removed","runtime_available":true}
    ]
})";


void testAuthenticatedCatalog(
    nord::base::EventLoop& loop,
    const std::filesystem::path& revision)
{
    using nord::shell::SystemClient;
    using nord::base::json::Value;

    int endpoints[2];

    check(socketpair(
        AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC,
        0, endpoints) == 0, "create authenticated channel");

    SystemClient client(endpoints[0], loop);
    ApplicationCatalog apps(client);

    const auto receive = [&]() {
        char buffer[65536];

        const auto size = recv(
            endpoints[1], buffer, sizeof(buffer), MSG_DONTWAIT);

        check(size > 0, "receive system request");

        auto request = Value::parse(
            std::string_view(buffer, static_cast<size_t>(size)));

        check(request.has_value(), "decode system request");
        return *request;
    };

    const auto respond = [&](const Value& request,
                             const Value& result) {
        auto response = Value::object();

        response.insert("version", Value(1));
        response.insert("id", request["id"]);
        response.insert("ok", Value(true));
        response.insert("result", result);

        const auto packet = response.serialize();

        check(send(
            endpoints[1], packet.data(), packet.size(),
            MSG_NOSIGNAL) == static_cast<ssize_t>(packet.size()),
            "send system response");

        loop.dispatch();
    };

    apps.open(revision);

    check(apps.state() == State::Loading,
          "authenticated discovery is asynchronous");

    auto discovery = receive();

    check(discovery["request"]["operation"].toString()
          == "applications.discover",
          "discovery uses authenticated transport");

    const auto records = Value::parse(catalog);
    check(records.has_value(), "decode catalog fixture");

    respond(discovery, (*records)["result"]);

    check(apps.state() == State::Ready
          && apps.entries().size() == 4,
          "authenticated metadata validation");

    const auto notify = [&] {
        constexpr std::string_view packet =
            R"({"version":1,"event":"applications.changed"})";

        check(send(
            endpoints[1], packet.data(), packet.size(),
            MSG_NOSIGNAL) == static_cast<ssize_t>(packet.size()),
            "send authenticated catalog notification");

        loop.dispatch();
    };

    const auto expectNoRequest = [&] {
        char buffer[1024];

        check(recv(
            endpoints[1], buffer, sizeof(buffer),
            MSG_DONTWAIT) == -1,
            "no unexpected catalog request");
    };

    const auto settle = [&] {
        loop.dispatch();
        std::this_thread::sleep_for(
            std::chrono::milliseconds(100));
        loop.dispatch();
    };

    // Direct filesystem changes must not trigger discovery.
    const auto applications = revision.parent_path() / "Applications";

    std::filesystem::create_directory(applications);
    std::ofstream(applications / "test.nord") << "{}";
    std::ofstream(revision) << "filesystem invalidation";

    settle();
    expectNoRequest();

    check(apps.state() == State::Ready,
          "authenticated catalog ignores direct filesystem changes");

    // The same change delivered by the User API must refresh.
    notify();
    settle();

    discovery = receive();

    check(discovery["request"]["operation"].toString()
          == "applications.discover",
          "refresh through authenticated notification");

    // A notification during discovery supersedes its result.
    notify();
    notify();

    expectNoRequest();

    respond(discovery, Value(Value::Array{}));

    discovery = receive();

    check(apps.state() == State::Loading,
          "superseded discovery remains pending");

    respond(discovery, (*records)["result"]);

    check(apps.state() == State::Ready
          && apps.entries().size() == 4,
          "publish refreshed authoritative metadata");

    expectNoRequest();

    // Closing the catalog removes its subscription.
    apps.close();

    check(!client.onCatalogChanged,
          "remove catalog event subscription");

    notify();
    settle();
    expectNoRequest();

    // Reopening restores the subscription and refreshes.
    apps.open(revision);

    check(static_cast<bool>(client.onCatalogChanged),
          "restore catalog event subscription");

    discovery = receive();
    respond(discovery, (*records)["result"]);

    check(apps.state() == State::Ready,
          "restore authenticated catalog");

    std::filesystem::remove_all(applications);

    const std::string id = "org.nord.Write-1_0";

    check(apps.available(id), "registered application available");
    check(!apps.available("unavailable"), "runtime unavailable");

    check(apps.launch("Write --draft") == Launch::Unavailable,
          "reject display name execution");

    check(apps.launch(id) == Launch::Started,
          "submit authenticated launch");

    check(apps.hasSession(id), "track active execution");
    check(apps.launch(id) == Launch::Active,
          "prevent duplicate execution");

    auto execution = receive();

    check(execution["request"]["operation"].toString()
          == "applications.launch",
          "launch uses authenticated transport");

    check(execution["request"]["application"].toString() == id,
          "launch uses registration identifier");

    // Discovery must remain responsive during execution.
    apps.refresh();

    discovery = receive();
    respond(discovery, (*records)["result"]);

    check(apps.state() == State::Ready && apps.hasSession(id),
          "refresh preserves execution tracking");

    int exits = 0;
    bool success = false;

    apps.onExited = [&](const std::string& actual, bool result) {
        check(actual == id, "correlate application exit");
        ++exits;
        success = result;
    };

    const auto executionResult = [&](int exitCode) {
        auto result = Value::object();
        result.insert("application", Value(id));
        result.insert("state", Value(std::string("exited")));
        result.insert("exit_code", Value(exitCode));
        return result;
    };

    respond(execution, executionResult(0));

    check(exits == 1 && success && !apps.hasSession(id),
          "successful application exit");

    check(apps.launch(id) == Launch::Started,
          "allow relaunch after exit");

    execution = receive();
    respond(execution, executionResult(1));

    check(exits == 2 && !success && !apps.hasSession(id),
          "report unsuccessful application exit");

    check(apps.launch(id) == Launch::Started,
          "launch before channel failure");

    receive();

    ::close(endpoints[1]);
    loop.dispatch();

    check(exits == 3 && !success && !apps.hasSession(id),
          "release execution tracking after disconnection");

    apps.refresh();

    check(apps.state() == State::Unavailable,
          "disconnected catalog fails closed");

    apps.close();

    std::puts("PASS: Authenticated application catalog");
}

} // namespace

int main(int argc, char** argv)
{
    if (argc > 1)
        return fakeUserApi(argc, argv);

    nord::base::EventLoop loop;
    nord::base::Timer timeout;
    timeout.onTimeout = [] { check(false, "timed out waiting for the catalog"); };
    timeout.start(std::chrono::seconds(15));

    char directory[] = "/tmp/nord-catalog.XXXXXX";
    check(mkdtemp(directory) != nullptr, "create test directory");
    check(setenv("HOME", directory, 1) == 0, "use an isolated desktop account");
    const auto revision = std::filesystem::path(directory) / "revision";
    ApplicationCatalog apps("/proc/self/exe");
    apps.onChanged = [&] {
        if (apps.state() != State::Loading)
            loop.quit();
    };
    const auto refresh = [&](const char* reply) {
        if (reply)
            setenv("TEST_DISCOVERY", reply, 1);
        else
            unsetenv("TEST_DISCOVERY");
        apps.open(revision);
        check(apps.state() == State::Loading, "discovery must run asynchronously");
        check(apps.entries().empty(), "stale registrations during refresh");
        check(loop.run() == 0, "discovery event loop");
    };

    refresh(catalog);
    check(apps.state() == State::Ready && apps.entries().size() == 4,
          "filter malformed records and deduplicate by ID only");
    check(apps.entries()[0].name == "Write --draft"
          && apps.entries()[0].icon == "accessories-text-editor", "presentation metadata");
    check(apps.entries()[1].icon.empty(), "ignore untrusted icon paths");
    check(apps.entries()[2].icon == "/ApplicationSpace/Other/mark.svg", "protected artwork");
    check(apps.entries()[3].name == "incomplete" && apps.entries()[3].icon.empty(),
          "fallback name and icon");
    check(apps.available("org.nord.Write-1_0") && !apps.available("unavailable")
          && !apps.available("missing"), "pin eligibility follows the account catalog");
    check(apps.launch("incomplete") == Launch::Unavailable, "require a boolean runtime flag");
    check(apps.launch("unavailable") == Launch::Unavailable, "missing runtime");
    check(apps.launch("Write --draft") == Launch::Unavailable, "never launch by name");
    check(apps.launch("--help") == Launch::Unavailable, "reject option injection");

    const auto launch = [&](const std::string& id, bool expected) {
        bool finished = false;
        apps.onExited = [&](const std::string& actual, bool success) {
            check(actual == id && success == expected, "child identity or result");
            finished = true;
            loop.quit();
        };
        check(apps.launch(id) == Launch::Started, "start app");
        check(!finished && apps.hasSession(id) && apps.launch(id) == Launch::Active,
              "coalesce Dock and Dashboard activations");
        check(loop.run() == 0 && finished && !apps.hasSession(id), "release session on exit");
        apps.onExited = {};
    };
    launch("org.nord.Write-1_0", true);
    launch("other", false);
    launch("org.nord.Write-1_0", true);

    // A revision is only an invalidation. The replacement file itself is
    // not a catalog, even when it contains a valid discovery response.
    setenv("TEST_DISCOVERY", R"({"version":1,"ok":true,"result":[]})", 1);
    const auto next = std::filesystem::path(directory) / "new";
    std::ofstream(next) << catalog;
    std::filesystem::rename(next, revision);
    check(loop.run() == 0, "receive an atomic catalog change");
    check(apps.state() == State::Ready && apps.entries().empty(), "empty account");
    check(!apps.available("org.nord.Write-1_0"), "disable the pin after removal");
    check(apps.launch("org.nord.Write-1_0") == Launch::Unavailable, "removed registration");

    // Publication already happened. A later per-user provision must wake the
    // open Dashboard on its own, including the first provision on a new account.
    const auto applications = std::filesystem::path(directory) / "Applications";
    const auto games = std::filesystem::path(directory) / "Games";
    const auto pointer = applications / "Arbitrary name.nord";
    const auto temporary = applications / ".pointer-test";
    const auto registered = [&] {
        check(loop.run() == 0 && apps.state() == State::Ready
              && apps.available("org.nord.Write-1_0") && !apps.available("forged"),
              "discover the User API result after account registration");
    };
    const auto unregistered = [&] {
        check(loop.run() == 0 && apps.state() == State::Ready && apps.entries().empty(),
              "drop the removed registration without a system revision");
    };
    constexpr char empty[] = R"({"version":1,"ok":true,"result":[]})";
    setenv("TEST_DISCOVERY", catalog, 1);
    std::filesystem::create_directory(applications);
    std::ofstream(temporary) << R"({"format":1,"application":"forged"})";
    std::filesystem::create_hard_link(temporary, pointer);
    std::filesystem::remove(temporary);
    registered();
    setenv("TEST_DISCOVERY", empty, 1);
    std::filesystem::remove(pointer);
    unregistered();
    setenv("TEST_DISCOVERY", catalog, 1);
    std::ofstream(temporary) << "never read me";
    std::filesystem::rename(temporary, pointer);
    registered();
    setenv("TEST_DISCOVERY", empty, 1);
    std::filesystem::rename(applications, std::filesystem::path(directory) / "held");
    unregistered();
    setenv("TEST_DISCOVERY", catalog, 1);
    std::filesystem::create_directory(games);
    std::ofstream(games / "Game.nord") << "signal only";
    registered();
    setenv("TEST_DISCOVERY", empty, 1);
    std::filesystem::remove(games / "Game.nord");
    unregistered();
    setenv("TEST_DISCOVERY", catalog, 1);
    std::filesystem::rename(std::filesystem::path(directory) / "held", applications);
    registered();
    std::filesystem::remove_all(applications);
    std::filesystem::remove_all(games);
    apps.close();

    // Reopening while the previous discovery is still running must drop
    // the stale result and perform a fresh request.
    apps.open(revision);
    apps.close();
    refresh(catalog);
    check(apps.entries().size() == 4, "reopen while discovery is in flight");
    for (const auto* reply : {"not JSON", "oversized", R"({"version":2,"ok":true,"result":[]})",
                              R"({"version":1,"ok":true,"result":[{}]})",
                              R"({"version":1,"ok":false,"result":[]})",
                              R"({"version":1,"ok":true,"result":{}})"}) {
        refresh(reply);
        check(apps.state() == State::Unavailable, "invalid User API reply");
    }
    refresh(nullptr);
    check(apps.state() == State::Unavailable, "nonzero CLI exit");
    refresh(catalog);
    check(apps.state() == State::Ready, "recover after errors");

    ApplicationCatalog missing("/nonexistent/nord-user-api");
    missing.open(revision);
    check(missing.state() == State::Unavailable, "unavailable CLI");
    missing.close();
    apps.close();
    testAuthenticatedCatalog(loop, revision);

    std::filesystem::remove(revision);
    std::filesystem::remove(directory);
    std::puts("PASS: Dashboard application discovery and launch");
}
