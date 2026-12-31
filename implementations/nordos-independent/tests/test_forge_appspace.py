"""Host-only tests, no QEMU, device privileges or real VM files required."""
import ast
import importlib.util
import json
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
USER = "c2436712-b857-4fa4-afea-94a5a8dda531"
USER_ROW = f"UUID={USER} /UserSpace btrfs {storage.USER_OPTIONS} 0 0\n".encode()
FSTAB = f"UUID={UUID} /ApplicationSpace btrfs defaults,compress=zstd:3 0 0\n".encode()


# Keep simulated boots subject to the same protected shell checks as real previews.
SHELL_READY = (
    b"PASS: NordShell private namespace and privilege restrictions verified\n"
    b"PASS: Authenticated NordShell User API connected\n"
    b"PASS: Protected NordShell executable mapped read-only\n"
    b"PASS: Protected Shell source inaccessible to desktop identity\n"
)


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

    def test_user_volume_record_and_filesystem_are_required_together(self):
        user = self.src / storage.USER_DISK
        with patch.object(storage, "volume_id", side_effect=lambda path: path.read_text()):
            self.disk.write_text(UUID)
            self.assertEqual(storage.volumes(self.src), (UUID, None))
            user.write_text(USER)
            with self.assertRaisesRegex(ValueError, "User Space"):
                storage.volumes(self.src)
            self.record.write_text(f"{storage.KEY} {UUID}\n{storage.USER_KEY} {USER}\n")
            self.assertEqual(storage.volumes(self.src), (UUID, USER))
            before = storage.identity(self.src)
            os.utime(user, ns=(1, 1))
            self.assertNotEqual(before, storage.identity(self.src))
            user.write_text(UUID)
            with self.assertRaisesRegex(ValueError, "User Space"):
                storage.volumes(self.src)
            self.record.write_text(f"{storage.KEY} {UUID}\n{storage.USER_KEY} {UUID}\n")
            with self.assertRaisesRegex(ValueError, "distinct"):
                storage.volumes(self.src)
            user.unlink()
            with self.assertRaisesRegex(ValueError, "User Space"):
                storage.volumes(self.src)

    def test_user_mount_must_be_required_and_restricted(self):
        for row in (b"", USER_ROW * 2, USER_ROW.replace(USER.encode(), UUID.encode()),
                    USER_ROW.replace(b"noexec", b"exec"), USER_ROW.replace(b"nodev", b"dev"),
                    USER_ROW.replace(b"nosuid", b"suid"), USER_ROW.replace(b"noexec", b"noexec,nofail")):
            with self.subTest(row=row), patch.object(storage, "debug", return_value=FSTAB + row), \
                    self.assertRaises(ValueError):
                storage.verify_root(self.work, USER, user=True)
        with patch.object(storage, "debug", return_value=FSTAB + USER_ROW), self.assertRaises(ValueError):
            storage.verify_root(self.work, None, user=True)

    def test_private_user_disk_and_export(self):
        disk = self.src / storage.USER_DISK
        disk.write_bytes(b"personal")
        self.record.write_text(f"{storage.KEY} {UUID}\n{storage.USER_KEY} {USER}\n")
        with patch.object(storage, "volume_id", return_value=USER), \
                patch.object(storage, "debug", return_value=FSTAB + USER_ROW), \
                patch.object(storage, "check_disk") as checked:
            self.assertEqual(storage.clone(self.src, self.work, user=True), USER)
            copy = self.work / storage.USER_DISK
            self.assertFalse(copy.samefile(disk))
            copy.write_bytes(b"edit")
            storage.export(self.work, self.new, USER, user=True)
            checked.assert_called_once_with(copy)
            self.assertEqual(disk.read_bytes(), b"personal")
            self.assertEqual((self.new / storage.USER_DISK).read_bytes(), b"edit")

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
            for count in range(3):
                if count == 1:
                    image.touch()
                if count == 2:
                    (image.parent / storage.USER_DISK).touch()
                args = subprocess.check_output(["bash", "-c", boot, "forge", self.root, "review", "yes"],
                                               cwd=self.work, text=True).splitlines()
                drives = [arg for arg in args if arg.startswith("if=virtio")]
                self.assertEqual(len(drives), 2 + count)
                self.assertIn("readonly=on,file=" + archive + ".tar", drives[1])
                if count:
                    self.assertTrue(drives[2].endswith(storage.DISK))
                if count == 2:
                    self.assertTrue(drives[3].endswith(storage.USER_DISK))
            image.unlink()
            (image.parent / storage.USER_DISK).unlink()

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

    def test_graphical_boot_requires_heimdall_request(self):
        desktop = load_desktop(self.root)
        log = self.root / "boot.log"
        graphical = (b"PASS: Protected seat authority ready\n"
                     b"PASS: Ordinary client cannot acquire dock role\n"
                     b"===== ISOLATED SESSION STARTED =====\n"
                     b"PASS: Fixed-buffer animated Dock ready\n")
        for ready in (False, True):
            serial = graphical + SHELL_READY + (b"PASS: Heimdall queued an unapproved desktop request\n" if ready else b"")
            with self.subTest(ready=ready), patch.object(subprocess, "Popen") as boot, \
                    patch.object(desktop.time, "sleep"), patch.object(Path, "read_bytes", return_value=serial):
                guest = boot.return_value.__enter__.return_value
                guest.poll.side_effect = [None, 0]
                if ready:
                    desktop.smoke(self.new, log)
                else:
                    with self.assertRaisesRegex(ValueError, "Graphical boot failed"):
                        desktop.smoke(self.new, log)
                guest.terminate.assert_called_once()

    def test_user_space_boot_requires_reflinks_and_projection(self):
        desktop = load_desktop(self.root)
        serial = (f"PASS: User Space mounted and reflink verified {USER}\n"
                  "PASS: Private User Space session, confined edit and conflict recovery verified\n"
                  "PASS: Heimdall queued an unapproved desktop request\n"
                  "PASS: Protected seat authority ready\n"
                  "PASS: Ordinary client cannot acquire dock role\n"
                  "===== ISOLATED SESSION STARTED =====\n"
                  "PASS: Fixed-buffer animated Dock ready\n").encode()
        marker = b"PASS: User Space reflinks verified for 100 GiB sparse snapshot, edit and save"
        projection = b"PASS: Confined read-only library, project save and revocation verified"
        for evidence in (b"", projection, marker, marker + projection):
            with self.subTest(evidence=evidence), patch.object(storage, "identify", return_value=USER), \
                    patch.object(subprocess, "Popen") as boot, patch.object(desktop.time, "sleep"), \
                    patch.object(Path, "read_bytes", return_value=serial + SHELL_READY + evidence):
                guest = boot.return_value.__enter__.return_value
                guest.poll.side_effect = [None, 0]
                if evidence == marker + projection:
                    desktop.smoke(self.new, self.root / "boot.log")
                else:
                    with self.assertRaisesRegex(ValueError, "Graphical boot failed"):
                        desktop.smoke(self.new, self.root / "boot.log")

    def test_lost_volume_stops_switch(self):
        desktop = load_desktop(self.root)
        desktop.CURRENT.symlink_to(self.src)
        with patch.object(desktop, "verify", return_value=(1, 1)), \
                patch.object(desktop, "switch") as switch, patch.object(subprocess, "run"), \
                patch.object(storage, "volume_id", return_value=UUID):
            with self.assertRaisesRegex(ValueError, "did not preserve"):
                desktop.deploy(rebuild=True)
            switch.assert_not_called()


