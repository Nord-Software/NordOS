#include "components/dock.h"

#include "ui/application.h"
#include "ui/theme.h"
#include "ui/window.h"

int main(int argc, char** argv)
{
    using namespace nord::ui;

    Application app(argc, argv, Application::Platform::Wayland);
    app.setApplicationId("org.nordos.Shell");

    Window window;

    window.setTitle("Nord Shell - Development Preview");
    window.resize({160, 360});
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

    return app.run();
}
