import json
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from nord_user_api.api import APIError, UserAPI
from nord_user_api.trust import TrustError


class ApplicationUnprovisionTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.home = Path(temporary.name)

        for name in ("Applications", "Games", "Documents"):
            (self.home / name).mkdir()

        self.api = UserAPI(home=self.home)

        self.catalog = patch.object(
            self.api,
            "installed_applications",
            return_value={},
        )

        self.installed = self.catalog.start()
        self.addCleanup(self.catalog.stop)

    def pointer(self, name, identifier, category="Applications"):
        path = self.home / category / name

        path.write_text(json.dumps({
            "format": 1,
            "application": identifier,
        }))

        return path

    def unprovision(self):
        return self.api.request({
            "version": 1,
            "operation": "applications.unprovision",
            "application": "nord-write",
        })

    def test_remove_matching_pointers(self):
        first = self.pointer(
            "Nord Write.nord", "nord-write"
        )

        second = self.pointer(
            "Renamed.nord", "nord-write", "Games"
        )

        other = self.pointer(
            "Nord Browser.nord", "nord-browser"
        )

        result = self.unprovision()

        self.assertEqual(result["removed"], 2)
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())
        self.assertTrue(other.exists())

    def test_preserve_documents(self):
        document = (
            self.home / "Documents/Lifecycle Test.nord"
        )

        document.write_text("Preserve me.")

        self.pointer("Nord Write.nord", "nord-write")

        self.unprovision()

        self.assertEqual(
            document.read_text(), "Preserve me."
        )

    def test_reject_installed_application(self):
        pointer = self.pointer(
            "Nord Write.nord", "nord-write"
        )

        self.installed.return_value = {
            "nord-write": {"runtime_available": False}
        }

        with self.assertRaises(APIError):
            self.unprovision()

        self.assertTrue(pointer.exists())

    def test_ignore_malformed_pointer(self):
        pointer = self.home / "Applications/Invalid.nord"
        pointer.write_text("Not an application pointer")

        self.assertEqual(
            self.unprovision()["removed"], 0
        )

        self.assertTrue(pointer.exists())

    def test_ignore_symlink(self):
        target = self.pointer(
            "Original.nord", "nord-write", "Documents"
        )

        link = self.home / "Applications/Link.nord"
        link.symlink_to(target)

        self.assertEqual(
            self.unprovision()["removed"], 0
        )

        self.assertTrue(link.is_symlink())
        self.assertTrue(target.exists())

    def test_ignore_executable_pointer(self):
        pointer = self.pointer(
            "Executable.nord", "nord-write"
        )

        pointer.chmod(0o755)

        self.assertEqual(
            self.unprovision()["removed"], 0
        )

        self.assertTrue(pointer.exists())

    def test_repeated_cleanup(self):
        self.pointer("Nord Write.nord", "nord-write")

        self.assertEqual(
            self.unprovision()["removed"], 1
        )

        self.assertEqual(
            self.unprovision()["removed"], 0
        )

    def test_administrative_caller_rejected(self):
        with patch(
            "nord_user_api.api.assert_application_caller",
            side_effect=TrustError("Denied"),
        ):
            with self.assertRaises(APIError):
                self.unprovision()


if __name__ == "__main__":
    unittest.main()
