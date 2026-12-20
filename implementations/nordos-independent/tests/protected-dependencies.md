# Protected native dependencies

Thor now resolves a signed NordOS x86_64 application's exact native library versions
through the protected administrative installer. The regular Heimdall console path
delegates to this installer. Each console decision covers the complete reviewed
plan or the publication digest and dependency lock. The protected compositor uses
a separate version 3 request for dependency transactions. See dependency-review.md
for the graphical preview and its verification limits.

## Package and trust contract

An administrator supplies the usual app archive, its detached signature and
publisher.pem in /ApplicationSpace/NordOS/System/Installation/Thor/Inbox.
Only missing dependencies are read from the following private layout.

    Inbox/Libraries/<package>/<version>/x86_64.npkg
    Inbox/Libraries/<package>/<version>/x86_64.npkg.sig

Directories in this library hierarchy are root-owned with mode 0700. Input files
are root-owned regular files with one link and no group or other write access.
The app and libraries use one publisher and signing key. The existing trust policy
must explicitly grant the library package names to that key with type library and
an empty applications list. Legacy grants cannot authorize shared libraries. There
is no enrollment, repository download, system-wide search path or library fallback.

The resolver follows only signed edges. It checks the inventory first, verifies
retained objects before committing and checks the exact graph again before publication.
Native libraries use a flat lib/ layout with distinct ELF shared-object filenames.
Use a RUNPATH of $ORIGIN/../Runtime/Dependencies/lib in Contents/MacOS/launch and
$ORIGIN for dependent shared objects. Clones require FICLONE throughout publication.
The protected dependency staging directory is temporary. Committed objects remain
available after a declined publication or app removal. To retry a declined publication,
request the same app again. App removal compares the reconstructed publication with
the installed digest and preserves other apps, library versions and private user data.
This trial does not reclaim unused libraries or update apps in place.
Explicit, authorized reclamation is covered separately by the
[reclamation integration test](test_forge_dependency_reclamation.py)
and the `--reclaim-unused` option in `./forge test-dependency-pam --help`.
This is not automatic garbage collection.

## Verification

Run the bundle with --check for portable tests without applying any patches.
On Fedora, --trial runs the host checks with native reflinks and confinement,
then runs Forge against the recorded Btrfs trial in VMs/NordOS/appspace-forge.path.
The zip applies source changes only after the two disposable boots and disk checks pass.
After installation the same VM test can be repeated under ~/Development with

    NORD_VM_ROOT="$(cat VMs/NordOS/appspace-forge.path)" ./forge test-protected-dependencies

The guest runs the real system installer, publisher and removal transaction on
private disk copies. A test-only approval provider accepts the generated signed
fixtures in order. Its private Thor inventory and publisher policy exist only in the
clones. The test uses the system catalog on those copies and a fresh unprivileged
home. It checks sharing with FIEMAP, verifies the reboot without package media,
removes Editor, checks its saved data and launches Viewer and Next again.
It does not exercise the interactive PAM dialog or deploy the changed sources.
For the dependency-aware forge install transport and a separate PAM trial,
see dependency-delivery.md.
