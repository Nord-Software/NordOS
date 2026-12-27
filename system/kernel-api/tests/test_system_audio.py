import os
import socket
import sys
import unittest
from contextlib import redirect_stderr
from io import StringIO
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from nord_kernel_api import KernelAPI
from nord_user_api import system_service_main as entry
from nord_user_api.api import UserAPI, APIError
from nord_user_api.system_capabilities import AUDIO_OPERATIONS, SHELL_CONTROLS
from nord_user_api.system_dispatcher import SystemDispatcher
from nord_user_api.system_session import (
    SystemSessionError,
    dispatch_system_request,
    validate_system_request,
)


class WorkerIsolationTests(unittest.TestCase):
    def setUp(self):
        # Only simulate process startup. Never change the test runner's
        # dumpability, and give the entry point its own descriptors to close.
        server, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.enterContext(client)
        self.enterContext(server)
        pidfd = os.pidfd_open(os.getpid())
        self.argv = [
            "nord-system-user-api", "--channel-fd", str(server.fileno()),
            "--shell-pidfd", str(pidfd), "--shell-pid", str(os.getpid()),
            "--shell-uid", "108", "--shell-gid", "118",
        ]
        self.enterContext(patch.object(sys, "argv", self.argv))
        self.enterContext(patch.object(os, "getuid", return_value=1000))
        self.enterContext(patch.object(os, "geteuid", return_value=1000))
        self.service = self.enterContext(patch.object(entry, "SystemService"))
        self.libc = self.enterContext(patch.object(entry.ctypes, "CDLL")).return_value
        self.libc.prctl.return_value = 0
        self.server = server
        self.pidfd = pidfd

    def run_worker(self, *extra):
        self.argv.extend(extra)
        self.server.detach()
        return entry.main()

    def test_document_worker_does_not_restrict_portal_inspection(self):
        self.assertEqual(self.run_worker(), 0)
        self.libc.prctl.assert_not_called()
        factory, role = self.service.call_args.args
        self.assertTrue(callable(factory))
        self.assertEqual(role, "nord-shell")
        self.assertIsNone(self.service.call_args.kwargs["audio_api"])

    def test_hardware_worker_cannot_create_an_application_session(self):
        backend, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with backend, client:
            self.assertEqual(self.run_worker(
                "--controls", "--audio-fd", str(client.detach())
            ), 0)
        self.libc.prctl.assert_called_once_with(entry.PR_SET_DUMPABLE, 0, 0, 0, 0)
        self.assertEqual(self.service.call_args.args, (None, SHELL_CONTROLS))
        self.assertIsNotNone(self.service.call_args.kwargs["audio_api"])

    def test_document_worker_refuses_hardware_descriptor(self):
        self.addCleanup(os.close, self.pidfd)
        backend, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with backend, client, redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            self.argv.extend(["--audio-fd", str(client.fileno())])
            entry.main()
        self.service.assert_not_called()

    def test_controls_require_process_protection(self):
        self.addCleanup(os.close, self.pidfd)
        self.libc.prctl.return_value = -1
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            self.argv.append("--controls")
            entry.main()
        self.service.assert_not_called()


class SystemAudioTests(unittest.TestCase):

    def setUp(self):
        self.adapter = Mock()
        self.adapter.audio_output_state.return_value = {
            "volume": 0.65,
            "muted": True,
        }
        self.adapter.set_audio_output_volume.return_value = True
        self.adapter.set_audio_output_muted.return_value = True
        self.audio = KernelAPI(self.adapter)
        self.user_api = Mock()

    def request(self, operation, **fields):
        return {
            "version": 1,
            "operation": operation,
            **fields,
        }

    def dispatch(self, operation, **fields):
        return dispatch_system_request(
            self.user_api,
            SHELL_CONTROLS,
            self.request(operation, **fields),
            audio_api=self.audio,
        )

    def test_read_output(self):
        self.assertEqual(
            self.dispatch("audio.output.read"),
            {"volume": 0.65, "muted": True},
        )
        self.user_api.request.assert_not_called()

    def test_set_volume(self):
        self.dispatch("audio.output.volume.set", volume=0.65)
        self.adapter.set_audio_output_volume.assert_called_once_with(0.65)
        self.adapter.audio_output_state.assert_called_once()

    def test_set_mute(self):
        self.dispatch("audio.output.mute.set", muted=True)
        self.adapter.set_audio_output_muted.assert_called_once_with(True)

    def test_invalid_volume_denied(self):
        for value in (True, None, -1, 1.1, "0.5",
                      float("nan"), float("inf")):
            with self.subTest(value=value):
                with self.assertRaises(SystemSessionError):
                    self.dispatch("audio.output.volume.set", volume=value)

        self.adapter.set_audio_output_volume.assert_not_called()

    def test_invalid_mute_denied(self):
        for value in (None, 0, 1, "toggle"):
            with self.assertRaises(SystemSessionError):
                self.dispatch("audio.output.mute.set", muted=value)

        self.adapter.set_audio_output_muted.assert_not_called()

    def test_controls_and_desktop_operations_are_disjoint(self):
        for request in (
            self.request("audio.output.read"),
            self.request("audio.output.volume.set", volume=0.25),
            self.request("audio.output.mute.set", muted=False),
        ):
            with self.assertRaises(SystemSessionError):
                validate_system_request("nord-shell", request)

        for request in (
            self.request("applications.launch", application="org.nordos.Write"),
            self.request("applications.discover"),
            self.request("documents.discover"),
            self.request("preferences.dock.read"),
            self.request("preferences.dock.write", pins=[]),
        ):
            with self.assertRaises(SystemSessionError):
                validate_system_request(SHELL_CONTROLS, request)

    def test_unknown_component_denied(self):
        for operation in AUDIO_OPERATIONS:
            with self.assertRaises(SystemSessionError):
                validate_system_request(
                    "nord-write", self.request(operation)
                )

    def test_extra_fields_denied(self):
        with self.assertRaises(SystemSessionError):
            self.dispatch("audio.output.read", device="injected")

    def test_audio_service_unavailable(self):
        with self.assertRaises(SystemSessionError):
            dispatch_system_request(
                self.user_api,
                SHELL_CONTROLS,
                self.request("audio.output.read"),
            )

    def test_application_user_api_denied(self):
        with TemporaryDirectory() as home:
            api = UserAPI(home=home)

            for operation in AUDIO_OPERATIONS:
                with self.assertRaises(APIError):
                    api.request(self.request(operation))

    def test_dispatcher_integration(self):
        dispatcher = SystemDispatcher(
            None,
            SHELL_CONTROLS,
            audio_api=self.audio,
        )

        try:
            future = dispatcher.submit(
                1, self.request("audio.output.read")
            )

            self.assertEqual(
                future.result(timeout=2),
                {"volume": 0.65, "muted": True},
            )
        finally:
            dispatcher.close()
            self.assertTrue(dispatcher.wait_closed(2))


if __name__ == "__main__":
    unittest.main()
