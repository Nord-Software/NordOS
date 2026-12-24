import array
import json
import os
import socket
import unittest
from unittest.mock import Mock

from nord_user_api.system_session import (
    SystemSessionError,
    configure_channel,
    dispatch_system_request,
    receive_authenticated_request,
)


class SystemSessionTests(unittest.TestCase):

    def setUp(self):
        self.api = Mock()
        self.server, self.client = socket.socketpair(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        )

        self.addCleanup(self.server.close)
        self.addCleanup(self.client.close)

        self.server.settimeout(2)
        configure_channel(self.server)

    def receive(self, uid=None, gid=None, pid=None):
        return receive_authenticated_request(
            self.server,
            expected_pid=os.getpid() if pid is None else pid,
            expected_uid=os.getuid() if uid is None else uid,
            expected_gid=os.getgid() if gid is None else gid,
        )

    def test_authenticated_discovery(self):
        request = {
            "version": 1,
            "operation": "applications.discover",
        }

        self.client.send(json.dumps(request).encode())

        dispatch_system_request(
            self.api, "nord-shell", self.receive()
        )

        self.api.request.assert_called_once_with(request)

    def test_wrong_pid_denied(self):
        self.client.send(b"{}")

        with self.assertRaises(SystemSessionError):
            self.receive(pid=os.getpid() + 1)

    def test_wrong_uid_denied(self):
        self.client.send(b"{}")

        with self.assertRaises(SystemSessionError):
            self.receive(uid=os.getuid() + 1)

    def test_wrong_gid_denied(self):
        self.client.send(b"{}")

        with self.assertRaises(SystemSessionError):
            self.receive(gid=os.getgid() + 1)

    def test_launch_delegated_to_user_api(self):
        request = {
            "version": 1,
            "operation": "applications.launch",
            "application": "nord-write",
        }

        dispatch_system_request(self.api, "nord-shell", request)
        self.api.request.assert_called_once_with(request)

    def test_unapproved_operations_denied(self):
        for operation in (
            "applications.install",
            "documents.discover",
            "kernel.execute",
            "permissions.modify",
        ):
            with self.subTest(operation=operation):
                with self.assertRaises(SystemSessionError):
                    dispatch_system_request(
                        self.api,
                        "nord-shell",
                        {"version": 1, "operation": operation},
                    )

        self.api.request.assert_not_called()

    def test_identity_injection_denied(self):
        for field in ("component", "uid", "home", "session"):
            with self.subTest(field=field):
                with self.assertRaises(SystemSessionError):
                    dispatch_system_request(
                        self.api,
                        "nord-shell",
                        {
                            "version": 1,
                            "operation": "applications.discover",
                            field: "injected",
                        },
                    )

        self.api.request.assert_not_called()

    def test_launch_override_denied(self):
        for field in ("document", "appliance", "executable"):
            with self.subTest(field=field):
                with self.assertRaises(SystemSessionError):
                    dispatch_system_request(
                        self.api,
                        "nord-shell",
                        {
                            "version": 1,
                            "operation": "applications.launch",
                            "application": "nord-write",
                            field: True,
                        },
                    )

        self.api.request.assert_not_called()

    def test_invalid_application_identifier(self):
        for identifier in ("../program", "/bin/sh", "", None):
            with self.subTest(identifier=identifier):
                with self.assertRaises(SystemSessionError):
                    dispatch_system_request(
                        self.api,
                        "nord-shell",
                        {
                            "version": 1,
                            "operation": "applications.launch",
                            "application": identifier,
                        },
                    )

        self.api.request.assert_not_called()

    def test_malformed_packets_denied(self):
        for packet in (b"not-json", b"[]", b"null", b"123"):
            with self.subTest(packet=packet):
                self.client.send(packet)
                with self.assertRaises(SystemSessionError):
                    self.receive()

    def test_oversized_packet_denied(self):
        self.client.send(b"x" * 65537)

        with self.assertRaises(SystemSessionError):
            self.receive()

    def test_descriptor_injection_denied(self):
        fd = os.open("/dev/null", os.O_RDONLY)

        try:
            self.client.sendmsg(
                [b"{}"],
                [(
                    socket.SOL_SOCKET,
                    socket.SCM_RIGHTS,
                    array.array("i", [fd]),
                )],
            )

            with self.assertRaises(SystemSessionError):
                self.receive()
        finally:
            os.close(fd)

    def test_invalid_protocol_versions_denied(self):
        for version in (True, 0, 2, "1", None):
            with self.subTest(version=version):
                with self.assertRaises(SystemSessionError):
                    dispatch_system_request(
                        self.api,
                        "nord-shell",
                        {
                            "version": version,
                            "operation": "applications.discover",
                        },
                    )

        self.api.request.assert_not_called()

    def test_unknown_component_denied(self):
        with self.assertRaises(SystemSessionError):
            dispatch_system_request(
                self.api,
                "ordinary-application",
                {
                    "version": 1,
                    "operation": "applications.discover",
                },
            )

        self.api.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
