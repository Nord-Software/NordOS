# Nord Software development dashboard

See [Current project state](PROJECT-STATE.md) for release and component readiness. This guide covers the developer workflow.

The independent NordOS desktop is the active integration target.
Use this page for milestones and `./forge status --all` for live local revisions.
Add `--online` to query Git remotes. The status command never changes a checkout.

| Milestone | Scope | How to verify |
| --- | --- | --- |
| Current | One workspace, one desktop build, one recoverable development VM | `./forge update` twice. The second run keeps the same disk. |
| Validated in development VMs | Native application lifecycle and shared dependencies | See the [Nord Write lifecycle](../implementations/nordos-independent/tests/write-lifecycle.md), [software lifecycle](../implementations/nordos-independent/tests/software-lifecycle.md) and [dependency reuse](../implementations/nordos-independent/tests/dependency-reuse.md) trials. |
| Foundation | Provision an independent desktop from a completed build | `./forge deploy --foundation DIR` checks the exported VM in a graphical snapshot before activation. |

## Automated development workflow

The managed development workstation can automatically
synchronize, build and deploy validated main-branch revisions.

Component changes are integrated through CI-gated dependency
pull requests. Local systemd user services select compatible
foundations, refresh the development VM and stage public releases.

Routine manual rebuilds are no longer required when automation
is enabled. Local feature branches can still be built and tested
through Forge.

See [Update and release infrastructure](AUTOMATION.md) for
scheduling, administration, publication and recovery.

### Persistent foundation upgrades

Unlike a fresh deployment, a foundation upgrade preserves the
existing Application Space and User Space volumes.

With the VM stopped and automated services idle, use:

    ./forge upgrade --foundation DIR

Replace DIR with a completed compatible foundation directory.

The automated update service selects the appropriate foundation
and deployment operation. Previous generations remain available
for rollback.

## Fresh foundation desktop

Use the output directory printed by `./forge foundation --jobs 8`. A completed
build has a `foundation.json`, its Buildroot SDK, an ext4 root image and a
matching Btrfs kernel. A configuration-only run cannot be deployed.
Use a separate VM root to try the new desktop alongside the daily VM.

```bash
cd ~/Development/NordOS
foundation="$HOME/Development/Builds/NordOS/foundation-XXXXXXXX"
export NORD_VM_ROOT="$HOME/Development/VMs/NordOS/$(basename "$foundation")"
./forge deploy --foundation "$foundation"
./forge status
./forge run --gallery
```

Replace `foundation-XXXXXXXX` with the actual build name. Keep the same
`NORD_VM_ROOT` for later commands on this VM. Unset it to return to the
default VM. Every fresh `deploy --foundation` operation starts with empty user
data and a new Application Space. An existing managed desktop in the chosen
VM root becomes the rollback target only after the new desktop passes.
Use plain `./forge deploy` to refresh the current generation and preserve its data.
Use `./forge rollback` to swap complete generations.

Forge checks the manifest, configuration, lock, kernel and root filesystem,
then tests the desktop using the foundation SDK in a separate CMake cache.
Keep the trusted build directory in place for refreshes. The manifest records
input hashes for integrity checks. It does not establish bit-for-bit
reproducibility. Staging needs the usual desktop tools plus `mkfs.btrfs`,
`blkid` and `btrfs`. Only private copies are booted. The migration checks the
copied tree and mounts by UUID. Provisioning runs the ACL, reflink, Dashboard
and Dock tests. Fresh deployments and refreshes install Heimdall's socket and
per-connection service and establish a private request queue on Application
Space. The final QEMU snapshot checks that an unprivileged desktop request
reaches Heimdall and remains pending without approval, then starts the
isolated graphical session with the normal disk order. The test request
disappears with the snapshot. The cache under
`Builds/NordOS/forge/foundations/<manifest-prefix>` contains
`appspace-migrate.log`, `desktop-prepare.log` and `desktop-boot.log`.

The `nordtest` desktop can request installations. No administrator, signing
grant or example application is imported. For approvals, follow the
[managed installation workflow](../implementations/nordos-independent/tests/managed-install.md).

## User Space on Btrfs

To migrate the selected desktop on a private copy, stop it and run the
[storage trial](../implementations/nordos-independent/tests/forge-appspace.md)
with `--user-space --headless`. It prints a separate VM root and leaves the
original desktop selected. Use `./forge deploy --user-space` to migrate the
selected generation in place via a verified replacement. For a new empty
desktop, combine `--user-space` with `--foundation DIR`.

Plain rebuilds preserve the storage layout. `./forge status` reports the
User Space UUID or indicates that it lives on the root disk. Rollback
switches the entire generation, including personal files.

### Virtual User Space session storage

On desktops with a dedicated User Space volume, Forge provisions two private
directories for the desktop broker. Under `/UserSpace/System/VirtualUserSpace`,
`Sessions/<uid>` holds a separate working directory for each execution and
`Recovery/<uid>` holds conflicting edits. Root owns the parent directories
(mode 0711). The desktop account owns its private directories (0700).
Applications receive scoped projections through the existing User API.
The app sandbox enforces isolation from the broker. An unrestricted host
process running as the same account can still access these directories.

The broker validates the recorded UUID, mount restrictions and directory
ownership. If the configured storage becomes unavailable, the broker stops
writeback. A successful close removes the working directory. If a conflicting
edit cannot be preserved, keep the working directory for recovery. The broker
does not sweep abandoned sessions. Desktops without a dedicated volume keep
their existing temporary storage and home-directory recovery paths.