class FoundationDeploymentTest(unittest.TestCase):
    """Use the actual Forge manifest and deployment code with lightweight guest stand-ins."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="fresh desktop ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.desktop = load_desktop(self.root)
        self.base = self.root / "foundation"
        self.base.mkdir()
        images = self.base / "images"
        images.mkdir()
        (images / "rootfs.ext2").write_bytes(b"fresh")
        (images / "rootfs.ext4").symlink_to("rootfs.ext2")
        (images / "nordos-appspace-kernel").write_bytes(b"matching kernel")
        (self.base / ".config").write_bytes(b"configuration")
        for compiler in ("gcc", "g++"):
            path = self.base / f"host/bin/x86_64-buildroot-linux-gnu-{compiler}"
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch(mode=0o755)
        dig = self.desktop.digest
        pins = json.loads(self.desktop.LOCK.read_text())
        config = FORGE.parent / "configuration"
        self.manifest = self.base / "foundation.json"
        self.manifest.write_text(json.dumps({
            "formatVersion": 1,
            "sourceRevisions": {"NordOS": "a" * 40, "NordThor": pins["NordThor"],
                                "NordHeimdall": pins["NordHeimdall"]},
            "sourceLockSha256": dig(self.desktop.LOCK),
            "defconfigSha256": dig(config / "runtime.defconfig"),
            "kernelConfigSha256": dig(config / "kernel.config"),
            "configurationSha256": dig(self.base / ".config"),
            "kernelSha256": dig(images / "nordos-appspace-kernel"),
            "rootfsSha256": dig(images / "rootfs.ext4"),
        }))
        self.volume = UUID
        self.user_volume = None
        self.kernel = b"matching kernel"
        self.calls = []
        self.enterContext(patch.object(storage, "volume_id", side_effect=lambda disk: disk.read_text()))
        self.enterContext(patch.object(subprocess, "run", side_effect=self.run_command))
        self.smoke = self.enterContext(patch.object(self.desktop, "smoke"))

    def run_command(self, command, **kwargs):
        # The fixture's synthetic revision has the recorded lock and unchanged build inputs.
        if command[:3] == ["git", "-C", str(self.desktop.OS)]:
            if command[3] == "show":
                self.assertEqual(command[4], "a" * 40 + ":" + self.desktop.LOCK.relative_to(self.desktop.OS).as_posix())
                return subprocess.CompletedProcess(command, 0, stdout=self.desktop.LOCK.read_bytes())
            self.assertEqual(command[3:7], ["diff", "--quiet", "a" * 40, "--"])
            return subprocess.CompletedProcess(command, 0)
        if command[0] == "qemu-img":
            return
        env = kwargs["env"]
        self.calls.append((command, env.copy()))
        if command[1] == "test":
            return
        self.assertEqual(command, [self.desktop.SCRIPTS / "stage-desktop", "--create-vm"])
        vm = Path(env["NORD_DESKTOP_DIR"])
        vm.mkdir()
        (vm / "kernel").write_bytes(self.kernel)
        (vm / "nordos.qcow2").write_bytes(b"staged")
        (vm / storage.DISK).write_text(self.volume)
        (vm / "build-info.txt").write_text(f"{storage.KEY} {self.volume}\n")

        if self.user_volume:
            (vm / storage.USER_DISK).write_text(self.user_volume)
            with (vm / "build-info.txt").open("a") as record:
                print(storage.USER_KEY, self.user_volume, file=record)

    def test_user_migration_refresh_and_rollback(self):
        desktop = self.desktop
        desktop.deploy(foundation=self.base)
        first = desktop.CURRENT.resolve()
        with self.assertRaisesRegex(ValueError, "new Btrfs User Space"):
            desktop.deploy(user_space=True)
        self.assertEqual(first, desktop.CURRENT.resolve())
        self.user_volume = USER
        with patch.object(desktop, "desktop_changes", return_value=[]):
            desktop.deploy(user_space=True)
        second = desktop.CURRENT.resolve()
        self.assertEqual(self.calls[-1][1]["NORD_MIGRATE_USERSPACE"], "migrate")
        self.assertEqual(storage.volumes(second), (UUID, USER))
        desktop.rollback()
        self.assertEqual(desktop.CURRENT.resolve(), first)
        desktop.rollback()
        self.assertEqual(desktop.CURRENT.resolve(), second)
        for bad in (None, "a697a719-44bc-4a1b-bde5-c6b7910f8a4f"):
            self.user_volume = bad
            with self.assertRaisesRegex(ValueError, "preserve User Space"):
                desktop.deploy(rebuild=True)
            self.assertEqual(desktop.CURRENT.resolve(), second)
            self.assertEqual(desktop.PREVIOUS.resolve(), first)
        self.user_volume = USER
        desktop.deploy(rebuild=True)
        self.assertEqual(self.calls[-1][1]["NORD_MIGRATE_USERSPACE"], "keep")
        self.assertEqual(storage.volumes(desktop.CURRENT), (UUID, USER))
        (second / storage.USER_DISK).unlink()
        with self.assertRaisesRegex(ValueError, "User Space"):
            desktop.rollback()
        self.assertNotEqual(desktop.CURRENT.resolve(), second)

    def test_bootstrap_refresh_and_rollback(self):
        desktop = self.desktop
        with patch.dict(os.environ, NORD_SESSION_UPDATE="/unrelated", NORD_VM_IMAGE="/unrelated",
                        NORD_RUNTIME_ROOT="/wrong"):
            desktop.deploy(foundation=self.base)
        first = desktop.CURRENT.resolve(strict=True)
        self.smoke.assert_called_once()
        self.assertFalse(desktop.PREVIOUS.is_symlink())
        record = desktop.read_record(first / "build-info.txt")
        self.assertEqual(record["FoundationManifest"], desktop.digest(self.manifest))
        self.assertEqual(record["FoundationRoot"], str(self.base))
        self.assertEqual(len(self.calls), 2)
        for _, env in self.calls:
            self.assertNotIn("NORD_VM_IMAGE", env)
            self.assertNotIn("NORD_SESSION_UPDATE", env)
            self.assertEqual(env["NORD_RUNTIME_ROOT"], str(self.base))
            self.assertEqual(env["NORD_MIGRATE_APPSPACE"], "foundation")
            self.assertEqual(Path(env["NORD_FORGE_ROOT"]), desktop.desktop_paths(record)[1])
            self.assertNotEqual(Path(env["NORD_FORGE_ROOT"]), desktop.BUILD)
        desktop.deploy(rebuild=True)
        self.assertEqual(self.calls[-1][1]["NORD_VM_IMAGE"], str(first / "nordos.qcow2"))
        self.assertEqual(self.calls[-1][1]["NORD_MIGRATE_APPSPACE"], "refresh-foundation")
        self.assertEqual(desktop.read_record(desktop.CURRENT / "build-info.txt"), record)
        self.assertEqual(desktop.PREVIOUS.resolve(), first)
        self.volume = "d98541f5-b96b-41e8-bb6a-75c6ab65e277"
        desktop.deploy(foundation=self.base)
        self.assertNotIn("NORD_VM_IMAGE", self.calls[-1][1])
        self.assertEqual(storage.identify(desktop.CURRENT), self.volume)
        desktop.rollback()
        self.assertEqual(storage.identify(desktop.CURRENT), UUID)
        self.assertEqual((self.base / "images/rootfs.ext4").read_bytes(), b"fresh")

    def test_reject_damaged_inputs_before_build(self):
        for name in ("images/rootfs.ext4", "images/nordos-appspace-kernel", ".config", "foundation.json"):
            with self.subTest(name=name):
                path = self.base / name
                contents = path.read_bytes()
                path.write_bytes(b"{}")
                with self.assertRaises(ValueError):
                    self.desktop.deploy(foundation=self.base)
                path.write_bytes(contents)
        (self.base / "host/bin/x86_64-buildroot-linux-gnu-g++").unlink()
        with self.assertRaisesRegex(ValueError, "compiler"):
            self.desktop.deploy(foundation=self.base)
        self.assertFalse(self.calls)
        self.assertFalse(self.desktop.CURRENT.is_symlink())

    def test_no_promotion_on_mixed_kernel_cloned_uuid_or_boot_failure(self):
        desktop = self.desktop
        desktop.deploy(foundation=self.base)
        first = desktop.CURRENT.resolve()
        desktop.deploy(rebuild=True)
        second = desktop.CURRENT.resolve()
        with self.assertRaisesRegex(ValueError, "new Btrfs"):
            desktop.deploy(foundation=self.base)
        self.kernel = b"unrelated kernel"
        with self.assertRaisesRegex(ValueError, "kernel"):
            desktop.deploy(rebuild=True)
        self.kernel = b"matching kernel"
        self.smoke.side_effect = ValueError("Dock unavailable")
        with self.assertRaisesRegex(ValueError, "Dock"):
            desktop.deploy(rebuild=True)
        self.assertEqual(desktop.CURRENT.resolve(), second)
        self.assertEqual(desktop.PREVIOUS.resolve(), first)
        self.assertEqual(len(list(self.root.glob("desktop-*"))), 2)

    def test_refresh_cannot_silently_change_foundations(self):
        self.desktop.deploy(foundation=self.base)
        self.manifest.write_text(self.manifest.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "manifest changed"):
            self.desktop.deploy(rebuild=True)
        self.assertEqual(len(self.calls), 2)

    def test_fresh_migration_does_not_scan_for_an_existing_companion(self):
        with patch.object(storage, "clone") as clone, patch.object(storage, "verify_root") as verify, \
                patch.object(storage, "install_migration", return_value=UUID) as install, \
                patch("builtins.print") as output:
            storage.main("prepare", str(self.base / "images/rootfs.ext4"), "foundation")
            verify.assert_called_once_with(Path.cwd(), None)
            install.assert_called_once_with(Path.cwd())
            clone.assert_not_called()
            output.assert_called_once_with("new", UUID)


if __name__ == "__main__":
    unittest.main()
