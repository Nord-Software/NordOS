"""Supervisor-managed trusted User API service entry point."""

import argparse
import ctypes
import os
import select
import socket

from nord_kernel_api.audio_service import KernelAudioClient

from .api import UserAPI
from .native_authorizer import NativeAuthorizer
from .system_service import SystemService
from .system_session import configure_channel


def main():
    parser = argparse.ArgumentParser(
        prog="nord-system-user-api"
    )

    parser.add_argument("--channel-fd", type=int, required=True)
    parser.add_argument("--audio-fd", type=int)
    parser.add_argument("--shell-pidfd", type=int, required=True)
    parser.add_argument("--shell-pid", type=int, required=True)
    parser.add_argument("--shell-uid", type=int, required=True)
    parser.add_argument("--shell-gid", type=int, required=True)

    args = parser.parse_args()

    if os.getuid() == 0 or os.geteuid() == 0:
        parser.error("System User API must not execute as root.")

    if min(args.shell_pid, args.shell_uid, args.shell_gid) <= 0:
        parser.error("Invalid system component identity.")

    if args.shell_uid == os.getuid():
        parser.error("Shell and User API identities must be distinct.")

    descriptors = (args.channel_fd, args.shell_pidfd)

    if args.audio_fd is not None:
        descriptors += (args.audio_fd,)

    if min(descriptors) < 3 or len(set(descriptors)) != len(descriptors):
        parser.error("Invalid inherited descriptors.")

    for descriptor in descriptors:
        os.set_inheritable(descriptor, False)

    audio_api = None

    if args.audio_fd is not None:
        libc = ctypes.CDLL(None, use_errno=True)

        # Protect the inherited capability from same-UID process inspection.
        if libc.prctl(4, 0, 0, 0, 0) != 0:
            os.close(args.audio_fd)
            print("WARNING: System audio channel protection unavailable.",
                  flush=True)
        else:
            audio_api = KernelAudioClient(
                socket.socket(fileno=args.audio_fd)
            )

    monitor = select.poll()
    monitor.register(
        args.shell_pidfd,
        select.POLLIN | select.POLLHUP | select.POLLERR,
    )

    def session_alive():
        return not monitor.poll(0)

    def api_factory():
        return UserAPI(authorizer=NativeAuthorizer())

    try:
        with socket.socket(fileno=args.channel_fd) as channel:
            configure_channel(channel)

            service = SystemService(
                api_factory,
                "nord-shell",
                expected_pid=args.shell_pid,
                expected_uid=args.shell_uid,
                expected_gid=args.shell_gid,
                audio_api=audio_api,
            )

            service.serve(
                channel,
                session_alive=session_alive,
            )
    finally:
        if audio_api is not None:
            audio_api.close()

        os.close(args.shell_pidfd)

    return 0 if service.shutdown_complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
