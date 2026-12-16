"""Regression tests for persistent application discovery."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from nord_user_api.native_authorizer import NativeAuthorizer
from nord_user_api.permission_manager import PermissionManager
from nord_user_api.permission_registry import PermissionRegistry
from nord_user_api.permissions import PermissionRequest


class DiscoveryPermissionTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.database = Path(self.temp.name) / "permissions.sqlite3"
        self.registry = PermissionRegistry(self.database)

        self.authorizer = NativeAuthorizer()
        self.manager = PermissionManager(
            self.authorizer,
            permission_registry=self.registry,
        )

    def permission(self, application="nord-software",
                   operation="applications.discover",
                   location="Applications"):
        return PermissionRequest(
            application=application,
            operation=operation,
            location=location,
            folder="",
            filename="",
        )

    def test_deny(self):
        with patch.object(self.authorizer, "_run",
                          return_value=1):
            self.assertFalse(
                self.manager.authorize(self.permission())
            )

        self.assertEqual(self.registry.list_permissions(), [])

    def test_allow_once(self):
        with patch.object(self.authorizer, "_run",
                          return_value=0) as prompt:
            self.assertTrue(
                self.manager.authorize(self.permission())
            )
            self.assertTrue(
                self.manager.authorize(self.permission())
            )
            self.assertEqual(prompt.call_count, 2)

        self.assertEqual(self.registry.list_permissions(), [])

    def test_always_allow(self):
        with patch.object(self.authorizer, "_run",
                          return_value=7) as prompt:
            self.assertTrue(
                self.manager.authorize(self.permission())
            )
            self.assertTrue(
                self.manager.authorize(self.permission())
            )
            self.assertEqual(prompt.call_count, 1)

        records = self.registry.list_permissions()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["application"], "nord-software")
        self.assertEqual(records[0]["capability"], "applications.discover")
        self.assertEqual(records[0]["access"], "read")
        self.assertEqual(records[0]["lifetime"], "persistent")

    def test_persistence_across_manager_restart(self):
        with patch.object(self.authorizer, "_run",
                          return_value=7):
            self.assertTrue(
                self.manager.authorize(self.permission())
            )

        registry = PermissionRegistry(self.database)
        authorizer = NativeAuthorizer()

        manager = PermissionManager(
            authorizer,
            permission_registry=registry,
        )

        with patch.object(authorizer, "_run") as prompt:
            self.assertTrue(manager.authorize(self.permission()))
            prompt.assert_not_called()

    def test_revocation(self):
        with patch.object(self.authorizer, "_run",
                          return_value=7):
            self.assertTrue(
                self.manager.authorize(self.permission())
            )

        record = self.registry.list_permissions()[0]
        self.assertTrue(self.registry.revoke(record["id"]))

        with patch.object(self.authorizer, "_run",
                          return_value=1) as prompt:
            self.assertFalse(
                self.manager.authorize(self.permission())
            )
            prompt.assert_called_once()

    def test_application_isolation(self):
        with patch.object(self.authorizer, "_run",
                          return_value=7):
            self.assertTrue(
                self.manager.authorize(self.permission())
            )

        with patch.object(self.authorizer, "_run",
                          return_value=1) as prompt:
            self.assertFalse(
                self.manager.authorize(
                    self.permission(application="another-app")
                )
            )
            prompt.assert_called_once()

    def test_operation_isolation(self):
        with patch.object(self.authorizer, "_run",
                          return_value=7):
            self.assertTrue(
                self.manager.authorize(self.permission())
            )

        for operation in (
            "applications.install",
            "applications.remove",
            "applications.launch",
            "documents.delete",
        ):
            with self.subTest(operation=operation):
                with patch.object(self.authorizer, "_run",
                                  return_value=1):
                    self.assertFalse(
                        self.manager.authorize(
                            self.permission(operation=operation)
                        )
                    )

    def test_invalid_scope(self):
        with patch.object(self.authorizer, "_run") as prompt:
            self.assertFalse(
                self.manager.authorize(
                    self.permission(location="Documents")
                )
            )
            prompt.assert_not_called()

    def test_unknown_decision(self):
        for decision in (2, 3, 4, 5, 6, 8, -1, True, None):
            with self.subTest(decision=decision):
                with patch.object(self.authorizer, "_run",
                                  return_value=decision):
                    self.assertFalse(
                        self.manager.authorize(self.permission())
                    )

        self.assertEqual(self.registry.list_permissions(), [])

    def test_registry_failure_denies(self):
        with patch.object(self.registry, "grant",
                          side_effect=RuntimeError("Storage failure")):
            with patch.object(self.authorizer, "_run",
                              return_value=7):
                self.assertFalse(
                    self.manager.authorize(self.permission())
                )

    def test_boolean_authorizer_compatibility(self):
        authorizer = Mock(return_value=True)

        manager = PermissionManager(
            authorizer,
            permission_registry=self.registry,
        )

        self.assertTrue(manager.authorize(self.permission()))
        authorizer.assert_called_once()

        self.assertEqual(self.registry.list_permissions(), [])


if __name__ == "__main__":
    unittest.main()
