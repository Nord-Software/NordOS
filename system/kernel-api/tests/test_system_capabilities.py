import unittest

from nord_user_api.system_capabilities import component_allows


class SystemCapabilityTests(unittest.TestCase):

    def test_shell_application_capabilities(self):
        for capability in (
            "applications.discover",
            "documents.discover",
            "applications.launch",
            "preferences.dock.read",
            "preferences.dock.write",
        ):
            self.assertTrue(
                component_allows("nord-shell", capability)
            )

    def test_unapproved_capabilities_denied(self):
        for capability in (
            "applications.install",
            "applications.remove",
            "media.discover",
            "subsystems.discover",
            "kernel.execute",
            "permissions.modify",
            "*",
        ):
            self.assertFalse(
                component_allows("nord-shell", capability)
            )

    def test_unknown_components_denied(self):
        for component in (
            "nord-write",
            "root",
            "developer",
            "",
            None,
        ):
            self.assertFalse(
                component_allows(component, "applications.launch")
            )

    def test_invalid_capabilities_denied(self):
        for capability in (None, [], {}, 1):
            self.assertFalse(
                component_allows("nord-shell", capability)
            )


if __name__ == "__main__":
    unittest.main()
