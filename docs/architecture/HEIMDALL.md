# Heimdall: The Nord System Maintenance Service

**Implementation status.** The independent NordOS developer VM uses Heimdall
for application requests, publication coordination through Thor, and
user registration and removal. Local release verification and staging
remain separate from production OS update discovery and activation.
The [Forge VM workflow](../DEVELOPMENT.md) is a development deployment
and rollback mechanism, not the production update service specified here.

Repository identity: NordHeimdall

## Development and production update boundaries

The [automated development pipeline](../AUTOMATION.md)
already coordinates foundation selection, VM upgrades,
rollback and public release staging.

These operations are implemented through Forge and development
automation. They establish useful deployment mechanisms for
future Heimdall-managed production updates but do not constitute
an implemented consumer update service.

## Purpose

Heimdall maintains the integrity, compatibility and
continuity of NordOS.

Thor manages individual package transactions.

Heimdall coordinates maintenance of the complete system
according to the Nord Platform Contract.

## Update domains

The platform distinguishes:

- NordOS Foundation.
- Desktop environment.
- System Library.
- Installed applications.
- Compatibility subsystems.
- Development environments.

Domains maintain independent versions and explicit
compatibility requirements.

Subsystem updates must not overwrite native platform
libraries.

Development SDK updates must not invalidate existing
application installations.

## System compositions

A system composition defines a validated operating-system
state through versioned components, exact artifact identities,
compatibility requirements and migration requirements.

Forge produces system compositions.

Heimdall evaluates and coordinates transitions between
system compositions.

Thor performs the appropriate package transactions.

Privileged deployment infrastructure establishes the
required boot and system state.

## System update lifecycle

1. Discover an applicable system composition.
2. Validate authenticity and compatibility.
3. Resolve required packages and dependencies.
4. Stage and verify the new system generation.
5. Preserve the required recovery state.
6. Activate the new generation.
7. Validate system health.
8. Finalize or recover.

An interrupted or unsuccessful update must leave the
system in a recoverable state.

User Space is independent of operating-system generations.

Recovery must account for persistent state and migrations,
not merely executable versions.

## Nord Installer integration

Nord Installer, Heimdall and Thor consume the same
Platform Contract and deployment architecture.

The graphical installer does not independently define
how NordOS is assembled.

Shared deployment infrastructure supports:

- Fresh installation.
- Operating-system updates.
- System repair.
- System rollback.
- Reinstallation with optional User Space preservation.

Destructive storage operations require explicit authority.

## Host and subsystem packages

The [independent foundation](../DEVELOPMENT.md#fresh-foundation-desktop)
uses Buildroot. In the development VM, Heimdall coordinates
review of native application requests and Thor handles package
transactions.

Foreign package-management systems may remain available
inside compatible subsystems without acquiring host
package-management authority.

## Implementation boundaries

The underlying transaction, boot activation, snapshot,
partitioning and recovery mechanisms are not yet selected.

Implementations must satisfy the architecture rather than
define it.
