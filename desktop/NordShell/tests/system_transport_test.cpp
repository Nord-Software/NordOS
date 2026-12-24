#include "core/system_transport.h"

#include <cstdlib>
#include <iostream>
#include <sys/mman.h>

using nord::shell::SystemTransport;
using Status = SystemTransport::ReceiveStatus;

void require(bool condition)
{
    if (!condition) {
        std::cerr << "System transport assertion failed\n";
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
            0, endpoints) == 0);
    }

    ~Channel()
    {
        ::close(endpoints[1]);
    }
};

void sendDescriptor(int socket, int fd, std::string_view packet)
{
    alignas(cmsghdr) char control[CMSG_SPACE(sizeof(int))]{};

    iovec data{
        const_cast<char*>(packet.data()),
        packet.size()
    };

    msghdr message{};
    message.msg_iov = &data;
    message.msg_iovlen = 1;
    message.msg_control = control;
    message.msg_controllen = sizeof(control);

    auto* header = CMSG_FIRSTHDR(&message);
    header->cmsg_level = SOL_SOCKET;
    header->cmsg_type = SCM_RIGHTS;
    header->cmsg_len = CMSG_LEN(sizeof(int));

    std::memcpy(CMSG_DATA(header), &fd, sizeof(fd));

    require(sendmsg(socket, &message, MSG_NOSIGNAL)
        == static_cast<ssize_t>(packet.size()));
}

int main()
{
    constexpr std::string_view marker =
        "NORD-USER-API-RESPONSE-FD/1";

    {
        Channel channel;
        SystemTransport transport(channel.endpoints[0]);

        require(fcntl(transport.fd(), F_GETFD) & FD_CLOEXEC);
        require(transport.receive().status == Status::Pending);

        require(transport.send("request"));

        char buffer[32]{};
        require(recv(channel.endpoints[1],
            buffer, sizeof(buffer), MSG_DONTWAIT) == 7);
        require(std::string_view(buffer, 7) == "request");

        require(send(channel.endpoints[1],
            "response", 8, MSG_NOSIGNAL) == 8);

        auto response = transport.receive();

        require(response.status == Status::Ready);
        require(response.packet == "response");

        require(!transport.send(""));
        require(!transport.send(std::string(65537, 'x')));

        require(shutdown(channel.endpoints[1], SHUT_WR) == 0);
        require(transport.receive().status == Status::Closed);
        require(transport.fd() == -1);
    }

    for (bool sealed : {true, false}) {
        Channel channel;
        SystemTransport transport(channel.endpoints[0]);

        int fd = memfd_create(
            "nord-response-test",
            MFD_CLOEXEC | MFD_ALLOW_SEALING);

        require(fd >= 0);

        std::string payload(128 * 1024, 'x');

        require(write(fd, payload.data(), payload.size())
            == static_cast<ssize_t>(payload.size()));

        if (sealed) {
            require(fcntl(fd, F_ADD_SEALS,
                F_SEAL_WRITE | F_SEAL_SHRINK
                | F_SEAL_GROW | F_SEAL_SEAL) == 0);
        }

        sendDescriptor(channel.endpoints[1], fd, marker);
        ::close(fd);

        auto response = transport.receive();

        if (sealed) {
            require(response.status == Status::Ready);
            require(response.packet == payload);
        } else {
            require(response.status == Status::Invalid);
            require(transport.fd() == -1);
        }
    }

    {
        Channel channel;
        SystemTransport transport(channel.endpoints[0]);

        require(send(channel.endpoints[1],
            marker.data(), marker.size(), MSG_NOSIGNAL)
            == static_cast<ssize_t>(marker.size()));

        require(transport.receive().status == Status::Invalid);
    }

    {
        Channel channel;
        SystemTransport transport(channel.endpoints[0]);

        int fd = open("/dev/null", O_RDONLY | O_CLOEXEC);
        require(fd >= 0);

        sendDescriptor(channel.endpoints[1], fd, "{}");
        ::close(fd);

        require(transport.receive().status == Status::Invalid);
    }

    {
        Channel channel;
        SystemTransport transport(channel.endpoints[0]);

        std::string oversized(65537, 'x');

        require(send(channel.endpoints[1],
            oversized.data(), oversized.size(), MSG_NOSIGNAL)
            == static_cast<ssize_t>(oversized.size()));

        require(transport.receive().status == Status::Invalid);
    }

    std::cout << "PASS: NordShell system API socket transport\n";
}
