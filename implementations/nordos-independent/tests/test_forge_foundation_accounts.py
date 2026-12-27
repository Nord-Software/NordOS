"""Exercise foundation account migration without touching host or VM accounts."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forge"))
import foundation_accounts as accounts


def database(path, users, groups):
    path.mkdir()
    (path / "passwd").write_text("".join(
        f"{name}:x:{uid}:{gid}::{home}:{shell}\n"
        for name, uid, gid, home, shell in users
    ))
    (path / "group").write_text("".join(
        f"{name}:x:{gid}:{members}\n" for name, gid, members in groups
    ))
    (path / "shadow").write_text("".join(
        f"{name}:{'!' if name.startswith('nord-') else '$6$fixture$hash'}:20000:0:99999:7:::\n"
        for name, *_ in users
    ))


def write_fixture_rows(path, rows):
    path.write_text("".join(":".join(row) + "\n" for row in rows.values()))


class FoundationAccountsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.old = Path(temp.name) / "old"
        self.new = Path(temp.name) / "new"
        base_users = [
            ("root", 0, 0, "/root", "/bin/sh"),
            ("pipewire", 101, 102, "/nonexistent", "/usr/sbin/nologin"),
            ("nord-install", 105, 113, "/nonexistent", "/usr/sbin/nologin"),
            ("nord-payload", 106, 114, "/nonexistent", "/usr/sbin/nologin"),
        ]
        base_groups = [
            ("root", 0, ""), ("pipewire", 102, ""), ("seat", 103, ""),
            ("render", 111, ""), ("nord-install", 113, ""), ("nord-payload", 114, ""),
        ]
        old_groups = [
            (name, gid, "nordtest" if name in ("seat", "render") else members)
            for name, gid, members in base_groups
        ]
        database(self.old, base_users + [
            ("nordtest", 1000, 1000, "/UserSpace/Home/nordtest", "/bin/sh"),
            ("nord-compositor", 107, 117, "/var/lib/nord-compositor", "/usr/sbin/nologin"),
            ("devadmin", 1001, 116, "/nonexistent", "/usr/sbin/nologin"),
            ("nord-shell", 108, 118, "/nonexistent", "/usr/sbin/nologin"),
        ], old_groups + [
            ("nordtest", 1000, ""), ("nord-app-request", 115, "nordtest"),
            ("nord-admin", 116, "devadmin"), ("nord-compositor", 117, ""),
            ("nord-shell", 118, "nord-shell"),
        ])
        database(self.new, base_users + [
            ("nord-audio", 200, 200, "/nonexistent", "/usr/sbin/nologin"),
        ], base_groups + [("nord-audio", 200, "")])
        self.patch = patch.object(accounts, "write_rows", side_effect=write_fixture_rows)
        self.writer = self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_preserves_existing_ids_memberships_and_credentials(self):
        old_users = accounts.read_rows(self.old / "passwd", 7)
        old_groups = accounts.read_rows(self.old / "group", 4)
        old_shadow = accounts.read_rows(self.old / "shadow", 9)
        accounts.merge(self.old, self.new)
        users = accounts.read_rows(self.new / "passwd", 7)
        groups = accounts.read_rows(self.new / "group", 4)
        shadow = accounts.read_rows(self.new / "shadow", 9)
        for name in ("nordtest", "nord-compositor", "devadmin", "nord-shell"):
            self.assertEqual(users[name], old_users[name])
            self.assertEqual(shadow[name], old_shadow[name])
        self.assertEqual(shadow["root"], old_shadow["root"])
        for name in ("seat", "render", "nordtest", "nord-app-request",
                     "nord-admin", "nord-compositor", "nord-shell"):
            self.assertEqual(groups[name], old_groups[name])
        self.assertEqual(users["nord-audio"][2:4], ["200", "200"])
        self.assertEqual(len({row[2] for row in users.values()}), len(users))
        self.assertEqual(len({row[2] for row in groups.values()}), len(groups))

    def test_rejects_dynamic_audio_group_collision(self):
        group = self.new / "group"
        group.write_text(group.read_text().replace("nord-audio:x:200:", "nord-audio:x:115:"))
        with self.assertRaisesRegex(ValueError, "Group ID collision: nord-app-request"):
            accounts.merge(self.old, self.new)
        self.writer.assert_not_called()

    def test_rejects_dynamic_audio_user_collision(self):
        passwd = self.new / "passwd"
        passwd.write_text(passwd.read_text().replace("nord-audio:x:200:200:", "nord-audio:x:107:200:"))
        with self.assertRaisesRegex(ValueError, "User ID collision: nord-compositor"):
            accounts.merge(self.old, self.new)
        self.writer.assert_not_called()

    def test_rejects_administrator_with_extra_privileges(self):
        group = self.old / "group"
        group.write_text(group.read_text().replace("seat:x:103:nordtest", "seat:x:103:nordtest,devadmin"))
        with self.assertRaisesRegex(ValueError, "Unsupported administrator identity: devadmin"):
            accounts.merge(self.old, self.new)
        self.writer.assert_not_called()

    def test_older_desktop_without_shell_or_administrator(self):
        for name in ("passwd", "group", "shadow"):
            path = self.old / name
            path.write_text("".join(
                line + "\n" for line in path.read_text().splitlines()
                if not line.startswith(("nord-shell:", "devadmin:"))
            ).replace("nord-admin:x:116:devadmin\n", "nord-admin:x:116:\n"))
        accounts.merge(self.old, self.new)
        self.assertNotIn("devadmin", accounts.read_rows(self.new / "passwd", 7))


if __name__ == "__main__":
    unittest.main()
