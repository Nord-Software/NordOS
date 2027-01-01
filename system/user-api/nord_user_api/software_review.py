"""Verify local AppTorv offers and submit a single protected review."""

import grp
import json
import os
import plistlib
import pwd
import re
import subprocess
import tarfile

from nord_thor.authentication import verify_package
from nord_thor.inventory import PackageInventory
from nord_thor.package import unique_object, valid_identifier
from nord_thor.system_install import INBOX, protected_input, validate_package_filename
from nord_thor.trust import load_system_policy

from .publisher import protected_directory, verify_published
from .software_catalog import DIGEST, MAX_MESSAGE_BYTES, STORE_ID, STORE_PAYLOAD


CATALOG_NAME = "apptorv-catalog.json"
MAX_CATALOG_BYTES = 32 * 1024


def protected_store():
    for directory in INBOX.parent.parents:
        protected_directory(directory, 0)
    for directory in (INBOX.parent, INBOX):
        protected_directory(directory, 0, private=True)


def read_catalog(account):
    # There is no implicit discovery of other files in the Thor inbox.
    protected_store()
    path = INBOX.parent / CATALOG_NAME
    info = protected_input(path).lstat()
    if info.st_mode & 0o177 or info.st_size > MAX_CATALOG_BYTES:
        raise ValueError("Expected a private bounded software catalog.")
    data = json.loads(path.read_bytes(), object_pairs_hook=unique_object)
    if (not isinstance(data, dict) or set(data) != {
            "formatVersion", "user", "uid", "admin", "adminUid", "key", "offers"}
            or type(data["formatVersion"]) is not int or data["formatVersion"] != 1
            or data["user"] != account.pw_name or type(data["uid"]) is not int
            or data["uid"] != account.pw_uid or type(data["adminUid"]) is not int
            or not isinstance(data["admin"], str)
            or not re.fullmatch("[a-z][a-z0-9_-]{0,30}", data["admin"])
            or not isinstance(data["key"], str) or not DIGEST.fullmatch(data["key"])
            or not isinstance(data["offers"], list) or not 1 <= len(data["offers"]) <= 16):
        raise ValueError("Invalid software catalog or desktop identity.")
    admin = pwd.getpwnam(data["admin"])
    if (admin.pw_uid != data["adminUid"] or admin.pw_uid in (0, account.pw_uid)
            or admin.pw_name != data["admin"]):
        raise ValueError("Catalog administrator changed.")
    for entry in data["offers"]:
        if (not isinstance(entry, list) or len(entry) != 3
                or not all(isinstance(field, str) for field in entry)
                or not valid_identifier(entry[1]) or not DIGEST.fullmatch(entry[2])):
            raise ValueError("Invalid catalog entry.")
        validate_package_filename(entry[0])
    return data


def persistent_state(report):
    manifest = report["manifest"]
    app, = manifest["applications"]
    if (manifest["environment"] != "nordos" or manifest["dependencies"] or app == STORE_ID):
        raise ValueError("Expected a standalone native application other than AppTorv.")
    bundle = STORE_PAYLOAD.parent / f"published-{app}.app"
    rows = PackageInventory(INBOX.parent / "inventory.sqlite3").installed(manifest["package"])
    if not rows and not os.path.lexists(bundle):
        return "available"
    if (len(rows) == 1 and all(rows[0].get(k) == report[k] for k in
            ("manifest", "artifactSha256", "publisherKeySha256"))
            and os.path.lexists(bundle) and verify_published(bundle)["identity"]["id"] == app):
        return "published"
    # Never offer a version replacement or repair as a fresh installation.
    return "unavailable"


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


def verify_offer(filename, publisher, digest, key=None):
    """Apply the same protected input and publisher checks as Thor's installer."""
    validate_package_filename(filename)
    if not DIGEST.fullmatch(digest):
        raise ValueError("Invalid catalog artifact.")
    protected_store()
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
    offer = {
        "id": identifier, "name": name, "summary": summary, "artifact": digest,
        "version": manifest["version"], "publisher": publisher,
        "dependencies": manifest["dependencies"], "package": manifest["package"],
    }
    if key is not None:
        if report["publisherKeySha256"] != key:
            raise ValueError("Catalog publisher key changed.")
        offer["state"] = persistent_state(report)
    return offer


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

    def __init__(self, candidates, *, key=None):
        self.key = key
        if not 1 <= len(candidates) <= 16:
            raise ValueError("Expected 1 to 16 local applications.")
        self.candidates = {}
        offers = []
        for filename, publisher, digest in candidates:
            if digest in self.candidates:
                raise ValueError("Duplicate catalog artifact.")
            offer = verify_offer(filename, publisher, digest, key)
            if key is not None and any(row["id"] == offer["id"] or row["package"] == offer["package"]
                                       for row in offers):
                raise ValueError("Duplicate catalog application or package.")
            self.candidates[digest] = (filename, publisher, offer)
            offers.append(offer)
        self.data = json.dumps(offers).encode("utf-8")
        if len(self.data) > MAX_MESSAGE_BYTES - 2048:
            raise ValueError("Catalog exceeded the session response limit.")

    def has_available(self):
        return any(offer.get("state", "available") == "available"
                   for _, _, offer in self.candidates.values())

    def select(self, channel, account):
        # No user-supplied path, publisher, account or queue ID is accepted.
        message = channel.recv(65).decode("ascii")
        if message not in self.candidates:
            raise ValueError("Unknown package selection.")
        filename, publisher, offer = self.candidates[message]
        if (offer.get("state", "available") != "available"
                or verify_offer(filename, publisher, message, self.key) != offer):
            raise ValueError("The selected package has changed.")
        identifier = enqueue(account, filename, publisher)
        channel.sendall(b"pending")
        return identifier
