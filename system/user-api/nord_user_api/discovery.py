"""NordOS application discovery and pointer reconciliation."""

import configparser
import fcntl
import json
import os
import plistlib
import re
import shlex
import stat
import sys
import tempfile

from pathlib import Path

from .api import UserAPI
from .notifications import notify_catalog
from .backends import BackendError
from .publisher import sync_directory
from .runtime import private_directory


IDENTIFIER = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
)

SYSTEM_APPLICATIONS = (
    ("cutefish-terminal", "Terminal",
     "utilities-terminal"),
    ("cutefish-filemanager", "Files",
     "system-file-manager"),
    ("cutefish-settings", "Settings",
     "preferences-system"),
    ("cutefish-app-center", "App Center",
     "system-software-install"),
    ("cutefish-preview", "Preview",
     "image-viewer"),
    ("cutefish-screenshot", "Screenshot",
     "accessories-screenshot"),
)


# Explicitly trusted native service activation commands.
# Never populated from arbitrary desktop entries.
NATIVE_SERVICE_LAUNCHERS = {
    "cutefish-screenshot": (
        "/usr/bin/dbus-send",
        (
            "--session",
            "--type=method_call",
            "--dest=org.cutefish.Screenshot",
            "/Screenshot",
            "org.cutefish.Screenshot.startCaptureMode",
        ),
    ),
}

BLOCKED_EXECUTABLES = {
    "sh", "bash", "dash", "zsh", "fish",
    "sudo", "su", "pkexec", "env",
    "python", "python3", "systemctl",
    "dbus-send", "busctl"
}


def atomic_write(path, content, mode=0o644):
    """Replace metadata atomically."""

    path = Path(path)

    fd, temporary = tempfile.mkstemp(
        prefix=".nord-discovery-",
        dir=path.parent
    )

    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())

        os.replace(temporary, path)
        sync_directory(path.parent)

    finally:
        Path(temporary).unlink(missing_ok=True)


def read_desktop(path):
    """Read application metadata without executing it."""

    parser = configparser.ConfigParser(
        interpolation=None,
        strict=False
    )

    parser.optionxform = str

    try:
        parser.read_string(
            Path(path).read_text(encoding="utf-8")
        )

        entry = parser["Desktop Entry"]

        if entry.get("Type") != "Application":
            return None

        for key in ("Hidden", "NoDisplay", "Terminal"):
            if entry.get(key, "").lower() == "true":
                return None

        if not entry.get("Name") or not entry.get("Exec"):
            return None

        return dict(entry)

    except (
        OSError, UnicodeError,
        configparser.Error, KeyError
    ):
        return None


def desktop_command(entry):
    """Support straightforward graphical desktop commands."""

    try:
        tokens = shlex.split(entry["Exec"])
    except (ValueError, KeyError):
        return None

    if not tokens:
        return None

    executable = tokens[0]

    if Path(executable).name in BLOCKED_EXECUTABLES:
        return None

    if not re.fullmatch(
        r"[A-Za-z0-9_./+-]+", executable
    ):
        return None

    if "/" in executable and not executable.startswith("/"):
        return None

    if ".." in Path(executable).parts:
        return None

    arguments = []

    for token in tokens[1:]:
        if token in (
            "%f", "%F", "%u", "%U",
            "%i", "%c", "%k"
        ):
            continue

        token = token.replace("%%", "\x01")

        if "%" in token:
            return None

        arguments.append(token.replace("\x01", "%"))

    return executable, arguments


def installed_catalog(api):
    """Consume the same verified catalog as the User API."""

    return {
        identifier: record
        for identifier, record
        in api.installed_applications().items()
        if record["runtime_available"]
    }


def runtime_executable(backend, root, executable):
    """Resolve a program inside a protected Linux runtime."""

    candidates = (
        [executable] if executable.startswith("/")
        else [
            f"/usr/local/bin/{executable}",
            f"/usr/bin/{executable}",
            f"/bin/{executable}"
        ]
    )

    for candidate in candidates:
        try:
            target = (
                root / candidate.lstrip("/")
            ).resolve(strict=True)

            if not target.is_relative_to(root):
                continue

            backend._verify_protected_path(target)

            if os.access(target, os.X_OK):
                return candidate

        except (OSError, BackendError, RuntimeError):
            continue

    return None


