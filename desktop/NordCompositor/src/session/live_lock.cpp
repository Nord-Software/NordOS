// SPDX-License-Identifier: BSD-3-Clause
// Shared SoftGlass session lock with private PAM authentication.
#include "session/live_lock.h"
#include "session/authorization_credential.h"
#include <cstring>
#include <fcntl.h>
#include "session/live_landscape.h"
#include "ui/bitmap_painter.h"
#include "base/event_loop.h"
#include "base/thread_pool.h"
#include "base/timer.h"
#include "input/xkb_tracker.h"
#include "scene/node.h"
#include "session/session_controller.h"
#include "toolkit/toolkit_host.h"
#include "ui/color_provider.h"
#include "ui/embedded_window.h"
#include "ui/label.h"
#include "ui/painter.h"
#include "ui/softglass_palette.h"
#include "ui/text_field.h"

#include <algorithm>
#include <array>
#include <optional>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <linux/input-event-codes.h>
#include <string_view>
#include <sys/epoll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <cstddef>
#include <unistd.h>
#include <utility>
#include <xkbcommon/xkbcommon.h>

namespace nord::session {
namespace {
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using Layers = std::array<ui::Bitmap, mountain::panes.size()>;
constexpr auto resourceRoot = "/ApplicationSpace/NordOS/System/Resources/Wallpapers/SoftGlass/";

// Pre-shaded, oversized resin profiles on separate depth planes. Draw the sky
// first, then project back to front. No desktop pixels enter the secure scene.
class Landscape final : public scene::Node
{
public:
    Landscape(const Layers &layers, const SecureContainer &secure, const SecureOutput &output,
              bool accelerated)
        : Node("live-landscape"), m_layers(layers), m_secure(secure),
          m_output(output.name), m_accelerated(accelerated)
    {
        setGeometry(output.bounds);
    }
    Content content() const override { return Content::Translucent; }
    void releaseRenderResources() override
    {
        for (auto &t : m_textures)
            t.reset();
        m_home.reset();
        m_composite.reset();
    }
    void returnHome() { m_returning = true; }

    bool occludesOutput(const render::Renderer &renderer) const override
    {
        // Avoid software-rasterizing the desktop and shield beneath an
        // opaque sky. Keep the shield for the blend into the still image.
        const auto &viewport = renderer.outputContext().logicalViewport;
        if (viewport.isEmpty() || !absoluteGeometry().contains(viewport)
            || !(m_accelerated ? bool(m_textures.back()) : bool(m_composite)))
            return false;
        if (!m_returning)
            return mountain::camera(m_elapsed).mix == 1.;
        if (renderer.frameTime < 0)
            return false;
        return mountain::camera(m_elapsed, m_secure.sample(renderer).wallpaperReturn).mix == 1.;
    }

