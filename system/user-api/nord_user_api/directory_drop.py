"""Independent directory snapshots for mediated User Space drops."""

import os
import stat

from .resource_grants import ResourcePermissionError


DIRECTORY_FLAGS = (
    os.O_RDONLY
    | os.O_DIRECTORY
    | os.O_NOFOLLOW
    | os.O_CLOEXEC
)

FILE_FLAGS = (
    os.O_RDONLY
    | os.O_NOFOLLOW
    | os.O_CLOEXEC
    | os.O_NONBLOCK
)

MAX_ENTRIES = 4096
MAX_DEPTH = 32
MAX_BYTES = 512 * 1024 * 1024
# Bound logical size even when a large sample library shares its data extents.
MAX_REFLINK_BYTES = 128 * 1024 ** 3


def copy_directory_snapshot(source, destination, *, reflink=False):
    """Recreate an authorized directory without exporting its originals."""

    from .document_writeback import copy_document, file_version

    root = os.fstat(source)

    if not stat.S_ISDIR(root.st_mode):
        raise ResourcePermissionError("Directory required.")

    byte_limit = MAX_REFLINK_BYTES if reflink else MAX_BYTES
    entries = 0
    total_bytes = 0

    def visit(descriptor, output, depth):
        nonlocal entries, total_bytes

        if depth > MAX_DEPTH:
            raise ResourcePermissionError(
                "Directory exceeds maximum snapshot depth."
            )

        initial = os.fstat(descriptor)
        output.mkdir(mode=0o700)

        with os.scandir(descriptor) as listing:
            for entry in listing:
                entries += 1

                if entries > MAX_ENTRIES:
                    raise ResourcePermissionError(
                        "Directory exceeds snapshot entry limit."
                    )

                name = entry.name

                if name.startswith("."):
                    continue

                info = entry.stat(follow_symlinks=False)

                if info.st_dev != root.st_dev:
                    continue

                if stat.S_ISDIR(info.st_mode):
                    child = os.open(
                        name,
                        DIRECTORY_FLAGS,
                        dir_fd=descriptor,
                    )

                    try:
                        opened = os.fstat(child)

                        if (
                            opened.st_dev,
                            opened.st_ino,
                        ) != (info.st_dev, info.st_ino):
                            raise ResourcePermissionError(
                                "Directory changed during selection."
                            )

                        visit(child, output / name, depth + 1)

                    finally:
                        os.close(child)

                    continue

                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or info.st_mode & (
                        0o111 | stat.S_ISUID | stat.S_ISGID
                    )
                ):
                    continue

                child = os.open(
                    name,
                    FILE_FLAGS,
                    dir_fd=descriptor,
                )

                try:
                    opened = os.fstat(child)

                    if file_version(opened) != file_version(info):
                        raise ResourcePermissionError(
                            "File changed during directory selection."
                        )

                    if "security.capability" in os.listxattr(child):
                        continue

                    total_bytes += opened.st_size

                    if total_bytes > byte_limit:
                        raise ResourcePermissionError(
                            "Directory exceeds snapshot size limit."
                        )

                    with (output / name).open("xb") as stream:
                        os.fchmod(stream.fileno(), 0o600)

                        copy_document(
                            child,
                            stream,
                            opened,
                            "File changed during directory copying.",
                            reflink=reflink,
                        )

                        stream.flush()
                        os.fsync(stream.fileno())

                finally:
                    os.close(child)

        if file_version(initial) != file_version(os.fstat(descriptor)):
            raise ResourcePermissionError(
                "Directory changed during snapshot creation."
            )

    visit(source, destination, 0)
