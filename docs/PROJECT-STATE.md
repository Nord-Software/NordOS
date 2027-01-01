# Nord Software: current project state

Updated December 21, 2026. The published previews, source on `main` and
workflows tested in developer VMs cover different parts of the project.

## What can be used today

| Product | Current state | Start here |
| --- | --- | --- |
| NordOS | SoftGlass Live is an x86-64 desktop preview for VMs. Forge builds the independent Buildroot foundation and manages a separate development VM. | [SoftGlass Live](https://github.com/Nord-Software/NordOS/releases/tag/softglass-live-2026.12) · [Forge](DEVELOPMENT.md) |
| Nord Toolkit | Native C++20/Skia SDK used in NordOS. SDL3 1.0 Preview 1 installers are published for Debian 13 AMD64, Windows x64, and Intel, Apple Silicon and Universal 2 macOS. The portable SDK and native Forge SDK are separate. | [Toolkit preview](https://github.com/Nord-Software/NordToolkit/releases/tag/v1.0-preview1) |
| Nord Write | A published Debian 13 AMD64 preview and a newer native NordOS development build. The latter integrates persistent, authorized document sessions; it does not replace the published package. | [Nord Write](https://github.com/Nord-Software/NordWrite) |
| TypewriterOS | Hardware-validated AMD64 UEFI writing-appliance preview, built around Nord Write. It has its own released image and pinned inputs, separate from the daily NordOS VM. | [TypewriterOS 0.4.2](https://github.com/Nord-Software/TypewriterOS/releases/tag/v0.4.2) |
| Nord Software | AppTorv discovers installed apps through the User API. Forge can [register signed local offers across reboots](../implementations/nordos-independent/tests/managed-install.md#keep-a-local-catalog-across-reboots) for protected review through Heimdall and Thor. | [Software Center](https://github.com/Nord-Software/NordSoftwareCenter) |

## NordOS: architecture and working paths

### SoftGlass Live

The [December preview](https://github.com/Nord-Software/NordOS/tree/softglass-live-2026.12/implementations/nordos-independent/development/softglass-live)
boots into Nord Shell as Nord Guest. It showcases the Toolkit Gallery,
Boreal Light wallpaper, animated screensaver and compositor lock screen.
The guest runs in memory and discards changes on shutdown. Use the linked
release tag to reproduce this image. The workflows below describe the
persistent development VM and include features outside the live demo.

### Foundation and deployment

The independent foundation uses Buildroot and Linux. Forge coordinates pinned
sources, builds the SDK and desktop, and validates both a fresh foundation and
refreshes of an existing managed VM. A fresh deployment starts with empty user
data. A normal refresh works from a copy of the current disks and preserves the
existing state; rollback switches whole generations rather than merging their
changes. An independent build pipeline is not evidence of bit-for-bit
reproducibility across hosts. See the [foundation and daily workflows](DEVELOPMENT.md).

### Automated integration and releases

NordOS now integrates component updates through automatically
generated dependency pull requests and required CI checks.

The development workstation automatically selects or builds a
compatible foundation, deploys validated VM generations and
preserves supported account identities, Application Space and
User Space during foundation upgrades.

A separate clean staging environment generates Live ISOs,
corresponding source archives and checksums. GitHub draft
releases are staged automatically; public publication requires
maintainer approval.

See the [automation documentation](AUTOMATION.md) and
[latest public release](https://github.com/Nord-Software/NordOS/releases/latest).

This is development infrastructure, not a production consumer
update service. General multi-user migration and comprehensive
licensing validation remain outstanding.

### Desktop and applications

Shell and Compositor development for NordOS lives inside this repository. The
standalone repositories preserve earlier workflows and release inputs. In the
managed VM, the Dashboard discovers registered apps through the Nord User API
and can launch them; the Dock groups and cycles windows. The Toolkit Gallery
exercises controls independently of the Dashboard. Documents and media views
and the broader Launcher, HUD, Spaces and Status Pill designs should not be
inferred from the working application view. See [Shell](../desktop/NordShell)
and the [component inventory](COMPONENTS.md).

### User Space, Application Space, and Kernel Space

User Space is where personal content and non-executable application references
live. Application Space holds installed software and services. Kernel Space
provides platform resources. These are ownership and authority boundaries, not
three CPU privilege levels. Btrfs-backed Application Space is validated in the
developer VM and is used for shared-library reflinks. Storage placement does
not confer resource access.

The current User API mediates app discovery and launch and grants scoped
document access. Native Nord Write can use persistent document sessions to
reopen authorized documents and write changes back. On the optional Btrfs
User Space volume the broker keeps private working copies and recovery files
outside the user's home. The [storage trial](../implementations/nordos-independent/tests/forge-appspace.md)
checks a confined edit, a save conflict and Btrfs extent sharing across
same-volume working copies, directory snapshots and saves. Trusted management
can grant read-only sample libraries alongside individual writable projects.
The [virtual home guide](DEVELOPMENT.md#application-facing-virtual-home)
covers permissions, launch-time snapshots and revocation.
See the [Platform architecture](architecture/PLATFORM.md)
and [Nord Write lifecycle test](../implementations/nordos-independent/tests/write-lifecycle.md).

### Package lifecycle and software distribution

Thor handles native package inspection, exact-version dependencies, transactions
and inventory. Heimdall coordinates application requests and review. Installation
and publication are separately authorized; the User API handles per-user
registration and launch. The developer-VM workflows exercise install, publish,
launch, removal, dependency reuse and explicit reclamation. The native Software
Center is not a replacement for those service boundaries.

Heimdall also verifies and stages signed local maintenance releases in development.
Forge VM deployment and rollback are not a production OS update service. A managed
public Nord package repository, production update discovery and automatic
reclamation are not established by those tests. See [Thor](architecture/THOR.md)
and [Heimdall](architecture/HEIMDALL.md).

## Compatibility and the wider ecosystem

- **Linux compatibility:** An existing runtime foundation has been exercised.
  A separately managed Linux subsystem and broad app compatibility are not
  represented by that milestone.
- **Windows and Darwin compatibility:** Planned NordOS subsystems. The Toolkit
  installers for those host platforms are SDK ports, not proof that NordOS runs
  Windows or macOS applications.
- **SoftGlass:** The Toolkit supplies the shared controls, materials, rendering
  and Gallery. Not every app in the inventory has migrated to them. Desktop
  composition and the standalone portable SDK use different platform backends.
- **Nord WebKit:** An embeddable WebKit port with NordOS adaptations and inherited
  compatibility names. It is not the same thing as a released Nord browser.
- **First-party utilities:** Settings, Files, Terminal, Calculator, Text Editor,
  Video and system components have different migration statuses. The
  [component inventory](COMPONENTS.md) tracks ownership; an existing repository
  does not make its app part of the native desktop image.
- **Nord Cloud:** A privately deployable writing-sync reference service lives in
  Nord Write. Neither Nord Write nor TypewriterOS needs an account for ordinary
  local writing; there is no public managed cloud service in these previews.

## Verification

See the [latest main builds](https://github.com/Nord-Software/NordOS/actions/workflows/build.yml?query=branch%3Amain)
for hosted build and test results. The [Forge trials](DEVELOPMENT.md)
cover deployment, storage and application workflows in QEMU. Hardware
support established for earlier milestones applies to those specific builds.

## Current priorities

1. Maintain the automated integration and release infrastructure while expanding the native desktop.
2. Extend Virtual User Space session handling and test recovery and revocation.
3. Broaden the native desktop and software catalog.
4. Develop package distribution and managed compatibility environments.
