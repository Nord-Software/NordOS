import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from nord_user_api.document_catalog import DocumentCatalog
from nord_user_api.system_session import (
    dispatch_system_request,
    SystemSessionError,
)


class DocumentCatalogTests(unittest.TestCase):

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)

        for location in DocumentCatalog.LOCATIONS:
            (self.home / location).mkdir()

        self.api = SimpleNamespace(home=self.home)
        self.request = {
            "version": 1,
            "operation": "documents.discover",
        }

    def discover(self):
        return dispatch_system_request(
            self.api, "nord-shell", self.request
        )

    def test_empty_catalog(self):
        self.assertEqual(self.discover(), [])

    def test_real_files(self):
        for location in DocumentCatalog.LOCATIONS:
            (self.home / location / "Example.txt").write_text("Test")

        result = self.discover()

        self.assertEqual(len(result), 4)
        self.assertEqual(
            {entry["location"] for entry in result},
            set(DocumentCatalog.LOCATIONS),
        )

    def test_hidden_files_and_symlinks_excluded(self):
        documents = self.home / "Documents"

        (documents / ".hidden").write_text("Private")
        (documents / "link").symlink_to("/etc/passwd")
        (documents / "Folder").mkdir()

        self.assertEqual(self.discover(), [])

    def test_untrusted_component_denied(self):
        with self.assertRaises(SystemSessionError):
            dispatch_system_request(
                self.api, "nord-write", self.request
            )

    def test_arbitrary_directory_denied(self):
        request = dict(self.request, directory="/etc")

        with self.assertRaises(SystemSessionError):
            dispatch_system_request(
                self.api, "nord-shell", request
            )


if __name__ == "__main__":
    unittest.main()
