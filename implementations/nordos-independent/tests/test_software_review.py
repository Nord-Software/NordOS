"""Real Thor signatures and a private Heimdall queue. No VM or accounts needed."""
from contextlib import ExitStack
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

OS = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(OS / "system" / name) for name in ("user-api", "kernel-api")]
sys.path[:0] = [str(OS.parent / name) for name in ("NordThor", "NordHeimdall")]

import installation_requests as heimdall
from nord_thor.builder import build_package, sign_package
from nord_thor.trust import PublisherTrustPolicy
from nord_user_api import software_review as review
from nord_user_api.software_catalog import SoftwareCatalog


class ReviewTest(unittest.TestCase):
    def setUp(self):
        import plistlib

        stack = self.enterContext(ExitStack())
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.queue = root / "queue"
        self.queue.mkdir(mode=0o700)
        inbox = root / "inbox"
        inbox.mkdir()
        key = root / "test.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", key], check=True)
        subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-out", inbox / "publisher.pem"],
                       check=True)
        contents = root / "payload/Editor.app/Contents"
        contents.mkdir(parents=True)
        (contents / "Info.plist").write_bytes(plistlib.dumps(dict(
            TypewriterID="editor", CFBundleDisplayName="Editor", TypewriterSummary="Write text.")))
        manifest = dict(formatVersion=1, package="editor-pkg", version="1", publisher="studio",
                        type="application", architecture="x86_64", environment="nordos",
                        dependencies={"canvas": "2"}, applications=["editor"])
        self.archive = inbox / "editor.npkg"
        build_package(manifest, root / "payload", self.archive)
        report = sign_package(self.archive, key)
        self.key_hash = report["publisherKeySha256"]
        self.digest = report["artifactSha256"]
        self.candidate = (self.archive.name, "studio", self.digest)
        grant = dict(keys=[report["publisherKeySha256"]], packages=["editor-pkg"], applications=["editor"])
        policy = PublisherTrustPolicy(dict(formatVersion=1, publishers={"studio": grant}))
        # Substitute only the guest's filesystem ownership, policy source and account boundary.
        stack.enter_context(patch.multiple(review, INBOX=inbox, protected_input=lambda path: path,
                                           protected_directory=lambda *a, **kw: None,
                                           load_system_policy=lambda: policy))
        self.server, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        stack.callback(self.server.close)
        stack.callback(client.close)
        self.supervisor = review.CatalogReview([self.candidate])
        self.server.sendall(self.supervisor.data)
        self.client = SoftwareCatalog(client)
        self.account = SimpleNamespace(pw_uid=1000, pw_gid=1000, pw_name="desktop", pw_dir="/unused")

    def test_verified_choice_queues_only_as_requester(self):
        offer, = self.client.list_offers()
        self.assertEqual(offer["name"], "Editor")
        self.assertEqual(offer["dependencies"], {"canvas": "2"})
        self.assertNotIn(str(self.archive), json.dumps(offer))
        self.client.request_install(self.digest)

        def submit(command, **options):
            self.assertEqual(command, ["/usr/bin/heimdall", "request-installation", "editor.npkg",
                                       "--publisher", "studio"])
            self.assertEqual(options["user"], 1000)
            self.assertEqual(options["extra_groups"], [41])
            request = dict(version=1, operation="applications.install", package=command[2], publisher=command[4])
            return json.dumps(heimdall.enqueue(self.queue, options["user"], request)).encode()

        with patch.object(review.grp, "getgrnam", return_value=SimpleNamespace(gr_gid=41)), \
                patch.object(subprocess, "check_output", side_effect=submit), \
                patch.object(heimdall, "pending_requests", side_effect=lambda: heimdall.read_queue(self.queue)):
            identifier = self.supervisor.select(self.server, self.account)
        record, = heimdall.read_queue(self.queue)
        self.assertEqual(record["request"], identifier)
        self.assertFalse(record["installationAuthorized"])
        self.assertEqual(self.client.list_offers()[0]["state"], "pending")

    def test_changed_package_cannot_enter_the_queue(self):
        self.client.request_install(self.digest)
        self.archive.write_bytes(b"changed")
        with patch.object(review, "enqueue") as submit, self.assertRaises(ValueError):
            self.supervisor.select(self.server, self.account)
        submit.assert_not_called()

    def test_wrong_publisher_digest_and_duplicate_are_rejected(self):
        for candidates in ([("editor.npkg", "other", self.digest)], [("editor.npkg", "studio", "0"*64)],
                           [self.candidate, self.candidate], [("../editor.npkg", "studio", self.digest)]):
            with self.subTest(candidates=candidates), self.assertRaises(ValueError):
                review.CatalogReview(candidates)

    def test_untrusted_signer_is_rejected(self):
        policy = PublisherTrustPolicy(dict(formatVersion=1, publishers={}))
        with patch.object(review, "load_system_policy", return_value=policy), self.assertRaises(ValueError):
            review.CatalogReview([self.candidate])

    def test_saved_index_binds_user_admin_key_and_explicit_offers(self):
        index = review.INBOX.parent / review.CATALOG_NAME
        good = dict(formatVersion=1, user="desktop", uid=1000, admin="devadmin", adminUid=1001,
                    key=self.key_hash, offers=[list(self.candidate)])
        admin = SimpleNamespace(pw_name="devadmin", pw_uid=1001)
        with patch.object(review.pwd, "getpwnam", return_value=admin):
            index.write_text(json.dumps(good))
            index.chmod(0o600)
            self.assertEqual(review.read_catalog(self.account), good)
            index.chmod(0o644)
            with self.assertRaises(ValueError):
                review.read_catalog(self.account)
            index.chmod(0o600)
            for invalid in (dict(uid=1001), dict(user="other"), dict(adminUid=1234),
                            dict(formatVersion=True), dict(key="missing"), dict(offers=[]),
                            dict(offers=good["offers"] * 17), dict(path="/untrusted"),
                            dict(offers=[["../editor.npkg", "studio", self.digest]])):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    index.write_text(json.dumps(dict(good, **invalid)))
                    review.read_catalog(self.account)
            for data in (b"{" + b'"uid":1000,' + json.dumps(good).encode()[1:],
                         b"x" * (review.MAX_CATALOG_BYTES + 1)):
                index.write_bytes(data)
                with self.assertRaises(ValueError):
                    review.read_catalog(self.account)

    def test_persistent_offer_rechecks_inventory_before_queueing(self):
        root = review.INBOX.parent
        inventory = review.PackageInventory(root / "inventory.sqlite3")
        inventory.initialize()
        archive = review.INBOX / "writer.npkg"
        manifest = dict(formatVersion=1, package="editor-pkg", version="1", publisher="studio",
                        type="application", architecture="x86_64", environment="nordos",
                        dependencies={}, applications=["editor"])
        build_package(manifest, root / "payload", archive)
        digest = sign_package(archive, root / "test.pem")["artifactSha256"]
        candidates = [(archive.name, "studio", digest)]
        with patch.object(review, "STORE_PAYLOAD", root / "store.app"):
            with self.assertRaisesRegex(ValueError, "key changed"):
                review.CatalogReview(candidates, key="0"*64)
            with self.assertRaisesRegex(ValueError, "standalone"):
                review.CatalogReview([self.candidate], key=self.key_hash)
            trial = review.CatalogReview(candidates, key=self.key_hash)
            self.assertTrue(trial.has_available())
            self.assertEqual(json.loads(trial.data)[0]["state"], "available")
            self.assertNotIn(self.key_hash, trial.data.decode())
            self.assertNotIn(archive.name, trial.data.decode())
            inventory.record_committed(manifest, digest, publisher_key_sha256=self.key_hash)
            self.client.channel.sendall(digest.encode())
            with patch.object(review, "enqueue") as submit, self.assertRaises(ValueError):
                trial.select(self.server, self.account)
            submit.assert_not_called()
            stale = review.CatalogReview(candidates, key=self.key_hash)
            self.assertFalse(stale.has_available())
            self.assertEqual(json.loads(stale.data)[0]["state"], "unavailable")
            (root / "published-editor.app").mkdir()
            with patch.object(review, "verify_published", return_value={"identity": {"id": "editor"}}):
                installed = review.CatalogReview(candidates, key=self.key_hash)
                self.assertFalse(installed.has_available())
                self.assertEqual(json.loads(installed.data)[0]["state"], "published")
                self.client.channel.sendall(digest.encode())
                with patch.object(review, "enqueue") as submit, self.assertRaises(ValueError):
                    installed.select(self.server, self.account)
                submit.assert_not_called()

    def test_unknown_selection_never_queues(self):
        self.client.channel.sendall(b"0" * 64)
        with patch.object(review, "enqueue") as submit, self.assertRaises(ValueError):
            self.supervisor.select(self.server, self.account)
        submit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
