# Review native dependencies in the protected compositor

Run the supplied bundle as your normal Fedora user. Use --check for portable
regression tests only. The --trial option also requires the existing SDK,
a host C++20 compiler, and the saved Btrfs desktop trial.

Forge builds a fresh nord-wayland in a temporary directory. It boots an
offline, disposable copy of the recorded root and Application Space disks
with the new compositor and launcher. The sample contains eight libraries.
It does not install software, authenticate anyone, or promote a disk.

1. Look for **Install preview / Dummy input only**. Review the four new
   and four reused libraries with Next or Page Down. On the last page
   enter 1234 using the top number row. Press Enter or click Test authorization.
2. On **Publish preview**, press Escape to test cancellation.
3. Each dialog times out after 90 seconds. Never enter a real password.
   If either result is unexpected, the trial fails without applying the patches.

The compositor signals readiness to the isolated launcher once the initial
display configuration has completed and at least one output is available.
A queued follow-up probe keeps the launcher waiting. Startup still times out
after 30 seconds. A live cancellation remains final. The trial never resubmits
a declined request. The log should show “Authorization display ready” before
“Private authorization request displayed”.

At 640 × 480 the application, publisher and version appear at the start of
the paged review. The header, page buttons and input controls remain visible.
At larger sizes the identity stays above the list when space permits.

The installer verifies the guest completion record and checks the disks.
It backs up and applies the source edits only on success. The printed report
directory contains the build and test log. No deployment or Git staging occurs.

To repeat the preview after applying, run from ~/Development

    NORD_VM_ROOT="$(cat VMs/NordOS/appspace-forge.path)" ./forge test-dependency-review

## Scope

Thor describes the reviewed application package and all exact native x86_64
libraries, including reuse decisions and SHA-256 digests. Publish must match
the same approved graph and receipt. The protected version 3 exchange binds
replies to the challenge nonce, digest and operation. The compositor checks
field limits and must draw each page before accepting submission. Incomplete
or unrenderable reviews fail closed. Single-package requests retain version 2.

The standalone preview exchanges synthetic data on a separate channel with
no credential descriptor. Tests also exercise the real request encoder and
native parser, with simulated authentication. A real PAM session and a full
graphical deployment remain to be verified separately. The regular Forge
install transport still accepts a single standalone application archive.
