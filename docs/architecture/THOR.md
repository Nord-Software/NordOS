# Thor: The Nord Package Manager

**Implementation status.** In the independent NordOS developer VM, Thor
supports local signed packages, exact-version dependency planning, reuse
and authorized removal. Installation and publication are separate decisions.
Provisioning and launch go through the User API. See the
[application lifecycle](../../implementations/nordos-independent/tests/write-lifecycle.md)
and [dependency tests](../../implementations/nordos-independent/tests/protected-dependencies.md).
Repository discovery, portable export and later sections describing the
target lifecycle are not claims of shipped features.

Repository identity: NordThor
Command-line identity: thor

## Purpose

Thor provides native software installation and package
lifecycle management for NordOS.

It operates according to the Nord Platform Contract rather
than inherited Debian or Linux distribution assumptions.

Thor provides shared package-management interfaces for
Nord Software Center, command-line clients and authorized
system infrastructure.

## Package formats

.nord identifies a registered application object in User Space.

.npkg identifies a distributable Nord software package.

Neither format is directly executable from User Space.

## Package types

A common Nord package format supports:

- Applications.
- Libraries.
- Subsystems.
- System components.

Package manifests declaratively identify:

- Package format version.
- Package identity and version.
- Publisher.
- Package type.
- Target architecture.
- Execution environment.
- Required dependencies.
- Application entry points, where applicable.
- Requested capabilities.
- Integrity and authenticity information.
- Licensing and attribution.

The agreed package structure includes a manifest, payload,
optional bundled dependencies, registration resources,
licensing information, checksums and publisher signatures.

The final archive encoding, manifest schema and signing
protocol remain implementation decisions.

## Dependency architecture

Each native package declares exact dependency versions. In the protected
developer VM, [Heimdall](HEIMDALL.md) coordinates the request and delegates
installation to Thor. [Thor's resolver](https://github.com/serjykalstryke/NordThor/blob/main/nord_thor/protected_dependencies.py)
checks the installed inventory first. It verifies missing libraries from
signed packages. This workflow requires a matching architecture, publisher
and signing key, as well as authorization for the library.

Thor [builds a private dependency directory](https://github.com/serjykalstryke/NordThor/blob/main/nord_thor/native_dependencies.py)
for each app. In the confined process the published bundle is read-only
under `/app`. Its `Contents/Runtime/Dependencies/lock.json` records the
resolved versions and artifact identities. The `lib/` directory beside that
lock contains separate files reflinked from verified library payloads.
Unchanged blocks are shared within the Btrfs Application Space volume.
The running app cannot replace a library in another app's bundle.

The Forge trials test three properties.

- [Reuse](../../implementations/nordos-independent/tests/dependency-reuse.md).
  The editor and viewer both require version 1. The viewer installation
  reuses the verified library without receiving its archive again. The
  store and both bundles have distinct files with shared extents.
- [Coexistence](../../implementations/nordos-independent/forge/dependency_versions.py).
  A third app requires version 2. The earlier apps keep their version 1
  locks and library files.
- [Removal](../../implementations/nordos-independent/forge/dependency_reclamation.py).
  Version 1 remains in use after removing the editor. After removing the
  viewer, the unreferenced version becomes eligible for separately approved
  reclamation. Version 2 stays available to the third app.

The same copy-on-write mechanism supports [Virtual User Space](PLATFORM.md#virtual-user-space)
on the User Space volume. Thor manages library versions independently of
the User API's file permissions.

## System Library

The System Library provides platform-defined native
interfaces and compatibility contracts.

Ordinary application dependencies remain independently
versioned and managed.

Application installation must not overwrite protected
System Library components.

System Library changes are coordinated through validated
system compositions and Heimdall.

## Installation lifecycle

1. Acquire a package.
2. Verify its manifest, integrity and applicable trust policy.
3. Resolve dependencies and execution requirements.
4. Review required capabilities and installation changes.
5. Stage the installation.
6. Commit the verified installation transaction.
7. Register the application and publish its .nord object.

Registration must not expose an incomplete installation.

Requested permissions do not constitute granted permissions.

## Transactional installation

Installed executable payloads are versioned and immutable
during normal execution.

Updates prepare new installation generations before
activating them.

Previous generations and their dependencies may be retained
for rollback.

Failed or interrupted transactions must leave a recoverable
installation state.

Package installation must not permit unrestricted privileged
installation scripts.

Application data migrations require explicit consideration
of rollback compatibility.

## Portable application export

Nord Files may recognize the transfer of a .nord object
to external storage and request a portable .npkg export.

Thor assembles the application and its complete
redistributable non-system dependency set.

A compatible destination system can import the package
offline and reuse dependencies already present.

Exporting software does not automatically export personal
documents, private application data or credentials.

## Removal

Uninstallation removes application registration and
unneeded executable installations.

Personal documents and preferences are preserved by default.

Shared libraries remain installed while required by active
installations or retained rollback generations.

Garbage collection removes unreferenced resources according
to the system's retention policy.

## Distribution

Thor supports:

- Official Nord software repositories.
- Independent third-party repositories.
- Standalone local packages.
- Offline portable packages.
- Authorized developer installations.

A centralized Nord Software account or marketplace is
not a prerequisite for software distribution.

## Subsystem integration

Thor coordinates foreign application and runtime
installation through the appropriate subsystem interfaces.

Bifrost manages compatibility runtime configuration
and execution.

Foreign package-management mechanisms must not acquire
authority over the NordOS host.

## Proposed command interface

    thor install
    thor remove
    thor search
    thor list
    thor info
    thor verify
    thor export
    thor rollback
    thor gc

Command arguments and service interfaces remain subject
to implementation design.
