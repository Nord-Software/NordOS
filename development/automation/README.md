# NordOS Update and Release Infrastructure

NordOS uses an integrated development, deployment and release
pipeline to coordinate component repositories, maintain persistent
development environments and distribute bootable system images.

The infrastructure is managed through Nord Forge, GitHub Actions
and systemd user services.

## Architecture

```mermaid
flowchart TD
    A[Component repository update] --> B[Dependency synchronization]
    B --> C[NordOS dependency pull request]
    C --> D[Integration CI]
    D -->|Pass| E[Merge into main]
    D -->|Fail| F[Block integration]
    E --> G[Main branch CI]
    G -->|Pass| H[Foundation selection]
    H --> I[Reuse compatible foundation]
    H --> J[Build new foundation]
    I --> K[Local VM deployment]
    J --> K
    I --> L[Clean release staging]
    J --> L
    L --> M[Live ISO and source archive]
    M --> N[Artifact verification]
    N --> O[GitHub draft release]
    O --> P[Manual publication]
```

## Component Synchronization

NordOS maintains pinned component revisions in:

`implementations/nordos-independent/forge/desktop.lock.json`

The dependency synchronization workflow monitors the main branches
of the following repositories:

| Component | Responsibility |
|---|---|
| NordToolkit | Native graphical toolkit |
| NordFramework | Shared desktop infrastructure |
| NordIcons | System icon resources |
| NordThor | Package management |
| NordHeimdall | System management and authorization |

NordShell and NordCompositor are maintained within the NordOS
repository and participate directly in its integration builds.

Skia remains explicitly pinned rather than automatically tracking
upstream development.

GitHub Actions is scheduled to check component revisions every
15 minutes. When changes are discovered, the workflow updates
the dependency lock and creates or updates an integration
pull request.

Automatic merging is subject to repository branch protection
and required CI checks.

## Integration Validation

NordOS integration CI validates the synchronized component set
before deployment or release generation.

Validation includes:

- Forge synchronization and recovery tests.
- Dependency compilation.
- Native desktop and Shell tests.
- Compositor integration tests.
- NordOS build and system tests.

Failed integration checks prevent automatic merging.
Deployment and release services also require successful
main-branch CI for the selected revision.

## Foundation Management

The foundation contains the Buildroot-based operating system,
Linux kernel, native toolchain and foundational runtime
dependencies.

Foundation artifacts are accompanied by a manifest containing
source revisions, configuration hashes and artifact checksums.

The shared foundation selector evaluates existing builds against
the current foundation compatibility checks.

A compatible foundation is reused. If no compatible foundation
exists, Forge builds a new one.

This avoids recompiling the entire operating system for ordinary
desktop and application changes.

Both development VM deployment and release generation use
the same foundation selection mechanism.

Compatibility is determined by the currently implemented
manifest and source checks. These checks must evolve alongside
the operating system's foundational dependencies.

## Persistent Development Deployment

The development VM is maintained independently of public
release images.

Nord Forge supports three deployment paths:

| Operation | Purpose |
|---|---|
| Deploy | Create a new development environment |
| Update | Refresh an existing compatible environment |
| Upgrade | Replace the underlying system foundation |

An update refreshes desktop and runtime components while
retaining the existing compatible foundation.

A foundation upgrade replaces the underlying system image
while preserving the persistent Application Space and User
Space volumes.

The upgrade process preserves supported account identities,
installed applications, user files and desktop appearance
configuration.

Application Space and User Space use separate Btrfs volumes.
User Space is mounted with execution restrictions.

Forge stages a new VM generation, validates its integrity and
runs runtime smoke tests before activating it.

The previous generation is retained for rollback.

Rollback restores the previous VM generation, including its
associated storage state. Changes made after that generation
was created may not be present following rollback.

## Automated Release Generation

Public release images are generated in an isolated staging
environment rather than copied from the personal development VM.

The release pipeline:

