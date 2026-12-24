# NordOS — Architectural Vision

> **Historical document.** This page records an earlier NordOS implementation or design baseline. For current guidance, see the [documentation index](../README.md).

## Core Architectural Principle

**NordOS consists of three distinct architectural spaces. No space
may access the internal resources of another by default.
Cross-boundary interactions occur through defined interfaces
that expose explicitly authorized capabilities.**

Each space has its own responsibilities and implementation
details. Those details remain independent of the other
spaces wherever possible.

This architecture governs how NordOS is built, how applications
execute, how resources are accessed, and how the operating
system evolves.

---

## Architecture Overview

```mermaid
flowchart TB
    subgraph US["User Space"]
        Documents["Personal Content"]
        Applications["Registered Applications"]
        Preferences["User Environment"]
    end

    UserAPI["Nord User API"]

    subgraph AS["Application Space"]
        Nord["NordOS Environment"]
        Linux["Linux Environment"]
        Windows["Windows Environment"]
        Mac["macOS Environment"]
    end

    SystemAPI["Nord System API"]

    subgraph KS["Kernel Space"]
        Hardware["Hardware"]
        Drivers["Drivers"]
        Memory["Memory"]
        Scheduling["Scheduling"]
    end

    US <--> UserAPI
    UserAPI <--> AS
    AS <--> SystemAPI
    SystemAPI <--> KS

    style US fill:#CDD4CF,stroke:#526C60,color:#343E3B
    style AS fill:#526C60,stroke:#343E3B,color:#E7E9E5
    style KS fill:#343E3B,stroke:#91A68A,color:#E7E9E5

    classDef user fill:#E7E9E5,stroke:#526C60,color:#343E3B
    classDef app fill:#343E3B,stroke:#91A68A,color:#E7E9E5
    classDef kernel fill:#526C60,stroke:#91A68A,color:#E7E9E5
    classDef interface fill:#91A68A,stroke:#526C60,color:#343E3B

    class Documents,Applications,Preferences user
    class Nord,Linux,Windows,Mac app
    class Hardware,Drivers,Memory,Scheduling kernel
    class UserAPI,SystemAPI interface
```

| Architectural Space | Responsibility |
| --- | --- |
| User Space | Human-facing environment and personal content |
| Application Space | Software execution and supporting infrastructure |
| Kernel Space | Low-level execution and hardware management |

| Interface | Responsibility |
| --- | --- |
| Nord User API | Authorized access to user resources |
| Nord System API | Authorized system capabilities and kernel adapters |

---

## 1. User Space

User Space is the human-facing environment of NordOS.

It contains the user's personal content, preferences, and
registered application objects.

Applications are represented independently of their underlying
installation structure or execution environment.

### Responsibilities

- Personal documents
- Writing projects
- Music, photographs, and videos
- Registered applications
- User preferences
- Semantic content organization
- Personal workspaces

The user interacts with meaningful content and applications,
rather than the underlying implementation of the operating
system.

### Nord User API

The **Nord User API** governs interactions between User Space
and Application Space.

Its responsibilities include:

- Document and project access
- Content discovery and organization
- Application registration and launching
- User preferences and notifications
- Authorization to access personal resources

Applications receive explicitly authorized access to resources
rather than unrestricted access to User Space.

---

## 2. Application Space

Application Space contains the software and infrastructure
necessary to operate NordOS and execute applications.

### Execution Environments

Application Space accommodates multiple application platforms
through distinct execution environments.

| Environment | Purpose |
| --- | --- |
| NordOS | Native Nord applications and system infrastructure |
| Linux | Linux application compatibility |
| Windows | Windows application compatibility |
| macOS | macOS application compatibility |

Each environment manages its own software, dependencies,
and execution requirements.

Applications from any supported environment are represented
through the same User Space application model.

### Native NordOS Environment

The native NordOS environment contains:

- Native Nord applications
- Nord Toolkit
- Nord Theme Engine
- Frameworks and shared libraries
- System services
- Desktop shell
- Compositor
- System resources

### Developer Mode

Developer Mode explicitly exposes Application Space and
permits authorized inspection and modification.

Developer Mode does not expose Kernel Space through the
graphical user interface or grant unrestricted access to
kernel internals.

### Nord System API

The **Nord System API** governs access to kernel-backed
capabilities.

Its responsibilities include:

- Graphics and GPU acceleration
- Audio
- Networking
- Hardware management
- Input devices
- Storage
- Power management
- System configuration
- System updates

Applications request authorized capabilities rather than
unrestricted access to the infrastructure providing them.

---

## 3. Kernel Space

Kernel Space is responsible for low-level execution,
hardware management, and system resources.

### Responsibilities

- Hardware interaction
- Device drivers
- Memory management
- Process scheduling
- Resource management
- Low-level system execution

Kernel Space remains inaccessible through the graphical
user interface, including in Developer Mode.

Applications obtain authorized system capabilities through
the Nord System API.

### Kernel Independence

Kernel-specific adapters translate Nord System API requests
into operations supported by the underlying kernel.

This allows the underlying kernel to be replaced without
fundamentally changing the Nord application architecture.

The kernel is an implementation detail of NordOS rather
than the defining characteristic of the operating system.

---

## 4. Architectural Enforcement

> Architectural separation must exist in the operation
> of the system itself, not merely in its visual presentation.

The boundaries between architectural spaces must be enforced
through operating system security mechanisms.

These include:

- Filesystem permissions
- Process isolation
- Capability authorization
- Resource access policies
- Privileged system services

Hidden directories and API conventions alone do not
constitute architectural isolation.

### Default Access Policy

| Interaction | Default Policy |
| --- | --- |
| User Space accessing Application Space | Through authorized interfaces |
| Application Space accessing User Space | Through Nord User API |
| Application Space accessing Kernel Space | Through Nord System API |
| User Space accessing Kernel Space | No direct access |
| Developer Mode accessing Application Space | Explicitly authorized |
| Developer Mode exposing Kernel Space | Not permitted |

The initial Linux implementation will distinguish User Space
and Application Space as logical and security domains within
conventional Linux userspace.

The exact mechanisms used to enforce these boundaries remain
implementation decisions.

---

## 5. Implementation Milestone

**TypewriterOS will serve as the first complete reference
implementation of the NordOS architecture.**

TypewriterOS provides a focused environment in which to
establish and validate the architecture before expanding
into a general-purpose desktop operating system.

The implementation must establish:

- User Space
- Application Space
- Kernel Space
- Nord User API
- Nord System API
- Architectural security boundaries
- System services

The exact filesystem layout, API signatures, and underlying
security mechanisms remain implementation decisions.

---

## Architectural Requirements

The following principles govern the continued development
of NordOS:

1. Architectural spaces remain distinct.
2. Cross-space access is explicitly authorized.
3. Applications remain independent of underlying
   implementation details wherever possible.
4. User Space prioritizes human interaction and semantic
   content organization.
5. Application Space manages software execution and
   supporting infrastructure.
6. Kernel Space remains abstracted from applications and
   the graphical user environment.
7. Developer Mode exposes Application Space without
   removing kernel security boundaries.
8. NordOS maintains kernel independence through stable
   application and system interfaces.

These requirements apply to both inherited Cutefish
components and newly developed Nord Software components.

---

*NordOS — Architectural Vision*
*Nord Software*
