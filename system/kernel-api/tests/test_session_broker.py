import array
import fcntl
import json
import socket
import threading
import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock

from nord_user_api.large_requests import (
    LARGE_REQUEST_MARKER,
    LARGE_RESPONSE_MARKER,
    MAX_RESPONSE_BYTES,
    MAX_REQUEST_BYTES,
    REQUIRED_SEALS,
)
from nord_kernel_api import KernelAPI
from nord_user_api.api import UserAPI
from nord_user_api.permission_registry import PermissionRegistry
from nord_user_api.confined_session import (
    MAX_MESSAGE_BYTES,
    SessionBroker,
    run_confined_session,
)


class SessionBrokerTest(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.documents = self.home / "Documents"

        self.documents.mkdir(parents=True)

        self.authorizer = Mock(return_value=True)

        self.api = UserAPI(
            home=self.home,
            authorizer=self.authorizer
        )

        self.api.permission_manager._permission_registry = (
            PermissionRegistry(
                self.home / ".nord-resource-broker"
                / "permissions.sqlite3"
            )
        )

        self.broker = SessionBroker(
            self.api, "test.application"
        )

    def request(self, **fields):
        return self.broker.handle(
            json.dumps({
                "version": 1,
                **fields
            }).encode("utf-8")
        )

    def test_session_identity_is_authoritative(self):
        response = self.request(
            operation="documents.folders"
        )

        self.assertTrue(response["ok"])

        permission = self.authorizer.call_args.args[0]

        self.assertEqual(
            permission.application,
            "test.application"
        )

    def test_identity_spoofing_is_rejected(self):
        response = self.request(
            operation="documents.folders",
            application="another.application"
        )

        self.assertFalse(response["ok"])
        self.authorizer.assert_not_called()

    def test_authorized_application_discovery(self):
        records = [{
            "id": "nord-write",
            "name": "Nord Write",
            "environment": "nordos",
            "status": "installed",
            "runtime_available": True,
        }]

        self.api.discover_applications = Mock(
            return_value=records
        )

        response = self.request(
            operation="applications.discover"
        )

        self.assertTrue(response["ok"], response)
        self.assertEqual(response["result"], records)
        self.api.discover_applications.assert_called_once_with()

        self.authorizer.assert_called_once()
        permission = self.authorizer.call_args.args[0]

        self.assertEqual(
            permission.application, "test.application"
        )
        self.assertEqual(
            permission.operation, "applications.discover"
        )
        self.assertEqual(permission.location, "Applications")

    def exchange_discovery(self, **parameters):
        server, client = socket.socketpair(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        )

        with server, client:
            client.settimeout(5)

            worker = threading.Thread(
                target=self.broker.serve,
                args=(server,)
            )
            worker.start()

            descriptors = array.array("i")

            try:
                client.send(json.dumps({
                    "version": 1,
                    "operation": "applications.discover",
                    **parameters
                }).encode("utf-8"))

                packet, ancillary, flags, _ = client.recvmsg(
                    MAX_MESSAGE_BYTES + 1,
                    socket.CMSG_SPACE(
                        4 * descriptors.itemsize
                    ),
                    socket.MSG_CMSG_CLOEXEC
                )

                for level, kind, data in ancillary:
                    self.assertEqual(level, socket.SOL_SOCKET)
                    self.assertEqual(kind, socket.SCM_RIGHTS)
                    descriptors.frombytes(
                        data[:len(data) -
                             len(data) % descriptors.itemsize]
                    )

                self.assertFalse(
                    flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
                )

                if packet == LARGE_RESPONSE_MARKER:
                    self.assertEqual(len(descriptors), 1)

                    fd = descriptors[0]
                    seals = fcntl.fcntl(fd, fcntl.F_GET_SEALS)

                    self.assertEqual(
                        seals & REQUIRED_SEALS,
                        REQUIRED_SEALS
                    )

                    size = os.fstat(fd).st_size

                    self.assertGreater(size, MAX_MESSAGE_BYTES)
                    self.assertLessEqual(size, MAX_RESPONSE_BYTES)

                    with os.fdopen(
                        fd, "rb", closefd=False
                    ) as stream:
                        packet = stream.read()

                    self.assertEqual(len(packet), size)
                else:
                    self.assertEqual(len(descriptors), 0)

                return json.loads(packet)

            finally:
                for fd in descriptors:
                    os.close(fd)

                client.shutdown(socket.SHUT_RDWR)
                worker.join(timeout=5)
                self.assertFalse(worker.is_alive())

    def large_discovery_fixture(self):
        records = [
            {
                "id": f"application-{index}",
                "name": f"Application {index}",
                "environment": "nordos",
                "version": "1.0.0",
                "category": "Utilities",
                "status": "installed",
                "runtime_available": True,
            }
            for index in range(2048)
        ]

        self.api.discover_applications = Mock(
            return_value=records
        )

        return records

    def test_large_discovery_response(self):
        records = self.large_discovery_fixture()

        response = self.exchange_discovery(
            response_transport="sealed-memfd-v1"
        )

        self.assertTrue(response["ok"], response)
        self.assertEqual(response["result"], records)
        self.authorizer.assert_called_once()

    def test_large_discovery_requires_negotiation(self):
        self.large_discovery_fixture()

        response = self.exchange_discovery()

        self.assertFalse(response["ok"])
        self.assertEqual(
            response["error"], "Response too large."
        )

    def test_discovery_rejects_invalid_transport(self):
        self.api.discover_applications = Mock()

        response = self.request(
            operation="applications.discover",
            response_transport="unsupported"
        )

        self.assertFalse(response["ok"])
        self.authorizer.assert_not_called()
        self.api.discover_applications.assert_not_called()

    def test_large_discovery_respects_denial(self):
        self.large_discovery_fixture()
        self.authorizer.return_value = False

        response = self.exchange_discovery(
            response_transport="sealed-memfd-v1"
        )

        self.assertFalse(response["ok"])
        self.api.discover_applications.assert_not_called()

    def test_denied_application_discovery(self):
        self.authorizer.return_value = False
        self.api.discover_applications = Mock()

        response = self.request(
            operation="applications.discover"
        )

        self.assertFalse(response["ok"])
        self.api.discover_applications.assert_not_called()

    def test_application_discovery_rejects_identity_spoofing(self):
        self.api.discover_applications = Mock()

        response = self.request(
            operation="applications.discover",
            application="nord-software"
        )

        self.assertFalse(response["ok"])
        self.authorizer.assert_not_called()
        self.api.discover_applications.assert_not_called()

    def test_application_discovery_rejects_extra_fields(self):
        self.api.discover_applications = Mock()

        response = self.request(
            operation="applications.discover",
            include_private_metadata=True
        )

        self.assertFalse(response["ok"])
        self.authorizer.assert_not_called()
        self.api.discover_applications.assert_not_called()

    def test_unapproved_operations_are_rejected(self):
        for operation in (
            "applications.launch",
            "applications.open",
            "kernel.execute",
            "power.request",
        ):
            with self.subTest(operation=operation):
                self.assertFalse(
                    self.request(
                        operation=operation
                    )["ok"]
                )

        self.authorizer.assert_not_called()

    def test_user_denial_prevents_document_creation(self):
        self.authorizer.return_value = False

        response = self.request(
            operation="documents.export_text",
            filename="denied.txt",
            text="Private content"
        )

        self.assertFalse(response["ok"])

        self.assertFalse(
            (self.documents / "denied.txt").exists()
        )

    def test_authorized_document_creation(self):
        response = self.request(
            operation="documents.export_text",
            filename="allowed.txt",
            text="Authorized content"
        )

        self.assertTrue(response["ok"])

        self.assertEqual(
            (self.documents / "allowed.txt").read_text(),
            "Authorized content"
        )

    def test_authorized_document_deletion(self):
        document = self.documents / "allowed.txt"
        document.write_text("Authorized deletion.")

        response = self.request(
            operation="documents.delete",
            filename="allowed.txt",
        )

        self.assertTrue(response["ok"], response)
        self.assertTrue(response["result"]["deleted"])
        self.assertFalse(document.exists())

        self.authorizer.assert_called_once()
        permission = self.authorizer.call_args.args[0]

        self.assertEqual(permission.operation, "documents.delete")
        self.assertEqual(permission.filename, "allowed.txt")
        self.assertEqual(permission.application, "test.application")

    def test_denied_document_deletion(self):
        document = self.documents / "protected.txt"
        document.write_text("Preserve this document.")

        self.authorizer.return_value = False

        response = self.request(
            operation="documents.delete",
            filename="protected.txt",
        )

        self.assertFalse(response["ok"])
        self.assertEqual(
            document.read_text(),
            "Preserve this document.",
        )

    def test_document_deletion_rejects_non_regular_files(self):
        original = self.documents / "original.txt"
        original.write_text("Original content")

        alias = self.documents / "alias"
        alias.symlink_to(original)

        folder = self.documents / "folder"
        folder.mkdir()

        fifo = self.documents / "fifo"
        os.mkfifo(fifo)

        for filename in ("alias", "folder", "fifo"):
            with self.subTest(filename=filename):
                response = self.request(
                    operation="documents.delete",
                    filename=filename,
                )

                self.assertFalse(response["ok"])

        self.assertTrue(alias.is_symlink())
        self.assertTrue(folder.is_dir())
        self.assertTrue(fifo.exists())
        self.assertEqual(original.read_text(), "Original content")

        self.authorizer.assert_not_called()

    def test_document_deletion_rejects_invalid_paths(self):
        for filename in (
            "../outside.txt",
            "/tmp/outside.txt",
            ".hidden",
        ):
            with self.subTest(filename=filename):
                response = self.request(
                    operation="documents.delete",
                    filename=filename,
                )
                self.assertFalse(response["ok"])

        self.authorizer.assert_not_called()

    def test_document_deletion_rejects_missing_file(self):
        response = self.request(
            operation="documents.delete",
            filename="missing.txt",
        )

        self.assertFalse(response["ok"])
        self.authorizer.assert_not_called()

    def test_document_deletion_rejects_replacement_during_prompt(self):
        document = self.documents / "document.txt"
        document.write_text("Original content")

        def authorize(permission):
            replacement = self.documents / "replacement.txt"
            replacement.write_text("Replacement content")
            os.replace(replacement, document)
            return True

        self.authorizer.side_effect = authorize

        response = self.request(
            operation="documents.delete",
            filename="document.txt",
        )

        self.assertFalse(response["ok"])
        self.assertEqual(
            document.read_text(),
            "Replacement content",
        )

    def test_document_deletion_rejects_changes_during_prompt(self):
        document = self.documents / "document.txt"
        document.write_text("Original content")

        def authorize(permission):
            document.write_text("Externally modified document.")
            return True

        self.authorizer.side_effect = authorize

        response = self.request(
            operation="documents.delete",
            filename="document.txt",
        )

        self.assertFalse(response["ok"])
        self.assertEqual(
            document.read_text(),
            "Externally modified document.",
        )

    def test_invalid_messages_are_rejected(self):
        for message in (
            b"not-json",
            b"null",
            b"[]",
            b'{"version":true,"operation":"documents.folders"}',
            b'{"version":1,"operation":[]}',
            b"x" * (MAX_MESSAGE_BYTES + 1),
        ):
            with self.subTest(message=message[:30]):
                self.assertFalse(
                    self.broker.handle(message)["ok"]
                )

        self.authorizer.assert_not_called()

    @unittest.skipUnless(
        os.environ.get("NORD_TEST_CONFINEMENT") == "1",
        "Live namespace validation not requested"
    )
    def test_live_confined_user_api_session(self):
        application = self.root / "application"
        data = self.root / "data"

        application.mkdir(mode=0o700)
        data.mkdir(mode=0o700)

        program = application / "launch"

        program.write_text(
            '#!/usr/bin/python3\n'
            'import json\n'
            'import os\n'
            'import socket\n'
            'from pathlib import Path\n'
            'assert not Path("/UserSpace").exists()\n'
            'assert os.environ.get("NORD_USER_API_CHANNEL") == "stdin-seqpacket-v1"\n'
            'channel = socket.socket(fileno=os.dup(0))\n'
            'channel.settimeout(5)\n'
            'def request(**fields):\n'
            '    message = {"version": 1, **fields}\n'
            '    channel.send(json.dumps(message).encode())\n'
            '    return json.loads(channel.recv(65536))\n'
            'assert not request(operation="applications.launch")["ok"]\n'
            'assert not request(operation="documents.folders", application="forged")["ok"]\n'
            'assert request(operation="documents.folders")["ok"]\n'
            'assert not request(operation="documents.export_text", filename="denied.txt", text="denied")["ok"]\n'
            'assert request(operation="documents.export_text", filename="allowed.txt", text="from sandbox")["ok"]\n'
            'channel.close()\n'
            'print("Live confined User API communication validated.")\n'
        )

        program.chmod(0o755)

        self.authorizer.side_effect = (
            lambda permission:
                permission.filename != "denied.txt"
        )

        result = run_confined_session(
            self.api,
            KernelAPI(),
            "test.application",
            application,
            "launch",
            data
        )

        self.assertEqual(result, 0)

        self.assertFalse(
            (self.documents / "denied.txt").exists()
        )

        self.assertEqual(
            (self.documents / "allowed.txt").read_text(),
            "from sandbox"
        )

        self.assertEqual(
            self.authorizer.call_count, 3
        )

        for call in self.authorizer.call_args_list:
            self.assertEqual(
                call.args[0].application,
                "test.application"
            )


    def descriptor_exchange(self, fd, packet=None):
        server, client = socket.socketpair(
            socket.AF_UNIX,
            socket.SOCK_SEQPACKET
        )

        with server, client:
            client.settimeout(5)

            worker = threading.Thread(
                target=self.broker.serve,
                args=(server,)
            )

            worker.start()

            try:
                client.sendmsg(
                    [packet or LARGE_REQUEST_MARKER],
                    [(
                        socket.SOL_SOCKET,
                        socket.SCM_RIGHTS,
                        array.array("i", [fd])
                    )]
                )

                return json.loads(client.recv(65536))

            finally:
                client.shutdown(socket.SHUT_RDWR)
                worker.join()

    def make_request_file(self, message, sealed=True):
        fd = os.memfd_create(
            "nord-test-request",
            os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING
        )

        self.addCleanup(os.close, fd)

        with os.fdopen(fd, "wb", closefd=False) as stream:
            stream.write(message)

        if sealed:
            fcntl.fcntl(
                fd,
                fcntl.F_ADD_SEALS,
                REQUIRED_SEALS
            )

        return fd

    def test_large_sealed_document_export(self):
        text = "A winter morning.\n" * 65536

        message = json.dumps({
            "version": 1,
            "operation": "documents.export_text",
            "filename": "manuscript.txt",
            "text": text,
        }).encode("utf-8")

        response = self.descriptor_exchange(
            self.make_request_file(message)
        )

        self.assertTrue(response["ok"])

        self.assertEqual(
            (self.documents / "manuscript.txt").read_text(),
            text
        )

        self.authorizer.assert_called_once()

    def test_unsealed_request_is_rejected(self):
        fd = self.make_request_file(
            b"x" * 131072,
            sealed=False
        )

        response = self.descriptor_exchange(fd)

        self.assertFalse(response["ok"])
        self.authorizer.assert_not_called()

    def test_oversized_sealed_request_is_rejected(self):
        fd = self.make_request_file(
            b"",
            sealed=False
        )

        os.ftruncate(fd, MAX_REQUEST_BYTES + 1)

        fcntl.fcntl(
            fd,
            fcntl.F_ADD_SEALS,
            REQUIRED_SEALS
        )

        response = self.descriptor_exchange(fd)

        self.assertFalse(response["ok"])
        self.authorizer.assert_not_called()

    def test_unexpected_descriptor_is_rejected(self):
        fd = self.make_request_file(
            b"x" * 131072
        )

        response = self.descriptor_exchange(
            fd,
            b'{"version":1,"operation":"documents.folders"}'
        )

        self.assertFalse(response["ok"])
        self.authorizer.assert_not_called()

    @unittest.skipUnless(
        os.environ.get("NORD_TEST_CONFINEMENT") == "1",
        "Live namespace validation not requested"
    )
    def test_live_confined_large_export(self):
        application = self.root / "large-application"
        data = self.root / "large-data"

        application.mkdir(mode=0o700)
        data.mkdir(mode=0o700)

        program = application / "launch"

        program.write_text("""#!/usr/bin/python3
import array
import fcntl
import json
import os
import socket

assert os.environ["NORD_USER_API_LARGE_REQUESTS"] == "sealed-memfd-v1"

channel = socket.socket(fileno=os.dup(0))
channel.settimeout(5)

def export(filename):
    message = json.dumps({
        "version": 1,
        "operation": "documents.export_text",
        "filename": filename,
        "text": "NordOS manuscript.\\n" * 65536
    }).encode("utf-8")

    fd = os.memfd_create(
        "manuscript",
        os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING
    )

    try:
        with os.fdopen(fd, "wb", closefd=False) as stream:
            stream.write(message)

        fcntl.fcntl(
            fd,
            fcntl.F_ADD_SEALS,
            fcntl.F_SEAL_WRITE |
            fcntl.F_SEAL_SHRINK |
            fcntl.F_SEAL_GROW |
            fcntl.F_SEAL_SEAL
        )

        channel.sendmsg(
            [b"NORD-USER-API-FD/1"],
            [(socket.SOL_SOCKET,
              socket.SCM_RIGHTS,
              array.array("i", [fd]))]
        )

    finally:
        os.close(fd)

    return json.loads(channel.recv(65536))

assert not export("denied.txt")["ok"]
assert export("large.txt")["ok"]

channel.close()

print("Live sealed document transport validated.")
""")

        program.chmod(0o755)

        self.authorizer.side_effect = (
            lambda permission:
                permission.filename != "denied.txt"
        )

        result = run_confined_session(
            self.api,
            KernelAPI(),
            "test.application",
            application,
            "launch",
            data
        )

        self.assertEqual(result, 0)

        self.assertFalse(
            (self.documents / "denied.txt").exists()
        )

        self.assertEqual(
            (self.documents / "large.txt").read_text(),
            "NordOS manuscript.\n" * 65536
        )

        self.assertEqual(
            self.authorizer.call_count, 2
        )

        for call in self.authorizer.call_args_list:
            self.assertEqual(
                call.args[0].application,
                "test.application"
            )


if __name__ == "__main__":
    unittest.main()
