#include "core/system_client.h"

#include <cstdlib>
#include <iostream>
#include <thread>

using namespace nord::shell;
using nord::base::EventLoop;

void require(bool condition, const char* description)
{
    if (!condition) {
        std::cerr << "FAIL: " << description << '\n';
        std::exit(1);
    }
}

struct Channel {
    int endpoints[2];

    Channel()
    {
        require(socketpair(
            AF_UNIX,
            SOCK_SEQPACKET | SOCK_CLOEXEC,
            0, endpoints) == 0, "Create socket pair");
    }

    ~Channel()
    {
        if (endpoints[1] >= 0)
            ::close(endpoints[1]);
    }

    void respond(std::string_view packet)
    {
        require(send(endpoints[1],
            packet.data(), packet.size(), MSG_NOSIGNAL)
            == static_cast<ssize_t>(packet.size()),
            "Send response");
    }

    void disconnect()
    {
        ::close(std::exchange(endpoints[1], -1));
    }
};

int main()
{
    // Bluetooth must not hold up other status updates on this channel.
    {
        EventLoop loop;
        Channel channel;
        SystemClient client(channel.endpoints[0], loop);
        int replies = 0;
        bool network = false;
        auto bluetooth = [&](auto response) {
            require(response && response->bluetoothState(), "Read adapter state");
            require(response->bluetoothState()->powered == false, "Powered off");
            ++replies;
        };
        require(client.readBluetoothState(bluetooth), "Submit Bluetooth request");
        require(!client.readBluetoothState(bluetooth), "Block duplicate read");
        require(client.readNetworkState([&](auto response) {
            network = response && response->networkState().has_value();
        }), "Submit independent network read");
        channel.respond(
            R"({"version":1,"id":2,"ok":true,"result":{"wifi":"up","ethernet":"down"}})");
        loop.dispatch();
        require(network && replies == 0, "Network replied first");
        channel.respond(
            R"({"version":1,"id":1,"ok":true,"result":{"adapters":1,"powered":false}})");
        loop.dispatch();
        require(replies == 1, "Bluetooth completed once");
        bool failed = false;
        require(client.readBluetoothState([&](auto response) {
            failed = !response.has_value();
        }), "Request Bluetooth again");
        channel.disconnect();
        loop.dispatch();
        require(failed && !client.connected(), "Report closed channel");
    }

    // Each controls operation has its own in-flight slot and deadline.
    {
        EventLoop loop;
        Channel channel;
        SystemClient client(channel.endpoints[0], loop);
        int replies = 0;
        bool battery = false;
        bool audio = false;
        auto network = [&](auto response) {
            require(response && response->networkState(), "Read network links");
            require(response->networkState()->wifi == NetworkLink::Up, "Wi-Fi up");
            ++replies;
        };
        require(client.readNetworkState(network), "Request network state");
        require(!client.readNetworkState(network), "Reject overlapping read");
        require(client.readBatteryState([&](auto response) {
            battery = response && response->batteryState().has_value();
        }), "Concurrent battery request");
        require(client.readAudioOutput([&](auto state) {
            audio = state.has_value();
        }), "Concurrent audio request");
        channel.respond(
            R"({"version":1,"id":3,"ok":true,"result":{"volume":0.4,"muted":false}})");
        channel.respond(
            R"({"version":1,"id":2,"ok":true,"result":{"external_power":null,"batteries":[]}})");
        loop.dispatch();
        require(audio && battery && replies == 0, "Other controls complete first");
        channel.respond(
            R"({"version":1,"id":1,"ok":true,"result":{"wifi":"up","ethernet":"down"}})");
        loop.dispatch();
        require(replies == 1 && client.readNetworkState(network), "Repeat after success");
        channel.respond(
            R"({"version":1,"id":4,"ok":true,"result":{"wifi":"up","ethernet":"absent"}})");
        loop.dispatch();
        require(replies == 2 && client.connected(), "Read twice");
    }

    // Responses may arrive in a different order than requests.
    {
        EventLoop loop;
        Channel channel;
        SystemClient client(channel.endpoints[0], loop);

        std::vector<int64_t> completed;

        auto callback = [&](auto response) {
            require(response.has_value(), "Valid response");
            require(response->ok, "Successful response");
            completed.push_back(response->id);
        };

        require(client.launch("org.nord.Write", callback),
            "Submit launch");

        require(client.discover(callback),
            "Submit concurrent discovery");

        require(!client.discover(callback),
            "Reject duplicate discovery");

        channel.respond(
            R"({"version":1,"id":2,"ok":true,"result":[]})");

        channel.respond(
            R"({"version":1,"id":1,"ok":true,"result":0})");

        loop.dispatch();

        require(completed == std::vector<int64_t>{2, 1},
            "Correlate out-of-order responses");

        require(client.connected(), "Channel remains connected");
    }

    // Preferences remain independent of discovery and execution.
    {
        EventLoop loop;
        Channel channel;
        SystemClient client(channel.endpoints[0], loop);

        std::vector<int64_t> completed;

        auto callback = [&](auto response) {
            require(response.has_value(), "Valid response");
            require(response->ok, "Successful response");
            completed.push_back(response->id);
        };

        require(client.launch("nord-write", callback),
            "Submit application launch");

        require(client.discover(callback),
            "Submit application discovery");

        require(client.readDockPins(callback),
            "Submit preference read");

        require(!client.readDockPins(callback),
            "Reject overlapping preference read");

        require(!client.writeDockPins({}, callback),
            "Reject overlapping preference write");

        channel.respond(
            R"({"version":1,"id":3,"ok":true,"result":["nord-write"]})");

        loop.dispatch();

        require(completed == std::vector<int64_t>{3},
            "Complete preferences independently");

        require(client.writeDockPins(
            {"nord-gallery", "nord-write"}, callback),
            "Submit preference write");

        channel.respond(
            R"({"version":1,"id":4,"ok":true,"result":["nord-gallery","nord-write"]})");

        channel.respond(
            R"({"version":1,"id":2,"ok":true,"result":[]})");

        channel.respond(
            R"({"version":1,"id":1,"ok":true,"result":0})");

        loop.dispatch();

        require(completed == std::vector<int64_t>{3, 4, 2, 1},
            "Correlate concurrent operations");
    }

    // A denied preference request must not disconnect the client.
    {
        EventLoop loop;
        Channel channel;
        SystemClient client(channel.endpoints[0], loop);

        bool denied = false;

        require(client.writeDockPins({}, [&](auto response) {
            denied = response.has_value() && !response->ok;
        }), "Submit preference write");

        channel.respond(
            R"({"version":1,"id":1,"ok":false,"error":"Denied"})");

        loop.dispatch();

        require(denied, "Report preference denial");
        require(client.connected(), "Preserve authenticated channel");

        require(client.readDockPins([](auto) {}),
            "Allow subsequent preference request");
    }

    // Disconnection must invalidate pending preference operations.
    {
        EventLoop loop;
        Channel channel;
        SystemClient client(channel.endpoints[0], loop);

        bool failed = false;

        require(client.readDockPins([&](auto response) {
            failed = !response.has_value();
        }), "Submit preference read");

        channel.disconnect();
        loop.dispatch();

        require(failed, "Report preference connection failure");
        require(!client.connected(), "Invalidate closed channel");
    }

    // Catalog events must not consume outstanding responses.
    {
        EventLoop loop;
        Channel channel;
        SystemClient client(channel.endpoints[0], loop);

        int notifications = 0;
        bool completed = false;

        client.onCatalogChanged = [&] {
            ++notifications;
        };

        require(client.discover([&](auto response) {
            completed = response.has_value() && response->ok;
        }), "Submit discovery before catalog event");

        channel.respond(
            R"({"version":1,"event":"applications.changed"})");

        loop.dispatch();

        require(notifications == 1, "Deliver catalog notification");
        require(!completed, "Preserve outstanding discovery");
        require(client.connected(), "Preserve authenticated channel");

        channel.respond(
            R"({"version":1,"id":1,"ok":true,"result":[]})");

        loop.dispatch();

        require(completed, "Complete discovery after event");

        channel.respond(
            R"({"version":1,"event":"applications.changed"})");

        loop.dispatch();

        require(notifications == 2, "Deliver subsequent notification");
    }

    // Reject unknown or malformed event envelopes.
    for (const auto* packet : {
        R"({"version":1,"event":"unknown"})",
        R"({"version":2,"event":"applications.changed"})",
        R"({"version":true,"event":"applications.changed"})",
        R"({"version":1,"event":"applications.changed","id":1})",
        R"({"version":1,"event":"applications.changed","result":[]})",
        R"({"version":1,"event":42})"
    }) {
        EventLoop loop;
        Channel channel;
        SystemClient client(channel.endpoints[0], loop);

        int notifications = 0;
        bool failed = false;

        client.onCatalogChanged = [&] {
            ++notifications;
        };

        require(client.discover([&](auto response) {
            failed = !response.has_value();
        }), "Submit discovery before invalid event");

        channel.respond(packet);
        loop.dispatch();

        require(notifications == 0, "Reject invalid event");
        require(failed, "Invalidate outstanding discovery");
        require(!client.connected(), "Fail closed on invalid event");
    }

    // Outstanding requests receive failure notifications.
    {
        EventLoop loop;
        Channel channel;
        SystemClient client(channel.endpoints[0], loop);

        int failures = 0;

        auto callback = [&](auto response) {
            require(!response.has_value(), "Connection failure");
            ++failures;
        };

        require(client.discover(callback), "Submit discovery");
        require(client.launch("org.nord.Write", callback),
            "Submit launch");

        channel.disconnect();
        loop.dispatch();

        require(failures == 2, "Notify all outstanding requests");
        require(!client.connected(), "Invalidate closed channel");
    }

    // Unknown response identifiers invalidate the channel.
    {
        EventLoop loop;
        Channel channel;
        SystemClient client(channel.endpoints[0], loop);

        bool failed = false;

        require(client.discover([&](auto response) {
            failed = !response.has_value();
        }), "Submit discovery");

        channel.respond(
            R"({"version":1,"id":999,"ok":true,"result":[]})");

        loop.dispatch();

        require(failed, "Reject unsolicited response");
        require(!client.connected(), "Fail closed");
    }

    // Destroying the client cancels its outstanding callbacks.
    {
        EventLoop loop;
        Channel channel;
        bool called = false;

        {
            SystemClient client(channel.endpoints[0], loop);

            require(client.discover([&](auto) {
                called = true;
            }), "Submit discovery before destruction");
        }

        loop.dispatch();

        require(!called, "Suppress callback after destruction");
    }

    // Each authenticated channel starts at request 1. Losing the controls
    // worker must leave application execution on the other channel intact.
    {
        EventLoop loop;
        Channel channel;
        Channel audio;
        SystemClient client(channel.endpoints[0], loop);
        SystemClient controls(audio.endpoints[0], loop);

        bool completed = false;
        bool launched = false;

        require(client.launch("nord-write", [&](auto response) {
            launched = response.has_value() && response->ok;
        }), "Submit application launch");

        require(controls.readAudioOutput([&](auto state) {
            require(state.has_value(), "Audio state received");
            require(state->volume == 0.65 && !state->muted,
                "Correct audio state");
            completed = true;
        }), "Submit audio request");

        audio.respond(
            R"({"version":1,"id":1,"ok":true,"result":{"volume":0.65,"muted":false}})");

        loop.dispatch();

        require(completed && !launched, "Independent audio execution");
        audio.disconnect();
        loop.dispatch();
        require(!controls.connected(), "Controls disconnected");
        require(client.connected(), "Desktop session remains connected");

        channel.respond(
            R"({"version":1,"id":1,"ok":true,"result":0})");

        loop.dispatch();
        require(launched, "Application launch preserved");
    }

    // Discovery deadlines must invalidate an unresponsive channel.
    {
        EventLoop loop;
        Channel channel;
        SystemClient client(channel.endpoints[0], loop);

        bool timedOut = false;

        require(client.discover([&](auto response) {
            timedOut = !response.has_value();
            loop.quit();
        }), "Submit discovery with deadline");

        loop.startTimer(
            std::chrono::seconds(12), false,
            [&]() { loop.quit(1); });

        require(loop.run() == 0, "Discovery deadline fires");
        require(timedOut, "Report discovery timeout");
        require(!client.connected(), "Invalidate timed-out channel");
    }

    std::cout << "PASS: NordShell asynchronous system API client\n";
}
