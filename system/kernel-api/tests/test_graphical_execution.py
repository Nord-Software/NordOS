"""Regression tests for shared User API graphical execution."""

import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from nord_user_api.graphical_execution import graphical_execution


class GraphicalExecutionTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.execution = SimpleNamespace(identity=object())
        self.home = Path("/test/home")
        self.connection = SimpleNamespace(
            endpoint="/test/runtime/wayland"
        )

    @contextmanager
    def register(self, identity):
        self.assertIs(identity, self.execution.identity)
        self.events.append("register")
        try:
            yield self.connection
        finally:
            self.events.append("unregister")

    @contextmanager
    def transfer(self, execution, connection, home):
        self.assertIs(execution, self.execution)
        self.assertIs(connection, self.connection)
        self.assertEqual(home, self.home)
        self.events.append("transfer-start")
        try:
            yield
        finally:
            self.events.append("transfer-stop")

    def exercise(self, fail=False):
        with patch(
            "nord_user_api.graphical_execution.register_execution",
            side_effect=self.register,
        ), patch(
            "nord_user_api.graphical_execution.file_transfer_worker",
            side_effect=self.transfer,
        ):
            with graphical_execution(self.execution, self.home) as options:
                self.assertEqual(options, {
                    "execution_wayland": self.connection.endpoint
                })
                self.events.append("execute")
                if fail:
                    raise RuntimeError("Application execution failed")

    def test_normal_execution(self):
        self.exercise()
        self.assertEqual(self.events, [
            "register", "transfer-start", "execute",
            "transfer-stop", "unregister",
        ])

    def test_cleanup_after_execution_failure(self):
        with self.assertRaisesRegex(RuntimeError, "execution failed"):
            self.exercise(fail=True)

        self.assertEqual(self.events, [
            "register", "transfer-start", "execute",
            "transfer-stop", "unregister",
        ])

    def test_registration_failure_prevents_execution(self):
        with patch(
            "nord_user_api.graphical_execution.register_execution",
            side_effect=PermissionError("Registration denied"),
        ), patch(
            "nord_user_api.graphical_execution.file_transfer_worker",
        ) as transfer:
            with self.assertRaises(PermissionError):
                with graphical_execution(self.execution, self.home):
                    self.fail("Unauthorized execution proceeded")

            transfer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
