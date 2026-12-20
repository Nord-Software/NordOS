# Nord Software: current project state

Snapshot: December 19, 2026. “On main” means integrated source, not necessarily a
released product. “Validated in a developer VM” describes the tested workflow,
not broad hardware support. “Published preview” means an artifact exists for
the named target. “Planned” is architectural direction, not an available feature.

## What can be used today

| Product | Current state | Start here |
| --- | --- | --- |
| NordOS | Independent developer desktop and Buildroot-based foundation. Forge can build a fresh foundation and deploy it as a verified QEMU generation. Not a production desktop distribution. | [Development workflow](DEVELOPMENT.md) |
| Nord Toolkit | Native C++20/Skia SDK used in NordOS. SDL3 1.0 Preview 1 installers are published for Debian 13 AMD64, Windows x64, and Intel, Apple Silicon and Universal 2 macOS. The portable SDK and native Forge SDK are separate. | [Toolkit preview](https://github.com/serjykalstryke/NordToolkit/releases/tag/v1.0-preview1) |
| Nord Write | A published Debian 13 AMD64 preview and a newer native NordOS development build. The latter integrates persistent, authorized document sessions; it does not replace the published package. | [Nord Write](https://github.com/serjykalstryke/NordWrite) |
| TypewriterOS | Hardware-validated AMD64 UEFI writing-appliance preview, built around Nord Write. It has its own released image and pinned inputs, separate from the daily NordOS VM. | [TypewriterOS 0.4.2](https://github.com/serjykalstryke/TypewriterOS/releases/tag/v0.4.2) |
| Nord Software | Native Software Center frontend and Thor package. Its isolated NordOS mode discovers installed apps through the User API. The inherited Linux provider backend is a separate mode. | [Software Center](https://github.com/serjykalstryke/NordSoftwareCenter) |

## NordOS: architecture and working paths

### Foundation and deployment

The independent foundation uses Buildroot and Linux. Forge coordinates pinned
sources, builds the SDK and desktop, and validates both a fresh foundation and
refreshes of an existing managed VM. A fresh deployment starts with empty user
data. A normal refresh works from a copy of the current disks and preserves the
existing state; rollback switches whole generations rather than merging their
changes. An independent build pipeline is not evidence of bit-for-bit
reproducibility across hosts. See the [foundation and daily workflows](DEVELOPMENT.md).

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

## Verification and release limits

The [December 19 hosted main run](https://github.com/serjykalstryke/NordOS/actions/runs/50558001184)
passed the desktop build and Shell tests, then stopped at two outdated compositor
assertions. The updated tests check the 32-pixel snap threshold from the left
Dock and the five-pixel resize area inside each window edge. See the
[latest main builds](https://github.com/serjykalstryke/NordOS/actions/workflows/build.yml?query=branch%3Amain)
for the full NordOS build and test results.

## Current priorities

1. Keep the independent build, VM verification and rollback repeatable.
2. Finish the next User Space design and its validation before changing the
   documented guarantees.
3. Broaden the native desktop and software catalog without conflating
   developer-VM success with a production release.
4. Build distribution and compatibility features on the established contracts
   rather than describing target architecture as already implemented.
