"""Supervisor-managed trusted User API service entry point."""

import argparse
import os
import select
import socket

from .api import UserAPI
from .native_authorizer import NativeAuthorizer
from .system_service import SystemService
from .system_session import configure_channel


def main():
    parser = argparse.ArgumentParser(
        prog="nord-system-user-api"
    )

    parser.add_argument("--channel-fd", type=int, required=True)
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

    if min(descriptors) < 3 or len(set(descriptors)) != 2:
        parser.error("Invalid inherited descriptors.")

    for descriptor in descriptors:
        os.set_inheritable(descriptor, False)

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
            )

            service.serve(
                channel,
                session_alive=session_alive,
            )
    finally:
        os.close(args.shell_pidfd)

    return 0 if service.shutdown_complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