    void render(render::Renderer &renderer) const override
    {
        Node::render(renderer);
        // An occluded shield cannot request its own next frame.
        if (m_returning ? m_secure.sample(renderer).wallpaperReturn < 1. : m_accelerated)
            notifyChanged();
    }
    void paint(render::Renderer &renderer, const base::Rect &bounds) const override
    {
        const auto cover = m_secure.sample(renderer);
        if (!m_returning) {
            const double now = renderer.frameTime >= 0 ? renderer.frameTime
                : std::chrono::duration<double, std::milli>(Clock::now().time_since_epoch()).count();
            if (!m_start)
                m_start = now;
            m_elapsed = std::max(m_elapsed, (now - *m_start) / 1000.);
        }
        const auto view = mountain::camera(m_elapsed, cover.wallpaperReturn);
        if (view.mix <= 0. || bounds.isEmpty())
            return; // The secure wallpaper below is already at the exact desktop crop.
        if (!m_accelerated) {
            paintSoftware(renderer, bounds, view);
            return;
        }
        for (int i = int(m_layers.size()) - 1; i >= 0; --i) {
            auto &texture = m_textures[i];
            const auto &image = m_layers[i];
            if (!texture)
                texture = renderer.createTexture(image.size(), image.constBits(), int(image.stride()),
                                                 render::PixelFormat::Bgra8888);
            if (!texture)
                continue;
            const auto r = mountain::project(mountain::panes[i], view, bounds.width(), bounds.height());
            renderer.drawTextureF(texture.get(), base::RectF(bounds.x()+r.x, bounds.y()+r.y,
                                                               r.width, r.height), 1.f);
        }
        // Only match the last few pixels of refraction and lighting. Fading
        // each pane separately would expose duplicate silhouettes behind it.
        if (view.mix < 1.) {
            if (!m_home) {
                const auto image = m_secure.wallpaperImage(m_output);
                if (!image.isNull())
                    m_home = renderer.createTexture(image.size(), image.constBits(), int(image.stride()),
                        image.format() == ui::Bitmap::Format::Argb32Premultiplied
                            ? render::PixelFormat::Bgra8888 : render::PixelFormat::Rgba8888);
            }
            if (m_home)
                renderer.drawTexture(m_home.get(), bounds, float(1. - view.mix));
        }
    }
private:
    // On a software GPU flatten the depth planes into one small upload.
    void paintSoftware(render::Renderer &renderer, const base::Rect &bounds,
                       const mountain::View &view) const
    {
        const double scale = std::min({1., 720. / bounds.width(), 480. / bounds.height()});
        const int width = std::max(1, int(std::round(bounds.width()*scale)));
        const int height = std::max(1, int(std::round(bounds.height()*scale)));
        ui::Bitmap frame(width, height, ui::Bitmap::Format::Argb32Premultiplied);
        {
            ui::BitmapPainter painter(frame);
            for (int i = int(m_layers.size()) - 1; i >= 0; --i) {
                const auto r = mountain::project(mountain::panes[i], view, width, height);
                painter.drawBitmap(base::RectF(r.x, r.y, r.width, r.height), m_layers[i]);
            }
        }
        if (!m_composite || !renderer.updateTexture(m_composite.get(), frame.constBits(),
                                                    int(frame.stride()), render::PixelFormat::Bgra8888))
            m_composite = renderer.createTexture(frame.size(), frame.constBits(), int(frame.stride()),
                                                 render::PixelFormat::Bgra8888);
        if (m_composite)
            renderer.drawTexture(m_composite.get(), bounds, float(view.mix));
        else
            renderer.fillRect(bounds, {0, 0, 0, 1});
    }
    const Layers &m_layers;
    const SecureContainer &m_secure;
    const std::string m_output;
    const bool m_accelerated;
    mutable std::array<std::unique_ptr<render::Texture>, mountain::panes.size()> m_textures;
    mutable std::unique_ptr<render::Texture> m_home, m_composite;
    mutable std::optional<double> m_start;
    mutable double m_elapsed = 0.;
    bool m_returning = false;
};

class UserTile final : public ui::View
{
    void paint(ui::Painter &painter) override
    {
        const auto &theme = ui::Theme::current();
        const auto c = ui::softGlassColors(theme.palette.value_or(ui::SoftGlassPalette::Boreal),
                                            theme.darkMode);
        const double x = localRect().width / 2.;
        painter.drawSmoothRectangle({0, 48, 2*x, 176}, 28, c.surface, 1.5, c.rim);
        painter.drawSmoothRectangle({x-46, 2, 92, 92}, 46, c.pigment, 3, c.rim);
        painter.drawSmoothRectangle({x-15, 19, 30, 30}, 15, c.paper);
        painter.drawSmoothRectangle({x-27, 54, 54, 20}, 10, c.paper);
        const double button = 2*x - 48;
        painter.drawSmoothRectangle({button-19, 138, 38, 38}, 19, c.emission, 1, c.pigment);
        painter.drawLine({button-9,157}, {button+8,157}, c.ink, 2);
        painter.drawLine({button+1,150}, {button+8,157}, c.ink, 2);
        painter.drawLine({button+1,164}, {button+8,157}, c.ink, 2);
    }
};

class Prompt final : public scene::Node
{
public:
    Prompt(int width, double scale, const SecureContainer &secure)
        : Node("live-unlock"), m_secure(secure)
    {
        setExcludedFromCapture(true);
        toolkit::application();
        m_window = std::make_unique<ui::EmbeddedWindow>();
        auto content = std::make_unique<UserTile>();
        const char *account = std::getenv("NORD_SESSION_ACCOUNT");
        auto *name = content->addChild<ui::Label>(
            account ? account : "NordOS User"
        );
        name->setTextAlignment(ui::Label::TextAlignment::Center);
        name->setFontSize(21);
        name->setWeight(600);
        name->setGeometry({0, 98, double(width), 28});
        m_field = content->addChild<ui::TextField>();
        m_field->setEchoMode(ui::TextField::EchoMode::Password);
        m_field->setPlaceholder("Password");
        m_field->setHorizontallyCentered(true);
        m_field->setClipboardEnabled(false);
        m_field->setContextMenuEnabled(false);
        m_field->setSelectByMouse(false);
        m_field->setCursorFlashTime(600000);
        m_field->setGeometry({24, 135, double(width-100), 44});
        m_status = content->addChild<ui::Label>();
        m_status->setTextAlignment(ui::Label::TextAlignment::Center);
        m_status->setGeometry({6, 182, double(width-12), 30});
        m_status->setFontSize(14);
        m_window->setContentView(std::move(content));
        m_window->setScale(scale);
        m_window->setSize({double(width), 226});
        m_window->setActive(true);
        m_window->setKeyboardFocus(true);
        m_field->setFocus();
        m_texture = std::make_unique<toolkit::PanelTexture>(m_window.get());
        m_window->onRenderRequested = [this] { m_dirty = true; notifyChanged(); };
        update(0, false);
    }