def runtime_icon(root, backend, icon):
    """Find a runtime-provided icon usable by Nord Toolkit."""

    if not icon:
        return "application-x-executable"

    candidates = []

    if icon.startswith("/"):
        candidates.append(root / icon.lstrip("/"))

    elif re.fullmatch(r"[A-Za-z0-9._-]+", icon):
        for extension in ("png", "svg", "xpm"):
            candidates.append(
                root / f"usr/share/pixmaps/{icon}.{extension}"
            )

            for size in (
                "256x256", "scalable", "128x128",
                "64x64", "48x48", "32x32"
            ):
                candidates.append(
                    root / "usr/share/icons/hicolor"
                    / size / "apps"
                    / f"{icon}.{extension}"
                )

    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)

            if resolved.is_relative_to(root):
                backend._verify_protected_path(resolved)
                return str(resolved)

        except (OSError, BackendError, RuntimeError):
            continue

    return (
        icon
        if re.fullmatch(r"[A-Za-z0-9._-]+", icon)
        else "application-x-executable"
    )


def register(backend, identifier, name, environment,
             source, icon, runtime=None, launcher=None,
             launcher_arguments=None):
    """Create protected metadata for a discovered application."""

    if not IDENTIFIER.fullmatch(identifier):
        raise ValueError("Invalid application identifier.")

    payload = backend.applications / f"{identifier}.app"

    backend._verify_protected_path(
        backend.applications, directory=True
    )

    payload.mkdir(mode=0o755, exist_ok=True)
    backend._verify_protected_path(payload, directory=True)

    contents = payload / "Contents"
    contents.mkdir(mode=0o755, exist_ok=True)
    backend._verify_protected_path(contents, directory=True)

    manifest = contents / "Info.plist"

    if manifest.exists() or manifest.is_symlink():
        backend._verify_protected_path(manifest)

        previous = plistlib.loads(manifest.read_bytes())

        if previous.get("NordDiscoverySource") != source:
            return False

    data = {
        "CFBundleDisplayName": name,
        "CFBundleIdentifier": identifier,
        "CFBundlePackageType": "APPL",
        "TypewriterID": identifier,
        "TypewriterExecution": {
            "environment": environment,
            "architecture": "amd64"
        },
        "NordOSPayload": str(payload),
        "NordDiscoverySource": source,
        "NordApplicationIcon": icon,
        "NordDesktopId": (
            f"nord-preview-{identifier}"
            if identifier in ("chatgpt", "firefox")
            else identifier
        ),
    }

    if runtime is not None:
        data["NordLinuxRuntime"] = runtime

    if launcher is not None:
        directory = contents / "MacOS"
        directory.mkdir(mode=0o755, exist_ok=True)

        backend._verify_protected_path(
            directory, directory=True
        )

        command = shlex.quote(launcher)

        if launcher_arguments is None:
            command += ' "$@"'
        else:
            # Service activation uses a fixed command and does
            # not accept additional caller-supplied arguments.
            command = shlex.join(
                [launcher, *launcher_arguments]
            )

        atomic_write(
            directory / "launch",
            ("#!/bin/sh\nexec " + command + "\n").encode(),
            mode=0o755
        )

    encoded = plistlib.dumps(data)

    if manifest.exists() and manifest.read_bytes() == encoded:
        return False

    atomic_write(manifest, encoded)

    print(f"Registered: {name} ({identifier})")

    return True


def host_executable(path):
    """Validate an explicitly supported preview desktop component."""

    try:
        target = Path(path).resolve(strict=True)

        if not target.is_file():
            return False

        for candidate in (target, *target.parents):
            info = candidate.lstat()

            if (
                info.st_uid != 0
                or info.st_mode & 0o022
            ):
                return False

        return os.access(target, os.X_OK)

    except OSError:
        return False


def discover_native(api, catalog):
    backend = api.backends["nordos"]

    for identifier, name, icon in SYSTEM_APPLICATIONS:
        executable = f"/usr/bin/{identifier}"

        if not host_executable(executable):
            continue

        existing = catalog.get(identifier)

        if existing:
            manifest = (
                Path(existing["payload"])
                / "Contents/Info.plist"
            )

            data = plistlib.loads(manifest.read_bytes())

            if data.get("NordDiscoverySource") != (
                f"preview-native:{identifier}"
            ):
                continue

        launch_options = {"launcher": executable}

        service = NATIVE_SERVICE_LAUNCHERS.get(identifier)

        if service is not None:
            launcher, arguments = service

            if not host_executable(launcher):
                continue

            launch_options = {
                "launcher": launcher,
                "launcher_arguments": arguments,
            }

        register(
            backend,
            identifier,
            name,
            "nordos",
            f"preview-native:{identifier}",
            icon,
            **launch_options
        )


