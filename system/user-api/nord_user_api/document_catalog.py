"""Read-only User Space discovery for trusted system components."""

import os
import stat
from pathlib import Path

from .documents import component


class DocumentCatalog:
    LOCATIONS = ("Documents", "Pictures", "Music", "Videos")
    MAX_ENTRIES = 64
    MAX_SCANNED = 10000

    def __init__(self, home):
        self.home = Path(home)

    def discover(self):
        result = []

        flags = (
            os.O_RDONLY
            | os.O_DIRECTORY
            | os.O_NOFOLLOW
            | os.O_CLOEXEC
        )

        for location in self.LOCATIONS:
            entries = []

            try:
                directory = os.open(self.home / location, flags)
            except OSError:
                continue

            try:
                with os.scandir(directory) as listing:
                    for index, entry in enumerate(listing):
                        if index >= self.MAX_SCANNED:
                            break

                        try:
                            name = component(entry.name)
                            name.encode("utf-8", errors="strict")

                            info = entry.stat(
                                follow_symlinks=False
                            )

                            if not stat.S_ISREG(info.st_mode):
                                continue

                            entries.append({
                                "name": name,
                                "location": location,
                                "size": info.st_size,
                                "modified": info.st_mtime_ns,
                            })

                        except (ValueError, OSError):
                            continue
            finally:
                os.close(directory)

            entries.sort(
                key=lambda item: (
                    -item["modified"], item["name"]
                )
            )

            result.extend(entries[:self.MAX_ENTRIES])

        return result
