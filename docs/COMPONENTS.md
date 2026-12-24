# Nord Software — Project Inventory

Updated December 23, 2026. See [Current project state](PROJECT-STATE.md) for readiness and validation, and the [development dashboard](DEVELOPMENT.md) for workflows.

This document defines the current Nord Software project organization,
component responsibilities and development direction.

Repository adoption does not imply completion of native migration.

## Operating systems

| Repository | Responsibility | Status |
| --- | --- | --- |
| [NordOS](https://github.com/Nord-Software/NordOS) | General-purpose operating system and development platform | [SoftGlass Live](https://github.com/Nord-Software/NordOS/releases/latest) Bootable Live ISO, independent Buildroot desktop and automated development deployment |
| [TypewriterOS](https://github.com/Nord-Software/TypewriterOS) | Dedicated writing operating system | Published 0.4.2 AMD64 UEFI preview; validated on physical hardware. Migration to the shared independent NordOS foundation is planned. |

CyberdeckOS is a planned specialized operating system for
development-oriented computing appliances. Like TypewriterOS,
it is intended to share NordOS platform infrastructure while
providing a task-specific desktop experience.

## Development infrastructure

| Repository | Responsibility | Status |
| --- | --- | --- |
| [NordToolkit](https://github.com/Nord-Software/NordToolkit) | Native and cross-platform application toolkit | C++20 and Skia native SDK, SoftGlass controls and interactive Toolkit Gallery; portable SDL3 preview installers published |
| [NordFramework](https://github.com/Nord-Software/NordFramework) | Shared system interfaces and service clients | Native system-service clients and SDK; transitional runtime separate |

## System infrastructure

| Repository | Responsibility | Status |
| --- | --- | --- |
| [NordShell](https://github.com/Nord-Software/NordShell) | Native desktop shell, Dock and Dashboard | [Integrated implementation](../desktop/NordShell); application discovery, launching and Dock grouping validated |
| [NordCompositor](https://github.com/Nord-Software/NordCompositor) | Wayland composition, window management, wallpaper and protected lock screen | [Integrated implementation](../desktop/NordCompositor); SoftGlass desktop, animated wallpaper, screensaver and authenticated unlocking |
| NordInstaller | Native graphical operating-system installation | Native prototype; private repository |
| [NordDisplayManager](https://github.com/Nord-Software/NordDisplayManager) | Authentication and graphical session management | Transitional implementation |
| [NordComputerUse](https://github.com/Nord-Software/NordComputerUse) | Authorized graphical automation | Transitional implementation |
| [NordDesktopPortal](https://github.com/Nord-Software/NordDesktopPortal) | Desktop interoperability and resource mediation | Transitional implementation |
| [NordIcons](https://github.com/Nord-Software/NordIcons) | Shared graphical iconography | Native visual migration planned |
| [NordBootTheme](https://github.com/Nord-Software/NordBootTheme) | Startup and shutdown presentation | Native visual migration planned |

The standalone Shell and Compositor repositories coexist with
the integrated implementations maintained in NordOS. The current
automated desktop build consumes the integrated implementations.

## Core platform infrastructure

These facilities are part of the NordOS platform rather than
necessarily independent repositories.

| Component | Responsibility | Status |
| --- | --- | --- |
| User API | Mediates application discovery, launches, document access and user-authorized capabilities | Implemented development interfaces |
| Kernel API | Mediates system-facing operations through controlled runtime adapters | Implemented development adapters |
| Virtual User Space | Provides applications with authorized views of user content and controlled document writeback | Native document access and persistence validated |
| Application Space | Hosts installed applications, execution environments and managed dependencies | Persistent Btrfs storage and native package lifecycle validated |
| User Space | Hosts personal content independently of executable application payloads | Persistent Btrfs storage with non-executable mount policy |
| Kernel Space | Provides the underlying operating-system and hardware-facing facilities | Independent Linux and Buildroot foundation |
| Protected authorization | Mediates privileged operations and application permissions | Protected installation approvals and authorization prompts implemented |
| Session authentication | Protects access to the graphical user session | Authenticated lock and unlock implemented for regular accounts |

See the [platform architecture](architecture/PLATFORM.md) for
the architectural contracts governing these facilities.

## First-party applications

| Repository | Responsibility | Status |
| --- | --- | --- |
| [NordWrite](https://github.com/Nord-Software/NordWrite) | Creative writing and manuscript development | Historical Debian 0.4.1 preview; native installation, authorized document access, saving and document persistence validated in NordOS development VMs |
| [NordSettings](https://github.com/Nord-Software/NordSettings) | Operating-system configuration | Native Toolkit port with appearance, fonts and image selection |
| [NordFiles](https://github.com/Nord-Software/NordFiles) | User-facing file and content management | Native migration planned |
| [NordSoftwareCenter](https://github.com/Nord-Software/NordSoftwareCenter) | Software discovery, installation and management | Native NordToolkit frontend and Thor package; User API application discovery implemented. Graphical package management remains under development. |
| [NordTerminal](https://github.com/Nord-Software/NordTerminal) | Terminal emulation | Native migration planned |
| [NordCalculator](https://github.com/Nord-Software/NordCalculator) | Everyday calculations | Native migration planned |
| [NordVideo](https://github.com/Nord-Software/NordVideo) | Multimedia playback | Native migration planned |
| [NordTextEditor](https://github.com/Nord-Software/NordTextEditor) | Plain-text editing | Native migration planned |

### Planned native applications

| Project | Responsibility |
| --- | --- |
| Nord Browser | Native web browsing using an appropriate embedded web engine |
| Nord IDE | Integrated software development environment |
| Nord Messaging | Unified communications and messaging |

These are planned application directions, not released products
or confirmed independent repositories.

## Browser engine

[Nord WebKit](https://github.com/Nord-Software/NordWebKit) is an adapted
WebKit embedding engine. It does not constitute a released Nord browser.

## Distribution infrastructure

Forge lives in this repository. Thor and Heimdall have their own public repositories.

| Project | Responsibility |
| --- | --- |
| [Forge](DEVELOPMENT.md) | Component synchronization, SDK builds, foundation selection, testing, persistent VM deployment, upgrades, rollback and release staging |
| [Thor](https://github.com/Nord-Software/NordThor) | Signed package verification, dependency resolution, installation, removal, Btrfs reflink sharing, dependency version coexistence and approved orphan reclamation |
| [Heimdall](https://github.com/Nord-Software/NordHeimdall) | Coordinates protected installation and publication approvals and stages signed local releases. Production OS maintenance and updates remain planned. |

Nord Software Center will consume the appropriate software
management service interfaces rather than maintain its own
independent privileged installation architecture.

### Automated integration and distribution

The [automated update and release infrastructure](AUTOMATION.md)
coordinates:

- Pinned Toolkit, Framework, Icons, Thor and Heimdall revisions.
- CI-gated dependency integration through GitHub pull requests.
- Compatible foundation selection and rebuilding when required.
- Persistent development VM deployment and foundation upgrades.
- Preservation of supported accounts and persistent storage.
- Verified deployment and previous-generation rollback.
- Clean Live ISO generation, source archives and checksums.
- Automated GitHub draft releases with manual public approval.

Skia remains independently pinned in the
[desktop dependency lock](../implementations/nordos-independent/forge/desktop.lock.json).

This infrastructure supports development and preview distribution.
It is not yet a production consumer update service.

## Implementation languages

| Language | Responsibility |
| --- | --- |
| C++20 | Native applications, Toolkit, compositor, graphical desktop components and performance-critical code |
| Rust | Intended language for core system services, security infrastructure and resource management |
| Python | Forge, development utilities, automated testing and existing system-service prototypes |
| Shell | Build orchestration, deployment and automation |

Thor and Heimdall currently retain their Python implementations.
Their migration to Rust is planned, not completed.

## Planned subsystem infrastructure

| Project | Responsibility | Status |
| --- | --- | --- |
| Bifrost (proposed: NordBifrost) | Unified subsystem management | Planned |
| NordLinuxSubsystem | Managed Linux application execution environments | Existing compatibility runtime foundation; independent project planned |
| NordWindowsSubsystem | Managed Windows application compatibility | Planned |
| NordDarwinSubsystem | Managed macOS application compatibility | Planned |

Nord Subsystems will provide coherent, versioned execution
environments within Application Space.

Implementation technologies and compatibility contracts
remain subject to architectural design and validation.

The native Nord execution environment remains distinct
from foreign application compatibility environments.

## Online services

| Project | Responsibility | Status |
| --- | --- | --- |
| NordCloud | Shared accounts, document synchronization and future online services | Reference implementation currently maintained alongside Nord Write |

Nord Cloud will become an independently maintained service
project when its existing implementation and consumers
have been separated through versioned service contracts.

## Transitional repositories

These repositories are retained while their responsibilities
and active dependencies are resolved.

| Repository | Intended disposition |
| --- | --- |
| [packaging](https://github.com/serjykalstryke/packaging) | Replace with native Nord distribution infrastructure |
| [qt-plugins](https://github.com/serjykalstryke/qt-plugins) | Evaluate for Linux subsystem interoperability |
| [cutefish-installer](https://github.com/serjykalstryke/cutefish-installer) | Retire after native installer replacement is validated |
| [getting-started](https://github.com/serjykalstryke/getting-started) | Consolidate relevant documentation into NordOS |

Retirement requires dependency reconciliation and validation
of replacement functionality.

No inherited repository should be deleted merely because
its implementation or naming is transitional.

## Independent Nord Software projects

Nord Software also maintains console-development projects.
These are organizationally related to NordOS but are not
dependencies of the operating system.

| Repository | Responsibility |
| --- | --- |
| [NordWiiUBuilder](https://github.com/Nord-Software/NordWiiUBuilder) | Native Wii U game launchers, artwork and shared runtime packaging |
| [NordNESCore](https://github.com/Nord-Software/NordNESCore) | NES runtime development based on FCE Ultra GX |
| [NordPSXCore](https://github.com/Nord-Software/NordPSXCore) | PlayStation runtime development based on WiiUStation |
| [NordN64Core](https://github.com/Nord-Software/NordN64Core) | Nintendo 64 runtime development based on Our64 |

These projects retain independent development and release
lifecycles.

## Independent community projects

[Cutefish App Center](https://github.com/serjykalstryke/cutefish-app-center)
remains a separate community project.

Nord Software Center was established independently from its
source history. Cutefish App Center is not a transitional Nord
repository and is excluded from the Nord migration program.

## Repository conventions

- Use PascalCase for Nord Software repository names.
- Prefer lowercase hyphenated executable and package names.
- Maintain independent component versioning.
- Record exact dependency revisions for validated system builds.
- Separate native and transitional execution dependencies.
- Preserve upstream history, attribution and licensing.
- Distinguish working implementation from intended architecture.
- Migrate internal identifiers through validated engineering
  changes rather than indiscriminate text replacement.

## Historical inventory and release provenance

The original components.json records the inherited Cutefish
baseline and is retained for historical and compatibility purposes.

Historical release manifests record the exact components used
for their respective milestones. They are not current development
dependency lockfiles.

See [the native development milestone](milestones/0.1.0-native-development.md)
and its [component revisions](milestones/0.1.0-components.tsv).

This inventory describes project organization. It is not a
complete build manifest or an exhaustive dependency graph.

## Architecture specifications

See the [Nord architecture specifications](architecture/README.md).