def discover_linux(api, catalog):
    backend = api.backends["linux"]

    for runtime in ("Debian", "Arch"):
        root = backend.runtimes / runtime
        directory = root / "usr/share/applications"

        try:
            backend._verify_protected_path(
                directory, directory=True
            )
        except (OSError, BackendError):
            continue

        for desktop in sorted(directory.glob("*.desktop")):
            try:
                backend._verify_protected_path(desktop)

                entry = read_desktop(desktop)

                if entry is None:
                    continue

                command = desktop_command(entry)

                if command is None:
                    print(f"Unsupported launcher: {desktop.name}")
                    continue

                executable, arguments = command

                executable = runtime_executable(
                    backend, root, executable
                )

                if executable is None:
                    continue

                identifier = (
                    f"linux.{runtime.lower()}.{desktop.stem}"
                )

                # Preserve existing preview identities and
                # persistent application data.
                special = (
                    runtime == "Debian"
                    and executable in (
                        "/usr/bin/chatgpt",
                        "/usr/bin/firefox-esr"
                    )
                )

                if special:
                    identifier = (
                        "chatgpt"
                        if executable.endswith("/chatgpt")
                        else "firefox"
                    )

                    if identifier == "chatgpt":
                        arguments = [
                            "--ozone-platform=wayland",
                            "--disable-gpu"
                        ]

                existing = catalog.get(identifier)

                if existing:
                    manifest = (
                        Path(existing["payload"])
                        / "Contents/Info.plist"
                    )

                    data = plistlib.loads(
                        manifest.read_bytes()
                    )

                    if not data.get("NordDiscoverySource"):
                        continue

                duplicate = any(
                    app["id"] != identifier
                    and app.get("runtime") == runtime
                    and app.get("executable") == executable
                    for app in catalog.values()
                )

                if duplicate:
                    continue

                if not IDENTIFIER.fullmatch(identifier):
                    continue

                icon = runtime_icon(
                    root, backend, entry.get("Icon")
                )

                register(
                    backend,
                    identifier,
                    entry["Name"],
                    "linux",
                    f"{runtime}:{desktop.name}",
                    icon,
                    runtime={
                        "runtime": runtime,
                        "executable": executable,
                        "arguments": arguments,
                        "graphical": True,
                        "outbound": special,
                        "nested_userns": special,
                    }
                )

            except (
                OSError, BackendError, ValueError,
                TypeError, KeyError
            ) as error:
                print(f"Skipped {desktop.name}: {error}")


def migrate_preview_metadata(api, catalog):
    """Migrate presentation metadata for existing preview apps."""

    from .catalog import protected_icon

    for identifier in ("chatgpt", "firefox"):
        record = catalog.get(identifier)

        if not record or record.get("runtime") != "Debian":
            continue

        expected = (
            "/usr/bin/chatgpt"
            if identifier == "chatgpt"
            else "/usr/bin/firefox-esr"
        )

        if record.get("executable") != expected:
            continue

        payload = Path(record["payload"])
        manifest = payload / "Contents/Info.plist"

        backend = api.backends["linux"]

        backend._verify_protected_path(manifest)

        data = plistlib.loads(manifest.read_bytes())
        original = dict(data)

        data.setdefault(
            "NordDesktopId",
            f"nord-preview-{identifier}"
        )

        if identifier == "chatgpt":
            candidate = (
                backend.runtimes / "Debian"
                / "usr/lib/chatgpt/resources/icon-chatgpt.png"
            )

            icon = protected_icon(backend, candidate)

            if icon:
                data.setdefault(
                    "NordApplicationIcon", icon
                )

        if data != original:
            atomic_write(
                manifest, plistlib.dumps(data)
            )


def single_line(value):
    return " ".join(str(value).splitlines())


