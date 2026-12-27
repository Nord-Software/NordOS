"""Read-only Linux system battery monitoring."""

from pathlib import Path

from ..api import KernelAPIError


def _read(device, attribute):
    try:
        return (device / attribute).read_text().strip()
    except (OSError, UnicodeError):
        return None


def _number(device, attribute):
    try:
        value = int(_read(device, attribute))
        return value if value >= 0 else None
    except (TypeError, ValueError):
        return None


def _remaining(device, status):
    if status not in ("charging", "discharging"):
        return None

    direct = (
        "time_to_full_now" if status == "charging"
        else "time_to_empty_now"
    )

    seconds = _number(device, direct)

    if seconds is not None and seconds > 0:
        return seconds

    for amount, capacity, rate in (
        ("energy_now", "energy_full", "power_now"),
        ("charge_now", "charge_full", "current_now"),
    ):
        now = _number(device, amount)
        full = _number(device, capacity)
        speed = _number(device, rate)

        if now is None or not speed:
            continue

        if status == "charging":
            if full is None or full < now:
                continue
            now = full - now

        return now * 3600 // speed

    return None


def battery_state(root=Path("/sys/class/power_supply")):
    """Return system batteries and external power availability."""

    batteries = []
    external_power = []

    try:
        devices = sorted(root.iterdir())
    except OSError as error:
        raise KernelAPIError(
            "Power supply information unavailable."
        ) from error

    for device in devices:
        kind = _read(device, "type")
        scope = _read(device, "scope")

        if scope == "Device":
            continue

        if kind != "Battery":
            online = _number(device, "online")
            if kind is not None and online in (0, 1):
                external_power.append(bool(online))
            continue

        if _number(device, "present") == 0:
            continue

        status = (_read(device, "status") or "unknown").lower()
        status = status.replace(" ", "_")

        if status not in (
            "charging", "discharging", "full",
            "not_charging", "unknown",
        ):
            status = "unknown"

        percentage = _number(device, "capacity")

        if percentage is not None and percentage > 100:
            percentage = None

        batteries.append({
            "id": device.name,
            "percentage": percentage,
            "status": status,
            "remaining_seconds": _remaining(device, status),
        })

    return {
        "external_power": (
            any(external_power) if external_power else None
        ),
        "batteries": batteries,
    }
