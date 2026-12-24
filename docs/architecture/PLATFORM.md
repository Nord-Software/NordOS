# Nord Platform Architecture

Architecture baseline established December 3, 2026.

## Purpose

NordOS is an independently managed operating system and
universal application development platform.

The operating system defines the architectural environment
in which its components operate. Individual components
must not impose their inherited platform assumptions on
NordOS.

Implementation technologies are replaceable. Architectural
contracts define the enduring identity of the platform.

## Architectural principles

Architectural separation must exist in system operation,
not merely in its visual presentation. Hidden directories
and API conventions alone do not constitute isolation.

NordOS prioritizes personal content over implementation
details. Applications remain independent of their underlying
execution environments wherever possible.

Filesystem permissions, process isolation, capability
authorization and privileged services enforce the boundaries.

Developer Mode exposes authorized Application Space resources
without removing Kernel Space security boundaries.

Specialized Nord Software operating systems, including
TypewriterOS, are intended to share these architectural
contracts and common platform infrastructure.

## Architectural domains

NordOS separates computing into three architectural domains.

### User Space

User Space contains personal content, source documents,
preferences and user-facing application objects.

It does not serve as an executable installation environment.

The Applications directory contains non-executable .nord
objects representing installed applications.

### Application Space

Application Space contains installed executable software,
application libraries, development environments, system
services and compatibility subsystems.

Application installations and execution are managed
through authorized system interfaces.

#### Trusted System Infrastructure

Application Space contains a protected System subdivision
that exists independently of all application execution
environments.

The logical filesystem hierarchy is:

    /ApplicationSpace/System
    /ApplicationSpace/NordOS
    /ApplicationSpace/Linux
    /ApplicationSpace/Windows
    /ApplicationSpace/Darwin

Trusted System Infrastructure hosts the operating system's
shared services, authorities, desktop shell and management
facilities.

NordShell is a trusted system component, not an ordinary
application within the Nord Native Environment.

Trusted components receive individually authorized
capabilities according to their responsibilities. Membership
in System does not confer unrestricted administrative
authority.

The independent Linux foundation uses dedicated Btrfs
subvolumes for System and supported execution environments.

Ordinary applications must not receive filesystem visibility
of protected system infrastructure or unrelated application
installations. Mount namespaces, process identities and
capability enforcement establish these boundaries.

Subvolume separation alone does not constitute isolation.

Application-facing API endpoints remain accessible through
explicitly authorized communication channels.

Developer Mode grants authenticated access to authorized
system management operations without impersonating trusted
system components or granting unrestricted root access.

### Kernel Space

Kernel Space contains the privileged infrastructure
responsible for kernel operation and hardware interaction.

Ordinary users and applications do not receive unrestricted
access to this domain.

## Architectural interfaces

The Nord User API mediates authorized interactions between
User Space and Application Space.

The Nord Kernel API mediates authorized platform operations
and capabilities between Application Space and Kernel Space.

These are architectural contracts. Their enforcement must
be supported by the underlying operating-system security
and isolation mechanisms.

## Virtual User Space

Virtual User Space connects User Space and Application Space for the
lifetime of one execution. An app can have persistent permission to use a
file or folder. Each launch still gets a fresh view and its own session.

![The music editor sees the broker’s session files in its temporary home. Only the editable project has a save path back to User Space.](../images/virtual-user-space.svg)

### From a permission to a file

1. The [User API permission manager](../../system/user-api/nord_user_api/permission_manager.py)
   checks the app's grants. In the [music example](../DEVELOPMENT.md#application-facing-virtual-home),
   the editor can synchronize one song and read a folder of samples. Granting
   the song leaves the other files in its parent folder private.
2. On a dedicated User Space volume the [session broker](../../system/user-api/nord_user_api/resource_session.py)
   creates a private directory under `/UserSpace/System/VirtualUserSpace/Sessions/<uid>/`.
   It prepares a working file for the song and a snapshot of eligible samples.
   A writable folder grant covers eligible existing files individually.
3. The [Kernel API](../../system/kernel-api/nord_kernel_api/adapters/linux_virtual_home.py)
   maps the session directories into the app's temporary home. The editor can
   write to `/home/nord/Music/Project.song` and read from
   `/home/nord/Music/Samples/`. These paths expose the broker's session files
   through mounts. The user's real home stays outside the sandbox. Writes
   reach the working file directly, avoiding a second copy across volumes.