def publish_metadata(catalog):
    """Publish compatibility metadata for the current Toolkit.

    These entries cannot independently populate Nord Grid.
    A verified .nord pointer is still required.
    """

    directory = Path("/usr/local/share/applications")
    directory.mkdir(mode=0o755, parents=True, exist_ok=True)

    for identifier, app in catalog.items():
        names = (
            f"{identifier}.desktop",
            f"nord-preview-{identifier}.desktop"
        )

        destination = directory / names[0]

        if any(
            (Path("/usr/share/applications") / name).is_file()
            for name in names
        ):
            continue

        if destination.exists():
            existing = destination.read_text(
                errors="replace"
            )

            if "X-NordDiscovery=true" not in existing.splitlines():
                continue

        payload = Path(app["payload"])

        data = plistlib.loads(
            (payload / "Contents/Info.plist").read_bytes()
        )

        icon = data.get(
            "NordDiscoveryIcon",
            "application-x-executable"
        )

        bundle_icon = data.get("CFBundleIconFile", "")

        if bundle_icon and Path(bundle_icon).name == bundle_icon:
            resources = payload / "Contents/Resources"

            for candidate in (
                resources / bundle_icon,
                resources / f"{bundle_icon}.icns"
            ):
                if candidate.is_file():
                    icon = str(candidate)
                    break

        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={single_line(app['name'])}\n"
            f"Icon={single_line(icon)}\n"
            f"Exec=/usr/local/bin/nord-user-api launch {identifier}\n"
            "Terminal=false\n"
            "NoDisplay=true\n"
            "X-NordDiscovery=true\n"
        )

        if (
            not destination.exists()
            or destination.read_text() != content
        ):
            atomic_write(destination, content.encode())


def create_pointer(directory, identifier, name):
    """Create a pointer without overwriting user files."""

    name = re.sub(
        r'[^A-Za-z0-9 ._()-]', "_", name
    ).strip(" .")[:100] or identifier

    content = json.dumps({
        "format": 1,
        "application": identifier
    }, indent=4).encode() + b"\n"

    fd, temporary = tempfile.mkstemp(
        prefix=".pointer-",
        dir=directory
    )

    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
            os.fsync(stream.fileno())

        for index in range(100):
            suffix = "" if index == 0 else f" ({index})"

            destination = (
                directory / f"{name}{suffix}.nord"
            )

            try:
                os.link(temporary, destination)
                break
            except FileExistsError:
                continue
        else:
            raise RuntimeError("Unable to allocate pointer name.")

    finally:
        Path(temporary).unlink(missing_ok=True)

    # Persist the link before recording that the user has seen this app.
    sync_directory(directory)
    return destination


def provision(api, application_id=None, *, report=print):
    """Provision verified applications for the current user.

    Without an identity, reconcile newly installed applications.
    With an identity, provision only the explicitly requested
    application.
    """

    if application_id is not None and (
        not isinstance(application_id, str)
        or not IDENTIFIER.fullmatch(application_id)
    ):
        raise ValueError("Invalid application identity.")

    directory = api.home / "Applications"
    directory.mkdir(mode=0o755, exist_ok=True)

    info = directory.lstat()

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
    ):
        raise RuntimeError("Invalid Applications directory.")

    state = private_directory(
        api.home / ".nord-discovery"
    )
    # Both directories may have been created for a new desktop account.
    sync_directory(api.home)

    lock = os.open(
        state / "lock",
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
        0o600
    )

    try:
        fcntl.flock(lock, fcntl.LOCK_EX)

        history = state / "provisioned.json"

        if history.exists():
            seen = set(json.loads(history.read_text()))
        else:
            seen = set()

        catalog = installed_catalog(api)
        existing = api.applications()

        if application_id is not None:
            if application_id not in catalog:
                raise RuntimeError(
                    "Application is not installed or its "
                    "runtime is unavailable."
                )

            catalog = {
                application_id: catalog[application_id]
            }

            seen.update(set(existing) & set(catalog))
        else:
            seen.update(existing)

        created = []

        for identifier, app in sorted(catalog.items()):
            if identifier in existing:
                continue

            if application_id is None and identifier in seen:
                continue

            pointer = create_pointer(
                directory,
                identifier,
                app["name"]
            )

            seen.add(identifier)

            created.append(identifier)
            report(f"Created: {pointer.name}")

        atomic_write(
            history,
            json.dumps(sorted(seen), indent=4).encode(),
            mode=0o600
        )

        report(f"Verified installed applications: {len(catalog)}")
        report("Pointer reconciliation complete.")

        if application_id is not None:
            return {
                "application": application_id,
                "status": (
                    "provisioned"
                    if application_id in created
                    else "already_registered"
                ),
            }

        return {"created": created}

    finally:
        os.close(lock)


