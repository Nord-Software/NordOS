# Installing a native application on a managed development desktop

The independent desktop runs as `nordtest`. It can submit an installation
request with the `nord-app-request` group. Keep it out of `nord-admin`.
A separate account supplies the two protected PAM approvals. The default
desktop, disposable tests and publisher trust policy keep their existing behavior.

## Check the guest first

Shut down the desktop and run these commands from the NordOS checkout.
Use a directory with one signed package, its adjacent `.npkg.sig`, and
`publisher.pem`. Supply independently verified SHA-256 values.

```bash
package=(/path/to/artifacts --publisher studio --sha256 "$ARTIFACT_SHA256"
         --publisher-key-sha256 "$PUBLISHER_KEY_SHA256")
./forge install "${package[@]}" --check-only
```

This boots a private copy, checks the installed Thor policy and rejects
existing packages, bundles and pointers. It needs no administrator and
discards the copy. A valid signature alone cannot grant publisher trust.
If the policy rejects the key or identities, stop and review the guest's
publisher policy separately. Neither command changes that policy.

## Review a new application key if the guest lacks a grant

Use this only on a managed development image whose policy and signing
key you have authenticated independently. A host operator who controls
the disk is the bootstrap authority. This command is separate from the
guest's installation requests and PAM approvals.

```bash
./forge enroll-publisher "${package[@]}" --policy-sha256 "$CURRENT_POLICY_SHA256"
```

This previews the grant on an offline copy. Use the hash of the raw
guest file at /ApplicationSpace/NordOS/System/Resources/Thor/publisher-trust.json
including its original whitespace. Review the key, publisher, package
and app ID. The grant covers future versions of this application.
A separate grant is required for each additional app. Existing package
or application ownership cannot be reassigned with this command.

If the new policy is appropriate, deploy the updated Thor, Heimdall and
launcher together. Record the reviewed SHA-256 from the preview.

```bash
./forge deploy --rebuild
./forge enroll-publisher "${package[@]}" --policy-sha256 "$CURRENT_POLICY_SHA256" \
    --approve-sha256 "$REVIEWED_POLICY_SHA256"
./forge install "${package[@]}" --check-only
```

Enrollment requires a terminal confirmation. Forge compares the deployed
Thor reader with the local reader, checks the original and proposed policy
hashes, and re-verifies the signed package in the guest. In a private boot
it checks the protected file, existing inventory and pending operations,
then atomically replaces the policy. It verifies the saved policy again
after reboot and checks the bytes offline before switching desktops.
The policy grants no installation approval. The pre-enrollment image
remains available through rollback until the next successful mutation.

Version 2 stores disjoint grants within a publisher. Each original
version 1 entry becomes a single grant with its original scope. New
application grants bind one key, one package and one application ID.
Keep the version 2 reader deployed on images with version 2 policies.
For a downgrade restore the matching earlier image.

## Set up the development VM once

Run `./forge deploy --rebuild` after updating the isolated launcher and
the sibling NordHeimdall checkout. This is a separate desktop deployment.
It uses both local checkouts, including development edits.
On a VM with the new launcher and reviewer already deployed, skip this step.

```bash
./forge configure-admin devadmin
```

Use a fresh name. The command refuses existing users and groups. In the
VM console type `create devadmin` and enter a unique password twice at
the guest's password prompts. The new non-root account uses the existing
`nord-admin` primary group, no home directory and a non-login shell.
The guest runs BusyBox adduser and passwd. The host never accepts a
password option. Setup checks the account, group membership and password
lock state after reboot. Actual PAM authentication happens during review.

## Install

```bash
./forge install "${package[@]}" --admin devadmin
./forge run
```

Review the selected administrator, application, version and publisher in
the protected QEMU prompts. Authenticate Install and Publish separately.
After automatic shutdown and verification, open the Dashboard to check the
app. Use `./forge run --gallery` for a session with the Toolkit Gallery.

The root launcher passes one immutable request ID and the selected
administrator UID to Heimdall over the trusted launch path. Apps can submit
only a package filename and publisher. Heimdall checks the desktop UID
against the queue, passes the administrator UID to Thor for PAM, records
the selected reviewer, and provisions the verified ID through the User API
under the requesting UID. No credentials or review descriptors reach
the pointer creation process. The general reviewer still supports the
original self-authorizing development fixtures.

Forge rechecks the installed inventory, authenticated payload, publication
receipt, User API discovery and a single non-executable pointer after a
second boot. Launching or visually inspecting the application is manual.
Standalone application replacement is described below.

## Replace an installed application

Forge supports authenticated replacement of standalone x86_64 native
applications through the existing protected installation lifecycle.

Shut down the desktop and supply the independently verified digest of
the currently installed artifact alongside the new signed package.

```bash
./forge install "${package[@]}" --admin devadmin \
    --replace-sha256 "$INSTALLED_ARTIFACT_SHA256"
```

Forge authenticates both artifacts and verifies their publisher,
signing key, package identity and application identity.

Enter the private rescue shell and execute the command printed by
Forge. Review the removal transaction and type `remove` to authorize
it. Heimdall coordinates removal through Thor while preserving user data.

