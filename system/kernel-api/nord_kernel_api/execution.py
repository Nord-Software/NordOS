"""Internal execution lifecycle primitives."""

from threading import Event

from .api import KernelAPIError


class ExecutionCancelled(KernelAPIError):
    """Execution was cancelled by its trusted authority."""


class ExecutionCancellation:
    """Thread-safe, irreversible execution cancellation."""

    def __init__(self):
        self._cancelled = Event()

    @property
    def cancelled(self):
        return self._cancelled.is_set()

    def cancel(self):
        """Request cancellation without interrupting cleanup."""
        self._cancelled.set()

    def wait(self, timeout=None):
        """Wait for cancellation."""
        return self._cancelled.wait(timeout)

    def checkpoint(self):
        """Prevent execution from proceeding after cancellation."""
        if self.cancelled:
            raise ExecutionCancelled(
                "Application execution cancelled."
            )
