"""Signed, offline Forge transport. All stores are private to the test account."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PROJECTS = HERE.parents[3]
sys.path[:0] = [str(HERE.parent / "forge"), str(PROJECTS / "NordThor")]
import dependencies
import dependency_pam as pam
import dependency_pam_guest as fixture
import managed
import managed_dependencies as delivery
import managed_guest
from nord_thor.authentication import verify_package
from nord_thor.inventory import PackageInventory
from nord_thor.preparation import extract_verified_payload
from nord_thor.trust import parse_policy


class DeliveryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name)
        signed, _ = dependencies.build_inputs(PROJECTS, shutil.which("gcc") or "cc", cls.work)
        cls.key = signed["key"]
        cls.hashes = signed["artifacts"]
        cls.grants = fixture.fixture_policy(b'{"formatVersion":2,"publishers":{}}', signed)
        cls.policy = parse_policy(cls.grants)
        cls.thor = cls.work / "thor"
        cls.thor.write_text("#!/usr/bin/python3 -IB\nimport sys\nsys.path.insert(0, " +
                            repr(str(PROJECTS / "NordThor")) +
                            ")\nfrom nord_thor.cli import main\nraise SystemExit(main())\n")
        cls.thor.chmod(0o700)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = self.root / "store"
        self.store.mkdir(mode=0o700)
        self.inventory = PackageInventory(self.store / "inventory.sqlite3")
        self.inventory.initialize()
        self.pair = (self.work / "lib1.npkg", self.hashes["lib1"])

    def inputs(self, app, libraries):
        folder = Path(tempfile.mkdtemp(dir=self.root))
        dest = folder / "incoming"
        dest.mkdir()
        name = app + "-1-x86_64.npkg"
        for suffix in ("", ".sig"):
            shutil.copyfile(self.work / (app + ".npkg" + suffix), dest / (name + suffix))
        shutil.copyfile(self.work / "public.pem", dest / "publisher.pem")
        args = SimpleNamespace(command="install", admin=None, check_only=True,
                               publisher=fixture.PUBLISHER, sha256=self.hashes[app],
                               publisher_key_sha256=self.key, artifacts=dest, library=libraries)
        phase, plan, files = managed.payload(folder, self.thor, args)
        self.assertEqual(phase, "check")
        self.assertEqual(len(files), len({p.name for p in files}))
        self.assertIn("managed_dependencies.py", [p.name for p in files])
        snapshot = folder / "transfer"
        signed = verify_package(snapshot / "package.npkg", snapshot / "package.npkg.sig",
                                snapshot / "publisher.pem", fixture.PUBLISHER, "x86_64")
        return snapshot, plan, signed

    def resolve(self, data, policy=None):
        snapshot, plan, signed = data
        return delivery.resolve(snapshot, self.store, plan, signed, policy or self.policy, self.inventory)

    def retain(self):
        obj = self.store / "objects" / self.hashes["lib1"]
        obj.parent.mkdir(mode=0o700)
        obj.mkdir(mode=0o700)
        for original, dest in (("lib1.npkg", "package.npkg"), ("lib1.npkg.sig", "package.npkg.sig"),
                               ("public.pem", "publisher.pem")):
            shutil.copyfile(self.work / original, obj / dest)
        record = verify_package(obj / "package.npkg", obj / "package.npkg.sig",
                                obj / "publisher.pem", fixture.PUBLISHER, "x86_64")
        extract_verified_payload(obj / "package.npkg", obj / "payload")
        self.inventory.record_committed(record["manifest"], record["artifactSha256"],
                                        publisher_key_sha256=record["publisherKeySha256"])
        return obj

    def test_cli_and_fresh_delivery(self):
        result = subprocess.check_output(["bash", managed.HERE / "forge", "install", "--help"], text=True)
        self.assertIn("--library ARCHIVE SHA256", result)
        data = self.inputs(fixture.APP, [self.pair])
        missing = self.resolve(data)
        self.assertEqual(len(missing), 1)
        inbox = self.store / "Inbox"
        inbox.mkdir(mode=0o700)
        with delivery.inbox(inbox, missing):
            item = inbox / "Libraries/probe-library/1/x86_64.npkg"
            self.assertEqual(item.read_bytes(), self.pair[0].read_bytes())
            self.assertEqual(item.stat().st_nlink, 1)
        self.assertEqual(list(inbox.iterdir()), [])
        self.assertEqual(self.inventory.installed(), [])

    def test_reuse_without_library_media_and_tamper_detection(self):
        obj = self.retain()
        data = self.inputs(fixture.VIEWER, [])
        self.assertEqual(data[1]["libraries"], [])
        self.assertEqual([p.name for p in data[0].glob("*.npkg")], ["package.npkg"])
        before = self.inventory.installed()
        self.assertEqual(self.resolve(data), [])
        self.assertEqual(self.resolve(self.inputs(fixture.VIEWER, [self.pair])), [])
        self.assertEqual(before, self.inventory.installed())
        lib = next((obj / "payload/lib").iterdir())
        lib.chmod(0o600)
        lib.write_bytes(b"damaged")
        lib.chmod(0o444)
        with self.assertRaises(ValueError):
            self.resolve(data)

    def test_missing_or_unreferenced_library(self):
        with self.assertRaisesRegex(ValueError, "Missing dependency"):
            self.resolve(self.inputs(fixture.APP, []))
        extra = (self.work / "lib2.npkg", self.hashes["lib2"])
        with self.assertRaisesRegex(ValueError, "outside the signed"):
            self.resolve(self.inputs(fixture.APP, [self.pair, extra]))

    def test_rejects_invalid_library_inputs_before_boot(self):
        link = self.root / "linked.npkg"
        link.symlink_to(self.pair[0])
        for bad in ([(link, self.pair[1])], [(self.pair[0], "0"*64)], [self.pair, self.pair],
                    [(self.work / "probe-viewer.npkg", self.hashes[fixture.VIEWER])]):
            with self.subTest(bad=bad), self.assertRaises((OSError, ValueError)):
                self.inputs(fixture.APP, bad)
        with self.assertRaises(ValueError):
            delivery.validate_pins([f"{i:064x}" for i in range(64)])

    def test_signature_and_scoped_grant_checked_again_in_guest(self):
        data = self.inputs(fixture.APP, [self.pair])
        grant = json.loads(self.grants)
        grant["publishers"][fixture.PUBLISHER]["grants"].pop()
        with self.assertRaises(ValueError):
            self.resolve(data, parse_policy(json.dumps(grant).encode()))
        (data[0] / "lib1.npkg.sig").write_bytes(bytes(64))
        with self.assertRaises(ValueError):
            self.resolve(data)

    def test_no_inbox_overwrite_or_traversal(self):
        missing = self.resolve(self.inputs(fixture.APP, [self.pair]))
        inbox = self.store / "Inbox"
        inbox.mkdir(mode=0o700)
        folder = inbox
        for component in ("Libraries", "probe-library", "1"):
            folder = folder / component
            folder.mkdir(mode=0o700)
        old = folder / "x86_64.npkg.sig"
        old.write_bytes(b"unchanged")
        with self.assertRaises(ValueError), delivery.inbox(inbox, missing):
            self.fail("accepted an occupied path")
        self.assertEqual(old.read_bytes(), b"unchanged")
        self.assertFalse((folder / "x86_64.npkg").exists())
        record, archive, sig = missing[0]
        record["manifest"]["version"] = ".."
        with self.assertRaises(ValueError), delivery.inbox(inbox, [(record, archive, sig)]):
            self.fail("accepted traversal")

    def test_check_only_uses_real_guest_resolver_without_approval_or_writes(self):
        obj = self.retain()
        snapshot, plan, _ = self.inputs(fixture.VIEWER, [])
        for name in ("Inbox", "Staging"):
            (self.store / name).mkdir(mode=0o700)
        before = self.inventory.installed()
        with patch.multiple(managed_guest, SOURCE=snapshot, STORE=self.store, BASE=self.root), \
                patch("appspace_guest.mounted") as mounted, \
                patch("nord_thor.trust.load_system_policy", return_value=self.policy), \
                patch.object(managed_guest, "requester", return_value=object()), \
                patch.object(managed_guest, "discover", return_value=[]), \
                patch.object(managed_guest, "as_requester", return_value=[]), \
                patch.object(managed_guest, "review") as review:
            managed_guest.application(dict(plan, phase="check", volume="trial"))
            mounted.assert_called_once_with(self.root.parent, "vdc", "trial")
            review.assert_not_called()
        self.assertTrue(obj.is_dir())
        self.assertEqual(self.inventory.installed(), before)
        self.assertEqual(list((self.store / "Inbox").iterdir()), [])
