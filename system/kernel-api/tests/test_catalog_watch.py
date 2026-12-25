"""Regression tests for User API catalog notifications."""

import errno
import os
import tempfile
import unittest

from pathlib import Path
from select import select
from unittest.mock import patch

from nord_user_api.catalog_watch import (
    CatalogWatch,
    EVENT,
    IN_Q_OVERFLOW,
)


class CatalogWatchTests(unittest.TestCase):

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)

        self.root = Path(self.temporary.name)
        self.home = self.root / "home"
        self.catalog = self.root / "catalog"
        self.applications = self.home / "Applications"
        self.games = self.home / "Games"

        for directory in (
            self.home,
            self.catalog,
            self.applications,
            self.games,
        ):
            directory.mkdir()

        self.watch = CatalogWatch(self.home, self.catalog)
        self.addCleanup(self.watch.close)

    def expect_change(self):
        self.assertTrue(
            select([self.watch.fd], [], [], 2)[0]
        )
        self.assertTrue(self.watch.changed())

    def test_idle(self):
        self.assertFalse(self.watch.changed())

    def test_application_registration(self):
        pointer = self.applications / "example.nord"
        pointer.write_text("{}")
        self.expect_change()

        pointer.write_text('{"format":1}')
        self.expect_change()

        pointer.unlink()
        self.expect_change()

    def test_game_registration(self):
        (self.games / "example.nord").write_text("{}")
        self.expect_change()

    def test_legacy_registration(self):
        (self.applications / "example.app").write_text("{}")
        self.expect_change()

    def test_unrelated_files(self):
        (self.home / "document.txt").write_text("example")
        (self.applications / "notes.txt").write_text("example")
        (self.catalog / ".revision-temporary").write_text("{}")

        self.assertFalse(self.watch.changed())

    def test_atomic_catalog_revision(self):
        temporary = self.catalog / ".revision-temporary"
        temporary.write_text("{}")
        temporary.replace(self.catalog / "revision")

        self.expect_change()

    def test_registration_directory_replacement(self):
        self.applications.rename(self.home / "old-applications")
        self.applications.mkdir()

        self.expect_change()

        (self.applications / "new.nord").write_text("{}")
        self.expect_change()

    def test_registration_directory_removal(self):
        self.applications.rmdir()
        self.expect_change()

        self.applications.mkdir()
        self.expect_change()

        (self.applications / "new.nord").write_text("{}")
        self.expect_change()

    def test_catalog_directory_replacement(self):
        self.catalog.rename(self.root / "old-catalog")
        self.catalog.mkdir()

        self.expect_change()

        (self.catalog / "revision").write_text("{}")
        self.expect_change()

    def test_refuse_symlink_registration_directory(self):
        external = self.root / "external"
        external.mkdir()

        self.applications.rmdir()
        self.applications.symlink_to(
            external, target_is_directory=True
        )

        self.expect_change()

        (external / "unexpected.nord").write_text("{}")
        self.assertFalse(self.watch.changed())

        self.applications.unlink()
        self.applications.mkdir()

        self.expect_change()

        (self.applications / "valid.nord").write_text("{}")
        self.expect_change()

    def test_queue_overflow_recovery(self):
        overflow = EVENT.pack(-1, IN_Q_OVERFLOW, 0, 0)

        with patch(
            "nord_user_api.catalog_watch.os.read",
            side_effect=[
                overflow,
                BlockingIOError(errno.EAGAIN, "Would block"),
            ],
        ):
            self.assertTrue(self.watch.changed())

        (self.applications / "after-overflow.nord").write_text("{}")
        self.expect_change()

    def test_descriptor_cleanup(self):
        descriptor = self.watch.fd

        self.assertFalse(os.get_inheritable(descriptor))

        self.watch.close()

        self.assertEqual(self.watch.fd, -1)
        self.assertFalse(self.watch.watches)

        with self.assertRaises(OSError):
            os.fstat(descriptor)

        self.watch.close()


if __name__ == "__main__":
    unittest.main()
