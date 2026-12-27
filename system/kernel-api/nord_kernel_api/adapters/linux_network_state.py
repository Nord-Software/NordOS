"""Report local Wi-Fi and Ethernet link state, without probing a network."""

from pathlib import Path

from ..api import KernelAPIError


# A usable link takes precedence when several adapters share a medium.
_PRIORITY = {"absent": 0, "down": 1, "unknown": 2, "dormant": 3, "up": 4}


def _medium(interface):
    # ARPHRD_ETHER includes ordinary Wi-Fi interfaces. Wireless netdevs
    # expose phy80211 even when wireless extensions are disabled.
    if (interface / "type").read_text(encoding="ascii").strip() != "1":
        return None
    for marker in ("phy80211", "wireless", "device"):
        try:
            (interface / marker).lstat()
        except FileNotFoundError:
            continue
        return "ethernet" if marker == "device" else "wifi"

    # Software bridges, veth pairs, VLANs and TAP interfaces have no device.
    return None


def _link(interface):
    try:
        state = (interface / "operstate").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return "unknown"
    if state in ("down", "lowerlayerdown"):
        return "down"
    if state in ("up", "dormant"):
        return state
    return "unknown"


def network_state(root=Path("/sys/class/net")):
    """Return only aggregate link state. No addresses or device identifiers."""
    result = {"wifi": "absent", "ethernet": "absent"}
    try:
        for interface in root.iterdir():
            try:
                medium = _medium(interface)
            except FileNotFoundError:
                # A network device may disappear during enumeration.
                continue
            if medium is None:
                continue
            state = _link(interface)
            if _PRIORITY[state] > _PRIORITY[result[medium]]:
                result[medium] = state
    except (OSError, UnicodeError) as exc:
        raise KernelAPIError("Network information unavailable.") from exc
    return result
