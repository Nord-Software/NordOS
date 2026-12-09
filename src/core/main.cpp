#include "components/dock.h"

#include <algorithm>
#include <charconv>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <string_view>

#include "ui/application.h"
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

    if (!probe) {
        if (argc != 2)
            return 1;

        const char* end = argv[1] + std::strlen(argv[1]);
        const auto result = std::from_chars(argv[1], end, fd);

        if (result.ec != std::errc{} || result.ptr != end
            || fd < 3
            || fcntl(fd, F_SETFD, FD_CLOEXEC) < 0)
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

    Window window(*trusted);

    if (!window.setDockRole("")) {
        std::fprintf(stderr, "Trusted dock role unavailable\n");
        return 1;
    }

    window.setTitle("Nord Dock");
    constexpr double dockWidth = 96.0;

    const auto resizeDock = [&] {
        const auto screens = app.screens();

        if (screens.empty())
            return;

        auto screen = std::find_if(
            screens.begin(), screens.end(),
            [](const auto& candidate) {
                return candidate.primary;
            });

        if (screen == screens.end())
            screen = screens.begin();

        const double height = screen->geometry.height;

        if (height <= 0)
            return;

        window.resize({dockWidth, height});

        window.setBackgroundBlur(
            {0, 0, dockWidth, height}, 14);
    };

    resizeDock();

    auto displaySubscription =
        app.screensChanged.connect(resizeDock);
    window.setUserResizable(false);

    window.setBackgroundColor(ColorRecipe(
        [](const ColorProvider&) {
            const auto& theme = Theme::current();

            return theme.background.withAlpha(
                theme.reduceTransparency ? 1.0 : 0.65
            );
        }
    ));

    window.setBackgroundBlur({0, 0, 160, 360}, 14);

    window.setContentView(
        nord::shell::createDockPreview()
    );

    window.show();

    std::puts("PASS: Trusted Nord Dock requested");

    return app.run();
}