    ~Prompt() override
    {
        m_window->onRenderRequested = {};
        m_texture.reset();
        toolkit::destroyWindow(m_window);
    }
    void update(size_t count, bool wrong, bool pending = false)
    {
        m_field->setText(std::string(count, 'x'));
        m_status->setText(
            pending ? "Authenticating..." :
            wrong ? "Authentication failed. Try again." :
            "Press Enter to unlock"
        );
        m_dirty = true;
        notifyChanged();
    }
    bool submitAt(const base::PointF &p) const
    {
        const auto rect = absoluteGeometry();
        const double x = p.x() - rect.x(), y = p.y() - rect.y();
        return x >= rect.width()-72 && x < rect.width()-24 && y >= 135 && y < 179;
    }
    Content content() const override { return Content::Translucent; }
    void releaseRenderResources() override { m_texture->releaseRenderResources(); }
    void paint(render::Renderer &renderer, const base::Rect &bounds) const override
    {
        const auto progress = m_secure.sample(renderer).wallpaperReturn;
        const float alpha = float(1. - mountain::ease(11. * progress));
        if (alpha > 0) {
            if (auto *texture = m_texture->texture(renderer, std::exchange(m_dirty, false)))
                renderer.drawTexture(texture, bounds, alpha);
        }
    }
private:
    const SecureContainer &m_secure;
    std::unique_ptr<ui::EmbeddedWindow> m_window;
    std::unique_ptr<toolkit::PanelTexture> m_texture;
    ui::TextField *m_field = nullptr;
    ui::Label *m_status = nullptr;
    mutable bool m_dirty = true;
};

class LiveLock final : public SessionObserver, public input::EventSink
{
public:
    LiveLock(SessionController &session, const input::XkbTracker &keyboard, base::EventLoop &loop, int fd, bool accelerated)
        : m_session(session), m_secure(*session.secureContainer()), m_keyboard(keyboard),
          m_loop(loop), m_fd(fd), m_timer(&loop), m_hide(&loop),
          m_animate(!ui::Theme::current().reduceMotion), m_accelerated(accelerated)
    {

        m_session.addObserver(this);
        m_session.setAuthInput(this);
        if (const char* value = std::getenv("NORD_SESSION_LOCK_FD")) {
            const std::string_view number(value);
            int candidate = -1;
            const auto [end, error] = std::from_chars(
                number.begin(), number.end(), candidate);

            int type = 0;
            socklen_t length = sizeof(type);
            struct ucred peer {};

            if (error == std::errc()
                && end == number.end()
                && candidate >= 3
                && candidate != fd
                && getsockopt(candidate, SOL_SOCKET, SO_TYPE,
                              &type, &length) == 0
                && type == SOCK_SEQPACKET) {

                length = sizeof(peer);

                if (getsockopt(candidate, SOL_SOCKET, SO_PEERCRED,
                               &peer, &length) == 0
                    && peer.uid == 0
                    && fcntl(candidate, F_SETFD, FD_CLOEXEC) == 0) {

                    m_lockFd = candidate;
                    m_lockWatch = loop.watch(
                        m_lockFd, EPOLLIN | EPOLLHUP | EPOLLERR,
                        [this](uint32_t events) {
                            if (events & (EPOLLHUP | EPOLLERR)) {
                                m_loop.unwatch(
                                    std::exchange(m_lockWatch, 0));
                                close(std::exchange(m_lockFd, -1));
                                return;
                            }

                            char message[16] {};
                            const auto count = recv(
                                m_lockFd, message, sizeof(message),
                                MSG_DONTWAIT | MSG_TRUNC);

                            if (count != 4 ||
                                std::string_view(message, 4) != "LOCK")
                                return;

                            const bool accepted =
                                m_session.state() == SessionState::Locked
                                || m_session.state() == SessionState::Locking
                                || (m_session.state() == SessionState::Active
                                    && m_session.requestLock());

                            const char* reply = accepted ? "OK" : "NO";
                            send(m_lockFd, reply, 2,
                                 MSG_DONTWAIT | MSG_NOSIGNAL);
                        });
                }
            }
        }

        m_watch = loop.watch(fd, EPOLLIN | EPOLLHUP | EPOLLERR,
            [this](uint32_t events) {
                char reply[16];
                const auto size = recv(m_fd, reply, sizeof reply,
                                       MSG_DONTWAIT | MSG_TRUNC);

                if (size < 0 && (errno == EAGAIN || errno == EINTR)
                    && !(events & (EPOLLHUP | EPOLLERR)))
                    return;

                const bool approved = m_pending && !m_discardResponse && size == 2
                    && std::string_view(reply, 2) == "OK"
                    && !(events & (EPOLLHUP | EPOLLERR));

                const bool discarded = m_pending && m_discardResponse
                    && ((size == 2 && std::string_view(reply, 2) == "OK")
                        || (size == 6 && std::string_view(reply, 6) == "DENIED"))
                    && !(events & (EPOLLHUP | EPOLLERR));

                const bool denied = m_pending && size == 6
                    && std::string_view(reply, 6) == "DENIED"
                    && !(events & (EPOLLHUP | EPOLLERR));

                m_pending = false;
                m_discardResponse = false;
                reset();

                if (!approved && !denied && !discarded) {
                    m_loop.unwatch(std::exchange(m_watch, 0));
                    close(std::exchange(m_fd, -1));
                }

                if (approved && m_session.state() == SessionState::Locked)
                    m_session.requestUnlock();
                else if (m_prompt) {
                    m_prompt->update(0, true);
                    m_hide.start(25s);
                }
            });
        m_timer.onTimeout = [this] {
            for (auto *view : m_views)
                view->notifyChanged();
        };
        m_hide.setSingleShot(true);
        m_hide.onTimeout = [this] { hide(); };
        if (!m_animate)
            return;
        m_loader = base::ThreadPool::global().run([accelerated] {
            Layers result;
            for (size_t i = 0; i < result.size(); ++i) {
                auto &image = result[i];
                image = ui::Bitmap::decodeFile(resourceRoot + std::to_string(i) + ".png")
                            .converted(ui::Bitmap::Format::Argb32Premultiplied);
                if (!accelerated && !image.isNull())
                    image = image.scaled(image.width()/2, image.height()/2);
            }
            return result;
        }, [this](Layers result) {
            m_layers = std::move(result);
            if (m_session.state() == SessionState::Locked)
                startMotion();
        });
    }
    ~LiveLock() override
    {
        if (m_lockWatch)
            m_loop.unwatch(m_lockWatch);
        if (m_lockFd >= 0)
            close(m_lockFd);

        m_session.removeObserver(this);
        m_session.setAuthInput(nullptr);
        if (m_watch)
            m_loop.unwatch(m_watch);
        if (m_fd >= 0)
            close(m_fd);
        clear();
    }
    void onSessionStateChanged(SessionState state) override
    {
        if (m_pending)
            m_discardResponse = true;
        reset();

        if (state == SessionState::Locking && (!m_animate || !m_accelerated))
            m_secure.finishTransition();
        if (state == SessionState::Unlocking) {
            m_timer.stop();
            m_hide.stop();
            reset();
            if (!m_views.empty() && !ui::Theme::current().reduceMotion) {
                for (auto *view : m_views)
                    view->returnHome();
                m_secure.setWallpaperReturnDuration(int(mountain::arrival * 1000));
            } else {
                hide();
                if (!m_animate || !m_accelerated)
                    m_secure.finishTransition();
            }
            return;
        }
        clear();
        if (state == SessionState::Locked)
            rebuild();
    }
    void onSessionOutputsChanged() override
    {
        clear();
        if (m_session.state() == SessionState::Locked)
            rebuild();
    }
    bool onKey(input::Timestamp, uint32_t code, bool pressed) override
    {
        if (!pressed || m_session.state() != SessionState::Locked || !m_prompt)
            return true;
        if (m_pending)
            return true;
        wake();
        if (code == KEY_ESC) {
            hide();
            return true;
        }
        if (code == KEY_ENTER || code == KEY_KPENTER) {
            submit();
            return true;
        }
        if (code == KEY_BACKSPACE) {
            m_credential.backspace();
        } else {
            if (m_credential.append(m_keyboard.keysym(code))
                    == AuthorizationCredential::Input::Overflow) {
                m_prompt->update(0, true);
                return true;
            }
        }
        m_prompt->update(m_credential.characters(), false);
        return true;
    }
    bool onPointerButton(input::Timestamp, const base::PointF &p, uint32_t button, bool pressed) override
    {
        if (pressed && button == BTN_LEFT && m_session.state() == SessionState::Locked && m_prompt) {
            const bool confirm = m_prompt->isVisible() && m_prompt->submitAt(p);
            wake();
            if (confirm)
                submit();
        }
        return true;
    }
private:
    void submit()
    {
        if (m_pending || m_fd < 0 || !m_credential.characters())
            return;

        int pair[2];
        if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair) != 0) {
            reset();
            m_prompt->update(0, true);
            return;
        }

