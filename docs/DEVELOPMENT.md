# Nord Software development dashboard

The independent NordOS desktop is the active integration target.
Use this page for milestones and `./forge status --all` for live local revisions.
Add `--online` to query Git remotes. The status command never changes a checkout.

| Milestone | Scope | How to verify |
| --- | --- | --- |
| Current | One workspace, one desktop build, one recoverable development VM | `./forge update` twice. The second run keeps the same disk. |
| Validated in development VMs | Native application lifecycle and shared dependencies | See the [Nord Write lifecycle](../implementations/nordos-independent/tests/write-lifecycle.md), [software lifecycle](../implementations/nordos-independent/tests/software-lifecycle.md) and [dependency reuse](../implementations/nordos-independent/tests/dependency-reuse.md) trials. |
| Next | Reproducible foundation provisioning | Build and boot a new base image without relying on an existing development disk. This is separate from a desktop refresh. |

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
| [Desktop lock](../implementations/nordos-independent/forge/desktop.lock.json) | Toolkit, Skia, Thor and Heimdall. Framework and Icons are required by CI and checked locally when present. |
| `Builds/NordOS/runtime` | Existing Buildroot compiler and sysroot. Keep this environment in place. |
| `Builds/NordOS/forge` | Rebuildable CMake output and staged SDK, shared by Forge and nord-dev. |
| `VMs/NordOS` | Private persistent VM generations, current and previous pointers. Keep outside Git and build cleanup. |
| `Backups/nord-before-forge-*` | Original checkouts, branches, stashes and original installed disk. Keep private. |

`NORD_BUILD_ROOT` selects the existing Buildroot tree. `NORD_FORGE_ROOT` and
`NORD_VM_ROOT` select separate build and VM directories. `SKIA_SOURCE_DIR`
selects a pinned checkout. The first deployment uses the previous Shell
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
