# Forge: The Nord Build and Distribution System

The current [Forge command](../DEVELOPMENT.md) ships with NordOS and manages
the independent desktop. The current workflow synchronizes pinned sources,
builds and tests the SDK and desktop, and deploys recoverable VM generations.
A fresh Buildroot foundation can be built and deployed separately from a
desktop refresh. See the [foundation workflow](../DEVELOPMENT.md#fresh-foundation-desktop).

The rest of this document describes the broader distribution design.
The proposed command list is not a guide to the current CLI; use
`./forge --help` for implemented commands.

## Implemented distribution infrastructure

Forge now supports automated component integration,
compatible foundation selection, persistent foundation
upgrades and clean release staging.

GitHub Actions and workstation systemd services coordinate
the development pipeline. Public release publication remains
a maintainer decision.

See the [implemented update and release system](../AUTOMATION.md).
The proposed interfaces below describe the broader design,
not additional implemented commands.

## Purpose

Forge provides consistent software build, packaging and
distribution infrastructure for Nord Software.

It coordinates existing build systems rather than require
replacement of compilers and application build tools.

## Responsibilities

- Prepare managed and isolated build environments.
- Resolve build-time dependencies.
- Coordinate compilation and testing.
- Produce compliant Nord packages.
- Validate package metadata and payloads.
- Integrate artifact signing.
- Publish versioned software artifacts.
- Assemble validated system compositions.
- Produce operating-system installation images.

## Platform awareness

Forge consumes the Nord Platform Contract.

Generated software artifacts declare their target
execution environments, dependencies, permitted installation
requirements and compatibility constraints.

Thor enforces the applicable contracts during installation.

## Development profiles

Proposed profiles include:

- native: NordOS native applications.
- linux: Linux application targets.
- windows: Windows application targets.
- darwin: macOS application targets.
- system: NordOS system infrastructure.

Profiles build upon the existing managed SDK concept.

Forge may coordinate platform-specific toolchains and
build hosts as required by the selected target.

## Product compositions

Forge provides shared distribution infrastructure for
NordOS and TypewriterOS.

TypewriterOS is intended to become a dedicated writing
operating-system composition rather than maintain an
unnecessarily independent distribution toolchain.

The same infrastructure may support future Nord Software
operating-system products.

## Proposed command interface

    forge init
    forge configure
    forge build
    forge test
    forge package
    forge validate
    forge sign
    forge publish
    forge compose nordos
    forge image nordos

## Integration

Forge produces software and system compositions.

Thor installs and manages software packages.

Bifrost manages compatibility execution environments.

Heimdall coordinates system maintenance and recovery.

## Implementation neutrality

The current development implementation uses Python and shell
orchestration, Buildroot, QEMU, GitHub Actions and GitHub Releases.
Future distribution mechanisms remain subject to engineering design.
