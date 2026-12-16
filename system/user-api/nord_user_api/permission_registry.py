"""Persistent application permission registry for NordOS."""

import os
import re
import sqlite3
from contextlib import contextmanager
import stat
import threading
import time

from pathlib import Path


class PermissionRegistryError(RuntimeError):
    pass


class PermissionRegistry:
    """Persistent authority for application permission records.

    Resource connections remain managed separately by ConnectionRegistry.
    This registry records authorization policy, not document contents.
    """

    SCHEMA_VERSION = 1
    ACCESS_MODES = {"read", "write", "read_write"}

    def __init__(self, database=None):
        self.database = Path(
            database or (
                Path.home()
                / ".nord-resource-broker"
                / "permissions.sqlite3"
            )
        )

        self._lock = threading.RLock()

        self._prepare_storage()
        self._initialize()

    def _prepare_storage(self):
        directory = self.database.parent

        directory.mkdir(
            mode=0o700,
            parents=True,
            exist_ok=True,
        )

        info = directory.lstat()

        if (
            stat.S_ISLNK(info.st_mode)
            or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
        ):
            raise PermissionRegistryError(
                "Permission registry directory is not trusted."
            )

        os.chmod(directory, 0o700)

        if self.database.exists() or self.database.is_symlink():
            info = self.database.lstat()

            if (
                stat.S_ISLNK(info.st_mode)
                or not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
            ):
                raise PermissionRegistryError(
                    "Permission registry database is not trusted."
                )

            os.chmod(self.database, 0o600)

    def _connect(self):
        connection = sqlite3.connect(
            self.database,
            timeout=10,
            isolation_level=None,
        )

        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA synchronous = FULL")

        return connection

    def _initialize(self):
        with self._lock:
            connection = self._connect()

            try:
                connection.execute("PRAGMA journal_mode = DELETE")

                version = connection.execute(
                    "PRAGMA user_version"
                ).fetchone()[0]

                if version > self.SCHEMA_VERSION:
                    raise PermissionRegistryError(
                        "Unsupported permission registry version."
                    )

                connection.execute("BEGIN IMMEDIATE")

                connection.execute("""
                    CREATE TABLE IF NOT EXISTS permissions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        application TEXT NOT NULL,
                        capability TEXT NOT NULL,
                        resource_kind TEXT NOT NULL,
                        resource_scope TEXT NOT NULL,
                        access TEXT NOT NULL
                            CHECK(access IN (
                                'read', 'write', 'read_write'
                            )),
                        lifetime TEXT NOT NULL
                            CHECK(lifetime = 'persistent'),
                        connection_id TEXT,
                        state TEXT NOT NULL DEFAULT 'active'
                            CHECK(state IN ('active', 'revoked')),
                        created_at REAL NOT NULL,
                        revoked_at REAL
                    )
                """)

                connection.execute("""
                    CREATE INDEX IF NOT EXISTS
                    permissions_lookup
                    ON permissions (
                        application,
                        capability,
                        resource_kind,
                        resource_scope,
                        state
                    )
                """)

                connection.execute(
                    f"PRAGMA user_version = {self.SCHEMA_VERSION}"
                )

                connection.commit()

                os.chmod(self.database, 0o600)

            except Exception:
                connection.rollback()
                raise

            finally:
                connection.close()

    @staticmethod
    def _validate_text(value, field, maximum=4096):
        if (
            not isinstance(value, str)
            or not value
            or len(value) > maximum
            or value != value.strip()
            or any(ord(character) < 32 for character in value)
        ):
            raise PermissionRegistryError(
                f"Invalid {field}."
            )

        return value

    def _validate_record(
        self,
        application,
        capability,
        resource_kind,
        resource_scope,
        access,
    ):
        self._validate_text(application, "application", 200)
        self._validate_text(capability, "capability", 128)
        self._validate_text(resource_kind, "resource kind", 64)
        self._validate_text(resource_scope, "resource scope")

        if not re.fullmatch(
            r"[a-z][a-z0-9._-]*",
            capability,
        ):
            raise PermissionRegistryError(
                "Invalid capability identifier."
            )

        if access not in self.ACCESS_MODES:
            raise PermissionRegistryError(
                "Invalid permission access mode."
            )

    def grant(
        self,
        application,
        capability,
        resource_kind,
        resource_scope,
        access,
        connection_id=None,
    ):
        """Record a persistent authorization decision.

        Call only after authorization and resource provisioning succeed.
        Temporary shares must never be recorded here.
        """

        self._validate_record(
            application,
            capability,
            resource_kind,
            resource_scope,
            access,
        )

        if connection_id is not None:
            self._validate_text(
                connection_id,
                "connection identifier",
                200,
            )

        with self._lock:
            connection = self._connect()

            try:
                connection.execute("BEGIN IMMEDIATE")

                # Discovery grants are idempotent across sessions.
                if (
                    capability == "applications.discover"
                    and resource_kind == "application_catalog"
                    and resource_scope == "installed"
                    and access == "read"
                    and connection_id is None
                ):
                    existing = connection.execute("""
                        SELECT id FROM permissions
                        WHERE application = ?
                          AND capability = ?
                          AND resource_kind = ?
                          AND resource_scope = ?
                          AND access = ?
                          AND connection_id IS NULL
                          AND state = 'active'
                    """, (
                        application,
                        capability,
                        resource_kind,
                        resource_scope,
                        access,
                    )).fetchone()

                    if existing is not None:
                        connection.commit()
                        return existing["id"]

                cursor = connection.execute("""
                    INSERT INTO permissions (
                        application,
                        capability,
                        resource_kind,
                        resource_scope,
                        access,
                        lifetime,
                        connection_id,
                        state,
                        created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'persistent', ?, 'active', ?)
                """, (
                    application,
                    capability,
                    resource_kind,
                    resource_scope,
                    access,
                    connection_id,
                    time.time(),
                ))

                identifier = cursor.lastrowid
                connection.commit()

                return identifier

            except Exception:
                connection.rollback()
                raise

            finally:
                connection.close()

    def find(
        self,
        application,
        capability,
        resource_kind,
        resource_scope,
        access,
    ):
        """Find an exact active persistent authorization.

        A read/write grant can satisfy either read or write requests.
        A read-only grant cannot satisfy a write request.
        """

        self._validate_record(
            application,
            capability,
            resource_kind,
            resource_scope,
            access,
        )

        compatible = (
            ("read", "read_write")
            if access == "read"
            else ("write", "read_write")
            if access == "write"
            else ("read_write",)
        )

        with self._lock:
            connection = self._connect()

            try:
                placeholders = ", ".join("?" for _ in compatible)

                row = connection.execute(f"""
                    SELECT *
                    FROM permissions
                    WHERE application = ?
                      AND capability = ?
                      AND resource_kind = ?
                      AND resource_scope = ?
                      AND access IN ({placeholders})
                      AND lifetime = 'persistent'
                      AND state = 'active'
                    ORDER BY created_at DESC, id DESC
                    LIMIT 1
                """, (
                    application,
                    capability,
                    resource_kind,
                    resource_scope,
                    *compatible,
                )).fetchone()

                return dict(row) if row else None

            finally:
                connection.close()

    @contextmanager
    def document_write_authorization(
        self, identifier, application, resource_scope
    ):
        """Serialize authorization checks and document writeback."""

        from .resource_grants import ResourcePermissionError

        with self._lock:
            connection = self._connect()

            try:
                connection.execute("BEGIN IMMEDIATE")

                record = connection.execute("""
                    SELECT id FROM permissions
                    WHERE id = ?
                      AND application = ?
                      AND capability = 'documents.sync'
                      AND resource_kind = 'file'
                      AND resource_scope = ?
                      AND access IN ('write', 'read_write')
                      AND lifetime = 'persistent'
                      AND state = 'active'
                      AND connection_id IS NULL
                """, (
                    identifier,
                    application,
                    resource_scope,
                )).fetchone()

                yield record is not None
                connection.commit()

            except sqlite3.Error as error:
                connection.rollback()
                raise ResourcePermissionError(
                    "Document authorization verification failed."
                ) from error

            except Exception:
                connection.rollback()
                raise

            finally:
                connection.close()

    @contextmanager
    def directory_write_authorization(
        self, identifier, application, directory, document
    ):
        """Hold the authorization transaction during directory writeback."""

        from pathlib import Path

        directory = Path(directory)
        document = Path(document)

        if (
            not directory.is_absolute()
            or not document.is_absolute()
            or ".." in directory.parts
            or ".." in document.parts
            or document == directory
            or not document.is_relative_to(directory)
        ):
            yield False
            return

        with self._lock:
            connection = self._connect()

            try:
                connection.execute("BEGIN IMMEDIATE")

                record = connection.execute("""
                    SELECT id FROM permissions
                    WHERE id = ?
                      AND application = ?
                      AND capability = 'directories.sync'
                      AND resource_kind = 'directory'
                      AND resource_scope = ?
                      AND access IN ('write', 'read_write')
                      AND lifetime = 'persistent'
                      AND state = 'active'
                      AND connection_id IS NULL
                """, (
                    identifier,
                    application,
                    str(directory),
                )).fetchone()

                yield record is not None

                connection.commit()

            except Exception:
                connection.rollback()
                raise

            finally:
                connection.close()

    def revoke(self, identifier):
        """Revoke a persistent permission record."""

        if type(identifier) is not int or identifier <= 0:
            raise PermissionRegistryError(
                "Invalid permission identifier."
            )

        with self._lock:
            connection = self._connect()

            try:
                connection.execute("BEGIN IMMEDIATE")

                cursor = connection.execute("""
                    UPDATE permissions
                    SET state = 'revoked',
                        revoked_at = ?
                    WHERE id = ?
                      AND state = 'active'
                """, (time.time(), identifier))

                connection.commit()

                return cursor.rowcount == 1

            except Exception:
                connection.rollback()
                raise

            finally:
                connection.close()

    def revoke_document_permissions(self, resource_scopes):
        """Revoke individual permissions for a deleted document."""

        scopes = tuple(dict.fromkeys(resource_scopes))

        if not scopes or any(
            not isinstance(scope, str)
            or not Path(scope).is_absolute()
            or chr(0) in scope
            for scope in scopes
        ):
            raise PermissionRegistryError(
                "Invalid document permission scope."
            )

        placeholders = ", ".join("?" for _ in scopes)

        with self._lock:
            connection = self._connect()

            try:
                connection.execute("BEGIN IMMEDIATE")

                cursor = connection.execute(f"""
                    UPDATE permissions
                    SET state = 'revoked',
                        revoked_at = ?
                    WHERE capability = 'documents.sync'
                      AND resource_kind = 'file'
                      AND resource_scope IN ({placeholders})
                      AND lifetime = 'persistent'
                      AND connection_id IS NULL
                      AND state = 'active'
                """, (time.time(), *scopes))

                connection.commit()
                return cursor.rowcount

            except Exception:
                connection.rollback()
                raise

            finally:
                connection.close()

    def revoke_connection(self, connection_id):
        """Revoke all active permission records for a resource connection."""

        self._validate_text(
            connection_id,
            "connection identifier",
            200,
        )

        with self._lock:
            connection = self._connect()

            try:
                connection.execute("BEGIN IMMEDIATE")

                cursor = connection.execute("""
                    UPDATE permissions
                    SET state = 'revoked',
                        revoked_at = ?
                    WHERE connection_id = ?
                      AND state = 'active'
                """, (time.time(), connection_id))

                connection.commit()
                return cursor.rowcount

            except Exception:
                connection.rollback()
                raise

            finally:
                connection.close()

    def list_permissions(
        self,
        application=None,
        include_revoked=False,
    ):
        """List permission records, optionally for one application."""

        connection = self._connect()

        try:
            query = "SELECT * FROM permissions WHERE 1 = 1"
            parameters = []

            if application is not None:
                self._validate_text(
                    application,
                    "application",
                    200,
                )

                query += " AND application = ?"
                parameters.append(application)

            if not include_revoked:
                query += " AND state = 'active'"

            query += " ORDER BY created_at DESC, id DESC"

            return [
                dict(row)
                for row in connection.execute(
                    query,
                    parameters,
                ).fetchall()
            ]

        finally:
            connection.close()
