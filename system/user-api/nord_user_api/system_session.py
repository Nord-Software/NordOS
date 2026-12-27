"""Authenticated request handling for trusted system components."""

import array
import json
import socket
import struct

from .catalog import valid_identifier
from .large_requests import (
    MAX_MESSAGE_BYTES,
    MAX_RESPONSE_BYTES,
    send_large_response,
)

from nord_kernel_api.api import KernelAPI

from .system_capabilities import (
    AUDIO_OPERATIONS,
    BATTERY_OPERATIONS,
    BLUETOOTH_OPERATIONS,
    NETWORK_OPERATIONS,
    component_allows,
)
from .system_preferences import DockPreferences
from .document_catalog import DocumentCatalog


MAX_REQUEST_BYTES = 65536
CREDENTIALS = struct.Struct("3i")


class SystemSessionError(RuntimeError):
    pass


def configure_channel(channel):
    """Enable kernel-generated credentials before handing off a channel."""
    if (
        channel.family != socket.AF_UNIX
        or channel.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE)
        != socket.SOCK_SEQPACKET
    ):
        raise SystemSessionError("Invalid system session transport.")

    channel.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)


def receive_authenticated_request(
    channel, *, expected_pid, expected_uid, expected_gid
):
    """Receive a bounded request from the expected system account."""

    if expected_pid <= 0 or expected_uid <= 0 or expected_gid <= 0:
        raise SystemSessionError("Invalid system account.")

    message, ancillary, flags, _ = channel.recvmsg(
        MAX_REQUEST_BYTES + 1,
        socket.CMSG_SPACE(CREDENTIALS.size)
        + socket.CMSG_SPACE(16 * array.array("i").itemsize),
        socket.MSG_CMSG_CLOEXEC,
    )

    credentials = []
    unexpected = False

    for level, kind, data in ancillary:
        if (
            level == socket.SOL_SOCKET
            and kind == socket.SCM_CREDENTIALS
            and len(data) == CREDENTIALS.size
        ):
            credentials.append(CREDENTIALS.unpack(data))
        else:
            unexpected = True

            if (
                level == socket.SOL_SOCKET
                and kind == socket.SCM_RIGHTS
            ):
                import os

                descriptors = array.array("i")
                usable = len(data) - len(data) % descriptors.itemsize
                descriptors.frombytes(data[:usable])

                for descriptor in descriptors:
                    os.close(descriptor)

    if (
        unexpected
        or flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
        or len(message) > MAX_REQUEST_BYTES
        or len(credentials) != 1
    ):
        raise SystemSessionError("Invalid authenticated request.")

    pid, uid, gid = credentials[0]

    if (
        pid != expected_pid
        or uid != expected_uid
        or gid != expected_gid
    ):
        raise SystemSessionError("System identity authentication failed.")

    try:
        request = json.loads(message)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise SystemSessionError("Invalid request encoding.") from error

    if not isinstance(request, dict):
        raise SystemSessionError("Invalid request structure.")

    return request


def validate_system_request(component, request):
    """Dispatch a request after transport authentication."""

    if (
        not isinstance(request, dict)
        or type(request.get("version")) is not int
        or request["version"] != 1
    ):
        raise SystemSessionError("Unsupported request format.")

    operation = request.get("operation")

    if not component_allows(component, operation):
        raise SystemSessionError("System capability denied.")

    fields = {"version", "operation"}

    if operation == "applications.launch":
        fields.add("application")

        identifier = request.get("application")

        if not isinstance(identifier, str) or not valid_identifier(identifier):
            raise SystemSessionError("Invalid application identifier.")

    if operation == "preferences.dock.write":
        fields.add("pins")
        pins = request.get("pins")

        if not isinstance(pins, list) or len(pins) > 256:
            raise SystemSessionError("Invalid Dock preferences.")

        if any(
            not isinstance(pin, str)
            or not valid_identifier(pin)
            for pin in pins
        ):
            raise SystemSessionError("Invalid pinned application.")

        if len(set(pins)) != len(pins):
            raise SystemSessionError("Duplicate pinned application.")

    if operation == "audio.output.volume.set":
        fields.add("volume")
        volume = request.get("volume")

        if type(volume) not in (int, float) or not 0.0 <= volume <= 1.0:
            raise SystemSessionError("Invalid output volume.")

    if operation == "audio.output.mute.set":
        fields.add("muted")

        if type(request.get("muted")) is not bool:
            raise SystemSessionError("Invalid output mute state.")

    if set(request) != fields:
        raise SystemSessionError("Unexpected request fields.")

    return dict(request)


