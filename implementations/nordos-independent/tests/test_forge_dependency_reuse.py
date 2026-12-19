"""Exercise the second approval boundary and the independent reboot checks."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

FORGE = Path(__file__).resolve().parents[1] / "forge"
PROJECTS = FORGE.parents[3]
sys.path[:0] = [str(FORGE), str(PROJECTS / "NordThor")]
import dependency_guest as worker
import dependency_pam as driver
import dependency_pam_guest as guest
import dependency_reuse as reuse
from nord_thor.native_dependencies import RUNTIME


def request(plan):
    return dict(artifact=plan["viewer"], key=plan["key"], publisher="forge-probe",
                admin="depcheck", libraries=[], volume=plan["volume"],
                manifest=dict(package="probe-viewer", version="1", environment="nordos",
                              architecture="x86_64", publisher="forge-probe", formatVersion=1,
                              type="application", applications=["probe-viewer"],
                              dependencies={"probe-library": "1"}))


def trial():
    return dict(run="f"*32, volume="test", app="a"*64, key="b"*64, viewer="c"*64,
                lib=hashlib.sha256(b"archive").hexdigest(), installViewer=True)


class ViewerBoundary(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.vm = SimpleNamespace(SCRIPTS=self.work, PROJECTS=PROJECTS)
        self.plan = trial()
        self.files = [self.work / name for name in ("package.npkg", "package.npkg.sig",
                      "publisher.pem", "managed_dependencies.py", "appspace_guest.py")]
        self.helpers = [self.work / name for name in
                        (guest.HELPERS - {"plan.json"}) | {"dependency_reuse.py"}]
        (self.work / "transfer.tar").touch()
        self.req = dict(request(self.plan), admin=None)
        stack.enter_context(patch.object(driver, "fixture_snapshot", return_value=(self.req, self.files)))
        self.wait = stack.enter_context(patch.object(driver, "wait_for_user"))
        self.promote = stack.enter_context(patch.object(driver.managed, "promote"))
        self.boot = stack.enter_context(patch.object(driver.managed, "boot", side_effect=self.capture))
        self.phases = []

    def capture(self, scripts, work, phase, plan, files):
        self.phases.append(phase)
        self.assertFalse((work / "transfer.tar").exists())
        (work / "transfer.tar").touch()
        names = {path.name for path in files}
        if phase == "install":
            self.assertEqual(plan, request(self.plan))
            self.assertEqual(names, {"managed_guest.py", "managed_dependencies.py", "software_guest.py",
                                     "appspace_guest.py", "package.npkg", "package.npkg.sig", "publisher.pem"})
        elif phase == guest.REUSE_PHASE:
            self.assertEqual(plan["viewerRequest"], request(self.plan))
            self.assertTrue(all(path.suffix == ".py" for path in files))
        else:
            self.assertEqual(phase, "check")
            self.assertIsNone(plan["admin"])

    def tearDown(self):
        self.promote.assert_not_called()

    def test_original_mode_stays_check_only(self):
        self.plan.pop("installViewer")
        driver.check_reuse(self.vm, self.work, self.plan)
        self.assertEqual(self.phases, ["check"])
        self.wait.assert_not_called()

    def test_viewer_then_reboot_without_packages(self):
        driver.check_reuse(self.vm, self.work, self.plan, self.helpers)
        self.assertEqual(self.phases, ["install", guest.REUSE_PHASE])
        self.wait.assert_called_once_with("probe-viewer")

    def test_rejects_extra_archive_before_viewer(self):
        self.files.append(self.work / "lib1.npkg")
        with self.assertRaises(ValueError):
            driver.check_reuse(self.vm, self.work, self.plan, self.helpers)
        self.wait.assert_not_called()
        self.boot.assert_not_called()

    def test_denied_viewer_does_not_proceed_to_verification(self):
        self.boot.side_effect = ValueError("denied")
        with self.assertRaisesRegex(ValueError, "denied"):
            driver.check_reuse(self.vm, self.work, self.plan, self.helpers)
        self.assertEqual(self.boot.call_count, 1)

    def test_wrong_identity_key_or_volume(self):
        for field, value in (("admin", "root"), ("key", "1"*64), ("artifact", "2"*64),
                             ("volume", "other"), ("libraries", [self.plan["lib"]])):
            with self.subTest(field=field), self.assertRaises(ValueError):
                reuse.validate_viewer(self.plan, {**request(self.plan), field: value})

    def test_final_boot_requires_its_own_phase_and_exact_media(self):
        phase = guest.REUSE_PHASE
        plan = dict(self.plan, phase=phase, runtime=dict.fromkeys(guest.TARGETS, "d"*64), nonce="e"*64)
        media = guest.HELPERS | {"dependency_reuse.py"}
        args = ["nord.forge=" + phase, "systemd.mask=nord-development-desktop.service",
                "systemd.wants=nord-forge-operation.service"]
        guest.validate_boot(plan, args, media)
        for extra in ("package.npkg", "lib1.npkg", "publisher.pem", "runtime.zip"):
            with self.assertRaises(ValueError):
                guest.validate_boot(plan, args, media | {extra})
        with self.assertRaises(ValueError):
            guest.validate_boot(dict(plan, installViewer=False), args, media)


class RetainedObject(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.store = self.base / "store"
        self.plan = trial()
        self.plan["viewerRequest"] = request(self.plan)
        stack.enter_context(patch.multiple(reuse, BASE=self.base, STORE=self.store))
        archive, self.lib = reuse.stored_files(self.plan)
        self.lib.parent.mkdir(parents=True)
        self.lib.write_bytes(b"library")
        archive.write_bytes(b"archive")
        self.marker = self.store / "marker"
        self.rows = [{"manifest": {"package": name}} for name in (reuse.APP, reuse.LIB)]
        self.inventory = SimpleNamespace(installed=lambda name=None: [
            item for item in self.rows if name is None or item["manifest"]["package"] == name])
        reuse.remember(self.marker, "boot1", self.plan, self.inventory)
        self.rows.append({"manifest": {"package": reuse.VIEWER}})
        for app, key in ((reuse.APP, "app"), (reuse.VIEWER, "viewer")):
            folder = self.base / "Applications" / ("published-" + app + ".app") / RUNTIME
            path = folder / "lib" / reuse.SONAME
            path.parent.mkdir(parents=True)
            shutil.copyfile(self.lib, path)
            (folder / "lock.json").write_text(json.dumps({
                "application": app, "root": {"artifactSha256": self.plan[key]},
                "libraries": [{"package": reuse.LIB, "version": "1",
                    "artifactSha256": self.plan["lib"], "publisherKeySha256": self.plan["key"]}]}))
        self.viewer = path
        self.mg = Mock()
        self.extents = stack.enter_context(patch.object(worker, "shared_extents", return_value={(0, 100)}))

    def verify(self, boot="boot2"):
        reuse.verify_pair(self.mg, self.marker, boot, self.plan, self.inventory)

    def test_all_three_files_checked(self):
        self.verify()
        self.mg.application.assert_called_once_with(dict(request(self.plan), phase="verify-install"))
        self.assertEqual(self.extents.call_count, 3)

    def test_same_bytes_in_replacement_inode_rejected(self):
        replacement = self.store / "replacement"
        shutil.copy2(self.lib, replacement)
        os.replace(replacement, self.lib)
        with self.assertRaisesRegex(ValueError, "stored library changed"):
            self.verify()

    def test_reject_same_boot_or_changed_prior_inventory(self):
        with self.assertRaises(ValueError):
            self.verify("boot1")
        self.rows[0]["changed"] = True
        with self.assertRaises(ValueError):
            self.verify()

    def test_hard_link_or_unshared_copy_rejected(self):
        self.extents.side_effect = [{(0, 10)}, {(0, 10)}, {(0, 20)}]
        with self.assertRaisesRegex(ValueError, "No common"):
            self.verify()
        self.viewer.unlink()
        os.link(self.lib, self.viewer)
        with self.assertRaises(ValueError):
            self.verify()


class PairWorker(unittest.TestCase):
    def test_unprivileged_pair_requires_both_launch_results(self):
        if os.getuid() == 0:
            self.skipTest("Use a non-root account")
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            package = home / "System/Libraries/user-api/nord_user_api"
            package.mkdir(parents=True)
            (package / "__init__.py").touch()
            (package / "api.py").write_text("""