        bool sent = m_credential.sendTo(pair[0]);
        close(pair[0]);

        if (sent) {
            char request[] = "AUTH";
            iovec part {request, 4};

            alignas(cmsghdr)
                unsigned char control[CMSG_SPACE(sizeof(int))] {};

            msghdr message {};
            message.msg_iov = &part;
            message.msg_iovlen = 1;
            message.msg_control = control;
            message.msg_controllen = sizeof(control);

            auto *header = CMSG_FIRSTHDR(&message);
            header->cmsg_level = SOL_SOCKET;
            header->cmsg_type = SCM_RIGHTS;
            header->cmsg_len = CMSG_LEN(sizeof(int));

            std::memcpy(CMSG_DATA(header), &pair[1], sizeof(int));

            sent = sendmsg(m_fd, &message,
                           MSG_NOSIGNAL | MSG_DONTWAIT) == 4;
        }

        close(pair[1]);
        reset();
        m_pending = sent;
        m_discardResponse = false;
        m_prompt->update(0, !sent, sent);
        if (sent)
            m_hide.stop();
    }

    void reset()
    {
        m_credential.clear();
    }
    void wake()
    {
        m_prompt->setVisible(true);
        if (!m_pending)
            m_hide.start(25s);
    }
    void hide()
    {
        if (m_pending)
            m_discardResponse = true;
        m_hide.stop();
        reset();
        if (m_prompt) {
            m_prompt->update(0, false);
            m_prompt->setVisible(false);
        }
    }
    void clear()
    {
        hide();
        m_timer.stop();
        if (m_root)
            m_secure.authContainer()->removeChild(m_root);
        m_root = nullptr;
        m_prompt = nullptr;
        m_views.clear();
    }
    void startMotion()
    {
        if (!m_root || !m_views.empty() || ui::Theme::current().reduceMotion
            || std::any_of(m_layers.begin(), m_layers.end(), [](const auto &l){return l.isNull();}))
            return;
        // One fitted landscape per display, below the password control.
        for (const auto &output : m_secure.outputs()) {
            auto view = std::make_unique<Landscape>(m_layers, m_secure, output, m_accelerated);
            m_views.push_back(view.get());
            m_root->addChild(std::move(view));
        }
        if (m_prompt)
            m_root->raise(m_prompt);
        if (!m_accelerated)
            m_timer.start(100ms);
    }
    void rebuild()
    {
        const auto &outputs = m_secure.outputs();
        if (outputs.empty())
            return;
        m_root = m_secure.authContainer()->addChild(std::make_unique<scene::Node>("live-lock"));
        const auto it = std::find_if(outputs.begin(), outputs.end(), [](const auto &o){return o.primary;});
        const auto &out = it == outputs.end() ? outputs.front() : *it;
        const int width = std::clamp(out.bounds.width()-24, 260, 350);
        auto prompt = std::make_unique<Prompt>(width, out.scale, m_secure);
        prompt->setGeometry(base::Rect(out.bounds.x()+(out.bounds.width()-width)/2,
                                       out.bounds.y()+(out.bounds.height()-226)/2, width, 226));
        m_prompt = prompt.get();
        m_prompt->setVisible(false);
        m_root->addChild(std::move(prompt));
        startMotion();
    }
    SessionController &m_session;
    SecureContainer &m_secure;
    const input::XkbTracker &m_keyboard;
    base::EventLoop &m_loop;
    int m_fd;
    int m_watch = 0;

