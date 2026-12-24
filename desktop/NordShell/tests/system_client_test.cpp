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
