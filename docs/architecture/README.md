# Nord Architecture Specifications

This directory records the current Nord Software
architectural design baseline.

| Specification | Responsibility |
| --- | --- |
| [Nord Platform](PLATFORM.md) | Architectural domains, application objects and Platform Contract |
| [Thor](THOR.md) | Native package management |
| [Heimdall](HEIMDALL.md) | System maintenance and deployment |
| [Bifrost](BIFROST.md) | Managed compatibility environments |
| [Forge](FORGE.md) | Build and distribution infrastructure |

These specifications describe architectural requirements
and development direction, not claims of completed
implementation.

Thor and Heimdall have working developer-VM application workflows.
Forge is implemented in NordOS for the [independent desktop and
foundation](../DEVELOPMENT.md). The broader distribution design and
Bifrost subsystem management remain proposals.

Specific implementation technologies remain open unless
explicitly established through later architectural decisions.

Nord Cloud is a separate architectural subject awaiting
its independent service specification.

See also the [current project inventory](../COMPONENTS.md).
