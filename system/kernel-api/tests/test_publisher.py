import os
import plistlib
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from nord_user_api.api import UserAPI
from nord_user_api.publication import (
    PublicationError,
    prepare_snapshot,
)
from nord_user_api.publisher import (
    publish_snapshot,
    verify_published,
)


class NativePublisherTest(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.staging = self.root / "staging"
        self.quarantine = self.root / "quarantine"

        self.space = self.root / "ApplicationSpace"

        self.applications = (
            self.space / "NordOS/Applications"
        )

        self.home = self.root / "home"

        self.staging.mkdir(mode=0o700)
        self.quarantine.mkdir(mode=0o700)

        self.applications.mkdir(parents=True)

        for directory in (
            self.space,
            self.space / "NordOS",
            self.applications
        ):
            directory.chmod(0o755)

        bundle = self.staging / "Editor.app"

        launcher = bundle / "Contents/MacOS/launch"

        launcher.parent.mkdir(parents=True)

        launcher.write_text("#!/bin/sh\nexit 0\n")
        launcher.chmod(0o755)

        manifest = {
            "TypewriterID": "nord.editor",
            "CFBundleDisplayName": "Editor",
            "CFBundleShortVersionString": "1.0",
            "TypewriterExecution": {
                "environment": "nordos",
                "architecture": "amd64"
            },
            "NordOSRuntimeProfile":
                "isolated-graphical-v1",

            # Untrusted compatibility metadata must not
            # survive publication.
            "NordOSPayload": "/tmp/untrusted",
            "NordDesktopId": "another-application"
        }

        path = bundle / "Contents/Info.plist"

        path.write_bytes(plistlib.dumps(manifest))
        path.chmod(0o644)

        self.snapshot, self.receipt = prepare_snapshot(
            self.staging,
            bundle.name,
            self.quarantine,
            os.getuid()
        )

    def publish(self, approved=None, registered=()):
        return publish_snapshot(
            self.quarantine,
            self.applications,
            self.snapshot.name,
            approved or self.receipt["sha256"],
            registered_ids=registered,
            owner=os.getuid()
        )

    def test_retirement_and_restoration(self):
        import json

        from nord_user_api.lifecycle import (
            retire_application,
            restore_application,
            retired_identities,
        )

        payload = self.publish()

        retired = self.quarantine / "Retired"
        retired.mkdir(mode=0o700)

        applications = self.home / "Applications"
        applications.mkdir(parents=True)

        pointer = applications / "Editor.nord"

        pointer.write_text(json.dumps({
            "format": 1,
            "application": "nord.editor"
        }))

        with patch(
            "nord_user_api.backends._TRUSTED_UID",
            os.getuid()
        ):
            api = UserAPI(
                home=self.home,
                application_space=self.space
            )

            self.assertIn(
                "nord.editor", api.applications()
            )

            destination = retire_application(
                self.applications,
                retired,
                "nord.editor",
                owner=os.getuid()
            )

            self.assertFalse(payload.exists())
            self.assertTrue(destination.exists())
            self.assertTrue(pointer.exists())

            self.assertNotIn(
                "nord.editor", api.applications()
            )

            self.assertIn(
                "nord.editor", retired_identities(retired)
            )

            restored = restore_application(
                self.applications,
                retired,
                "nord.editor",
                owner=os.getuid()
            )

            self.assertEqual(restored, payload)

            self.assertIn(
                "nord.editor", api.applications()
            )

            self.assertFalse(destination.exists())
            self.assertTrue(pointer.exists())

    def test_restore_identity_conflict(self):
        from nord_user_api.lifecycle import (
            retire_application,
            restore_application,
        )

        self.publish()

        retired = self.quarantine / "Retired"
        retired.mkdir(mode=0o700)

        retire_application(
            self.applications,
            retired,
            "nord.editor",
            owner=os.getuid()
        )

        with self.assertRaises(PublicationError):
            restore_application(
                self.applications,
                retired,
                "nord.editor",
                registered_ids=("nord.editor",),
                owner=os.getuid()
            )

    def test_retire_invalid_identity(self):
        from nord_user_api.lifecycle import retire_application

        with self.assertRaises(PublicationError):
            retire_application(
                self.applications,
                self.quarantine,
                "../editor",
                owner=os.getuid()
            )

    def test_publication_syncs_final_files_before_rename(self):
        synced = []
        fsync, rename = os.fsync, os.rename

        def record_sync(fd):
            fsync(fd)
            synced.append(os.fstat(fd).st_ino)

        def check_rename(payload, destination):
            paths = [payload, *payload.rglob("*")]
            for path in paths:
                self.assertIn(path.stat().st_ino, synced)
                if path != payload:
                    self.assertLess(
                        synced.index(path.stat().st_ino),
                        synced.index(path.parent.stat().st_ino)
                    )
            self.assertNotIn(self.applications.stat().st_ino, synced)
            rename(payload, destination)

        with patch("os.fsync", side_effect=record_sync), \
                patch("os.rename", side_effect=check_rename) as move:
            self.publish()
        move.assert_called_once()
        self.assertIn(self.applications.stat().st_ino, synced)

    def test_flush_failure_cannot_expose_an_incomplete_bundle(self):
        with patch("os.fsync", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                self.publish()
        self.assertEqual([], list(self.applications.iterdir()))
        self.assertTrue(self.snapshot.is_dir())

    def test_authorized_publication(self):
        payload = self.publish()

        self.assertTrue(payload.is_dir())

        receipt = verify_published(
            payload, owner=os.getuid()
        )

        self.assertEqual(
            receipt["approved_sha256"],
            self.receipt["sha256"]
        )

        manifest = plistlib.loads(
            (payload / "Contents/Info.plist").read_bytes()
        )

        self.assertEqual(
            manifest["NordOSPayload"], str(payload)
        )

        self.assertNotIn("NordDesktopId", manifest)

    def test_wrong_approval_rejected(self):
        with self.assertRaises(PublicationError):
            self.publish("0" * 64)

        self.assertEqual(
            list(self.applications.iterdir()), []
        )

    def test_modified_snapshot_rejected(self):
        launcher = (
            self.snapshot
            / "payload.app/Contents/MacOS/launch"
        )

        launcher.chmod(0o755)
        launcher.write_text("tampered")
        launcher.chmod(0o555)

        with self.assertRaises(PublicationError):
            self.publish()

    def test_existing_installation_not_overwritten(self):
        self.publish()

        with self.assertRaises(PublicationError):
            self.publish()

    def test_registered_identity_conflict(self):
        with self.assertRaises(PublicationError):
            self.publish(registered=("nord.editor",))

    def test_modified_published_content_rejected(self):
        payload = self.publish()

        launcher = payload / "Contents/MacOS/launch"

        launcher.chmod(0o755)
        launcher.write_text("tampered")
        launcher.chmod(0o555)

        with self.assertRaises(PublicationError):
            verify_published(payload, owner=os.getuid())

    def test_backend_rejects_modified_publication(self):
        from nord_user_api.backends import BackendError

        payload = self.publish()

        with patch(
            "nord_user_api.backends._TRUSTED_UID",
            os.getuid()
        ):
            api = UserAPI(
                home=self.home,
                application_space=self.space
            )

            app = api.installed_applications()["nord.editor"]

            launcher = payload / "Contents/MacOS/launch"

            launcher.chmod(0o755)
            launcher.write_text("modified")
            launcher.chmod(0o555)

            with self.assertRaises(BackendError):
                api.backends["nordos"].verify_registration(app)

    def test_catalog_integrity_enforcement(self):
        payload = self.publish()

        with patch(
            "nord_user_api.backends._TRUSTED_UID",
            os.getuid()
        ):
            api = UserAPI(
                home=self.home,
                application_space=self.space
            )

            self.assertIn(
                "nord.editor",
                api.installed_applications()
            )

            receipt = (
                payload / "Contents/NordPublication.json"
            )

            receipt.unlink()

            self.assertNotIn(
                "nord.editor",
                api.installed_applications()
            )


    def test_targeted_provisioning_after_publication(self):
        import json
        import shutil

        from nord_user_api.discovery import provision

        self.publish()

        # Publish a second verified application to ensure
        # targeted provisioning does not expose unrelated apps.
        second = self.staging / "Other.app"

        shutil.copytree(
            self.staging / "Editor.app",
            second
        )

        manifest = second / "Contents/Info.plist"
        data = plistlib.loads(manifest.read_bytes())

        data["TypewriterID"] = "nord.other"
        data["CFBundleDisplayName"] = "Other"

        manifest.write_bytes(plistlib.dumps(data))

        snapshot, receipt = prepare_snapshot(
            self.staging,
            second.name,
            self.quarantine,
            os.getuid()
        )

        publish_snapshot(
            self.quarantine,
            self.applications,
            snapshot.name,
            receipt["sha256"],
            owner=os.getuid()
        )

        self.home.mkdir()

        with patch(
            "nord_user_api.backends._TRUSTED_UID",
            os.getuid()
        ):
            api = UserAPI(
                home=self.home,
                application_space=self.space
            )

            self.assertEqual(
                set(api.installed_applications()),
                {"nord.editor", "nord.other"}
            )

            self.assertEqual(
                api.discover_applications(), []
            )

            provision(api, "nord.editor")

            applications = api.discover_applications()

            self.assertEqual(
                [app["id"] for app in applications],
                ["nord.editor"]
            )

            pointers = list(
                (self.home / "Applications").glob("*.nord")
            )

            self.assertEqual(len(pointers), 1)

            self.assertEqual(
                json.loads(pointers[0].read_text()),
                {
                    "format": 1,
                    "application": "nord.editor"
                }
            )

            self.assertFalse(
                pointers[0].stat().st_mode & 0o111
            )

            # Repeating the request is idempotent.
            provision(api, "nord.editor")

            self.assertEqual(
                len(list(
                    (self.home / "Applications").glob("*.nord")
                )),
                1
            )

            # Background reconciliation respects history.
            pointers[0].unlink()

            provision(api)

            self.assertEqual(
                [app["id"] for app in api.discover_applications()],
                ["nord.other"]
            )

            # An explicit user request may restore a pointer.
            provision(api, "nord.editor")

            self.assertEqual(
                {
                    app["id"]
                    for app in api.discover_applications()
                },
                {"nord.editor", "nord.other"}
            )

    def test_targeted_provisioning_rejects_unknown_application(self):
        from nord_user_api.discovery import provision

        self.home.mkdir()

        api = UserAPI(
            home=self.home,
            application_space=self.space
        )

        with self.assertRaises(RuntimeError):
            provision(api, "nord.missing")

        self.assertEqual(api.discover_applications(), [])

    def test_targeted_provisioning_rejects_invalid_identity(self):
        from nord_user_api.discovery import provision

        self.home.mkdir()

        api = UserAPI(
            home=self.home,
            application_space=self.space
        )

        with self.assertRaises(ValueError):
            provision(api, "../invalid")

        self.assertFalse(
            (self.home / "Applications").exists()
        )

    def test_targeted_provisioning_rejects_tampered_payload(self):
        from nord_user_api.discovery import provision

        payload = self.publish()

        launcher = payload / "Contents/MacOS/launch"

        launcher.chmod(0o755)
        launcher.write_text("tampered")
        launcher.chmod(0o555)

        self.home.mkdir()

        with patch(
            "nord_user_api.backends._TRUSTED_UID",
            os.getuid()
        ):
            api = UserAPI(
                home=self.home,
                application_space=self.space
            )

            with self.assertRaises(RuntimeError):
                provision(api, "nord.editor")

            self.assertEqual(
                api.discover_applications(), []
            )


    def test_provisioning_api(self):
        import contextlib
        import io

        self.publish()
        self.home.mkdir()

        with patch(
            "nord_user_api.backends._TRUSTED_UID",
            os.getuid()
        ), patch(
            "nord_user_api.api.assert_application_caller"
        ):
            api = UserAPI(
                home=self.home,
                application_space=self.space
            )

            request = {
                "version": 1,
                "operation": "applications.provision",
                "application": "nord.editor",
            }

            output = io.StringIO()

            with contextlib.redirect_stdout(output):
                result = api.request(request)

            self.assertEqual(output.getvalue(), "")

            self.assertEqual(result, {
                "application": "nord.editor",
                "status": "provisioned",
            })

            self.assertEqual(
                api.request(request),
                {
                    "application": "nord.editor",
                    "status": "already_registered",
                }
            )

            applications = api.request({
                "version": 1,
                "operation": "applications.discover",
            })

            self.assertEqual(
                [app["id"] for app in applications],
                ["nord.editor"]
            )

    def test_provisioning_api_rejects_administrative_caller(self):
        from nord_user_api.api import APIError
        from nord_user_api.trust import TrustError

        self.home.mkdir()

        api = UserAPI(
            home=self.home,
            application_space=self.space
        )

        with patch(
            "nord_user_api.api.assert_application_caller",
            side_effect=TrustError("Administrative caller.")
        ):
            with self.assertRaises(APIError):
                api.request({
                    "version": 1,
                    "operation": "applications.provision",
                    "application": "nord.editor",
                })

        self.assertFalse(
            (self.home / "Applications").exists()
        )

    def test_provisioning_api_rejects_invalid_requests(self):
        from nord_user_api.api import APIError

        self.home.mkdir()

        api = UserAPI(
            home=self.home,
            application_space=self.space
        )

        invalid = [
            {},
            {"application": None},
            {"application": ""},
            {"application": "../editor"},
            {"application": 42},
            {
                "application": "nord.editor",
                "payload": "/tmp/untrusted"
            },
        ]

        with patch(
            "nord_user_api.api.assert_application_caller"
        ):
            for fields in invalid:
                with self.subTest(fields=fields):
                    with self.assertRaises(APIError):
                        api.request({
                            "version": 1,
                            "operation": "applications.provision",
                            **fields,
                        })

        self.assertFalse(
            (self.home / "Applications").exists()
        )


if __name__ == "__main__":
    unittest.main()
