#!/usr/bin/env python3
"""Provision the native package inventory in a foundation image."""

import os
import stat
import sys
from pathlib import Path


def initialize(root):
    root = root.resolve(strict=True)

    if root == Path("/"):
        raise ValueError("Refusing to modify host filesystem")

    system = root / "ApplicationSpace/NordOS/System"
    store = system / "Installation/Thor"

    if store.resolve(strict=True) != store:
        raise ValueError("Unsafe inventory store path")

    sys.path.insert(0, str(system / "Libraries/thor"))

    from nord_thor.inventory import PackageInventory

    inventory = PackageInventory(store / "inventory.sqlite3")

    if not os.path.lexists(inventory.path):
        if any((store / "objects").iterdir()):
            raise ValueError("Missing inventory with existing objects")

        for name in ("removal-pending", "reclamation-pending"):
            if os.path.lexists(store / name):
                raise ValueError("Pending transaction without inventory")

        inventory.initialize()

    info = inventory.path.lstat()

    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_nlink != 1
    ):
        raise ValueError("Unsafe inventory file")

    records = inventory.installed()

    if records:
        raise ValueError("Foundation inventory must be empty")

    print("PASS: Native foundation inventory initialized.")


if __name__ == "__main__":
    initialize(Path(sys.argv[1]))
