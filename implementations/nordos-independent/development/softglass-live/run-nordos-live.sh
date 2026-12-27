#!/usr/bin/env bash
# Boot the read-only proof of concept. No hard disk, network or host shares.
set -euo pipefail
cd -- "$(dirname -- "$(realpath -- "$0")")"
iso="NordOS-SoftGlass-Live-x86_64.iso"
if [[ -e "$iso.sha256" ]]; then sha256sum --check "$iso.sha256"; fi
if [[ ! -r /dev/kvm || ! -w /dev/kvm ]]; then
    echo "KVM unavailable. Software emulation can take several minutes to draw the Gallery." >&2
    cpu=(-accel tcg,thread=multi -cpu max)
else
    cpu=(-accel kvm -cpu host)
fi
video=(-display gtk -device virtio-vga,xres=1280,yres=800)
if [[ "${NORD_GL:-auto}" != 0 && -r /dev/dri/renderD128 && -w /dev/dri/renderD128 ]]; then
    video=(-display gtk,gl=on -device virtio-vga-gl,xres=1440,yres=900)
fi
# Expose audio hardware without requiring a particular host audio service.
audio_backend=none
audio_drivers="$(qemu-system-x86_64 -audiodev help 2>&1 || true)"

if grep -qx pipewire <<<"$audio_drivers" &&
   [[ -S "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pipewire-0" ]]; then
    audio_backend=pipewire
elif grep -qx pa <<<"$audio_drivers" &&
     [[ -S "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pulse/native" ]]; then
    audio_backend=pa
fi

audio=(
    -audiodev "$audio_backend,id=nordaudio"
    -device ich9-intel-hda
    -device hda-output,audiodev=nordaudio
)

exec qemu-system-x86_64 -name "NordOS • SoftGlass Live" -machine q35 "${cpu[@]}" \
    -smp 4 -m 4096 -boot order=d -cdrom "$iso" "${video[@]}" "${audio[@]}" \
    -device qemu-xhci -device usb-tablet -nic none -monitor none -no-reboot