def dispatch_system_request(
    user_api, component, request, *, cancellation=None, audio_api=None
):
    """Authorize a request before delegating execution to the User API."""
    request = validate_system_request(component, request)
    operation = request["operation"]

    if cancellation is not None:
        if operation != "applications.launch":
            raise SystemSessionError(
                "Cancellation requires an application launch."
            )

        return user_api.launch(
            request["application"],
            cancellation=cancellation,
        )

    if operation == "documents.discover":
        return DocumentCatalog(user_api.home).discover()

    if operation == "preferences.dock.read":
        return DockPreferences(user_api.home).read()

    if operation == "preferences.dock.write":
        return DockPreferences(user_api.home).write(
            request["pins"]
        )

    if operation in BLUETOOTH_OPERATIONS:
        return KernelAPI().bluetooth_state()

    if operation in NETWORK_OPERATIONS:
        return KernelAPI().network_state()

    if operation in BATTERY_OPERATIONS:
        return KernelAPI().battery_state()

    if operation in AUDIO_OPERATIONS:
        if audio_api is None:
            raise SystemSessionError("System audio service unavailable.")

        if operation == "audio.output.volume.set":
            if not audio_api.set_audio_output_volume(request["volume"]):
                raise SystemSessionError("Volume adjustment failed.")

        if operation == "audio.output.mute.set":
            if not audio_api.set_audio_output_muted(request["muted"]):
                raise SystemSessionError("Mute adjustment failed.")

        return audio_api.audio_output_state()

    return user_api.request(request)


class SystemSessionBroker:
    """Bind a trusted component to an existing User API session.

    The supervisor supplies the expected process credentials.
    Request packets cannot change the component or user context.
    """

    def __init__(
        self, user_api, component, *,
        expected_pid, expected_uid, expected_gid,
        audio_api=None
    ):
        self._user_api = user_api
        self._component = component
        self._pid = expected_pid
        self._uid = expected_uid
        self._gid = expected_gid
        self._audio_api = audio_api

    def handle_next(self, channel):
        request = receive_authenticated_request(
            channel,
            expected_pid=self._pid,
            expected_uid=self._uid,
            expected_gid=self._gid,
        )

        return dispatch_system_request(
            self._user_api,
            self._component,
            request,
            audio_api=self._audio_api,
        )


def validate_system_envelope(message):
    """Validate a correlated system request."""
    if not isinstance(message, dict):
        raise SystemSessionError("Invalid request envelope.")

    if set(message) != {"id", "request"}:
        raise SystemSessionError("Invalid request envelope fields.")

    identifier = message["id"]

    if type(identifier) is not int or not 1 <= identifier <= 2147483647:
        raise SystemSessionError("Invalid request correlation ID.")

    if not isinstance(message["request"], dict):
        raise SystemSessionError("Invalid request body.")

    return identifier, message["request"]


def send_system_response(channel, result=None, *, request_id=None, error=None):
    """Return a bounded, optionally correlated User API response."""
    response = {
        "version": 1,
        "ok": error is None,
    }

    if request_id is not None:
        if type(request_id) is not int or not 1 <= request_id <= 2147483647:
            raise SystemSessionError("Invalid response correlation ID.")

        response["id"] = request_id

    if error is None:
        response["result"] = result
    else:
        if not isinstance(error, str) or not 1 <= len(error) <= 1024:
            raise SystemSessionError("Invalid system response error.")

        response["error"] = error

    content = json.dumps(
        response,
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")

    if len(content) > MAX_RESPONSE_BYTES:
        raise SystemSessionError("System response exceeds size limit.")

    if len(content) > MAX_MESSAGE_BYTES:
        if not send_large_response(channel, content):
            raise SystemSessionError("Incomplete system response.")
    elif channel.send(content) != len(content):
        raise SystemSessionError("Incomplete system response.")


def send_catalog_event(channel):
    """Notify an authenticated component of catalog invalidation."""
    content = json.dumps(
        {
            "version": 1,
            "event": "applications.changed",
        },
        separators=(",", ":"),
    ).encode("utf-8")

    if channel.send(content) != len(content):
        raise SystemSessionError("Incomplete catalog event.")
