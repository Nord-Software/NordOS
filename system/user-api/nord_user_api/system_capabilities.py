"""Capability policy for authenticated system components.

Authentication belongs to the trusted session transport.
A component identifier alone does not establish authority.
"""

from types import MappingProxyType


BATTERY_OPERATIONS = frozenset({
    "battery.state.read",
})


NETWORK_OPERATIONS = frozenset({
    "network.state.read",
})


BLUETOOTH_OPERATIONS = frozenset({
    "bluetooth.state.read",
})


STATUS_OPERATIONS = BATTERY_OPERATIONS | NETWORK_OPERATIONS | BLUETOOTH_OPERATIONS


AUDIO_OPERATIONS = frozenset({
    "audio.output.read",
    "audio.output.volume.set",
    "audio.output.mute.set",
})


# The supervisor chooses the role for each authenticated Shell socket.
# Privileged controls never share an endpoint with app and document requests.
SHELL_CONTROLS = "nord-shell-controls"


SYSTEM_CAPABILITIES = MappingProxyType({
    "nord-shell": frozenset({
        "applications.discover",
        "documents.discover",
        "applications.launch",
        "preferences.dock.read",
        "preferences.dock.write",
    }),
    SHELL_CONTROLS: AUDIO_OPERATIONS | STATUS_OPERATIONS,
})


def component_allows(component, capability):
    """Evaluate policy for an already authenticated component."""
    if not isinstance(component, str):
        return False

    if not isinstance(capability, str):
        return False

    return capability in SYSTEM_CAPABILITIES.get(
        component, frozenset()
    )
