"""Bounded concurrent execution of authorized system requests."""

from concurrent.futures import ThreadPoolExecutor, wait
from threading import Lock

from nord_kernel_api.execution import ExecutionCancellation

from .system_capabilities import (
    AUDIO_OPERATIONS,
    STATUS_OPERATIONS,
)

from .system_session import (
    SystemSessionError,
    validate_system_request,
    dispatch_system_request,
)


class SystemDispatcher:
    """Keep discovery responsive during application execution."""

    def __init__(self, api_factory, component, *, max_launches=32, audio_api=None):
        if type(max_launches) is not int or max_launches < 1:
            raise ValueError("Invalid launch capacity.")

        self._api_factory = api_factory
        self._audio_api = audio_api
        self._component = component
        self._max_launches = max_launches

        self._discovery = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="nord-discovery",
        )

        self._launches = ThreadPoolExecutor(
            max_workers=max_launches,
            thread_name_prefix="nord-launch",
        )

        self._preferences = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="nord-preferences",
        )

        self._audio = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="nord-audio",
        )

        # Only one read per operation can be active. A slow driver must
        # leave room for each other kind of status request.
        self._status = ThreadPoolExecutor(
            max_workers=len(STATUS_OPERATIONS),
            thread_name_prefix="nord-status",
        )

        self._lock = Lock()
        self._pending = {}
        self._cancellations = {}
        self._futures = {}
        self._closed = False

    def _execute(self, request, cancellation):
        if cancellation is not None:
            cancellation.checkpoint()

        return dispatch_system_request(
            self._api_factory() if self._api_factory is not None else None,
            self._component,
            request,
            cancellation=cancellation,
            audio_api=self._audio_api,
        )

    def submit(self, request_id, request):
        request = validate_system_request(
            self._component, request
        )

        if (
            type(request_id) is not int
            or not 1 <= request_id <= 2147483647
        ):
            raise SystemSessionError("Invalid request ID.")

        operation = request["operation"]

        with self._lock:
            if self._closed:
                raise SystemSessionError("System session closed.")

            if request_id in self._pending:
                raise SystemSessionError("Duplicate request ID.")

            active = list(self._pending.values())

            if operation in (
                "applications.discover",
                "documents.discover",
            ):
                if any(
                    item["operation"] == operation
                    for item in active
                ):
                    raise SystemSessionError(
                        "Discovery already active."
                    )

                executor = self._discovery

            elif operation in (
                "preferences.dock.read",
                "preferences.dock.write",
            ):
                preferences = [
                    item for item in active
                    if item["operation"].startswith(
                        "preferences.dock."
                    )
                ]

                if len(preferences) >= 8:
                    raise SystemSessionError(
                        "Preference request capacity reached."
                    )

                executor = self._preferences

            elif operation in STATUS_OPERATIONS:
                if any(item["operation"] == operation for item in active):
                    raise SystemSessionError("Status request already active.")
                executor = self._status

            elif operation in AUDIO_OPERATIONS:
                audio = [
                    item for item in active
                    if item["operation"] in AUDIO_OPERATIONS
                ]

                if len(audio) >= 8:
                    raise SystemSessionError(
                        "Audio request capacity reached."
                    )

                executor = self._audio

            elif operation == "applications.launch":
                launches = [
                    item for item in active
                    if item["operation"] == "applications.launch"
                ]

                if len(launches) >= self._max_launches:
                    raise SystemSessionError(
                        "Application launch capacity reached."
                    )

                if any(
                    item["application"] == request["application"]
                    for item in launches
                ):
                    raise SystemSessionError(
                        "Application session already active."
                    )

                executor = self._launches

            else:
                raise SystemSessionError(
                    "Unsupported system operation."
                )

            cancellation = (
                ExecutionCancellation()
                if operation == "applications.launch"
                else None
            )

            future = executor.submit(
                self._execute, request, cancellation
            )

            self._pending[request_id] = request
            self._futures[request_id] = future

            if cancellation is not None:
                self._cancellations[request_id] = cancellation

        future.add_done_callback(
            lambda completed: self._release(request_id)
        )

        return future

    def _release(self, request_id):
        with self._lock:
            self._pending.pop(request_id, None)
            self._cancellations.pop(request_id, None)
            self._futures.pop(request_id, None)

    def close(self):
        """Reject new requests and cancel session execution."""

        with self._lock:
            self._closed = True

            for cancellation in self._cancellations.values():
                cancellation.cancel()

        self._discovery.shutdown(
            wait=False, cancel_futures=True
        )

        self._launches.shutdown(
            wait=False, cancel_futures=True
        )

        self._preferences.shutdown(
            wait=False, cancel_futures=True
        )

        self._audio.shutdown(
            wait=False, cancel_futures=True
        )

        self._status.shutdown(
            wait=False, cancel_futures=True
        )


    def wait_closed(self, timeout):
        """Wait for outstanding requests after closing the dispatcher.

        Return False if execution or resource cleanup remains active.
        """
        with self._lock:
            if not self._closed:
                raise SystemSessionError(
                    "Dispatcher must be closed before waiting."
                )

            futures = tuple(self._futures.values())

        if not futures:
            return True

        _, unfinished = wait(futures, timeout=timeout)
        return not unfinished
