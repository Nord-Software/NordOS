# NordOS SoftGlass Live

This x86-64 developer preview boots into Nord Shell as **Nord Guest**. The live session runs in memory. Exiting discards changes. Use the public demo password only in this guest.

## Try the desktop

1. Run `bash run-nordos-live.sh` from the extracted folder on a Linux host with QEMU. The launcher checks the image, creates an offline VM with four virtual CPUs and 4 GiB of RAM, and attaches no persistent disk.
2. Look for the Boreal Light mountain. Open **Toolkit Gallery** with the four-square icon on the left dock. The sample tiles in Controls illustrate the toolkit. The mountain icon on the dock opens the actual Dashboard.
3. Open Motion in the Toolkit Gallery, navigate to Wallpaper & Screensaver, and select Start screensaver and lock, or press Super + L inside the guest.
4. Watch the camera climb past the ridges and dip into the valley. The lighting moves across the sky. A software renderer uses a smaller frame at a lower refresh rate. Reduced motion keeps the still wallpaper. If the accelerated display fails on your host, run `NORD_GL=0 bash run-nordos-live.sh`.
5. Click or begin typing to show the Nord Guest prompt. **Escape** clears and hides it and leaves the screen locked. Try an incorrect password. Then type **password** and press **Enter** or click the arrow. Follow the peaks as the view settles into the desktop wallpaper before the dock and your windows reappear.
6. **Exit** at the bottom of the dock shuts down the VM.

For another hypervisor, attach the ISO as a bootable optical disc, use a VirtIO display and allocate at least 4 GiB of RAM. The tested configuration is QEMU/KVM. The guest is intended for UI evaluation. Keep private data outside it.

## Scope

The compositor manages the screensaver and secure input. A privileged authentication service validates account credentials through PAM. The public password belongs to the disposable guest account and uses standard NordOS session authentication. The user-facing account is Nord Guest. The underlying service identities still isolate the compositor and system services.

This build starts the screensaver on request. The desktop uses a single rendered frame. The locked scene projects seven shaded layers at different depths in real time on a 36-second loop. Unlock continues from the current view and eases home over 2.8 seconds. The artwork uses the Boreal Light palette baked into this image. Changing the palette at runtime, timed idle activation, application installation and compatibility demonstrations are outside this preview.
