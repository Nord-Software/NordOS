# NordOS

NordOS is an independent Unix-like operating system and development platform
from Nord Software. It separates your files, the software you run and the
hardware it uses into [three Spaces](#architecture).

We build the system with Buildroot and Linux. [Nord Shell](desktop/NordShell)
and [Nord Compositor](desktop/NordCompositor) provide the Wayland desktop.

**[Try SoftGlass Live](https://github.com/serjykalstryke/NordOS/releases/tag/softglass-live-2026.12)** ·
[Download the x86-64 ISO](https://github.com/serjykalstryke/NordOS/releases/download/softglass-live-2026.12/NordOS-SoftGlass-Live-x86_64.iso) ·
[Watch the 22-second demo](https://github.com/serjykalstryke/NordOS/releases/download/softglass-live-2026.12/NordOS-SoftGlass-Return.mp4) ·
[Project status](docs/PROJECT-STATE.md)

<p>
  <a href="docs/images/softglass-gallery.png"><img src="docs/images/softglass-gallery.png" width="49%" alt="Toolkit Gallery showing SoftGlass controls and sample tiles on the Nord Shell desktop"></a>
  <a href="docs/images/softglass-prompt.png"><img src="docs/images/softglass-prompt.png" width="49%" alt="Nord Guest unlock prompt over the moving layers of SoftGlass Mountain"></a>
</p>

*Toolkit Gallery and the Nord Guest lock screen in SoftGlass Live, December 2026.*

## Try the desktop in a VM

**SoftGlass Live** boots straight into Nord Shell as **Nord Guest**. This
developer preview runs in memory and discards changes on shutdown. It has
no hardware installer or application installation demo.

On Linux with QEMU installed, extract the [VM bundle](https://github.com/serjykalstryke/NordOS/releases/download/softglass-live-2026.12/NordOS-SoftGlass-Live.zip)
and run this command from the extracted folder.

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

### One song, a whole sample library

Suppose you want a music app to edit one song and read a library of samples.
The [virtual home example](docs/DEVELOPMENT.md#application-facing-virtual-home)
shows how the development VM handles those two permissions.

1. **Launch.** Your `Applications` folder in **User Space** holds a non-executable `.nord` pointer. The [Nord User API](system/user-api) matches it to an installation in **Application Space**, where the app runs.
2. **Edit.** The User API prepares a writable copy of the song and a read-only snapshot of the samples. The [Nord Kernel API](system/kernel-api) uses the Linux kernel in **Kernel Space** to confine the app to this private view of your files, called **Virtual User Space**.
3. **Save.** The User API checks permission and looks for conflicting edits before writing changes back to the original song.

On a dedicated Btrfs User Space volume, [reflinks](implementations/nordos-independent/tests/forge-appspace.md#user-space-trial)
let the snapshot share unchanged disk blocks with the original library.
Application Space uses the same technique on its own volume for
[shared dependencies](implementations/nordos-independent/tests/dependency-reuse.md).
Sharing disk blocks gives the app no additional permissions.

The [platform design](docs/architecture/PLATFORM.md) describes the intended
boundaries. Enforcement is still in development.

## What works in the development VM

[Forge](docs/DEVELOPMENT.md) builds and manages a persistent VM for testing
features beyond the live preview.

- **Install and publish.** [Thor](https://github.com/serjykalstryke/NordThor) verifies signed `.npkg` packages and manages dependency versions. [Heimdall](https://github.com/serjykalstryke/NordHeimdall) coordinates separate approvals to install an app and make it available for use.
- **Find and launch.** The Dashboard and [Nord Software Center](https://github.com/serjykalstryke/NordSoftwareCenter) use the User API to [discover registered apps](implementations/nordos-independent/tests/software-lifecycle.md). The Dashboard can launch them.
- **Keep your work.** [Nord Write](https://github.com/serjykalstryke/NordWrite) can reopen and save authorized documents. The [lifecycle test](implementations/nordos-independent/tests/write-lifecycle.md) removes and reinstalls the app, then checks that saved drafts survived.

## Where we're headed

We want people to choose tools for the work they do and let NordOS manage
the software those tools need. That means supporting open standards, keeping
local work account-free and making AI assistance optional.

- **Desktop.** SoftGlass uses translucent controls, recessed symbols and light to show which actions are available. We're bringing those controls to more native apps and working toward system-wide search and task-oriented workspaces.
- **Software distribution.** We're working toward a public package catalog, graphical installation through Nord Software Center and system updates coordinated by Heimdall.
- **Compatibility.** The goal is to run native Nord apps alongside software from other ecosystems in managed environments within Application Space. We've tested a Linux compatibility runtime. A separately managed Linux subsystem and the Windows and Darwin (macOS) subsystems are planned.

## Develop with NordOS

[Nord Toolkit](https://github.com/serjykalstryke/NordToolkit) provides native
controls built with C++20 and Skia. Its [portable SDK](https://github.com/serjykalstryke/NordToolkit/releases/tag/v1.0-preview1)
also targets Linux, Windows and macOS. Shell and Compositor live in this repository.

Start with the [Forge setup guide](docs/DEVELOPMENT.md#fresh-foundation-desktop).
In an initialized workspace, shut down the managed VM before rebuilding and
launching the Gallery.

```bash
./forge status
./forge deploy
./forge run --gallery
```

[Development guide](docs/DEVELOPMENT.md) · [Component inventory](docs/COMPONENTS.md) · [Architecture specifications](docs/architecture/README.md)

## License and history

Early prototypes used Debian and Cutefish before the move to an
[independent foundation](docs/milestones/independent-foundation-v7.md).
The [upstream history](docs/UPSTREAM.md)
and [original README](README.Cutefish.md) preserve that work. This repository
retains its [BSD-3-Clause license](LICENSE). Individual components and
dependencies retain their own licenses.