### From an edit to a save

Writes in the app's home change the working file. For synchronized documents,
the [writeback monitor](../../system/user-api/nord_user_api/linux_writeback_monitor.py)
detects writes when the app closes a file or moves a replacement into place.
The broker also checks for unsaved changes at session close. The read-only
snapshot has no writeback target.

Before a [save](../../system/user-api/nord_user_api/document_writeback.py),
the broker checks the grant and the original file's identity and version.
It stages the new version beside the original, preserves metadata, rechecks
the files and atomically replaces the original. A conflicting edit blocks
replacement. At close the broker tries to preserve unsynchronized edits in
`/UserSpace/System/VirtualUserSpace/Recovery/<uid>/`. If recovery fails,
it retains the working directory. A successful close removes the session.

Revoking a writable grant blocks further saves under that grant. Revoking
a read-only library excludes it from the next launch. An already running
process keeps the snapshot it received until it exits.

### What Btrfs shares

On the verified Btrfs User Space volume, the broker reflinks eligible working
copies, snapshots and staged saves. Each file has a distinct identity. Btrfs
shares unchanged data extents and allocates space for writes and metadata.
An app that rewrites an entire file can still allocate the full file's worth
of data. The broker stages a complete file. Btrfs handles block sharing
without requiring the broker to compute a byte-level patch.

Reflinks stay within one filesystem. Legacy setups without a dedicated User
Space volume use temporary storage, and transfers across filesystems use
byte copies. A required reflink failure stops the operation. The
[storage trials](../../implementations/nordos-independent/tests/forge-appspace.md#user-space-trial)
check sharing, isolated edits, conflicts and revocation. Thor applies the
[same storage technique to libraries](THOR.md#dependency-architecture)
within the separate Application Space volume.

## Nord Application Objects

The .nord extension is reserved for non-executable
representations of registered applications.

A Nord Application Object identifies an application through
declarative information, including:

- Registered application identity.
- Display name.
- Icon reference.
- Description and discovery metadata.

Application objects do not contain executable entry points
or independently confer execution authority.

The Nord User API resolves the application identity against
the authoritative installation registry and initiates
authorized execution in the appropriate environment.

Native, Linux, Windows and macOS applications share this
user-facing representation.

Installing an application publishes its application object.

Updating an application preserves its registered identity.

Uninstalling an application removes its application object
and registration without deleting personal documents.

## Developer Mode

Developer Mode exposes appropriate Application Space
resources for authorized development and inspection.

Kernel Space remains protected.

Developer Mode does not automatically grant unrestricted
privileged execution or bypass resource authorization.

## Execution environments

Application Space distinguishes the following environments:

- Nord Native Environment.
- Nord Linux Subsystem.
- Nord Windows Subsystem.
- Nord Darwin Subsystem.

Each environment maintains its own execution requirements,
libraries and runtime compatibility contracts.

The native Nord environment remains distinct from foreign
application compatibility environments, even when the host
and a subsystem use related underlying technologies.

## Nord Platform Contract

The Nord Platform Contract is the shared, versioned,
machine-readable architectural authority consumed by
Nord installation, packaging and maintenance infrastructure.

It defines:

- Filesystem organization and resource ownership.
- Permitted installation destinations.
- Application identity and registration.
- System Library interfaces and compatibility.
- Subsystem boundaries.
- Service registration.
- Resource authorization.
- Protected platform resources.
- Boot, deployment and recovery requirements.

The concrete schema and implementation mechanisms remain
subject to engineering design.

## Infrastructure responsibilities

- Forge produces software artifacts and system compositions.
- Thor manages package installation and lifecycle.
- Heimdall maintains system integrity and coordinated updates.
- Bifrost manages compatibility environments.
- Nord Installer provides the graphical installation experience.

All infrastructure must conform to the Platform Contract.

## Technology independence

Existing open-source projects may be adopted, adapted,
forked or replaced according to NordOS requirements.

No specific kernel, compatibility engine, virtualization
technology, archive implementation or storage mechanism
is mandated by this architecture.
