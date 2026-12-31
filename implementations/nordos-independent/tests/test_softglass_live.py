"""Test the live packaging entry point with disposable, non-bootable inputs."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1]
REL = Path("implementations/nordos-independent")


def git(path, *args):
    return subprocess.check_output(["git", "-C", path, *args], text=True).strip()


def commit(repo):
    git(repo, "add", ".")
    git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "fixture")
    return git(repo, "rev-parse", "HEAD")


@unittest.skipUnless(shutil.which("magick"), "SoftGlass asset checks require ImageMagick 7")
class SoftGlassAssetsTest(unittest.TestCase):
    def test_incomplete_readbacks(self):
        # Substitute the EGL producer, keeping the real PNG conversion and checks.
        script = BASE / "development/softglass-assets/render-assets"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            compiler = root / "g++"
            compiler.write_text('#!/bin/bash\nln -s "$FIXTURE" "${!#}"\n')
            compiler.chmod(0o755)
            fixture = root / "fixture"
            fixture.write_text("""#!/usr/bin/env python3
import os, sys
w, h, layer = map(int, sys.argv[1:])
center = (h // 2 * w + w // 2) * 4 + 3
rgba = bytearray(w * h * 4)
if layer in (-1, 7):
    rgba[3::4] = bytes([255]) * (w * h)
else:
    rgba[center] = 189
if str(layer) == os.environ["BAD_LAYER"]:
    if layer == 1:
        rgba[3] = 189  # Unexpected content in the clear corner.
    else:
        rgba[center] = 0  # Missing pixel in the middle.
sys.stdout.buffer.write(rgba)
""")
            fixture.chmod(0o755)
            env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}", FIXTURE=str(fixture))
            for layer, name in [("-1", "mountain"), ("7", "7"), ("0", "0"), ("1", "1"), ("", None)]:
                with self.subTest(layer=layer):
                    result = subprocess.run([script, root / "out"], env=dict(env, BAD_LAYER=layer),
                                            text=True, capture_output=True)
                    if name is None:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(len(list((root / "out").glob("*.png"))), 9)
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(f"SoftGlass: {name}.png", result.stderr)


class SoftGlassLiveTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="softglass live ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.os = self.root / "NordOS"
        self.kit = self.root / "NordToolkit"
        for repo in (self.os, self.kit):
            repo.mkdir()
            git(repo, "init", "-q")
        gallery = self.kit / "examples/gallery/main.cpp"
        gallery.parent.mkdir(parents=True)
        gallery.write_text("// fixture\n")
        self.kit_rev = commit(self.kit)

        base = self.os / REL
        self.live = base / "development/softglass-live"
        self.live.mkdir(parents=True)
        shutil.copy2(BASE / "development/softglass-live/build-live", self.live)
        for name in ("README.md", "run-nordos-live.sh"):
            (self.live / name).write_text("fixture\n")
        # Reaching these stubs proves orchestration without running a compiler,
        # modifying any real VM or requiring a guest image or graphics driver.
        (self.live / "package.py").write_text(
            'import os\nfrom pathlib import Path\n'
            '(Path(os.environ["P"]) / "NordOS-SoftGlass-Live-x86_64.iso").write_bytes(b"fixture")\n')
        assets = base / "development/softglass-assets"
        assets.mkdir()
        renderer = assets / "render-assets"
        renderer.write_text('#!/bin/bash\nmkdir -p "$1"\ntouch "$1/marker"\n')
        renderer.chmod(0o755)
        dev = base / "development/nord-dev"
        dev.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$LIVE_BUILD/cmake.calls"\n')
        dev.chmod(0o755)
        (base / "development/independent.cmake").touch()
        lock = base / "forge/desktop.lock.json"
        lock.parent.mkdir()
        lock.write_text(json.dumps({"NordToolkit": self.kit_rev}))
        self.os_rev = commit(self.os)

        self.vm = self.root / "staged/vm"
        self.vm.mkdir(parents=True)
        for name in ("kernel", "nordos.qcow2", "user-space.raw", "application-space.raw"):
            (self.vm / name).write_bytes(b"unchanged")
        self.foundation = self.root / "fresh foundation"
        self.foundation.mkdir()
        (self.foundation / "host/x86_64-buildroot-linux-gnu/sysroot").mkdir(parents=True)
        (self.foundation / "foundation.json").write_text("{}")
        manifest = hashlib.sha256(b"{}").hexdigest()
        (self.vm / "build-info.txt").write_text(
            f"FoundationRoot {self.foundation}\nFoundationManifest {manifest}\n"
            f"NordOS {self.os_rev}\nNordToolkit {self.kit_rev}\n")
        self.build_root = self.root / "Builds"
        self.sdk = self.build_root / "forge/foundations" / manifest[:16] / "sdk"
        config = self.sdk / "lib/cmake/NordToolkit/NordToolkitConfig.cmake"
        config.parent.mkdir(parents=True)
        config.touch()
        (self.sdk / "sources.txt").write_text(f"NordToolkit {self.kit_rev}\n")
        self.out = self.root / "dist"
        self.build = self.root / "build"
        self.env = {"HOME": str(self.root), "PATH": os.environ["PATH"],
                    "NORD_BUILD_ROOT": str(self.build_root), "GIT_CONFIG_NOSYSTEM": "1"}

    def run_live(self, *options, success=True):
        result = subprocess.run([str(self.live / "build-live"), *options,
                                 str(self.vm), str(self.out), str(self.build)],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_check_does_not_create_output(self):
        self.assertIn("Verified staged VM", self.run_live("--check"))
        self.assertFalse(self.build.exists())
        self.assertFalse(self.out.exists())

    def test_build_packages_canonical_desktop_without_rebuilding(self):
        self.run_live()
        self.assertFalse((self.build / "cmake.calls").exists())
        self.assertFalse((self.build / "landscape/marker").exists())
        self.assertEqual(
            (self.out / "NordOS-SoftGlass-Live-x86_64.iso").read_bytes(),
            b"fixture",
        )
        self.assertTrue((self.out / "run-nordos-live.sh").is_file())
        self.assertTrue((self.out / "NordOS-SoftGlass-Live-x86_64.iso.sha256").is_file())
        for name in ("kernel", "nordos.qcow2", "user-space.raw", "application-space.raw"):
            self.assertEqual((self.vm / name).read_bytes(), b"unchanged")

    def test_rejects_mismatched_sdk(self):
        (self.sdk / "sources.txt").write_text("NordToolkit " + "0" * 40 + "\n")
        self.assertIn("SDK Toolkit revision", self.run_live("--check", success=False))

    def test_rejects_modified_foundation(self):
        (self.foundation / "foundation.json").write_text("modified")
        self.assertIn("manifest does not match", self.run_live("--check", success=False))

    def test_rejects_dirty_toolkit(self):
        (self.kit / "examples/gallery/main.cpp").write_text("dirty")
        self.assertIn("NordToolkit checkout must be clean",
                      self.run_live("--check", success=False))

    def test_rejects_existing_output(self):
        self.out.mkdir()
        self.assertIn("Output already exists", self.run_live("--check", success=False))


if __name__ == "__main__":
    unittest.main()