def unprovision(api, application_id):
    """Remove pointers to an explicitly uninstalled application.

    Run as the affected user, never as an administrative
    installation identity. Preserve documents and application data.
    """

    if (
        not isinstance(application_id, str)
        or not IDENTIFIER.fullmatch(application_id)
    ):
        raise ValueError("Invalid application identity.")

    from .trust import assert_application_caller

    assert_application_caller()

    state = private_directory(api.home / ".nord-discovery")

    lock = os.open(
        state / "lock",
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
        | os.O_NONBLOCK | os.O_CLOEXEC,
        0o600,
    )

    removed = 0

    try:
        info = os.fstat(lock)

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            raise RuntimeError("Invalid discovery lock.")

        fcntl.flock(lock, fcntl.LOCK_EX)

        if application_id in api.installed_applications():
            raise RuntimeError(
                "Application is still installed."
            )

        for category in ("Applications", "Games"):
            directory = api.home / category

            try:
                directory_fd = os.open(
                    directory,
                    os.O_RDONLY | os.O_DIRECTORY
                    | os.O_NOFOLLOW | os.O_CLOEXEC,
                )
            except FileNotFoundError:
                continue

            try:
                info = os.fstat(directory_fd)

                if info.st_uid != os.geteuid():
                    raise RuntimeError(
                        "Invalid application pointer directory."
                    )

                for name in sorted(os.listdir(directory_fd)):
                    if not name.endswith(".nord"):
                        continue

                    try:
                        before = os.stat(
                            name,
                            dir_fd=directory_fd,
                            follow_symlinks=False,
                        )

                        if (
                            not stat.S_ISREG(before.st_mode)
                            or before.st_uid != os.geteuid()
                            or before.st_nlink != 1
                            or before.st_mode & 0o7111
                            or before.st_size > 4096
                        ):
                            continue

                        fd = os.open(
                            name,
                            os.O_RDONLY | os.O_NOFOLLOW
                            | os.O_NONBLOCK | os.O_CLOEXEC,
                            dir_fd=directory_fd,
                        )

                        with os.fdopen(fd, "rb") as stream:
                            opened = os.fstat(stream.fileno())

                            if opened != before:
                                continue

                            raw = stream.read(4097)

                        if len(raw) > 4096:
                            continue

                        data = json.loads(raw)

                        if (
                            not isinstance(data, dict)
                            or set(data) != {
                                "format", "application"
                            }
                            or type(data["format"]) is not int
                            or data["format"] != 1
                            or data["application"] != application_id
                        ):
                            continue

                        current = os.stat(
                            name,
                            dir_fd=directory_fd,
                            follow_symlinks=False,
                        )

                        if current != opened:
                            continue

                        if application_id in api.installed_applications():
                            raise RuntimeError(
                                "Application was reinstalled."
                            )

                        os.unlink(name, dir_fd=directory_fd)
                        os.fsync(directory_fd)

                        removed += 1

                    except (FileNotFoundError, ValueError):
                        continue

            finally:
                os.close(directory_fd)

        return {
            "application": application_id,
            "status": "unprovisioned",
            "removed": removed,
        }

    finally:
        os.close(lock)


def main():
    os.umask(0o022)

    if sys.argv[1:] == ["--register"]:
        if os.geteuid() != 0:
            raise SystemExit("Registration requires system authority.")

        api = UserAPI()

        catalog = installed_catalog(api)

        discover_native(api, catalog)
        discover_linux(api, catalog)

        catalog = installed_catalog(api)

        migrate_preview_metadata(api, catalog)
        catalog = installed_catalog(api)

        publish_metadata(catalog)

        event = notify_catalog("discovery")

        print("Catalog revision:", event["revision"])

        print(f"Registered applications: {len(catalog)}")

    elif (
        len(sys.argv) in (2, 3)
        and sys.argv[1] == "--provision"
    ):
        if os.geteuid() == 0:
            raise SystemExit("Pointer provisioning must run as the user.")

        application_id = (
            sys.argv[2] if len(sys.argv) == 3 else None
        )

        provision(UserAPI(), application_id)

    else:
        raise SystemExit(
            "Usage: nord-application-discovery "
            "--register | --provision [application]"
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
