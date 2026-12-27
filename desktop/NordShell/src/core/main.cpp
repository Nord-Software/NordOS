#include "ui/animation.h"
#include <cmath>
#include <chrono>
#include "components/dock.h"
#include "components/system_settings_pill.h"
#include "core/system_client.h"

#include <algorithm>
#include <charconv>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <string_view>

#include "ui/application.h"
#include "ui/keys.h"
#include "ui/theme.h"
#include "ui/trusted_connection.h"
#include "ui/window.h"

int main(int argc, char** argv)
{
    using namespace nord::ui;

    const bool probe =
        argc == 2 &&
        std::string_view(argv[1]) == "--probe-untrusted";

    int fd = -1;
    int systemFd = -1;
    int controlsFd = -1;

    if (!probe) {
        const auto parseFd = [](const char* text, int& descriptor) {
            const auto* end = text + std::strlen(text);
            const auto result = std::from_chars(text, end, descriptor);
            return result.ec == std::errc{} && result.ptr == end
                && descriptor >= 3
                && fcntl(descriptor, F_SETFD, FD_CLOEXEC) == 0;
        };

        if (argc < 2 || argc > 4 || !parseFd(argv[1], fd))
            return 1;
        if (argc >= 3 && (!parseFd(argv[2], systemFd) || systemFd == fd))
            return 1;
        if (argc == 4 && (!parseFd(argv[3], controlsFd)
            || controlsFd == fd || controlsFd == systemFd))
            return 1;
    }

    argc = 1;
    argv[1] = nullptr;

    Application app(argc, argv, Application::Platform::Wayland);
    app.setApplicationId("org.nordos.Shell");

    if (probe) {
        Window ordinary;

        if (ordinary.setDockRole("")) {
            std::fprintf(stderr, "FAIL: Untrusted dock role accepted\n");
            return 1;
        }

        std::puts("PASS: Ordinary client cannot acquire dock role");
        return 0;
    }

    auto trusted = TrustedConnection::fromFd(fd);

    if (!trusted || !trusted->hasShell()) {
        std::fprintf(stderr, "Trusted shell connection unavailable\n");
        return 1;
    }

    std::unique_ptr<nord::shell::SystemClient> systemClient;

    if (systemFd >= 0) {
        try {
            systemClient =
                std::make_unique<nord::shell::SystemClient>(
                    systemFd, app.loop());
        } catch (const std::exception& error) {
            std::fprintf(stderr,
                "System User API unavailable: %s\\n",
                error.what());
            return 1;
        }
    }

    std::unique_ptr<nord::shell::SystemClient> controlsClient;
    if (controlsFd >= 0) {
        try {
            controlsClient = std::make_unique<nord::shell::SystemClient>(
                controlsFd, app.loop());
        } catch (const std::exception& error) {
            std::fprintf(stderr, "System controls unavailable: %s\n",
                error.what());
        }
    }

    Window window(*trusted);

    if (!window.setDockRole("")) {
        std::fprintf(stderr, "Trusted dock role unavailable\n");
        return 1;
    }



    window.setTitle("Nord Dock");
    window.setUserResizable(false);
    window.setCastsShadow(false);

    window.setBackgroundColor(ColorRecipe(
        [](const ColorProvider&) {
            return Color::rgb(0x000000).withAlpha(0.0);
        }
    ));

    auto content =
        std::make_unique<nord::shell::DockView>(
            *trusted, window, systemClient.get());

    auto* dock = content.get();

    window.setContentView(std::move(content));

    constexpr double dockWidth = 96.0;

    double progress = 0.0;
    double animationStart = 0.0;
    double animationTarget = 0.0;

    int bufferWidth = -1;
    int bufferHeight = -1;

    int sentWidth = -1;
    int sentHeight = -1;
    int sentReservation = -1;
    bool sentExpanded = false;

    bool acquiredFocus = false;

    unsigned int animationFrames = 0;

    Animation transition(&window);

    transition.setEasing(
        Animation::Easing::InOutCubic);

    const auto updateGeometry = [&]() -> bool {
        const auto screens = app.screens();

        if (screens.empty())
            return false;

        auto screen = std::find_if(
            screens.begin(), screens.end(),
            [](const auto& candidate) {
                return candidate.primary;
            });

        if (screen == screens.end())
            screen = screens.begin();

        const double screenWidth =
            screen->geometry.width;

        const double height =
            screen->geometry.height;

        if (screenWidth <= 0 || height <= 0)
            return false;

        const int reservation = int(std::lround(
            std::min(dockWidth, screenWidth)));

        const int fullWidth = int(std::lround(
            std::min(screenWidth,
                std::clamp(
                    screenWidth * 0.70,
                    480.0,
                    1120.0))));

        const int logicalHeight =
            int(std::lround(height));

        // The buffer is always the expanded size.
        // No per-frame EGL surface resizing.
        if (fullWidth != bufferWidth
            || logicalHeight != bufferHeight) {

            window.resize({
                double(fullWidth),
                double(logicalHeight)
            });

            bufferWidth = fullWidth;
            bufferHeight = logicalHeight;
        }

        dock->setGridExtent(
            double(fullWidth - reservation));

        const int visibleWidth = int(std::lround(
            reservation
            + (fullWidth - reservation) * progress));

        const bool expanded =
            dock->expanded() || progress > 0.0;

        dock->setRevealWidth(double(visibleWidth));

        if (visibleWidth != sentWidth
            || logicalHeight != sentHeight
            || reservation != sentReservation
            || expanded != sentExpanded) {

            if (!window.setDockLayout(
                    reservation,
                    visibleWidth,
                    expanded))
                return false;

            // The reduced-transparency dock paints an opaque background.
            if (Theme::current().reduceTransparency)
                window.setBackgroundBlur({}, 0.);
            else
                window.setBackgroundBlur({
                    0, 0,
                    double(visibleWidth),
                    double(logicalHeight)
                }, 0);

            sentWidth = visibleWidth;
            sentHeight = logicalHeight;
            sentReservation = reservation;
            sentExpanded = expanded;
        }

        return true;
    };

    transition.onUpdate = [&](double value) {
        ++animationFrames;

        progress = std::clamp(
            animationStart
                + (animationTarget - animationStart)
                    * value,
            0.0, 1.0);

        updateGeometry();
    };

    transition.onFinished = [&] {
        progress = animationTarget;
        updateGeometry();

        if (!dock->expanded())
            dock->finishCollapse();

        std::printf(
            "Dock animation completed: %u frames\n",
            animationFrames);

        std::fflush(stdout);
    };

    dock->onExpansionChanged = [&](bool expanded) {
        transition.stop();

        animationFrames = 0;
        animationStart = progress;
        animationTarget = expanded ? 1.0 : 0.0;

        acquiredFocus =
            expanded && window.isActive();

        if (Theme::current().reduceMotion) {
            std::puts("Dock: reduced motion enabled");

            progress = animationTarget;
            updateGeometry();

            if (expanded)
                window.activateDesktop();
            else
                dock->finishCollapse();

            return;
        }

        const double remaining =
            std::abs(animationTarget - animationStart);

        if (remaining < 0.001) {
            progress = animationTarget;
            updateGeometry();

            if (!expanded)
                dock->finishCollapse();

            return;
        }

        updateGeometry();

        if (expanded)
            window.activateDesktop();

        // Deliberately visible initial timings.
        const double duration =
            expanded ? 350.0 : 250.0;

        transition.setDuration(
            std::chrono::milliseconds(
                int(std::max(
                    60.0,
                    duration * remaining))));

        std::printf(
            "Dock animation started: %s\n",
            expanded ? "expand" : "collapse");

        std::fflush(stdout);

        transition.start();
    };

    auto displaySubscription =
        app.screensChanged.connect([&] {
            updateGeometry();
        });

    window.onActiveChanged = [&] {
        if (!dock->expanded()) {
            acquiredFocus = false;
            return;
        }

        if (window.isActive()) {
            acquiredFocus = true;
        } else if (acquiredFocus) {
            acquiredFocus = false;
            dock->setExpanded(false);
        }
    };

    window.addShortcut(
        NoModifier,
        key::Escape,
        [&] {
            dock->setExpanded(false);
        });

    if (!updateGeometry()) {
        std::fprintf(stderr,
            "Expandable trusted Dock unavailable\n");
        return 1;
    }

    window.show();

    Window settingsWindow(*trusted);

    if (settingsWindow.setFloatingPanelRole("")) {
        settingsWindow.setTitle("Nord System Settings");
        settingsWindow.setUserResizable(false);
        settingsWindow.setCastsShadow(false);
        settingsWindow.setBackgroundColor(
            ColorRecipe([](const ColorProvider&) {
                return Color::rgb(0x000000).withAlpha(0.0);
            }));

        settingsWindow.setContentView(
            std::make_unique<nord::shell::SystemSettingsPill>(controlsClient.get()));

        settingsWindow.resize({240.0, 56.0});
        settingsWindow.show();

        std::puts("PASS: System Settings Pill ready");
    } else {
        std::fputs("WARNING: System Settings Pill unavailable\n", stderr);
    }

    std::puts("PASS: Fixed-buffer animated Dock ready");
    std::fflush(stdout);

    return app.run();
}
