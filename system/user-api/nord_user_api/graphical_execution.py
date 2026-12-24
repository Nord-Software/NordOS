"""Shared graphical execution lifecycle for application environments."""

from contextlib import contextmanager, ExitStack

from .wayland_execution import register_execution
from .file_transfer import file_transfer_worker


@contextmanager
def graphical_execution(execution, home):
    """Associate a verified execution with its graphical connection."""

    with ExitStack() as stack:
        connection = stack.enter_context(
            register_execution(execution.identity)
        )

        stack.enter_context(
            file_transfer_worker(
                execution,
                connection,
                home
            )
        )

        yield {
            "execution_wayland": connection.endpoint
        }
