"""Concurrent trusted system execution tests."""

import threading
import time

from nord_kernel_api.execution import ExecutionCancelled
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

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

        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)

        test = self

        class API:
            home = test.home

            def request(self, request):
                return []

            def launch(self, application, *, cancellation):
                test.started.set()
                deadline = time.monotonic() + 5

                while not test.release.wait(0.01):
                    cancellation.checkpoint()

                    if time.monotonic() >= deadline:
                        raise TimeoutError("Launch fixture timed out.")

                cancellation.checkpoint()
                return 0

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

    def test_preferences_during_launch(self):
        launch = self.start_launch()

        pins = ["nord-gallery", "nord-write"]

        write = self.dispatcher.submit(2, {
            "version": 1,
            "operation": "preferences.dock.write",
            "pins": pins,
        })

        self.assertEqual(write.result(timeout=2), pins)

        read = self.dispatcher.submit(3, {
            "version": 1,
            "operation": "preferences.dock.read",
        })

        self.assertEqual(read.result(timeout=2), pins)
        self.assertFalse(launch.done())

        self.release.set()
        self.assertEqual(launch.result(timeout=2), 0)

    def test_preferences_execute_in_order(self):
        first = self.dispatcher.submit(1, {
            "version": 1,
            "operation": "preferences.dock.write",
            "pins": ["nord-write"],
        })

        second = self.dispatcher.submit(2, {
            "version": 1,
            "operation": "preferences.dock.write",
            "pins": ["nord-gallery"],
        })

        read = self.dispatcher.submit(3, {
            "version": 1,
            "operation": "preferences.dock.read",
        })

        self.assertEqual(
            first.result(timeout=2), ["nord-write"]
        )

        self.assertEqual(
            second.result(timeout=2), ["nord-gallery"]
        )

        self.assertEqual(
            read.result(timeout=2), ["nord-gallery"]
        )

    def test_preference_capacity_enforced(self):
        started = threading.Event()
        release = threading.Event()

        def blocked_read(preferences):
            started.set()

            if not release.wait(5):
                raise TimeoutError("Preference fixture timed out.")

            return []

        request = {
            "version": 1,
            "operation": "preferences.dock.read",
        }

        with patch(
            "nord_user_api.system_preferences.DockPreferences.read",
            blocked_read,
        ):
            try:
                futures = [
                    self.dispatcher.submit(i, request)
                    for i in range(1, 9)
                ]

                self.assertTrue(started.wait(2))

                with self.assertRaises(SystemSessionError):
                    self.dispatcher.submit(9, request)

                discovery = self.dispatcher.submit(10, DISCOVER)
                self.assertEqual(discovery.result(timeout=2), [])

            finally:
                release.set()

            for future in futures:
                self.assertEqual(future.result(timeout=2), [])

    def test_preference_defaults(self):
        future = self.dispatcher.submit(1, {
            "version": 1,
            "operation": "preferences.dock.read",
        })

        self.assertEqual(
            future.result(timeout=2), ["nord-write"]
        )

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

    def test_close_cancels_active_launch(self):
        launch = self.start_launch()

        self.dispatcher.close()

        with self.assertRaises(ExecutionCancelled):
            launch.result(timeout=2)

        self.assertFalse(self.release.is_set())

    def test_repeated_close_is_safe(self):
        launch = self.start_launch()

        self.dispatcher.close()
        self.dispatcher.close()

        with self.assertRaises(ExecutionCancelled):
            launch.result(timeout=2)

    def test_cancelled_session_rejects_new_launch(self):
        launch = self.start_launch()

        self.dispatcher.close()

        with self.assertRaises(ExecutionCancelled):
            launch.result(timeout=2)

        with self.assertRaises(SystemSessionError):
            self.dispatcher.submit(2, LAUNCH)

    def test_wait_requires_closed_dispatcher(self):
        with self.assertRaises(SystemSessionError):
            self.dispatcher.wait_closed(0)

    def test_closed_dispatcher_drains_execution(self):
        launch = self.start_launch()

        self.dispatcher.close()

        self.assertTrue(self.dispatcher.wait_closed(2))

        with self.assertRaises(ExecutionCancelled):
            launch.result(timeout=0)

    def test_shutdown_wait_is_bounded(self):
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
                future = self.dispatcher.submit(1, {
                    "version": 1,
                    "operation": "preferences.dock.read",
                })

                self.assertTrue(started.wait(2))
                self.dispatcher.close()

                self.assertFalse(
                    self.dispatcher.wait_closed(0.05)
                )

                self.assertFalse(future.done())

            finally:
                release.set()

            self.assertTrue(self.dispatcher.wait_closed(2))
            self.assertEqual(future.result(timeout=0), [])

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
