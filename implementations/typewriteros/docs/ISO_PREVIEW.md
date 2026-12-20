# Nord Write bootable preview

**Historical preview.** This is a record of the earlier appliance image,
not a current download or installation guide. See the
[TypewriterOS 0.4.2 release](https://github.com/serjykalstryke/TypewriterOS/releases/tag/v0.4.2) for the later hardware-validated preview.

NordWriteOS 0.1 preview • November 24, 2026

The intended release image is `NordWriteOS-0.1-preview-amd64.iso`. This preview brings Nord Write and the local NordOS account/document backend into a minimal writing appliance for 64-bit Intel UEFI computers. The 2015 Intel MacBook Pro is the target hardware. The image built successfully and passed the virtual-machine checks recorded below. Physical MacBook testing remains pending.

## What this preview contains

The system opens Nord Write in a dedicated native WebKit window. Its accounts and document service run on this computer. Internet access does not connect this preview to a hosted NordOS service, and documents do not yet sync to another computer.

Nord Write can create browser-local documents without an account. You can also create an optional account in the local backend and save documents through the account/document service. The installer username and password belong to the operating system. A Nord Write account is separate, and no cloud account is created by the installer.

The included service is a development foundation. It stores writing documents rather than arbitrary files. There is no email verification, account recovery, sharing, collaborative editing, or end-to-end encryption. The local server can read stored document contents.

## Try it from USB

Write the ISO as a disk image to a spare USB drive. Writing the image erases that USB drive. On the MacBook, start the computer while holding **Option**, select **EFI Boot**, and choose the preview entry.

Use the preview to check the display, keyboard, trackpad, network controls, and writing experience before installing. The live environment keeps changes in temporary storage. Its documents, accounts, and browser settings disappear after restarting unless exported to another drive.

| Mode | Where writing is kept | What survives restarting |
| --- | --- | --- |
| USB preview | Temporary live-system storage | Files explicitly exported to another drive |
| Installed system | The selected OS user's local storage | Saved drafts, local service documents, accounts, and browser state |

Use **Export** in Nord Write to save a Markdown copy to a mounted external drive. Verify the exported file is on that drive before shutting down the preview.

## Install

Start from the USB and choose the installer entry. Select the installation drive, choose an OS username and password, review the drive details, and type **ERASE** to confirm.

**Installation erases the entire selected drive.** It does not preserve an existing macOS installation or create a dual-boot partition. Back up anything needed from that drive before proceeding.

When installation completes, shut down, remove the USB, and restart the system. The writing session starts automatically as the chosen OS user. Create an optional Nord Write account separately from inside the application.

The installer copies the immutable live-system image rather than the running preview's writable home directory. A fresh installation opened an empty workspace, separate from the USB preview draft. The staged image contains no account database or browser profile.

## Writing and system controls

- Choose **On this device** to write without an account.
- Use **Save to cloud** to make a copy in this computer's local account/document service. In this preview, the word “cloud” describes the service boundary rather than remote hosting.
- Use **Export** for a Markdown file under your control. Browser drafts and revision history do not replace an independent backup.
- Press **F1**, or **Fn+F1** when the keyboard uses media keys, for the system menu.
- Press **Ctrl+Alt+W** for network settings. On a Mac keyboard, Alt is Option.
- Press **Ctrl+Alt+Shift+Q** to shut down.

Keep the same native application profile when returning to existing drafts. Clearing its browser data removes browser-local drafts and cached copies. Removing or replacing the backend data directory removes local service accounts and documents.

## Installed components and data ownership

The `nord-write` Debian package owns the app bundle and native host. Its `nordos-cloud` dependency owns the backend and pinned runtime. The installer verifies that selected package before completing installation.

| Location | Responsibility |
| --- | --- |
| `/Applications/Nord Write.app` | Installed application identity, launcher, and writing resources |
| `/usr/local/bin/nord-write-host` | Dedicated native application host |
| `/opt/nordos-cloud/cloud` | Local backend payload, with a private runtime supplied by the package |
| `~/.local/state/nordos-cloud` | Per-user local backend accounts and documents |
| `~/.local/share/nord-write` | Per-user persistent WebKit profile, including browser data and cookies |
| `~/.cache/nord-write` | Disposable WebKit cache |

The application runs as the selected OS user. Its writable data stays outside the installed app and backend code. Package installation and software removal are separate from deliberate document deletion.

The reference service retains at most 20 snapshots per document, limits document text to 1 MiB, and limits an account to 1,000 documents including deletion tombstones. Its 10 MiB quota includes retained snapshot text and titles. A permanent purge operation is not implemented. See [the cloud foundation](../cloud/README.md) for the API and remaining service work.

## Verification record

Verified November 24, 2026, using a fresh 12 GiB virtual drive and UEFI firmware. Tests used the delivered ISO attached as USB storage. The disk was installed with a custom OS username, then booted without the USB. The installed filesystem is approximately 1.6 GiB before user data.

- [x] Built `NordWriteOS-0.1-preview-amd64.iso`, 910,635,008 bytes.
- [x] Guest and delivered SHA-256 checksums match.
- [x] USB preview boots through UEFI and opens the dedicated Nord Write window.
- [x] Native WebKit writes a Markdown export through its graphical Save dialog.
- [x] A fresh installation starts with an empty workspace. The immutable source image has no user account database or writing profile.
- [x] Installation accepts a custom OS username/password and verifies the first-party app package.
- [x] Installed system boots without the USB and opens Nord Write automatically.
- [x] A device draft survives full shutdown and restart.
- [x] A local service account, sign-in session, and account document survive full shutdown and restart.
- [x] New account-document edits save successfully after restart.
- [x] The export dialog uses the chosen OS user's Documents directory.
- [x] F1 menu, network settings, and keyboard shutdown work.
- [ ] Export to a physical external USB drive.
- [ ] Display, keyboard, trackpad, Wi-Fi, suspend, and restart on the physical MacBook.

The backend API suite passed 25 tests on the Debian build machine. The earlier browser prototype suite passed 10 workflow tests. Native host behavior and installed persistence were exercised directly in the image, rather than inferred from those browser tests.

SHA-256:

```text
b5cf2ed28388d85f3604c88d3d90653c363efbba263b0827b9ea6a8d98c52863
```

This release does not include a hosted NordOS backend or cross-device cloud sync. The virtual machine had no external network adapter during writing/account/persistence checks, demonstrating that those functions work offline. Network settings opened successfully; a physical MacBook Wi-Fi join remains for hardware testing.
