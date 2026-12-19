"""Regression tests for protected dependency version coexistence."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_forge_dependency_reuse import trial

import dependency_pam as driver
import dependency_pam_guest as guest
import dependency_versions as versions


def version_plan():
    return dict(
        trial(),
        installNext=True,
        next="d" * 64,
        lib2="e" * 64,
    )


def next_request(plan):
    return {
        "manifest": {
            "formatVersion": 1,
            "package": versions.NEXT,
            "version": "1",
            "architecture": "x86_64",
            "publisher": versions.PUBLISHER,
            "environment": "nordos",
            "type": "application",
            "dependencies": {versions.LIB: "2"},
            "applications": [versions.NEXT],
        },
        "admin": "depcheck",
        "artifact": plan["next"],
        "key": plan["key"],
        "publisher": versions.PUBLISHER,
        "libraries": [plan["lib2"]],
        "volume": plan["volume"],
    }


class VersionBoundary(unittest.TestCase):
    def setUp(self):
        self.plan = version_plan()

    def test_exact_signed_request(self):
        versions.validate_next(
            self.plan, next_request(self.plan)
        )

    def test_wrong_request_rejected(self):
        for field, value in (
            ("admin", "root"),
            ("artifact", "0" * 64),
            ("key", "1" * 64),
            ("volume", "wrong"),
            ("libraries", []),
            ("libraries", [self.plan["lib"]]),
            ("libraries", [
                self.plan["lib"], self.plan["lib2"]
            ]),
        ):
            with self.subTest(field=field, value=value):
                request = next_request(self.plan)
                request[field] = value
                with self.assertRaises(ValueError):
                    versions.validate_next(self.plan, request)

    def test_wrong_dependency_version_rejected(self):
        request = next_request(self.plan)
        request["manifest"]["dependencies"] = {
            versions.LIB: "1"
        }
        with self.assertRaises(ValueError):
            versions.validate_next(self.plan, request)

    def test_requires_viewer(self):
        self.plan["installViewer"] = False
        with self.assertRaises(ValueError):
            versions.validate_next(
                self.plan, next_request(self.plan)
            )

    def test_final_boot_exact_media(self):
        phase = guest.VERSIONS_PHASE
        plan = dict(
            self.plan,
            phase=phase,
            runtime=dict.fromkeys(guest.TARGETS, "a" * 64),
            nonce="b" * 64,
        )

        media = guest.HELPERS | {
            "dependency_reuse.py",
            "dependency_versions.py",
        }

        args = [
            "nord.forge=" + phase,
            "systemd.mask=nord-development-desktop.service",
            "systemd.wants=nord-forge-operation.service",
        ]

        guest.validate_boot(plan, args, media)

        for extra in (
            "package.npkg",
            "lib1.npkg",
            "lib2.npkg",
            "publisher.pem",
        ):
            with self.subTest(extra=extra):
                with self.assertRaises(ValueError):
                    guest.validate_boot(
                        plan, args, media | {extra}
                    )

        with self.assertRaises(ValueError):
            guest.validate_boot(
                plan, args, media - {"dependency_versions.py"}
            )

    def test_denied_install_never_reboots(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            desktop = SimpleNamespace(
                PROJECTS=work,
                SCRIPTS=work,
            )
            (work / "transfer.tar").touch()

            files = [
                work / name for name in (
                    "package.npkg",
                    "package.npkg.sig",
                    "publisher.pem",
                    "lib1.npkg",
                    "lib1.npkg.sig",
                    "appspace_guest.py",
                    "managed_dependencies.py",
                )
            ]

            helpers = [work / "dependency_versions.py"]

            with (
                patch.object(
                    driver, "fixture_snapshot",
                    return_value=(next_request(self.plan), files),
                ),
                patch.object(driver, "wait_for_user"),
                patch.object(
                    driver.managed, "boot",
                    side_effect=ValueError("denied"),
                ) as boot,
            ):
                with self.assertRaisesRegex(ValueError, "denied"):
                    driver.check_versions(
                        desktop, work, self.plan, helpers
                    )
                self.assertEqual(boot.call_count, 1)


class RetainedVersions(unittest.TestCase):
    def test_new_version_does_not_change_retained_state(self):
        plan = version_plan()

        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)

            with patch.object(versions, "STORE", store):
                archive, library = versions.library_paths(
                    plan["lib"]
                )

                library.parent.mkdir(parents=True)
                archive.write_bytes(b"archive")
                library.write_bytes(b"library-v1")

                rows = [
                    {"artifactSha256": plan["app"]},
                    {"artifactSha256": plan["viewer"]},
                    {"artifactSha256": plan["lib"]},
                ]

                inventory = SimpleNamespace(
                    installed=lambda: rows
                )

                before = versions.retained_state(plan, inventory)

                rows.extend([
                    {"artifactSha256": plan["next"]},
                    {"artifactSha256": plan["lib2"]},
                ])

                self.assertEqual(
                    before,
                    versions.retained_state(plan, inventory),
                )

                rows[0]["changed"] = True

                self.assertNotEqual(
                    before,
                    versions.retained_state(plan, inventory),
                )

                rows[0].pop("changed")
                library.write_bytes(b"modified")

                self.assertNotEqual(
                    before,
                    versions.retained_state(plan, inventory),
                )


if __name__ == "__main__":
    unittest.main()
