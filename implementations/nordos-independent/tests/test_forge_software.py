"""Exercise the disposable Nord Software path without a desktop or credentials."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forge"))
import lifecycle_guest
import software
import software_guest as guest

DIGEST = "1" * 64
KEY = "2" * 64
OLD = "3" * 64
NAME = "nord-software-0.7.1+native.abcdef-x86_64.npkg"


def report():
    return {
        "manifest": {
            "formatVersion": 1, "package": "nord-software", "version": "0.7.1+native.abcdef",
            "publisher": "nord-software", "type": "application", "architecture": "x86_64",
            "environment": "nordos", "dependencies": {}, "applications": ["nord-software"],
        },
        "artifactSha256": DIGEST, "publisherKeySha256": KEY, "integrityVerified": True,
        "authenticated": True, "installationAuthorized": False, "signatureAlgorithm": "Ed25519",
    }


class SoftwareTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inbox = self.root / "Inbox"
        self.inbox.mkdir(mode=0o700)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        self.args = SimpleNamespace(artifacts=self.artifacts, sha256=DIGEST,
                                    publisher_key_sha256=KEY, replace_sha256=OLD,
                                    image=None, check_only=False)
        for file in (NAME, NAME + ".sig", "publisher.pem", "publisher-private.pem", "verification.json"):
            (self.artifacts / file).write_bytes(b"fixture")

    def test_reject_wrong_input(self):
        self.assertEqual(guest.validate(report(), DIGEST, KEY), NAME)
        for field, value in (("authenticated", False), ("integrityVerified", False),
                             ("installationAuthorized", True), ("artifactSha256", OLD),
                             ("publisherKeySha256", OLD), ("signatureAlgorithm", "other")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                guest.validate({**report(), field: value}, DIGEST, KEY)
        for field, value in (("applications", ["nord-write"]), ("dependencies", {"lib": "1"}),
                             ("version", "../other"), ("publisher", "other")):
            data = report()
            data["manifest"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                guest.validate(data, DIGEST, KEY)

    def test_transfer_is_allowlisted_and_reverified(self):
        with patch.object(subprocess, "check_output", side_effect=[b"fixture", json.dumps(report())]) as cmd:
            software.transfer(self.root, self.root / "thor", self.args)
        self.assertEqual(cmd.call_args.args[0][1], "verify")
        with tarfile.open(self.root / "software.tar") as archive:
            self.assertEqual(set(archive.getnames()), {
                "package.npkg", "package.npkg.sig", "publisher.pem", "expected.json",
                "software_guest.py", "lifecycle_guest.py",
            })
            self.assertTrue(all(f.isfile() and f.uid == f.gid == 0 for f in archive))
            self.assertEqual(json.load(archive.extractfile("expected.json"))["artifact"], DIGEST)

    def test_original_publisher_and_unrelated_inbox_files_restored(self):
        for file in ("package.npkg", "package.npkg.sig", "publisher.pem"):
            (self.root / file).write_bytes(b"new")
        key = self.inbox / "publisher.pem"
        key.write_bytes(b"old")
        other = self.inbox / "nord-write.npkg"
        other.write_bytes(b"other")
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            with guest.inbox_files(self.inbox, self.root, NAME):
                self.assertEqual(key.read_bytes(), b"new")
                self.assertEqual((self.inbox / NAME).stat().st_mode & 0o777, 0o600)
                raise RuntimeError("cancelled")
        self.assertEqual(key.read_bytes(), b"old")
        self.assertEqual(other.read_bytes(), b"other")
        self.assertEqual(set(self.inbox.iterdir()), {key, other})
        (self.inbox / (NAME + ".sig")).write_bytes(b"keep")
        with self.assertRaises(ValueError), guest.inbox_files(self.inbox, self.root, NAME):
            self.fail("Unexpected overwrite")
        self.assertFalse((self.inbox / NAME).exists())
        self.assertEqual((self.inbox / (NAME + ".sig")).read_bytes(), b"keep")

    def test_wrong_old_digest_never_starts_removal(self):
        inventory = SimpleNamespace(installed=lambda name: [{"artifactSha256": OLD}])
        for expected in (DIGEST, None):
            with patch.object(subprocess, "check_output") as command:
                with self.assertRaises(ValueError):
                    guest.remove(inventory, expected, KEY)
                command.assert_not_called()

    def test_graphical_review_never_removes_a_package(self):
        inventory = SimpleNamespace(installed=lambda name: [{"artifactSha256": OLD}])
        with patch.object(subprocess, "check_output") as command, patch.object(guest, "inbox_files") as inbox:
            with self.assertRaisesRegex(ValueError, "still present"):
                guest.review(inventory, self.root, NAME)
            command.assert_not_called()
            inbox.assert_not_called()

    def test_remove_requires_active_rescue(self):
        inventory = SimpleNamespace(installed=lambda name: [{"artifactSha256": OLD}])
        with patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(3, "systemctl")) as run, \
                patch.object(subprocess, "check_output") as command:
            with self.assertRaises(subprocess.CalledProcessError):
                guest.remove(inventory, OLD, KEY)
            run.assert_called_once_with(["systemctl", "is-active", "--quiet", "rescue.target"], check=True)
            command.assert_not_called()

    def test_removal_rechecks_inventory_and_discovery_before_install(self):
        records = [{"artifactSha256": OLD}]
        inventory = SimpleNamespace(installed=lambda name: records.copy())
        def remove(*args):
            records.clear()
            return json.dumps(dict(state="removed", application=guest.APP, artifactSha256=OLD,
                                   preserveUserData=True, userUnprovisioned=True))

        with patch.object(subprocess, "run"), patch.object(guest, "check_installed", return_value="1"), \
                patch.object(subprocess, "check_output", side_effect=remove) as command, \
                patch.object(guest, "check_discovery") as discover, patch.object(guest, "inbox_files") as inbox, \
                patch.object(guest, "STORE", self.root), patch.object(guest, "BUNDLE", self.root / "app"):
            guest.remove(inventory, OLD, KEY)
            command.assert_called_once_with(
                ["/usr/bin/heimdall", "remove-application", guest.APP, "1", "--user", lifecycle_guest.USER])
            discover.assert_called_once_with(None)
            inbox.assert_not_called()
            discover.side_effect = ValueError("Stale registration")
            with self.assertRaisesRegex(ValueError, "Stale registration"):
                guest.review(inventory, self.root, NAME)
            inbox.assert_not_called()

    def removal_console(self):
        (self.root / "transfer").mkdir(exist_ok=True)
        (self.root / "transfer/expected.json").write_text(json.dumps({"key": KEY}))
        console = software.RemovalConsole(self.root, OLD)
        self.assertIsNone(console.feed(b"Press Enter for system maintenance\r\n"))
        self.assertEqual(console.feed(b"(or press Control-D to continue): "), b"\r")
        self.assertIn(b"python3 -IB software_guest.py", console.feed(b"\r\n~ # "))
        return console

    def test_wait_for_manual_removal(self):
        item = dict(operation="remove", application=guest.APP, package=guest.APP, publisher=guest.APP,
                    architecture="x86_64", preserveUserData=True, artifactSha256=OLD, publisherKeySha256=KEY)
        for change in ({"artifactSha256": DIGEST}, {"publisherKeySha256": OLD},
                       {"preserveUserData": False}, {"package": "nord-write"}):
            with self.assertRaises(ValueError):
                self.removal_console().feed(("\n" + json.dumps(item | change, indent=2)
                                             + "\nType remove to approve this transaction: ").encode())
        for line, reply in (
            ("remove\n", b"remove\r"),
            ("remove\r\n", b"remove\r"),
            ("remove\r", b"remove\r"),
            ("remove", b"no\r"),
            ("REMOVE\n", b"no\r"),
            (" remove\n", b"no\r"),
            ("remove \n", b"no\r"),
            ("remove extra\n", b"no\r"),
            ("yes\n", b"no\r"),
            ("no\n", b"no\r"),
            ("\n", b"no\r"),
            ("", b"no\r"),
        ):
            console = self.removal_console()
            data = "\n" + json.dumps(item, indent=2) + "\nType remove to approve this transaction: "
            for byte in data.replace("\n", "\r\n").encode():
                self.assertIsNone(console.feed(bytes([byte])))
            self.assertEqual(console.step, "waiting")
            self.assertEqual(console.answer(line), reply)
            with self.assertRaises(ValueError):
                console.answer("remove\n")

    def test_console_normalization_preserves_exact_marker(self):
        marker = f"\nNORD-SOFTWARE verify {DIGEST}\n".encode()

        for prefix in (
            b"",
            b"\x1b[0m",
            b"\x1bP+q6E616D65\x1b\\",
            b"\x1b[32m\x1bP+q6E616D65\x1b\\",
        ):
            with self.subTest(prefix=prefix):
                raw = b"\r\n" + prefix + marker[1:]
                self.assertEqual(
                    software.normalize_console(raw), marker
                )

        wrong = f"\nNORD-SOFTWARE verify {OLD}\n".encode()
        self.assertNotIn(marker, software.normalize_console(wrong))
        self.assertNotIn(
            marker,
            software.normalize_console(marker[:-1] + b"extra\n"),
        )

    def test_provisioning_requires_root(self):
        with patch.object(os, "getuid", return_value=1000), \
                patch.object(subprocess, "run") as command:
            with self.assertRaises(ValueError):
                guest.provision_test_admin()
            command.assert_not_called()

    def test_provisioning_requires_rescue(self):
        with patch.object(os, "getuid", return_value=0), \
                patch.object(
                    subprocess, "run",
                    side_effect=subprocess.CalledProcessError(
                        3, "systemctl"
                    ),
                ) as command:
            with self.assertRaises(subprocess.CalledProcessError):
                guest.provision_test_admin()

            command.assert_called_once_with(
                ["systemctl", "is-active", "--quiet", "rescue.target"],
                check=True,
            )

    def test_provisioning_adds_only_required_groups(self):
        import grp
        import pwd

        account = SimpleNamespace(
            pw_uid=1000,
            pw_gid=1000,
            pw_dir="/UserSpace/Home/nordtest",
        )
        groups = {
            "nord-app-request": 2001,
            "nord-admin": 2002,
        }
        membership = [1000]

        def command(args, **kwargs):
            if args[:2] == ["/usr/bin/busybox", "addgroup"]:
                self.assertEqual(args[2], "nordtest")
                membership.append(groups[args[3]])

        with patch.object(os, "getuid", return_value=0), \
                patch.object(pwd, "getpwnam", return_value=account), \
                patch.object(
                    grp, "getgrnam",
                    side_effect=lambda name: SimpleNamespace(
                        gr_gid=groups[name]
                    ),
                ), \
                patch.object(
                    os, "getgrouplist",
                    side_effect=lambda *args: membership.copy(),
                ), \
                patch.object(subprocess, "run", side_effect=command) as run:
            guest.provision_test_admin()
            self.assertEqual(membership, [1000, 2001, 2002])
            self.assertEqual(run.call_count, 3)

            run.reset_mock()
            guest.provision_test_admin()
            self.assertEqual(run.call_count, 1)

    def test_boot_target_per_phase(self):
        (self.root / "desktop-qemu").write_text(
            'cmdline=test\ndisplay=(-display gtk)\nqemu=(printf "%s\\n")\n')
        for phase in ("provision", "remove", "review", "verify"):
            args = subprocess.check_output(["bash", "-c", software.BOOT, "forge", self.root, phase],
                                           text=True)
            self.assertEqual("systemd.unit=rescue.target" in args, phase in ("provision", "remove"))
            self.assertEqual("systemd.wants=nord-software-test.service" in args, phase not in ("provision", "remove"))
            self.assertEqual("-display\nnone\n" in args, phase in ("provision", "remove"))
            self.assertIn("systemd.mask=nord-development-desktop.service", args)
            self.assertIn("nord.software=" + phase, args)

    def test_write_review_still_uses_its_own_signed_fixture(self):
        with patch.object(lifecycle_guest, "check_state", side_effect=[b"drafts", b"drafts"]), \
                patch.object(lifecycle_guest, "review_installation") as review:
            self.assertEqual(lifecycle_guest.review(), b"drafts")
            review.assert_called_once_with(lifecycle_guest.FILENAME, "nord-software", "nord-write")

    def test_graphical_review_checks_the_request_arguments(self):
        with patch.object(lifecycle_guest, "user") as user:
            for name, publisher in (("../other.npkg", "nord-software"), (NAME, "invalid publisher")):
                with self.assertRaisesRegex(RuntimeError, "Invalid installation request"):
                    lifecycle_guest.review_installation(name, publisher, "nord-software")
            user.assert_not_called()

    def test_discovery_requires_one_runnable_version(self):
        app = dict(id="nord-software", status="installed", version="1", environment="nordos",
                   runtime_available=True)
        with patch.object(lifecycle_guest, "user") as discover:
            discover.return_value = dict(ok=True, result=[app])
            guest.check_discovery("1")
            for items in ([], [app, app], [dict(app, version="2")], [dict(app, runtime_available=False)]):
                discover.return_value = dict(ok=True, result=items)
                with self.assertRaises(ValueError):
                    guest.check_discovery("1")

    def test_disposable_disk_and_cleanup(self):
        current = self.root / "current"
        current.mkdir()
        disk = current / "nordos.qcow2"
        disk.write_bytes(b"original")
        desktop = SimpleNamespace(ROOT=self.root, PROJECTS=self.root, CURRENT=current,
                                  PREVIOUS=self.root / "previous", selected=lambda: current,
                                  SCRIPTS=self.root, verify=lambda vm: None)

        def prepare(_, work, image):
            self.assertEqual(image, disk)
            (work / "vm").mkdir()
            (work / "vm/nordos.qcow2").write_bytes(b"copy")

        with patch.object(software, "transfer"), patch.object(sys.stdin, "isatty", return_value=True), \
                patch.object(software, "prepare", side_effect=prepare), patch.object(software, "boot") as boot:
            for old, expected in ((OLD, [("remove", OLD)]),
                                  (OLD, [("remove", OLD), ("review", DIGEST), ("verify", DIGEST)]),
                                  (None, [("review", DIGEST), ("verify", DIGEST)])):
                self.args.replace_sha256 = old
                boot.reset_mock()
                boot.side_effect = [None] * (len(expected) - 1) + [ValueError("test failure")]
                with self.assertRaisesRegex(ValueError, "test failure"):
                    software.run(desktop, self.args)
                self.assertEqual([c.args[2:] for c in boot.call_args_list], expected)
                self.assertFalse(boot.call_args.args[1].exists())
        self.assertEqual(disk.read_bytes(), b"original")

    def test_reject_link_to_source_before_boot(self):
        self.args.image = self.root / "input.qcow2"
        self.args.image.write_bytes(b"original")
        desktop = SimpleNamespace(ROOT=self.root, PROJECTS=self.root, CURRENT=self.root / "current",
                                  PREVIOUS=self.root / "previous", selected=lambda: None)

        def prepare(_, work, image):
            (work / "vm").mkdir()
            os.link(image, work / "vm/nordos.qcow2")

        with patch.object(software, "transfer"), patch.object(sys.stdin, "isatty", return_value=True), \
                patch.object(software, "prepare", side_effect=prepare), patch.object(software, "boot") as boot:
            with self.assertRaisesRegex(ValueError, "independent"):
                software.run(desktop, self.args)
            boot.assert_not_called()
        self.assertEqual(self.args.image.read_bytes(), b"original")


if __name__ == "__main__":
    unittest.main()
