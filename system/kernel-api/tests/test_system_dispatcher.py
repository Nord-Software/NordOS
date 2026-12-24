"""Concurrent trusted system execution tests."""

import threading
import unittest

from nord_user_api.system_dispatcher import SystemDispatcher
from nord_user_api.system_session import SystemSessionError


DISCOVER = {
    "version": 1,
    "operation": "applications.discover",
}

LAUNCH = {
    "version": 1,
    "operation": "applications.launch",
    "application": "org.nord.Write",
}


class SystemDispatcherTests(unittest.TestCase):

    def setUp(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.instances = []

        test = self

        class API:
            def request(self, request):
                if request["operation"] == "applications.launch":
                    test.started.set()

                    if not test.release.wait(5):
                        raise TimeoutError("Launch fixture timed out.")

                    return 0

                return []

        def factory():
            api = API()
            self.instances.append(api)
            return api

        self.dispatcher = SystemDispatcher(
            factory, "nord-shell", max_launches=1
        )

        self.addCleanup(self.dispatcher.close)
        self.addCleanup(self.release.set)

    def start_launch(self):
        future = self.dispatcher.submit(1, LAUNCH)
        self.assertTrue(self.started.wait(2))
        return future

    def test_discovery_during_launch(self):
        launch = self.start_launch()

        discovery = self.dispatcher.submit(2, DISCOVER)

        self.assertEqual(discovery.result(timeout=2), [])
        self.assertFalse(launch.done())
        self.assertEqual(len(self.instances), 2)

        self.release.set()
        self.assertEqual(launch.result(timeout=2), 0)

    def test_duplicate_request_denied(self):
        self.start_launch()

        with self.assertRaises(SystemSessionError):
            self.dispatcher.submit(1, DISCOVER)

    def test_duplicate_application_denied(self):
        self.start_launch()

        with self.assertRaises(SystemSessionError):
            self.dispatcher.submit(2, LAUNCH)

    def test_launch_capacity_enforced(self):
        self.start_launch()

        with self.assertRaises(SystemSessionError):
            self.dispatcher.submit(
                2, {**LAUNCH, "application": "org.nord.Other"}
            )

    def test_unauthorized_operation_denied(self):
        with self.assertRaises(SystemSessionError):
            self.dispatcher.submit(1, {
                "version": 1,
                "operation": "documents.discover",
            })

        self.assertEqual(self.instances, [])

    def test_closed_session_denied(self):
        self.dispatcher.close()

        with self.assertRaises(SystemSessionError):
            self.dispatcher.submit(1, DISCOVER)

    def test_invalid_request_id_denied(self):
        for identifier in (True, 0, -1, "1"):
            with self.assertRaises(SystemSessionError):
                self.dispatcher.submit(identifier, DISCOVER)


if __name__ == "__main__":
    unittest.main()
