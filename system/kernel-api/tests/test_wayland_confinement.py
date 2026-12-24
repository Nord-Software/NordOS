import os
import socket
import stat
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from nord_kernel_api import KernelAPI, KernelAPIError

from nord_kernel_api.adapters.linux_graphics import (
    graphical_arguments,
    wayland_endpoint,
)


class IsolatedDisplayTest(unittest.TestCase):

    def setUp(self):
        self.runtime = Path("/run/user/1000")
        self.session = Path("/run/nord-isolated-1000-test_01")
        self.display = self.session / "runtime/wayland-0"
        self.entries = {
            self.runtime: (stat.S_IFDIR | 0o700, 1000, 1001),
            self.session: (stat.S_IFDIR | 0o711, 0, 0),
            self.display.parent: (stat.S_IFDIR | 0o710, 107, 1001),
            self.display: (stat.S_IFSOCK | 0o660, 107, 1001),
        }

        def lookup(path):
            mode, uid, gid = self.entries[path]
            return SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=gid)

        self.enterContext(patch.dict(os.environ, {
            "XDG_RUNTIME_DIR": str(self.runtime),
            "WAYLAND_DISPLAY": str(self.display),
        }))
        self.enterContext(patch("os.geteuid", return_value=1000))
        self.enterContext(patch("os.getegid", return_value=1001))
        self.authority = self.enterContext(patch(
            "pwd.getpwnam", return_value=SimpleNamespace(pw_uid=107)
        ))
        self.enterContext(patch.object(Path, "lstat", lookup))

    def test_only_the_public_display_is_bound(self):
        arguments = graphical_arguments()
        self.authority.assert_called_once_with("nord-compositor")
        i = arguments.index("--ro-bind")
        self.assertEqual(arguments[i + 1:i + 3], [
            str(self.display), "/run/nord-wayland/wayland-0"
        ])
        self.assertEqual(arguments.count("--ro-bind"), 1)
        self.assertNotIn(str(self.display.parent), arguments)

    def test_wrong_account_or_private_socket_is_rejected(self):
        for display in (
            str(self.display).replace("-1000-", "-1002-"),
            str(self.display) + "-execution.control",
            str(self.display.parent / "../runtime/wayland-0"),
            "/tmp/test-display",
        ):
            with self.subTest(display=display), patch.dict(
                os.environ, {"WAYLAND_DISPLAY": display}
            ), self.assertRaises(KernelAPIError):
                wayland_endpoint()

    def test_each_component_must_match_the_launchers_ownership_and_mode(self):
        for path, (mode, uid, gid) in self.entries.items():
            cases = [(mode, uid + 1, gid), (stat.S_IFLNK | 0o777, uid, gid),
                     (mode | 0o002, uid, gid)]
            if path in (self.display.parent, self.display):
                cases.append((mode, uid, gid + 1))
            for entry in cases:
                with self.subTest(path=path, entry=entry), patch.dict(
                    self.entries, {path: entry}
                ), self.assertRaises(KernelAPIError):
                    wayland_endpoint()

    def test_missing_or_shared_compositor_identity_is_rejected(self):
        for uid in (0, 1000):
            self.authority.return_value = SimpleNamespace(pw_uid=uid)
            with self.assertRaises(KernelAPIError):
                wayland_endpoint()
        self.authority.side_effect = KeyError()
        with self.assertRaises(KernelAPIError):
            wayland_endpoint()


