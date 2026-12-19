// SPDX-License-Identifier: BSD-3-Clause
#include "session/authorization_broker.h"

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstring>
#include <sys/epoll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <vector>

#include "base/event_loop.h"
#include "core/logging.h"
#include "session/session_controller.h"

namespace nord::session {
namespace {

bool privateSocket(int fd, int expectedType)
{
    ucred peer {};
    socklen_t length = sizeof(peer);
    if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &length) != 0
        || length != sizeof(peer) || peer.uid != 0)
        return false;

    int type = 0;
    length = sizeof(type);
    if (getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &length) != 0 || type != expectedType)
        return false;

    sockaddr_un address {};
    for (auto query : {getsockname, getpeername}) {
        length = sizeof(address);
        if (query(fd, reinterpret_cast<sockaddr *>(&address), &length) != 0
            || address.sun_family != AF_UNIX || length != offsetof(sockaddr_un, sun_path))
            return false;
    }
    return true;
}

// Take ownership of every delivered descriptor even on a rejected packet.
bool receiveCredential(msghdr &message, ScopedFd &credential)
{
    bool valid = !(message.msg_flags & (MSG_TRUNC | MSG_CTRUNC));
    for (auto *header = CMSG_FIRSTHDR(&message); header; header = CMSG_NXTHDR(&message, header)) {
        if (header->cmsg_level != SOL_SOCKET || header->cmsg_type != SCM_RIGHTS) {
            valid = false;
            continue;
        }
        const size_t count = (header->cmsg_len - CMSG_LEN(0)) / sizeof(int);
        for (size_t i = 0; i < count; ++i) {
            int fd = -1;
            std::memcpy(&fd, CMSG_DATA(header) + i * sizeof(int), sizeof(fd));
            if (credential.isValid())
                valid = false;
            credential.reset(fd);
        }
    }
    return valid;
}

} // namespace

AuthorizationBroker::AuthorizationBroker(ScopedFd channel, bool preview, SessionController &session,
                                         const input::XkbTracker &keyboard, base::EventLoop &loop)
    : m_channel(std::move(channel))
    , m_preview(preview)
    , m_session(session)
    , m_keyboard(keyboard)
    , m_loop(loop)
    , m_timeout(&loop)
{
}

AuthorizationBroker::~AuthorizationBroker()
{
    disconnect();
}

bool AuthorizationBroker::start()
{
    if (!privateSocket(m_channel.get(), SOCK_SEQPACKET) || !m_session.secureContainer())
        return false;

    m_timeout.setSingleShot(true);
    m_timeout.onTimeout = [this] {
        CF_INFO(cfWayland) << "Authorization request timed out";
        respond(false);
    };
    m_watch = m_loop.watch(m_channel.get(), EPOLLIN, [this](uint32_t events) {
        if (events & (EPOLLERR | EPOLLHUP))
            disconnect();
        else
            receive();
    });
    if (!m_watch)
        return false;

    // Retire a panel after its input handler returns, never inside a button callback.
    m_prepare = m_loop.addPrepareHook([this] { checkDecision(); });
    CF_INFO(cfWayland) << "Private root authorization channel connected";
    return true;
}

void AuthorizationBroker::receive()
{
    std::array<char, kMaxAuthorizationPacket> packet {};
    alignas(cmsghdr) char control[CMSG_SPACE(sizeof(int))] {};
    iovec data {packet.data(), packet.size()};
    msghdr message {};
    message.msg_iov = &data;
    message.msg_iovlen = 1;
    message.msg_control = control;
    message.msg_controllen = sizeof(control);
    const auto length = recvmsg(m_channel.get(), &message, MSG_CMSG_CLOEXEC | MSG_DONTWAIT);
    if (length < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR))
        return;

    ScopedFd credential;
    if (length < 0 || !receiveCredential(message, credential) || !length || m_pending) {
        disconnect();
        return;
    }

    auto request = decodeAuthorization(std::string_view(packet.data(), size_t(length)), m_preview);
    if (!request || (m_preview ? credential.isValid()
                              : !privateSocket(credential.get(), SOCK_STREAM))) {
        disconnect();
        return;
    }
    m_response = std::move(request->response);
    if (m_session.state() != SessionState::Active) {
        respond(false);
        return;
    }
    auto *secure = m_session.secureContainer();
    secure->setAuthorizationRequest(std::move(request->details), &m_keyboard);
    m_credential = std::move(credential);
    m_pending = m_session.beginAuthorization(m_preview);
    if (!m_pending || !secure->hasAuthorizationPanel()) {
        CF_INFO(cfWayland) << "Authorization could not create a protected panel";
        respond(false);
        return;
    }
    m_deadline = std::chrono::steady_clock::now() + kTimeout;
    m_timeout.start(kTimeout);
    CF_INFO(cfWayland) << "Private authorization request displayed";
}

void AuthorizationBroker::checkDecision()
{
    if (!m_pending)
        return;
    auto *secure = m_session.secureContainer();
    if (!m_session.authorizing()) {
        CF_INFO(cfWayland) << "Authorization interrupted by a session change";
        respond(false);
    } else if (!secure->hasAuthorizationPanel()) {
        CF_INFO(cfWayland) << "Authorization lost the protected panel";
        respond(false);
    } else if (std::chrono::steady_clock::now() >= m_deadline) {
        CF_INFO(cfWayland) << "Authorization deadline reached";
        respond(false);
    } else if (auto decision = secure->takeAuthorizationDecision()) {
        if (!*decision)
            CF_INFO(cfWayland) << "Authorization cancelled from the protected panel";
        respond(*decision);
    }
}

void AuthorizationBroker::respond(bool accepted)
{
    if (accepted && !m_preview)
        accepted = m_session.secureContainer()->sendCredential(m_credential.get());
    m_response += accepted ? (m_preview ? "approved" : "submitted") : "cancelled";
    finish();
    if (send(m_channel.get(), m_response.data(), m_response.size(), MSG_NOSIGNAL | MSG_DONTWAIT)
        != static_cast<ssize_t>(m_response.size()))
        disconnect();
}

void AuthorizationBroker::finish()
{
    m_timeout.stop();
    m_credential.reset();
    if (m_pending)
        m_session.endAuthorization();
    m_pending = false;
}

void AuthorizationBroker::disconnect()
{
    finish();
    if (m_watch)
        m_loop.unwatch(std::exchange(m_watch, 0));
    if (m_prepare)
        m_loop.removePrepareHook(std::exchange(m_prepare, 0));
    m_channel.reset();
}

} // namespace nord::session
