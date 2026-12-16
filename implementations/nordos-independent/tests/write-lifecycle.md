# Nord Write lifecycle regression

Run `./forge test-lifecycle` from the development workspace after shutting down the
Forge desktop. This explicit test needs the signed x86_64 Nord Write
`0.4.1+gitfca461e13c22` application installed and provisioned for `nordtest`
with a saved nonempty draft. Update the fixture identity in `forge/lifecycle_guest.py`
when intentionally replacing that package.

Forge holds the desktop lock, builds the current checkout and stages a standalone
temporary desktop through the normal preview path. Only that disk boots for
the three test phases. The current disk, previous disk, and any retained lab
are never selected as writable test drives. The temporary directory is
discarded on success or failure.

1. Confirm the trust policy, signed artifact, inventory, publication, pointer,
   discovery and saved drafts. Approve removal in the copy's rescue console.
   Check the completed history, retained signed package, absent publication
   and pointers, and unchanged draft titles and bodies.
2. Boot again with the application absent. Install from the retained signed
   package, publish through Thor, then provision through Heimdall as `nordtest`.
3. Boot once more and recheck inventory, publication, discovery and drafts.

The console driver answers only the expected fixture reviews on the temporary
guest. Production authorization code is unchanged. Draft checks use SQLite in
read-only mode as the user, including committed WAL data. Only a digest crosses
the console. Draft text, signing keys and changes to trust policy are unnecessary
on the host.

## Optional interactive installation

Run `./forge test-lifecycle --graphical` for a separate disposable run. It
substitutes an unprivileged installation request and the existing protected
desktop review for step 2. Review Install and Publish inside QEMU. The account
needs the existing `nord-app-request` and `nord-admin` memberships and working
PAM authentication. No groups or passwords are changed. On completion the test
guest powers off automatically. Removal remains a rescue-console transaction.

## Host checks

Run `python3 -B implementations/nordos-independent/tests/test_forge_lifecycle.py -v`
from NordOS for the host unit tests. They use simulated VM responses and a local
SQLite fixture. The separate VM command exercises the installed authorities.
