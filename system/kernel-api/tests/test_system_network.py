"""Network link reporting through the protected System Settings channel."""

import json
import os
import socket
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from nord_kernel_api.adapters import linux_network_state as backend
from nord_kernel_api.api import KernelAPI, KernelAPIError
from nord_user_api.api import APIError, UserAPI
from nord_user_api.system_capabilities import NETWORK_OPERATIONS, SHELL_CONTROLS
from nord_user_api.system_dispatcher import SystemDispatcher
from nord_user_api.system_service import SystemService
from nord_user_api.system_session import (
    SystemSessionError, configure_channel, dispatch_system_request,
)


def request(**fields):
    return {"version": 1, "operation": "network.state.read", **fields}


class NetworkAdapterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def link(self, name, state, *, kind=1, marker="device"):
        link = self.root / name
        link.mkdir()
        (link / "type").write_text(f"{kind}\n")
        if state is not None:
            (link / "operstate").write_text(state + "\n")
        if marker:
            (link / marker).mkdir()
        return link

    def test_no_adapters(self):
        self.link("lo", "unknown", kind=772, marker=None)
        self.link("bridge", "up", marker=None)
        self.link("veth1", "up", marker=None)
        self.assertEqual(backend.network_state(self.root),
                         {"wifi": "absent", "ethernet": "absent"})

    def test_no_names_or_identifiers_and_no_network_manager(self):
        wifi = self.link("private-device-name", "up")
        (wifi / "phy80211").mkdir()
        (wifi / "address").write_text("sensitive")
        self.link("enp1", "down")
        adapter = backend.network_state
        with patch.object(backend, "network_state", side_effect=lambda: adapter(self.root)):
            self.assertEqual(KernelAPI().network_state(),
                             {"wifi": "up", "ethernet": "down"})

    def test_multiple_links_and_updates(self):
        self.link("wifi0", "lowerlayerdown", marker="wireless")
        self.link("wifi1", "dormant", marker="phy80211")
        self.link("eth0", "up")
        self.link("eth1", "down")
        self.assertEqual(backend.network_state(self.root),
                         {"wifi": "dormant", "ethernet": "up"})
        (self.root / "wifi0" / "operstate").write_text("up")
        self.assertEqual(backend.network_state(self.root)["wifi"], "up")

    def test_missing_unknown_or_transient_state(self):
        link = self.link("eth0", None)
        self.assertEqual(backend.network_state(self.root)["ethernet"], "unknown")
        for value in ("testing", "unknown", "unexpected", ""):
            (link / "operstate").write_text(value)
            self.assertEqual(backend.network_state(self.root)["ethernet"], "unknown")
        (link / "operstate").write_text("lowerlayerdown")
        self.assertEqual(backend.network_state(self.root)["ethernet"], "down")

    def test_missing_subsystem_is_an_error(self):
        with self.assertRaises(KernelAPIError):
            backend.network_state(self.root / "unavailable")


class NetworkControlsTests(unittest.TestCase):
    def test_no_application_or_desktop_access(self):
        self.assertEqual(NETWORK_OPERATIONS, {"network.state.read"})
        with patch.object(backend, "network_state") as read:
            for role in ("nord-shell", "nord-write", None):
                with self.subTest(role=role), self.assertRaises(SystemSessionError):
                    dispatch_system_request(None, role, request())
            with TemporaryDirectory() as home:
                api = UserAPI(home=home)
                with self.assertRaises(APIError):
                    api.request(request())
            read.assert_not_called()

    def test_rejects_extra_fields_and_network_control(self):
        with patch.object(backend, "network_state") as read:
            for fields in (
                {"interface": "wlan0"}, {"path": "/tmp"}, {"action": "connect"},
                {"ssid": "test"}, {"version": True}, {"operation": "network.scan"},
                {"operation": "network.wifi.set"}, {"operation": "network.connect"},
                {"operation": "network.disconnect"},
            ):
                with self.subTest(fields=fields), self.assertRaises(SystemSessionError):
                    dispatch_system_request(None, SHELL_CONTROLS, request(**fields))
            read.assert_not_called()

    def test_busy_network_allows_battery_and_audio(self):
        started, release = Event(), Event()
        status = {"wifi": "down", "ethernet": "up"}

        def slow():
            started.set()
            if not release.wait(6):
                raise TimeoutError("Test network read stalled")
            return status

        audio = Mock(spec=["audio_output_state"])
        audio.audio_output_state.return_value = {"volume": 0.4, "muted": False}
        dispatcher = SystemDispatcher(None, SHELL_CONTROLS, audio_api=audio)
        battery = {"external_power": None, "batteries": []}
        with patch.object(backend, "network_state", side_effect=slow), patch.object(
            KernelAPI, "battery_state", return_value=battery
        ):
            try:
                first = dispatcher.submit(1, request())
                self.assertTrue(started.wait(2))
                with self.assertRaises(SystemSessionError):
                    dispatcher.submit(2, request())
                other = dispatcher.submit(3, request(operation="battery.state.read"))
                self.assertEqual(other.result(timeout=2), battery)
                other = dispatcher.submit(4, request(operation="audio.output.read"))
                self.assertEqual(other.result(timeout=2), audio.audio_output_state.return_value)
                self.assertFalse(first.done())
                release.set()
                self.assertEqual(first.result(timeout=2), status)
            finally:
                release.set()
                dispatcher.close()
                self.assertTrue(dispatcher.wait_closed(3))

    @unittest.skipUnless(os.getuid() and os.getgid(), "Needs non-root credentials")
    def test_authenticated_channel_without_audio(self):
        service = SystemService(
            None, SHELL_CONTROLS, expected_pid=os.getpid(),
            expected_uid=os.getuid(), expected_gid=os.getgid(), shutdown_timeout=2,
        )
        result = {"wifi": "absent", "ethernet": "up"}
        server, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with server, client, ThreadPoolExecutor(max_workers=1) as pool, patch.object(
            backend, "network_state", return_value=result
        ) as read:
            configure_channel(server)
            client.settimeout(3)
            alive = Event()
            alive.set()
            worker = pool.submit(service.serve, server, session_alive=alive.is_set)
            try:
                for number, body in enumerate((request(action="scan"), request()), 1):
                    client.sendall(json.dumps({"id": number, "request": body}).encode())
                    reply = json.loads(client.recv(65536))
                    self.assertEqual(reply["id"], number)
                    if number == 1:
                        self.assertIs(reply["ok"], False)
                        read.assert_not_called()
                    else:
                        self.assertIs(reply["ok"], True)
                        self.assertEqual(reply["result"], result)
                        read.assert_called_once_with()
            finally:
                alive.clear()
                client.close()
                worker.result(timeout=4)
                self.assertTrue(service.shutdown_complete)


if __name__ == "__main__":
    unittest.main()
