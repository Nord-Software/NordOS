"""Read-only Bluetooth status through the protected System Settings channel."""

import json
import os
import socket
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from nord_kernel_api.adapters import linux_bluetooth as backend
from nord_kernel_api.api import KernelAPI, KernelAPIError
from nord_user_api.api import APIError, UserAPI
from nord_user_api.system_capabilities import BLUETOOTH_OPERATIONS, SHELL_CONTROLS
from nord_user_api.system_dispatcher import SystemDispatcher
from nord_user_api.system_service import SystemService
from nord_user_api.system_session import (
    SystemSessionError, configure_channel, dispatch_system_request,
)


def request(**fields):
    return {"version": 1, "operation": "bluetooth.state.read", **fields}


class BluetoothAdapterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "bluetooth"
        self.run = self.enterContext(patch.object(backend.subprocess, "run"))

    def test_missing_class_and_missing_sysfs_are_distinct(self):
        self.assertEqual(backend.bluetooth_state(self.root),
                         {"adapters": None, "powered": None})
        with self.assertRaises(KernelAPIError):
            backend.bluetooth_state(self.root / "missing")
        self.run.assert_not_called()

    def test_no_controllers_or_peer_identifiers(self):
        self.root.mkdir()
        for name in ("hci0:7", "hci1-rfkill", "hci01", "hci65536", "other"):
            (self.root / name).mkdir()
        (self.root / "hci1").touch()
        (self.root / "hci2").symlink_to("removed")
        self.assertEqual(backend.bluetooth_state(self.root),
                         {"adapters": 0, "powered": None})
        self.run.assert_not_called()

    def test_fixed_read_only_power_query(self):
        (self.root / "hci4").mkdir(parents=True)
        (self.root / "hci4:7").mkdir()
        self.run.return_value.stdout = b"v b true\n"
        self.assertEqual(backend.bluetooth_state(self.root),
                         {"adapters": 1, "powered": True})
        self.run.assert_called_once_with(
            ["/usr/bin/busctl", "--system", "--no-pager",
             "--auto-start=no", "--allow-interactive-authorization=no",
             "--timeout=500ms", "call", "org.bluez", "/org/bluez/hci4",
             "org.freedesktop.DBus.Properties", "Get", "ss",
             "org.bluez.Adapter1", "Powered"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env={"LC_ALL": "C"},
            timeout=0.75, check=True,
        )

    def test_failure_does_not_imply_power_off(self):
        (self.root / "hci0").mkdir(parents=True)
        for error in (FileNotFoundError(), PermissionError(),
                      subprocess.TimeoutExpired("busctl", 0.75),
                      subprocess.CalledProcessError(1, "busctl"), None):
            self.run.side_effect = error
            self.run.return_value.stdout = b"invalid"
            self.assertEqual(backend.bluetooth_state(self.root),
                             {"adapters": 1, "powered": None})

    def test_power_aggregation(self):
        for name in ("hci0", "hci1"):
            (self.root / name).mkdir(parents=True)
        for first, second, expected in (
            (b"v b false", b"v b false", False),
            (b"unknown", b"v b false", None),
            (b"unknown", b"v b true", True),
        ):
            self.run.side_effect = [Mock(stdout=first), Mock(stdout=second)]
            self.assertEqual(backend.bluetooth_state(self.root),
                             {"adapters": 2, "powered": expected})

    def test_limits_power_queries_and_total_time(self):
        for index in range(10):
            (self.root / f"hci{index}").mkdir(parents=True)
        self.run.return_value.stdout = b"v b false"
        self.assertEqual(backend.bluetooth_state(self.root),
                         {"adapters": 10, "powered": None})
        self.assertEqual(self.run.call_count, 8)
        self.run.reset_mock()
        with patch.object(backend.time, "monotonic", side_effect=[0, 0, 2]):
            self.assertIsNone(backend.bluetooth_state(self.root)["powered"])
        self.run.assert_called_once()


class BluetoothControlsTests(unittest.TestCase):
    def test_no_application_or_desktop_access(self):
        self.assertEqual(BLUETOOTH_OPERATIONS, {"bluetooth.state.read"})
        with patch.object(backend, "bluetooth_state") as read:
            for role in ("nord-shell", "nord-write", None):
                with self.subTest(role=role), self.assertRaises(SystemSessionError):
                    dispatch_system_request(None, role, request())
            with TemporaryDirectory() as home:
                api = UserAPI(home=home)
                with self.assertRaises(APIError):
                    api.request(request())
            read.assert_not_called()

    def test_rejects_extra_fields_and_device_control(self):
        with patch.object(backend, "bluetooth_state") as read:
            for fields in (
                {"path": "/tmp"}, {"action": "pair"}, {"controller": "hci0"},
                {"powered": True}, {"version": True}, {"address": "device"},
                {"operation": "bluetooth.scan"}, {"operation": "bluetooth.pair"},
                {"operation": "bluetooth.power.set"},
            ):
                with self.subTest(fields=fields), self.assertRaises(SystemSessionError):
                    dispatch_system_request(None, SHELL_CONTROLS, request(**fields))
            read.assert_not_called()

    def test_busy_bluetooth_allows_network_battery_and_audio(self):
        started, release = Event(), Event()
        status = {"adapters": 1, "powered": True}

        def slow():
            started.set()
            if not release.wait(6):
                raise TimeoutError("Test Bluetooth read stalled")
            return status

        audio = Mock(spec=["audio_output_state"])
        audio.audio_output_state.return_value = {"volume": 0.4, "muted": False}
        dispatcher = SystemDispatcher(None, SHELL_CONTROLS, audio_api=audio)
        battery = {"external_power": None, "batteries": []}
        with patch.object(backend, "bluetooth_state", side_effect=slow), patch.object(
            KernelAPI, "battery_state", return_value=battery
        ), patch.object(KernelAPI, "network_state", return_value={
            "wifi": "up", "ethernet": "down",
        }):
            try:
                first = dispatcher.submit(1, request())
                self.assertTrue(started.wait(2))
                with self.assertRaises(SystemSessionError):
                    dispatcher.submit(2, request())
                other = dispatcher.submit(3, request(operation="battery.state.read"))
                self.assertEqual(other.result(timeout=2), battery)
                other = dispatcher.submit(4, request(operation="audio.output.read"))
                self.assertEqual(other.result(timeout=2), audio.audio_output_state.return_value)
                other = dispatcher.submit(5, request(operation="network.state.read"))
                self.assertEqual(other.result(timeout=2)["wifi"], "up")
                self.assertFalse(first.done())
                release.set()
                self.assertEqual(first.result(timeout=2), status)
            finally:
                release.set()
                dispatcher.close()
                self.assertTrue(dispatcher.wait_closed(3))


@unittest.skipUnless(os.getuid() and os.getgid(), "Needs non-root credentials")
class BluetoothChannelTests(unittest.TestCase):
    @contextmanager
    def channel(self, **identity):
        credentials = dict(expected_pid=os.getpid(), expected_uid=os.getuid(),
                           expected_gid=os.getgid())
        credentials.update(identity)
        service = SystemService(None, SHELL_CONTROLS, shutdown_timeout=2, **credentials)
        server, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with server, client, ThreadPoolExecutor(max_workers=1) as pool:
            configure_channel(server)
            client.settimeout(3)
            alive = Event()
            alive.set()
            worker = pool.submit(service.serve, server, session_alive=alive.is_set)
            try:
                yield client
            finally:
                alive.clear()
                client.close()
                worker.result(timeout=4)
                self.assertTrue(service.shutdown_complete)

    def exchange(self, client, number, **fields):
        client.sendall(json.dumps({"id": number, "request": request(**fields)}).encode())
        reply = json.loads(client.recv(65536))
        self.assertEqual(reply["version"], 1)
        self.assertEqual(reply["id"], number)
        return reply

    def test_wrong_peer_revoked_before_backend(self):
        for field, value in (("expected_uid", os.getuid()), ("expected_gid", os.getgid()),
                             ("expected_pid", os.getpid())):
            with self.subTest(field=field), patch.object(backend, "bluetooth_state") as read:
                with self.channel(**{field: value + 1}) as client:
                    client.sendall(json.dumps({"id": 1, "request": request()}).encode())
                    self.assertEqual(client.recv(65536), b"")
                read.assert_not_called()

    def test_authenticated_channel_without_audio(self):
        result = {"adapters": 2, "powered": False}
        with patch.object(backend, "bluetooth_state", return_value=result) as read, \
                self.channel() as client:
            self.assertIs(self.exchange(client, 1, action="scan")["ok"], False)
            read.assert_not_called()
            reply = self.exchange(client, 2)
            self.assertIs(reply["ok"], True)
            self.assertEqual(reply["result"], result)
            read.assert_called_once_with()

    def test_read_failure_keeps_channel_open(self):
        empty = {"adapters": 0, "powered": None}
        failure = KernelAPIError("Private adapter detail")
        with patch.object(backend, "bluetooth_state", side_effect=[failure, empty]), \
                self.channel() as client:
            with self.assertLogs("nord_user_api.system_service", level="ERROR"):
                failed = self.exchange(client, 1)
            self.assertIs(failed["ok"], False)
            self.assertNotIn("Private adapter detail", json.dumps(failed))
            retry = self.exchange(client, 2)
            self.assertIs(retry["ok"], True)
            self.assertEqual(retry["result"], empty)


if __name__ == "__main__":
    unittest.main()
