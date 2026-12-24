#pragma once

#include <cerrno>
#include <fcntl.h>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>

#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

namespace nord::shell {

class SystemTransport final
{
public:
    explicit SystemTransport(int fd) : m_fd(fd)
    {
        int type = 0;
        socklen_t length = sizeof(type);
        sockaddr_un address{};
        socklen_t addressLength = sizeof(address);

        if (fd < 3
            || getsockopt(fd, SOL_SOCKET, SO_TYPE,
                &type, &length) != 0
            || type != SOCK_SEQPACKET
            || getpeername(fd,
                reinterpret_cast<sockaddr*>(&address),
                &addressLength) != 0
            || address.sun_family != AF_UNIX
            || fcntl(fd, F_SETFD, FD_CLOEXEC) == -1) {
            close();
            throw std::runtime_error(
                "Invalid system API channel");
        }
    }

    ~SystemTransport() { close(); }

    SystemTransport(const SystemTransport&) = delete;
    SystemTransport& operator=(const SystemTransport&) = delete;

    int fd() const { return m_fd; }

    bool send(std::string_view packet)
    {
        if (m_fd < 0 || packet.empty()
            || packet.size() > maxPacketBytes)
            return false;

        ssize_t count;

        do {
            count = ::send(
                m_fd, packet.data(), packet.size(),
                MSG_NOSIGNAL | MSG_DONTWAIT);
        } while (count < 0 && errno == EINTR);

        return count == static_cast<ssize_t>(packet.size());
    }

    void close()
    {
        if (m_fd >= 0)
            ::close(std::exchange(m_fd, -1));
    }

private:
    static constexpr std::size_t maxPacketBytes = 65536;
    int m_fd = -1;
};

} // namespace nord::shell
