"""Only for Forge's disposable, offline desktop copy. No packages or credentials."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

SOURCE = Path("/run/nord-forge")
RESULT = Path("/etc/systemd/system/.nord-forge-result")


def require(value, message):
    if not value:
        raise ValueError(message)


def main():
    require(os.geteuid() == 0 and Path.cwd() == SOURCE and not SOURCE.is_symlink()
            and SOURCE.stat().st_uid == 0 and not SOURCE.stat().st_mode & 0o077,
            "Expected private Forge service")
    require({f.name for f in SOURCE.iterdir()} == {"managed_guest.py", "appspace_guest.py", "plan.json",
            "nord-wayland", "nord-isolated-session.py"}, "Unexpected preview media")
    cmdline = Path("/proc/cmdline").read_text().split()
    plan = json.loads((SOURCE / "plan.json").read_bytes())
    require(plan["phase"] == "dependency-review"
            and [arg for arg in cmdline if arg.startswith("nord.forge=")] == ["nord.forge=dependency-review"]
            and "systemd.mask=nord-development-desktop.service" in cmdline
            and "systemd.wants=nord-forge-operation.service" in cmdline
            and re.fullmatch("[a-f0-9]{64}", plan["nonce"]), "Unexpected preview boot")
    sys.path.insert(0, str(SOURCE))
    from appspace_guest import mounted
    mounted(Path("/ApplicationSpace"), "vdc", plan["volume"])
    binary = SOURCE / "nord-wayland"
    target = Path("/usr/bin/nord-wayland")
    require(stat.S_ISREG(target.lstat().st_mode) and target.stat().st_uid == 0
            and hashlib.sha256(binary.read_bytes()).hexdigest() == plan["binary"], "Unexpected compositor")
    # Keep the guest's launcher path and all other installed services untouched.
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / target.name
        shutil.copyfile(binary, staged)
        staged.chmod(0o755)
        os.replace(staged, target)
    os.umask(0o022)
    subprocess.run([sys.executable, "-IBu", SOURCE / "nord-isolated-session.py",
                    "--dependency-preview", "--no-gallery"], stdin=subprocess.DEVNULL,
                   cwd="/", check=True, timeout=320)
    with RESULT.open("x") as output:
        output.write(f"dependency-review {plan['nonce']}\n")
    os.sync()


if __name__ == "__main__":
    main()
