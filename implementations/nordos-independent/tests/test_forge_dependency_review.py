"""Cross-check real Thor request bytes against the native compositor parser."""
import ast
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
OS = HERE.parents[2]
FORGE = HERE.parent / "forge"
sys.path[:0] = [str(FORGE), str(OS.parent / "NordThor"), str(OS.parent / "NordThor/tests")]
import review_preview
from nord_thor.approval import create_challenge
from nord_thor.protected_authorization import request_packet
from test_dependency_review import fixture


class NativeReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tool = shutil.which("g++") or shutil.which("clang++")
        if not tool:
            raise RuntimeError("A host C++20 compiler is needed to test the native review parser")
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.exe = Path(work.name) / "review"
        subprocess.run([tool, "-std=c++20", "-Wall", "-Wextra", "-Werror", "-pedantic",
                        "-I", OS / "desktop/NordCompositor/src", HERE / "review_protocol.cpp",
                        "-o", cls.exe], check=True)

    def parse(self, data, *, preview=False, valid=True):
        process = subprocess.run([self.exe, "preview" if preview else "protected"],
                                 input=data, capture_output=True, timeout=5)
        self.assertEqual(process.returncode, 0 if valid else 2, process.stderr)
        return process.stdout.decode()

    def test_launcher_waits_for_final_display_configuration(self):
        subprocess.run([self.exe, "startup"], check=True, timeout=5)

    def test_small_display_and_compact_layout_boundary(self):
        subprocess.run([self.exe, "geometry"], check=True, timeout=5)

    def test_graph_approval_wire_and_page_gate(self):
        for count in (1, 8, 63):
            for operation, review in zip(("install", "publish"), fixture(count, 128)):
                challenge = create_challenge(review, operation)
                packet = request_packet(challenge, "admin")
                self.parse(packet, preview=True, valid=False)
                result = self.parse(packet)
                self.assertEqual(result.splitlines()[:5], [
                    "NORD-AUTH-RESULT-3", challenge["nonce"], challenge["digest"],
                    operation.capitalize(), "admin"])
                self.assertIn("nord.editor", result)
                fields = packet.decode().split("\n")
                self.assertIn(fields[8], result)
                self.assertIn(fields[9], result)
                self.assertIn(fields[11], result)
                for i in range(13, len(fields), 4):
                    kind, package, version, digest = fields[i:i + 4]
                    self.assertIn(kind.capitalize() + "   " + package + "    Version   " + version
                                  + "\nSHA-256   " + digest, result)

    def test_refuse_malformed_rows(self):
        packet = request_packet(create_challenge(fixture()[0], "install"), "admin")
        for invalid in (packet + b"\n", packet[:-1], packet + b"\nextra", b"", b"f" * 24577):
            self.parse(invalid, valid=False)
        fields = packet.decode().split("\n")
        for index, value in ((0, "NORD-AUTH-REQUEST-2"), (1, "abc"), (3, "bad user"),
                             (3, "0admin"), (3, "-admin"), (3, "a" * 65),
                             (4, "Publish"), (5, "file/name"), (9, "a"), (12, "02"), (12, "64"),
                             (13, "private"), (14, "lib\0x"), (15, "x\ny"), (16, fields[20]),
                             (18, fields[14])):
            copy = fields.copy()
            copy[index] = value
            self.parse("\n".join(copy).encode(), valid=False)

    def test_ordinary_requests_still_use_v2(self):
        item = dict(applications=["editor"], publisher="studio", version="1", artifactSha256="1"*64)
        challenge = create_challenge({"plan": {"packages": [item]}}, "install")
        packet = request_packet(challenge, "developer")
        self.assertTrue(self.parse(packet).startswith("NORD-AUTH-RESULT-2\n"))
        self.parse(packet, preview=True, valid=False)

    def test_both_isolated_launcher_previews(self):
        source = HERE.parent / "development/nord-isolated-session.py"
        tree = ast.parse(source.read_bytes())
        functions = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                     and n.name in ("preview", "dependency_preview")]
        context = dict(hashlib=hashlib, secrets=secrets, socket=socket,
                       session_account=lambda _: SimpleNamespace(pw_name="nordtest"))
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"), context)
        parse = self.parse

        class Channel:
            def settimeout(self, timeout):
                self.timeout = timeout

            def send(self, packet):
                parse(packet, valid=False)
                response = parse(packet, preview=True)
                lines = response.splitlines()
                n = 4 if lines[0] == "NORD-AUTH-PREVIEW-RESULT-3" else 3
                if n == 4:
                    self_test = "4 new     4 reused" if lines[3] == "Install" else "Private to this application"
                    if self_test not in response or "8 libraries" not in response:
                        raise AssertionError(response)
                status = "approved" if packet.split(b"\n")[4] == b"Install" else "cancelled"
                self.data = "\n".join([*lines[:n], status]).encode()
                return len(packet)

            def recv(self, size):
                return self.data[:size]

            def recvmsg(self, size):
                return self.recv(size), [], 0, None

        context["preview"](Channel(), None)
        context["dependency_preview"](Channel(), None)


class DisposablePreviewTests(unittest.TestCase):
    def test_uses_graphics_and_no_authority_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "desktop-qemu").write_text('cmdline=base\ndisplay=(-display gtk)\nqemu=(printf "%s\\n")\n')
            args = subprocess.check_output(["bash", "-c", review_preview.managed.BOOT,
                                            "forge", root, "unit", "dependency-review"], text=True)
            self.assertIn("gtk", args)
            self.assertIn("nord.forge=dependency-review", args)
            self.assertIn("readonly=on,file=transfer.tar", args)

    def test_preview_success_and_failure_cannot_promote(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            source = root / "seed"
            source.mkdir()
            (root / "current").symlink_to(source)
            volume = review_preview.appspace.DISK
            (source / volume).write_bytes(b"private-source")
            desktop = SimpleNamespace(CURRENT=root / "current", ROOT=root, SCRIPTS=root)
            managed = review_preview.managed
            stack.enter_context(patch.object(os, "geteuid", return_value=1000))
            stack.enter_context(patch.multiple(review_preview.appspace, identify=lambda p: "id",
                volume_id=lambda p: "id", verify_root=lambda *a: None, check_disk=lambda p: None))
            stack.enter_context(patch.multiple(managed, original=lambda *a: "same", stage_service=lambda *a: None,
                copy_disk=lambda work, old: shutil.copyfile(old / volume, work / volume)))
            stack.enter_context(patch.object(review_preview, "build", return_value=root / "desktop-qemu"))
            (root / "desktop-qemu").write_bytes(b"fixture")
            promote = stack.enter_context(patch.object(managed, "promote"))
            boot = stack.enter_context(patch.object(managed, "boot"))
            review_preview.run(desktop)
            self.assertEqual(boot.call_args.args[2], "dependency-review")
            self.assertEqual({p.name for p in boot.call_args.args[-1]},
                             {"managed_guest.py", "appspace_guest.py", "desktop-qemu", "nord-isolated-session.py"})
            boot.side_effect = ValueError("cancelled")
            with self.assertRaisesRegex(ValueError, "cancelled"):
                review_preview.run(desktop)
            promote.assert_not_called()
            self.assertFalse(list(root.glob("review-test-*")))
            self.assertEqual((source / volume).read_bytes(), b"private-source")
