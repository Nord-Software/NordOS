# Two protected installations using one signed library

Use the launcher with --trial from your regular Fedora terminal. It requires
the previous signed delivery changes and the saved Btrfs Application Space
trial. Close that VM first. The original trial stays available. All booted
disks are offline copies. Use --check for host tests only.

1. In the terminal, type `create depcheck` at the prompt. Choose a new
   throwaway password twice. Keep it private and do not record the terminal.
2. Press Enter at the ready prompt. Review **probe-editor** from forge-probe
   and **probe-library** v1. Install should show **1 new** and **0 reused**.
   Review every page and use the temporary password on both Install and Publish.
3. Let the editor verification reboot finish. Return to the Fedora terminal.
   Press Enter at the second ready prompt.
4. Review **probe-viewer** from the same publisher. Install must show
   **0 new** and **1 reused**, with the same library digest printed by Forge.
   If the details differ, press Escape. Otherwise use the same temporary
   password for Install and Publish. Each review has a 90-second timeout.
5. Wait for the final reboot and disk checks. No further input is needed.

The editor receives the library archive during its installation. The viewer
receives only its own signed package, its detached signature, the public key
and the normal verification helpers. No additional grants, library inputs or
approval shortcuts are added for the viewer.

The final verification boot carries only the plan and Python helpers. Forge
revalidates both installed publications and their user pointers, checks one
library record and the original archive and library inodes, compares both
dependency locks and requires a Btrfs extent shared across three distinct
files. The unprivileged requester relaunches the editor and launches the
viewer in confinement. Both must load the private library under /app and
report v1 through distinct application data directories.

The launcher backs up and applies Forge source changes only on success. It
never deploys the trial desktops or stages or commits source changes. The
temporary account, publisher grants, installations and probe data are
discarded with the copies. After applying, rerun from ~/Development with

    NORD_VM_ROOT="$(cat VMs/NordOS/appspace-forge.path)" ./forge test-dependency-pam --install-viewer

Omitting --install-viewer retains the shorter test that only resolves the
viewer. This test exercises local signed packages and does not fetch from
a network repository.
