#pragma once

#include <cerrno>
#include <array>
#include <cstring>
#include <cstdint>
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

        if (count == static_cast<ssize_t>(packet.size()))
            return true;

        if (count < 0
            && (errno == EAGAIN || errno == EWOULDBLOCK))
            return false;

        close();
        return false;
    }

    enum class ReceiveStatus {
        Ready,
        Pending,
        Closed,
        Invalid
    };

    struct Received {
        ReceiveStatus status;
        std::string packet;
    };

    Received receive()
    {
        if (m_fd < 0)
            return {ReceiveStatus::Closed, {}};

        std::array<char, maxPacketBytes> buffer{};
        alignas(cmsghdr) char control[
            CMSG_SPACE(sizeof(int) * 16)]{};

        iovec data{buffer.data(), buffer.size()};
        msghdr message{};

        message.msg_iov = &data;
        message.msg_iovlen = 1;
        message.msg_control = control;
        message.msg_controllen = sizeof(control);

        ssize_t count;

        do {
            count = recvmsg(
                m_fd, &message,
                MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
        } while (count < 0 && errno == EINTR);

        if (count < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK)
                return {ReceiveStatus::Pending, {}};

            close();
            return {ReceiveStatus::Invalid, {}};
        }

        int descriptor = -1;
        bool invalid = message.msg_flags
            & (MSG_TRUNC | MSG_CTRUNC);

        for (auto* header = CMSG_FIRSTHDR(&message);
             header;
             header = CMSG_NXTHDR(&message, header)) {

            if (header->cmsg_level != SOL_SOCKET
                || header->cmsg_type != SCM_RIGHTS
                || header->cmsg_len < CMSG_LEN(0)) {
                invalid = true;
                continue;
            }

            const auto bytes =
                header->cmsg_len - CMSG_LEN(0);

            if (bytes == 0 || bytes % sizeof(int))
                invalid = true;

            for (std::size_t offset = 0;
                 offset + sizeof(int) <= bytes;
                 offset += sizeof(int)) {

                int received;
                std::memcpy(
                    &received,
                    CMSG_DATA(header) + offset,
                    sizeof(received));

                if (descriptor >= 0) {
                    ::close(received);
                    invalid = true;
                } else {
                    descriptor = received;
                }
            }
        }

        struct Descriptor {
            int fd;
            ~Descriptor() {
                if (fd >= 0)
                    ::close(fd);
            }
        } owned{descriptor};

        if (invalid) {
            close();
            return {ReceiveStatus::Invalid, {}};
        }

        if (count == 0) {
            close();
            return {ReceiveStatus::Closed, {}};
        }

        std::string packet(
            buffer.data(), static_cast<std::size_t>(count));

        constexpr std::string_view marker =
            "NORD-USER-API-RESPONSE-FD/1";

        if (packet == marker && descriptor >= 0) {
            auto response = readSealedResponse(descriptor);

            if (response)
                return {
                    ReceiveStatus::Ready,
                    std::move(*response)
                };
        } else if (packet != marker && descriptor < 0) {
            return {
                ReceiveStatus::Ready,
                std::move(packet)
            };
        }

        close();
        return {ReceiveStatus::Invalid, {}};
    }

    void close()
    {
        if (m_fd >= 0)
            ::close(std::exchange(m_fd, -1));
    }

private:
    static std::optional<std::string> readSealedResponse(
        int descriptor)
    {
        constexpr std::size_t maxBytes = 32 * 1024 * 1024;

        constexpr int requiredSeals =
            F_SEAL_WRITE | F_SEAL_SHRINK
            | F_SEAL_GROW | F_SEAL_SEAL;

        const int seals = fcntl(descriptor, F_GET_SEALS);

        if (seals < 0
            || (seals & requiredSeals) != requiredSeals)
            return std::nullopt;

        struct stat metadata{};

        if (fstat(descriptor, &metadata) != 0
            || !S_ISREG(metadata.st_mode)
            || metadata.st_size <= 0
            || static_cast<uint64_t>(metadata.st_size)
                > maxBytes)
            return std::nullopt;

        std::string response(
            static_cast<std::size_t>(metadata.st_size),
            char{});

        std::size_t offset = 0;

        while (offset < response.size()) {
            const auto count = pread(
                descriptor,
                response.data() + offset,
                response.size() - offset,
                static_cast<off_t>(offset));

            if (count < 0 && errno == EINTR)
                continue;

            if (count <= 0)
                return std::nullopt;

            offset += static_cast<std::size_t>(count);
        }

        return response;
    }

    static constexpr std::size_t maxPacketBytes = 65536;
    int m_fd = -1;
};

} // namespace nord::shell
