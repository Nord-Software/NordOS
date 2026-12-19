"""Host-side reclamation orchestration tests."""

import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "forge")
)

import dependency_pam as pam


class ReclamationHostTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.work = Path(temporary.name)
        self.scripts = self.work / "scripts"
        self.transfer = self.work / "transfer.tar"

        self.plan = {
            "installViewer": True,
            "installNext": True,
            "reclaimUnused": True,
            "nextRequest": {"fixture": "next"},
        }

        self.helpers = [
            self.work / "managed_guest.py",
            self.work / "dependency_reclamation.py",
        ]

        context = patch.object(pam.managed, "boot")
        self.boot = context.start()
        self.addCleanup(context.stop)

        self.boot.side_effect = self.simulate_boot

    def simulate_boot(self, scripts, work, phase, plan, files):
        self.assertEqual(scripts, self.scripts)
        self.assertEqual(work, self.work)
        self.assertEqual(plan, self.plan)
        self.assertEqual(files, self.helpers)
        self.assertFalse(self.transfer.exists())

        self.transfer.write_bytes(b"fixture transfer")

    def exercise(self):
        pam.check_reclamation(
            self.scripts,
            self.work,
            self.plan,
            self.helpers,
        )

    def test_maintenance_then_offline_verification(self):
        self.transfer.write_bytes(b"previous transfer")

        self.exercise()

        self.assertEqual(
            [call.args[2] for call in self.boot.call_args_list],
            [
                "dependency-reclamation",
                "verify-dependency-reclamation",
            ],
        )

    def test_failed_maintenance_prevents_verification(self):
        self.boot.side_effect = RuntimeError(
            "Maintenance failed or authorization denied"
        )

        with self.assertRaises(RuntimeError):
            self.exercise()

        self.assertEqual(self.boot.call_count, 1)

    def test_missing_surviving_request_rejected(self):
        del self.plan["nextRequest"]

        with self.assertRaises(ValueError):
            self.exercise()

        self.boot.assert_not_called()

    def test_missing_viewer_rejected(self):
        self.plan["installViewer"] = False

        with self.assertRaises(ValueError):
            self.exercise()

        self.boot.assert_not_called()

    def test_missing_next_rejected(self):
        self.plan["installNext"] = False

        with self.assertRaises(ValueError):
            self.exercise()

        self.boot.assert_not_called()

    def test_reclamation_requires_explicit_opt_in(self):
        self.plan["reclaimUnused"] = False

        with self.assertRaises(ValueError):
            self.exercise()

        self.boot.assert_not_called()

    def test_failed_offline_verification_propagates(self):
        def fail_verification(*args):
            if args[2] == "verify-dependency-reclamation":
                raise RuntimeError("Offline verification failed")

            self.simulate_boot(*args)

        self.boot.side_effect = fail_verification

        with self.assertRaises(RuntimeError):
            self.exercise()

        self.assertEqual(self.boot.call_count, 2)


if __name__ == "__main__":
    unittest.main()
