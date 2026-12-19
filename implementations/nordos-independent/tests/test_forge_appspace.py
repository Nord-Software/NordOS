"""Host-only tests, no QEMU, device privileges or real VM files required."""
import ast
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

FORGE = Path(__file__).resolve().parents[1] / "forge"
sys.path.insert(0, str(FORGE))
import appspace as storage
import appspace_guest as guest

UUID = "de9052ec-d659-4618-822f-2e0243c54321"
FSTAB = f"UUID={UUID} /ApplicationSpace btrfs defaults,compress=zstd:3 0 0\n".encode()


def load_desktop(root):
    spec = importlib.util.spec_from_file_location("test_appspace_desktop", FORGE / "desktop.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, NORD_BUILD_ROOT=str(root), NORD_FORGE_ROOT=str(root), NORD_VM_ROOT=str(root)):
        spec.loader.exec_module(module)
    return module


class ApplicationSpaceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src, self.work, self.new = (self.root / name for name in ("src", "work", "out"))
        for folder in (self.src, self.work, self.new):
            folder.mkdir()
        self.disk = self.src / storage.DISK
        self.record = self.src / "build-info.txt"
        self.record.write_text(f"{storage.KEY} {UUID}\n")
        self.disk.write_bytes(b"original")

    def test_distinguish_legacy_and_missing(self):
        self.disk.unlink()
        with self.assertRaises(ValueError):
            storage.identify(self.src)
        self.record.unlink()
        self.assertIsNone(storage.identify(self.src))
        self.disk.touch()
        with self.assertRaises(ValueError):
            storage.identify(self.src)

    def test_uuid_and_type(self):
        for output in ("TYPE=ext4\nUUID=" + UUID, "TYPE=btrfs\nUUID=" + UUID[:-1] + "0"):
            with patch.object(subprocess, "check_output", return_value=output), self.assertRaises(ValueError):
                storage.identify(self.src)

    def test_no_linked_disks(self):
        os.link(self.disk, self.work / storage.DISK)
        with self.assertRaises(ValueError):
            storage.identify(self.src)
        self.disk.unlink()
        self.disk.symlink_to(self.work / storage.DISK)
        with self.assertRaises(ValueError):
            storage.identify(self.src)

    def test_pair_and_copy(self):
        with patch.object(storage, "volume_id", return_value=UUID), \
                patch.object(storage, "debug", return_value=FSTAB), patch.object(storage, "check_disk"):
            value = storage.clone(self.src, self.work)
            dst = self.work / storage.DISK
            self.assertFalse(dst.samefile(self.disk))
            dst.write_bytes(b"installed")
            storage.export(self.work, self.new, value)
            self.assertEqual(self.disk.read_bytes(), b"original")
            self.assertEqual((self.new / storage.DISK).read_bytes(), b"installed")

    def test_reject_wrong_or_optional_mount(self):
        for data, value in ((FSTAB, None), (FSTAB + FSTAB, UUID), (b"", UUID),
                            (FSTAB.replace(b"defaults", b"nofail"), UUID),
                            (FSTAB.replace(UUID.encode(), b"unexpected"), UUID)):
            with patch.object(storage, "debug", return_value=data), self.assertRaises(ValueError):
                storage.verify_root(self.work, value)

    def test_failed_volume_check_prevents_export(self):
        with patch.object(storage, "volume_id", return_value=UUID), \
                patch.object(storage, "debug", return_value=FSTAB), \
                patch.object(storage, "check_disk", side_effect=ValueError("damaged")):
            with self.assertRaisesRegex(ValueError, "damaged"):
                storage.export(self.src, self.new, UUID)
        self.assertFalse((self.new / storage.DISK).exists())

    def test_trust_extraction(self):
        for name in (storage.READER, storage.POLICY):
            relative = Path(name).relative_to("/ApplicationSpace")

            def restore(argv, **kwargs):
                self.assertEqual(argv[:3], ["btrfs", "restore", "--path-regex"])
                for path in [relative, *relative.parents]:
                    self.assertRegex(str(Path("/") / path), argv[3])
                self.assertIsNone(re.fullmatch(argv[3], "/NordOS/other"))
                dest = Path(argv[-1]) / relative
                dest.parent.mkdir(parents=True)
                dest.write_bytes(b"test")

            with patch.object(subprocess, "run", side_effect=restore):
                self.assertEqual(storage.read_trust(self.src, name), b"test")
        with self.assertRaises(ValueError):
            storage.read_trust(self.src, "/ApplicationSpace/../../etc/shadow")

    def test_metadata_and_hardlinks(self):
        a = self.src / "a"
        a.write_bytes(b"content")
        a.chmod(0o751)
        os.link(a, self.src / "b")
        (self.src / "c").symlink_to("a")
        (self.src / "sub").mkdir()
        os.setxattr(a, "user.nord-test", b"x")
        guest.copy_tree(self.src, self.work)
        self.assertEqual(guest.inventory(self.src), guest.inventory(self.work))
        self.assertTrue((self.work / "a").samefile(self.work / "b"))
        (self.work / "a").write_bytes(b"change")
        self.assertNotEqual(guest.inventory(self.src), guest.inventory(self.work))

    def test_no_silent_reflink_fallback(self):
        # An ordinary byte copy must never satisfy the filesystem probe.
        with patch("builtins.print"), patch.object(guest.fcntl, "ioctl", side_effect=OSError("clone failed")), \
                patch.object(guest.os, "setxattr") as setter, \
                patch.object(guest.os, "getxattr", side_effect=lambda *args: setter.call_args.args[2]), \
                self.assertRaisesRegex(OSError, "clone failed"):
            guest.probe(self.work)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_boot_order_all_transfer_paths(self):
        (self.root / "desktop-qemu").write_text('cmdline=root\ndisplay=(-display gtk)\nqemu=(printf "%s\\n")\n')
        (self.work / "vm").mkdir()
        for name, archive in (("software", "software"), ("managed", "transfer"), ("lifecycle", "test")):
            tree = ast.parse((FORGE / (name + ".py")).read_text())
            boot = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                        and n.targets[0].id == "BOOT")
            image = (self.work if name == "managed" else self.work / "vm") / storage.DISK
            for paired in (False, True):
                if paired:
                    image.touch()
                args = subprocess.check_output(["bash", "-c", boot, "forge", self.root, "review", "yes"],
                                               cwd=self.work, text=True).splitlines()
                drives = [arg for arg in args if arg.startswith("if=virtio")]
                self.assertEqual(len(drives), 2 + int(paired))
                self.assertIn("readonly=on,file=" + archive + ".tar", drives[1])
                if paired:
                    self.assertTrue(drives[2].endswith(storage.DISK))
            image.unlink()

    def test_rollback_preserves_pair(self):
        desktop = load_desktop(self.root)
        for folder in (self.src, self.new):
            (folder / "kernel").write_bytes(b"kernel")
            (folder / "nordos.qcow2").write_bytes(b"qcow")
        (self.new / "build-info.txt").write_bytes(b"legacy\n")
        desktop.CURRENT.symlink_to(self.src)
        desktop.PREVIOUS.symlink_to(self.new)
        with patch.object(subprocess, "run"), patch.object(storage, "volume_id", return_value=UUID):
            desktop.rollback()
            self.assertEqual(desktop.CURRENT.resolve(), self.new)
            self.disk.unlink()
            with self.assertRaises(ValueError):
                desktop.rollback()
            self.assertEqual(desktop.CURRENT.resolve(), self.new)
            self.assertEqual(desktop.PREVIOUS.resolve(), self.src)

    def test_lost_volume_stops_switch(self):
        desktop = load_desktop(self.root)
        desktop.CURRENT.symlink_to(self.src)
        with patch.object(desktop, "verify", return_value=(1, 1)), \
                patch.object(desktop, "switch") as switch, patch.object(subprocess, "run"), \
                patch.object(storage, "volume_id", return_value=UUID):
            with self.assertRaisesRegex(ValueError, "did not preserve"):
                desktop.deploy(rebuild=True)
            switch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
