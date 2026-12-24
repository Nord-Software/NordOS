"""Authenticated User API service for trusted system components."""

import logging
import socket

from .system_dispatcher import SystemDispatcher
from .system_session import (
    SystemSessionError,
    configure_channel,
    receive_authenticated_request,
    validate_system_envelope,
    send_system_response,
)


class SystemService:
    """Serve one authenticated component within an active user session."""

    def __init__(
        self, api_factory, component, *,
        expected_pid, expected_uid, expected_gid,
        max_launches=32,
    ):
        self._credentials = {
            "expected_pid": expected_pid,
            "expected_uid": expected_uid,
            "expected_gid": expected_gid,
        }

        self._dispatcher = SystemDispatcher(
            api_factory,
            component,
            max_launches=max_launches,
        )

    def serve(self, channel, *, session_alive):
        """Process authenticated requests until the session ends."""

        pending = {}
        last_id = 0

        try:
            configure_channel(channel)
            channel.settimeout(0.1)

            while session_alive():

                for request_id, future in list(pending.items()):
                    if not future.done():
                        continue

                    try:
                        result = future.result()
                    except Exception:
                        logging.getLogger(__name__).exception(
                            "System User API execution failed."
                        )

                        send_system_response(
                            channel,
                            request_id=request_id,
                            error="User API execution failed.",
                        )
                    else:
                        send_system_response(
                            channel,
                            result,
                            request_id=request_id,
                        )

                    del pending[request_id]

                try:
                    message = receive_authenticated_request(
                        channel, **self._credentials
                    )
                except socket.timeout:
                    continue

                request_id, request = validate_system_envelope(
                    message
                )

                # Prevent replay and ambiguous response correlation.
                if request_id <= last_id:
                    raise SystemSessionError(
                        "Non-increasing request identifier."
                    )

                last_id = request_id

                if not session_alive():
                    break

                try:
                    pending[request_id] = self._dispatcher.submit(
                        request_id, request
                    )
                except SystemSessionError as error:
                    send_system_response(
                        channel,
                        request_id=request_id,
                        error=str(error),
                    )

        except (OSError, SystemSessionError):
            # Invalid credentials or transport failure revoke the channel.
            return

        finally:
            self._dispatcher.close()

            try:
                channel.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

            channel.close()
