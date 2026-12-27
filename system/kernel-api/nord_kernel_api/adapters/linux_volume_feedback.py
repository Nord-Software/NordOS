"""Private, fixed output cue for the trusted volume service.

Run the ALSA client in a short-lived child. Only PipeWire can route the cue.
No application input, media files, device paths or playback RPCs are accepted.
"""

import math
import subprocess
import sys
import time


RATE = 48000
FRAME_BYTES = 4  # Two signed little-endian 16-bit samples
SETTLE = 0.16
PCM_CONFIG = (
    b'pcm.nord_feedback { type pipewire name "nord-volume-feedback" '
    b'role "Notification" }'
)


def cue():
    """150 ms, with a short attack, a soft decay and silent margins."""
    import struct

    frames = RATE * 150 // 1000
    lead = RATE // 40
    data = bytearray((lead + frames + RATE // 25) * FRAME_BYTES)
    for i in range(frames):
        t = i / RATE
        phase = math.tau * 680 * t
        attack = math.sin(math.pi * 0.5 * min(1., t / .008)) ** 2
        decay = (1. - i / (frames - 1)) ** 2
        value = round(5200 * attack * decay * (
            math.sin(phase) + 0.12 * math.sin(2 * phase)
        ))
        struct.pack_into("<hh", data, (lead + i) * FRAME_BYTES, value, value)
    return data


def play():
    """Use only PipeWire's ALSA plugin, even if the system PCM is different."""
    import ctypes as c

    lib = c.CDLL("libasound.so.2")
    ptr = c.c_void_p
    error = lib.snd_strerror
    error.argtypes = [c.c_int]
    error.restype = c.c_char_p

    def bind(name, *args, result=c.c_int):
        function = getattr(lib, name)
        function.argtypes = list(args)
        function.restype = result
        return function

    def check(rc):
        if rc < 0:
            raise OSError(-rc, error(rc).decode(errors="replace"))
        return rc

    config = ptr()
    pcm = ptr()
    load = bind("snd_config_load_string", c.POINTER(ptr), c.c_char_p, c.c_size_t)
    free = bind("snd_config_delete", ptr)
    open_pcm = bind("snd_pcm_open_lconf", c.POINTER(ptr), c.c_char_p, c.c_int,
                    c.c_int, ptr)
    close = bind("snd_pcm_close", ptr)
    setup = bind("snd_pcm_set_params", ptr, c.c_int, c.c_int, c.c_uint, c.c_uint,
                 c.c_int, c.c_uint)
    write = bind("snd_pcm_writei", ptr, ptr, c.c_ulong, result=c.c_long)
    drain = bind("snd_pcm_drain", ptr)
    data = cue()
    samples = (c.c_ubyte * len(data)).from_buffer(data)
    check(load(c.byref(config), PCM_CONFIG, 0))
    try:
        check(open_pcm(c.byref(pcm), b"nord_feedback", 0, 0, config))  # playback
        try:
            # ALSA S16_LE, RW_INTERLEAVED, stereo, 48 kHz, 40 ms buffer.
            check(setup(pcm, 2, 3, 2, RATE, 0, 40000))
            offset = 0
            while offset < len(data):
                frames = check(write(pcm, c.byref(samples, offset),
                                     (len(data) - offset) // FRAME_BYTES))
                if not frames:
                    raise OSError("No progress playing volume feedback")
                offset += frames * FRAME_BYTES
            check(drain(pcm))
        finally:
            close(pcm)
    finally:
        free(config)


class VolumeFeedback:
    """Coalesce confirmed changes and keep the control socket responsive."""

    def __init__(self):
        self.confirm = False
        self.deadline = None
        self.child = None
        self.previous = None
        self.reported = False

    def cancel(self):
        self.confirm = False
        self.deadline = None
        if self.child is not None:
            if self.child.poll() is None:
                self.child.kill()
            self.child.wait()
            self.child = None

    def observe(self, request, result):
        # The User API reads the actual default output after each adjustment.
        operation = request["operation"]
        if operation == "set-volume" and request["value"] > 0:
            self.confirm = True
        elif operation in ("set-mute", "set-volume"):
            self.cancel()
        elif operation == "read":
            volume = result["volume"]
            if result["muted"] or volume == 0:
                self.cancel()
            elif self.confirm and (self.previous != volume or self.deadline is not None):
                self.deadline = time.monotonic() + SETTLE
            self.previous = volume
            self.confirm = False

    def timeout_ms(self):
        if self.child is not None:
            status = self.child.poll()
            if status is None:
                return 75
            if status == 0 and not self.reported:
                print("nord.audio: PipeWire drained the volume cue", flush=True)
                self.reported = True
            elif status < 0:
                print(f"nord.audio: volume cue ended on signal {-status}",
                      file=sys.stderr, flush=True)
            self.child = None
        if self.confirm or self.deadline is None:
            return None
        return max(0, math.ceil((self.deadline - time.monotonic()) * 1000))

    def on_idle(self):
        if self.confirm or self.child is not None:
            return
        if self.deadline is None or time.monotonic() < self.deadline:
            return
        self.deadline = None
        try:
            self.child = subprocess.Popen(
                [sys.executable, "-IB", __file__],
                stdin=subprocess.DEVNULL, close_fds=True,
            )
        except OSError as exc:
            print(f"nord.audio: cannot start volume feedback: {exc}",
                  file=sys.stderr, flush=True)


if __name__ == "__main__":
    import signal

    signal.alarm(3)
    try:
        play()
    except (AttributeError, OSError) as exc:
        sys.exit(f"nord.audio: volume feedback unavailable: {exc}")
