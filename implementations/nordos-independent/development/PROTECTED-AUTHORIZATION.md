# Protected application installation in the independent development VM

The isolated desktop can review a signed native package, publish its application,
and give the requesting user a non-executable `.nord` pointer. After a restart,
the same desktop can launch the registered application through the User API.

This is an opt-in development session. It assumes a system-selected desktop
account and an existing NordOS installation image. A production login manager,
an App Center front end and physical hardware validation remain separate work.

## Build the update

Use the integrated Compositor and sibling NordToolkit, NordThor and NordHeimdall checkouts
with the independent SDK. From the NordOS repository on the development host,
run

```bash
dev=implementations/nordos-independent/development
"$dev/../forge/forge" sdk
"$dev/stage-authorization" "$HOME/Development/Builds/NordOS/session-authorization"
```

The last output line gives the path to a fresh `session-authorization.tar`.
The build uses `nord-dev`, CMake and Ninja. Set `NORD_BUILD_ROOT` if the SDK
lives elsewhere. The archive contains the compositor, launcher, native PAM
helper and the Python modules needed by the existing services. It omits keys,
accounts, publisher policy, application payloads and directory ownership changes.

Use a disposable copy of the independent installation VM. It needs the isolated
compositor account and Seatd service, Nord Shell, the Heimdall request socket,
Thor's protected inbox and trust policy, the Nord administrator PAM service,
the User and Kernel APIs, Bubblewrap and the document portal. The
`install-isolated-session` script prepares the compositor account and Seatd
configuration on a development guest that lacks them.

On a matching guest with the desktop stopped, place the trusted archive at
`/root/session-authorization.tar`. As guest root, inspect and apply it, then
restart the guest so already-running services load the new code.

```sh
tar -tf /root/session-authorization.tar
tar -C / -xf /root/session-authorization.tar
reboot
```

## Check the protected prompt

Start one session at a time from the guest's administrative console. For the
preview, run

```sh
python3 -I /usr/libexec/nord-isolated-session.py --broker-preview
```

Enter four dummy digits and press Enter at Install. Press Escape at Publish.
The console should confirm that both replies matched their nonce and digest.
The preview never invokes PAM. Do not enter a password in this mode.

## Review a package

Use an existing non-root development account with its home under
`/UserSpace/Home`, an active test password, and membership in both
`nord-app-request` and `nord-admin`. The launcher checks these memberships
without adding them to an account. It gives only the request group to the shell.
The default desktop keeps its existing permissions.

Place the signed package, signature and publisher public key in the protected
Thor inbox using the existing administrative process. The publisher policy
must authorize the package and application identities. The commands below use
example identities. Substitute the selected desktop account, package filename,
publisher and application ID from the test fixture.

As the selected desktop user, queue a request. This can happen before startup
or while review is running.

```sh
heimdall request-installation editor.npkg --publisher nord-software
```

As guest root, start the isolated session for that same account.

```sh
python3 -I /usr/libexec/nord-isolated-session.py \
    --desktop-user reviewer --review-installations --no-gallery
```

Review the account, application ID, publisher and version at each prompt.
Install commits the verified package to Thor's system store. Publish registers
the application in Application Space. Each action requires a separate PAM
decision. Cancelling Publish can leave a committed package in the store,
without a published application or a new pointer.

The compositor accepts protected input only after every active output has
presented the scene. It sends the password through a fresh one-use stream
to the native PAM helper. Only the masked character count goes to the text
field. The request and reply bind the operation, nonce and transaction digest.
A session lock supersedes the prompt. Each prompt times out after 90 seconds.

Heimdall provisions the verified application ID through the User API as the
requesting user. A successful review reports `published provisioned=True`.
If publication succeeded but provisioning failed, retry the user-side step
with `heimdall provision-application nord-editor` as the desktop account.
The command leaves the committed package in place.

## Verify persistence and launch

Use `heimdall applications` as the desktop user. Check that the pointer in
`Applications` belongs to that user, has no executable bits, and contains only
a format version and application ID. Restart the guest, then run as guest root

```sh
python3 -I /usr/libexec/nord-isolated-session.py \
    --desktop-user reviewer --launch-application nord-editor
```

The startup option replaces the gallery with a User API launch under the
desktop account. It accepts a registered ID, never a command or path. The
Kernel API checks the session UID, root-owned session directory, dedicated
compositor UID, desktop group and socket permissions. Only the public display
socket is mounted as `wayland-0` in the confined graphical environment.

## Validation on December 13, 2026

A disposable QEMU guest installed a signed copy of the repository's Wayland
protocol probe. The VM was stopped immediately after confirmed provisioning.
After booting its disk again, the probe launched with the
`isolated-graphical-v1` profile, saw ordinary application protocols, found
none of the restricted interfaces it checks, and exited with status zero.
A wrong password and cancellation at Publish both left the test user without
a registration or a pointer. The preview and the non-administrator refusal
were also exercised.

| Suite | Passed | Skipped |
| --- | ---: | ---: |
| Compositor session, input, switching, sleep and capture | 154 | 0 |
| Thor | 153 | 0 |
| Heimdall | 90 | 10 |
| User and Kernel API publication, discovery, notifications and graphics | 79 | 2 |

The totals count the live compositor handshake once, after running it with
the session enabled. The Debian packaging tests need `dpkg-deb`. The guest
lacked the native accelerated graphics payload and the in-guest C build tools.
The protocol probe was cross-compiled with the independent SDK and exercised
as a signed application. QEMU used software rendering and occasionally reported
input lag. The prompt supports a single PAM password exchange.

## Separate administrator for a single request

For the managed development desktop, follow the
[Forge installation procedure](../tests/managed-install.md).
The privileged launcher accepts `--review-request ID --installation-admin NAME`
together with `--no-gallery`. This mode keeps an unprivileged desktop and
selects the PAM account independently. It only processes the named request
and ends the protected session when that request finishes.
