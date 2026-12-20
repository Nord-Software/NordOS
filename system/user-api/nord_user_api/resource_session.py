"""Host-side management of temporary execution resource grants."""

import hashlib
import os
import stat
import tempfile

from pathlib import Path
from contextlib import nullcontext
from threading import RLock

from .document_writeback import copy_document, file_version
from .resource_grants import (
    ExecutionIdentity,
    ResourcePermissionError,
)
from .resource_grants import AccessMode
from .session_storage import SessionStorage, WorkingDirectory


class ResourceSession:
    """Manage temporary grants for a trusted execution.

    Only trusted host components may use this interface.
    Resource selection and user authorization must occur
    before share_authorized_file is called.
    """

    def __init__(self, identity, adapter):
        if not isinstance(identity, ExecutionIdentity):
            raise ResourcePermissionError(
                "Trusted execution identity required."
            )

        self.identity = identity
        self.adapter = adapter
        self.grant = identity.temporary_file_grant()

        self._lock = RLock()
        self._closed = False
        self._working_copies = []
        self._document_targets = {}
        self._storage = None
        self._working_copy_directory = None
        self._projected_directories = {}
        self._read_only_directories = {}

    def share_authorized_file(self, descriptor):
        """Export an already-authorized read-only file."""

        with self._lock:
            if self._closed:
                raise ResourcePermissionError(
                    "Resource session has ended."
                )

            self.grant.validate_descriptor(descriptor)

            resource = self.adapter.export(
                descriptor, self.grant
            )

            if resource.grant != self.grant:
                raise ResourcePermissionError(
                    "Unexpected resource session identity."
                )

            return resource

    @staticmethod
    def _portal_visible_temp_directory():
        """Find a shared, user-private-session-compatible temp location."""

        runtime_dir = os.environ.get("XDG_RUNTIME_DIR")

        if runtime_dir:
            try:
                info = os.stat(runtime_dir)

                if (
                    stat.S_ISDIR(info.st_mode)
                    and info.st_uid == os.geteuid()
                    and (stat.S_IMODE(info.st_mode) & 0o077) == 0
                    and os.access(
                        runtime_dir,
                        os.W_OK | os.X_OK,
                    )
                ):
                    return runtime_dir

            except OSError:
                pass

        # /var/tmp is outside the isolated /tmp mount.
        shared_tmp = "/var/tmp"

        try:
            info = os.stat(shared_tmp)
        except OSError as error:
            raise ResourcePermissionError(
                "No portal-visible temporary directory is available."
            ) from error

        if (
            not stat.S_ISDIR(info.st_mode)
            or not (info.st_mode & stat.S_ISVTX)
            or not os.access(shared_tmp, os.W_OK | os.X_OK)
        ):
            raise ResourcePermissionError(
                "No secure shared temporary directory is available."
            )

        return shared_tmp

    def _ensure_workspace(self):
        if self._storage is None:
            self._storage = SessionStorage()
        directories = self._storage.directories()
        if self._working_copy_directory is None:
            if directories:
                self._working_copy_directory = WorkingDirectory(
                    directories[0], self.identity.session
                )
            else:
                self._working_copy_directory = tempfile.TemporaryDirectory(
                    prefix=f"nord-working-copy-{self.identity.session.hex}-",
                    dir=self._portal_visible_temp_directory()
                )
        if directories:
            self._working_copy_directory.validate()
        return directories

    def create_working_copy(self, descriptor, filename=None, *, target=None, sync_on_close=False, read_only=False, projection_parent=None):
        """Export a private writable copy of an authorized regular file."""

        with self._lock:
            if self._closed:
                raise ResourcePermissionError(
                    "Resource session has ended."
                )

            if (
                type(sync_on_close) is not bool
                or (sync_on_close and target is None)
            ):
                raise ResourcePermissionError(
                    "Document synchronization requires an authorized User Space target."
                )

            if type(read_only) is not bool:
                raise ResourcePermissionError(
                    "Invalid working-copy access mode."
                )

            if read_only and (target is not None or sync_on_close):
                raise ResourcePermissionError(
                    "Read-only copies cannot authorize writeback."
                )

            grant = (
                self.grant if read_only
                else self.identity.temporary_working_copy_grant()
            )
            grant.validate_descriptor(descriptor)

            if filename is None:
                filename = "working-copy"

            if (
                not isinstance(filename, str)
                or not filename
                or filename in (".", "..")
                or os.path.basename(filename) != filename
                or chr(0) in filename
            ):
                raise ResourcePermissionError(
                    "Invalid working-copy filename."
                )

            before = os.fstat(descriptor)
            if target is not None and file_version(before) != target.version:
                raise ResourcePermissionError("Selected document changed before copying.")

            directories = self._ensure_workspace()
            reflink = directories is not None and before.st_dev == directories[0].stat().st_dev

            # Give every working copy a unique private directory while
            # preserving the original document's basename.
            if projection_parent is None:
                copy_directory = tempfile.mkdtemp(
                    prefix="document-",
                    dir=self._working_copy_directory.name,
                )
            else:
                from .virtual_user_space import VirtualUserSpace

                parent = Path(projection_parent)

                if (
                    not sync_on_close
                    or read_only
                    or parent.is_absolute()
                    or not parent.parts
                    or ".." in parent.parts
                    or parent.parts[0] not in
                        VirtualUserSpace.PERSONAL_DIRECTORIES
                ):
                    raise ResourcePermissionError(
                        "Invalid writable directory projection."
                    )

                copy_directory = self._projected_directories.get(parent)

                if copy_directory is None:
                    copy_directory = tempfile.mkdtemp(
                        prefix="projected-",
                        dir=self._working_copy_directory.name,
                    )

                    self._projected_directories[parent] = copy_directory

                if os.path.lexists(
                    os.path.join(copy_directory, filename)
                ):
                    raise ResourcePermissionError(
                        "Duplicate projected document."
                    )
            copy_path = os.path.join(copy_directory, filename)
            working_copy = None

            try:
                working_copy = open(copy_path, "x+b")
                os.fchmod(working_copy.fileno(), 0o600)
                copy_document(
                    descriptor, working_copy, before,
                    "Selected document changed during copying.",
                    reflink=reflink,
                )

                working_copy.flush()
                working_copy.seek(0)

                # Retain ownership before export so incomplete portal
                # operations can still be cleaned up with this session.
                self._working_copies.append(working_copy)

                if read_only:
                    read_descriptor = os.open(
                        copy_path,
                        os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    )

                    try:
                        resource = self.adapter.export(
                            read_descriptor, grant
                        )
                    finally:
                        os.close(read_descriptor)
                else:
                    resource = self.adapter.export(
                        working_copy.fileno(),
                        grant,
                    )

                if resource.grant != grant:
                    raise ResourcePermissionError(
                        "Unexpected working-copy grant identity."
                    )

                if target is not None:
                    self._document_targets[resource.document_id] = {
                        "target": target,
                        "reflink": reflink,
                        "path": copy_path,
                        "working_copy": working_copy,
                        "sync_on_close": sync_on_close,
                        "synced_version": self._content_version(
                            working_copy.fileno(),
                            os.fstat(working_copy.fileno()),
                        ),
                    }
                return resource

            except Exception:
                if working_copy not in self._working_copies:
                    if working_copy is not None:
                        try:
                            if os.path.samestat(os.fstat(working_copy.fileno()), os.lstat(copy_path)):
                                os.unlink(copy_path)
                        except OSError:
                            pass
                        finally:
                            working_copy.close()

                    # A projected parent can already be mounted or reused on retry.
                    if projection_parent is None:
                        try:
                            os.rmdir(copy_directory)
                        except OSError:
                            pass

                raise

    @staticmethod
    def _content_version(descriptor, expected):
        """Identify a working-copy version by metadata and content."""

        before = os.fstat(descriptor)

        if file_version(before) != file_version(expected):
            raise ResourcePermissionError(
                "Working copy changed before content validation."
            )

        if not stat.S_ISREG(before.st_mode):
            raise ResourcePermissionError(
                "Working copy must be a regular file."
            )

        digest = hashlib.sha256()
        offset = 0

        while offset < before.st_size:
            chunk = os.pread(
                descriptor,
                min(1024 * 1024, before.st_size - offset),
                offset,
            )

            if not chunk:
                raise ResourcePermissionError(
                    "Working copy changed during content validation."
                )

            digest.update(chunk)
            offset += len(chunk)

        after = os.fstat(descriptor)

        if file_version(before) != file_version(after):
            raise ResourcePermissionError(
                "Working copy changed during content validation."
            )

        return file_version(after), digest.digest()

    def _working_copy_version(self, record):
        """Validate the current authorized working-copy inode."""

        working_copy = record["working_copy"]

        try:
            self._ensure_workspace()
            working_copy.flush()

            old_info = os.fstat(working_copy.fileno())

            path_info = os.stat(
                record["path"], follow_symlinks=False
            )

            if not stat.S_ISREG(path_info.st_mode):
                raise ResourcePermissionError(
                    "Working copy must be a regular file."
                )

            old_identity = (old_info.st_dev, old_info.st_ino)
            new_identity = (path_info.st_dev, path_info.st_ino)

            if old_identity != new_identity:
                if not record["sync_on_close"]:
                    raise ResourcePermissionError(
                        "Unexpected working-copy replacement."
                    )

                descriptor = os.open(
                    record["path"],
                    os.O_RDWR
                    | os.O_NOFOLLOW
                    | os.O_NONBLOCK
                    | os.O_CLOEXEC,
                )

                replacement = None

                try:
                    info = os.fstat(descriptor)

                    if (
                        not stat.S_ISREG(info.st_mode)
                        or info.st_nlink != 1
                        or info.st_uid != os.geteuid()
                        or info.st_mode & (
                            0o111 | stat.S_ISUID | stat.S_ISGID
                        )
                        or (info.st_dev, info.st_ino) != new_identity
                    ):
                        raise ResourcePermissionError(
                            "Unsafe working-copy replacement."
                        )

                    if "security.capability" in os.listxattr(descriptor):
                        raise ResourcePermissionError(
                            "Privileged working-copy replacement."
                        )

                    os.fsync(descriptor)

                    current = os.stat(
                        record["path"],
                        follow_symlinks=False,
                    )

                    if file_version(current) != file_version(info):
                        raise ResourcePermissionError(
                            "Working copy changed during replacement."
                        )

                    replacement = os.fdopen(descriptor, "r+b")
                    descriptor = -1

                    self._working_copies.remove(working_copy)
                    self._working_copies.append(replacement)

                    record["working_copy"] = replacement
                    working_copy.close()

                    return self._content_version(
                        record["working_copy"].fileno(),
                        current,
                    )

                finally:
                    if descriptor >= 0:
                        os.close(descriptor)

            os.fsync(working_copy.fileno())

            current = os.stat(
                record["path"],
                follow_symlinks=False,
            )

            if (
                not stat.S_ISREG(current.st_mode)
                or (current.st_dev, current.st_ino) != old_identity
            ):
                raise ResourcePermissionError(
                    "Working copy changed during validation."
                )

            return self._content_version(
                        record["working_copy"].fileno(),
                        current,
                    )

        except OSError as error:
            raise ResourcePermissionError(
                "The session working copy is unavailable."
            ) from error

    def _preserve_recovery_copy(self, record):
        target = record["target"]
        try:
            directories = self._ensure_workspace()
            if directories:
                recovery_directory = directories[1]
                # Include the execution ID and leave room for the random suffix.
                name = os.fsdecode(os.fsencode(target.path.name)[:150])
                prefix = f"{name}.conflict-{self.identity.session.hex}-"
            else:
                recovery_directory = (
                    Path(target.home) / ".local" / "share" / "nordos" / "recovery"
                )
                recovery_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
                directory_info = os.lstat(recovery_directory)
                if (not stat.S_ISDIR(directory_info.st_mode)
                        or directory_info.st_uid != os.geteuid()):
                    raise ResourcePermissionError("The document recovery directory is not secure.")
                os.chmod(recovery_directory, 0o700)
                prefix = f"{Path(target.path).name}.conflict-"

            descriptor, recovery_path = tempfile.mkstemp(
                prefix=prefix,
                suffix=".recovery",
                dir=recovery_directory,
            )

            try:
                source = record["working_copy"].fileno()
                initial = os.fstat(source)

                with os.fdopen(descriptor, "wb") as output:
                    descriptor = -1

                    if not stat.S_ISREG(initial.st_mode):
                        raise ResourcePermissionError(
                            "The recovery source is not a regular file."
                        )

                    copy_document(
                        source,
                        output,
                        initial,
                        "The working copy changed during recovery.",
                        reflink=directories is not None,
                    )

                    output.flush()
                    os.fchmod(output.fileno(), 0o600)
                    os.fsync(output.fileno())

                directory_fd = os.open(
                    recovery_directory,
                    os.O_RDONLY | os.O_DIRECTORY
                    | os.O_NOFOLLOW | os.O_CLOEXEC,
                )
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)

                return Path(recovery_path)

            except Exception:
                if descriptor >= 0:
                    os.close(descriptor)
                try:
                    os.unlink(recovery_path)
                except OSError:
                    pass
                raise

        except (OSError, ResourcePermissionError) as error:
            raise ResourcePermissionError(
                "Could not preserve the conflicting working copy for recovery."
            ) from error

    def bind_document_permission(self, document_id, identifier, guard):
        with self._lock:
            if self._closed or document_id not in self._document_targets:
                raise ResourcePermissionError(
                    "No writable document in this session."
                )

            record = self._document_targets[document_id]
            record["permission_id"] = identifier
            record["permission_guard"] = guard

    def document_permission_id(self, document_id):
        with self._lock:
            record = self._document_targets.get(document_id, {})
            return record.get("permission_id")

    @staticmethod
    def _document_authorization(record):
        guard = record.get("permission_guard")
        return guard() if guard is not None else nullcontext(True)

    def _commit_authorized(self, record, *, closing=False):
        with self._document_authorization(record) as authorized:
            if not authorized:
                if closing:
                    return False

                raise ResourcePermissionError(
                    "Document permission has been revoked."
                )

            version = self._working_copy_version(record)
            record["target"].commit(record["path"], reflink=record["reflink"])
            record["synced_version"] = version
            return True

    def reconcile_revoked_documents(self):
        """Withdraw revoked copies without modifying originals."""

        removed = []

        with self._lock:
            if self._closed:
                return removed

            for document_id, record in tuple(
                self._document_targets.items()
            ):
                if record.get("permission_guard") is None:
                    continue

                with self._document_authorization(record) as authorized:
                    if authorized:
                        continue

                if document_id in self.adapter.list_connections(self.grant):
                    self.adapter.revoke_connection(
                        self.grant, document_id
                    )

                if (
                    self._working_copy_version(record)
                    != record["synced_version"]
                ):
                    self._preserve_recovery_copy(record)

                self.discard_document(document_id)
                removed.append(document_id)

        return removed

    def discard_document(self, document_id):
        """Revoke an uncommitted working copy without writeback."""
        with self._lock:
            if self._closed or document_id not in self._document_targets:
                raise ResourcePermissionError(
                    "No writable document in this session."
                )

            record = self._document_targets[document_id]
            if document_id in self.adapter.list_connections(self.grant):
                self.adapter.revoke_connection(self.grant, document_id)

            self._ensure_workspace()
            del self._document_targets[document_id]

            working_copy = record["working_copy"]
            working_copy.close()
            self._working_copies.remove(working_copy)

            path = Path(record["path"])
            path.unlink(missing_ok=True)
            if str(path.parent) not in self._projected_directories.values():
                path.parent.rmdir()

    def virtual_home_mounts(self, projection):
        """Return session-owned directories, never original directories."""

        with self._lock:
            if self._closed:
                raise ResourcePermissionError("Resource session ended.")

            mounts = {}
            expected = {}
            if projection and self._working_copy_directory is not None:
                self._ensure_workspace()

            for relative, target in projection.items():
                relative = Path(relative)
                identifier = Path(target).parent.name

                record = self._document_targets.get(identifier)

                if record is None:
                    raise ResourcePermissionError(
                        "Unknown projected document."
                    )

                directory = self._projected_directories.get(
                    relative.parent
                )

                if directory is None:
                    continue

                directory = Path(directory)

                if Path(record["path"]) != directory / relative.name:
                    raise ResourcePermissionError(
                        "Invalid projected document backing path."
                    )

                mounts[relative.parent] = directory
                expected.setdefault(directory, set()).add(relative.name)

            # Binding a directory exposes every sibling. Fail closed if the
            # backing tree no longer matches the active document grants.
            for directory, names in expected.items():
                if set(os.listdir(directory)) != names:
                    raise ResourcePermissionError("Unexpected virtual home directory contents.")
            return mounts

    def _snapshot_directory(self, descriptor, filename, prefix):
        import shutil
        from .directory_drop import copy_directory_snapshot

        directories = self._ensure_workspace()
        container = Path(tempfile.mkdtemp(prefix=prefix, dir=self._working_copy_directory.name))
        destination = container / filename
        try:
            copy_directory_snapshot(
                descriptor, destination,
                reflink=(directories is not None
                         and os.fstat(descriptor).st_dev == container.stat().st_dev),
            )
            return destination
        except Exception:
            shutil.rmtree(container)
            raise

    def stage_read_only_directory(self, descriptor, relative, permission_id):
        """Keep this snapshot out of the writable document portal and writeback set."""
        from .virtual_user_space import VirtualUserSpace

        with self._lock:
            relative = Path(relative)
            if (self._closed or relative.is_absolute() or not relative.parts
                    or relative.parts[0] not in VirtualUserSpace.PERSONAL_DIRECTORIES
                    or any(part.startswith(".") for part in relative.parts)
                    or relative in self._read_only_directories):
                raise ResourcePermissionError("Invalid read-only directory projection.")
            source = self._snapshot_directory(descriptor, relative.name, "library-")
            self._read_only_directories[relative] = (permission_id, source, source.lstat())

    def read_only_mounts(self, home, active):
        with self._lock:
            if self._closed:
                raise ResourcePermissionError("Resource session ended.")
            if self._read_only_directories:
                self._ensure_workspace()
            mounts = {}
            for relative, (identifier, source, initial) in self._read_only_directories.items():
                if active.get(identifier) != home / relative:
                    continue
                if not os.path.samestat(initial, source.lstat()):
                    raise ResourcePermissionError("Read-only session directory was replaced.")
                mounts[relative] = source
            return mounts

    def create_directory_snapshot(self, descriptor, filename):
        """Export a broker-owned directory copy for this execution."""

        import shutil

        from dataclasses import replace
        from .resource_grants import ResourceKind
        from .virtual_user_space import VirtualUserSpace

        with self._lock:
            if self._closed:
                raise ResourcePermissionError(
                    "Resource session has ended."
                )

            filename = VirtualUserSpace._component(filename)

            grant = replace(
                self.grant,
                kind=ResourceKind.DIRECTORY,
                access=AccessMode.READ,
                working_copy=False,
                directory_snapshot=True,
            )

            if grant.isolation_identity != self.grant.isolation_identity:
                raise ResourcePermissionError(
                    "Directory grant does not match execution."
                )

            grant.validate_descriptor(descriptor)

            destination = self._snapshot_directory(descriptor, filename, "directory-drop-")
            try:
                copied = os.open(
                    destination,
                    os.O_RDONLY | os.O_DIRECTORY
                    | os.O_NOFOLLOW | os.O_CLOEXEC,
                )

                try:
                    return self.adapter.export(copied, grant)
                finally:
                    os.close(copied)

            except Exception:
                shutil.rmtree(destination.parent)
                raise

    def withdraw_unpublished_drop(self, identifier):
        """Revoke an unpublished temporary drop resource."""

        with self._lock:
            if self._closed:
                return

            if identifier in self._document_targets:
                raise ResourcePermissionError(
                    "Cannot withdraw a synchronized document as a drop."
                )

            if identifier in self.adapter.list_connections(self.grant):
                self.adapter.revoke_connection(
                    self.grant, identifier
                )

    def writeback_watch_paths(self, document_ids):
        """Return private backing paths to the trusted runtime."""

        with self._lock:
            if self._closed:
                raise ResourcePermissionError("Resource session ended.")

            paths = {}
            if document_ids and self._working_copy_directory is not None:
                self._ensure_workspace()

            for identifier in document_ids:
                record = self._document_targets.get(identifier)

                if record is None or not record["sync_on_close"]:
                    raise ResourcePermissionError(
                        "Invalid automatic writeback document."
                    )

                paths[identifier] = Path(record["path"])

            return paths

    def commit_changed_document(self, document_id):
        """Synchronize a modified copy without an application API request."""

        with self._lock:
            if self._closed:
                return False

            record = self._document_targets.get(document_id)

            if record is None or not record["sync_on_close"]:
                return False

            version = self._working_copy_version(record)

            if version == record["synced_version"]:
                return False

            self._commit_authorized(record)
            return True

    def commit_document(self, document_id):
        """Save a working copy belonging to this execution."""
        with self._lock:
            if self._closed or document_id not in self._document_targets:
                raise ResourcePermissionError("No writable document in this session.")

            record = self._document_targets[document_id]
            self._commit_authorized(record)

    def view(self):
        """Return the host-side session-specific portal view."""

        with self._lock:
            if self._closed:
                raise ResourcePermissionError(
                    "Resource session has ended."
                )

            return self.adapter.view(self.grant)

    def close(self):
        """Revoke every grant belonging to this execution.

        Enumerating portal state also catches exports that
        succeeded externally but failed before returning.

        Cleanup can be retried if the portal is unavailable.
        """

        with self._lock:
            self._closed = True

            identifiers = self.adapter.list_connections(
                self.grant
            )

            for identifier in sorted(identifiers):
                self.adapter.revoke_connection(
                    self.grant, identifier
                )

            if self.adapter.list_connections(self.grant):
                raise ResourcePermissionError(
                    "Execution resource cleanup incomplete."
                )

            sync_failures = []
            recovery_failures = []

            # The application has exited and its portal grants are revoked.
            # Synchronize only documents explicitly authorized for documents.sync.
            for document_id, record in tuple(self._document_targets.items()):
                if not record["sync_on_close"]:
                    continue

                try:
                    current_version = self._working_copy_version(record)

                    if current_version == record["synced_version"]:
                        continue

                    if not self._commit_authorized(record, closing=True):
                        self._preserve_recovery_copy(record)

                except (OSError, ResourcePermissionError) as error:
                    try:
                        recovery = self._preserve_recovery_copy(record)
                    except ResourcePermissionError as recovery_error:
                        recovery_failures.append(
                            f"{record['target'].path.name}: {error}; "
                            f"recovery failed: {recovery_error}; "
                            f"working copy remains at {record['path']}"
                        )
                    else:
                        sync_failures.append(
                            f"{record['target'].path.name}: {error}; "
                            f"recovery copy preserved at {recovery}"
                        )

            # Do not destroy working copies if recovery itself failed.
            if recovery_failures:
                raise ResourcePermissionError(
                    "Document recovery incomplete; "
                    + "; ".join(recovery_failures)
                )

            if self._working_copy_directory is not None:
                self._ensure_workspace()

            # Revoke portal access before closing backing descriptors.
            for working_copy in self._working_copies:
                working_copy.close()

            self._working_copies.clear()
            self._document_targets.clear()
            self._read_only_directories.clear()

            if self._working_copy_directory is not None:
                self._working_copy_directory.cleanup()
                self._working_copy_directory = None

            if sync_failures:
                raise ResourcePermissionError(
                    "Document synchronization failed; "
                    + "; ".join(sync_failures)
                )

    def __enter__(self):
        with self._lock:
            if self._closed:
                raise ResourcePermissionError(
                    "Resource session has ended."
                )

            return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False
