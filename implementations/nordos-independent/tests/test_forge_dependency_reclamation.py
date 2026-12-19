"""Regression tests for the protected reclamation lifecycle."""

import sys
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "forge")
)

import dependency_reclamation as dr


class ReclamationLifecycleTests(unittest.TestCase):

    def setUp(self):
        self.plan = {
            "app": "a" * 64,
            "viewer": "b" * 64,
            "next": "c" * 64,
            "lib": "d" * 64,
            "lib2": "e" * 64,
            "key": "f" * 64,
        }

        self.user = SimpleNamespace(pw_name="nordtest")
        self.mg = Mock()
        self.inventory = Mock()

        self.orphan = {
            "package": dr.LIB,
            "version": "1",
            "architecture": dr.ARCH,
            "publisher": dr.PUBLISHER,
            "artifactSha256": self.plan["lib"],
            "publisherKeySha256": self.plan["key"],
        }

        self.receipt = {
            "state": "reclaimed",
            "scope": "system-store",
            "operation": "reclaim",
            "package": dr.LIB,
            "version": "1",
            "artifactSha256": self.plan["lib"],
        }

        def mock(name, **kwargs):
            context = patch.object(dr, name, **kwargs)
            self.addCleanup(context.stop)
            return context.start()

        self.verify = mock("verify_inventory")
        self.storage = mock(
            "data_used", side_effect=[1000000, 750000]
        )
        self.payloads = mock("verify_removed_payloads")
        self.sharing = mock("verify_surviving_sharing")
        self.remove = mock("remove")
        self.command = mock(
            "command", return_value=self.receipt
        )
        self.candidates = mock(
            "fixture_candidates",
            side_effect=[[], [], [self.orphan], []],
        )

        for name, value in (
            ("os.geteuid", 0),
            ("os.isatty", True),
            ("os.path.lexists", False),
        ):
            context = patch(
                "dependency_reclamation." + name,
                return_value=value,
            )
            self.addCleanup(context.stop)
            context.start()

    def exercise(self):
        dr.exercise(
            self.mg, self.user, self.plan, self.inventory
        )

    def test_successful_lifecycle(self):
        self.exercise()

        self.assertEqual(self.remove.call_count, 2)
        self.assertEqual(self.storage.call_count, 2)
        self.payloads.assert_called_once_with(self.plan)
        self.sharing.assert_called_once_with(self.plan)
        self.assertEqual(self.verify.call_count, 4)

        self.command.assert_called_once_with(
            "/usr/bin/nord-thor-admin",
            "reclaim", dr.LIB, "1",
        )

        self.assertEqual(
            self.verify.call_args.args[-1],
            {dr.NEXT, "2"},
        )

    def test_no_storage_reduction_rejected(self):
        self.storage.side_effect = [1000000, 1000000]

        with self.assertRaises(ValueError):
            self.exercise()

    def test_retained_payload_rejected(self):
        self.payloads.side_effect = ValueError("Retained payload")

        with self.assertRaises(ValueError):
            self.exercise()

    def test_broken_surviving_sharing_rejected(self):
        self.sharing.side_effect = ValueError("Lost shared extents")

        with self.assertRaises(ValueError):
            self.exercise()

    def test_initial_orphan_rejected(self):
        self.candidates.side_effect = [[self.orphan]]

        with self.assertRaises(ValueError):
            self.exercise()

        self.remove.assert_not_called()
        self.command.assert_not_called()

    def test_premature_orphan_rejected(self):
        self.candidates.side_effect = [
            [], [self.orphan]
        ]

        with self.assertRaises(ValueError):
            self.exercise()

        self.assertEqual(self.remove.call_count, 1)
        self.command.assert_not_called()

    def test_failed_removal_stops_lifecycle(self):
        self.remove.side_effect = ValueError("Denied")

        with self.assertRaises(ValueError):
            self.exercise()

        self.assertEqual(self.remove.call_count, 1)
        self.command.assert_not_called()

    def test_wrong_orphan_identity_rejected(self):
        wrong = dict(self.orphan, version="2")
        self.candidates.side_effect = [[], [], [wrong]]

        with self.assertRaises(ValueError):
            self.exercise()

        self.command.assert_not_called()

    def test_reclamation_denial_rejected(self):
        self.command.return_value = dict(
            self.receipt, state="denied"
        )

        with self.assertRaises(ValueError):
            self.exercise()

        self.assertEqual(self.verify.call_count, 3)

    def test_retained_object_rejected(self):
        with patch.object(
            dr.os.path, "lexists", return_value=True
        ):
            with self.assertRaises(ValueError):
                self.exercise()

    def test_unprivileged_execution_rejected(self):
        with patch.object(
            dr.os, "geteuid", return_value=1000
        ):
            with self.assertRaises(ValueError):
                self.exercise()

        self.remove.assert_not_called()
        self.command.assert_not_called()

    def test_noninteractive_execution_rejected(self):
        with patch.object(
            dr.os, "isatty", return_value=False
        ):
            with self.assertRaises(ValueError):
                self.exercise()

        self.remove.assert_not_called()
        self.command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
