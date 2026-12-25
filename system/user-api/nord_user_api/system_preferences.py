"""Persistent preferences for authenticated system components."""

import os
import stat
import secrets
from contextlib import contextmanager
from pathlib import Path

from .catalog import valid_identifier

MAX_PINS = 256
MAX_CONFIG_BYTES = 65536
DEFAULT_PINS = ("nord-write",)


class PreferenceError(RuntimeError):
    pass


class DockPreferences:
    """Manage the active user's Dock configuration."""

    def __init__(self, home):
        self.home = Path(home)

        if not self.home.is_absolute():
            raise PreferenceError("Invalid user home.")

        self.path = self.home / ".config" / "nordos" / "dock.conf"

    @staticmethod
    def validate(pins):
        if not isinstance(pins, list) or len(pins) > MAX_PINS:
            raise PreferenceError("Invalid Dock preferences.")

        if any(
            not isinstance(pin, str)
            or not valid_identifier(pin)
            for pin in pins
        ):
            raise PreferenceError("Invalid application identifier.")

        if len(set(pins)) != len(pins):
            raise PreferenceError("Duplicate application identifier.")

    @contextmanager
    def directory(self, *, create=False):
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open("/", flags)

        try:
            for part in self.home.parts[1:]:
                if part in (".", ".."):
                    raise PreferenceError("Invalid home path.")

                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child

            self.verify_directory(fd)

            for part in (".config", "nordos"):
                if create:
                    try:
                        os.mkdir(part, mode=0o700, dir_fd=fd)
                    except FileExistsError:
                        pass

                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
                self.verify_directory(fd)

            yield fd

        finally:
            os.close(fd)

    @staticmethod
    def verify_directory(fd):
        info = os.fstat(fd)

        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o022
        ):
            raise PreferenceError("Unsafe preference directory.")

    @staticmethod
    def read_content(directory):
        try:
            fd = os.open(
                "dock.conf",
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory,
            )
        except FileNotFoundError:
            return ""

        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_nlink != 1
                or info.st_mode & 0o022
                or info.st_size > MAX_CONFIG_BYTES
            ):
                raise PreferenceError("Unsafe Dock configuration.")

            content = source.read(MAX_CONFIG_BYTES + 1)

        if len(content) > MAX_CONFIG_BYTES:
            raise PreferenceError("Dock configuration too large.")

        return content.decode("utf-8")

    @staticmethod
    def pin_lines(content):
        section = ""
        matches = []

        for index, line in enumerate(content.splitlines()):
            line = line.strip()

            if not line or line.startswith(("#", ";")):
                continue

            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1].lower()
                continue

            key, separator, value = line.partition("=")

            if (
                separator
                and section in ("", "general")
                and key.strip() == "PinnedApplications"
            ):
                matches.append((index, value.strip()))

        return matches

    def read(self):
        try:
            with self.directory() as directory:
                content = self.read_content(directory)
        except FileNotFoundError:
            return list(DEFAULT_PINS)

        matches = self.pin_lines(content)

        if not matches:
            return list(DEFAULT_PINS)

        raw = matches[-1][1]

        if raw == "@Invalid()":
            return []

        pins = [item.strip() for item in raw.split(",")]
        self.validate(pins)
        return pins

    def write(self, pins):
        self.validate(pins)

        raw = ", ".join(pins) if pins else "@Invalid()"
        entry = f"PinnedApplications={raw}"

        with self.directory(create=True) as directory:
            content = self.read_content(directory)
            lines = content.splitlines()
            matches = self.pin_lines(content)

            if matches:
                lines[matches[-1][0]] = entry

                for index, _ in reversed(matches[:-1]):
                    del lines[index]
            else:
                lines.extend(("", "[General]", entry))

            updated = ("\n".join(lines) + "\n").encode("utf-8")

            if len(updated) > MAX_CONFIG_BYTES:
                raise PreferenceError("Dock configuration too large.")

            temporary = ".dock-" + secrets.token_hex(16)

            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=directory,
            )

            try:
                with os.fdopen(fd, "wb") as output:
                    output.write(updated)
                    output.flush()
                    os.fsync(output.fileno())

                os.replace(
                    temporary,
                    "dock.conf",
                    src_dir_fd=directory,
                    dst_dir_fd=directory,
                )

                os.fsync(directory)

            finally:
                try:
                    os.unlink(temporary, dir_fd=directory)
                except FileNotFoundError:
                    pass

        return list(pins)
