"""Supervisor-managed trusted User API service entry point."""

import argparse
import ctypes
import os
import select
import socket

from .api import UserAPI
from .native_authorizer import NativeAuthorizer
from .system_capabilities import SHELL_CONTROLS
from .system_service import SystemService
from .system_session import configure_channel


PR_SET_DUMPABLE = 4


def main():
    parser = argparse.ArgumentParser(
        prog="nord-system-user-api"
    )

    parser.add_argument("--channel-fd", type=int, required=True)
    parser.add_argument("--controls", action="store_true")
    parser.add_argument("--audio-fd", type=int)
    parser.add_argument("--catalog-fd", type=int)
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

    if args.catalog_fd is not None:
        if args.controls:
            parser.error("Catalog access belongs to the application worker.")
        descriptors += (args.catalog_fd,)

    if args.audio_fd is not None:
        if not args.controls:
            parser.error("Hardware channels require the controls worker.")
        descriptors += (args.audio_fd,)

    if min(descriptors) < 3 or len(set(descriptors)) != len(descriptors):
        parser.error("Invalid inherited descriptors.")

    for descriptor in descriptors:
        os.set_inheritable(descriptor, False)

    audio_api = None
    if args.controls:
        # Only this process holds hardware capabilities. The session worker
        # must remain visible to the document portal under /proc/<pid>/root.
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
            parser.error("Cannot protect the controls worker.")

        if args.audio_fd is not None:
            from nord_kernel_api.audio_service import KernelAudioClient

            audio_api = KernelAudioClient(socket.socket(fileno=args.audio_fd))

    monitor = select.poll()
    monitor.register(
        args.shell_pidfd,
        select.POLLIN | select.POLLHUP | select.POLLERR,
    )

    def session_alive():
        return not monitor.poll(0)

    catalog = None
    if args.catalog_fd is not None:
        from .software_catalog import SoftwareCatalog

        catalog = SoftwareCatalog(socket.socket(fileno=args.catalog_fd))

    def api_factory():
        return UserAPI(authorizer=NativeAuthorizer(), software_catalog=catalog)

    try:
        with socket.socket(fileno=args.channel_fd) as channel:
            configure_channel(channel)

            service = SystemService(
                None if args.controls else api_factory,
                SHELL_CONTROLS if args.controls else "nord-shell",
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

        if catalog is not None:
            catalog.channel.close()
        os.close(args.shell_pidfd)

    return 0 if service.shutdown_complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
