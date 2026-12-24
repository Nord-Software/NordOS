# NordOS

NordOS is an independent Unix-like operating system and development platform
from Nord Software. It separates your files, the software you run and the
hardware it uses into [three Spaces](#architecture).

We build the system with Buildroot and Linux. [Nord Shell](desktop/NordShell)
and [Nord Compositor](desktop/NordCompositor) provide the Wayland desktop.

**[Try SoftGlass Live](https://github.com/Nord-Software/NordOS/releases/latest)** ·
[Download the x86-64 ISO](https://github.com/Nord-Software/NordOS/releases/latest/download/NordOS-SoftGlass-Live-x86_64.iso) ·
[Watch the 22-second demo](https://github.com/Nord-Software/NordOS/releases/download/softglass-live-2026.12/NordOS-SoftGlass-Return.mp4) ·
[Project status](docs/PROJECT-STATE.md)

<p>
  <a href="docs/images/softglass-gallery.png"><img src="docs/images/softglass-gallery.png" width="49%" alt="Toolkit Gallery showing SoftGlass controls and sample tiles on the Nord Shell desktop"></a>
  <a href="docs/images/softglass-prompt.png"><img src="docs/images/softglass-prompt.png" width="49%" alt="Nord Guest unlock prompt over the moving layers of SoftGlass Mountain"></a>
</p>

*Toolkit Gallery and the Nord Guest lock screen in SoftGlass Live, December 2026.*

## Documentation

| Guide | Description |
|---|---|
| [Project status](docs/PROJECT-STATE.md) | Current capabilities and development priorities |
| [Platform architecture](docs/architecture/PLATFORM.md) | The three Spaces, APIs and security model |
| [Architecture specifications](docs/architecture/README.md) | Core system services and platform contracts |
| [Development guide](docs/DEVELOPMENT.md) | Forge, native development and persistent VMs |
| [Update and release infrastructure](docs/AUTOMATION.md) | Automated integration, deployment and release generation |
| [Component inventory](docs/COMPONENTS.md) | Nord Software projects and responsibilities |
| [All documentation](docs/README.md) | Complete documentation index |

## Try the desktop in a VM

**SoftGlass Live** boots straight into Nord Shell as **Nord Guest**. This
developer preview runs in memory and discards changes on shutdown. It has
no hardware installer or application installation demo.

On Linux with QEMU installed, download the ISO, its checksum and the launcher from the [latest release](https://github.com/Nord-Software/NordOS/releases/latest). Keep them in the same directory and run:

```bash
bash run-nordos-live.sh
```

The launcher checks the ISO and starts an offline VM with four virtual CPUs,
4 GiB of RAM and no persistent disk. For the smoothest motion, use KVM and
accelerated VirtIO graphics.

1. Open **Toolkit Gallery** with the four-square icon on the left dock. Its tiles are examples. The mountain icon opens the **Dashboard**.
2. Choose **Wallpaper → Start screensaver and lock**, or press **Super + L**. The camera moves through seven layers of colored resin in the Boreal Light mountain scene.
3. Click, type `password` and press **Enter**. The view settles back into the desktop wallpaper before your windows reappear. This public password only unlocks the demo.
4. Select **Exit** on the dock to shut down.

## Architecture

A document should outlive the app that created it. The three Spaces define
where your work lives, where apps run and how they reach the hardware.
Two APIs control what can cross those boundaries.

![User Space holds files and .nord references. The Nord User API connects it to Application Space, where software runs. The Nord Kernel API connects that software to Kernel Space and its drivers.](docs/images/nordos-architecture.svg)

Your `Applications` folder in **User Space** holds non-executable `.nord`
pointers. When you open one, the [Nord User API](system/user-api) looks up
the registered app in **Application Space**. The [Nord Kernel API](system/kernel-api)
uses the Linux kernel in **Kernel Space** to run the app in isolation.
Enforcement of the [full platform design](docs/architecture/PLATFORM.md)
is still in development.

### Virtual User Space

**Virtual User Space connects a running app to the files you let it use.**
The User API tracks which files and folders each app may read or change.
Permissions can persist across launches. Each launch gets a fresh session.
Suppose you let a music editor change one song and read a library of samples.

- **In Application Space**, the editor gets a temporary home at `/home/nord`. It can edit `Music/Project.song` and read `Music/Samples`. Your other projects stay outside that view.
- **In User Space**, the User API’s document broker keeps a private working copy of the song and a read-only snapshot of the samples.

The Kernel API maps those session files into the editor’s temporary home.
These are two views of the same working files. Edits through the app’s view
reach the broker’s copy directly, leaving your original untouched until save.

![The editor can change its working copy of Project.song. Only the User API can save that copy back to the original. Samples flow one way into a read-only snapshot.](docs/images/virtual-user-space.svg)

**On save**, the broker rechecks permission and verifies that the original
hasn't changed. If both checks pass, it stages the edited file and atomically
replaces the original. If someone else edited the song, their version stays
in place. When the session ends, the broker preserves conflicting edits
for recovery before cleaning up the temporary files.

On a dedicated Btrfs User Space volume, a **reflink** lets separate files
share unchanged blocks. Opening a 100 GiB sample library this way avoids
copying another 100 GiB of audio. Editing the song allocates space for
new writes. When the broker saves the whole song, Btrfs can reuse both the
unchanged blocks and the blocks the editor just wrote.

[How permissions and saves work](docs/architecture/PLATFORM.md#virtual-user-space) ·
[Try the music example](docs/DEVELOPMENT.md#application-facing-virtual-home) ·
[Storage tests](implementations/nordos-independent/tests/forge-appspace.md#user-space-trial)

### Private dependencies on shared storage

In **Application Space**, Btrfs lets apps share storage while each keeps
its own library versions. Each package declares its exact dependencies.
[Thor](https://github.com/Nord-Software/NordThor) verifies the libraries,
records the selection in a lockfile and creates private, read-only library
files in each app’s bundle. Reflinks let those files share disk blocks
with the verified library in Thor's store.

In the [dependency tests](docs/architecture/THOR.md#dependency-architecture),
an editor and a viewer both use version 1 of a library. A third app uses
version 2 alongside them. Removing the editor leaves the viewer’s library
intact. Once nothing needs version 1, Thor can reclaim it with separate
approval.

## What works in the development VM

[Forge](docs/DEVELOPMENT.md) builds and manages a persistent VM for testing
features beyond the live preview.

- **Install and publish.** [Thor](https://github.com/Nord-Software/NordThor) verifies signed `.npkg` packages and manages dependency versions. [Heimdall](https://github.com/Nord-Software/NordHeimdall) coordinates separate approvals to install an app and make it available for use.
- **Find and launch.** The Dashboard and [Nord Software Center](https://github.com/Nord-Software/NordSoftwareCenter) use the User API to [discover registered apps](implementations/nordos-independent/tests/software-lifecycle.md). The Dashboard can launch them.
- **Keep your work.** [Nord Write](https://github.com/Nord-Software/NordWrite) can reopen and save authorized documents. The [lifecycle test](implementations/nordos-independent/tests/write-lifecycle.md) removes and reinstalls the app, then checks that saved drafts survived.

## Where we're headed

We want people to choose tools for the work they do and let NordOS manage
the software those tools need. That means supporting open standards, keeping
local work account-free and making AI assistance optional.

- **Desktop.** SoftGlass uses translucent controls, recessed symbols and light to show which actions are available. We're bringing those controls to more native apps and working toward system-wide search and task-oriented workspaces.
- **Software distribution.** We're working toward a public package catalog, graphical installation through Nord Software Center and system updates coordinated by Heimdall.
- **Compatibility.** The goal is to run native Nord apps alongside software from other ecosystems in managed environments within Application Space. We've tested a Linux compatibility runtime. A separately managed Linux subsystem and the Windows and Darwin (macOS) subsystems are planned.

## Develop with NordOS

[Nord Toolkit](https://github.com/Nord-Software/NordToolkit) provides native
controls built with C++20 and Skia. Its [portable SDK](https://github.com/Nord-Software/NordToolkit/releases/tag/v1.0-preview1)
also targets Linux, Windows and macOS. Shell and Compositor live in this repository.

Start with the [Forge setup guide](docs/DEVELOPMENT.md#fresh-foundation-desktop).
In an initialized workspace, shut down the managed VM before rebuilding and
launching the Gallery.

```bash
./forge status
./forge deploy
./forge run --gallery
```

[Development guide](docs/DEVELOPMENT.md) · [Component inventory](docs/COMPONENTS.md) · [Architecture specifications](docs/architecture/README.md) · [Update infrastructure](docs/AUTOMATION.md)

## License and history

Early prototypes used Debian and Cutefish before the move to an
[independent foundation](docs/milestones/independent-foundation-v7.md).
The [upstream history](docs/UPSTREAM.md)
and [original README](README.Cutefish.md) preserve that work. This repository
retains its [BSD-3-Clause license](LICENSE). Individual components and
dependencies retain their own licenses.
