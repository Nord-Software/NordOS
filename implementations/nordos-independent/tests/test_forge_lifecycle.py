"""Host-only tests. No actual authorization, SDK, or VM is required."""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forge"))
import lifecycle
import lifecycle_guest as fixture


def prompt(operation, review):
    payload = "\n" + json.dumps(review, indent=2) + f"\nType {operation} to approve this transaction: "
    return payload.replace("\n", "\r\n").encode()


def removal():
    return dict(application=fixture.APP, package=fixture.APP, version=fixture.VERSION,
                publisher=fixture.PUBLISHER, architecture=fixture.ARCH, publisherKeySha256=fixture.KEY,
                artifactSha256=fixture.ARTIFACT, preserveUserData=True, operation="remove")


class LifecycleTests(unittest.TestCase):
    def console(self, phase):
        console = lifecycle.Console(phase)
        self.assertIsNone(console.feed(b"Press Enter for system maintenance\r\n"))
        self.assertEqual(console.feed(b"(or press Control-D to continue): "), b"\r")
        self.assertIn(b"lifecycle_guest.py " + phase.encode(), console.feed(b"\r\n~ # "))
        return console

    def test_split_review(self):
        console = self.console("remove")
        data = prompt("remove", removal())
        self.assertEqual([r for b in data if (r := console.feed(bytes([b])))], [b"remove\r"])
        console.feed(b"remove\r\nNORD-LIFECYCLE remove " + b"a" * 64 + b"\r\n")
        self.assertEqual(console.digest, b"a" * 64)

    def test_refuses_unexpected_requests(self):
        for change in ({"artifactSha256": "0" * 64}, {"preserveUserData": False},
                       {"application": "another-app"}, {"publisherKeySha256": "1" * 64}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.console("remove").feed(prompt("remove", removal() | change))
        with self.assertRaises(ValueError):
            self.console("install").feed(prompt("publish", removal()))
        with self.assertRaises(ValueError):
            lifecycle.Console("review").feed(prompt("remove", removal()))

    def test_check_install_and_publish(self):
        item = dict(artifactSha256=fixture.ARTIFACT, publisher=fixture.PUBLISHER,
                    version=fixture.VERSION, architecture=fixture.ARCH, package=fixture.APP,
                    action="install", dependencies=[], applications=[fixture.APP])
        plan = dict(packages=[item], installCount=1, reuseCount=0)
        review = dict(plan=plan, publisherPolicyVerified=True, transactionRevalidated=True)
        console = self.console("install")
        self.assertEqual(console.feed(prompt("install", review)), b"install\r")
        self.assertEqual(console.feed(prompt("publish", item | {"application": fixture.APP})), b"publish\r")
        plan["packages"].append(item)
        with self.assertRaises(ValueError):
            self.console("install").feed(prompt("install", review))

    def test_no_premature_pass(self):
        with self.assertRaises(ValueError):
            self.console("remove").feed(b"\nNORD-LIFECYCLE remove " + b"a" * 64 + b"\n")

    def test_user_snapshot_and_wal(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            folder = home / ".nord-runtime" / hashlib.sha256(b"nord-write").hexdigest() / "share/nord-write"
            folder.mkdir(parents=True)
            appdir = home / "Applications"
            appdir.mkdir()
            pointer = appdir / "Renamed.nord"
            pointer.write_text('{"format":1,"application":"nord-write"}')
            (appdir / "Fake.nord").symlink_to(pointer)
            (appdir / "Broken.nord").write_text("not JSON")
            db = sqlite3.connect(folder / "library.sqlite3")
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE visible_drafts (title TEXT, body TEXT)")
                with self.assertRaises(RuntimeError):
                    fixture.user_snapshot(home)
                db.execute("INSERT INTO visible_drafts VALUES ('Lifecycle Test', 'original')")
                db.commit()
                snapshot = fixture.user_snapshot(home)
                self.assertEqual(snapshot["pointers"], [fixture.APP])
                self.assertNotIn("original", str(snapshot))
                db.execute("UPDATE visible_drafts SET body='changed'")
                db.commit()
                self.assertNotEqual(snapshot["digest"], fixture.user_snapshot(home)["digest"])
            finally:
                db.close()

    def exercise_clone(self, results, *, same=False, changed=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "active"
            source.mkdir()
            current = root / "current"
            current.symlink_to(source)
            source_checks = iter([(1, 1), (1, 3 if changed else 1)])

            def verify(path):
                return next(source_checks) if path == source else (1, 1 if same else 2)

            desktop = SimpleNamespace(ROOT=root, OS=root, SCRIPTS=root, selected=lambda: current,
                                      verify=verify)
            with patch("builtins.print"), patch.object(lifecycle.subprocess, "run") as command, \
                    patch.object(lifecycle, "boot", side_effect=results) as boot:
                try:
                    lifecycle.run(desktop, False)
                finally:
                    self.assertEqual(current.resolve(strict=True), source)
                    self.assertEqual(set(root.iterdir()), {source, current})
                    env = command.call_args_list[0].kwargs["env"]
                    self.assertEqual(Path(env["NORD_VM_IMAGE"]), source / "nordos.qcow2")
                    self.assertNotEqual(Path(env["NORD_DESKTOP_DIR"]), source)
                    if same:
                        boot.assert_not_called()
                self.assertEqual([call.args[2] for call in boot.call_args_list],
                                 ["remove", "install", "verify"])

    def test_disposable_clone(self):
        self.exercise_clone([b"a"] * 3)

    def test_refuses_source_disk_or_changed_drafts(self):
        with self.assertRaisesRegex(ValueError, "independent desktop"):
            self.exercise_clone([], same=True)
        with self.assertRaisesRegex(ValueError, "drafts changed"):
            self.exercise_clone([b"a", b"a", b"b"])
        with self.assertRaisesRegex(ValueError, "Active VM changed"):
            self.exercise_clone([b"a"] * 3, changed=True)

    def test_denied_removal_never_stages_reinstall(self):
        with patch.object(fixture, "check_state", return_value="original"), \
                patch.object(fixture, "stage_inbox") as stage, \
                patch.object(fixture.subprocess, "run"), \
                patch.object(fixture.subprocess, "check_output", return_value=b'{"state":"denied"}'):
            with self.assertRaisesRegex(RuntimeError, "Unconfirmed removal"):
                fixture.maintenance("remove")
            stage.assert_not_called()

    def test_draft_loss_stops_before_reinstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            history = store / "removal-removed-test"
            history.mkdir()
            receipt = removal() | dict(state="removed", history=str(history), scope="system-store",
                                       userUnprovisioned=True)
            with patch.object(fixture, "STORE", store), patch.object(fixture.subprocess, "run"), \
                    patch.object(fixture.subprocess, "check_output", return_value=json.dumps(receipt)), \
                    patch.object(fixture, "stage_inbox") as stage, \
                    patch.object(fixture, "check_state", side_effect=["before", "after"]):
                with self.assertRaisesRegex(RuntimeError, "Drafts changed during removal"):
                    fixture.maintenance("remove")
                stage.assert_not_called()

    def test_graphical_request_needs_provisioning(self):
        account = SimpleNamespace(pw_uid=1000, pw_gid=1000)
        record = dict(request="a" * 32, uid=1000, package=fixture.FILENAME, publisher=fixture.PUBLISHER,
                      state="pending", installationAuthorized=False)
        with tempfile.TemporaryDirectory() as tmp:
            queue = Path(tmp) / "System/Services/Heimdall/Requests"
            queue.mkdir(parents=True)
            outcome = record | dict(state="published", application=fixture.APP,
                                    installationAuthorized=True, userProvisioned=False)
            (queue / (record["request"] + ".json")).write_text(json.dumps(outcome))
            with patch.object(fixture, "BASE", Path(tmp)), patch.object(fixture, "check_state"), \
                    patch.object(fixture.pwd, "getpwnam", return_value=account), \
                    patch.object(fixture.os, "getgrouplist", return_value=[10]), \
                    patch("grp.getgrnam", return_value=SimpleNamespace(gr_gid=10)), \
                    patch.object(fixture, "user", return_value=record), \
                    patch.object(fixture.subprocess, "Popen") as launch:
                launch.return_value.poll.return_value = None
                with self.assertRaisesRegex(RuntimeError, "provisioning failed"):
                    fixture.review()
                self.assertIn("--review-installations", launch.call_args.args[0])
                self.assertEqual(launch.call_args.kwargs["stdin"], fixture.subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