Forge then boots the same private candidate for the normal protected
Install and Publish approvals. After a separate verification boot,
the candidate becomes the active desktop. Both Btrfs volume identities
are preserved and the previous desktop remains available for rollback.

A failed or declined transaction leaves the original desktop selected.
Replacement does not change publisher trust policy. Replacement of
packages with dependencies is not currently supported.

## Recovery

Each operation holds the Forge lock, flattens the managed disk to a private
copy, boots with the regular desktop masked, and requires a fresh per-boot
completion record. Forge removes its temporary service and records before
export. Closing QEMU early, declining a prompt, or failing verification
discards the candidate. Each successful mutating command advances the
rollback pointer by one generation. `./forge rollback` swaps the active
and previous desktops. Rolling back an installation keeps the administrator
created in an earlier generation. It does not delete later disk images.

## Test installation from AppTorv

Use a development desktop with the updated session launcher, a published and
provisioned native AppTorv package (`nord-software`), and a separate PAM
administrator. The target app must already be covered by publisher policy.
Running the trial does not add a trust grant. The usual managed
installation steps above cover those prerequisites.

Use a different signed application for the trial. With the `package` array
from the guest check above and the administrator account you configured, run

```bash
./forge install "${package[@]}" --admin devadmin --test-apptorv
```

Open AppTorv from the Dashboard, choose **Catalog**, and select **Install**.
The protected compositor asks for Install and Publish separately. After the
Dashboard updates, try opening the app and then use **Close** on the Dock.
Forge checks the receipt, the Thor inventory, published contents, discovery
and the user's non-executable pointer. It repeats the installation checks after
reboot and discards the copy. A failed or cancelled review cannot promote it.
For a standalone app already present, add `--replace-sha256` with the
**same** digest as `--sha256`. Forge checks the installed artifact, prompts
for protected removal in the disposable copy, then boots the copy to test
reinstallation through AppTorv. If the package or signature is already in
Thor's Inbox, the trial reuses the existing files only when the package,
signature and publisher key are protected and match the verified transfer
byte for byte. A partial or conflicting delivery stops the trial and leaves
those files untouched. The trial cannot replace the store itself,
switch versions, or be combined with `--check-only`. A normal, persistent
replacement still requires a different artifact.

The isolated launcher accepts up to 16 explicit `--catalog-package FILE
PUBLISHER SHA256` entries with `--no-gallery` and `--installation-admin`.
Each filename must be a protected Thor inbox basename. The inbox uses one
publisher key. The launcher validates the signatures and publisher grants,
then rechecks the selected artifact before requesting a review. Each session
can submit one package. A new session is needed for another review.

Only a verified native launch of the published `nord-software` bundle receives
catalog access through the confined User API. The version 1 operation
`software.catalog` returns an array of package offers. The operation
`software.request_install` accepts only the offer's `artifact` SHA-256.
The session worker sends the digest to the launcher. A desktop-user process
submits the matching request to Heimdall. The privileged reviewer only receives
the verified queue ID, the separate administrator identity, and its protected
compositor channel. Only a successful publication **and** user provisioning
produce the catalog's `published` state. Ordinary sessions load explicitly
registered offers as described below.

## Keep a local catalog across reboots

Use a stopped managed desktop with the native AppTorv build already
installed and a separate approval account configured. Select the intended
VM root before running these commands. On a desktop built before catalog
support, run `./forge deploy --rebuild` once to refresh the launcher and
User API. Use the signed package array from [Check the guest first](#check-the-guest-first).

```bash
./forge catalog-add "${package[@]}" --admin devadmin --check-only
./forge catalog-add "${package[@]}" --admin devadmin
./forge run
```

The first command tests both boots and discards the copy. The second
registers the offer on a private desktop copy, verifies it again after a
reboot without the package transfer files, then promotes the copy. Use
`./forge rollback` to return to the previous desktop generation. Registering
an offer grants no publisher trust, installs no app and creates no pointer.

On a normal boot, open **Dashboard → AppTorv → Catalog**. An uninstalled
app offers **Install**. Heimdall and Thor still require separate protected
Install and Publish approvals. A matching installed artifact with a verified
publication and a visible User API registration shows **Installed**.
Close the Dock, run `./forge run` again and confirm the same entry is visible.
A review can run once per session. Start another session to retry.

Forge stores the private index in
`/ApplicationSpace/NordOS/System/Installation/Thor/apptorv-catalog.json`.
The index binds the desktop and administrator names and UIDs, one publisher
key fingerprint and up to 16 explicit inbox filenames, publishers and
artifact digests. Only standalone native x86_64 apps other than AppTorv
are supported. Repeating an identical registration reuses its files.
Conflicting keys, partial deliveries and version replacements are rejected.

The launcher rechecks the saved identities, signatures, digests and publisher
policy at startup and verifies a selected package again before queueing.
A missing or invalid catalog leaves the desktop usable without offers.
The launcher ignores unlisted files. Gallery startup and the live demo
do not load the index. No network repository or update service is involved.
