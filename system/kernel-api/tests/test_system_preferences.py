import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from nord_user_api.system_preferences import (
    DockPreferences,
    PreferenceError,
)


class DockPreferenceTests(unittest.TestCase):

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.preferences = DockPreferences(self.home)
        self.path = self.preferences.path

    def test_defaults(self):
        self.assertEqual(
            self.preferences.read(), ["nord-write"]
        )

    def test_ordered_roundtrip(self):
        pins = ["nord-gallery", "nord-write"]
        self.assertEqual(self.preferences.write(pins), pins)
        self.assertEqual(self.preferences.read(), pins)

    def test_empty_roundtrip(self):
        self.preferences.write([])
        self.assertEqual(self.preferences.read(), [])

    def test_configuration_format(self):
        self.preferences.write(["nord-write"])

        self.assertIn(
            "\nPinnedApplications=nord-write\n",
            self.path.read_text(),
        )

    def test_unrelated_settings_preserved(self):
        self.preferences.write(["nord-write"])

        self.path.write_text(
            "[General]\n"
            "PinnedApplications=nord-write\n"
            "IconSize=48\n"
            "[Appearance]\n"
            "Opacity=80\n"
        )

        self.preferences.write(["nord-gallery"])
        content = self.path.read_text()

        self.assertIn("IconSize=48\n", content)
        self.assertIn("[Appearance]\nOpacity=80\n", content)
        self.assertEqual(
            self.preferences.read(), ["nord-gallery"]
        )

    def test_invalid_preferences(self):
        for pins in (
            ["../invalid"],
            ["/bin/sh"],
            ["nord-write", "nord-write"],
            [123],
            [f"app-{i}" for i in range(257)],
        ):
            with self.subTest(pins=pins):
                with self.assertRaises(PreferenceError):
                    self.preferences.write(pins)

    def test_symlink_directory_denied(self):
        with TemporaryDirectory() as external:
            (self.home / ".config").symlink_to(
                external, target_is_directory=True
            )

            with self.assertRaises(OSError):
                self.preferences.read()

            with self.assertRaises(OSError):
                self.preferences.write([])

            self.assertEqual(list(Path(external).iterdir()), [])

    def test_symlink_file_denied(self):
        self.preferences.write([])
        self.path.unlink()

        target = self.home / "protected.txt"
        target.write_text("unchanged")
        self.path.symlink_to(target)

        with self.assertRaises(OSError):
            self.preferences.read()

        with self.assertRaises(OSError):
            self.preferences.write(["nord-write"])

        self.assertEqual(target.read_text(), "unchanged")

    def test_hardlink_denied(self):
        self.preferences.write([])
        os.link(self.path, self.home / "linked.conf")

        with self.assertRaises(PreferenceError):
            self.preferences.read()

        with self.assertRaises(PreferenceError):
            self.preferences.write(["nord-write"])

    def test_writable_directory_denied(self):
        self.preferences.write([])
        self.path.parent.chmod(0o777)

        with self.assertRaises(PreferenceError):
            self.preferences.read()

        with self.assertRaises(PreferenceError):
            self.preferences.write([])

    def test_oversized_configuration_denied(self):
        self.preferences.write([])
        self.path.write_bytes(b"x" * 65537)

        with self.assertRaises(PreferenceError):
            self.preferences.read()

    def test_private_file_permissions(self):
        self.preferences.write([])
        self.assertEqual(
            self.path.stat().st_mode & 0o777, 0o600
        )


if __name__ == "__main__":
    unittest.main()
