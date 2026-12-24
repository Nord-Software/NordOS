import hashlib
import json
import os
import plistlib
import socket
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from nord_user_api.api import UserAPI
from nord_user_api.backends import BackendError


class LinuxBackendTest(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.space = self.root / "ApplicationSpace"

        self.payload = (
            self.space / "Linux/Applications/ChatGPT.app"
        )

        self.manifest = (
            self.payload / "Contents/Info.plist"
        )

        self.reference = (
            self.home
            / "Applications/ChatGPT.app/Contents/Info.plist"
        )

        self.runtime = (
            self.space / "Linux/System/Runtime/Debian"
        )

        executable = self.runtime / "usr/bin/chatgpt"

        executable.parent.mkdir(parents=True)
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)

        self.manifest.parent.mkdir(parents=True)
        self.reference.parent.mkdir(parents=True)

        self.data = {
            "TypewriterID": "chatgpt",
            "CFBundleDisplayName": "ChatGPT",
            "CFBundleShortVersionString": "1.0",
            "NordOSPayload": str(self.payload),
            "TypewriterExecution": {
                "environment": "linux",
                "architecture": "amd64",
            },
            "NordLinuxRuntime": {
                "runtime": "Debian",
                "executable": "/usr/bin/chatgpt",
                "arguments": ["--ozone-platform=wayland"],
                "graphical": True,
                "outbound": True,
                "nested_userns": True,
            }
        }

        self.manifest.write_bytes(
            plistlib.dumps(self.data)
        )

        self.reference.write_bytes(
            plistlib.dumps(self.data)
        )

        # Establish protected fixture permissions
        # independently of the developer's umask.
        self.space.chmod(0o755)

        for entry in self.space.rglob("*"):
            if entry.is_dir():
                entry.chmod(0o755)
            elif entry.is_file():
                executable = bool(entry.stat().st_mode & 0o111)
                entry.chmod(0o755 if executable else 0o644)

        owner = patch(
            "nord_user_api.backends._TRUSTED_UID",
            os.getuid()
        )

        owner.start()
        self.addCleanup(owner.stop)

        self.api = UserAPI(
            home=self.home,
            application_space=self.space
        )

    def test_runtime_available(self):
        self.assertTrue(
            self.api.backends["linux"].available
        )

    def test_registration(self):
        app = self.api.information("chatgpt")
        self.assertEqual(app["runtime"], "Debian")
        self.assertTrue(app["runtime_available"])

    def test_forged_identity_rejected(self):
        data = {
            **self.data,
            "TypewriterID": "forged.application"
        }

        self.reference.write_bytes(
            plistlib.dumps(data)
        )

        self.assertEqual(self.api.applications(), {})

    def test_untrusted_manifest_rejected(self):
        self.manifest.chmod(0o666)
        self.assertEqual(self.api.applications(), {})

    def test_reference_cannot_change_executable(self):
        data = {
            **self.data,
            "NordLinuxRuntime": {
                "executable": "/bin/sh"
            }
        }

        self.reference.write_bytes(
            plistlib.dumps(data)
        )

        app = self.api.information("chatgpt")

        self.assertEqual(
            app["executable"], "/usr/bin/chatgpt"
        )

    def test_runtime_data_preserved(self):
        # This unit test verifies application data persistence.
        # External graphical and resource services are isolated.
        import hashlib
        from contextlib import nullcontext
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch

        from nord_user_api.resource_grants import ExecutionIdentity

        def resource_scope(application, *args, **kwargs):
            identity = kwargs["identity"]

            persistent = (
                "org.nordos.Resources.a"
                + hashlib.sha256(
                    application.encode("utf-8")
                ).hexdigest()
            )

            session = persistent + ".s" + identity.session.hex

            execution = SimpleNamespace(
                identity=identity,
                session=SimpleNamespace(
                    reconcile_revoked_documents=lambda: []
                ),
                kernel_options=lambda: {
                    "resource_identities": (persistent, session)
                }
            )

            return nullcontext(execution)

        with (
            patch(
                "nord_user_api.linux_resource_execution.LinuxResourceExecution",
                side_effect=resource_scope
            ) as resources,
            patch(
                "nord_user_api.graphical_execution.register_execution",
                return_value=nullcontext(
                    SimpleNamespace(
                        endpoint=Path("/mock/wayland")
                    )
                )
            ) as registration,
            patch(
                "nord_user_api.graphical_execution.file_transfer_worker",
                return_value=nullcontext()
            ) as worker
        ):
            self._verify_runtime_data_preserved()

            self.assertGreater(resources.call_count, 0)
            self.assertEqual(
                registration.call_count,
                resources.call_count
            )
            self.assertEqual(
                worker.call_count,
                registration.call_count
            )

    def _verify_runtime_data_preserved(self):
        backend = self.api.backends["linux"]

        with patch.object(
            backend.kernel_api,
            "architecture",
            return_value="amd64"
        ), patch.object(
            backend.kernel_api,
            "execute_linux_runtime",
            return_value=0
        ) as execute:
            result = self.api.launch("chatgpt")

        expected = (
            self.home / ".nord-runtime"
            / hashlib.sha256(b"chatgpt").hexdigest()
        )

        self.assertEqual(result["exit_code"], 0)

        self.assertEqual(
            execute.call_args.args[2], expected
        )

    def test_generic_linux_application_receives_user_api_channel(self):
        backend = self.api.backends["linux"]

        app = {
            "id": "test.linux",
            "architecture": "amd64",
            "runtime": "Debian",
            "executable": "/usr/bin/test",
            "arguments": (),
            "graphical": False,
            "outbound": False,
            "nested_userns": False,
        }

        observed = {}

        def execute(*args, **kwargs):
            channel = kwargs.get("request_channel")

            self.assertIsInstance(channel, socket.socket)
            self.assertEqual(channel.family, socket.AF_UNIX)
            self.assertEqual(
                channel.getsockopt(
                    socket.SOL_SOCKET,
                    socket.SO_TYPE
                ),
                socket.SOCK_SEQPACKET
            )

            observed["channel"] = True
            return 0

        with patch.object(
            backend,
            "verify_registration",
            return_value=app
        ), patch.object(
            backend.kernel_api,
            "architecture",
            return_value="amd64"
        ), patch.object(
            backend.kernel_api,
            "execute_linux_runtime",
            side_effect=execute
        ):
            result = backend.launch(
                app,
                home=self.home,
                resource_access=False,
                permission_manager=self.api.permission_manager,
                user_api=self.api
            )

        self.assertEqual(result["exit_code"], 0)
        self.assertTrue(observed.get("channel"))

    def test_resource_lifecycle_unwinds_after_application_failure(self):
        from contextlib import contextmanager
        from types import SimpleNamespace

        events = []
        backend = self.api.backends["linux"]

        @contextmanager
        def resource_scope(application, *args, **kwargs):
            events.append("resource-enter")

            execution = SimpleNamespace(
                identity=kwargs["identity"],
                session=SimpleNamespace(
                    reconcile_revoked_documents=lambda: []
                ),
                kernel_options=lambda: {
                    "resource_identities": (
                        "persistent-id",
                        "session-id"
                    )
                }
            )

            try:
                yield execution
            finally:
                events.append("resource-exit")

        @contextmanager
        def wayland_scope(identity):
            events.append("wayland-enter")

            try:
                yield SimpleNamespace(
                    endpoint=Path("/mock/wayland")
                )
            finally:
                events.append("wayland-exit")

        @contextmanager
        def transfer_scope(execution, connection, home):
            events.append("worker-enter")

            try:
                yield
            finally:
                events.append("worker-exit")

        def fail_execution(*args, **kwargs):
            self.assertIsInstance(
                kwargs.get("request_channel"),
                socket.socket
            )

            events.append("application-failed")

            raise RuntimeError("Simulated application failure.")

        with (
            patch(
                "nord_user_api.linux_resource_execution.LinuxResourceExecution",
                side_effect=resource_scope
            ),
            patch(
                "nord_user_api.graphical_execution.register_execution",
                side_effect=wayland_scope
            ),
            patch(
                "nord_user_api.graphical_execution.file_transfer_worker",
                side_effect=transfer_scope
            ),
            patch.object(
                backend.kernel_api,
                "architecture",
                return_value="amd64"
            ),
            patch.object(
                backend.kernel_api,
                "execute_linux_runtime",
                side_effect=fail_execution
            )
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Simulated application failure"
            ):
                self.api.launch("chatgpt")

        self.assertEqual(events, [
            "resource-enter",
            "wayland-enter",
            "worker-enter",
            "application-failed",
            "worker-exit",
            "wayland-exit",
            "resource-exit",
        ])

    def test_document_launch_receives_virtual_user_space_path(self):
        from contextlib import contextmanager, nullcontext
        from types import SimpleNamespace

        backend = self.api.backends["linux"]
        app = self.api.information("chatgpt")

        document = self.home / "report.txt"
        document.write_text("NordOS document handoff")

        observed = {}

        class Authorizer:
            def authorize_resource_share(self, permission):
                observed["permission"] = permission
                return 0

        self.api.permission_manager._authorizer = Authorizer()

        def create_working_copy(descriptor, filename, **options):
            observed["descriptor_size"] = os.fstat(descriptor).st_size
            observed["working_copy_name"] = filename
            observed["working_copy_options"] = options
            return SimpleNamespace(document_id="abc123")

        @contextmanager
        def resource_scope(application, *args, **kwargs):
            execution = SimpleNamespace(
                identity=kwargs["identity"],
                session=SimpleNamespace(
                    create_working_copy=create_working_copy,
                    reconcile_revoked_documents=lambda: [],
                ),
                kernel_options=lambda: {},
            )
            yield execution

        with (
            patch(
                "nord_user_api.linux_resource_execution.LinuxResourceExecution",
                side_effect=resource_scope
            ),
            patch(
                "nord_user_api.graphical_execution.register_execution",
                return_value=nullcontext(
                    SimpleNamespace(endpoint=Path("/mock/wayland"))
                )
            ),
            patch(
                "nord_user_api.graphical_execution.file_transfer_worker",
                return_value=nullcontext()
            ),
            patch.object(
                backend.kernel_api,
                "architecture",
                return_value="amd64"
            ),
            patch.object(
                backend.kernel_api,
                "execute_linux_runtime",
                return_value=0
            ) as execute,
        ):
            result = self.api.launch(
                "chatgpt",
                document=str(document),
            )

        expected = (
            "/run/nord/user-space/Session/abc123/report.txt"
        )

        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(
            execute.call_args.args[3],
            (*app["arguments"], expected)
        )
        self.assertEqual(
            observed["descriptor_size"],
            len("NordOS document handoff")
        )
        self.assertIn("permission", observed)


    def make_pointer(self, **overrides):
        self.reference.unlink()

        pointer = self.home / "Applications/ChatGPT.nord"

        data = {
            "format": 1,
            "application": "chatgpt",
            **overrides
        }

        pointer.write_text(json.dumps(data))
        return pointer

    def test_nord_pointer_registration(self):
        pointer = self.make_pointer()

        app = self.api.information("chatgpt")

        self.assertEqual(app["reference"], str(pointer))
        self.assertEqual(app["environment"], "linux")
        self.assertEqual(app["runtime"], "Debian")

    def test_pointer_cannot_override_executable(self):
        self.make_pointer(executable="/bin/sh")

        self.assertEqual(self.api.applications(), {})

    def test_unknown_pointer(self):
        self.make_pointer(application="unknown.application")

        self.assertEqual(self.api.applications(), {})

    def test_unsupported_pointer_format(self):
        self.make_pointer(format=999)

        self.assertEqual(self.api.applications(), {})

    def test_pointer_rejects_untrusted_manifest(self):
        self.make_pointer()
        self.manifest.chmod(0o666)

        self.assertEqual(self.api.applications(), {})

    def test_pointer_rejects_symlink(self):
        pointer = self.make_pointer()
        target = pointer.with_suffix(".json")

        pointer.rename(target)
        pointer.symlink_to(target)

        self.assertEqual(self.api.applications(), {})


if __name__ == "__main__":
    unittest.main()
