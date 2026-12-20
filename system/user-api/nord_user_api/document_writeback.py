"""Write back an authorized document from a private session copy."""

import fcntl
import os
import stat
import tempfile

from dataclasses import dataclass
from pathlib import Path

from .file_transfer import selected_file
from .publication import clone_into
from .resource_grants import ResourcePermissionError


def file_version(info):
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
        info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
    )


def copy_document(source, output, initial, conflict, *, reflink=False):
    """Populate a fresh file. A required reflink must never become a byte copy."""
    if reflink:
        destination = output.fileno()
        target = os.fstat(destination)
        if (not stat.S_ISREG(initial.st_mode) or not stat.S_ISREG(target.st_mode)
                or initial.st_dev != target.st_dev or initial.st_ino == target.st_ino
                or target.st_nlink != 1 or target.st_size):
            raise ResourcePermissionError("Expected a new file on the same User Space volume.")
        if file_version(os.fstat(source)) != file_version(initial):
            raise ResourcePermissionError(conflict)
        if initial.st_size:
            try:
                clone_into(source, destination)
            except OSError as error:
                raise ResourcePermissionError("User Space reflink failed.") from error
        if os.fstat(destination).st_size != initial.st_size:
            raise ResourcePermissionError("Incomplete User Space reflink.")
    else:
        _copy_bytes(source, output, initial.st_size, conflict)

    if file_version(os.fstat(source)) != file_version(initial):
        raise ResourcePermissionError(conflict)


def _copy_bytes(source, output, size, conflict):
    offset = 0
    while offset < size:
        chunk = os.pread(source, min(1024 * 1024, size - offset), offset)
        if not chunk:
            raise ResourcePermissionError(conflict)
        remaining = memoryview(chunk)
        while remaining:
            written = output.write(remaining)
            if not written:
                raise OSError("Could not write the document.")
            remaining = remaining[written:]
        offset += len(chunk)


def preserve_metadata(source, destination, info):
    output_info = os.fstat(destination)
    if (output_info.st_uid, output_info.st_gid) != (info.st_uid, info.st_gid):
        os.fchown(destination, info.st_uid, info.st_gid)
    os.fchmod(destination, stat.S_IMODE(info.st_mode))
    source_attrs = set(os.listxattr(source))
    destination_attrs = set(os.listxattr(destination))
    for name in destination_attrs - source_attrs:
        os.removexattr(destination, name)
    for name in source_attrs:
        value = os.getxattr(source, name)
        if name not in destination_attrs or os.getxattr(destination, name) != value:
            os.setxattr(destination, name, value)
    os.utime(destination, ns=(info.st_atime_ns, os.fstat(destination).st_mtime_ns))


@dataclass
class DocumentTarget:
    home: Path
    path: Path
    directory_identity: tuple[int, int]
    version: tuple[int, ...]

    @classmethod
    def capture(cls, home, path, file_fd, directory_fd):
        directory = os.fstat(directory_fd)
        return cls(
            home, path, (directory.st_dev, directory.st_ino),
            file_version(os.fstat(file_fd)),
        )

    def _check_original(self, file_fd, directory_fd):
        directory = os.fstat(directory_fd)
        info = os.fstat(file_fd)
        if (
            (directory.st_dev, directory.st_ino) != self.directory_identity
            or file_version(info) != self.version
        ):
            raise ResourcePermissionError("The original document changed in User Space.")
        return info

    def commit(self, working_copy, *, reflink=False):
        try:
            with selected_file(self.path, self.home) as (original, directory):
                try:
                    fcntl.flock(
                        directory,
                        fcntl.LOCK_EX | fcntl.LOCK_NB,
                    )
                    fcntl.flock(original, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise ResourcePermissionError(
                        "Another document operation is in progress. Try again."
                    ) from error

                info = self._check_original(original, directory)
                if (
                    info.st_mode & (0o111 | stat.S_ISUID | stat.S_ISGID)
                    or "security.capability" in os.listxattr(original)
                ):
                    raise ResourcePermissionError(
                        "Executable or privileged files cannot be saved through User Space."
                    )
                if info.st_nlink != 1:
                    raise ResourcePermissionError("The document has multiple hard links.")
                if not os.access(
                    self.path.name, os.W_OK, dir_fd=directory,
                    effective_ids=True, follow_symlinks=False,
                ):
                    raise ResourcePermissionError("The original document is read-only.")

                self._replace_from_copy(working_copy, original, directory, info, reflink=reflink)

        except OSError as error:
            raise ResourcePermissionError(
                "The original or working copy is unavailable, or the save failed."
            ) from error

    def _replace_from_copy(self, working_copy, original, directory, info, *, reflink):
        with tempfile.TemporaryDirectory(
            prefix=".nord-save-", dir=f"/proc/self/fd/{directory}"
        ) as scratch:
            staged = Path(scratch) / "document"
            copy_fd = os.open(working_copy, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                copy_info = os.fstat(copy_fd)
                if not stat.S_ISREG(copy_info.st_mode):
                    raise ResourcePermissionError("The working copy is not a regular file.")
                with staged.open("x+b") as output:
                    copy_document(
                        copy_fd, output, copy_info,
                        "The working copy changed during the save. Try again.",
                        reflink=reflink,
                    )
                    output.flush()
                    preserve_metadata(original, output.fileno(), info)
                    os.fsync(output.fileno())
                    current_copy = os.stat(working_copy, follow_symlinks=False)
                    if file_version(current_copy) != file_version(copy_info):
                        raise ResourcePermissionError(
                            "The working copy changed during the save. Try again."
                        )
                    with selected_file(self.path, self.home) as (current, parent):
                        self._check_original(current, parent)
                        os.replace(staged, self.path.name, dst_dir_fd=directory)
                    self.version = file_version(os.fstat(output.fileno()))
                    try:
                        os.fsync(directory)
                    except OSError as error:
                        raise ResourcePermissionError(
                            "The document was replaced, but the directory could not be synced."
                        ) from error
            finally:
                os.close(copy_fd)
