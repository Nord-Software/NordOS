"""Exercise the persistent desktop workflow with temporary disk and account fixtures."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forge"))
import managed
import managed_guest as guest
from software_guest import standalone

with patch.dict(os.environ, NORD_VM_ROOT="/unused", NORD_FORGE_ROOT="/unused", NORD_BUILD_ROOT="/unused"):
    import desktop

MANIFEST = dict(formatVersion=1, package="editor-package", applications=["editor"],
                publisher="studio", version="1", architecture="x86_64", type="application",
                dependencies={}, environment="nordos")
SIGNED = dict(manifest=MANIFEST, authenticated=True, integrityVerified=True, installationAuthorized=False,
              signatureAlgorithm="Ed25519", artifactSha256="1"*64, publisherKeySha256="2"*64)


THOR = Path(__file__).resolve().parents[4] / "NordThor"
LEGACY = json.dumps(dict(formatVersion=1, publishers={
    "studio": dict(keys=["3"*64], packages=["writer"], applications=["writer"])
})).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def grant_plan():
    return dict(admin=None, artifact=SIGNED["artifactSha256"], key=SIGNED["publisherKeySha256"],
                publisher="studio", manifest=MANIFEST, policyBefore=sha(LEGACY))


class ManagedDesktopTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.old = self.root / "old"
        self.old.mkdir()
        for name in ("kernel", "build-info.txt", "nordos.qcow2"):
            (self.old / name).write_bytes(b"original")
        stack.enter_context(patch.multiple(desktop, ROOT=self.root, CURRENT=self.root / "current",
                                           PREVIOUS=self.root / "previous"))
        desktop.CURRENT.symlink_to("old")
        desktop.PREVIOUS.symlink_to("older")
        self.units = {"nord-development-desktop.service": b"original"}
        self.phases = []
        self.fail = None
        self.args = SimpleNamespace(command="configure-admin", admin="devadmin")
        stack.enter_context(patch.object(sys.stdin, "isatty", return_value=True))
        stack.enter_context(patch.object(sys.stdout, "isatty", return_value=True))
        stack.enter_context(patch.object(managed, "debug", side_effect=self.debug))
        stack.enter_context(patch.object(subprocess, "run", side_effect=self.run_tool))

    def debug(self, work, command, *, write=False):
        op, *args = command.split()
        name = Path(args[-1]).name
        if op == "ls":
            return b"".join(f"/2/040755/0/0/{item}//\n".encode()
                            for item in [".", "..", *self.units])
        if op == "write" and write:
            self.units[name] = (work / args[0]).read_bytes()
        elif op == "rm" and write:
            if self.fail != "cleanup":
                del self.units[name]
        elif op == "cat":
            return self.units.get(name, b"")
        else:
            raise AssertionError(command)
        return b""

    def run_tool(self, cmd, cwd=None, **kwargs):
        if cmd == ["debugfs", "-R", "cat /etc/fstab", "guest.raw"]:
            self.assertTrue((cwd / "guest.raw").is_file())
            return subprocess.CompletedProcess(cmd, 0, stdout=b"/dev/root / auto rw 0 1\n")
        if cmd[:2] == ["qemu-img", "convert"]:
            source, dest = [Path(cwd or ".") / name for name in cmd[-2:]]
            if self.fail == "alias":
                dest.symlink_to(source)
            else:
                shutil.copyfile(source, dest)
        elif cmd[0] == "bash":
            phase = cmd[-1]
            self.phases.append(phase)
            self.assertEqual(cmd[-2], guest.UNIT.name)
            if phase == "configure":
                self.assertIsNone(kwargs["stdin"])
            else:
                self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            with tarfile.open(cwd / "transfer.tar") as archive:
                plan = json.load(archive.extractfile("plan.json"))
                self.assertEqual(plan["phase"], phase)
                if phase == "verify-catalog":
                    self.assertEqual(set(archive.getnames()), {
                        "plan.json", "managed_guest.py", "software_guest.py"})
                if phase.endswith("configure"):
                    self.assertEqual(set(archive.getnames()), {
                        "plan.json", "managed_guest.py", "software_guest.py"})
                    self.assertEqual(set(plan), {"admin", "phase", "nonce"})
            if self.fail == phase:
                return subprocess.CompletedProcess(cmd, 0)
            if phase == "enroll":
                self.assertEqual(plan["policyBefore"], sha(LEGACY))
                self.assertEqual(plan["policyAfter"], sha(self.proposed))
                if self.fail != "saved-bytes":
                    self.units["publisher-trust.json"] = self.proposed
            if self.fail == "source":
                (self.old / "nordos.qcow2").write_bytes(b"outside edit")
            nonce = "old" if self.fail == "nonce" else plan["nonce"]
            self.units[guest.RESULT.name] = f"{phase} {nonce}\n".encode()
            (cwd / "guest.raw").write_bytes(b"modified")
        elif cmd[:2] != ["qemu-img", "check"] and cmd[0] != "e2fsck":
            raise AssertionError(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    def unchanged(self):
        self.assertEqual(os.readlink(desktop.CURRENT), "old")
        self.assertEqual(os.readlink(desktop.PREVIOUS), "older")
        self.assertEqual(set(self.root.iterdir()), {desktop.CURRENT, desktop.PREVIOUS, self.old})

    def test_separate_setup_and_post_reboot_verification(self):
        managed.run(desktop, self.args)
        self.assertEqual(self.phases, ["configure", "verify-configure"])
        self.assertEqual((desktop.PREVIOUS / "nordos.qcow2").read_bytes(), b"original")
        self.assertEqual((desktop.CURRENT / "nordos.qcow2").read_bytes(), b"modified")
        self.assertEqual(set(self.units), {"nord-development-desktop.service"})
        desktop.rollback()
        self.assertEqual(desktop.CURRENT.resolve(), self.old)

    def test_catalog_delivery_verifies_without_media_before_promotion(self):
        args = SimpleNamespace(command="catalog-add", admin="devadmin", check_only=True,
                               publisher="studio", sha256="1"*64, publisher_key_sha256="2"*64)
        for name in ("package.npkg", "package.npkg.sig", "publisher.pem"):
            (self.old / name).write_bytes(b"verified")
        with patch.object(managed, "snapshot_inputs", return_value=(
                self.old, "editor-package-1-x86_64.npkg", SIGNED)):
            managed.run(desktop, args)
            self.assertEqual(self.phases, ["catalog", "verify-catalog"])
            self.unchanged()
            # Each private boot starts from the original service directory.
            self.units = {"nord-development-desktop.service": b"original"}
            args.check_only = False
            self.fail = "verify-catalog"
            with self.assertRaisesRegex(ValueError, "did not confirm"):
                managed.run(desktop, args)
            self.unchanged()
            self.fail = None
            self.units = {"nord-development-desktop.service": b"original"}
            managed.run(desktop, args)
            self.assertEqual((desktop.CURRENT / "nordos.qcow2").read_bytes(), b"modified")
            self.assertEqual(desktop.PREVIOUS.resolve(), self.old)

    def test_apptorv_verifies_reboot_without_promoting(self):
        self.args = SimpleNamespace(command="install", admin="devadmin", test_apptorv=True)
        with patch.object(managed, "payload", return_value=("install", {"testAppTorv": True}, [])), \
                patch.object(managed, "promote") as promote:
            managed.run(desktop, self.args)
            self.assertEqual(self.phases, ["install", "verify-install"])
            promote.assert_not_called()
        self.unchanged()

    def test_apptorv_reinstall_is_explicit_exact_and_disposable(self):
        args = SimpleNamespace(command="install", admin="devadmin", test_apptorv=True,
                               check_only=False, publisher="studio", sha256="1"*64,
                               publisher_key_sha256="2"*64, replace_sha256="1"*64)
        with patch.object(managed, "snapshot_inputs", return_value=(
                self.root, "editor-package-1-x86_64.npkg", SIGNED)):
            phase, plan, files = managed.payload(self.root, THOR / "thor", args)
            self.assertEqual(phase, "install")
            self.assertEqual(plan["replace"], plan["artifact"])
            self.assertTrue(plan["testAppTorv"])
            args.replace_sha256 = "3"*64
            with self.assertRaisesRegex(ValueError, "installed artifact"):
                managed.payload(self.root, THOR / "thor", args)
            args.replace_sha256 = "1"*64
        with patch.object(managed, "payload", return_value=(phase, plan, files)), \
                patch.object(managed, "boot") as boot, patch.object(managed, "promote") as promote:
            managed.run(desktop, args)
            self.assertEqual([call.args[2] for call in boot.call_args_list],
                             ["replace-remove", "install", "verify-install"])
            promote.assert_not_called()
        self.unchanged()

    def test_failed_phase_never_promotes(self):
        for reason in ("configure", "verify-configure", "alias", "source", "cleanup", "nonce"):
            self.fail = reason
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                managed.run(desktop, self.args)
            self.unchanged()
            self.units = {"nord-development-desktop.service": b"original"}

    def test_no_switch_after_check_only_or_denial(self):
        for phase in ("check", "install", "verify-install"):
            self.phases.clear()
            self.fail = phase if phase != "check" else None
            operation = "check" if phase == "check" else "install"
            with patch.object(managed, "payload", return_value=(operation, {}, [])):
                if phase == "check":
                    managed.run(desktop, self.args)
                else:
                    with self.assertRaises(ValueError):
                        managed.run(desktop, self.args)
            self.assertEqual(self.phases[-1], phase)
            self.unchanged()
            self.units = {"nord-development-desktop.service": b"original"}

    def enrollment_fixture(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(sys, "path", [str(THOR), *sys.path]))
        self.units["publisher-trust.json"] = LEGACY
        self.units["trust.py"] = (THOR / "nord_thor/trust.py").read_bytes()
        self.proposed = guest.candidate_policy(LEGACY, grant_plan())
        self.args = SimpleNamespace(command="enroll-publisher", admin=None, policy_sha256=sha(LEGACY),
                                    approve_sha256=None)
        stack.enter_context(patch.object(managed, "payload", side_effect=lambda *args: (
            "enroll", grant_plan(), [])))
        stack.enter_context(patch.object(managed.termios, "tcflush"))
        stack.enter_context(patch.object(sys.stdin, "fileno", return_value=0))

    @unittest.skipUnless(THOR.is_dir(), "needs sibling NordThor")
    def test_grant_preview_never_boots_or_promotes(self):
        self.enrollment_fixture()
        with patch("builtins.input") as consent:
            managed.run(desktop, self.args)
            consent.assert_not_called()
        self.assertEqual(self.phases, [])
        self.assertEqual(self.units["publisher-trust.json"], LEGACY)
        self.unchanged()

    @unittest.skipUnless(THOR.is_dir(), "needs sibling NordThor")
    def test_refuse_stale_policy_wrong_candidate_or_stale_reader(self):
        self.enrollment_fixture()
        for bad in ("old", "new", "reader"):
            self.args.policy_sha256 = "0"*64 if bad == "old" else sha(LEGACY)
            self.args.approve_sha256 = "0"*64 if bad == "new" else sha(self.proposed)
            if bad == "reader":
                self.units["trust.py"] = b"old reader"
            with patch("builtins.input") as consent, self.assertRaises(ValueError):
                managed.run(desktop, self.args)
            consent.assert_not_called()
            self.assertEqual(self.phases, [])
            self.unchanged()

    @unittest.skipUnless(THOR.is_dir(), "needs sibling NordThor")
    def test_grant_needs_explicit_consent_both_boots_and_matching_final_bytes(self):
        self.enrollment_fixture()
        self.args.approve_sha256 = sha(self.proposed)
        for answer in ("yes", "trust editor", "trust writer 222222222222", "", EOFError()):
            with patch("builtins.input", side_effect=[answer]), self.assertRaises(ValueError):
                managed.run(desktop, self.args)
            self.assertEqual(self.phases, [])
            self.unchanged()
        for error in ("enroll", "verify-enroll", "saved-bytes", None):
            self.fail = error
            self.phases.clear()
            self.units.pop(guest.UNIT.name, None)
            self.units["publisher-trust.json"] = LEGACY
            with patch("builtins.input", return_value="trust editor 222222222222"):
                if error is not None:
                    with self.assertRaises(ValueError):
                        managed.run(desktop, self.args)
                    self.unchanged()
                else:
                    managed.run(desktop, self.args)
                    self.assertEqual(desktop.PREVIOUS.resolve(), self.old)
                    self.assertEqual(self.units["publisher-trust.json"], self.proposed)
            self.assertEqual(self.phases, ["enroll"] if error == "enroll" else ["enroll", "verify-enroll"])

    def test_pointer_rename_failure_restores_rollback(self):
        replace = Path.replace

        def fail_current(src, dest):
            if dest == desktop.CURRENT:
                raise OSError("rename failed")
            return replace(src, dest)

        with patch.object(Path, "replace", fail_current), self.assertRaises(OSError):
            managed.run(desktop, self.args)
        self.unchanged()

    def test_existing_test_service_blocks_promotion(self):
        self.units["nord-software-test.service"] = b"existing"
        with self.assertRaises(ValueError):
            managed.run(desktop, self.args)
        self.unchanged()
        self.assertFalse(self.phases)


@unittest.skipUnless(THOR.is_dir(), "needs sibling NordThor")
class GrantGuestTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(sys, "path", [str(THOR), *sys.path]))
        from nord_thor import trust
        self.trust = trust
        self.current = LEGACY
        self.plan = dict(grant_plan(), phase="enroll")
        self.next = guest.candidate_policy(LEGACY, self.plan)
        self.plan["policyAfter"] = sha(self.next)
        self.old = dict(SIGNED, manifest=dict(MANIFEST, package="writer", applications=["writer"]),
                        publisherKeySha256="3"*64)
        self.inventory = SimpleNamespace(installed=lambda: [self.old])
        stack.enter_context(patch.object(trust, "read_policy_bytes", side_effect=lambda *a, **kw: self.current))
        self.write = stack.enter_context(patch.object(guest, "replace_policy", side_effect=self.save))

    def save(self, old, new):
        self.assertEqual(old, self.current)
        self.current = new

    def test_only_enroll_writes_and_reboot_checks_saved_bytes(self):
        guest.enrollment(self.plan, SIGNED, self.inventory)
        self.assertEqual(self.current, self.next)
        self.plan["phase"] = "verify-enroll"
        guest.enrollment(self.plan, SIGNED, self.inventory)
        self.current += b" "
        with self.assertRaises(ValueError):
            guest.enrollment(self.plan, SIGNED, self.inventory)
        self.write.assert_called_once_with(LEGACY, self.next)

    def test_reject_bad_pins_prior_inventory_non_enrollment_or_unauthenticated_package(self):
        for change in ({"policyBefore": "7"*64}, {"policyAfter": "8"*64},
                       {"phase": "install"}, {"phase": "check"}, {"admin": "devadmin"}):
            with self.assertRaises(ValueError):
                guest.enrollment(self.plan | change, SIGNED, self.inventory)
        with self.assertRaises(ValueError):
            guest.enrollment(self.plan, SIGNED | {"authenticated": False}, self.inventory)
        self.old["publisherKeySha256"] = SIGNED["publisherKeySha256"]
        with self.assertRaises(ValueError):
            guest.enrollment(self.plan, SIGNED, self.inventory)
        self.write.assert_not_called()
        self.assertEqual(self.current, LEGACY)


class GuestTests(unittest.TestCase):
    def test_reboot_rejects_a_locked_or_privileged_account(self):
        desktop_user = SimpleNamespace(pw_uid=1000)
        admin = SimpleNamespace(pw_name="devadmin", pw_uid=1001, pw_gid=116,
                                pw_dir="/nonexistent", pw_shell="/usr/sbin/nologin")
        from io import StringIO
        with patch.object(guest, "requester", return_value=desktop_user), \
                patch.object(guest.pwd, "getpwnam", return_value=admin), \
                patch.object(guest.pwd, "getpwuid", return_value=admin), \
                patch.object(guest.grp, "getgrnam", return_value=SimpleNamespace(gr_gid=116)), \
                patch.object(guest.os, "getgrouplist", return_value=[116]) as groups:
            for field in ("", "!", "*", "!$5$salt$fixture"):
                with patch.object(Path, "open", return_value=StringIO(f"devadmin:{field}:\n")), \
                        self.assertRaisesRegex(ValueError, "missing or locked"):
                    guest.administrator("devadmin")
            with patch.object(Path, "open", return_value=StringIO("devadmin:$5$salt$fixture:\n")):
                self.assertEqual(guest.administrator("devadmin"), admin)
            groups.return_value = [116, 115]
            with self.assertRaisesRegex(ValueError, "approval-only"):
                guest.administrator("devadmin")

    def test_review_result_must_match_both_accounts(self):
        user, admin = (SimpleNamespace(pw_uid=uid, pw_name=name)
                       for uid, name in ((1000, guest.USER), (1001, "devadmin")))
        name = "editor-1-x86_64.npkg"
        item = dict(request="a"*32, state="pending", uid=1000, package=name,
                    publisher="studio", installationAuthorized=False)
        with tempfile.TemporaryDirectory() as tmp, patch.object(guest, "BASE", Path(tmp)), \
                patch.object(guest, "as_requester", return_value=item), patch.object(guest, "inbox_files"), \
                patch.object(subprocess, "run") as launch:
            queue = Path(tmp) / "System/Services/Heimdall/Requests"
            queue.mkdir(parents=True)
            result = dict(item, state="published", application="editor", reviewerUid=1001,
                          installationAuthorized=True, userProvisioned=True)
            path = queue / (item["request"] + ".json")
            path.write_text(json.dumps(result))
            guest.review(user, admin, name, "editor", "studio")
            self.assertEqual(launch.call_args.args[0][-7:],
                             ["--desktop-user", guest.USER, "--no-gallery", "--review-request",
                              item["request"], "--installation-admin", "devadmin"])
            for change in (dict(uid=1001), dict(reviewerUid=1000), dict(application="other"),
                           dict(userProvisioned=False), dict(installationAuthorized=False)):
                path.write_text(json.dumps(result | change))
                with self.assertRaisesRegex(ValueError, "Unconfirmed"):
                    guest.review(user, admin, name, "editor", "studio")

    @unittest.skipUnless(THOR.is_dir(), "needs sibling NordThor")
    def test_persistent_delivery_never_rotates_key_or_adopts_partial_files(self):
        os_root = Path(__file__).resolve().parents[3]
        self.enterContext(patch.object(sys, "path", [
            str(THOR), str(os_root / "system/user-api"), str(os_root / "system/kernel-api"), *sys.path]))
        from nord_thor import system_install
        from nord_user_api import software_review
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(guest, "SOURCE", Path(directory)), \
                patch.object(software_review, "protected_store"), \
                patch.object(system_install, "protected_input", side_effect=lambda path: path):
            inbox = guest.SOURCE / "Inbox"
            inbox.mkdir()
            name = "editor-1-x86_64.npkg"
            for src in ("package.npkg", "package.npkg.sig", "publisher.pem"):
                (guest.SOURCE / src).write_bytes(src.encode())
            guest.deliver_offer(inbox, name)
            before = {p.name: p.stat().st_ino for p in inbox.iterdir()}
            guest.deliver_offer(inbox, name)
            self.assertEqual({p.name: p.stat().st_ino for p in inbox.iterdir()}, before)
            self.assertTrue(all(p.stat().st_mode & 0o777 == 0o600 for p in inbox.iterdir()))
            (inbox / "publisher.pem").write_bytes(b"different")
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                guest.deliver_offer(inbox, name)
            self.assertEqual((inbox / "publisher.pem").read_bytes(), b"different")
            (inbox / (name + ".sig")).unlink()
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                guest.deliver_offer(inbox, name)

    def test_catalog_reuses_only_a_complete_matching_inbox(self):
        name = "editor-1-x86_64.npkg"
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, "path", [str(THOR), *sys.path]):
            source = Path(tmp)
            inbox = source / "Inbox"
            inbox.mkdir(mode=0o700)
            files = {"package.npkg": name, "package.npkg.sig": name + ".sig",
                     "publisher.pem": "publisher.pem"}
            for src, dst in files.items():
                (source / src).write_bytes(src.encode())
                (inbox / dst).write_bytes(src.encode())
                (inbox / dst).chmod(0o600)

            # Simulate guest ownership only. Keep Thor's actual type, mode and link checks.
            lstat = Path.lstat
            def owner(path):
                st = lstat(path)
                if path.parent == inbox:
                    return SimpleNamespace(st_uid=0, st_mode=st.st_mode, st_nlink=st.st_nlink)
                return st

            def snapshot():
                return {p.name: (p.stat().st_ino, p.stat().st_ctime_ns, p.read_bytes())
                        for p in inbox.iterdir()}

            with patch.object(Path, "lstat", owner):
                before = snapshot()
                with self.assertRaisesRegex(ValueError, "Refusing to overwrite"):
                    with guest.inbox_files(inbox, source, name):
                        self.fail("Ordinary operations must still refuse collisions")
                with guest.inbox_files(inbox, source, name, reuse_matching=True):
                    self.assertEqual(snapshot(), before)
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    with guest.inbox_files(inbox, source, name, reuse_matching=True):
                        raise RuntimeError("cancelled")
                self.assertEqual(snapshot(), before)
                for src, dst in files.items():
                    target = inbox / dst
                    for data in (b"X" + src.encode()[1:], src.encode() + b"x", b""):
                        target.write_bytes(data)
                        unchanged = snapshot()
                        with self.assertRaisesRegex(ValueError, "Conflicting"), \
                                guest.inbox_files(inbox, source, name, reuse_matching=True):
                            self.fail("Mismatched input")
                        self.assertEqual(snapshot(), unchanged)
                    target.unlink()
                    with self.assertRaisesRegex(ValueError, "Incomplete"), \
                            guest.inbox_files(inbox, source, name, reuse_matching=True):
                        self.fail("Incomplete delivery")
                    target.symlink_to(source / src)
                    with self.assertRaisesRegex(ValueError, "Unprotected"), \
                            guest.inbox_files(inbox, source, name, reuse_matching=True):
                        self.fail("Symlink accepted")
                    self.assertTrue(target.is_symlink())
                    target.unlink()
                    target.write_bytes(src.encode())
                    target.chmod(0o600)

    def test_catalog_never_prequeues_or_reuses_a_previous_receipt(self):
        user = SimpleNamespace(pw_uid=1000, pw_name=guest.USER)
        admin = SimpleNamespace(pw_uid=1001, pw_name="devadmin")
        name = "editor-1-x86_64.npkg"
        record = dict(request="a"*32, state="published", uid=1000, package=name, publisher="studio",
                      reviewerUid=1001, application="editor", installationAuthorized=True, userProvisioned=True)
        with tempfile.TemporaryDirectory() as tmp, patch.object(guest, "BASE", Path(tmp)), \
                patch.object(guest, "as_requester") as enqueue, patch.object(guest, "inbox_files") as inbox, \
                patch.object(guest, "discover", return_value=[dict(status="installed", runtime_available=True)]), \
                patch.object(subprocess, "run") as launch:
            queue = Path(tmp) / "System/Services/Heimdall/Requests"
            queue.mkdir(parents=True)
            receipt = queue / (record["request"] + ".json")
            launch.side_effect = lambda *a, **kw: receipt.write_text(json.dumps(record))
            guest.review(user, admin, name, "editor", "studio", catalog_digest="1"*64)
            inbox.assert_called_once_with(guest.STORE / "Inbox", guest.SOURCE, name, reuse_matching=True)
            self.assertIn("--catalog-package", launch.call_args.args[0])
            self.assertNotIn("--review-request", launch.call_args.args[0])
            enqueue.assert_not_called()
            with self.assertRaisesRegex(ValueError, "single new AppTorv request"):
                guest.review(user, admin, name, "editor", "studio", catalog_digest="1"*64)

    def test_separate_package_application_and_publisher(self):
        def check(record):
            return standalone(record, "1"*64, "2"*64, "studio")
        self.assertEqual(check(SIGNED), "editor-package-1-x86_64.npkg")
        for field, value in (("package", "../editor"), ("applications", ["editor", "other"]),
                             ("dependencies", {"dep": "1"}), ("publisher", "other"), ("formatVersion", True)):
            with self.assertRaises(ValueError):
                check(dict(SIGNED, manifest={**MANIFEST, field: value}))

    def test_desktop_and_reserved_names_are_not_admins(self):
        for name in ("nordtest", "nord-compositor", "root", "../root", "-option", "a b", ""):
            self.assertFalse(guest.valid_admin(name))

    @patch("managed_guest.termios.tcflush")
    def test_never_change_existing_accounts_or_accept_partial_consent(self, flush):
        with patch.object(guest, "requester"), patch.object(sys.stdin, "isatty", return_value=True), \
                patch.object(guest.pwd, "getpwnam") as lookup, patch.object(subprocess, "run") as run, \
                patch.object(guest.grp, "getgrnam", side_effect=KeyError), \
                patch("builtins.input", return_value="create devadmin "):
            with self.assertRaisesRegex(ValueError, "existing"):
                guest.configure("devadmin")
            lookup.side_effect = KeyError
            with self.assertRaisesRegex(ValueError, "Cancelled"):
                guest.configure("devadmin")
            run.assert_not_called()

    @patch("managed_guest.termios.tcflush")
    def test_admin_only_has_approval_group_and_no_login(self, flush):
        with patch.object(guest, "requester"), patch.object(sys.stdin, "isatty", return_value=True), \
                patch.object(guest.pwd, "getpwnam", side_effect=KeyError), patch.object(subprocess, "run") as run, \
                patch.object(guest.grp, "getgrnam", side_effect=KeyError), patch.object(guest, "administrator"), \
                patch("builtins.input", return_value="create devadmin"):
            guest.configure("devadmin")
            create, password = run.call_args_list
            self.assertEqual(create.args[0], ["/usr/bin/busybox", "adduser", "-D", "-H", "-h", "/nonexistent",
                                               "-s", "/usr/sbin/nologin", "-G", "nord-admin", "devadmin"])
            self.assertEqual(password.args[0], ["/usr/bin/busybox", "passwd", "devadmin"])
            self.assertEqual(password.kwargs, {"check": True})

    def test_real_pointer_checks_reject_duplicate_unsafe_and_user_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "Applications"
            directory.mkdir()
            pointer = directory / "Editor.nord"
            command = [sys.executable, "-IB", "-c", guest.POINTER_CHECK, "editor"]
            def pointers():
                return json.loads(subprocess.check_output(command, env=dict(os.environ, HOME=tmp),
                                                          stderr=subprocess.DEVNULL))
            (directory / "other.nord").write_text("user content")
            self.assertEqual(pointers(), [])
            pointer.write_text(json.dumps({"format": 1, "application": "editor"}))
            pointer.chmod(0o644)
            self.assertEqual(pointers(), [str(pointer)])
            pointer.chmod(0o755)
            with self.assertRaises(subprocess.CalledProcessError):
                pointers()
            pointer.chmod(0o644)
            shutil.copy(pointer, directory / "Copy.nord")
            self.assertEqual(len(pointers()), 2)

    def test_qemu_drives_and_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "desktop-qemu").write_text(
                'cmdline=base\ndisplay=(-display gtk)\nqemu=(printf "%s\\n")\n')
            for phase in ("check", "configure", "verify-configure", "install", "verify-install"):
                args = subprocess.check_output(["bash", "-c", managed.BOOT, "forge", tmp,
                                                guest.UNIT.name, phase], text=True)
                self.assertIn("systemd.mask=nord-development-desktop.service", args)
                self.assertIn("nord.forge=" + phase, args)
                self.assertEqual("gtk" in args, phase == "install")
                self.assertIn("file=guest.raw", args)
                self.assertIn("readonly=on,file=transfer.tar", args)
                self.assertNotIn("qcow2", args)
