#pragma once

#include <functional>
#include <algorithm>
#include <utility>
#include <string>

#include "ui/view.h"
#include "ui/icon.h"
#include <filesystem>
#include "ui/theme.h"
#include "ui/painter.h"
#include "ui/softglass_material.h"

namespace nord::shell {

enum class DockState {
    Closed,
    Running,
    Minimized,
    Focused
};

enum class DockGlyph {
    Mountain,
    Write,
    Gallery,
    Window
};

class DockItem final : public ui::View
{
public:
    DockItem(
        std::string name,
        DockGlyph glyph,
        ui::Color accent,
        DockState state = DockState::Closed)
        : m_name(std::move(name))
        , m_glyph(glyph)
        , m_accent(accent)
        , m_state(state)
    {
        setName(m_name);
        setToolTip(m_name);
    }

    ui::SizeF sizeHint() const override
    {
        return {72, 72};
    }

    bool acceptsPointer() const override
    {
        return true;
    }

    void setApplicationName(const std::string& name)
    {
        m_name = name;
    }

    void setApplicationIcon(const std::string& icon)
    {
        if (m_iconName == icon)
            return;

        if (m_icon) {
            takeChild(m_icon);
            m_icon = nullptr;
        }

        m_iconName = icon;

        if (!icon.empty()) {
            try {
                auto* artwork = addChild<ui::ThemeIcon>(icon, 32.);

                if (artwork->path().empty())
                    takeChild(artwork);
                else
                    m_icon = artwork;
            } catch (const std::filesystem::filesystem_error&) {
                // Retain the built-in glyph if artwork is unavailable.
            }
        }

        requestLayout();
        requestPaint();
    }

    DockState state() const
    {
        return m_state;
    }

    void setState(DockState state)
    {
        if (m_state == state)
            return;

        m_state = state;
        requestPaint();
    }

    void setApplicationState(DockState state, const std::string& status, bool enabled = true)
    {
        m_live = true;
        setState(state);
        m_launchEnabled = enabled;
        setEnabled(enabled || bool(onContextRequested));
        setOpacity(enabled ? 1. : 0.55);
        setName(m_name + ", " + status);
        setToolTip(m_name + " - " + status);
    }

    void setWindowCount(std::size_t count)
    {
        if (count != m_windowCount) {
            m_windowCount = count;
            requestPaint();
        }
    }

    std::function<void(bool cycle)> onClicked;
    std::function<void(ui::PointF)> onContextRequested;

protected:
    void layout() override
    {
        if (m_icon) {
            const auto bounds = localRect();
            m_icon->setGeometry({
                (bounds.width - 32.) / 2.,
                (bounds.height - 32.) / 2.,
                32., 32.
            });
        }
    }

    void paint(ui::Painter& painter) override
    {
        using namespace ui;

        const auto& theme = Theme::current();
        const auto bounds = localRect();

        const double size =
            std::min(bounds.width, bounds.height) - 8;

        if (size < 16)
            return;

        const double compression = m_pressed ? 2.0 : 0.0;

        RectF shell{
            (bounds.width - size) / 2 + compression,
            (bounds.height - size) / 2 + compression,
            size - compression * 2,
            size - compression * 2
        };

        const double radius = shell.width * 0.30;

        double light = 0.0;
        auto material = SoftGlassMaterial::Inset;

        switch (m_state) {
        case DockState::Closed:
            light = 0.0;
            material = SoftGlassMaterial::Inset;
            break;

        case DockState::Running:
            light = 0.42;
            material = SoftGlassMaterial::Resin;
            break;

        case DockState::Minimized:
            light = 0.26;
            material = SoftGlassMaterial::Resin;
            break;

        case DockState::Focused:
            light = 1.0;
            material = SoftGlassMaterial::Engaged;
            break;
        }

        if (m_hovered)
            light = std::min(1.0, light + 0.13);

        if (m_pressed)
            light *= 0.78;

        // Light emitted through the acrylic shoulder.
        if (light > 0.15 && !theme.reduceTransparency) {
            painter.drawOuterShadow(
                shell,
                radius,
                Corners::Circular,
                1.6,
                m_accent.withAlpha(light * 0.40));
        }

        // Shared native SoftGlass material.
        paintSoftGlassMaterial(
            painter,
            shell,
            radius,
            material,
            theme);

        // Apply application-specific pigment without
        // changing the icon's identity.
        painter.save();
        painter.clipRoundedRect(shell, radius);

        if (m_state == DockState::Closed) {
            const auto shade = theme.darkMode
                ? Color::rgb(0x07131B)
                : Color::rgb(0x425566);

            painter.fillRoundedRect(
                shell,
                radius,
                LinearGradient::vertical(
                    shell,
                    shade.withAlpha(0.06),
                    shade.withAlpha(0.30)));
        }

        if (light > 0.0) {
            LinearGradient illumination{
                {shell.x, shell.y},
                {shell.right(), shell.bottom()},
                {
                    {0.0, m_accent.lighter(1.6)
                                  .withAlpha(light * 0.45)},
                    {0.45, m_accent
                                  .withAlpha(light * 0.22)},
                    {1.0, m_accent.darker(1.5)
                                  .withAlpha(light * 0.12)}
                }
            };

            painter.fillRoundedRect(
                shell, radius, illumination);

            const auto inner = shell.adjusted(
                3, 3, -3, -3);

            painter.strokeRoundedRect(
                inner,
                radius - 3,
                m_accent.lighter(1.7)
                    .withAlpha(light * 0.65));
        }

        painter.restore();

        // A continuous, translucent acrylic rim.
        painter.strokeRoundedRect(
            shell,
            radius,
            Color::rgb(0xFFFFFF).withAlpha(
                0.10 + light * 0.32));

        // The icon remains geometrically stable
        // while the material around it changes.
        painter.save();

        painter.translate({
            (bounds.width - 32) / 2,
            (bounds.height - 32) / 2
                + (m_pressed ? 1.5 : 0.0)
        });

        const Color ink = theme.darkMode
            ? Color::rgb(0xE5EEF4)
            : Color::rgb(0x243847);

        // Recessed icon relief.
        painter.save();
        painter.translate({0, 1});
        if (!m_icon)
            paintGlyph(
                painter,
                Color::rgb(0xFFFFFF).withAlpha(
                    theme.darkMode ? 0.12 : 0.42));
        painter.restore();

        if (!m_icon)
            paintGlyph(painter, ink);

        painter.restore();

        // A hollow dot, filled dot or bar keeps state legible without glow.
        if (m_live && m_state != DockState::Closed) {
            const double width = m_state == DockState::Focused ? 16. : 6.;
            const bool multiple = m_windowCount > 1;
            const ui::RectF mark{(bounds.width - width) / 2 - (multiple ? 5. : 0.),
                                 shell.bottom() - 12., width, 6.};
            if (m_state == DockState::Minimized)
                painter.strokeRoundedRect(mark, 3., ink, 1.5);
            else
                painter.fillRoundedRect(mark, 3., ink);
            if (multiple) {
                const ui::RectF second{mark.right() + 4., mark.y, 6., 6.};
                if (m_state == DockState::Minimized)
                    painter.strokeRoundedRect(second, 3., ink, 1.5);
                else
                    painter.fillRoundedRect(second, 3., ink);
            }
        }
    }

