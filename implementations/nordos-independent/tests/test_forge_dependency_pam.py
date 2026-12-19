"""Real signed archives and isolated Forge orchestration without an installed desktop."""
from contextlib import ExitStack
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
import managed_dependencies as transfer
import dependency_pam as driver
import dependency_pam_guest as guest
from nord_thor.trust import parse_policy

ORIGINAL = json.dumps({"formatVersion": 1, "publishers": {
    "existing": {"keys": ["c" * 64], "packages": ["writer"], "applications": ["writer"]}}}).encode()


def boot_args(phase):
    return ["systemd.mask=nord-development-desktop.service", "systemd.wants=nord-forge-operation.service",
            "nord.forge=" + phase]


class SignedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name)
        binary = cls.work / "nord-wayland"
        binary.write_bytes(b"fixture")
        cls.plan, cls.files = driver.inputs(PROJECTS, shutil.which("gcc") or "cc", cls.work, binary)
        cls.policy = parse_policy(guest.fixture_policy(ORIGINAL, cls.plan))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.transfer = Path(temp.name)
        for path in self.files:
            shutil.copyfile(path, self.transfer / path.name)
        source = patch.object(guest, "SOURCE", self.transfer)
        source.start()
        self.addCleanup(source.stop)

    def test_only_signed_pair_and_selected_runtime(self):
        self.assertFalse((self.work / "signing.key").exists())
        self.assertEqual({p.name for p in self.files}, guest.MEDIA)
        self.assertEqual(sorted(p.name for p in self.files if p.suffix == ".npkg"),
                         ["lib1.npkg", "package.npkg"])
        self.assertNotEqual((self.transfer / "user_publication.py").read_bytes(),
                            (self.transfer / "publication.py").read_bytes())
        guest.authenticate(self.plan, self.policy)

    def test_rejects_wrong_key_hash_signature_and_reserved_publisher(self):
        for field in ("key", "app", "lib"):
            with self.assertRaises(ValueError):
                guest.authenticate({**self.plan, field: "f" * 64}, self.policy)
        with self.assertRaises(ValueError):
            guest.fixture_policy(guest.fixture_policy(ORIGINAL, self.plan), self.plan)
        (self.transfer / "lib1.npkg.sig").write_bytes(bytes(64))
        with self.assertRaises(ValueError):
            guest.authenticate(self.plan, self.policy)

    def test_library_hierarchy_refuses_links_and_cleans_up_on_failure(self):
        libraries = list(transfer.authenticate(self.transfer, self.plan["request"]).values())
        inbox = self.transfer / "Inbox"
        inbox.mkdir(mode=0o700)
        with self.assertRaisesRegex(RuntimeError, "denied"):
            with transfer.inbox(inbox, libraries):
                path = inbox / "Libraries" / guest.LIB / "1/x86_64.npkg"
                self.assertEqual(guest.digest(path), self.plan["lib"])
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                raise RuntimeError("denied")
        self.assertEqual(list(inbox.iterdir()), [])
        (inbox / "Libraries").symlink_to(self.transfer)
        with self.assertRaises(ValueError):
            with transfer.inbox(inbox, libraries):
                self.fail("followed symlink")

    def test_media_bound_to_phase_and_boot(self):
        for phase in guest.PHASES:
            plan = dict(self.plan, phase=phase, nonce="9" * 64)
            media = guest.HELPERS | (guest.MEDIA if phase == guest.PHASES[0] else set())
            cmd = boot_args(phase)
            guest.validate_boot(plan, cmd, media)
            for bad in (media | {"signing.key"}, media - {"plan.json"}, media ^ {"lib1.npkg"}):
                with self.assertRaises(ValueError):
                    guest.validate_boot(plan, cmd, bad)
            with self.assertRaises(ValueError):
                guest.validate_boot(plan, cmd + ["nord.forge=install"], media)

    def test_runtime_checked_again_on_reboot(self):
        with tempfile.TemporaryDirectory() as tmp:
            targets = {name: (Path(tmp) / name, mode) for name, (_, mode) in guest.TARGETS.items()}
            with patch.object(guest, "TARGETS", targets), patch.object(guest, "protected_path"):
                guest.runtime(self.plan, True)
                guest.runtime(self.plan, False)
                (Path(tmp) / "dependency_review.py").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "Runtime verification"):
                    guest.runtime(self.plan, False)


class BootTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.vm = SimpleNamespace(SCRIPTS=self.root)
        self.phases = []
        self.fail = None

        def boot(scripts, work, phase, plan, files):
            self.phases.append(phase)
            if phase == self.fail:
                raise ValueError("unconfirmed")
            names = {p.name for p in files} | {"plan.json"}
            if phase == "configure":
                self.assertEqual(plan, {"admin": "depcheck"})
                self.assertEqual(names, {"managed_guest.py", "software_guest.py", "plan.json"})
            else:
                self.assertEqual(names, guest.HELPERS | (guest.MEDIA if phase == guest.PHASES[0] else set()))
            (work / "transfer.tar").write_bytes(b"disk")
        stack.enter_context(patch.object(driver.managed, "boot", side_effect=boot))
        stack.enter_context(patch.object(driver.managed, "stage_service"))
        self.promote = stack.enter_context(patch.object(driver.managed, "promote"))
        self.gate = stack.enter_context(patch.object(driver, "wait_for_user"))

    def run_trial(self):
        driver.exercise(self.vm, self.root, dict(app="1", lib="2"), [self.root / n for n in guest.MEDIA])

    def tearDown(self):
        self.promote.assert_not_called()

    def test_credential_setup_then_approval_then_empty_media(self):
        self.run_trial()
        self.assertEqual(self.phases, ["configure", *guest.PHASES])
        self.gate.assert_called_once()

    def test_cancellation_before_graphics(self):
        self.gate.side_effect = ValueError("cancelled")
        with self.assertRaisesRegex(ValueError, "cancelled"):
            self.run_trial()
        self.assertEqual(self.phases, ["configure"])

    def test_failed_review_never_reboots(self):
        self.fail = guest.PHASES[0]
        with self.assertRaisesRegex(ValueError, "unconfirmed"):
            self.run_trial()
        self.assertEqual(self.phases, ["configure", self.fail])

    def test_graphics_only_on_review(self):
        (self.root / "desktop-qemu").write_text(
            'cmdline=base\ndisplay=(-display gtk)\nqemu=(printf "%s\\n")\n')
        for phase in ("configure", *guest.PHASES):
            args = subprocess.check_output(["bash", "-c", driver.managed.BOOT, "forge",
                                            self.root, "forge.service", phase], text=True)
            self.assertEqual("gtk" in args, phase == guest.PHASES[0])
            self.assertIn("readonly=on,file=transfer.tar", args)


class RequesterProbeTest(unittest.TestCase):
    """Run the isolated Python child with the non-root test account and no directory listing."""
    def setUp(self):
        if not os.getuid() or not os.getgid():
            self.skipTest("Run Forge tests as a normal account")
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.source = root / "transfer"
        self.source.mkdir(mode=0o700)
        self.helper = self.source / "dependency_guest.py"
        shutil.copyfile(driver.HERE / self.helper.name, self.helper)
        self.helper.chmod(0o400)
        self.base = root / "ApplicationSpace/NordOS"
        self.libs = self.base / "System/Libraries"
        self.libs.mkdir(parents=True)
        self.home = root / "home"
        self.home.mkdir(mode=0o700)
        self.user = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid(), pw_dir=str(self.home),
                                    pw_name="nordtest")
        stack.enter_context(patch.object(guest, "BASE", self.base))
        stack.enter_context(patch.object(guest, "SOURCE", self.source))
        run = subprocess.run

        def unprivileged(args, **options):
            self.assertEqual(options.pop("user"), os.getuid())
            self.assertEqual(options.pop("group"), os.getgid())
            # Only the real guest service can set supplementary groups.
            self.assertEqual(options.pop("extra_groups"), [])
            self.assertEqual(options["cwd"], "/")
            self.assertEqual(args[1:3], ["-IBu", "-"])
            self.assertEqual(options["input"], self.helper.read_bytes())
            self.assertNotIn(str(self.source), " ".join(map(str, args)))
            return run(args, stderr=subprocess.PIPE, **options)

        stack.enter_context(patch.object(guest.subprocess, "run", side_effect=unprivileged))

    def test_search_only_directory_and_actual_user_api_imports(self):
        for lib in ("user-api", "kernel-api"):
            (self.libs / lib).symlink_to(PROJECTS / "NordOS/system" / lib)
        self.source.chmod(0o111)
        try:
            with self.assertRaises(PermissionError):
                os.listdir(self.source)
            guest.probe(self.user, "preflight")
            self.assertEqual(list(self.home.iterdir()), [])
        finally:
            self.source.chmod(0o700)

    def test_worker_requires_successful_launch_and_exact_version(self):
        # The host has no guest kernel. Only the API boundary is simulated in this case.
        package = self.libs / "user-api/nord_user_api"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        (package / "api.py").write_text("""
from pathlib import Path
class UserAPI:
    def __init__(self, application_space):
        self.home = Path.home()
        self.backends = {"nordos": self}
        self.kernel_api = self
        self.available = True
    def information(self, app):
        return {"payload": self.home / app}
    def resolve(self, info):
        return info["payload"] / "Contents/MacOS/launch"
""")
        (package / "runtime.py").write_text("def application_data(home, app): return home\n")
        (package / "confined_session.py").write_text("""
def run_confined_session(api, kernel, identifier, payload, launcher, data):
    version, status = (data / 'answer').read_text().split()
    (data / 'observed').write_text(version)
    return int(status)
""")
        for answer in ("2 0", "1 14", "1 0"):
            (self.home / "answer").write_text(answer)
            if answer == "1 0":
                guest.probe(self.user, "after-reboot")
            else:
                with self.assertRaises(subprocess.CalledProcessError):
                    guest.probe(self.user, "after-reboot")
            (self.home / "observed").unlink()

    def test_no_confirmation_is_failure_even_for_zero_exit(self):
        self.helper.chmod(0o600)
        self.helper.write_text("pass\n")
        with self.assertRaisesRegex(ValueError, "Missing unprivileged"):
            guest.probe(self.user, "after-reboot")

    def test_rejects_administrator_and_linked_helper(self):
        with self.assertRaisesRegex(ValueError, "unprivileged"):
            guest.probe(SimpleNamespace(pw_uid=0, pw_gid=0), "after-reboot")
        self.helper.unlink()
        self.helper.symlink_to(driver.HERE / "dependency_guest.py")
        with self.assertRaisesRegex(ValueError, "Missing probe"):
            guest.probe(self.user, "preflight")
