"""Session-local software offers. No package paths or approval channel enter the app."""

import json
import re
import socket
import threading
from pathlib import Path

from .large_requests import MAX_MESSAGE_BYTES


STORE_ID = "nord-software"
STORE_PAYLOAD = Path("/ApplicationSpace/NordOS/Applications/published-nord-software.app")
DIGEST = re.compile(r"[a-f0-9]{64}")


def catalog_for_launch(api, app, payload):
    # Called only after the native backend has verified the published bundle.
    if (app["id"] == STORE_ID and app["environment"] == "nordos"
            and payload == STORE_PAYLOAD):
        return getattr(api, "software_catalog", None)
    return None


class SoftwareCatalog:
    """One managed review at a time, shared by all AppTorv windows in the session."""

    def __init__(self, channel):
        self.channel = channel
        self.lock = threading.Lock()
        self.selected = None
        self.state = "available"
        self.channel.settimeout(5)
        data = self.channel.recv(MAX_MESSAGE_BYTES + 1)
        if len(data) > MAX_MESSAGE_BYTES:
            raise ValueError("Oversized software catalog.")
        self.entries = json.loads(data)
        if not isinstance(self.entries, list) or not self.entries:
            raise ValueError("Missing software catalog.")
        self.channel.setblocking(False)

    def _refresh(self):
        if self.state not in ("submitting", "pending"):
            return
        try:
            message = self.channel.recv(32)
        except BlockingIOError:
            return
        except OSError:
            message = b""
        if message == b"pending" and self.state == "submitting":
            self.state = "pending"
        elif message == b"published" and self.state == "pending":
            self.state = "published"
        else:
            self.state = "failed"

    def list_offers(self, discover=None):
        visible = set()
        if discover is not None and any(item.get("state") == "published" for item in self.entries):
            visible = {(app["id"], app["version"]) for app in discover()
                       if app["environment"] == "nordos" and app["runtime_available"]
                       and app["status"] == "installed"}
        with self.lock:
            self._refresh()
            offers = []
            for item in self.entries:
                state = item.get("state", "available")
                if state == "published" and (item["id"], item["version"]) not in visible:
                    state = "unavailable"
                if state == "available":
                    state = self.state if self.selected in (None, item["artifact"]) else "unavailable"
                offers.append(dict(item, state=state))
            return offers

    def request_install(self, artifact):
        if not isinstance(artifact, str) or not DIGEST.fullmatch(artifact):
            raise ValueError("Invalid package selection.")
        with self.lock:
            if self.selected or not any(item["artifact"] == artifact
                                        and item.get("state", "available") == "available"
                                        for item in self.entries):
                raise ValueError("Package unavailable for review.")
            if self.channel.send(artifact.encode("ascii")) != 64:
                raise OSError("Incomplete software request.")
            self.selected = artifact
            self.state = "submitting"
            return {"state": self.state}