from pathlib import Path
class UserAPI:
    def __init__(self, application_space):
        self.home = Path.home()
        self.available = True
        self.kernel_api = self
        self.backends = {"nordos": self}
    def information(self, app):
        return {"payload": self.home / app}
    def resolve(self, app):
        return app["payload"] / "launch"
""")
            (package / "runtime.py").write_text("def application_data(home, app): return home / app\n")
            (package / "confined_session.py").write_text("""
def run_confined_session(api, kernel, identifier, payload, launcher, data):
    with (data / 'observed').open("x") as output:
        output.write((data / "answer").read_text())
    return 0
""")
            editor, viewer = home / reuse.APP, home / reuse.VIEWER
            editor.mkdir()
            viewer.mkdir()
            (editor / "answer").write_text("1")
            for previous, version, ok in (("2", "1", False), ("1", "2", False), ("1", "1", True)):
                (editor / "observed").write_text(previous)
                (viewer / "answer").write_text(version)
                (viewer / "observed").unlink(missing_ok=True)
                result = subprocess.run([sys.executable, "-IBu", "-", "pam-probe", "pair", home, reuse.APP],
                                        input=(FORGE / "dependency_guest.py").read_bytes(), capture_output=True,
                                        cwd="/", env=dict(HOME=str(home), PATH="/usr/bin:/bin"), timeout=10)
                self.assertEqual(result.returncode == 0, ok, result.stderr)
                self.assertEqual(b"NORD-PAM-PROBE pair probe-editor probe-viewer" in result.stdout, ok)