    void pointerEnter() override
    {
        m_hovered = true;
        requestPaint();
    }

    void pointerLeave() override
    {
        m_hovered = false;
        requestPaint();
    }

    void pointerPress(
        const ui::PointerEvent& event) override
    {
        if (event.button == ui::MouseButton::Right) {
            if (onContextRequested)
                onContextRequested(mapToWindow(event.position));
            return;
        }

        if (event.button != ui::MouseButton::Left || !m_launchEnabled)
            return;

        m_pressed = true;
        requestPaint();
    }

    void pointerRelease(
        const ui::PointerEvent& event) override
    {
        if (event.button != ui::MouseButton::Left || !m_pressed)
            return;

        m_pressed = false;
        requestPaint();

        if (localRect().contains(event.position)
            && onClicked)
            onClicked(event.modifiers & ui::ShiftModifier);
    }

private:
    void paintGlyph(
        ui::Painter& p,
        ui::Color ink) const
    {
        using namespace ui;

        Path path;

        switch (m_glyph) {
        case DockGlyph::Mountain:
            path.moveTo(1, 26);
            path.lineTo(12, 7);
            path.lineTo(19, 18);
            path.lineTo(24, 11);
            path.lineTo(31, 26);
            path.close();

            p.strokePath(path, ink, 2.1);

            p.drawLine(
                {8, 14}, {12, 18}, ink, 1.5);

            p.drawLine(
                {12, 18}, {16, 14}, ink, 1.5);
            break;

        case DockGlyph::Write:
            path.addRoundedRect(
                {6, 2, 21, 28}, 3, 3);

            p.strokePath(path, ink, 1.8);

            for (double y : {10., 16., 22.})
                p.drawLine(
                    {11, y}, {22, y}, ink, 1.8);

            break;

        case DockGlyph::Gallery:
            for (int y = 0; y < 2; ++y) {
                for (int x = 0; x < 2; ++x) {
                    p.strokeRoundedRect(
                        {
                            3.0 + x * 15,
                            3.0 + y * 15,
                            11, 11
                        },
                        3,
                        ink,
                        2);
                }
            }
            break;

        case DockGlyph::Window:
            path.addRoundedRect(
                {2, 8, 22, 21}, 3, 3);

            p.strokePath(path, ink, 1.8);

            p.drawLine(
                {8, 3}, {27, 3}, ink, 1.8);

            p.drawLine(
                {27, 3}, {30, 6}, ink, 1.8);

            p.drawLine(
                {30, 6}, {30, 23}, ink, 1.8);
            break;
        }
    }

    std::string m_name;
    std::string m_iconName;
    ui::ThemeIcon* m_icon = nullptr;
    DockGlyph m_glyph;
    ui::Color m_accent;
    DockState m_state;
    std::size_t m_windowCount = 0;
    bool m_live = false;
    bool m_hovered = false;
    bool m_pressed = false;
    bool m_launchEnabled = true;
};

} // namespace nord::shell
