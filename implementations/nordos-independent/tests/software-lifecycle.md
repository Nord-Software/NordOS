# Nord Software Lifecycle Validation

Forge provides an isolated end-to-end test of native Nord
Software installation, publication, and application discovery.

## Usage

```sh
./forge test-software /path/to/package.npkg \
    --sha256 ARTIFACT_SHA256 \
    --publisher-key-sha256 PUBLISHER_KEY_SHA256
```

Additional options:

- `--image PATH`: Select an existing VM image.
- `--replace-sha256 SHA256`: Identify the installed package
  to replace, subject to manual removal approval.
- `--provision-test-admin`: Provision the existing nordtest
  account inside the disposable VM.
- `--check-only`: Validate artifacts without booting a VM.

## Administrator provisioning

Administrator provisioning is disabled by default.

When explicitly requested, Forge boots the disposable VM
into rescue mode. Follow the displayed instructions to
provision the required groups and set a temporary password.

This requires the rebuilt BusyBox runtime with supplementary
group administration enabled.

## Validation sequence

1. Verify package integrity and publisher identity.
2. Prepare an independent disposable VM disk.
3. Provision the test administrator if requested.
4. Remove the previous package if explicitly requested
   and manually approved.
5. Review installation through the protected graphical session.
6. Separately authorize publication.
7. Reboot and verify installation and application discovery.
8. Inspect Nord Software and close the desktop session.
9. Verify source image preservation and discard the test VM.

## Security requirements

- Source VM images and managed desktop pointers are preserved.
- Removal requires the exact previous package digest.
- Installation and publication require separate authorization.
- Administrative authentication is not automated.
- Application discovery remains subject to User API permissions.
- Test administrator provisioning is confined to the disposable VM.

## Automated regression tests

```sh
python3 -m unittest discover \
    -s implementations/nordos-independent/tests -v
```

Automated tests supplement rather than replace interactive
graphical authorization and application inspection.
