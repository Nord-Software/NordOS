# NordOS Independent Graphical Foundation

Validated: December 9, 2026
Development image: NordOS Wayland v10

## Component revisions

| Component | Commit |
|---|---|
| NordToolkit | 92c44494d2e71ba9c77acb3e6bf358d02b63aa7c |
| NordFramework | c81f71e363a381e9a7be479f408d6389d83322cf |
| NordCompositor | 534fc4db0c0deea028febc493ca5a507386ad7e5 |
| NordHeimdall | 7a810cc2b65eb6caa215765a6a2f61514211321f |

## Validated capabilities

- Independent Buildroot-based runtime.
- Native NordToolkit SDK and Skia rendering.
- Standalone Nord-Wayland compositor.
- Hardware-accelerated rendering through VirGL.
- Window movement, resizing and management.
- Wallpaper rendering and theme-derived backgrounds.
- SoftGlass transparency and backdrop blur.
- Boreal, Arctic and Tundra light and dark appearances.
- Manually initiated non-root graphical development session.

## Regression results

| Suite | Passed | Total |
|---|---:|---:|
| Damage tracking | 24 | 24 |
| Damage pixel rendering | 18 | 18 |
| Rendering internals | 29 | 31 |
| Wallpaper rendering | 5 | 5 |
| Window switcher | 6 | 6 |
| Total | 82 | 84 |

No assertion failures in completed final validation runs.

## Outstanding validation

- GPU synchronization test interrupted by a host QEMU/EGL crash.
- Native fence integration test skipped.
- Switcher validated using its previously compiled binary.
- Physical hardware validation remains outstanding.

## Developer utilities

- nord-wayland-session: install to /usr/sbin.
- nord-theme-maker: install to /usr/sbin.
- nord-test-appearance: install to /root.
- generate-diagnostic-wallpaper.py: diagnostic BMP generator.

The test appearance configuration is isolated from normal user preferences.

These utilities are intended for the development VM, not production
authentication or session management.

The v10 image was assembled incrementally. Fully automated reproduction
of that image remains outstanding.

## December 14 desktop workflow

For the current desktop on the Thor installation image, use the sibling
NordShell checkout. Its README covers the persistent desktop and disposable
previews. The VM builder stages the Shell, matching Toolkit and compositor,
and session update together. The isolated launcher supports `--exit-with-shell`
for a development VM whose service powers off when the Shell exits cleanly.

To configure a new foundation build from this checkout, run the following from
the NordOS repository. Choose a new output path without spaces. The helper
points Buildroot at this repository and its sibling NordHeimdall, including
when their parent directory contains spaces.

```bash
output="$HOME/Development/Builds/NordOS/runtime-next"
./implementations/nordos-independent/development/configure-runtime "$output"
make -s -C "$output" printvars VARS=BR2_ROOTFS_POST_BUILD_SCRIPT
```

Run `make -C "$output"` to build that foundation. Keep the output directory's
`nord-projects` symlink in place. The configuration step leaves the active SDK
untouched. Set `BUILDROOT_SOURCE` to override the Buildroot 2026.11 source tree.