class WaylandConfinementTest(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.app = self.root / "application"
        self.data = self.root / "data"
        self.runtime = self.root / "session"

        for directory in (
            self.app, self.data, self.runtime
        ):
            directory.mkdir(mode=0o700)

        self.program = self.app / "launch"

        self.program.write_text(
            "#!/bin/sh\nexit 0\n"
        )

        self.program.chmod(0o755)

    def session_environment(self):
        return patch.dict(
            os.environ,
            {
                "XDG_RUNTIME_DIR": str(self.runtime),
                "WAYLAND_DISPLAY": "test-display",
            }
        )

    def server(self):
        server = socket.socket(
            socket.AF_UNIX,
            socket.SOCK_STREAM
        )

        self.addCleanup(server.close)

        server.bind(
            str(self.runtime / "test-display")
        )

        server.listen(1)
        server.settimeout(5)

        return server

    def test_graphical_capability_contract(self):
        adapter = Mock()
        adapter.execute_confined.return_value = 0

        api = KernelAPI(adapter)

        api.execute_confined(
            self.app,
            "launch",
            self.data,
            graphical=True
        )

        adapter.execute_confined.assert_called_once_with(
            self.app,
            Path("launch"),
            self.data,
            (),
            graphical=True
        )

    def test_invalid_graphical_capability(self):
        adapter = Mock()

        with self.assertRaises(KernelAPIError):
            KernelAPI(adapter).execute_confined(
                self.app,
                "launch",
                self.data,
                graphical="true"
            )

        adapter.execute_confined.assert_not_called()

    def test_valid_wayland_endpoint(self):
        self.server()

        with self.session_environment():
            self.assertEqual(
                wayland_endpoint(),
                self.runtime / "test-display"
            )

    def test_invalid_wayland_endpoints(self):
        with self.session_environment():

            with self.assertRaises(KernelAPIError):
                wayland_endpoint()

            endpoint = (
                self.runtime / "test-display"
            )

            endpoint.write_text("Not a socket")

            with self.assertRaises(KernelAPIError):
                wayland_endpoint()

            endpoint.unlink()

            self.server()

            alias = self.runtime / "alias"
            alias.symlink_to(endpoint)

            for display in (
                "alias",
                "../test-display",
                "/tmp/test-display",
                "",
            ):
                with patch.dict(
                    os.environ,
                    {"WAYLAND_DISPLAY": display}
                ):
                    with self.assertRaises(KernelAPIError):
                        wayland_endpoint()

    def test_insecure_session_directory(self):
        self.server()
        self.runtime.chmod(0o755)

        with self.session_environment():
            with self.assertRaises(KernelAPIError):
                wayland_endpoint()

    @unittest.skipUnless(
        os.environ.get("NORD_TEST_CONFINEMENT") == "1",
        "Live namespace validation not requested"
    )
    def test_live_private_graphical_socket(self):
        server = self.server()

        (self.runtime / "private-session-data").write_text(
            "This must remain inaccessible"
        )


        control = socket.socket(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        )
        self.addCleanup(control.close)

        control_path = self.runtime / "test-display-execution.control"
        control.bind(str(control_path))
        control.listen(1)

        self.program.write_text(
            '#!/usr/bin/python3\n'
            'import os\n'
            'import socket\n'
            'from pathlib import Path\n'
            'runtime = Path(os.environ["XDG_RUNTIME_DIR"])\n'
            'assert runtime == Path("/run/nord-wayland")\n'
            'assert runtime.stat().st_mode & 0o777 == 0o700\n'
            'assert os.environ["WAYLAND_DISPLAY"] == "wayland-0"\n'
            'assert sorted(p.name for p in runtime.iterdir()) == ["wayland-0"]\n'
            'assert not (runtime / "wayland-0-execution.control").exists()\n'
            'assert not Path("/run/nord-wayland/test-display-execution.control").exists()\n'
            'assert not Path("/UserSpace").exists()\n'
            'assert not Path("/ApplicationSpace").exists()\n'
            'assert not Path("/dev/dri").exists()\n'
            'assert "DBUS_SESSION_BUS_ADDRESS" not in os.environ\n'
            'with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:\n'
            '    connection.settimeout(5)\n'
            '    connection.connect(str(runtime / "wayland-0"))\n'
            '    connection.sendall(b"graphical capability validated")\n'
        )

        with self.session_environment():
            result = KernelAPI().execute_confined(
                self.app,
                "launch",
                self.data,
                graphical=True
            )

        self.assertEqual(result, 0)

        connection, _ = server.accept()

        with connection:
            connection.settimeout(5)

            self.assertEqual(
                connection.recv(1024),
                b"graphical capability validated"
            )

        print("Private graphical socket validated.")

    @unittest.skipUnless(
        os.environ.get("NORD_TEST_WAYLAND") == "1",
        "Live compositor handshake not requested"
    )
    def test_live_wayland_compositor(self):
        self.program.write_text(
            '#!/usr/bin/python3\n'
            'import ctypes\n'
            'import signal\n'
            'signal.alarm(5)\n'
            'wayland = ctypes.CDLL("libwayland-client.so.0")\n'
            'wayland.wl_display_connect.argtypes = [ctypes.c_char_p]\n'
            'wayland.wl_display_connect.restype = ctypes.c_void_p\n'
            'wayland.wl_display_roundtrip.argtypes = [ctypes.c_void_p]\n'
            'wayland.wl_display_roundtrip.restype = ctypes.c_int\n'
            'wayland.wl_display_disconnect.argtypes = [ctypes.c_void_p]\n'
            'wayland.wl_display_disconnect.restype = None\n'
            'display = wayland.wl_display_connect(None)\n'
            'assert display, "Could not connect to compositor"\n'
            'try:\n'
            '    assert wayland.wl_display_roundtrip(display) >= 0\n'
            'finally:\n'
            '    wayland.wl_display_disconnect(display)\n'
            'print("Live Wayland compositor handshake validated.")\n'
        )

        result = KernelAPI().execute_confined(
            self.app,
            "launch",
            self.data,
            graphical=True
        )

        self.assertEqual(result, 0)


    @unittest.skipUnless(
        os.environ.get("NORD_TEST_WAYLAND") == "1",
        "Live compositor security validation not requested"
    )
    def test_live_compositor_protocol_isolation(self):
        import shlex
        import subprocess

        source = Path(__file__).with_name(
            "wayland_security_probe.c"
        )

        flags = shlex.split(
            subprocess.check_output(
                [
                    "pkg-config",
                    "--cflags",
                    "--libs",
                    "wayland-client"
                ],
                text=True
            )
        )

        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(source),
                "-o",
                str(self.program),
                *flags
            ],
            check=True
        )

        self.program.chmod(0o755)

        result = KernelAPI().execute_confined(
            self.app,
            "launch",
            self.data,
            graphical=True
        )

        self.assertEqual(result, 0)


if __name__ == "__main__":
    unittest.main()
