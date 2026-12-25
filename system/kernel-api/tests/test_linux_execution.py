"""Linux execution lifecycle regression tests."""

import subprocess
import sys
import threading
import unittest

from unittest.mock import patch

from nord_kernel_api.execution import (
    ExecutionCancellation,
    ExecutionCancelled,
)
from nord_kernel_api.adapters.linux_execution import (
    run_execution,
    terminate_process,
)


class LinuxExecutionTests(unittest.TestCase):

    def test_normal_execution(self):
        result = run_execution(
            [sys.executable, "-c", "raise SystemExit(7)"],
            cancellation=ExecutionCancellation(),
        )

        self.assertEqual(result.returncode, 7)

    def test_legacy_execution(self):
        result = run_execution(
            [sys.executable, "-c", "pass"]
        )

        self.assertEqual(result.returncode, 0)

    def test_checked_execution(self):
        with self.assertRaises(subprocess.CalledProcessError):
            run_execution(
                [sys.executable, "-c", "raise SystemExit(7)"],
                cancellation=ExecutionCancellation(),
                check=True,
            )

    def test_cancel_before_execution(self):
        cancellation = ExecutionCancellation()
        cancellation.cancel()

        with patch(
            "nord_kernel_api.adapters.linux_execution.subprocess.Popen"
        ) as launch:
            with self.assertRaises(ExecutionCancelled):
                run_execution(
                    [sys.executable, "-c", "pass"],
                    cancellation=cancellation,
                )

            launch.assert_not_called()

    def test_cancel_running_execution(self):
        cancellation = ExecutionCancellation()

        timer = threading.Timer(0.3, cancellation.cancel)
        timer.start()

        try:
            with self.assertRaises(ExecutionCancelled):
                run_execution(
                    [
                        sys.executable,
                        "-c",
                        "import time; time.sleep(30)",
                    ],
                    cancellation=cancellation,
                )
        finally:
            timer.cancel()
            timer.join()

    def test_forced_termination(self):
        with subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                "import signal, time; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "print('ready'); time.sleep(30)",
            ],
            stdout=subprocess.PIPE,
            text=True,
        ) as process:
            try:
                self.assertEqual(
                    process.stdout.readline().strip(),
                    "ready",
                )

                with patch(
                    "nord_kernel_api.adapters.linux_execution."
                    "TERMINATION_TIMEOUT",
                    0.2,
                ):
                    terminate_process(process)

                self.assertEqual(process.returncode, -9)

            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    unittest.main()
