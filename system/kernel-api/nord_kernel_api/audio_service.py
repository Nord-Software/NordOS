"""Private, authenticated Kernel API audio control transport."""

import argparse
import array
import json
import math
import os
import select
import socket
import struct
from threading import Lock

from .api import KernelAPI, KernelAPIError


MAX_PACKET = 4096
CREDENTIALS = struct.Struct("3i")


def valid_volume(value):
    return type(value) in (int, float) and 0.0 <= value <= 1.0


def valid_state(state):
    if not isinstance(state, dict):
        return False

    if set(state) != {"volume", "muted"}:
        return False

    volume = state["volume"]

    try:
        return (
            type(volume) in (int, float)
            and volume >= 0
            and math.isfinite(volume)
            and type(state["muted"]) is bool
        )
    except OverflowError:
        return False


def configure_channel(channel):
    if (
        channel.family != socket.AF_UNIX
        or channel.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE)
        != socket.SOCK_SEQPACKET
    ):
        raise KernelAPIError("Invalid audio control channel.")

    channel.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)


def encode(value):
    return json.dumps(
        value, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


class KernelAudioClient:
    """Expose only the three fixed Kernel API audio operations."""

    def __init__(self, channel):
        self._channel = channel
        self._channel.settimeout(7)
        self._lock = Lock()

    def close(self):
        self._channel.close()

    def _request(self, operation, **fields):
        with self._lock:
            try:
                packet = encode({"operation": operation, **fields})

                if self._channel.send(packet) != len(packet):
                    raise ValueError("Incomplete audio request.")

                packet = self._channel.recv(MAX_PACKET + 1)

                if not packet or len(packet) > MAX_PACKET:
                    raise ValueError("Invalid audio response size.")

                response = json.loads(packet)

                if response == {"ok": False}:
                    raise KernelAPIError("Audio operation failed.")

                if (
                    not isinstance(response, dict)
                    or set(response) != {"ok", "result"}
                    or response["ok"] is not True
                ):
                    raise ValueError("Invalid audio response.")

                result = response["result"]

                if operation == "read":
                    if not valid_state(result):
                        raise ValueError("Invalid audio state.")
                elif result is not True:
                    raise ValueError("Invalid audio acknowledgement.")

                return result

            except (OSError, ValueError, RecursionError) as error:
                self.close()
                raise KernelAPIError(
                    "Audio control channel unavailable."
                ) from error

    def audio_output_state(self):
        return self._request("read")

    def set_audio_output_volume(self, volume):
        if not valid_volume(volume):
            raise KernelAPIError("Invalid output volume.")

        return self._request("set-volume", value=volume)

    def set_audio_output_muted(self, muted):
        if type(muted) is not bool:
            raise KernelAPIError("Invalid output mute state.")

        return self._request("set-mute", value=muted)


def execute_request(api, request):
    if not isinstance(request, dict):
        raise KernelAPIError("Invalid audio request.")

    operation = request.get("operation")

    if operation == "read" and set(request) == {"operation"}:
        result = api.audio_output_state()

        if valid_state(result):
            return result

    elif set(request) == {"operation", "value"}:
        value = request["value"]

        if operation == "set-volume" and valid_volume(value):
            if api.set_audio_output_volume(value):
                return True

        elif operation == "set-mute" and type(value) is bool:
            if api.set_audio_output_muted(value):
                return True

    raise KernelAPIError("Invalid or unsuccessful audio operation.")


def serve_audio(channel, *, expected_pid, expected_uid, expected_gid,
                shell_pidfd, api=None):
    """Only the designated User API peer may act for this live Shell."""

    identity = (expected_pid, expected_uid, expected_gid)

    if min(identity) <= 0:
        raise KernelAPIError("Invalid audio client identity.")

    configure_channel(channel)
    if shell_pidfd < 3 or shell_pidfd == channel.fileno():
        raise KernelAPIError("Invalid audio session descriptor.")

    lifetime = select.poll()
    lifetime.register(shell_pidfd, select.POLLIN)
    ready = select.poll()
    ready.register(shell_pidfd, select.POLLIN)
    ready.register(channel, select.POLLIN)

    if api is None:
        api = KernelAPI()

    from .adapters.linux_volume_feedback import VolumeFeedback

    feedback = VolumeFeedback()
    try:
        _serve(channel, identity, shell_pidfd, ready, lifetime, api, feedback)
    finally:
        feedback.cancel()


def _serve(channel, identity, shell_pidfd, ready, lifetime, api, feedback):
    descriptor_size = array.array("i").itemsize

    while True:
        # End the session even if the controls worker is idle. Revocation
        # takes priority over a request queued at the same time.
        events = dict(ready.poll(feedback.timeout_ms()))
        if not events:
            if lifetime.poll(0):
                return
            feedback.on_idle()
            continue
        if shell_pidfd in events or events.get(channel.fileno()) != select.POLLIN:
            return

        packet, ancillary, flags, _ = channel.recvmsg(
            MAX_PACKET + 1,
            socket.CMSG_SPACE(CREDENTIALS.size)
            + socket.CMSG_SPACE(16 * descriptor_size),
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
                    descriptors = array.array("i")
                    usable = len(data) - len(data) % descriptor_size
                    descriptors.frombytes(data[:usable])

                    for descriptor in descriptors:
                        os.close(descriptor)

        if not packet:
            return

        if (
            unexpected
            or flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
            or len(packet) > MAX_PACKET
            or credentials != [identity]
        ):
            return

        try:
            request = json.loads(packet)
            if lifetime.poll(0):
                return
            result = execute_request(api, request)
            feedback.observe(request, result)
            response = encode({"ok": True, "result": result})

        except (KernelAPIError, ValueError, RecursionError):
            feedback.cancel()
            response = encode({"ok": False})

        if channel.send(response) != len(response):
            return


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--channel-fd", type=int, required=True)
    parser.add_argument("--shell-pidfd", type=int, required=True)
    parser.add_argument("--peer-pid", type=int, required=True)
    parser.add_argument("--peer-uid", type=int, required=True)
    parser.add_argument("--peer-gid", type=int, required=True)

    args = parser.parse_args()

    if os.getuid() == 0 or os.geteuid() == 0:
        parser.error("Audio service must not run as root.")

    descriptors = (args.channel_fd, args.shell_pidfd)
    if min(descriptors) < 3 or len(set(descriptors)) != len(descriptors):
        parser.error("Invalid inherited audio descriptors.")

    for descriptor in descriptors:
        os.set_inheritable(descriptor, False)

    with socket.socket(fileno=args.channel_fd) as channel:
        serve_audio(
            channel,
            shell_pidfd=args.shell_pidfd,
            expected_pid=args.peer_pid,
            expected_uid=args.peer_uid,
            expected_gid=args.peer_gid,
        )

    return 0
