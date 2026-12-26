"""Preserve development desktop identities during foundation replacement."""

import os
import re
from pathlib import Path
import stat
import tempfile


ACCOUNTS = {"nordtest", "nord-compositor", "root"}


def read_rows(path, width):
    rows = {}
    for line in path.read_text().splitlines():
        fields = line.split(":")
        if len(fields) != width or fields[0] in rows:
            raise ValueError(f"Invalid account database: {path.name}")
        rows[fields[0]] = fields
    return rows


def write_rows(path, rows):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0:
        raise ValueError(f"Unsafe account database: {path.name}")

    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as output:
            os.fchown(output.fileno(), info.st_uid, info.st_gid)
            os.fchmod(output.fileno(), stat.S_IMODE(info.st_mode))
            for fields in rows.values():
                output.write(":".join(fields) + "\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def preserved_accounts(old_users, old_groups):
    required = {"nordtest", "nord-compositor"}
    if not required <= old_users.keys():
        raise ValueError("Missing existing desktop accounts")

    if "nord-shell" in old_users:
        required.add("nord-shell")

    admin = old_groups.get("nord-admin")
    if admin is not None:
        gid = admin[2]
        members = set(filter(None, admin[3].split(",")))
        names = members | {
            name for name, row in old_users.items() if row[3] == gid
        }

        for name in names:
            row = old_users.get(name)
            memberships = {
                group[2] for group in old_groups.values()
                if name in group[3].split(",")
            }
            if (
                row is None
                or not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", name)
                or name in ACCOUNTS or name == "nobody" or name.startswith("nord-")
                or gid == "0" or row[2] == "0"
                or row[3] != gid
                or row[5:7] != ["/nonexistent", "/usr/sbin/nologin"]
                or memberships - {gid}
                or sum(user[2] == row[2] for user in old_users.values()) != 1
            ):
                raise ValueError(f"Unsupported administrator identity: {name}")
            required.add(name)

    return required


def merge(source, target):
    old_users = read_rows(source / "passwd", 7)
    old_groups = read_rows(source / "group", 4)
    old_shadow = read_rows(source / "shadow", 9)

    users = read_rows(target / "passwd", 7)
    groups = read_rows(target / "group", 4)
    shadow = read_rows(target / "shadow", 9)

    required = preserved_accounts(old_users, old_groups)
    preserved = required | {"root"}

    # Do not silently discard additional interactive accounts.
    for name, row in old_users.items():
        if row[5].startswith("/UserSpace/") and name not in preserved:
            raise ValueError("Additional user migration is not supported")

    for name, row in old_groups.items():
        members = set(filter(None, row[3].split(",")))
        primary = any(
            old_users[user][3] == row[2]
            for user in required
        )

        if not (
            primary
            or members.intersection(required)
            or name in {"nord-admin", "nord-app-request"}
        ):
            continue

        if any(
            other != name and entry[2] == row[2]
            for other, entry in groups.items()
        ):
            raise ValueError(f"Group ID collision: {name}")

        if name in groups:
            if groups[name][2] != row[2]:
                raise ValueError(f"Group ID changed: {name}")
            existing = set(filter(None, groups[name][3].split(",")))
            groups[name][3] = ",".join(sorted(existing | (members & preserved)))
        else:
            if members - preserved - users.keys():
                raise ValueError(f"Unknown group members: {name}")
            groups[name] = row.copy()

    for name in required:
        row = old_users[name]

        if any(
            other != name and entry[2] == row[2]
            for other, entry in users.items()
        ):
            raise ValueError(f"User ID collision: {name}")

        if name in users and users[name][2:4] != row[2:4]:
            raise ValueError(f"Account identity changed: {name}")

        users[name] = row.copy()

    for name in preserved:
        shadow[name] = old_shadow[name].copy()

    write_rows(target / "group", groups)
    write_rows(target / "passwd", users)
    write_rows(target / "shadow", shadow)


if __name__ == "__main__":
    import sys

    merge(Path(sys.argv[1]), Path("/etc"))
    print("PASS: Existing NordOS account identities preserved")