1. Verifies successful integration CI.
2. Synchronizes pinned component revisions.
3. Selects or builds a compatible foundation.
4. Deploys a clean staging environment.
5. Generates a bootable Live ISO.
6. Collects corresponding source archives and build configurations.
7. Generates and verifies artifact checksums.
8. Uploads the artifacts to a GitHub draft release.

The development VM's personal files, account credentials and
installed application state are not used as release inputs.

Release tags use the following format:

`softglass-<12-character NordOS revision>`

### Release Assets

Each staged release includes:

- NordOS-SoftGlass-Live-x86_64.iso
- NordOS-SoftGlass-Live-x86_64.iso.sha256
- NordOS-SoftGlass-Sources.tar.zst
- NordOS-SoftGlass-Sources.tar.zst.sha256
- desktop.lock.json
- NordOS.revision
- README.md
- run-nordos-live.sh

Source distributions include pinned project sources, upstream
source archives, build configurations, Buildroot legal information
and release provenance.

Source packaging is not a certification of license compliance.
A comprehensive licensing audit remains necessary.

### Publication

Release generation and staging are automated. Public publication
requires explicit maintainer approval.

Review the draft and its assets before publishing:

```sh
gh release view "$TAG" --repo Nord-Software/NordOS
```

Publish an approved release:

```sh
gh release edit "$TAG" \
    --repo Nord-Software/NordOS \
    --draft=false \
    --prerelease=false \
    --latest
```

Set TAG to the approved release tag before running these commands.

## Scheduling

The development workstation runs two systemd user timers.

| Timer | Interval |
|---|---|
| nordos-update.timer | 15 minutes after service inactivity |
| nordos-release.timer | 30 minutes after service inactivity |

GitHub dependency synchronization operates independently
of the development workstation.

Local VM deployment and release generation require an available
development workstation, build dependencies, network access
and authenticated GitHub CLI access.

The local services use a shared automation lock to prevent
competing automated deployment and release operations.

The update service defers deployment when a QEMU process
is detected at startup. Do not launch the development VM
while an update is in progress.

## Administration

Run Forge commands from the NordOS repository root.

### Inspect the Development Environment

```sh
./forge status
```

### Inspect Automation Timers

```sh
systemctl --user list-timers 'nordos-*'
```

### Trigger a Development Update

```sh
systemctl --user start nordos-update.service
```

### Trigger Release Generation

```sh
systemctl --user start --no-block nordos-release.service
```

### Monitor Deployment

```sh
journalctl --user -u nordos-update.service -f
```

### Monitor Release Generation

```sh
journalctl --user -u nordos-release.service -f
```

### Suspend Automation

```sh
systemctl --user stop \
    nordos-update.timer \
    nordos-release.timer
```

Stopping timers prevents new scheduled invocations but does
not terminate services that are already running.

### Resume Automation

```sh
systemctl --user enable --now \
    nordos-update.timer \
    nordos-release.timer
```

### Roll Back the Development VM

Suspend automation, shut down the development VM and ensure
no deployment or release operation is in progress before running:

```sh
./forge rollback
```

Resume automation when ready to accept subsequent updates.

## Failure Handling

Failed CI prevents integration or deployment of the affected
revision.

Failed VM staging does not activate the incomplete generation.

Failed release generation does not automatically publish
a public release.

An interrupted GitHub upload may leave an incomplete draft.
Existing releases are skipped by the scheduler, so incomplete
drafts require manual inspection and recovery.

## Security and Credentials

The dependency synchronization workflow uses the repository
secret NORD_AUTOMATION_TOKEN to authenticate its GitHub
operations.

Credentials must not be committed to source control or included
in release artifacts.

Local release publication uses the maintainer's authenticated
GitHub CLI session.

## Current Scope

The update infrastructure currently targets the NordOS
development environment and SoftGlass Live releases.

It is not yet an end-user operating system update service.

General multi-user foundation migration, unattended consumer
updates, comprehensive licensing validation and fully hosted
release infrastructure remain future development areas.
