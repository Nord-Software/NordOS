"""Host regression tests for the two-boot dependency check. No QEMU required."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

FORGE = Path(__file__).resolve().parents[1] / "forge"
sys.path.insert(0, str(FORGE))
import dependencies as test_driver
import dependency_guest as guest


class PrivateBootTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        src = root / "seed"
        src.mkdir()
        (root / "current").symlink_to("seed")
        self.disk = src / "application-space.raw"
        self.disk.write_bytes(b"original")
        self.vm = SimpleNamespace(runtime_root=lambda: Path(root) / 'runtime', CURRENT=root / "current", ROOT=root, BASE=root,
                                  PROJECTS=root, SCRIPTS=root)
        compiler = root / "runtime/host/bin/x86_64-buildroot-linux-gnu-gcc"
        compiler.parent.mkdir(parents=True)
        compiler.touch(mode=0o700)
        self.phases = []
        self.fail = None

        def inputs(projects, cc, work):
            files = [work / name for name in ("public.pem", "probe-editor.npkg", "runtime.zip")]
            for path in files:
                path.write_bytes(b"test")
            return {"key": "a" * 64}, files

        def boot(scripts, work, phase, plan, files):
            self.phases.append(phase)
            self.assertEqual(plan["volume"], "test-volume")
            self.assertFalse((work / "transfer.tar").exists())
            self.assertFalse((work / self.disk.name).samefile(self.disk))
            names = {path.name for path in files}
            if phase == "deps-install":
                self.assertIn("probe-editor.npkg", names)
                self.run_id = plan["run"]
            else:
                self.assertEqual(self.run_id, plan["run"])
                self.assertEqual(names, {"managed_guest.py", "appspace_guest.py"})
                self.assertFalse(any(work.glob("*.npkg")))
                self.assertFalse((work / "runtime.zip").exists())
                self.assertFalse((work / "public.pem").exists())
            (work / "transfer.tar").write_bytes(b"transfer")
            if phase == self.fail:
                raise ValueError("guest did not confirm")

        def stub(module, name, **kwargs):
            return stack.enter_context(patch.object(module, name, **kwargs))

        self.identify = stub(test_driver.appspace, "identify", return_value="test-volume")
        stub(test_driver.appspace, "volume_id", return_value="test-volume")
        stub(test_driver.appspace, "verify_root")
        self.check = stub(test_driver.appspace, "check_disk")
        self.original = stub(test_driver.managed, "original", return_value=("before",))
        self.copy = stub(test_driver.managed, "copy_disk",
                         side_effect=lambda work, old: (work / self.disk.name).write_bytes(b"copy"))
        self.promote = stub(test_driver.managed, "promote")
        stub(test_driver.managed, "stage_service")
        stub(test_driver.managed, "boot", side_effect=boot)
        stub(test_driver, "build_inputs", side_effect=inputs)
        stub(os, "geteuid", return_value=1000)

    def tearDown(self):
        self.assertEqual(self.disk.read_bytes(), b"original")
        self.assertEqual(list(self.vm.ROOT.glob("deps-test-*")), [])
        self.promote.assert_not_called()

    def test_reboot_has_no_installation_media(self):
        test_driver.run(self.vm)
        self.assertEqual(self.phases, list(guest.PHASES))
        self.check.assert_called_once()

    def test_incomplete_first_boot_aborts(self):
        self.fail = "deps-install"
        with self.assertRaisesRegex(ValueError, "did not confirm"):
            test_driver.run(self.vm)
        self.assertEqual(self.phases, ["deps-install"])
        self.check.assert_not_called()

    def test_incomplete_second_boot_aborts(self):
        self.fail = "deps-reboot"
        with self.assertRaisesRegex(ValueError, "did not confirm"):
            test_driver.run(self.vm)
        self.check.assert_not_called()

    def test_rejects_non_btrfs_source(self):
        self.identify.return_value = None
        with self.assertRaisesRegex(ValueError, "paired Btrfs"):
            test_driver.run(self.vm)
        self.copy.assert_not_called()

    def test_changed_source_invalidates_result(self):
        self.original.side_effect = [("before",), ("after",)]
        with self.assertRaisesRegex(ValueError, "changed during test"):
            test_driver.run(self.vm)

    def test_linked_volume_is_never_booted(self):
        self.copy.side_effect = lambda work, old: os.link(self.disk, work / self.disk.name)
        with self.assertRaisesRegex(ValueError, "private copy"):
            test_driver.run(self.vm)
        self.assertEqual(self.phases, [])


class GuestChecks(unittest.TestCase):
    def test_fiemap_only_accepts_real_shared_locations(self):
        def ioctl(fd, request, buf, mutate):
            self.assertEqual(request, 0xC020660B)
            self.assertTrue(mutate)
            guest.struct.pack_into("=I", buf, 20, 5)
            for i, flags in enumerate((0, 0x2002, 0x2200, 0x2800, 0x2001)):
                guest.struct.pack_into("=QQQQQIIII", buf, 32 + i * 56,
                                       i * 4096, 8192, 4096, 0, 0, flags, 0, 0, 0)
        with patch.object(guest.fcntl, "ioctl", side_effect=ioctl):
            self.assertEqual(guest.shared_extents(Path(__file__)), {(16384, 8192)})

    def test_equal_bytes_without_shared_extent_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / tag for tag in ("library", "editor", "viewer")]
            for path in paths:
                path.write_bytes(b"same")
            with patch.object(guest, "shared_extents", side_effect=[{(0, 9)}, {(0, 9)}, {(0, 8)}]):
                with self.assertRaisesRegex(ValueError, "common shared extent"):
                    guest.check_sharing(paths)
            with self.assertRaisesRegex(ValueError, "independent files"):
                guest.check_sharing([paths[0], paths[1], paths[1]])

    def test_redirected_home_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "home"
            path.mkdir(mode=0o700)
            guest.private(path, os.geteuid(), os.getegid(), False)
            link = Path(tmp) / "redirect"
            link.symlink_to(path)
            with self.assertRaisesRegex(ValueError, "Unsafe"):
                guest.private(link, os.geteuid(), os.getegid(), False)


class ProtectedGuestTests(unittest.TestCase):
    def test_approval_sequence_is_bound_to_exact_artifacts(self):
        import protected_guest as protected
        from unittest.mock import patch
        import types
        # The pure protocol test does not need the rest of the guest runtime.
        stub = types.ModuleType("nord_thor.approval")
        stub.decision_response = lambda challenge, approved: approved
        plan = {"artifacts": {"lib1": "a" * 64, protected.VIEWER: "b" * 64}, "key": "c" * 64}
        with patch.dict(sys.modules, {"nord_thor.approval": stub}):
            provider, stages = protected.fixture_provider(plan, protected.VIEWER)
        first = dict(package=guest.LIB, publisher=guest.PUBLISHER, action="install", artifactSha256="a" * 64)
        second = dict(package=protected.VIEWER, publisher=guest.PUBLISHER, action="install",
                      artifactSha256="b" * 64)
        review = dict(plan={"packages": [first, second]}, receiptSha256="d" * 64,
                      publisherPolicyVerified=True, transactionRevalidated=True)
        install = {"operation": "install", "review": review}
        self.assertFalse(provider(install))
        first.update(action="reuse")
        self.assertTrue(provider(install))
        self.assertFalse(provider(install))
        pin = dict(first, publisherKeySha256=plan["key"], version="1")
        env = dict(libraries=[pin], receiptSha256="e" * 64)
        publish = dict(operation="publish", review=dict(
            application=protected.VIEWER, artifactSha256="b" * 64, version="1",
            publisher=guest.PUBLISHER, dependencyEnvironment=env))
        self.assertFalse(provider(publish))
        env["receiptSha256"] = review["receiptSha256"]
        self.assertTrue(provider(publish))
        self.assertFalse(stages)
        self.assertFalse(provider(publish))

    def test_removal_requires_retention_and_verified_publication(self):
        import protected_guest as protected
        import types
        stub = types.ModuleType("nord_thor.approval")
        stub.decision_response = lambda challenge, approved: approved
        plan = {"artifacts": {"lib1": "a" * 64, protected.EDITOR: "b" * 64}, "key": "c" * 64}
        with patch.dict(sys.modules, {"nord_thor.approval": stub}):
            provider, stages = protected.fixture_provider(plan, protected.EDITOR, remove_digest="f" * 64)
        review = dict(application=protected.EDITOR, artifactSha256="b" * 64, publisher=guest.PUBLISHER,
                      version="1", publisherKeySha256=plan["key"], preserveUserData=False,
                      approvedPublicationSha256="e" * 64)
        challenge = {"operation": "remove", "review": review}
        self.assertFalse(provider(challenge))
        review["preserveUserData"] = True
        self.assertFalse(provider(challenge))
        review["approvedPublicationSha256"] = "f" * 64
        self.assertTrue(provider(challenge))
        self.assertFalse(stages)
