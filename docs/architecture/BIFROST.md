# Bifrost: The Nord Subsystem Manager

Proposed repository identity: NordBifrost

**Status: planned architecture.** Bifrost is not yet an
implemented subsystem manager. Existing Linux compatibility
runtime experiments do not establish the complete subsystem
contract described below.

## Purpose

Bifrost provides unified management of independently
developed compatibility environments within Application
Space.

The subsystem architecture does not mandate a particular
compatibility technology.

## Subsystem projects

- NordLinuxSubsystem.
- NordWindowsSubsystem.
- NordDarwinSubsystem.

Each subsystem is independently developed, versioned
and maintained.

The Nord Native Environment is separate from foreign
application compatibility subsystems.

## Nord Subsystem Contract

Each subsystem must provide defined capabilities for:

- Foreign application installation.
- Registered application execution.
- Runtime configuration and version management.
- Graphical integration with Nord Compositor.
- Authorized access to User Space resources.
- Authorized hardware and graphics capabilities.
- Networking policy integration.
- Application registration.
- Maintenance, recovery and diagnostics.

These requirements define a common management contract,
not a common implementation technology.

## Runtime independence

Foreign applications may encounter the filesystem and
runtime conventions they expect within their execution
environment.

These conventions must not dictate the organization of
the NordOS host.

Multiple runtime versions may coexist where application
compatibility requires them.

Applications retain defined runtime compatibility
requirements.

## Integration

Thor distributes and installs subsystem components.

Bifrost manages subsystem configuration and execution.

Heimdall coordinates maintenance and compatible updates.

The Nord User API resolves application identities and
mediates authorized access to user resources.

The Nord Kernel API provides the permitted platform
capabilities required by subsystem implementations.

## User experience

Foreign applications appear as ordinary .nord application
objects within User Space.

Users do not need to navigate a foreign runtime or its
installation directories to launch an application.

## Implementation neutrality

No particular compatibility engine, virtualization
technology, translation layer, programming language
or runtime implementation is selected by this specification.

Candidate technologies will be evaluated against the
Nord Subsystem Contract.