For a source on the verified User Space volume, the broker creates a
separate file with a Btrfs reflink. Working copies, imports, directory
snapshots, staged saves and recovery files can share unchanged extents.
A failed clone stops the operation. Legacy desktops and transfers across
filesystems use byte copies. The broker still checks authorization, detects
conflicts and hashes writable documents for change detection. Large editable
files can therefore take time to open or synchronize.

A read-only directory drop can include up to 128 GiB of logical data when
every eligible file must be cloned. The byte-copy limit remains 512 MiB.
Both paths retain the limits of 4,096 entries and 32 levels of recursion.
New data, changed blocks and metadata still require free disk space.

### Application-facing virtual home

The trusted desktop account can grant a library and a separate editable
project to the same application. For example, use the registered application
ID and existing paths in the guest in place of these example values.

```bash
app=music-app
nord-user-api permissions grant-directory --read-only "$app" "$HOME/Music/Samples"
nord-user-api permissions grant "$app" "$HOME/Music/Project.song"
nord-user-api permissions list "$app"
```

On the next resource-aware launch, the app sees the library at
`/home/nord/Music/Samples` and the project at `/home/nord/Music/Project.song`.
The broker builds a private snapshot of the library and the Kernel API binds
it read-only. Nested folders and empty directories are preserved. Hidden
entries, links, executable files and other excluded resources stay out.
No per-sample writeback grants are created. Project saves still use the
document broker. The same directory size and entry limits apply as for drops.

The trusted CLI can also synchronize existing eligible files in a folder
with `grant-directory` without `--read-only`. Overlapping read-only and
writable grants are rejected. Applications can request one-time directory
snapshots, but cannot issue these persistent management commands through
their API channel.

Use `nord-user-api permissions revoke-directory "$app" ID` with the folder
ID from `list`. The broker rechecks the original grant ID at launch.
An already running app retains its read-only snapshot until exit. Close
and relaunch it to pick up changes to the library or permissions.

## Daily workflow

Open `~/Development` on Fedora for both editor and terminal sessions.
After adoption the workspace launcher points to `NordOS/forge`. All of these
commands also work from the NordOS repository.

```bash
./forge status
./forge update
./forge run
```

- `update` syncs the desktop inputs, checks the protocol, builds incrementally, tests the SDK and refreshes a changed desktop. Shut down the VM first.
- `update --offline` uses the current checkout and lock. Use `update --all` online to also fast-forward installed independent projects such as Nord Write. This updates their sources. Application installation still goes through Thor.
- `sync --dry-run` fetches revisions and prints the plan. `sync` applies the plan without building. Forge reads the incoming NordOS lock before changing any branch. Clean local NordOS commits ahead of origin are retained. A pin that requires going backwards, an unrelated branch, local edits or an incompatible protocol stops sync. Forge never pushes, resets or stashes. If an external error interrupts a fast-forward, inspect status and rerun.
- `check` verifies external pins. `sdk` stages the Toolkit. `build` builds the desktop. `test` also compiles a separate Shell consumer and compares binaries.
- `preview --gallery` starts a disposable session. Its changes disappear when QEMU closes. For saved work use `run` or `run --gallery`.
- `deploy` tests local sources, including work on a development branch. It builds a fresh VM from a copy of the installed disk when inputs change. Use `deploy --rebuild` to request another copy explicitly.
- `rollback` swaps the previous and current disks. Each retains its own documents. Never delete an older generation without checking for saved work.

## What lives where

| Location under the workspace | Role |
| --- | --- |
| `NordOS/desktop/NordShell` and `NordOS/desktop/NordCompositor` | Source and tests versioned with the OS. Commit desktop changes in NordOS. |
| [Desktop lock](../implementations/nordos-independent/forge/desktop.lock.json) | Pinned Toolkit, Framework, Icons, Skia, Thor and Heimdall revisions. |
| `Builds/NordOS/runtime` | Existing Buildroot compiler and sysroot. Keep this environment in place. |
| `Builds/NordOS/forge` | Rebuildable CMake output and staged SDK, shared by Forge and nord-dev. |
| `VMs/NordOS` | Private persistent VM generations, current and previous pointers. Keep outside Git and build cleanup. |
| `Backups/nord-before-forge-*` | Original checkouts, branches, stashes and original installed disk. Keep private. |

`NORD_BUILD_ROOT` selects the existing Buildroot tree. `NORD_FORGE_ROOT` and
`NORD_VM_ROOT` select separate build and VM directories. `SKIA_SOURCE_DIR`
selects a pinned checkout. Without `--foundation`, the first deployment uses the previous Shell
desktop if present, then `NORD_VM_IMAGE` or the configured Thor installation
image. It needs the independent SDK, Skia sources, QEMU, debugfs, CMake,
Ninja, Git and Python 3.11 or newer. A desktop refresh keeps the base
operating system and installed applications. It does not rebuild Buildroot.

## One-time Fedora migration

The migration handles the original pair of workspaces that already share
the staged SDK and persistent desktop. Close the guest and pause editors
and builds. From the integrated NordOS checkout outside `~/Development`, run

```bash
./forge adopt
./forge adopt --apply
```

The first invocation checks existing paths, histories and disk integrity.
The second fast-forwards local NordOS in Development, rebuilds the SDK,
boots a copy of the guest and runs the Dashboard and Dock tests. Only a
verified disk can become current. The original checkouts move into a private
backup. Compatibility links keep both old sets of source paths usable.
Open Development directly for future changes. A failed build can leave
the local NordOS branch advanced. Correct the reported problem and rerun
adoption before using the old launchers. No GitHub repository is archived.

## Updating this dashboard

Keep one current milestone here and use the [component inventory](COMPONENTS.md)
for ownership. Historical implementation notes describe older images.
For local regression tests run
`python3 implementations/nordos-independent/tests/test_forge.py` from NordOS.
