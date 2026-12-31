"""Trusted side of the isolated desktop's opt-in AppTorv review session."""

import grp
import json
import os
import plistlib
import re
import subprocess
import tarfile

from nord_thor.authentication import verify_package
from nord_thor.system_install import INBOX, protected_input, validate_package_filename
from nord_thor.trust import load_system_policy

from .publisher import protected_directory
from .software_catalog import DIGEST, MAX_MESSAGE_BYTES


def display_metadata(package, identifier):
    """Use only bounded text from the signed bundle. Never unpack the payload."""
    with tarfile.open(package, "r:") as archive:
        entries = [member for member in archive if re.fullmatch(
            r"payload/[^/]+\.app/Contents/Info\.plist", member.name)]
        if len(entries) != 1 or not entries[0].isfile() or entries[0].size > 65536:
            raise ValueError("Expected one native application manifest.")
        with archive.extractfile(entries[0]) as stream:
            info = plistlib.loads(stream.read())
    if not isinstance(info, dict) or info.get("TypewriterID") != identifier:
        raise ValueError("Application does not match the signed package.")
    name = info.get("CFBundleDisplayName")
    summary = info.get("TypewriterSummary", "")
    if (not isinstance(name, str) or not name.strip() or len(name) > 128
            or not isinstance(summary, str) or len(summary) > 512
            or not (name + summary).isprintable()):
        raise ValueError("Invalid application description.")
    return name, summary


def verify_offer(filename, publisher, digest):
    """Apply the same protected input and publisher checks as Thor's installer."""
    validate_package_filename(filename)
    if not DIGEST.fullmatch(digest):
        raise ValueError("Invalid catalog artifact.")
    for directory in INBOX.parent.parents:
        protected_directory(directory, 0)
    for directory in (INBOX.parent, INBOX):
        protected_directory(directory, 0, private=True)
    package = protected_input(INBOX / filename)
    before = package.stat()
    report = load_system_policy().require(verify_package(
        package, protected_input(INBOX / (filename + ".sig")),
        protected_input(INBOX / "publisher.pem"), publisher, "x86_64",
    ))
    manifest = report["manifest"]
    if (report["artifactSha256"] != digest or manifest["type"] != "application"
            or len(manifest["applications"]) != 1 or manifest["architecture"] != "x86_64"):
        raise ValueError("Expected one pinned native application.")
    identifier, = manifest["applications"]
    name, summary = display_metadata(package, identifier)
    after = package.stat()
    if not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns:
        raise ValueError("Package changed during verification.")
    return {
        "id": identifier, "name": name, "summary": summary, "artifact": digest,
        "version": manifest["version"], "publisher": publisher,
        "dependencies": manifest["dependencies"], "package": manifest["package"],
    }


def enqueue(account, filename, publisher):
    """Heimdall authenticates the actual requester using the socket peer UID."""
    from installation_requests import pending_requests

    group = grp.getgrnam("nord-app-request").gr_gid
    output = subprocess.check_output(
        ["/usr/bin/heimdall", "request-installation", filename, "--publisher", publisher],
        cwd="/", stdin=subprocess.DEVNULL, timeout=15,
        user=account.pw_uid, group=account.pw_gid, extra_groups=[group],
        env=dict(PATH="/usr/sbin:/usr/bin:/sbin:/bin", LANG="C", HOME=account.pw_dir,
                 USER=account.pw_name, LOGNAME=account.pw_name),
    )
    record = json.loads(output)
    identifier = record.get("request")
    if (not isinstance(identifier, str) or not re.fullmatch("[a-f0-9]{32}", identifier)
            or record.get("package") != filename or record.get("publisher") != publisher
            or record.get("uid") != account.pw_uid or record.get("state") != "pending"
            or record.get("installationAuthorized") is not False):
        raise ValueError("Unexpected Heimdall installation request.")
    # Treat the unprivileged client's output as a hint. Check it against
    # Heimdall's protected queue before delegating the administrator identity.
    if record not in pending_requests():
        raise ValueError("Heimdall did not confirm the pending request.")
    return identifier


class CatalogReview:
    """Offer only launcher-selected packages and delegate one specific request."""

    def __init__(self, candidates):
        if not 1 <= len(candidates) <= 16:
            raise ValueError("Expected 1 to 16 local applications.")
        self.candidates = {}
        offers = []
        for filename, publisher, digest in candidates:
            if digest in self.candidates:
                raise ValueError("Duplicate catalog artifact.")
            offer = verify_offer(filename, publisher, digest)
            self.candidates[digest] = (filename, publisher, offer)
            offers.append(offer)
        self.data = json.dumps(offers).encode("utf-8")
        if len(self.data) > MAX_MESSAGE_BYTES - 2048:
            raise ValueError("Catalog exceeded the session response limit.")

    def select(self, channel, account):
        # No user-supplied path, publisher, account or queue ID is accepted.
        message = channel.recv(65).decode("ascii")
        if message not in self.candidates:
            raise ValueError("Unknown package selection.")
        filename, publisher, offer = self.candidates[message]
        if verify_offer(filename, publisher, message) != offer:
            raise ValueError("The selected package has changed.")
        identifier = enqueue(account, filename, publisher)
        channel.sendall(b"pending")
        return identifier
