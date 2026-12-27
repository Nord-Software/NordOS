"""Battery authorization, authenticated transport and worker isolation."""

import json
import os
import socket
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from nord_kernel_api.adapters import linux_battery
from nord_kernel_api.api import KernelAPIError
from nord_user_api.api import APIError, UserAPI
from nord_user_api.system_capabilities import (
    BATTERY_OPERATIONS, SHELL_CONTROLS, component_allows,
)
from nord_user_api.system_dispatcher import SystemDispatcher
from nord_user_api.system_service import SystemService
from nord_user_api.system_session import (
    SystemSessionError, configure_channel, dispatch_system_request,
)


def request(**fields):
    return {"version": 1, "operation": "battery.state.read", **fields}


class BatteryAuthorizationTests(unittest.TestCase):
    def test_read_only_controls_role(self):
        self.assertEqual(BATTERY_OPERATIONS, {"battery.state.read"})
        self.assertTrue(component_allows(SHELL_CONTROLS, "battery.state.read"))
        for operation in (
            "battery.state.write", "battery.charge.set", "power.shutdown",
            "power.reboot", "applications.launch", "documents.discover",
        ):
            with self.subTest(operation=operation):
                self.assertFalse(component_allows(SHELL_CONTROLS, operation))

    def test_other_roles_cannot_read_battery(self):
        with patch.object(linux_battery, "battery_state") as read:
            for role in ("nord-shell", "nord-write", "untrusted-application", None):
                with self.subTest(role=role), self.assertRaises(SystemSessionError):
                    dispatch_system_request(None, role, request())
            read.assert_not_called()

    def test_application_user_api_rejects_battery(self):
        with TemporaryDirectory() as home:
            api = UserAPI(home=home)
            with self.assertRaises(APIError):
                api.request(request())

    def test_invalid_requests_never_reach_backend(self):
        with patch.object(linux_battery, "battery_state") as read:
            for fields in (
                {"version": True}, {"version": 2},
                {"action": "poweroff"}, {"device": "BAT0"},
                {"path": "/tmp"}, {"component": SHELL_CONTROLS},
            ):
                with self.subTest(fields=fields), self.assertRaises(SystemSessionError):
                    dispatch_system_request(None, SHELL_CONTROLS, request(**fields))
            read.assert_not_called()

    def test_slow_read_keeps_audio_and_document_discovery_responsive(self):
        started, release = Event(), Event()
        empty = {"external_power": None, "batteries": []}

        def slow_read():
            started.set()
            if not release.wait(5):
                raise TimeoutError("Battery test timed out")
            return empty

        audio = Mock(spec=["audio_output_state"])
        audio.audio_output_state.return_value = {"volume": 0.4, "muted": False}
        home = Path(self.enterContext(TemporaryDirectory()))
        (home / "Documents").mkdir()
        (home / "Documents" / "test.txt").write_text("Document")
        desktop = SystemDispatcher(lambda: SimpleNamespace(home=home), "nord-shell")
        dispatcher = SystemDispatcher(None, SHELL_CONTROLS, audio_api=audio)
        with patch.object(
            linux_battery, "battery_state", side_effect=slow_read
        ) as read:
            try:
                first = dispatcher.submit(1, request())
                self.assertTrue(started.wait(2))
                with self.assertRaises(SystemSessionError):
                    dispatcher.submit(2, request())
                other = dispatcher.submit(3, request(operation="audio.output.read"))
                self.assertEqual(
                    other.result(timeout=2), audio.audio_output_state.return_value
                )
                documents = desktop.submit(1, request(operation="documents.discover"))
                self.assertEqual(
                    [doc["name"] for doc in documents.result(timeout=2)], ["test.txt"]
                )
                self.assertFalse(first.done())
                release.set()
                self.assertEqual(first.result(timeout=2), empty)
                read.assert_called_once_with()
            finally:
                release.set()
                dispatcher.close()
                desktop.close()
                self.assertTrue(dispatcher.wait_closed(3))
                self.assertTrue(desktop.wait_closed(3))


@unittest.skipUnless(os.getuid() and os.getgid(), "Requires non-root session credentials")
class BatteryChannelTests(unittest.TestCase):
    @contextmanager
    def channel(self, **identity):
        credentials = {
            "expected_pid": os.getpid(),
            "expected_uid": os.getuid(),
            "expected_gid": os.getgid(),
        }
        credentials.update(identity)
        service = SystemService(None, SHELL_CONTROLS, shutdown_timeout=2, **credentials)
        server, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        alive = Event()
        alive.set()
        with server, client, ThreadPoolExecutor(max_workers=1) as pool:
            configure_channel(server)
            client.settimeout(3)
            worker = pool.submit(service.serve, server, session_alive=alive.is_set)
            try:
                yield client
            finally:
                alive.clear()
                client.close()
                worker.result(timeout=4)
                self.assertTrue(service.shutdown_complete)

    def send(self, client, number, **fields):
        envelope = {"id": number, "request": request(**fields)}
        client.sendall(json.dumps(envelope).encode())

    def exchange(self, client, number, **fields):
        self.send(client, number, **fields)
        reply = json.loads(client.recv(65536))
        self.assertEqual(reply["version"], 1)
        self.assertEqual(reply["id"], number)
        return reply

    def test_wrong_peer_revokes_channel_before_read(self):
        for key, actual in (
            ("expected_pid", os.getpid()),
            ("expected_uid", os.getuid()),
            ("expected_gid", os.getgid()),
        ):
            with self.subTest(key=key), patch.object(
                linux_battery, "battery_state"
            ) as read:
                with self.channel(**{key: actual + 1}) as client:
                    self.send(client, 1)
                    self.assertEqual(client.recv(65536), b"")
                read.assert_not_called()

    def test_denied_action_then_real_adapter_without_audio(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = linux_battery.battery_state
            with patch.object(
                linux_battery, "battery_state", side_effect=lambda: adapter(root)
            ) as read, self.channel() as client:
                denied = self.exchange(client, 1, action="poweroff")
                self.assertIs(denied["ok"], False)
                read.assert_not_called()

                empty = self.exchange(client, 2)
                self.assertIs(empty["ok"], True)
                self.assertEqual(empty["result"], {"external_power": None, "batteries": []})

                for name, data in (
                    ("AC", {"type": "Mains", "online": "1"}),
                    ("BAT1", {"type": "Battery", "capacity": "96", "status": "Not charging"}),
                ):
                    (root / name).mkdir()
                    for key, value in data.items():
                        (root / name / key).write_text(value + "\n")
                populated = self.exchange(client, 3)
                self.assertIs(populated["ok"], True)
                self.assertEqual(populated["result"], {
                    "external_power": True,
                    "batteries": [{
                        "id": "BAT1",
                        "percentage": 96,
                        "status": "not_charging",
                        "remaining_seconds": None,
                    }],
                })
                self.assertEqual(read.call_count, 2)

    def test_read_failure_is_distinct_from_no_battery_and_allows_retry(self):
        empty = {"external_power": None, "batteries": []}
        replies = [KernelAPIError("private fixture error"), empty]
        with patch.object(
            linux_battery, "battery_state", side_effect=replies
        ), self.channel() as client:
            with self.assertLogs("nord_user_api.system_service", level="ERROR"):
                failure = self.exchange(client, 1)
            self.assertIs(failure["ok"], False)
            self.assertNotIn("result", failure)
            self.assertNotIn("private fixture error", failure["error"])
            retry = self.exchange(client, 2)
            self.assertIs(retry["ok"], True)
            self.assertEqual(retry["result"], empty)


if __name__ == "__main__":
    unittest.main()
