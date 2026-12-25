"""Linux filesystem adapter for application catalog invalidation."""

import ctypes
import errno
import os
import struct
from pathlib import Path


IN_ATTRIB = 0x00000004
IN_CLOSE_WRITE = 0x00000008
IN_MOVED_FROM = 0x00000040
IN_MOVED_TO = 0x00000080
IN_CREATE = 0x00000100
IN_DELETE = 0x00000200
IN_DELETE_SELF = 0x00000400
IN_MOVE_SELF = 0x00000800
IN_Q_OVERFLOW = 0x00004000
IN_IGNORED = 0x00008000
IN_ONLYDIR = 0x01000000
IN_DONT_FOLLOW = 0x02000000

WATCH_MASK = (
    IN_ATTRIB
    | IN_CLOSE_WRITE
    | IN_MOVED_FROM
    | IN_MOVED_TO
    | IN_CREATE
    | IN_DELETE
    | IN_DELETE_SELF
    | IN_MOVE_SELF
    | IN_ONLYDIR
    | IN_DONT_FOLLOW
)

EVENT = struct.Struct("iIII")

LIBC = ctypes.CDLL(None, use_errno=True)

LIBC.inotify_init1.argtypes = [ctypes.c_int]
LIBC.inotify_init1.restype = ctypes.c_int

LIBC.inotify_add_watch.argtypes = [
    ctypes.c_int,
    ctypes.c_char_p,
    ctypes.c_uint32,
]
LIBC.inotify_add_watch.restype = ctypes.c_int


class CatalogWatch:
    """Observe invalidations without interpreting application files."""

    def __init__(self, home, catalog_directory):
        self.home = Path(home)
        self.catalog = Path(catalog_directory)

        if not self.home.is_absolute():
            raise ValueError("Invalid user home.")

        if not self.catalog.is_absolute():
            raise ValueError("Invalid catalog directory.")

        self.fd = -1
        self.watches = {}

        self.rebuild()

    def rebuild(self):
        self.close()

        self.fd = LIBC.inotify_init1(
            os.O_NONBLOCK | os.O_CLOEXEC
        )

        if self.fd < 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))

        try:
            self.attach(self.home, "home")
            self.attach(self.home / "Applications", "registrations")
            self.attach(self.home / "Games", "registrations")
            self.attach(self.catalog.parent, "catalog-parent")
            self.attach(self.catalog, "catalog")
        except Exception:
            self.close()
            raise

    def attach(self, path, role):
        descriptor = LIBC.inotify_add_watch(
            self.fd,
            os.fsencode(path),
            WATCH_MASK,
        )

        if descriptor < 0:
            error = ctypes.get_errno()

            if error in (
                errno.ENOENT,
                errno.ENOTDIR,
                errno.ELOOP,
            ):
                return

            raise OSError(error, os.strerror(error), str(path))

        self.watches.setdefault(descriptor, set()).add(role)

    def changed(self):
        """Drain a bounded batch and report catalog invalidation."""
        invalidated = False
        rebuild = False

        for _ in range(8):
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                break

            offset = 0

            while offset < len(data):
                descriptor, mask, _, length = EVENT.unpack_from(
                    data, offset
                )

                offset += EVENT.size

                name = os.fsdecode(
                    data[offset:offset + length].split(b"\0", 1)[0]
                )

                offset += length

                if mask & IN_Q_OVERFLOW:
                    invalidated = True
                    rebuild = True
                    continue

                roles = self.watches.get(descriptor, set())

                if mask & (
                    IN_DELETE_SELF | IN_MOVE_SELF | IN_IGNORED
                ):
                    invalidated = True
                    rebuild = True
                    continue

                if "home" in roles and name in {
                    "Applications", "Games"
                }:
                    invalidated = True
                    rebuild = True

                if (
                    "catalog-parent" in roles
                    and name == self.catalog.name
                ):
                    invalidated = True
                    rebuild = True

                if "catalog" in roles and name == "revision":
                    invalidated = True

                if "registrations" in roles and name.endswith(
                    (".nord", ".app")
                ):
                    invalidated = True

        if rebuild:
            self.rebuild()

        return invalidated

    def close(self):
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

        self.watches.clear()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
