"""Trusted folder permissions through the per-execution virtual home."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from nord_kernel_api import KernelAPIError
from nord_kernel_api.adapters import linux_runtime
from nord_kernel_api.adapters.linux_virtual_home import ReadOnlyDirectory, virtual_home_arguments
from nord_user_api import cli
from nord_user_api.connections import ConnectionRegistry
from nord_user_api.linux_resource_execution import LinuxResourceExecution
from nord_user_api.permission_manager import PermissionManager
from nord_user_api.permission_registry import PermissionRegistry
from nord_user_api.resource_grants import ResourcePermissionError
from test_resource_session import MockAdapter


class HomeProjectionTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.home)))
        self.app = "music-app"
        self.relative = Path("Music/Samples")
        self.samples = self.home / self.relative
        (self.samples / "Kit/Empty").mkdir(parents=True)
        self.track = self.samples / "Kit/Kick.wav"
        self.track.write_bytes(b"original")
        self.db = PermissionRegistry(self.home / "broker/permissions.db")
        self.manager = PermissionManager(lambda request: True, self.db, home=self.home)

    def execution(self, app=None):
        adapter = MockAdapter()
        adapter.transport = Mock()
        adapter.transport.mount_point.return_value = Path("/run/user") / str(os.getuid()) / "doc"
        return LinuxResourceExecution(app or self.app, permission_manager=self.manager,
                                      registry=ConnectionRegistry(self.home / "connections"),
                                      adapter=adapter)

    def grant(self):
        return self.manager.grant_directory_permission(self.app, self.samples, read_only=True)

    @staticmethod
    def arguments(options):
        return virtual_home_arguments(options["virtual_home"], options.get("virtual_home_mounts"),
                                      resource_identities=options["resource_identities"])

    def test_snapshot_isolated_fresh_and_excluded_from_writeback(self):
        self.assertEqual(self.grant(), self.grant())
        (self.samples / ".private").write_text("hidden")
        (self.samples / "link").symlink_to(self.track)
        (self.samples / "program").touch(mode=0o700)
        with self.execution() as first:
            options = first.kernel_options()
            mount = options["virtual_home_mounts"][self.relative]
            self.assertIsInstance(mount, ReadOnlyDirectory)
            self.assertFalse(options["virtual_home"])
            self.assertFalse(first.adapter.resources)
            self.assertIsNone(first._writeback_monitor)
            self.assertEqual(list(mount.source.iterdir()), [mount.source / "Kit"])
            self.assertTrue((mount.source / "Kit/Empty").is_dir())
            args = self.arguments(options)
            i = args.index("--ro-bind")
            self.assertEqual(args[i + 1:i + 3], [str(mount.source), "/home/nord/Music/Samples"])
            self.assertNotIn(str(self.samples), args)
            self.track.write_bytes(b"new version")
            with self.execution() as second:
                copy = second.kernel_options()["virtual_home_mounts"][self.relative].source
                self.assertNotEqual(copy, mount.source)
                self.assertEqual((copy / "Kit/Kick.wav").read_bytes(), b"new version")
                self.assertEqual((mount.source / "Kit/Kick.wav").read_bytes(), b"original")
            self.assertFalse(copy.exists())
        self.assertFalse(mount.source.exists())

    def test_other_app_and_untrusted_requests_cannot_acquire_library(self):
        key = self.grant()
        self.assertFalse(self.manager.revoke_directory_permission("other", key))
        with self.execution("other") as execution:
            self.assertNotIn("virtual_home_mounts", execution.kernel_options())
            self.assertFalse(self.manager.authorize_capability(
                execution.identity, "directories.read", "directory", "read", "persistent"))

    def test_revoked_grant_never_revives_in_an_existing_execution(self):
        key = self.grant()
        with self.execution() as execution:
            self.assertTrue(self.manager.revoke_directory_permission(self.app, key))
            self.assertNotEqual(self.grant(), key)
            self.assertNotIn("virtual_home_mounts", execution.kernel_options())
        with self.execution() as fresh:
            self.assertIn(self.relative, fresh.kernel_options()["virtual_home_mounts"])

    def test_ambiguous_grants_denied_in_both_orders(self):
        key = self.grant()
        for folder in (self.samples.parent, self.samples, self.samples / "Kit"):
            with self.assertRaises(ResourcePermissionError):
                self.manager.grant_directory_permission(self.app, folder)
        with self.assertRaises(ResourcePermissionError):
            self.manager.grant_document_permission(self.app, self.track)
        self.manager.revoke_directory_permission(self.app, key)
        self.manager.grant_document_permission(self.app, self.track)
        with self.assertRaises(ResourcePermissionError):
            self.grant()

    def test_revoked_sibling_is_removed_before_writable_bind(self):
        project = self.samples.parent / "Song"
        other = project.with_name("Other")
        for file in (project, other):
            file.write_text("init")
        self.manager.grant_document_permission(self.app, project)
        key = self.manager.grant_document_permission(self.app, other)
        self.grant()
        with self.execution() as execution:
            self.manager.revoke_document_permission(self.app, key)
            options = execution.kernel_options()
            self.assertEqual(set(options["virtual_home"]), {Path("Music/Song")})
            writable = options["virtual_home_mounts"][Path("Music")]
            self.assertEqual(list(writable.iterdir()), [writable / "Song"])
            self.assertEqual(len(execution.adapter.resources), 1)
            args = self.arguments(options)
            self.assertLess(args.index("--bind"), args.index("--ro-bind"))

    def test_write_directory_excludes_hidden_entries(self):
        (self.samples / ".state").write_text("private")
        (self.samples / ".hidden").mkdir()
        (self.samples / ".hidden/secret").touch()
        self.manager.grant_directory_permission(self.app, self.samples)
        with self.execution() as execution:
            options = execution.kernel_options()
            self.assertEqual(set(options["virtual_home"]), {Path("Music/Samples/Kit/Kick.wav")})
            self.assertIn("--bind", self.arguments(options))

    def test_hidden_symlink_and_nonpersonal_roots_rejected(self):
        link = self.samples.parent / "Alias"
        link.symlink_to(self.samples)
        private = self.samples / ".private"
        private.mkdir()
        for path in (link, private, self.home, self.home / "Applications", self.samples / ".."):
            with self.subTest(path=path), self.assertRaises((OSError, ResourcePermissionError)):
                self.manager.grant_directory_permission(self.app, path, read_only=True)

    def test_replaced_directory_denied(self):
        self.grant()
        with self.execution() as execution:
            mount = execution.kernel_options()["virtual_home_mounts"][self.relative]
            mount.source.rename(mount.source.with_name("moved"))
            mount.source.mkdir(mode=0o700)
            with self.assertRaisesRegex(ResourcePermissionError, "replaced"):
                execution.kernel_options()

    def test_kernel_checks_identity_modes_and_collisions(self):
        self.grant()
        with self.execution() as first, self.execution() as second:
            opts = first.kernel_options()
            identities = opts["resource_identities"]
            mounts = opts["virtual_home_mounts"]
            mount = mounts[self.relative]
            with self.assertRaises(KernelAPIError):
                virtual_home_arguments({}, mounts, resource_identities=second.kernel_options()["resource_identities"])
            for source in (ReadOnlyDirectory(self.samples), mount.source, self.home):
                with self.assertRaises(KernelAPIError):
                    virtual_home_arguments({}, {self.relative: source}, resource_identities=identities)
            for dest in ("Music/../Samples", "Music/.state/Samples", "/Music/Samples", "Documents/Other"):
                with self.assertRaises(KernelAPIError):
                    virtual_home_arguments({}, {dest: mount}, resource_identities=identities)
            with self.assertRaises(KernelAPIError):
                virtual_home_arguments({"Music/Samples/note": "/run/nord/user-space/Session/abcd/note"},
                                       mounts, resource_identities=identities)
            mount.source.chmod(0o750)
            with self.assertRaises(KernelAPIError):
                self.arguments(opts)

    def test_cli_grant_list_revoke(self):
        def permissions(*args):
            with patch.dict(os.environ, HOME=str(self.home)), \
                    patch("sys.argv", ["nord-user-api", "permissions", *args]), \
                    patch("sys.stdout", new_callable=io.StringIO) as output:
                self.assertEqual(cli.main(), 0, output.getvalue())
                return json.loads(output.getvalue())

        grant = permissions("grant-directory", "--read-only", self.app, str(self.samples))
        entry, = permissions("list", self.app)
        self.assertEqual(entry["id"], grant["permission_id"])
        self.assertEqual(entry["access"], "read")
        self.assertEqual(entry["capability"], "directories.read")
        permissions("revoke-directory", self.app, str(entry["id"]))
        self.assertEqual(permissions("list", self.app), [])

    def test_persistent_picker_cannot_widen_library(self):
        self.grant()
        picker = Mock()
        picker.select_persistent_file.return_value = (self.track, "persistent")
        self.manager._authorizer = picker
        with self.execution() as execution:
            self.assertIsNone(self.manager.provision_capability(
                execution, "documents.sync", "file", "write", "persistent"))
            self.assertFalse(execution.adapter.resources)
            self.assertEqual(len(self.db.list_permissions(self.app)), 1)

    def test_extra_sibling_prevents_writable_mount(self):
        self.manager.grant_document_permission(self.app, self.track)
        with self.execution() as execution:
            directory = execution.kernel_options()["virtual_home_mounts"][self.relative / "Kit"]
            (directory / "unexpected").touch()
            with self.assertRaisesRegex(ResourcePermissionError, "Unexpected"):
                execution.kernel_options()

    def test_linux_compatibility_launcher_receives_the_same_projection(self):
        self.grant()
        data = self.home / "data"
        data.mkdir(mode=0o700)
        with self.execution() as execution, patch.object(linux_runtime, "RUNTIMES") as roots, \
                patch.object(linux_runtime.subprocess, "run") as run, \
                patch("nord_kernel_api.adapters.linux_resources.resource_arguments", return_value=[]):
            runtime = roots.__truediv__.return_value
            runtime.__str__.return_value = "/ApplicationSpace/Linux/System/Runtime/Debian"
            runtime.lstat.return_value = Mock(st_mode=0o040755, st_uid=0)
            run.return_value.returncode = 0
            opts = execution.kernel_options()
            linux_runtime.execute_linux_runtime("Debian", "/usr/bin/probe", data, (), **opts)
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("HOME") + 1], "/home/nord")
            index = command.index("/home/nord/Music/Samples")
            self.assertEqual(command[index - 2], "--ro-bind")
            self.assertEqual(command[index - 1], str(opts["virtual_home_mounts"][self.relative].source))
            self.assertNotIn(str(self.samples), command)
            self.assertIn(["--remount-ro", "/home"], [command[i:i+2] for i in range(len(command))])
            with self.assertRaises(KernelAPIError):
                linux_runtime.execute_linux_runtime("Debian", "/usr/bin/probe", data, (), virtual_home={})
            run.assert_called_once()
