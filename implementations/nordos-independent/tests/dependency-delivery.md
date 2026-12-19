# Offline native library delivery

Forge install accepts signed x86_64 NordOS applications with exact library
dependencies. Thor resolves the graph from signed manifests and the guest's
verified inventory. Each missing library must have an adjacent detached
signature named by adding .sig to the archive path. Give its expected SHA-256
with a repeated --library option. Keep library archives outside the directory
containing the application, its signature and publisher.pem.

The target generation needs a paired Btrfs Application Space, a current
dependency-aware Thor, User API, Heimdall and protected compositor, and a
separate PAM administrator. The guest policy must already grant the selected
publisher and key the application and each library through explicit scoped
grants. The normal installation command never adds grants. This implementation
does not fetch network packages or change the standalone enrollment workflow.

## Inspect the graph

Use independent trusted digest values. For an application with one missing
library run this from the Forge workspace.

    ./forge install "$APP_DIR" --publisher "$PUBLISHER" \
        --sha256 "$APP_SHA256" --publisher-key-sha256 "$KEY_SHA256" \
        --library "$LIBRARY_PATH" "$LIBRARY_SHA256" --check-only

For a second application whose libraries are already present, omit all
--library options. Each option supplies one archive and one digest.
The library key and publisher must match the application. A missing version,
conflicting artifact, unsupported library, unrelated input, missing grant or
damaged retained object aborts the operation. The check validates dependency
resolution on a private copy. It grants no installation authority. The printed
install and reuse actions describe the proposed plan.

## Persistent operation

To perform an installation, replace --check-only with --admin and the separate
administrator's name. Review Install and Publish independently. Forge removes
the temporary library inputs, verifies the publication and user pointer, and
reboots with no package media. The managed workflow promotes the new generation
only after successful verification. Use forge rollback to select the previous
generation.

## Disposable regression trial

Run the supplied launcher with --trial as a normal Fedora user. It uses only
private copies of the saved trial. Type create depcheck when the terminal asks.
Set a fresh throwaway password twice. At the ready prompt press Enter. Review
probe-editor and probe-library v1 from forge-probe and use the temporary
password for both Install and Publish. Each prompt expires after 90 seconds.

The temporary fixture grants only the signed probe identities. After a reboot
without package inputs, Forge verifies the confined editor, the signed objects,
the library lock, the .nord pointer and a shared Btrfs extent. A final automatic
boot runs the same check as forge install --check-only for probe-viewer with
only the second app, its detached signature and the public key. It must resolve
probe-library v1 from the authenticated store. Viewer is never installed by this
check. The host checks both filesystems and discards the copies. The launcher
applies source changes only after all checks pass. No deployment is included.

Use --check for portable host tests only. After applying, rerun the trial with

    NORD_VM_ROOT="$(cat VMs/NordOS/appspace-forge.path)" ./forge test-dependency-pam
