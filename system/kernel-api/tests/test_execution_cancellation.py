"""Kernel API execution lifecycle regression tests."""

import threading
import unittest

from nord_kernel_api.api import KernelAPIError
from nord_kernel_api.execution import (
    ExecutionCancellation,
    ExecutionCancelled,
)


class ExecutionCancellationTests(unittest.TestCase):

    def test_initial_state(self):
        cancellation = ExecutionCancellation()

        self.assertFalse(cancellation.cancelled)
        self.assertFalse(cancellation.wait(0))
        cancellation.checkpoint()

    def test_cancel(self):
        cancellation = ExecutionCancellation()
        cancellation.cancel()

        self.assertTrue(cancellation.cancelled)
        self.assertTrue(cancellation.wait(0))

        with self.assertRaises(ExecutionCancelled):
            cancellation.checkpoint()

    def test_idempotent_cancellation(self):
        cancellation = ExecutionCancellation()

        cancellation.cancel()
        cancellation.cancel()

        self.assertTrue(cancellation.cancelled)

    def test_independent_executions(self):
        first = ExecutionCancellation()
        second = ExecutionCancellation()

        first.cancel()

        self.assertTrue(first.cancelled)
        self.assertFalse(second.cancelled)

    def test_cross_thread_cancellation(self):
        cancellation = ExecutionCancellation()
        started = threading.Event()
        completed = threading.Event()
        results = []

        def worker():
            started.set()
            results.append(cancellation.wait(2))
            completed.set()

        thread = threading.Thread(target=worker)
        thread.start()

        try:
            self.assertTrue(started.wait(1))
            cancellation.cancel()
            self.assertTrue(completed.wait(2))
            self.assertEqual(results, [True])
        finally:
            cancellation.cancel()
            thread.join()

    def test_kernel_error_contract(self):
        self.assertTrue(
            issubclass(ExecutionCancelled, KernelAPIError)
        )


if __name__ == "__main__":
    unittest.main()
