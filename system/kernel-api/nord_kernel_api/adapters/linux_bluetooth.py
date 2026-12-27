"""Local controller count and aggregate power, without discovery or pairing."""

import re
import stat
import subprocess
import time
from pathlib import Path

from ..api import KernelAPIError


def _powered(controller, timeout):
    # Only a fixed Adapter1 property on an existing controller. Never start
    # BlueZ just to render the pill, and never enumerate paired devices.
    try:
        reply = subprocess.run(
            [
                "/usr/bin/busctl", "--system", "--no-pager",
                "--auto-start=no", "--allow-interactive-authorization=no",
                "--timeout=500ms", "call", "org.bluez",
                f"/org/bluez/{controller}",
                "org.freedesktop.DBus.Properties", "Get",
                "ss", "org.bluez.Adapter1", "Powered",
            ],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env={"LC_ALL": "C"},
            timeout=timeout, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    return {b"v b true": True, b"v b false": False}.get(reply.stdout.strip())


def bluetooth_state(root=Path("/sys/class/bluetooth")):
    """Power is true if any adapter is on, false only if all are known off."""
    try:
        controllers = []
        for item in sorted(root.iterdir()):
            if not re.fullmatch(r"hci(?:0|[1-9][0-9]{0,4})", item.name):
                continue
            if int(item.name[3:]) > 65535:
                continue
            try:
                if stat.S_ISDIR(item.stat().st_mode):
                    controllers.append(item.name)
            except FileNotFoundError:
                continue  # Controller removed during enumeration.
    except FileNotFoundError as error:
        if root.parent.is_dir():
            # A kernel with no Bluetooth class cannot report an adapter count.
            return {"adapters": None, "powered": None}
        raise KernelAPIError("Bluetooth information unavailable.") from error
    except OSError as error:
        raise KernelAPIError("Bluetooth information unavailable.") from error

    # Stay well inside the Shell's five-second request deadline. Limit the
    # number of subprocesses even if a host supplies many virtual controllers.
    powered = False if controllers and len(controllers) <= 8 else None
    deadline = time.monotonic() + 1.5
    for controller in controllers[:8]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            powered = None
            break
        value = _powered(controller, min(remaining, 0.75))
        if value is True:
            powered = True
            break
        if value is None:
            powered = None

    return {"adapters": len(controllers), "powered": powered}
