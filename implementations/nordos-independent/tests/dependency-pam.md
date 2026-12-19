# Authorize a signed native dependency through Heimdall

Run the supplied launcher as your regular Fedora user in an interactive terminal.
Close the saved trial VM first. Use the --check option for portable host tests.
The --trial option also requires the paired Btrfs trial, SDK, host C++20 compiler
and desktop build environment. Keep the terminal private and avoid recording it.

1. After the host tests and compositor build, the guest prompts in the terminal.
   Type `create depcheck` and enter a new throwaway password twice. This creates
   a non-login administrator only on an offline disk copy. Never reuse a password.
2. Press Enter at the ready prompt to begin the timed QEMU review.
3. Check **Install** for probe-editor and probe-library v1 from forge-probe.
   Review all pages using Next or Page Down. At the password field, type the
   temporary depcheck password and press Enter.
4. Review **Publish** for the same app and dependency and authorize it the same
   way. Each prompt expires after 90 seconds. Escape cancels the trial.
5. Let Forge reboot automatically and wait for its final verification. Share only
   the result or an error with any private information removed.

The host generates a fresh signing key. Only the signed pair and public key
accompany the selected runtime files to the guest. The private disk gets scoped
trust grants limited to the two probe apps, their library and the test key.
The ordinary unprivileged requester submits through Heimdall. The protected
compositor and PAM handle both approvals. An existing depcheck account, fixture
publisher, conflicting package or pending user request stops the trial.

Before either graphical approval the requester verifies that it can load the
native launch modules. Forge passes the probe source to an isolated Python
interpreter on standard input after dropping privileges. The root-owned
transfer directory stays private. This check does not run the app.

The first reboot after installation carries verification helpers only. Forge checks the signed objects,
reconstructed publication, dependency lock, separate files with shared extents,
User API discovery and the non-executable pointer. A confined probe must load
the intended library from its own /app and report version 1 as the requesting user.
A final check-only boot supplies the signed viewer without library archives and
requires the stored library. See dependency-delivery.md for the transfer format.
The test never promotes a disk. It leaves application data, passwords, grants
and test software on the discarded copies. Host regression tests have a log.
The interactive console runs directly in the terminal.

The launcher backs up and applies the Forge source changes after success.
An interrupted or failed VM trial leaves the checkout alone. Once applied,
repeat the disposable trial from ~/Development with

    NORD_VM_ROOT="$(cat VMs/NordOS/appspace-forge.path)" ./forge test-dependency-pam

This covers the development fixture and native x86_64 path. It does not enable
network downloads or deploy a VM.
