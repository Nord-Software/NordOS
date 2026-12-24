"""Correlated transport tests for trusted system sessions."""

import array
import json
import os
import socket
import unittest

from nord_user_api.large_requests import (
    LARGE_RESPONSE_MARKER,
    read_sealed_request,
)
from nord_user_api.system_session import (
    SystemSessionError,
    send_system_response,
    validate_system_envelope,
)


class SystemTransportTests(unittest.TestCase):

    def setUp(self):
        self.server, self.client = socket.socketpair(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        )
        self.server.settimeout(2)
        self.client.settimeout(2)
        self.addCleanup(self.server.close)
        self.addCleanup(self.client.close)

    def test_valid_envelope(self):
        request = {"version": 1, "operation": "applications.discover"}
        self.assertEqual(
            validate_system_envelope({"id": 7, "request": request}),
            (7, request),
        )

    def test_invalid_identifiers(self):
        for identifier in (None, True, False, 0, -1, "1", 2147483648):
            with self.subTest(identifier=identifier):
                with self.assertRaises(SystemSessionError):
                    validate_system_envelope({
                        "id": identifier,
                        "request": {},
                    })

    def test_invalid_envelopes(self):
        for message in (
            [],
            {},
            {"id": 1, "request": []},
            {"id": 1, "request": {}, "component": "root"},
            {"id": 1, "request": {}, "uid": 0},
        ):
            with self.subTest(message=message):
                with self.assertRaises(SystemSessionError):
                    validate_system_envelope(message)

    def test_correlated_success(self):
        send_system_response(self.server, [], request_id=7)
        self.assertEqual(json.loads(self.client.recv(4096)), {
            "version": 1,
            "id": 7,
            "ok": True,
            "result": [],
        })

    def test_correlated_failure(self):
        send_system_response(
            self.server,
            request_id=8,
            error="System capability denied.",
        )
        self.assertEqual(json.loads(self.client.recv(4096)), {
            "version": 1,
            "id": 8,
            "ok": False,
            "error": "System capability denied.",
        })

    def test_out_of_order_responses(self):
        send_system_response(self.server, [], request_id=2)
        send_system_response(self.server, {}, request_id=1)
        self.assertEqual(json.loads(self.client.recv(4096))["id"], 2)
        self.assertEqual(json.loads(self.client.recv(4096))["id"], 1)

    def test_large_correlated_response(self):
        result = ["x" * 100000]

        send_system_response(self.server, result, request_id=9)

        descriptors = array.array("i")
        message, ancillary, flags, _ = self.client.recvmsg(
            65536,
            socket.CMSG_SPACE(descriptors.itemsize),
            socket.MSG_CMSG_CLOEXEC,
        )

        try:
            for level, kind, data in ancillary:
                if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                    descriptors.frombytes(data)

            self.assertEqual(flags & (
                socket.MSG_TRUNC | socket.MSG_CTRUNC
            ), 0)
            self.assertEqual(message, LARGE_RESPONSE_MARKER)
            self.assertEqual(len(descriptors), 1)

            response = json.loads(read_sealed_request(descriptors[0]))
            self.assertEqual(response["id"], 9)
            self.assertTrue(response["ok"])
            self.assertEqual(response["result"], result)
        finally:
            for descriptor in descriptors:
                os.close(descriptor)


if __name__ == "__main__":
    unittest.main()
