"""Exercise Forge with private local Git remotes, without a real desktop or network."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1]
FORGE = Path("implementations/nordos-independent/forge")
PROTOCOL = Path("protocols/cutefish-shell-v1.xml")


def git(path, *args):
    return subprocess.check_output(["git", "-C", path, *args], text=True).strip()


def commit(repo, path, data):
    item = repo / path
    item.parent.mkdir(parents=True, exist_ok=True)
    item.write_text(data)
    git(repo, "add", ".")
    git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "test")
    return git(repo, "rev-parse", "HEAD")


class ForgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Nord workspace ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "Development"
        self.upstream = self.home / "upstream"
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1"}
        self.app = self.root / "NordOS/forge"
        self.os = self.upstream / "NordOS"
        self.toolkit = self.upstream / "NordToolkit"
        self.lock = {}
        for name in ("NordToolkit", "NordThor", "NordHeimdall", "Skia", "NordOS", "NordWrite"):
            repo = self.upstream / name
            repo.mkdir(parents=True)
            git(repo, "init", "-q", "-b", "main")
            if name == "NordOS":
                shutil.copytree(BASE / "forge", repo / FORGE)
                shutil.copy(BASE.parents[1] / "forge", repo / "forge")
                (repo / "desktop/NordCompositor/protocols").mkdir(parents=True)
                (repo / "desktop/NordCompositor" / PROTOCOL).write_text("v1")
                self.lock.update(NordIcons="1" * 40, NordFramework="2" * 40)
                self.update_lock()
            elif name == "NordWrite":
                commit(repo, "version", "v1")
            else:
                self.lock[name] = commit(repo, PROTOCOL if name == "NordToolkit" else "BUILD.gn", "v1")
            git(self.home, "clone", "-q", str(repo), str(self.root / name))
        git(self.root / "Skia", "checkout", "-q", "--detach")
        self.env["SKIA_SOURCE_DIR"] = str(self.root / "Skia")

    def update_lock(self):
        return commit(self.os, FORGE / "desktop.lock.json", json.dumps(self.lock))

    def forge(self, *args, ok=True):
        run = subprocess.run([self.app, *args], cwd=self.home, env=self.env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(run.returncode == 0, ok, run.stdout)
        return run.stdout

    def test_incoming_lock_not_latest_dependency_and_apps_opt_in(self):
        old = git(self.root / "NordOS", "rev-parse", "HEAD")
        self.lock["NordToolkit"] = commit(self.toolkit, "other", "pinned")
        commit(self.toolkit, "other", "next development")
        self.update_lock()
        previous = git(self.root / "NordWrite", "rev-parse", "HEAD")
        app = commit(self.upstream / "NordWrite", "version", "v2")
        self.forge("sync", "--dry-run")
        self.assertEqual(old, git(self.root / "NordOS", "rev-parse", "HEAD"))
        self.forge("sync")
        self.assertEqual(self.lock["NordToolkit"], git(self.root / "NordToolkit", "rev-parse", "HEAD"))
        self.assertEqual(previous, git(self.root / "NordWrite", "rev-parse", "HEAD"))
        self.forge("sync", "--all")
        self.assertEqual(app, git(self.root / "NordWrite", "rev-parse", "HEAD"))
        self.assertIn("0 changed", self.forge("sync"))

    def test_refuse_edits_and_feature_branch_before_moving_anything(self):
        old = git(self.root / "NordOS", "rev-parse", "HEAD")
        commit(self.os, "next", "v2")
        keep = self.root / "NordHeimdall/notes"
        keep.write_text("do not replace")
        self.assertIn("Local changes", self.forge("sync", ok=False))
        self.assertEqual(keep.read_text(), "do not replace")
        keep.unlink()
        git(self.root / "NordThor", "switch", "-qc", "work")
        self.assertIn("must be on main", self.forge("sync", ok=False))
        self.assertEqual(old, git(self.root / "NordOS", "rev-parse", "HEAD"))

    def test_bad_protocol_blocks_the_whole_plan(self):
        old = git(self.root / "NordOS", "rev-parse", "HEAD")
        toolkit = self.lock["NordToolkit"]
        self.lock["NordToolkit"] = commit(self.toolkit, PROTOCOL, "v2")
        self.update_lock()
        self.assertIn("protocols disagree", self.forge("sync", ok=False))
        self.assertEqual(old, git(self.root / "NordOS", "rev-parse", "HEAD"))
        self.assertEqual(toolkit, git(self.root / "NordToolkit", "rev-parse", "HEAD"))

    def test_local_integration_is_never_reset_or_merged_on_divergence(self):
        local = commit(self.root / "NordOS", "local", "mine")
        self.assertIn("ahead", self.forge("sync"))
        commit(self.os, "remote", "theirs")
        self.assertIn("cannot fast-forward", self.forge("sync", ok=False))
        self.assertEqual(local, git(self.root / "NordOS", "rev-parse", "HEAD"))

    def test_in_use_desktop_blocks_updates_before_sync(self):
        import fcntl
        old = git(self.root / "NordOS", "rev-parse", "HEAD")
        commit(self.os, "next", "v2")
        vm = self.root / "VMs/NordOS"
        vm.mkdir(parents=True)
        with (vm / ".desktop.lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self.assertIn("Desktop in use", self.forge("update", ok=False))
        self.assertEqual(old, git(self.root / "NordOS", "rev-parse", "HEAD"))

    def test_adopt_dispatch_reaches_preflight_for_each_mode(self):
        for options in ([], ["--apply"], ["--prepare"]):
            with self.subTest(options=options):
                self.assertIn("Run adopt from the separate", self.forge("adopt", *options, ok=False))
        self.assertIn("not allowed", self.forge("adopt", "--apply", "--prepare", ok=False))

    def test_partial_adoption_status_points_to_resume(self):
        old = self.home / "original-vm"
        old.mkdir()
        link = self.root / "NordShell/build/desktop"
        link.parent.mkdir(parents=True)
        link.symlink_to(old)
        self.assertIn("Migration incomplete", self.forge("status"))

    def test_dependency_ahead_of_pin_is_preserved(self):
        head = commit(self.root / "NordThor", "local", "mine")
        self.assertIn("cannot fast-forward", self.forge("sync", ok=False))
        self.assertEqual(head, git(self.root / "NordThor", "rev-parse", "HEAD"))

    def test_replacement_rejects_invalid_requests(self):
        digest = "a" * 64
        previous = "b" * 64
        args = (
            "install", str(self.home / "unused-artifacts"),
            "--publisher", "nord-software",
            "--sha256", digest,
            "--publisher-key-sha256", "c" * 64,
            "--admin", "devadmin",
        )

        cases = (
            (("invalid",), "requires a SHA-256 digest"),
            ((digest,), "different artifact"),
            ((previous, "--check-only"), "requires an installation transaction"),
            ((previous, "--library", "unused.npkg", digest),
             "Dependent package replacement is not supported"),
        )

        for options, expected in cases:
            with self.subTest(options=options):
                output = self.forge(
                    *args, "--replace-sha256", *options, ok=False
                )
                self.assertIn(expected, output)

    def test_status_and_failed_deploy_leave_current_vm_alone(self):
        vm = self.root / "VMs/NordOS"
        data = vm / "saved"
        data.mkdir(parents=True)
        (vm / "current").symlink_to("saved")
        (data / "nordos.qcow2").write_bytes(b"keep")
        self.assertIn("VM record", self.forge("status"))
        self.assertIn("Incomplete desktop", self.forge("deploy", ok=False))
        self.assertEqual((vm / "current").resolve(), data)
        self.assertEqual((data / "nordos.qcow2").read_bytes(), b"keep")
        self.forge("rollback", ok=False)


if __name__ == "__main__":
    unittest.main()
