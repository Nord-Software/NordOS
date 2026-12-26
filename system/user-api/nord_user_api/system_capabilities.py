"""Capability policy for authenticated system components.

Authentication belongs to the trusted session transport.
A component identifier alone does not establish authority.
"""

from types import MappingProxyType


AUDIO_OPERATIONS = frozenset({
    "audio.output.read",
    "audio.output.volume.set",
    "audio.output.mute.set",
})


SYSTEM_CAPABILITIES = MappingProxyType({
    "nord-shell": frozenset({
        "applications.discover",
        "documents.discover",
        "applications.launch",
        "preferences.dock.read",
        "preferences.dock.write",
        *AUDIO_OPERATIONS,
    }),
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
