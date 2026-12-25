"""Bounded concurrent execution of authorized system requests."""

from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from .system_session import (
    SystemSessionError,
    validate_system_request,
    dispatch_system_request,
)


class SystemDispatcher:
    """Keep discovery responsive during application execution."""

    def __init__(self, api_factory, component, *, max_launches=32):
        if type(max_launches) is not int or max_launches < 1:
            raise ValueError("Invalid launch capacity.")

        self._api_factory = api_factory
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

        self._lock = Lock()
        self._pending = {}
        self._closed = False

    def _execute(self, request):
        return dispatch_system_request(
            self._api_factory(),
            self._component,
            request,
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

            if operation == "applications.discover":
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

            future = executor.submit(self._execute, request)
            self._pending[request_id] = request

        future.add_done_callback(
            lambda completed: self._release(request_id)
        )

        return future

    def _release(self, request_id):
        with self._lock:
            self._pending.pop(request_id, None)

    def close(self):
        """Reject new requests and cancel queued execution."""

        with self._lock:
            self._closed = True

        self._discovery.shutdown(
            wait=False, cancel_futures=True
        )

        self._launches.shutdown(
            wait=False, cancel_futures=True
        )

        self._preferences.shutdown(
            wait=False, cancel_futures=True
        )
