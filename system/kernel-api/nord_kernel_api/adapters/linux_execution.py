"""Cancellable execution for confined Linux processes."""

import subprocess

from ..execution import ExecutionCancellation


POLL_INTERVAL = 0.1
TERMINATION_TIMEOUT = 3.0


def terminate_process(process):
    """Terminate and reap an owned child process."""
    if process.poll() is not None:
        return

    process.terminate()

    try:
        process.wait(timeout=TERMINATION_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def run_execution(command, *, cancellation=None, **options):
    """Execute a resolved command with optional cancellation."""

    if cancellation is None:
        return subprocess.run(command, **options)

    if not isinstance(cancellation, ExecutionCancellation):
        raise TypeError("Invalid execution cancellation token.")

    cancellation.checkpoint()

    check = options.pop("check", False)

    with subprocess.Popen(command, **options) as process:
        try:
            while True:
                cancellation.checkpoint()

                try:
                    returncode = process.wait(
                        timeout=POLL_INTERVAL
                    )
                    break
                except subprocess.TimeoutExpired:
                    continue

        finally:
            terminate_process(process)

    cancellation.checkpoint()

    result = subprocess.CompletedProcess(
        command, returncode
    )

    if check:
        result.check_returncode()

    return result
