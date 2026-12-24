"""Authenticated system service integration tests."""

import json
import os
import socket
import threading
import unittest

from nord_user_api.system_service import SystemService


class SystemServiceTests(unittest.TestCase):

    def setUp(self):
        self.server, self.client = socket.socketpair(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        )

        self.client.settimeout(3)
        self.alive = threading.Event()
        self.alive.set()

        self.started = threading.Event()
        self.release = threading.Event()
        self.requests = []

        test = self

        class API:
            def request(self, request):
                test.requests.append(request)

                if request["operation"] == "applications.launch":
                    test.started.set()

                    if not test.release.wait(5):
                        raise TimeoutError("Launch fixture timed out.")

                    return 0

                return []

        self.factory = API
        self.worker = None
        self.addCleanup(self.cleanup)

    def start(self, *, pid=None):
        service = SystemService(
            self.factory,
            "nord-shell",
            expected_pid=os.getpid() if pid is None else pid,
            expected_uid=os.getuid(),
            expected_gid=os.getgid(),
        )

        self.worker = threading.Thread(
            target=service.serve,
            args=(self.server,),
            kwargs={"session_alive": self.alive.is_set},
        )

        self.worker.start()

    def cleanup(self):
        self.alive.clear()
        self.release.set()
        self.client.close()

        if self.worker is not None:
            self.worker.join(3)
            self.assertFalse(self.worker.is_alive())

        self.server.close()

    def request(self, identifier, operation, **fields):
        self.client.send(json.dumps({
            "id": identifier,
            "request": {
                "version": 1,
                "operation": operation,
                **fields,
            },
        }).encode())

    def response(self):
        return json.loads(self.client.recv(65536))

    def test_authenticated_discovery(self):
        self.start()
        self.request(1, "applications.discover")

        self.assertEqual(self.response(), {
            "version": 1,
            "id": 1,
            "ok": True,
            "result": [],
        })

    def test_discovery_during_application_execution(self):
        self.start()

        self.request(
            1,
            "applications.launch",
            application="org.nord.Write",
        )

        self.assertTrue(self.started.wait(2))

        self.request(2, "applications.discover")

        reply = self.response()
        self.assertEqual(reply["id"], 2)
        self.assertTrue(reply["ok"])

        self.release.set()

        reply = self.response()
        self.assertEqual(reply["id"], 1)
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["result"], 0)

    def test_unauthorized_operation(self):
        self.start()
        self.request(1, "documents.discover")

        reply = self.response()
        self.assertFalse(reply["ok"])
        self.assertEqual(self.requests, [])

    def test_wrong_process_revokes_channel(self):
        self.start(pid=os.getpid() + 1)
        self.request(1, "applications.discover")

        self.assertEqual(self.client.recv(65536), b"")
        self.assertEqual(self.requests, [])

    def test_replayed_identifier_revokes_channel(self):
        self.start()
        self.request(1, "applications.discover")
        self.assertTrue(self.response()["ok"])

        self.request(1, "applications.discover")
        self.assertEqual(self.client.recv(65536), b"")
        self.assertEqual(len(self.requests), 1)

    def test_session_revocation(self):
        self.start()
        self.request(1, "applications.discover")
        self.assertTrue(self.response()["ok"])

        self.alive.clear()
        self.assertEqual(self.client.recv(65536), b"")


if __name__ == "__main__":
    unittest.main()
