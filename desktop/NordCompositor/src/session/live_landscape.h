// SPDX-License-Identifier: BSD-3-Clause
#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <numbers>

namespace nord::session::mountain {

// Projection and asset generation share the same units. Each texture extends
// beyond its visible contour. In particular the near slopes continue well
// below the desktop crop when the camera looks down into the valley.
struct Pane {
    double left, bottom, right, top, depth;
};

constexpr std::array<Pane, 8> panes {{
    {-.70, -1.92,  2.55, .08, 1.45},
    {-.94, -1.72,   .75, .28, 1.98},
    {-.55, -1.65,   .89, .48, 2.37},
    {-.88, -1.60,   .34, .45, 2.72},
    {-.60, -1.55,   .93, .57, 3.14},
    {-2.0, -1.48,  -.57, .98, 3.39},
    { .58, -1.48,  2.00, .98, 3.63},
    {-1.4,  -.85,  1.40, .85, 0.00}, // sky
}};

struct View {
    double pull, pan, tilt, light, skyHeight;
    double mix; // zero at the exact, decoded wallpaper
};

struct Rect { double x, y, width, height; };

constexpr double cycle = 36.;
constexpr double departure = 4.8;
constexpr double arrival = 2.8;

inline double ease(double t)
{
    t = std::clamp(t, 0., 1.);
    return t*t*t*(10. + t*(6.*t - 15.));
}

// Start and end at zero velocity and acceleration. The tour itself is
// periodic in both position and velocity, including the light in the sky.
inline View camera(double elapsed, double returning = 0.)
{
    const double u = std::clamp(returning, 0., 1.);
    // Continue along the tour at its current velocity, gradually braking.
    // Its phase is never reset when the user submits their password.
    const double seconds = elapsed + arrival * u * (1. - u + u*u/3.);
    const double weight = ease(seconds / departure) * ease(1. - u);
    const double a = 2.*std::numbers::pi * (seconds - departure) / cycle;
    return {
        weight * (.47 + .53*std::cos(a) + .11*std::sin(2.*a)),
        weight * (.32*std::sin(a) + .085*std::sin(2.*a-.65)),
        weight * (.135 + .196*std::sin(2.*a - .9) + .049*std::cos(3.*a+.4)),
        weight * (.30*std::sin(2.*a+.8) + .13*std::sin(3.*a-.55)),
        weight * (.105*std::sin(3.*a-.6) + .075*std::sin(2.*a)),
        // Only resolve the baked lighting when the silhouettes are aligned.
        // The square root spreads the blend over the slow end of the curve.
        ease(std::sqrt(weight / .018))
    };
}

inline Rect project(const Pane &pane, const View &view, double width, double height)
{
    // Match the 1920 x 1200 wallpaper's centered Cover crop at any aspect.
    const double unit = std::max(height, width / 1.6);
    const bool sky = pane.depth == 0.;
    const double scale = sky ? unit : unit / (1. + view.pull / pane.depth);
    const double dx = sky ? view.light * unit : view.pan * 2.28 / pane.depth * scale;
    const double dy = sky ? view.skyHeight * unit : view.tilt * unit;
    return {.5*width - dx + pane.left*scale, .5*height - dy - pane.top*scale,
            (pane.right-pane.left)*scale, (pane.top-pane.bottom)*scale};
}
} // namespace nord::session::mountain
