#!/usr/bin/python3
"""Private authentication authority for an isolated desktop session."""

import array
import os
import pwd
import socket
import subprocess
import sys
import time


HELPER = "/usr/bin/nord-session-authenticate-fd"


def serve(uid, channel):
    if os.geteuid() != 0 or uid <= 0:
        raise RuntimeError("Invalid session authority")

    account = pwd.getpwuid(uid)

    if account.pw_dir != f"/UserSpace/Home/{account.pw_name}":
        raise RuntimeError("Invalid desktop account")

    if channel.family != socket.AF_UNIX:
        raise RuntimeError("Invalid authentication channel")

    if channel.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_SEQPACKET:
        raise RuntimeError("Invalid authentication transport")

    descriptor_size = array.array("i").itemsize

    while True:
        descriptors = array.array("i")

        message, ancillary, flags, _ = channel.recvmsg(
            16,
            socket.CMSG_SPACE(descriptor_size),
            socket.MSG_CMSG_CLOEXEC,
        )

        valid = not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)

        for level, kind, data in ancillary:
            if level != socket.SOL_SOCKET or kind != socket.SCM_RIGHTS:
                valid = False
                continue

            usable = len(data) - len(data) % descriptor_size
            descriptors.frombytes(data[:usable])

        try:
            if not message:
                return

            approved = False

            if valid and message == b"AUTH" and len(descriptors) == 1:
                fd = descriptors[0]

                try:
                    current = pwd.getpwuid(uid)

                    if current.pw_name == account.pw_name and current.pw_dir == account.pw_dir:
                        result = subprocess.run(
                            [HELPER, account.pw_name, str(fd)],
                            pass_fds=(fd,),
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            cwd="/",
                            env={"PATH": "/usr/bin:/bin", "LANG": "C"},
                            timeout=125,
                            check=False,
                        )

                        current = pwd.getpwuid(uid)

                        approved = (
                            result.returncode == 0
                            and current.pw_uid == uid
                            and current.pw_name == account.pw_name
                            and current.pw_dir == account.pw_dir
                        )

                except (OSError, KeyError, subprocess.TimeoutExpired):
                    approved = False

            if not approved:
                time.sleep(2)

            channel.sendall(b"OK" if approved else b"DENIED")

        finally:
            for fd in descriptors:
                os.close(fd)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(1)

    with socket.socket(fileno=int(sys.argv[2])) as channel:
        serve(int(sys.argv[1]), channel)
