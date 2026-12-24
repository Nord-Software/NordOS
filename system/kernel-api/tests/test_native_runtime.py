import os
import plistlib
import tempfile
import unittest

from contextlib import nullcontext
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import Mock, patch

from nord_user_api.api import UserAPI
from nord_user_api.permission_registry import PermissionRegistry
from nord_user_api.backends import BackendError
from nord_user_api.runtime import application_data


class NativeRuntimeTest(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)
        if os.environ.get("NORD_TEST_DESKTOP_PICKER") == "1":
            # Keep the test document visible in the desktop picker.
            picker_home = tempfile.TemporaryDirectory(
                prefix="Nord-VUS-", dir=Path.home()
            )
            self.addCleanup(picker_home.cleanup)
            self.home = Path(picker_home.name).resolve()
        else:
            self.home = self.root / "home"
        self.documents = self.home / "Documents"
        self.documents.mkdir(parents=True)

        self.space = self.root / "ApplicationSpace"

        self.payload = (
            self.space / "NordOS/Applications/Test.app"
        )

        self.launcher = (
            self.payload / "Contents/MacOS/launch"
        )

        self.manifest = (
            self.payload / "Contents/Info.plist"
        )

        self.reference = (
            self.home / "Applications/Test.app"
            / "Contents/Info.plist"
        )

        self.launcher.parent.mkdir(parents=True)
        self.reference.parent.mkdir(parents=True)

        self.launcher.write_text(
            "#!/bin/sh\nexit 0\n"
        )

        self.launcher.chmod(0o755)

        for directory in (
            self.space,
            self.space / "NordOS",
            self.space / "NordOS/Applications",
            self.payload,
            self.payload / "Contents",
            self.launcher.parent,
        ):
            directory.chmod(0o755)

        self.identity = {
            "TypewriterID": "test.runtime",
            "CFBundleDisplayName": "Runtime Test",
            "CFBundleShortVersionString": "1.0",
            "NordOSPayload": str(self.payload),
            "NordOSRuntimeProfile": "isolated-v1",
            "TypewriterExecution": {
                "environment": "nordos",
                "architecture": "amd64",
            },
        }

        self.write_manifest()

        self.reference.write_bytes(
            plistlib.dumps(self.identity)
        )

        self.authorizer = Mock(return_value=True)

        owner = patch(
            "nord_user_api.backends._TRUSTED_UID",
            os.getuid()
        )

        owner.start()
        self.addCleanup(owner.stop)

        self.api = UserAPI(
            home=self.home,
            application_space=self.space,
            authorizer=self.authorizer
        )

        self.api.permission_manager._permission_registry = (
            PermissionRegistry(
                self.home / ".nord-resource-broker"
                / "permissions.sqlite3"
            )
        )

        self.backend = self.api.backends["nordos"]

    def mock_graphical_services(self):
        registration = patch(
            "nord_user_api.graphical_execution.register_execution",
            side_effect=lambda identity: nullcontext(
                SimpleNamespace(endpoint=Path("/mock/wayland"))
            ),
        )

        transfer = patch(
            "nord_user_api.graphical_execution.file_transfer_worker",
            side_effect=lambda *args, **kwargs: nullcontext(),
        )

        registration.start()
        self.addCleanup(registration.stop)

        transfer.start()
        self.addCleanup(transfer.stop)

    def write_manifest(self, **overrides):
        self.manifest.write_bytes(
            plistlib.dumps({
                **self.identity,
                **overrides
            })
        )

        self.manifest.chmod(0o644)

    def test_runtime_profile_is_authoritative(self):
        reference = {
            **self.identity,
            "NordOSRuntimeProfile": "legacy",
        }

        self.reference.write_bytes(
            plistlib.dumps(reference)
        )

        app = self.api.information("test.runtime")

        self.assertEqual(
            app["runtime_profile"],
            "isolated-v1"
        )

    def test_unknown_runtime_profile_is_rejected(self):
        self.write_manifest(
            NordOSRuntimeProfile="unknown"
        )

        self.assertEqual(
            self.api.applications(), {}
        )

    def test_legacy_application_remains_compatible(self):
        self.write_manifest(
            NordOSRuntimeProfile="legacy"
        )

        with patch.object(
            self.backend, "launch"
        ) as launch:

            self.api.launch("test.runtime")

            launch.assert_called_once()

            self.assertEqual(
                launch.call_args.args[0]["runtime_profile"],
                "legacy"
            )

    def test_isolation_failure_never_falls_back(self):
        kernel = Mock()

        kernel.architecture.return_value = "amd64"
        kernel.execute_confined.return_value = 29

        with patch.object(
            self.backend, "kernel_api", kernel
        ):
            result = self.api.launch("test.runtime")

        self.assertEqual(result["exit_code"], 29)

        self.assertEqual(
            result["runtime_profile"],
            "isolated-v1"
        )

        kernel.execute_confined.assert_called_once()
        kernel.execute.assert_not_called()

    def test_direct_document_access_is_rejected(self):
        document = self.documents / "private.txt"
        document.write_text("Private user content")

        with patch.object(
            self.backend, "kernel_api"
        ) as kernel:

            kernel.architecture.return_value = "amd64"

            with self.assertRaises(BackendError):
                self.api.launch(
                    "test.runtime",
                    document=document
                )

            kernel.execute_confined.assert_not_called()
            kernel.execute.assert_not_called()

    def test_symlinked_data_root_is_rejected(self):
        destination = self.root / "external-data"
        destination.mkdir(mode=0o700)

        (self.home / ".nord-runtime").symlink_to(
            destination,
            target_is_directory=True
        )

        with self.assertRaises(BackendError):
            application_data(
                self.home, "test.runtime"
            )

    @unittest.skipUnless(
        os.environ.get("NORD_TEST_CONFINEMENT") == "1",
        "Live namespace validation not requested"
    )
    def test_live_registered_application_pipeline(self):
        self.launcher.write_text(
            '#!/usr/bin/python3\n'
            'import json\n'
            'import os\n'
            'import socket\n'
            'from pathlib import Path\n'
            'assert not Path("/UserSpace").exists()\n'
            'assert not Path("/ApplicationSpace").exists()\n'
            'channel = socket.socket(fileno=os.dup(0))\n'
            'channel.settimeout(5)\n'
            'request = {"version": 1, "operation": "documents.export_text", "filename": "runtime.txt", "text": "Native runtime validated"}\n'
            'channel.send(json.dumps(request).encode())\n'
            'assert json.loads(channel.recv(65536))["ok"]\n'
            'channel.close()\n'
            'Path("/data/launch-state").write_text("ready")\n'
            'print("Registered native application pipeline validated.")\n'
        )

        result = self.api.launch("test.runtime")

        self.assertEqual(result["exit_code"], 0)

        self.assertEqual(
            (self.documents / "runtime.txt").read_text(),
            "Native runtime validated"
        )

        self.authorizer.assert_called_once()

        permission = (
            self.authorizer.call_args.args[0]
        )

        self.assertEqual(
            permission.application,
            "test.runtime"
        )

        data = application_data(
            self.home,
            "test.runtime"
        )

        self.assertEqual(
            (data / "launch-state").read_text(),
            "ready"
        )

        self.assertEqual(
            data.stat().st_mode & 0o777,
            0o700
        )


    @unittest.skipUnless(
        os.environ.get("NORD_TEST_CONFINEMENT") == "1"
        and os.environ.get("NORD_NATIVE_PROBE")
        and os.environ.get("NORD_NATIVE_BASE_LIBRARY"),
        "Native SDK integration probe not supplied"
    )
    def test_live_native_sdk_pipeline(self):
        import shutil

        shutil.copyfile(
            os.environ["NORD_NATIVE_PROBE"],
            self.launcher
        )

        self.launcher.chmod(0o755)

        library = (
            self.launcher.parent
            / "libnord-toolkit-base.so.1"
        )

        shutil.copyfile(
            os.environ["NORD_NATIVE_BASE_LIBRARY"],
            library
        )

        library.chmod(0o644)

        self.authorizer.side_effect = (
            lambda permission:
                permission.filename not in ("denied.txt", "deny-delete.txt")
        )

        selected_file = (
            self.documents / "capability-probe.txt"
        )

        selected_file.write_text(
            "NordOS native capability probe"
        )


        denied_document = self.documents / "deny-delete.txt"
        approved_document = self.documents / "approve-delete.txt"

        denied_document.write_text("Preserve this document.")
        approved_document.write_text("Disposable document.")

        directory = self.documents / "snapshot-probe"
        nested = directory / "nested"
        nested.mkdir(parents=True)

        snapshot_document = nested / "document.txt"
        snapshot_document.write_text(
            "NordOS directory snapshot probe"
        )


        if os.environ.get("NORD_TEST_DESKTOP_PICKER") == "1":
            from nord_user_api.native_authorizer import NativeAuthorizer

            picker = NativeAuthorizer(
                executable=os.environ.get("NORD_TEST_PERMISSION")
            )

            file_count = 0
            directory_count = 0

            def select_fixture(permission):
                nonlocal file_count
                file_count += 1

                if file_count == 1:
                    instruction = "STEP 1/5: Cancel this file picker."
                elif file_count == 2:
                    instruction = (
                        "STEP 2/5: Select this FILE:\n"
                        f"{selected_file}\n"
                        "Click Open, then Allow once."
                    )
                else:
                    instruction = (
                        "STEP 3/5: Select this SAME FILE:\n"
                        f"{selected_file}\n"
                        "Click Open, then Allow synchronization once."
                    )

                print("\n" + instruction, flush=True)

                selection = picker.select_file(permission)

                print(f"Selection: {selection!r}", flush=True)

                if selection is not None:
                    self.assertEqual(
                        Path(selection).resolve(),
                        selected_file.resolve(),
                    )

                return selection

            def select_directory_fixture(permission):
                nonlocal directory_count
                directory_count += 1

                if directory_count == 1:
                    instruction = "STEP 4/5: Cancel this directory picker."
                else:
                    instruction = (
                        "STEP 5/5: Select this DIRECTORY:\n"
                        f"{directory}\n"
                        "Approve read-only folder access."
                    )

                print("\n" + instruction, flush=True)

                selection = picker.select_directory(permission)

                print(
                    f"Directory selection: {selection!r}",
                    flush=True,
                )

                if selection is not None:
                    self.assertEqual(
                        Path(selection).resolve(),
                        directory.resolve(),
                    )

                return selection

            self.authorizer.select_file.side_effect = select_fixture
            self.authorizer.select_directory.side_effect = (
                select_directory_fixture
            )

        else:
            from nord_user_api.document_portal import DocumentPortalAdapter
            from nord_user_api.resource_grants import ExecutionIdentity

            adapter = DocumentPortalAdapter()

            selection_identity = ExecutionIdentity.create(
                "test.native.selector"
            )

            selection_grant = (
                selection_identity.temporary_file_grant()
            )

            with selected_file.open("rb") as stream:
                selection = adapter.export(
                    stream.fileno(),
                    selection_grant,
                )

            self.addCleanup(adapter.revoke, selection)

            selected_path = (
                adapter.view(selection_grant)
                / selection.document_id
                / selected_file.name
            )

            self.assertEqual(
                selected_path.read_text(),
                "NordOS native capability probe"
            )

            self.authorizer.select_file.side_effect = [
                None,
                str(selected_path),
                str(selected_path),
            ]


        if os.environ.get("NORD_TEST_DESKTOP_PICKER") != "1":
            self.authorizer.select_directory.side_effect = [
                None,
                str(directory),
            ]

        manager = self.api.permission_manager

        with patch.object(
            manager,
            "provision_capability",
            wraps=manager.provision_capability,
        ) as provision:
            result = self.api.launch("test.runtime")

        self.assertEqual(provision.call_count, 5)

        self.assertEqual(
            [
                call.args[1:]
                for call in provision.call_args_list
            ],
            [
                ("documents.read", "file", "read", "once"),
                ("documents.read", "file", "read", "once"),
                ("documents.sync", "file", "write", "once"),
                ("directories.read", "directory", "read", "once"),
                ("directories.read", "directory", "read", "once"),
            ],
        )

        execution = provision.call_args.args[0]

        self.assertEqual(
            execution.identity.application,
            "test.runtime"
        )

        self.assertFalse(
            execution.adapter.list_connections(
                execution.session.grant
            )
        )

        self.assertEqual(
            self.authorizer.select_file.call_count,
            3
        )

        self.assertEqual(
            selected_file.read_text(),
            "NordOS native working copy modified"
        )

        self.assertEqual(result["exit_code"], 0)

        self.assertEqual(
            result["runtime_profile"],
            "isolated-v1"
        )

        self.assertFalse(
            (self.documents / "denied.txt").exists()
        )

        self.assertEqual(
            (self.documents / "native-sdk.md").read_text(),
            "# NordOS\n\nNative SDK validated."
        )

        self.assertEqual(
            (self.documents / "large-native.md").read_text(),
            "N" * (1024 * 1024)
        )

        self.assertEqual(
            self.authorizer.call_count, 7
        )


        self.assertEqual(
            self.authorizer.select_directory.call_count, 2
        )

        self.assertEqual(
            denied_document.read_text(),
            "Preserve this document.",
        )

        self.assertFalse(approved_document.exists())

        self.assertEqual(
            snapshot_document.read_text(),
            "NordOS directory snapshot probe",
        )

        self.assertFalse(
            (directory / "unauthorized").exists()
        )

        for call in self.authorizer.call_args_list:
            self.assertEqual(
                call.args[0].application,
                "test.runtime"
            )


    def test_graphical_profile_is_authoritative(self):
        for installed, reference in (
            ("isolated-v1", "isolated-graphical-v1"),
            ("isolated-graphical-v1", "legacy"),
        ):
            with self.subTest(
                installed=installed,
                reference=reference
            ):
                self.write_manifest(
                    NordOSRuntimeProfile=installed
                )

                self.reference.write_bytes(
                    plistlib.dumps({
                        **self.identity,
                        "NordOSRuntimeProfile": reference,
                    })
                )

                self.assertEqual(
                    self.api.information(
                        "test.runtime"
                    )["runtime_profile"],
                    installed
                )

    def test_runtime_capability_routing(self):
        self.mock_graphical_services()
        for profile in (
            "isolated-v1",
            "isolated-graphical-v1",
        ):
            with self.subTest(profile=profile):
                self.write_manifest(
                    NordOSRuntimeProfile=profile
                )

                kernel = Mock()
                kernel.architecture.return_value = "amd64"
                kernel.execute_confined.return_value = 29

                with patch.object(
                    self.backend, "kernel_api", kernel
                ):
                    result = self.api.launch(
                        "test.runtime",
                        appliance=True
                    )

                self.assertEqual(result["exit_code"], 29)

                self.assertEqual(
                    result["runtime_profile"],
                    profile
                )

                kernel.execute_confined.assert_called_once()
                kernel.execute.assert_not_called()

                call = kernel.execute_confined.call_args

                self.assertEqual(
                    call.args[3],
                    ("--appliance",)
                )

                self.assertIn(
                    "request_channel", call.kwargs
                )

                if profile == "isolated-graphical-v1":
                    self.assertIs(
                        call.kwargs["graphical"], True
                    )
                    self.assertIs(
                        call.kwargs["gpu"], True
                    )
                else:
                    self.assertNotIn(
                        "graphical", call.kwargs
                    )
                    self.assertNotIn(
                        "gpu", call.kwargs
                    )

    def test_graphical_profile_rejects_direct_document(self):
        self.write_manifest(
            NordOSRuntimeProfile="isolated-graphical-v1"
        )

        document = self.documents / "private.txt"
        document.write_text("Private user content")

        with patch.object(
            self.backend, "kernel_api"
        ) as kernel:
            kernel.architecture.return_value = "amd64"

            with self.assertRaises(BackendError):
                self.api.launch(
                    "test.runtime",
                    document=document
                )

            kernel.execute_confined.assert_not_called()
            kernel.execute.assert_not_called()

    def test_graphical_failure_never_falls_back(self):
        self.mock_graphical_services()
        from nord_kernel_api import KernelAPIError

        self.write_manifest(
            NordOSRuntimeProfile="isolated-graphical-v1"
        )

        kernel = Mock()
        kernel.architecture.return_value = "amd64"

        kernel.execute_confined.side_effect = KernelAPIError(
            "GPU unavailable."
        )

        with patch.object(
            self.backend, "kernel_api", kernel
        ):
            with self.assertRaises(KernelAPIError):
                self.api.launch("test.runtime")

        kernel.execute_confined.assert_called_once()
        kernel.execute.assert_not_called()

    @unittest.skipUnless(
        os.environ.get("NORD_TEST_CONFINEMENT") == "1"
        and os.environ.get("NORD_TEST_GPU") == "1"
        and os.environ.get("NORD_TEST_WAYLAND") == "1"
        and os.environ.get("NORD_NATIVE_GRAPHICS_PAYLOAD"),
        "Native graphics integration probe not supplied"
    )
    def test_live_registered_graphical_pipeline(self):
        import shutil

        self.write_manifest(
            NordOSRuntimeProfile="isolated-graphical-v1"
        )

        payload = Path(
            os.environ["NORD_NATIVE_GRAPHICS_PAYLOAD"]
        )

        shutil.copy2(
            payload / "launch",
            self.launcher.parent / "graphics"
        )

        for filename in (
            "libnord-toolkit.so.1",
            "libnord-toolkit-base.so.1",
        ):
            shutil.copy2(
                payload / filename,
                self.launcher.parent / filename
            )

        self.launcher.write_text("""#!/usr/bin/python3
import json
import os
import socket
from pathlib import Path

for directory in (
    "/UserSpace",
    "/ApplicationSpace",
    "/KernelSpace",
    "/dev/input",
):
    assert not Path(directory).exists()

assert os.environ["HOME"] == "/home/nord"
assert os.environ["WAYLAND_DISPLAY"] == "wayland-0"
assert os.environ["NORD_GPU_RENDER_NODE"]
assert os.environ["NORD_USER_API_CHANNEL"] == "stdin-seqpacket-v1"

channel = socket.socket(fileno=os.dup(0))
channel.settimeout(10)

def export(filename):
    request = {
        "version": 1,
        "operation": "documents.export_text",
        "filename": filename,
        "text": "Registered graphical runtime validated."
    }

    channel.send(json.dumps(request).encode())
    return json.loads(channel.recv(65536))

assert not export("denied-graphics.txt")["ok"]
assert export("allowed-graphics.txt")["ok"]

channel.close()

Path("/data/graphical-state").write_text("ready")

print("Graphical User API authorization validated.", flush=True)

program = "/app/Contents/MacOS/graphics"

os.execv(program, [program])
""")

        self.launcher.chmod(0o755)

        self.authorizer.side_effect = (
            lambda permission:
            permission.filename != "denied-graphics.txt"
        )

        result = self.api.launch("test.runtime")

        self.assertEqual(result["exit_code"], 0)

        self.assertEqual(
            result["runtime_profile"],
            "isolated-graphical-v1"
        )

        self.assertFalse(
            (self.documents / "denied-graphics.txt").exists()
        )

        self.assertEqual(
            (
                self.documents / "allowed-graphics.txt"
            ).read_text(),
            "Registered graphical runtime validated."
        )

        self.assertEqual(self.authorizer.call_count, 2)

        for call in self.authorizer.call_args_list:
            self.assertEqual(
                call.args[0].application,
                "test.runtime"
            )

        data = application_data(
            self.home, "test.runtime"
        )

        self.assertEqual(
            (data / "graphical-state").read_text(),
            "ready"
        )

        print(
            "Registered graphical application pipeline validated."
        )


    def test_service_declaration_is_authoritative(self):
        for installed, reference in (
            ([], ["nordcloud"]),
            (["nordcloud"], []),
        ):
            with self.subTest(
                installed=installed,
                reference=reference
            ):
                self.write_manifest(
                    NordOSServiceCapabilities=installed
                )

                self.reference.write_bytes(
                    plistlib.dumps({
                        **self.identity,
                        "NordOSServiceCapabilities":
                            reference,
                    })
                )

                app = self.api.information(
                    "test.runtime"
                )

                self.assertEqual(
                    app["service_capabilities"],
                    tuple(installed)
                )

    def test_invalid_service_declarations(self):
        for declaration in (
            "nordcloud",
            True,
            ["unknown"],
            ["nordcloud", "nordcloud"],
            ["127.0.0.1:8787"],
            [123],
            [{}],
        ):
            with self.subTest(
                declaration=declaration
            ):
                self.write_manifest(
                    NordOSServiceCapabilities=declaration
                )

                self.assertEqual(
                    self.api.applications(), {}
                )

        self.authorizer.assert_not_called()

    def test_legacy_service_declaration_rejected(self):
        self.write_manifest(
            NordOSRuntimeProfile="legacy",
            NordOSServiceCapabilities=["nordcloud"]
        )

        self.assertEqual(
            self.api.applications(), {}
        )

    def test_undeclared_services_never_granted(self):
        kernel = Mock()
        kernel.architecture.return_value = "amd64"
        kernel.execute_confined.return_value = 0

        self.reference.write_bytes(
            plistlib.dumps({
                **self.identity,
                "NordOSServiceCapabilities":
                    ["nordcloud"],
            })
        )

        with patch.object(
            self.backend, "kernel_api", kernel
        ):
            result = self.api.launch("test.runtime")

        self.assertEqual(result["exit_code"], 0)

        self.assertNotIn(
            "services",
            kernel.execute_confined.call_args.kwargs
        )

        self.authorizer.assert_not_called()
        kernel.execute.assert_not_called()

    def test_authorized_service_grant(self):
        self.write_manifest(
            NordOSServiceCapabilities=["nordcloud"]
        )

        kernel = Mock()
        kernel.architecture.return_value = "amd64"
        kernel.execute_confined.return_value = 0

        with patch.object(
            self.backend, "kernel_api", kernel
        ):
            result = self.api.launch("test.runtime")

        self.assertEqual(result["exit_code"], 0)

        self.assertEqual(
            kernel.execute_confined.call_args.kwargs[
                "services"
            ],
            ("nordcloud",)
        )

        self.authorizer.assert_called_once()

        permission = self.authorizer.call_args.args[0]

        self.assertEqual(
            permission.application, "test.runtime"
        )

        self.assertEqual(
            permission.operation, "network.service"
        )

        self.assertEqual(
            permission.location, "NordCloud"
        )

        kernel.execute.assert_not_called()

    def test_denied_service_launches_offline(self):
        self.write_manifest(
            NordOSServiceCapabilities=["nordcloud"]
        )

        kernel = Mock()
        kernel.architecture.return_value = "amd64"
        kernel.execute_confined.return_value = 0

        for decision in (False, None, 1):
            with self.subTest(decision=decision):
                self.authorizer.return_value = decision
                kernel.reset_mock()

                with patch.object(
                    self.backend, "kernel_api", kernel
                ):
                    result = self.api.launch(
                        "test.runtime"
                    )

                self.assertEqual(
                    result["exit_code"], 0
                )

                kernel.execute_confined.assert_called_once()

                self.assertNotIn(
                    "services",
                    kernel.execute_confined.call_args.kwargs
                )

                kernel.execute.assert_not_called()

    @unittest.skipUnless(
        os.environ.get("NORD_TEST_CONFINEMENT") == "1",
        "Live namespace validation not requested"
    )
    def test_live_registered_service_authorization(self):
        import socketserver
        import threading

        from nord_kernel_api.adapters import linux_services

        class EchoService(
            socketserver.StreamRequestHandler
        ):
            def handle(self):
                self.request.settimeout(3)

                if self.rfile.read(5) == b"probe":
                    self.wfile.write(b"NordCloud")
                    self.wfile.flush()

        self.write_manifest(
            NordOSServiceCapabilities=["nordcloud"]
        )

        self.launcher.write_text("""#!/usr/bin/python3
import os
import json
import socket
from pathlib import Path

assert not Path("/UserSpace").exists()
assert not Path("/ApplicationSpace").exists()
assert not Path("/KernelSpace").exists()
assert not Path("/run/dbus").exists()

# Applications cannot grant themselves services
# through the existing private User API channel.

channel = socket.socket(fileno=os.dup(0))
channel.settimeout(5)

channel.send(json.dumps({
    "version": 1,
    "operation": "network.service",
    "service": "nordcloud"
}).encode())

assert not json.loads(channel.recv(65536))["ok"]

channel.close()

endpoint = os.environ.get(
    "NORD_SERVICE_NORDCLOUD_SOCKET"
)

if endpoint is None:
    assert not Path("/run/nord-services").exists()
    Path("/data/network-state").write_text("offline")
else:
    assert endpoint == "/run/nord-services/nordcloud.sock"

    with socket.socket(
        socket.AF_UNIX, socket.SOCK_STREAM
    ) as connection:
        connection.settimeout(5)
        connection.connect(endpoint)
        connection.sendall(b"probe")
        connection.shutdown(socket.SHUT_WR)

        response = bytearray()

        while True:
            chunk = connection.recv(4096)
            if not chunk:
                break
            response.extend(chunk)

        assert response == b"NordCloud"

    Path("/data/network-state").write_text("authorized")
""")

        self.launcher.chmod(0o755)

        data = application_data(
            self.home, "test.runtime"
        )

        with socketserver.TCPServer(
            ("127.0.0.1", 0),
            EchoService
        ) as server:

            worker = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.1}
            )

            worker.start()

            try:
                with patch.dict(
                    linux_services.SERVICE_ENDPOINTS,
                    {"nordcloud": server.server_address}
                ):
                    for decision, expected in (
                        (False, "offline"),
                        (True, "authorized"),
                    ):
                        self.authorizer.return_value = (
                            decision
                        )

                        result = self.api.launch(
                            "test.runtime"
                        )

                        self.assertEqual(
                            result["exit_code"], 0
                        )

                        self.assertEqual(
                            (
                                data / "network-state"
                            ).read_text(),
                            expected
                        )

            finally:
                server.shutdown()
                worker.join()

        self.assertEqual(
            self.authorizer.call_count, 2
        )

        for call in self.authorizer.call_args_list:
            self.assertEqual(
                call.args[0].application,
                "test.runtime"
            )

            self.assertEqual(
                call.args[0].operation,
                "network.service"
            )

        print(
            "Registered service authorization validated."
        )


    def test_outbound_declaration_is_authoritative(self):
        for installed, reference in (
            (False, True),
            (True, False),
        ):
            with self.subTest(
                installed=installed,
                reference=reference
            ):
                self.write_manifest(
                    NordOSOutboundNetwork=installed
                )

                self.reference.write_bytes(
                    plistlib.dumps({
                        **self.identity,
                        "NordOSOutboundNetwork": reference,
                    })
                )

                app = self.api.information(
                    "test.runtime"
                )

                self.assertIs(
                    app["outbound_network"],
                    installed
                )

    def test_invalid_outbound_declarations(self):
        for declaration in (
            "true", "false", 1, 0, [], {}
        ):
            with self.subTest(declaration=declaration):
                self.write_manifest(
                    NordOSOutboundNetwork=declaration
                )

                self.assertEqual(
                    self.api.applications(), {}
                )

        self.authorizer.assert_not_called()

    def test_legacy_outbound_declaration_rejected(self):
        self.write_manifest(
            NordOSRuntimeProfile="legacy",
            NordOSOutboundNetwork=True
        )

        self.assertEqual(
            self.api.applications(), {}
        )

    def test_undeclared_outbound_never_granted(self):
        kernel = Mock()
        kernel.architecture.return_value = "amd64"
        kernel.execute_confined.return_value = 0

        self.reference.write_bytes(
            plistlib.dumps({
                **self.identity,
                "NordOSOutboundNetwork": True,
            })
        )

        with patch.object(
            self.backend, "kernel_api", kernel
        ):
            result = self.api.launch("test.runtime")

        self.assertEqual(result["exit_code"], 0)

        self.assertNotIn(
            "outbound",
            kernel.execute_confined.call_args.kwargs
        )

        self.authorizer.assert_not_called()
        kernel.execute.assert_not_called()

    def test_outbound_requires_explicit_authorization(self):
        self.write_manifest(
            NordOSOutboundNetwork=True
        )

        kernel = Mock()
        kernel.architecture.return_value = "amd64"
        kernel.execute_confined.return_value = 0

        for decision in (True, False, None, 1):
            with self.subTest(decision=decision):
                self.authorizer.reset_mock()
                self.authorizer.return_value = decision
                kernel.reset_mock()

                with patch.object(
                    self.backend, "kernel_api", kernel
                ):
                    result = self.api.launch(
                        "test.runtime"
                    )

                self.assertEqual(result["exit_code"], 0)

                self.assertEqual(
                    kernel.execute_confined.call_args.kwargs.get(
                        "outbound", False
                    ),
                    decision is True
                )

                self.authorizer.assert_called_once()

                permission = (
                    self.authorizer.call_args.args[0]
                )

                self.assertEqual(
                    permission.application,
                    "test.runtime"
                )

                self.assertEqual(
                    permission.operation,
                    "network.outbound"
                )

                self.assertEqual(
                    permission.location,
                    "Network"
                )

                kernel.execute.assert_not_called()

    def test_independent_network_permissions(self):
        self.write_manifest(
            NordOSServiceCapabilities=["nordcloud"],
            NordOSOutboundNetwork=True
        )

        kernel = Mock()
        kernel.architecture.return_value = "amd64"
        kernel.execute_confined.return_value = 0

        for service in (False, True):
            for outbound in (False, True):
                with self.subTest(
                    service=service,
                    outbound=outbound
                ):
                    decisions = {
                        "network.service": service,
                        "network.outbound": outbound,
                    }

                    self.authorizer.reset_mock()
                    kernel.reset_mock()

                    self.authorizer.side_effect = (
                        lambda permission:
                            decisions[permission.operation]
                    )

                    with patch.object(
                        self.backend, "kernel_api", kernel
                    ):
                        result = self.api.launch(
                            "test.runtime"
                        )

                    self.assertEqual(
                        result["exit_code"], 0
                    )

                    options = (
                        kernel.execute_confined.call_args.kwargs
                    )

                    self.assertEqual(
                        options.get("services", ()),
                        ("nordcloud",) if service else ()
                    )

                    self.assertIs(
                        options.get("outbound", False),
                        outbound
                    )

                    self.assertEqual(
                        self.authorizer.call_count, 2
                    )

                    kernel.execute.assert_not_called()

    @unittest.skipUnless(
        os.environ.get("NORD_TEST_OUTBOUND") == "1",
        "Live outbound validation not requested"
    )
    def test_live_registered_outbound_authorization(self):
        self.write_manifest(
            NordOSOutboundNetwork=True
        )

        self.launcher.write_text("""#!/usr/bin/python3
import http.client
import json
import os
import socket
import ssl

from pathlib import Path

for path in (
    "/UserSpace",
    "/ApplicationSpace",
    "/KernelSpace",
    "/run/dbus",
    "/dev/net/tun",
):
    assert not Path(path).exists()

status = dict(
    line.split(":", 1)
    for line in Path(
        "/proc/self/status"
    ).read_text().splitlines()
)

assert os.getuid() != 0
assert status["NoNewPrivs"].strip() == "1"
assert int(status["CapEff"].strip(), 16) == 0

# The application cannot authorize itself.

with socket.socket(fileno=os.dup(0)) as channel:
    channel.settimeout(5)

    channel.send(json.dumps({
        "version": 1,
        "operation": "network.outbound"
    }).encode())

    response = json.loads(channel.recv(65536))

    assert not response["ok"]

if not Path("/etc/resolv.conf").exists():
    # Offline execution must lack an outbound route.

    routes = Path("/proc/net/route").read_text()

    assert len(routes.splitlines()) == 1

    Path("/data/outbound-result").write_text("offline")

else:
    assert "nameserver 10.0.2.3" in Path(
        "/etc/resolv.conf"
    ).read_text()

    connection = http.client.HTTPSConnection(
        "example.com",
        timeout=10,
        context=ssl.create_default_context()
    )

    try:
        connection.request("GET", "/")

        response = connection.getresponse()

        assert 200 <= response.status < 400
        assert response.read(4096)

        print("Registered HTTPS status:", response.status)

    finally:
        connection.close()

    Path("/data/outbound-result").write_text("authorized")
""")

        self.launcher.chmod(0o755)

        data = application_data(
            self.home, "test.runtime"
        )

        for decision, expected in (
            (False, "offline"),
            (True, "authorized"),
        ):
            self.authorizer.return_value = decision

            result = self.api.launch("test.runtime")

            self.assertEqual(result["exit_code"], 0)

            self.assertEqual(
                (data / "outbound-result").read_text(),
                expected
            )

        self.assertEqual(
            self.authorizer.call_count, 2
        )

        for call in self.authorizer.call_args_list:
            permission = call.args[0]

            self.assertEqual(
                permission.application,
                "test.runtime"
            )

            self.assertEqual(
                permission.operation,
                "network.outbound"
            )

        print(
            "Registered outbound authorization validated."
        )


if __name__ == "__main__":
    unittest.main()
