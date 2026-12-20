# Nord Write 0.2.1 native preview

**Historical preview.** This is a record of the earlier appliance image,
not a current download or installation guide. See the
[TypewriterOS 0.4.2 release](https://github.com/serjykalstryke/TypewriterOS/releases/tag/v0.4.2) for the later hardware-validated preview.

## Try it on your MacBook

Write `TypewriterOS-Nord-Write-0.2.1-preview-amd64.iso` as a disk image to a spare USB drive. This overwrites the USB. On an Intel Mac, hold **Option** at startup, choose **EFI Boot**, then **Try TypewriterOS with Nord Write**. Use this entry to try writing, Wi-Fi and the trackpad while keeping the internal drive intact. Export anything you want to keep to another mounted drive before ending a live session.

**Install TypewriterOS erases the entire selected drive.** Back up your writing and other files before using the installer. Choose the drive, set the local OS account, review the confirmation, and type **ERASE**. Remove the USB after shutdown. The installed system signs into that local account and opens Nord Write.

The first-run guide includes a Network Settings button. **F1** reopens system controls. On a Mac keyboard you may need **Fn+F1**. **Ctrl+Alt+W** opens Wi-Fi settings and **Ctrl+Alt+Shift+Q** shuts down the appliance. Alt is Option on the Mac keyboard.

## Try the desktop app

On a Debian 13 amd64 PC with a compatible Wayland desktop, install `nord-write_0.2.1~preview20261126_amd64.deb` through a package installer. You can also run the following command from the download directory.

```sh
sudo apt install ./nord-write_0.2.1~preview20261126_amd64.deb
```

Open **Nord Write** from the applications list. This package includes the matching Cutefish toolkit libraries. Ordinary editing works without a cloud server, network connection or account. This release targets Linux PCs. Building a native Windows or macOS application needs a toolkit platform port.

## Write and organize

- Start typing in **My writing** or choose **New project**. Novel, short fiction, poetry, nonfiction, essay and freeform presets set the initial navigator. Choose which modules to show before creating the project.
- Use **Add / edit modules** to show, hide, rename or reorder modules. A poetry project can include Characters. Hiding Characters retains its writings for the next time you show it. Modules hold editable text records in this version.
- Select a project and a writing from the two selectors. The navigator shows writings within the active module. Use its up and down controls to order them. **Move to…** puts a writing into another project or module.
- The visible toolbar provides undo, redo, Markdown paragraph styles, bold, italic, indentation and find/replace. Font, size and alignment control the local writing view. **Read** renders the supported emphasis and heading marks. Export writes UTF-8 text with the author's indentation and stanza breaks.
- Local autosave protects work while you type. **Versions** shows local snapshots and lets you save a version explicitly or restore one. Restore first saves the displaced text. A writing keeps its latest 20 local versions.
- Choose **Focus Mode** or press **F11** for fullscreen writing. The toolbar, project and writing selectors, navigator, references and cloud controls stay available. **Exit Focus** or **Esc** restores the previous workspace. TypewriterOS always returns to its dedicated editor. On a desktop PC, window and application switching follow the host compositor.
- **Appearance** offers Boreal, Arctic and Tundra. Choose System, Light or Dark. Boreal is the initial palette. Resin controls sit in shallow wells, glow when engaged and keep a separate keyboard-focus outline. The manuscript uses an opaque reading surface. Its contents and export stay the same when you change appearance.

## Use Nord Cloud from two devices

Use a shared Nord Cloud server reachable from both devices. The optional `nordos-cloud` package contains the service and web editor. The project has no public account server in this preview. A loopback server on each computer creates separate accounts and libraries.

1. Open **Nord Cloud** in the first native app. Enter your server's HTTPS address and sign in or create an account. The OS login is separate.
2. Open the writing you want to share, then choose **Nord Cloud → Sync this draft**. Other local writings stay on the device.
3. On the second device, sign in to the same server and account. Open **My writing → Writings** to find the downloaded text. The web editor at that server also uses the account's document library.
4. Write offline on either device. The native app checks for changes in the background while signed in. **Sync now** requests an immediate exchange. Competing edits can produce a conflict copy so both texts remain available.

Sync currently carries individual titles and bodies. Project membership, module order, writing order, local version snapshots, and view-font settings belong to each device. The server also keeps its own document revision history. The server operator can read stored writing. Public account recovery and a managed hosting service remain open work. See the [private server guide](../cloud/README.md#private-sync-between-devices).

## Storage and migration

On an installed system, the current OS user owns the writing library at `$XDG_DATA_HOME/nord-write/library.sqlite3`, normally `~/.local/share/nord-write/library.sqlite3`. The versioned library keeps projects, writings and sync state together. A SQLite backup or a copy taken while the editor and sync workers are closed preserves the library. Keep that backup private because it may include the account's session token. Markdown export is a portable copy of an individual writing.

The appliance offers the user's Documents folder and accessible mounted removable drives when importing and exporting. The desktop app can use the host's file chooser. The earlier 0.1 appliance stored local drafts in WebKit. Export existing drafts as Markdown **before reinstalling the appliance**, then import them into this version. On an existing installation with the optional service package and WebKitGTK runtime, `nord-write-legacy` can open the original user's old profile. A clean installation has an empty library.

## Design scope

The native workspace follows the project and Focus Mode direction in the Nord Write handoff, using HIG v0.12 for visible, task-oriented controls and palette roles. The same workspace runs on the appliance and the desktop. This version offers ordered writings within modules, Markdown composition, local view typography and version recovery. Nested scenes, structured reference forms, a full rich-text layout engine, DOCX/EPUB/PDF export, and compositor-enforced desktop Focus isolation remain future work. The web companion is a document editor and does not implement the native project workspace.
