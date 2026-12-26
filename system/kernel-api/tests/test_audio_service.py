import array
import json
import os
import socket
import threading
import unittest
from unittest.mock import Mock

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
        self.worker = None

    def start(self, *, pid=None):
        def run():
            with self.server:
                serve_audio(
                    self.server,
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

    def test_wrong_process_denied(self):
        self.start(pid=os.getpid() + 1)

        with self.assertRaises(KernelAPIError):
            self.client.audio_output_state()

        self.api.audio_output_state.assert_not_called()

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


if __name__ == "__main__":
    unittest.main()
