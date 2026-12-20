# NordOS

See [Current project state](docs/PROJECT-STATE.md) for what is implemented, published, experimental and planned.

**A human-centered operating system and universal application development platform.**

NordOS is an independent Unix-like operating system project developed by
Nord Software. It is designed to make computing natural, personal,
approachable and empowering while providing a cohesive environment for
software development and application compatibility.

NordOS organizes computing around what people want to accomplish rather
than the technical requirements of the underlying software.

## Development

Start with the [Nord Software development dashboard](docs/DEVELOPMENT.md).
Run `./forge status` here to see the desktop sources, SDK and installed VM.
Shell and Compositor are part of this checkout. In an initialized Forge
workspace, `./forge deploy` rebuilds the desktop from local sources,
and `./forge run --gallery` launches the managed VM with the Toolkit
Gallery. Shut down the managed desktop before deploying. For a fresh Buildroot image and VM, follow the
[foundation deployment guide](docs/DEVELOPMENT.md#fresh-foundation-desktop).

## Philosophy

- **Human-first computing:** Organize the system around user intentions.
- **Function over form:** Make functionality beautiful rather than conceal it.
- **Abstraction by design:** Separate user content, application execution
  and hardware interaction through defined architectural boundaries.
- **Digital naturalism:** Create tactile, expressive and distinctly digital
  experiences through Nord SoftGlass.
- **AI-native, never AI-forced:** Intelligent assistance complements
  conventional computing without becoming a prerequisite.
- **Universal compatibility:** Bring different software ecosystems into
  one coherent operating environment.
- **Platform independence:** Preserve the identity of NordOS as its
  underlying technologies evolve.
- **Open technology:** Favor interoperability, open standards and user
  autonomy over ecosystem lock-in.

## Architecture

NordOS is organized into three architectural domains.

```mermaid
flowchart TD
    U["User Space"]
    UA["Nord User API"]
    A["Application Space"]
    N["Nord Native Environment"]
    L["Nord Linux Subsystem"]
    W["Nord Windows Subsystem"]
    D["Nord Darwin Subsystem"]
    KA["Nord Kernel API"]
    K["Kernel Space"]

    U <--> UA
    UA <--> A
    A --- N
    A --- L
    A --- W
    A --- D
    A <--> KA
    KA <--> K
```

This diagram represents the target architecture. Not every subsystem
or architectural boundary is fully implemented.

### User Space

The human-facing environment of NordOS.

User Space contains personal documents, media, projects and other
user-owned content. Applications are represented by registered
application objects that reference installations in Application Space.

User Space is not intended to contain installed executable payloads.
Development source files may reside here, while compilation tools and
application execution belong to Application Space.

### Application Space

Application Space contains application installations, execution
environments, shared libraries, development tools and system services.

Native Nord Software executes within the Nord native environment.
Software from other ecosystems executes through managed Nord Subsystems.

Developer Mode is intended to provide authorized access to Application
Space without exposing Kernel Space through the graphical interface.

### Kernel Space

Kernel Space supplies the underlying kernel, drivers and hardware
capabilities required by the operating system.

NordOS defines its own kernel-facing interfaces so that its application
and user environments are not permanently defined by a particular
kernel implementation.

Linux currently supplies the underlying kernel technology.

The three domains describe NordOS's architectural responsibilities
and access policies, rather than conventional CPU privilege rings.
Enforcement of these boundaries is an active development objective.

## Nord APIs

| Interface | Responsibility |
| --- | --- |
| Nord User API | Mediated application lifecycle, user resources and authorized access |
| Nord Kernel API | Execution, resource and platform integration |

These interfaces allow NordOS to maintain a consistent programming
model while evolving the mechanisms beneath it.

Existing implementations include application discovery, publication,
retirement, execution-scoped resource grants and authorized document
access.

The [isolated installation walkthrough](implementations/nordos-independent/development/PROTECTED-AUTHORIZATION.md)
covers graphical authorization, User Space provisioning and a
post-restart launch through the User API.

## Nord Subsystems

Nord Subsystems are intended to provide coherent, versioned application
execution environments for foreign software ecosystems.

| Environment | Purpose | Development status |
| --- | --- | --- |
| Nord Native Environment | First-party and third-party native Nord applications | Working foundation |
| Nord Linux Subsystem | Linux application compatibility | Existing compatibility runtime foundation |
| Nord Windows Subsystem | Windows application compatibility | Planned |
| Nord Darwin Subsystem | macOS application compatibility | Planned |

Each subsystem is intended to maintain predictable execution contracts,
managed dependencies, versioning, resource mediation and its own
update lifecycle.

Nord Linux Subsystem is distinct from the Linux technology currently
used to implement the underlying operating system.

The long-term objective is to support applications and games from
different ecosystems without requiring users to manage their
underlying execution environments manually.

## Nord SoftGlass

Nord SoftGlass is the shared design language of Nord Software.

Inspired by natural materials, dimensional interfaces and functional
physical instruments, SoftGlass combines:

- Molded translucent controls with recessed symbols.
- Frosted navigational surfaces.
- Matte housings and quiet document surfaces.
- Functional internal illumination.
- Responsive, tactile interaction.
- Discoverable graphical controls.
- Accessible alternatives to visual and motion effects.

Boreal, Arctic and Tundra are the approved first-party theme families,
each supporting light and dark appearances.

The intended NordOS desktop includes:

- A full-height left-side dock.
- Nord Grid for graphical application and content discovery.
- Nord Launcher for system-wide search and intelligent assistance.
- Nord HUD for application-specific commands.
- Nord Spaces for task-oriented computing environments.
- A floating System Status Pill.
- Integrated screensavers and continuous session transitions.

These describe the approved design direction, not a claim that every
desktop feature is currently available.

## Native software development

NordOS is designed to serve as both a development platform and a
development target.

The native development environment includes GCC, CMake, Ninja,
Nord Toolkit, Nord Framework and the nord-dev development interface.

Native development tools and SDKs reside under:

    /ApplicationSpace/NordOS/Development

Native applications reside under:

    /ApplicationSpace/NordOS/Applications

Native system services reside under:

    /ApplicationSpace/NordOS/System/Services

Nord Toolkit provides a C++20 and Skia application development
foundation, including a native NordOS backend and portable SDL3
backends for Linux, Windows and macOS.

The same application codebase should be usable across supported
platforms wherever practical.

[Nord Toolkit 1.0 Preview 1](https://github.com/serjykalstryke/NordToolkit/releases/tag/v1.0-preview1)

## Packaging and software distribution

NordOS intends to establish its own native package management,
software distribution and update infrastructure.

The target architecture distinguishes:

- Native application packages.
- Shared libraries and dependencies.
- Operating system components.
- Development SDKs.
- Versioned subsystem distributions.
- Application and system updates.

Nord Software Center will provide the graphical software management
experience.

Application portability is a central objective: transferring an
application between compatible NordOS installations should not require
the user to manually reconstruct its dependencies.

The independent developer VM supports signed native `.npkg`
installation through Thor and Heimdall. Installation and publication
are authorized separately; user registration and launch go through the
Nord User API. Disposable VM tests cover the
[application lifecycle](implementations/nordos-independent/tests/write-lifecycle.md),
[software installation and discovery](implementations/nordos-independent/tests/software-lifecycle.md)
and [Btrfs dependency reuse](implementations/nordos-independent/tests/dependency-reuse.md).
These are local development workflows, not a production repository or
general-purpose system updater.

Debian packages and distribution infrastructure are currently used as
bootstrap mechanisms rather than permanent NordOS platform contracts.

## Development status

NordOS is currently in active developer-preview development.

The December 1, 2026 native development milestone established:

- Physical NVMe installation and independent system boot.
- Native graphical installation.
- Networking and Bluetooth peripheral support.
- Independent Linux application compatibility environments.
- Successful ChatGPT execution and authentication.
- Native development tools and SDK integration.
- Native compilation of Nord Installer and Nord Write.
- Successful installation and graphical execution of Nord Write.

Subsequent development introduced permanent native and transitional
SDK profiles, application lifecycle management, execution-aware
resource mediation and cross-platform Nord Toolkit integration.

The December 2, 2026 Nord Toolkit 1.0 Preview 1 release provides
development SDK installers for Linux, Windows and macOS.

NordOS is not yet a production-ready consumer operating system.
Complete desktop migration, architectural enforcement, native
distribution infrastructure and additional compatibility subsystems
remain under development.

See the [native development milestone](docs/milestones/0.1.0-native-development.md).

## Nord Software ecosystem

| Project | Responsibility |
| --- | --- |
| [NordOS](https://github.com/serjykalstryke/NordOS) | Operating system architecture and integration |
| [Nord Toolkit](https://github.com/serjykalstryke/NordToolkit) | Native and cross-platform application toolkit |
| [Nord Framework](https://github.com/serjykalstryke/NordFramework) | Shared system interfaces and service clients |
| [Nord Shell](desktop/NordShell) | Dock, Dashboard and application launches |
| [Nord Compositor](desktop/NordCompositor) | Window management, compositing and desktop infrastructure |
| [Nord Settings](https://github.com/serjykalstryke/NordSettings) | System configuration |
| [Nord Files](https://github.com/serjykalstryke/NordFiles) | User-facing file and content management |
| [Nord Software Center](https://github.com/serjykalstryke/NordSoftwareCenter) | Software discovery and management |
| [Nord Write](https://github.com/serjykalstryke/NordWrite) | Native writing and manuscript development |
| [TypewriterOS](https://github.com/serjykalstryke/TypewriterOS) | Dedicated writing operating system |

Nord Installer is maintained as a separate project.

### Nord Cloud

Nord Cloud is the intended shared online service infrastructure
for Nord Software.

Its initial proof of concept focuses on shared accounts and document
synchronization between TypewriterOS and Nord Write.

Potential future services include general cloud storage, media
streaming, device synchronization and other account-based capabilities.

Local computing must remain usable without a Nord Cloud account.

## Relationship to Cutefish and Debian

NordOS originated through the reuse and progressive replacement of
Cutefish components on a Debian/Linux foundation.

The long-term objective is an independently maintained Nord Software
platform. Inherited components will either become actively maintained
Nord projects or be replaced or retired.

Existing open-source technology remains welcome where it serves the
NordOS architecture.

Cutefish App Center remains a separate community project.
Nord Software Center was established from its source history and
will develop independently according to the needs of NordOS.

## Documentation

- [Nord architecture specifications](docs/architecture/README.md)

- [Current Nord Software project inventory](docs/COMPONENTS.md)

- [Native development milestone](docs/milestones/0.1.0-native-development.md)
- [Native SDK profiles](implementations/nordos-desktop/distribution/development/sdk-upgrade-notes.md)
- [Original project vision](docs/VISION.md)
- [Historical build baseline](docs/BUILDING.md)
- [Upstream history and attribution](docs/UPSTREAM.md)

Earlier documentation may describe transitional Cutefish-based
implementations and superseded development plans.

The medium-term documentation roadmap includes a public Nord Software
website, an interactive desktop demonstration, an interactive toolkit
gallery and a comprehensive wiki-style documentation environment.

## License and attribution

This repository retains its upstream BSD-3-Clause license.

See [LICENSE](LICENSE) and the preserved
[Cutefish README](README.Cutefish.md).

Individual Nord Software projects and third-party dependencies retain
their applicable licenses and attribution requirements.
