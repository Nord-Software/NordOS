"""Confined AppTorv requests over a private socket, without an administrator."""
import json
from pathlib import Path
import socket
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from nord_user_api.confined_session import SessionBroker
from nord_user_api.resource_grants import ExecutionIdentity
from nord_user_api.software_catalog import (
    SoftwareCatalog, STORE_ID, STORE_PAYLOAD, catalog_for_launch,
)


ARTIFACT = "a" * 64


class SoftwareCatalogTest(unittest.TestCase):
    def setUp(self):
        self.server, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(self.server.close)
        self.addCleanup(client.close)
        self.server.setblocking(False)
        self.server.sendall(json.dumps([{"artifact": ARTIFACT}, {"artifact": "b" * 64}]).encode())
        self.catalog = SoftwareCatalog(client)

    def request(self, operation="software.catalog", *, caller=STORE_ID,
                running=True, available=True, **fields):
        identity = ExecutionIdentity.create(caller)
        execution = SimpleNamespace(identity=identity) if running else None
        broker = SessionBroker(None, caller, identity, execution,
                               software_catalog=self.catalog if available else None)
        request = dict(version=1, operation=operation, **fields)
        return broker.handle(json.dumps(request).encode())

    def install(self, **fields):
        return self.request("software.request_install", **fields)

    def test_only_the_published_native_bundle_receives_catalog_access(self):
        api = SimpleNamespace(software_catalog=self.catalog)
        app = dict(id=STORE_ID, environment="nordos")
        self.assertIs(catalog_for_launch(api, app, STORE_PAYLOAD), self.catalog)
        self.assertIsNone(catalog_for_launch(api, app, Path("/untrusted")))
        self.assertIsNone(catalog_for_launch(api, dict(app, environment="linux"), STORE_PAYLOAD))
        self.assertIsNone(catalog_for_launch(api, dict(app, id="other"), STORE_PAYLOAD))

    def test_fail_closed_without_session_or_authorized_app(self):
        for fields in (dict(caller="org.nordos.software"), dict(caller="nord-write"),
                       dict(available=False), dict(running=False)):
            self.assertFalse(self.request(**fields)["ok"])
            self.assertFalse(self.install(artifact=ARTIFACT, **fields)["ok"])
        with self.assertRaises(BlockingIOError):
            self.server.recv(128)

    def test_unknown_artifact_and_authority_fields_never_reach_supervisor(self):
        for artifact in (None, 12, [], "e"*64, "../editor.npkg", ARTIFACT + "a", ARTIFACT.upper()):
            self.assertFalse(self.install(artifact=artifact)["ok"])
        for field in ("publisher", "package", "uid", "application", "administrator",
                      "installationAuthorized", "request", "path"):
            self.assertFalse(self.install(artifact=ARTIFACT, **{field: "x"})["ok"])
        self.assertFalse(self.request("applications.install")["ok"])
        self.assertFalse(self.request(artifact=ARTIFACT)["ok"])
        with self.assertRaises(BlockingIOError):
            self.server.recv(128)

    def test_submission_and_review_are_not_publication(self):
        self.assertEqual(self.request()["result"][0]["state"], "available")
        self.assertEqual(self.install(artifact=ARTIFACT)["result"], {"state": "submitting"})
        self.assertEqual(self.server.recv(128), ARTIFACT.encode())
        self.assertFalse(self.install(artifact=ARTIFACT)["ok"])
        self.assertFalse(self.install(artifact="b"*64)["ok"])
        self.server.sendall(b"pending")
        self.assertEqual([row["state"] for row in self.request()["result"]], ["pending", "unavailable"])
        self.server.sendall(b"published")
        self.assertEqual(self.request()["result"][0]["state"], "published")

    def test_saved_registration_uses_authorized_discovery_and_cannot_be_reinstalled(self):
        self.catalog.entries[0].update(id="editor", version="1", state="published")
        api = Mock()
        api.permission_manager.authorize.return_value = False
        identity = ExecutionIdentity.create(STORE_ID)
        broker = SessionBroker(api, STORE_ID, identity, SimpleNamespace(identity=identity),
                               software_catalog=self.catalog)
        query = json.dumps(dict(version=1, operation="software.catalog")).encode()
        self.assertFalse(broker.handle(query)["ok"])
        api.discover_applications.assert_not_called()
        permission = api.permission_manager.authorize.call_args.args[0]
        self.assertEqual((permission.operation, permission.application), ("applications.discover", STORE_ID))
        api.permission_manager.authorize.return_value = True
        api.discover_applications.return_value = []
        self.assertEqual(broker.handle(query)["result"][0]["state"], "unavailable")
        api.discover_applications.return_value = [dict(
            id="editor", version="1", status="installed", environment="nordos", runtime_available=True)]
        self.assertEqual(broker.handle(query)["result"][0]["state"], "published")
        self.assertFalse(self.install(artifact=ARTIFACT)["ok"])
        with self.assertRaises(BlockingIOError):
            self.server.recv(128)
        self.assertTrue(self.install(artifact="b"*64)["ok"])
        self.assertEqual([r["state"] for r in broker.handle(query)["result"]], ["published", "submitting"])

    def test_failed_review_stays_failed(self):
        self.install(artifact=ARTIFACT)
        self.server.sendall(b"pending")
        self.server.sendall(b"failed")
        self.server.sendall(b"published")
        for state in ("pending", "failed", "failed"):
            self.assertEqual(self.request()["result"][0]["state"], state)

    def test_unexpected_success_or_disconnect_cannot_report_installed(self):
        self.install(artifact=ARTIFACT)
        self.server.sendall(b"published")
        self.assertEqual(self.request()["result"][0]["state"], "failed")

    def test_lost_reviewer(self):
        self.install(artifact=ARTIFACT)
        self.server.close()
        self.assertEqual(self.request()["result"][0]["state"], "failed")
