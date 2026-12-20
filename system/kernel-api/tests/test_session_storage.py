"""Exercise the broker without mounting a real disk or changing host permissions."""
from contextlib import nullcontext
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch

from nord_user_api import directory_drop, document_writeback
from nord_user_api import session_storage as store
from nord_user_api.document_writeback import DocumentTarget
from nord_user_api.resource_grants import ExecutionIdentity, ResourcePermissionError
from nord_user_api.resource_session import ResourceSession
from test_resource_session import MockAdapter


class VolumeTest(unittest.TestCase):
    def setUp(self):
        self.marker = self.enterContext(patch.object(store, "MARKER"))
        self.marker.lstat.return_value = Mock(st_mode=stat.S_IFREG | 0o644, st_uid=0, st_size=37)
        self.marker.read_text.return_value = "cee8d624-2566-477b-9355-87b8c1dae4a0"

    def test_legacy_requires_both_marker_and_mount_absent(self):
        self.marker.lstat.side_effect = FileNotFoundError
        with patch.object(Path, "is_mount", return_value=False):
            self.assertIsNone(store.SessionStorage().directories())
        with patch.object(Path, "is_mount", return_value=True):
            with self.assertRaises(ResourcePermissionError):
                store.SessionStorage()

    def test_missing_or_unsafe_mount_rejected(self):
        for row in ("", "/dev/vdc /UserSpace ext4 rw,nodev,nosuid,noexec 0 0",
                    "/dev/vdc /UserSpace btrfs rw,nodev,nosuid 0 0",
                    "/dev/vdc /UserSpace btrfs ro,nodev,nosuid,noexec 0 0"):
            with self.subTest(row=row), patch.object(Path, "read_text", return_value=row), \
                    patch.object(Path, "exists", return_value=True):
                with self.assertRaises(ResourcePermissionError):
                    store.SessionStorage()

    def test_wrong_device_or_invalid_marker_rejected(self):
        row = "/dev/vdc /UserSpace btrfs rw,nodev,nosuid,noexec 0 0"
        with patch.object(Path, "read_text", return_value=row), \
                patch.object(Path, "exists", return_value=False):
            with self.assertRaises(ResourcePermissionError):
                store.SessionStorage()
        self.marker.read_text.return_value = "../invalid"
        with self.assertRaises(ResourcePermissionError):
            store.SessionStorage()
        self.marker.lstat.return_value.st_mode = stat.S_IFLNK | 0o777
        with self.assertRaisesRegex(ResourcePermissionError, "volume record"):
            store.SessionStorage()


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / "Home"
        self.home.mkdir()
        self.doc = self.home / "song.wav"
        self.doc.write_bytes(b"original")
        self.sessions = self.root / "Sessions"
        self.recovery = self.root / "Recovery"
        for path in (self.sessions, self.recovery):
            path.mkdir(mode=0o700)
        self.volume = self.enterContext(patch.object(store, "_volume", return_value="disk"))
        self.layout = self.enterContext(patch.object(
            store, "_layout", return_value=(self.sessions, self.recovery)))
        # Host fixtures may live on tmpfs. Forge checks actual Btrfs extents in the guest.
        self.clone = self.enterContext(patch.object(
            document_writeback, "clone_into", side_effect=self.clone_fixture))
        self.enterContext(patch.object(ResourceSession, "_portal_visible_temp_directory",
                                       side_effect=AssertionError("unexpected fallback")))

    @staticmethod
    def clone_fixture(source, destination):
        size = os.fstat(source).st_size
        assert 0 < size <= 4096
        os.pwrite(destination, os.pread(source, size, 0), 0)

    def session(self):
        return ResourceSession(ExecutionIdentity.create("nord-write"), MockAdapter())

    def edit(self, session):
        parent = os.open(self.home, os.O_DIRECTORY | os.O_RDONLY)
        try:
            with self.doc.open("rb") as source:
                fd = source.fileno()
                target = DocumentTarget.capture(self.home, self.doc, fd, parent)
                resource = session.create_working_copy(
                    fd, self.doc.name, target=target, sync_on_close=True,
                    projection_parent="Music")
        finally:
            os.close(parent)
        working = session.adapter.descriptors[resource.document_id]
        return resource.document_id, Path(os.readlink(f"/proc/self/fd/{working}"))

    def test_concurrent_edits_isolated_conflict_recovered(self):
        a, b = self.session(), self.session()
        _, one = self.edit(a)
        _, two = self.edit(b)
        self.assertNotEqual(one.parent.parent, two.parent.parent)
        for path, session in ((one, a), (two, b)):
            self.assertEqual(path.parent.parent.parent, self.sessions)
            self.assertIn(session.identity.session.hex, path.parent.parent.name)
            self.assertEqual(stat.S_IMODE(path.parent.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        one.write_bytes(b"first edit")
        self.assertEqual(two.read_bytes(), b"original")
        two.write_bytes(b"later edit")
        a.close()
        self.assertFalse(one.exists())
        self.assertTrue(two.exists())
        with self.assertRaisesRegex(ResourcePermissionError, "recovery copy preserved"):
            b.close()
        self.assertEqual(self.doc.read_bytes(), b"first edit")
        self.assertFalse(list(self.sessions.iterdir()))
        saved, = self.recovery.iterdir()
        self.assertIn(b.identity.session.hex, saved.name)
        self.assertEqual(saved.read_bytes(), b"later edit")
        self.assertEqual(self.clone.call_count, 4)  # Two opens, one save and one recovery.
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)

    def test_revocation_does_not_commit(self):
        session = self.session()
        key, path = self.edit(session)
        path.write_bytes(b"private")
        session.bind_document_permission(key, 42, lambda: nullcontext(False))
        session.close()
        self.assertEqual(self.doc.read_bytes(), b"original")
        saved, = self.recovery.iterdir()
        self.assertEqual(saved.read_bytes(), b"private")

    def test_directory_snapshot_is_ephemeral(self):
        session = self.session()
        fd = os.open(self.home, os.O_DIRECTORY | os.O_RDONLY)
        try:
            session.create_directory_snapshot(fd, "samples")
        finally:
            os.close(fd)
        copy, = self.sessions.rglob("song.wav")
        self.assertEqual(copy.read_bytes(), b"original")
        session.close()
        self.assertFalse(copy.exists())

    def test_clone_failure_never_exports_partial_file_and_allows_retry(self):
        session = self.session()

        def failed_clone(source, destination):
            os.write(destination, b"partial")
            raise OSError("clone unavailable")

        self.clone.side_effect = failed_clone
        with self.assertRaisesRegex(ResourcePermissionError, "reflink failed"):
            self.edit(session)
        self.assertFalse(session.adapter.resources)
        self.assertFalse(list(self.sessions.rglob(self.doc.name)))
        self.clone.side_effect = self.clone_fixture
        _, path = self.edit(session)
        self.assertEqual(path.read_bytes(), b"original")
        session.close()

    def test_incomplete_or_raced_clone_is_rejected(self):
        session = self.session()
        self.clone.side_effect = lambda src, dst: os.write(dst, b"part")
        with self.assertRaisesRegex(ResourcePermissionError, "Incomplete"):
            self.edit(session)

        def mutate(source, destination):
            self.clone_fixture(source, destination)
            self.doc.write_bytes(b"outside edit")

        self.clone.side_effect = mutate
        with self.assertRaisesRegex(ResourcePermissionError, "changed during copying"):
            self.edit(session)
        self.assertFalse(session.adapter.resources)
        self.assertFalse(list(self.sessions.rglob(self.doc.name)))
        session.close()

    def test_save_and_recovery_clone_failure_keep_pending_edit(self):
        session = self.session()
        key, path = self.edit(session)
        path.write_bytes(b"pending")
        self.clone.side_effect = OSError("out of space")
        with self.assertRaisesRegex(ResourcePermissionError, "reflink failed"):
            session.commit_document(key)
        with self.assertRaisesRegex(ResourcePermissionError, "recovery incomplete"):
            session.close()
        self.assertEqual(path.read_bytes(), b"pending")
        self.assertEqual(self.doc.read_bytes(), b"original")
        self.assertFalse(list(self.home.glob(".nord-save-*")))
        self.assertFalse(list(self.recovery.iterdir()))
        self.clone.side_effect = self.clone_fixture
        session.close()
        self.assertEqual(self.doc.read_bytes(), b"pending")

    def test_read_only_and_import_clone_without_a_writeback_target(self):
        session = self.session()
        with self.doc.open("rb") as source:
            for read_only in (True, False):
                resource = session.create_working_copy(source.fileno(), self.doc.name, read_only=read_only)
                with self.assertRaises(ResourcePermissionError):
                    session.commit_document(resource.document_id)
        self.assertEqual(self.clone.call_count, 2)
        session.close()

    def test_empty_file_needs_no_clone_and_can_grow(self):
        self.doc.write_bytes(b"")
        session = self.session()
        _, path = self.edit(session)
        self.clone.assert_not_called()
        path.write_bytes(b"first recording")
        session.close()
        self.clone.assert_called_once()
        self.assertEqual(self.doc.read_bytes(), b"first recording")

    def test_snapshot_budgets_and_failed_clone_cleanup(self):
        session = self.session()
        fd = os.open(self.home, os.O_DIRECTORY | os.O_RDONLY)
        try:
            with patch.object(directory_drop, "MAX_BYTES", 1):
                with self.assertRaisesRegex(ResourcePermissionError, "size limit"):
                    directory_drop.copy_directory_snapshot(fd, self.root / "legacy")
                session.create_directory_snapshot(fd, "samples")
            self.clone.assert_called_once()
            with patch.object(directory_drop, "MAX_REFLINK_BYTES", 1):
                with self.assertRaisesRegex(ResourcePermissionError, "size limit"):
                    session.create_directory_snapshot(fd, "large")
            self.clone.side_effect = OSError("clone unavailable")
            with self.assertRaisesRegex(ResourcePermissionError, "reflink failed"):
                session.create_directory_snapshot(fd, "failed")
            self.assertEqual(len(session.adapter.resources), 1)
            self.assertEqual(len(list(self.sessions.rglob("directory-drop-*"))), 1)
        finally:
            os.close(fd)
            session.close()

    def test_legacy_copy_uses_bytes(self):
        with self.doc.open("rb") as source, (self.root / "legacy").open("xb") as output:
            fd = source.fileno()
            document_writeback.copy_document(fd, output, os.fstat(fd), "changed")
        self.clone.assert_not_called()
        self.assertEqual((self.root / "legacy").read_bytes(), b"original")

    def test_disk_change_rejected_no_fallback(self):
        session = self.session()
        identifier, path = self.edit(session)
        path.write_bytes(b"pending")
        self.volume.return_value = None
        with self.assertRaises(ResourcePermissionError):
            self.edit(session)
        with self.assertRaises(ResourcePermissionError):
            session.commit_document(identifier)
        with self.assertRaisesRegex(ResourcePermissionError, "recovery incomplete"):
            session.close()
        self.assertEqual(self.doc.read_bytes(), b"original")
        self.assertEqual(path.read_bytes(), b"pending")
        self.assertFalse(list(self.recovery.iterdir()))
        self.volume.return_value = "disk"
        session.close()
        self.assertEqual(self.doc.read_bytes(), b"pending")

    def test_failed_recovery_retains_session_and_permits_retry(self):
        session = self.session()
        _, path = self.edit(session)
        path.write_bytes(b"unfinished")
        self.doc.write_bytes(b"external")
        with patch("tempfile.mkstemp", side_effect=OSError("full")), \
                self.assertRaisesRegex(ResourcePermissionError, "recovery incomplete"):
            session.close()
        self.assertEqual(path.read_bytes(), b"unfinished")
        self.assertEqual(self.doc.read_bytes(), b"external")
        with self.assertRaisesRegex(ResourcePermissionError, "recovery copy preserved"):
            session.close()
        self.assertFalse(path.exists())

    def test_replaced_session_is_not_removed(self):
        session = self.session()
        identifier, path = self.edit(session)
        parent = path.parent.parent
        moved = parent.with_name("moved")
        parent.rename(moved)
        parent.symlink_to(moved)
        with self.assertRaises(ResourcePermissionError):
            session.commit_document(identifier)
        with self.assertRaises(ResourcePermissionError):
            session.virtual_home_mounts({"Music/song.wav": f"/{identifier}/song.wav"})
        with self.assertRaisesRegex(ResourcePermissionError, "recovery incomplete"):
            session.close()
        self.assertEqual(self.doc.read_bytes(), b"original")
        parent.unlink()
        moved.rename(parent)
        session.close()

    def test_unsafe_directory_rejected_without_repair(self):
        for mode in (0o750, 0o777):
            self.sessions.chmod(mode)
            with self.assertRaises(ResourcePermissionError):
                store._directory(self.sessions, self.root.stat().st_dev, os.geteuid(), 0o700, True)
            self.assertEqual(stat.S_IMODE(self.sessions.stat().st_mode), mode)
        link = self.root / "link"
        link.symlink_to(self.home)
        with self.assertRaises(ResourcePermissionError):
            store._directory(link, self.root.stat().st_dev, os.geteuid(), 0o700, True)
        with self.assertRaises(ResourcePermissionError):
            store._check(self.recovery, self.root.stat().st_dev, os.geteuid() + 1, 0o700)
        with self.assertRaises(ResourcePermissionError):
            store._check(self.recovery, self.root.stat().st_dev + 1, os.geteuid(), 0o700)


if __name__ == "__main__":
    unittest.main()