    int m_lockFd = -1;
    int m_lockWatch = 0;
    base::Timer m_timer, m_hide;
    const bool m_animate, m_accelerated;
    Layers m_layers;
    base::Job m_loader;
    scene::Node *m_root = nullptr;
    Prompt *m_prompt = nullptr;
    std::vector<Landscape *> m_views;
    AuthorizationCredential m_credential;
    bool m_pending = false;
    bool m_discardResponse = false;
};
} // namespace

std::unique_ptr<SessionObserver> installLiveLock(SessionController &session,
                                                const input::XkbTracker &keyboard, base::EventLoop &loop,
                                                bool accelerated)
{
    const char *value = std::getenv("NORD_SESSION_AUTH_FD");

    if (!value || !session.secureContainer())
        return {};

    const std::string_view number(value);
    int fd = -1;

    auto [end, error] = std::from_chars(
        number.begin(), number.end(), fd
    );

    if (error != std::errc() || end != number.end() || fd < 3)
        return {};

    int type = 0;
    socklen_t length = sizeof(type);

    if (getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &length) != 0
        || type != SOCK_SEQPACKET)
        return {};

    sockaddr_un address {};
    length = sizeof(address);

    if (getpeername(fd, reinterpret_cast<sockaddr *>(&address),
                    &length) != 0
        || address.sun_family != AF_UNIX
        || length != offsetof(sockaddr_un, sun_path))
        return {};

    struct ucred peer {};
    length = sizeof(peer);

    if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &length) != 0
        || peer.uid != 0)
        return {};

    if (fcntl(fd, F_SETFD, FD_CLOEXEC) != 0)
        return {};

    // Explicit opt-in during authentication validation.
    std::ifstream cmdline("/proc/cmdline");
    bool enabled = false;

    for (std::string word; cmdline >> word;)
        enabled |= word == "nord.session-authentication";

    if (!enabled)
        return {};

    return std::make_unique<LiveLock>(
        session, keyboard, loop, fd, accelerated
    );
}
} // namespace nord::session
