"""Authenticated system service integration tests."""

import json
import os
import socket
import threading
import time
import unittest
import tempfile

from pathlib import Path
from unittest.mock import patch

from nord_kernel_api.execution import ExecutionCancelled
from nord_user_api.system_session import configure_channel

from nord_user_api.system_service import SystemService


class SystemServiceTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        root = Path(temporary.name)
        self.home = root / "home"
        self.catalog = root / "catalog"

        self.home.mkdir()
        self.catalog.mkdir()
        (self.home / "Applications").mkdir()
        (self.home / "Games").mkdir()

        notification_path = patch(
            "nord_user_api.system_service.CATALOG_DIRECTORY",
            self.catalog,
        )

        notification_path.start()
        self.addCleanup(notification_path.stop)

        self.server, self.client = socket.socketpair(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        )

        configure_channel(self.server)
        self.client.settimeout(3)
        self.alive = threading.Event()
        self.alive.set()

        self.started = threading.Event()
        self.release = threading.Event()
        self.cancelled = threading.Event()
        self.finished = threading.Event()
        self.requests = []

        test = self

        class API:
            home = test.home

            def request(self, request):
                test.requests.append(request)
                return []

            def launch(self, application, *, cancellation):
                test.requests.append({
                    "version": 1,
                    "operation": "applications.launch",
                    "application": application,
                })

                test.started.set()
                deadline = time.monotonic() + 5

                try:
                    while not test.release.wait(0.01):
                        cancellation.checkpoint()

                        if time.monotonic() >= deadline:
                            raise TimeoutError(
                                "Launch fixture timed out."
                            )

                    cancellation.checkpoint()
                    return 0

                except ExecutionCancelled:
                    test.cancelled.set()
                    raise

                finally:
                    test.finished.set()

        self.factory = API
        self.worker = None
        self.addCleanup(self.cleanup)

    def start(self, *, pid=None, shutdown_timeout=2.0):
        service = SystemService(
            self.factory,
            "nord-shell",
            expected_pid=os.getpid() if pid is None else pid,
            expected_uid=os.getuid(),
            expected_gid=os.getgid(),
            shutdown_timeout=shutdown_timeout,
        )

        self.service = service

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

    def synchronize(self):
        self.request(1, "applications.discover")
        self.assertTrue(self.response()["ok"])

    def expect_catalog_event(self):
        self.assertEqual(self.response(), {
            "version": 1,
            "event": "applications.changed",
        })

    def publish_pointer(self, directory):
        # Publish a single registration. Writing the final name directly
        # can deliver CREATE and CLOSE_WRITE in separate notification batches.
        temporary = self.home / directory / ".example.tmp"
        temporary.write_text("{}")
        temporary.replace(temporary.with_name("example.nord"))

    def test_registration_notification(self):
        self.start()
        self.synchronize()

        self.publish_pointer("Applications")

        self.expect_catalog_event()

        self.request(2, "applications.discover")
        self.assertEqual(self.response()["id"], 2)

    def test_publication_notification(self):
        self.start()
        self.synchronize()

        temporary = self.catalog / ".revision-test"
        temporary.write_text("{}")
        temporary.replace(self.catalog / "revision")

        self.expect_catalog_event()

    def test_notification_during_application_execution(self):
        self.start()
        self.synchronize()

        self.request(
            2,
            "applications.launch",
            application="org.nord.Write",
        )

        self.assertTrue(self.started.wait(2))

        self.publish_pointer("Games")

        self.expect_catalog_event()

        self.release.set()

        reply = self.response()
        self.assertEqual(reply["id"], 2)
        self.assertTrue(reply["ok"])

    def test_unrelated_files_do_not_notify(self):
        self.start()
        self.synchronize()

        (self.home / "document.txt").write_text("example")
        (self.catalog / ".temporary").write_text("{}")

        self.request(2, "applications.discover")

        reply = self.response()
        self.assertEqual(reply["id"], 2)
        self.assertTrue(reply["ok"])

    def test_unauthorized_operation(self):
        self.start()
        self.request(1, "documents.delete")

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

    def test_session_revocation_cancels_execution(self):
        self.start()

        self.request(
            1,
            "applications.launch",
            application="org.nord.Write",
        )

        self.assertTrue(self.started.wait(2))

        self.alive.clear()

        self.assertTrue(self.cancelled.wait(2))
        self.assertTrue(self.finished.wait(2))
        self.assertEqual(self.client.recv(65536), b"")
        self.assertFalse(self.release.is_set())

    def test_disconnect_cancels_execution(self):
        self.start()

        self.request(
            1,
            "applications.launch",
            application="org.nord.Write",
        )

        self.assertTrue(self.started.wait(2))

        self.client.close()

        self.assertTrue(self.cancelled.wait(2))
        self.assertTrue(self.finished.wait(2))
        self.assertFalse(self.release.is_set())

    def test_shutdown_drains_active_execution(self):
        self.start()

        self.request(
            1,
            "applications.launch",
            application="org.nord.Write",
        )

        self.assertTrue(self.started.wait(2))
        self.alive.clear()

        self.worker.join(3)

        self.assertFalse(self.worker.is_alive())
        self.assertTrue(self.finished.is_set())
        self.assertTrue(self.cancelled.is_set())
        self.assertTrue(self.service.shutdown_complete)

    def test_shutdown_reports_unfinished_request(self):
        started = threading.Event()
        release = threading.Event()

        def blocked_read(preferences):
            started.set()
            release.wait(5)
            return []

        with patch(
            "nord_user_api.system_preferences.DockPreferences.read",
            blocked_read,
        ):
            try:
                self.start(shutdown_timeout=0.05)

                self.request(1, "preferences.dock.read")
                self.assertTrue(started.wait(2))

                self.alive.clear()
                self.worker.join(2)

                self.assertFalse(self.worker.is_alive())
                self.assertFalse(self.service.shutdown_complete)

            finally:
                release.set()

    def test_session_revocation(self):
        self.start()
        self.request(1, "applications.discover")
        self.assertTrue(self.response()["ok"])

        self.alive.clear()
        self.assertEqual(self.client.recv(65536), b"")


if __name__ == "__main__":
    unittest.main()
