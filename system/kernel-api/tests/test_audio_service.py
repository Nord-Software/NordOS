import array
import json
import os
import socket
import subprocess
import struct
import sys
import threading
import unittest
from unittest.mock import Mock, patch

from nord_kernel_api.adapters import linux_volume_feedback as feedback

from nord_kernel_api import KernelAPIError
from nord_kernel_api.audio_service import (
    KernelAudioClient,
    configure_channel,
    serve_audio,
)


class AudioServiceTests(unittest.TestCase):

    def setUp(self):
        self.api = Mock()
        self.api.audio_output_state.return_value = {
            "volume": 0.65,
            "muted": False,
        }
        self.api.set_audio_output_volume.return_value = True
        self.api.set_audio_output_muted.return_value = True

        self.server, self.peer = socket.socketpair(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        )

        configure_channel(self.server)
        self.client = KernelAudioClient(self.peer)
        self.shell_pidfd = os.pidfd_open(os.getpid())
        self.addCleanup(os.close, self.shell_pidfd)
        self.worker = None

    def start(self, *, pid=None, shell_pidfd=None):
        def run():
            with self.server:
                serve_audio(
                    self.server,
                    shell_pidfd=self.shell_pidfd if shell_pidfd is None else shell_pidfd,
                    expected_pid=os.getpid() if pid is None else pid,
                    expected_uid=os.getuid(),
                    expected_gid=os.getgid(),
                    api=self.api,
                )

        self.worker = threading.Thread(target=run)
        self.worker.start()

    def tearDown(self):
        self.client.close()

        if self.worker is not None:
            self.worker.join(3)
            self.assertFalse(self.worker.is_alive())

        self.server.close()

    def test_audio_roundtrip(self):
        self.start()

        self.assertEqual(
            self.client.audio_output_state(),
            {"volume": 0.65, "muted": False},
        )

        self.assertTrue(self.client.set_audio_output_volume(0.7))
        self.assertTrue(self.client.set_audio_output_muted(True))

        self.api.set_audio_output_volume.assert_called_once_with(0.7)
        self.api.set_audio_output_muted.assert_called_once_with(True)

    def test_confirmed_change_plays_and_session_close_stops_feedback(self):
        with patch.object(feedback.subprocess, "Popen") as spawn:
            started = threading.Event()
            player = Mock()
            player.poll.return_value = None

            def start_cue(*args, **kwargs):
                started.set()
                return player

            spawn.side_effect = start_cue
            self.start()
            self.client.audio_output_state()
            self.client.set_audio_output_volume(0.45)
            self.api.audio_output_state.return_value = {"volume": 0.45, "muted": False}
            self.client.audio_output_state()
            self.assertTrue(started.wait(2))
            self.assertEqual(self.client.audio_output_state()["volume"], 0.45)
            self.client.close()
            self.worker.join(2)
            self.assertFalse(self.worker.is_alive())
            spawn.assert_called_once_with(
                [sys.executable, "-IB", feedback.__file__],
                stdin=subprocess.DEVNULL, close_fds=True,
            )
            player.kill.assert_called_once()
            player.wait.assert_called_once()

    def test_wrong_process_denied(self):
        self.start(pid=os.getpid() + 1)

        with self.assertRaises(KernelAPIError):
            self.client.audio_output_state()

        self.api.audio_output_state.assert_not_called()

    def test_session_end_rejects_an_already_queued_change(self):
        with subprocess.Popen([sys.executable, "-c", "pass"]) as shell:
            pidfd = os.pidfd_open(shell.pid)
            self.addCleanup(os.close, pidfd)
            self.peer.send(b'{"operation":"set-mute","value":true}')
            shell.wait(timeout=3)
            self.start(shell_pidfd=pidfd)
            self.worker.join(3)
            self.assertFalse(self.worker.is_alive())
            self.assertEqual(self.api.mock_calls, [])

    def test_cannot_select_a_device_or_request_capture(self):
        self.start()
        for packet in (
            b'{"operation":"read","device":"other"}',
            b'{"operation":"capture"}',
            b'{"operation":"set-volume","value":0.5,"scope":"global"}',
        ):
            self.peer.send(packet)
            self.assertEqual(json.loads(self.peer.recv(4096)), {"ok": False})
        self.assertEqual(self.api.mock_calls, [])

    def test_invalid_request_denied(self):
        self.start()

        self.peer.send(b'{"operation":"set-volume","value":true}')
        self.assertEqual(
            json.loads(self.peer.recv(4096)), {"ok": False}
        )

        self.api.set_audio_output_volume.assert_not_called()

    def test_arbitrary_operation_denied(self):
        self.start()

        self.peer.send(b'{"operation":"execute","value":"/bin/sh"}')
        self.assertEqual(
            json.loads(self.peer.recv(4096)), {"ok": False}
        )

        self.assertEqual(self.api.mock_calls, [])

    def test_descriptor_injection_denied(self):
        self.start()
        fd = os.open("/dev/null", os.O_RDONLY)

        try:
            self.peer.sendmsg(
                [b'{"operation":"read"}'],
                [(
                    socket.SOL_SOCKET,
                    socket.SCM_RIGHTS,
                    array.array("i", [fd]),
                )],
            )

            self.assertEqual(self.peer.recv(4096), b"")
        finally:
            os.close(fd)

        self.api.audio_output_state.assert_not_called()

    def test_backend_failure_is_recoverable(self):
        self.start()

        self.api.audio_output_state.side_effect = [
            KernelAPIError("Unavailable"),
            {"volume": 0.5, "muted": False},
        ]

        with self.assertRaises(KernelAPIError):
            self.client.audio_output_state()

        self.assertEqual(
            self.client.audio_output_state(),
            {"volume": 0.5, "muted": False},
        )


class VolumeFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(feedback, "time"))
        self.clock.monotonic.return_value = 0.
        self.spawn = self.enterContext(patch.object(feedback.subprocess, "Popen"))
        self.spawn.return_value.poll.return_value = None
        self.player = feedback.VolumeFeedback()
        self.addCleanup(self.player.cancel)

    def read(self, volume, muted=False):
        self.player.observe({"operation": "read"}, {"volume": volume, "muted": muted})

    def change(self, volume):
        self.player.observe({"operation": "set-volume", "value": volume}, True)

    def test_fixed_soft_stereo_cue(self):
        samples = list(struct.iter_unpack("<hh", feedback.cue()))
        self.assertEqual(len(samples), feedback.RATE * 215 // 1000)
        self.assertEqual(samples[0], (0, 0))
        self.assertEqual(samples[-1], (0, 0))
        self.assertTrue(all(left == right for left, right in samples))
        peak = max(abs(left) for left, _ in samples)
        self.assertTrue(3000 < peak < 6500)

    def test_read_open_unchanged_and_unconfirmed_adjustments_are_silent(self):
        self.read(.5)
        self.change(.5)
        self.read(.5)
        self.change(.6)
        self.clock.monotonic.return_value = 1.
        self.player.on_idle()
        self.spawn.assert_not_called()

    def test_drag_with_rounded_duplicate_plays_once_when_settled(self):
        self.read(.3)
        for t, value in [(0., .4), (.1, .6), (.2, .601)]:
            self.clock.monotonic.return_value = t
            self.change(value)
            self.read(round(value, 2))
            self.player.on_idle()
        self.clock.monotonic.return_value = .3
        self.player.on_idle()
        self.spawn.assert_not_called()
        self.clock.monotonic.return_value = .4
        self.player.on_idle()
        self.player.on_idle()
        self.spawn.assert_called_once()

    def test_zero_mute_or_failed_request_cancels_pending_feedback(self):
        for reason in ("zero", "mute", "muted-read", "error"):
            with self.subTest(reason=reason):
                self.clock.monotonic.return_value = 0.
                self.read(.3)
                self.change(.7)
                self.read(.7)
                self.assertIsNotNone(self.player.timeout_ms())
                if reason == "zero":
                    self.change(0)
                elif reason == "mute":
                    self.player.observe({"operation": "set-mute", "value": True}, True)
                elif reason == "muted-read":
                    self.read(.7, muted=True)
                else:
                    self.player.cancel()
                self.clock.monotonic.return_value = 1.
                self.player.on_idle()
                self.spawn.assert_not_called()

    def test_failed_playback_does_not_disable_future_adjustments(self):
        self.spawn.side_effect = [OSError("unavailable"), Mock()]
        self.enterContext(patch.object(feedback.sys, "stderr"))
        for t, volume in enumerate((.4, .6)):
            self.change(volume)
            self.read(volume)
            self.clock.monotonic.return_value = t + 1.
            self.player.on_idle()
        self.assertEqual(self.spawn.call_count, 2)


if __name__ == "__main__":
    unittest.main()
