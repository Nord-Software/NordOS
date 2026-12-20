"""Central authorization authority for the Nord User API."""

from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
from .document_writeback import DocumentTarget, file_version
from .directory_permissions import selected_directory
from .file_transfer import (
    open_relative_directory,
    open_relative_file,
    selected_file,
)
from .virtual_user_space import VirtualUserSpace

from .permissions import PermissionRequest
from .permission_registry import PermissionRegistry
from .resource_grants import (
    AccessMode,
    GrantLifetime,
    ResourceGrant,
    ResourceKind,
    ResourcePermissionError,
)


@dataclass(frozen=True)
class FileShareAuthorization:
    application: str
    session: object
    path: Path
    decision: int
    access: str = "read"


class PermissionManager:
    """Central authority for application permission decisions."""

    def __init__(self, authorizer, permission_registry=None, *, home=None):
        self._authorizer = authorizer
        self._home = Path(home) if home is not None else Path.home()
        self._permission_registry = permission_registry

    def _registry(self):
        if self._permission_registry is None:
            self._permission_registry = PermissionRegistry()
        return self._permission_registry

    def authorize(self, permission):
        """Authorize an existing User API permission request."""
        if permission.operation == "applications.discover":
            return self._authorize_application_discovery(permission)

        return self._authorizer(permission) is True

    def _authorize_application_discovery(self, permission):
        """Authorize read-only discovery of installed applications."""

        if (
            permission.location != "Applications"
            or permission.folder
            or permission.filename
        ):
            return False

        scope = (
            permission.application,
            "applications.discover",
            "application_catalog",
            "installed",
            "read",
        )

        try:
            registry = self._registry()

            if registry.find(*scope) is not None:
                return True

            # Inspect the provider type to preserve compatibility
            # with existing boolean authorizers.
            authorize = getattr(
                type(self._authorizer),
                "authorize_application_discovery",
                None,
            )

            if not callable(authorize):
                return self._authorizer(permission) is True

            decision = authorize(self._authorizer, permission)

            if type(decision) is not int:
                return False

            if decision == 0:
                return True

            if decision == 7:
                if registry.find(*scope) is None:
                    registry.grant(*scope)
                return True

            return False

        except Exception:
            return False

    def authorize_file_share(self, identity, path, *, directory=False):
        """Request authorization for a selected User Space file."""

        path = Path(path)

        permission = PermissionRequest(
            application=identity.application,
            operation="resources.share",
            location=str(path.parent),
            folder="",
            filename=(
                path.name + "/ (folder and contents)"
                if directory else path.name
            ),
        )

        authorize = getattr(
            self._authorizer,
            "authorize_resource_share",
            None,
        )

        if not callable(authorize):
            return None

        try:
            decision = authorize(permission)
        except Exception:
            return None

        if type(decision) is not int or decision not in (0, 3, 4, 5, 6):
            return None

        return FileShareAuthorization(
            identity.application,
            identity.session,
            path,
            decision,
        )


    def revoke_connection(self, execution, identifier):
        """Revoke an application-owned persistent resource connection."""

        if execution is None:
            return False

        identity = getattr(execution, "identity", None)
        registry = getattr(execution, "registry", None)
        adapter = getattr(execution, "adapter", None)

        application = getattr(identity, "application", None)

        if (
            not isinstance(application, str)
            or not application.strip()
            or not isinstance(identifier, str)
            or not identifier
            or len(identifier) > 200
            or registry is None
            or adapter is None
        ):
            return False

        records = registry.list_connections(application)

        record = next(
            (
                row for row in records
                if row.get("id") == identifier
            ),
            None,
        )

        if (
            record is None
            or record.get("application") != application
            or record.get("state") != "active"
        ):
            return False

        # Revoke the actual resource before updating policy records.
        registry.revoke(identifier, adapter)

        try:
            self._registry().revoke_connection(identifier)
        except Exception as error:
            raise ResourcePermissionError(
                "Resource was revoked, but permission records "
                "could not be synchronized."
            ) from error

        return True

    def reconcile_execution(self, execution):
        """Synchronize persistent permissions with active resource connections."""

        if execution is None:
            return False

        identity = getattr(execution, "identity", None)
        registry = getattr(execution, "registry", None)
        application = getattr(identity, "application", None)

        if (
            not isinstance(application, str)
            or not application.strip()
            or registry is None
        ):
            return False

        try:
            connections = registry.list_connections(application)

            active_ids = {
                row["id"]
                for row in connections
                if row.get("state") == "active"
            }

            permissions = self._registry().list_permissions(
                application
            )

            permission_connection_ids = {
                row["connection_id"]
                for row in permissions
                if row.get("connection_id") is not None
            }

            stale_ids = {
                identifier
                for identifier in permission_connection_ids
                if identifier not in active_ids
            }

            unrecorded_connection_ids = (
                active_ids - permission_connection_ids
            )

            revoked = 0

            # Remove permission records whose resource connections
            # no longer exist.
            for identifier in stale_ids:
                revoked += self._registry().revoke_connection(
                    identifier
                )

            # An active resource without an active permission record
            # must never remain accessible.
            for identifier in unrecorded_connection_ids:
                if not self.revoke_connection(execution, identifier):
                    raise ResourcePermissionError(
                        "Unrecorded resource connection could not "
                        "be revoked."
                    )

            return revoked

        except Exception as error:
            raise ResourcePermissionError(
                "Could not reconcile persistent application permissions."
            ) from error


    def persistent_document_catalog(self, execution):
        """Expose authorized session copies, never original host paths."""

        documents = getattr(execution, "provisioned_documents", {})
        permissions = self._registry().list_permissions(
            execution.identity.application
        )

        result = []
        seen = set()

        for permission in permissions:
            if (
                permission["capability"] != "documents.sync"
                or permission["resource_kind"] != "file"
                or permission["access"] not in ("write", "read_write")
                or permission["lifetime"] != "persistent"
                or permission["state"] != "active"
                or permission["connection_id"] is not None
            ):
                continue

            original = Path(permission["resource_scope"])
            target = documents.get(original)

            if target is None or original in seen:
                continue

            target = Path(target)

            if target.parent.parent != VirtualUserSpace.SESSION:
                continue

            if execution.session.document_permission_id(
                target.parent.name
            ) != permission["id"]:
                continue

            seen.add(original)

            result.append({
                "permission_id": str(permission["id"]),
                "document_id": target.parent.name,
                "path": str(target),
            })

        return result

    def _lock_document_selection(
        self, path, descriptor, parent_fd
    ):
        """Serialize persistent provisioning with document mutations."""

        fcntl.flock(
            parent_fd,
            fcntl.LOCK_EX | fcntl.LOCK_NB,
        )

        parent = os.fstat(parent_fd)
        original = os.fstat(descriptor)

        with selected_file(path, self._home) as (
            current, current_parent
        ):
            directory = os.fstat(current_parent)

            if (
                (parent.st_dev, parent.st_ino)
                != (directory.st_dev, directory.st_ino)
                or file_version(original)
                != file_version(os.fstat(current))
            ):
                raise ResourcePermissionError(
                    "The document changed during provisioning."
                )

    def _provision_individual_documents(self, execution):
        """Materialize authorized documents for a new application session."""

        identity = execution.identity
        virtual_space = VirtualUserSpace(identity)
        provisioned = {}

        permissions = self._registry().list_permissions(
            identity.application
        )

        for permission in permissions:
            if (
                permission["capability"] != "documents.sync"
                or permission["resource_kind"] != "file"
                or permission["access"] not in ("write", "read_write")
                or permission["lifetime"] != "persistent"
                or permission["state"] != "active"
                or permission["connection_id"] is not None
            ):
                continue

            path = Path(permission["resource_scope"])

            if not path.is_absolute() or path in provisioned:
                continue

            # The host resolves the authorized resource.
            # Never export its original descriptor to the application.
            try:
                with selected_file(path, self._home) as (descriptor, parent_fd):
                    self._lock_document_selection(
                        path, descriptor, parent_fd
                    )

                    current_permission = self._registry().find(
                        identity.application,
                        "documents.sync",
                        "file",
                        str(path),
                        "write",
                    )

                    if (
                        current_permission is None
                        or current_permission["id"] != permission["id"]
                        or current_permission["connection_id"] is not None
                    ):
                        continue

                    target = DocumentTarget.capture(
                        self._home, path, descriptor, parent_fd
                    )

                    projection_options = {}

                    if getattr(execution, "project_home_documents", False):
                        home = self._home.resolve(strict=True)

                        if path.is_relative_to(home):
                            relative = path.relative_to(home)

                            if (
                                len(relative.parts) >= 2
                                and relative.parts[0] in
                                    VirtualUserSpace.PERSONAL_DIRECTORIES
                            ):
                                projection_options["projection_parent"] = (
                                    relative.parent
                                )

                    resource = execution.session.create_working_copy(
                        descriptor,
                        path.name,
                        target=target,
                        sync_on_close=True,
                        **projection_options,
                    )

                    self.bind_document_permission(
                        execution,
                        resource.document_id,
                        permission["id"],
                        path,
                    )

                    provisioned[path] = virtual_space.session_file(
                        resource.document_id,
                        path.name,
                    )

            except (FileNotFoundError, BlockingIOError):
                # Missing or busy resources must not be provisioned.
                continue

        return provisioned

    def provision_persistent_documents(self, execution):
        provisioned = self._provision_individual_documents(
            execution
        )

        if getattr(execution, "project_home_documents", False):
            return self._provision_directory_documents(
                execution, provisioned
            )

        return provisioned

    def authorize_capability(
        self, identity, capability, resource_kind, access, duration
    ):
        """Authorize a generic application capability request.

        This records approval only. It does not provision a
        resource or create a filesystem grant.
        """

        application = getattr(identity, "application", None)

        if (
            not isinstance(application, str)
            or not application.strip()
        ):
            return False

        if (
            not isinstance(capability, str)
            or not 1 <= len(capability) <= 96
        ):
            return False

        allowed_characters = (
            "abcdefghijklmnopqrstuvwxyz"
            "0123456789._-"
        )

        if (
            capability[0] not in allowed_characters[:26]
            or any(
                character not in allowed_characters
                for character in capability
            )
        ):
            return False

        # Requests from applications are limited to one-time read-only snapshots.
        if resource_kind == "directory":
            if not (
                capability == "directories.read"
                and access == "read"
                and duration == "once"
            ):
                return False

        elif resource_kind == "file":
            if (
                capability == "directories.read"
                or access not in ("read", "write")
                or duration != "once"
                or (
                    access == "write"
                    and capability not in ("documents.write", "documents.sync")
                )
                or (
                    capability in ("documents.write", "documents.sync")
                    and access != "write"
                )
                or (
                    capability in ("documents.read", "documents.import")
                    and access != "read"
                )
            ):
                return False

        else:
            return False

        permission = PermissionRequest(
            application=application,
            operation="capabilities.request",
            location=capability,
            folder="",
            filename=f"{resource_kind}; {access}; {duration}",
        )

        try:
            return self._authorizer(permission) is True
        except Exception:
            return False

    def revoked_document_permission_ids(self, execution):
        """Report revoked document permissions for this application."""

        permissions = self._registry().list_permissions(
            execution.identity.application,
            include_revoked=True,
        )

        return [
            str(permission["id"])
            for permission in permissions
            if permission["capability"] == "documents.sync"
            and permission["resource_kind"] == "file"
            and permission["connection_id"] is None
            and permission["state"] == "revoked"
        ]

    def _check_projection_scope(self, application, path, *, read_only=False):
        """Do not silently widen a library grant or mask a writable grant."""
        for record in self._registry().list_permissions(application):
            if (record["connection_id"] is not None or record["lifetime"] != "persistent"
                    or record["capability"] not in ("directories.read", "directories.sync", "documents.sync")):
                continue
            other = Path(record["resource_scope"])
            library = record["capability"] == "directories.read"
            if not read_only and not library:
                continue
            if read_only and library and path == other:
                continue
            if path.is_relative_to(other) or other.is_relative_to(path):
                raise ResourcePermissionError("Overlapping read-only directory permission.")

    def grant_directory_permission(self, application, path, *, read_only=False):
        """Record authorization from trusted system management."""

        if type(read_only) is not bool:
            raise ResourcePermissionError("Invalid directory access mode.")
        path = Path(path)

        with selected_directory(self._home, path):
            pass

        self._check_projection_scope(application, path, read_only=read_only)
        registry = self._registry()
        capability, access = (("directories.read", "read") if read_only
                              else ("directories.sync", "write"))
        previous = registry.find(application, capability, "directory", str(path), access)

        if previous is not None and previous["connection_id"] is None:
            return previous["id"]

        return registry.grant(application, capability, "directory", str(path), access)

    def revoke_directory_permission(self, application, identifier):
        registry = self._registry()

        for record in registry.list_permissions(application):
            if (
                record["id"] == identifier
                and record["capability"] in ("directories.sync", "directories.read")
                and record["resource_kind"] == "directory"
                and record["connection_id"] is None
            ):
                return registry.revoke(identifier)

        return False

    def _directory_permissions(self, application, *, read_only=False):
        capability = "directories.read" if read_only else "directories.sync"
        modes = ("read",) if read_only else ("write", "read_write")
        return [
            record
            for record in self._registry().list_permissions(application)
            if (
                record["capability"] == capability
                and record["resource_kind"] == "directory"
                and record["access"] in modes
                and record["lifetime"] == "persistent"
                and record["state"] == "active"
                and record["connection_id"] is None
            )
        ]

    def _provision_directory_documents(self, execution, provisioned):
        """Materialize existing files under persistent directory grants."""

        from .directory_permissions import directory_files

        identity = execution.identity
        registry = self._registry()
        home = self._home.resolve(strict=True)

        execution.directory_documents = {}
        for permission in self._directory_permissions(identity.application, read_only=True):
            root = Path(permission["resource_scope"])
            self._check_projection_scope(identity.application, root, read_only=True)
            try:
                with selected_directory(home, root) as descriptor:
                    execution.session.stage_read_only_directory(
                        descriptor, root.relative_to(home), permission["id"]
                    )
            except FileNotFoundError:
                # A removed library cannot prevent the rest of the app from launching.
                continue

        for permission in self._directory_permissions(
            identity.application
        ):
            root = Path(permission["resource_scope"])
            identifier = permission["id"]

            for path in directory_files(home, root):
                if path in provisioned:
                    # Existing independent file permissions take precedence.
                    continue

                with registry.directory_write_authorization(
                    identifier,
                    identity.application,
                    root,
                    path,
                ) as authorized:
                    if not authorized:
                        break

                    with selected_file(path, home) as (
                        descriptor, parent_fd
                    ):
                        target = DocumentTarget.capture(
                            home,
                            path,
                            descriptor,
                            parent_fd,
                        )

                        resource = execution.session.create_working_copy(
                            descriptor,
                            path.name,
                            target=target,
                            sync_on_close=True,
                            projection_parent=path.relative_to(home).parent,
                        )

                    document_id = resource.document_id

                    execution.session.bind_document_permission(
                        document_id,
                        identifier,
                        lambda identifier=identifier,
                               root=root,
                               path=path:
                            registry.directory_write_authorization(
                                identifier,
                                identity.application,
                                root,
                                path,
                            ),
                    )

                    virtual_path = VirtualUserSpace(
                        identity
                    ).session_file(
                        document_id,
                        path.name,
                    )

                    provisioned[path] = virtual_path

                    execution.directory_documents[path] = (
                        identifier,
                        virtual_path,
                    )

        return provisioned

    def grant_document_permission(self, application, path):
        """Authorize a document through trusted system management."""

        if (
            not isinstance(application, str)
            or not application.strip()
            or len(application) > 200
        ):
            raise ResourcePermissionError(
                "Invalid application identity."
            )

        path = Path(path)

        if not path.is_absolute() or ".." in path.parts:
            raise ResourcePermissionError(
                "An absolute User Space document path is required."
            )

        self._check_projection_scope(application, path)
        # Validate the resource using the same protections
        # as the existing document synchronization workflow.
        with selected_file(path, self._home) as (descriptor, parent_fd):
            self._lock_document_selection(
                path, descriptor, parent_fd
            )

            DocumentTarget.capture(
                self._home, path, descriptor, parent_fd
            )

            registry = self._registry()

            previous = registry.find(
                application,
                "documents.sync",
                "file",
                str(path),
                "write",
            )

            if previous is not None and previous["connection_id"] is None:
                return previous["id"]

            return registry.grant(
                application,
                "documents.sync",
                "file",
                str(path),
                "write",
            )

    def read_only_projection(self, execution):
        """Recheck the exact grant ID after snapshotting, including revoke/regrant."""
        active = {
            record["id"]: Path(record["resource_scope"])
            for record in self._directory_permissions(execution.identity.application, read_only=True)
        }
        return execution.session.read_only_mounts(self._home.resolve(strict=True), active)

    def virtual_home_projection(self, execution):
        """Return runtime-relative names for authorized working copies."""

        catalog = self.persistent_document_catalog(execution)

        authorized = {
            item["path"]
            for item in catalog
        }

        documents = getattr(execution, "provisioned_documents", {})

        copies = {
            original: target
            for original, target in documents.items()
            if str(target) in authorized
        }

        active_directory_ids = {
            record["id"]
            for record in self._directory_permissions(
                execution.identity.application
            )
        }

        for original, item in getattr(
            execution, "directory_documents", {}
        ).items():
            identifier, target = item

            if (
                identifier in active_directory_ids
                and execution.session.document_permission_id(
                    Path(target).parent.name
                ) == identifier
            ):
                copies[original] = target

        return VirtualUserSpace(
            execution.identity
        ).home_projection(self._home, copies)

    def revoke_deleted_document_permissions(self, folder, filename):
        """Invalidate individual grants before permanent deletion."""

        from .documents import component

        relative = Path("Documents")

        if folder:
            for part in folder.split("/"):
                relative /= component(part)

        relative /= component(filename)

        home = self._home.resolve(strict=True)

        scopes = {
            str(home / relative),
            str(self._home.absolute() / relative),
        }

        alias = Path("/home") / home.name

        try:
            if alias.resolve(strict=True) == home:
                scopes.add(str(alias / relative))
        except OSError:
            pass

        return self._registry().revoke_document_permissions(
            sorted(scopes)
        )

    def revoke_document_permission(self, application, identifier):
        """Trusted host-side document permission revocation."""

        if (
            not isinstance(application, str)
            or not application.strip()
            or type(identifier) is not int
            or identifier <= 0
        ):
            return False

        registry = self._registry()

        for permission in registry.list_permissions(application):
            if (
                permission["id"] == identifier
                and permission["capability"] == "documents.sync"
                and permission["resource_kind"] == "file"
                and permission["connection_id"] is None
                and permission["state"] == "active"
            ):
                return registry.revoke(identifier)

        return False

    def bind_document_permission(
        self, execution, document_id, identifier, path
    ):
        registry = self._registry()
        application = execution.identity.application
        resource_scope = str(path)

        execution.session.bind_document_permission(
            document_id,
            identifier,
            lambda: registry.document_write_authorization(
                identifier,
                application,
                resource_scope,
            ),
        )

    def reconcile_document_revocations(self, execution):
        if execution is None:
            return []

        removed = execution.session.reconcile_revoked_documents()

        documents = getattr(execution, "provisioned_documents", {})

        for original, virtual_path in tuple(documents.items()):
            if Path(virtual_path).parent.name in removed:
                del documents[original]

        return removed

    def provision_capability(
        self, execution, capability, resource_kind, access, duration
    ):
        """Provision session access to a selected file or its private copy."""

        if execution is None:
            return None

        if resource_kind == "directory":
            if not (
                capability == "directories.read"
                and access == "read"
                and duration == "once"
            ):
                return None

        elif resource_kind == "file":
            if (
                capability == "directories.read"
                or access not in ("read", "write")
                or (
                    duration != "once"
                    and not (
                        duration == "persistent"
                        and capability == "documents.sync"
                        and access == "write"
                    )
                )
                or (
                    access == "write"
                    and capability not in ("documents.write", "documents.sync")
                )
                or (
                    capability in ("documents.write", "documents.sync")
                    and access != "write"
                )
                or (
                    capability in ("documents.read", "documents.import")
                    and access != "read"
                )
            ):
                return None

        else:
            return None

        identity = execution.identity

        allowed = (
            "abcdefghijklmnopqrstuvwxyz"
            "0123456789._-"
        )

        if (
            not isinstance(capability, str)
            or not 1 <= len(capability) <= 96
            or capability[0] not in allowed[:26]
            or any(character not in allowed for character in capability)
        ):
            return None

        permission = PermissionRequest(
            application=identity.application,
            operation="capabilities.request",
            location=capability,
            folder="",
            filename=f"{resource_kind}; {access}; {duration}",
        )

        persistent_request = duration == "persistent"

        if resource_kind == "directory":
            select = getattr(
                self._authorizer,
                "select_directory",
                None,
            )
        else:
            select = getattr(
                self._authorizer,
                "select_persistent_file" if persistent_request else "select_file",
                None,
            )

        if not callable(select):
            return None

        try:
            selected = select(permission)

            if selected is None:
                return None

            remember = False

            if persistent_request:
                if (
                    not isinstance(selected, tuple)
                    or len(selected) != 2
                    or selected[1] not in ("once", "persistent")
                ):
                    return None

                selected, approved_duration = selected
                remember = approved_duration == "persistent"

            path = Path(selected)

            mount = Path(
                execution.adapter.transport.mount_point()
            )

            expected = (
                Path("/run/user") / str(os.getuid()) / "doc"
            )

            if mount != expected or not path.is_absolute():
                return None

            if resource_kind == "directory":
                if path.is_relative_to(mount):
                    relative = path.relative_to(mount)

                    if not relative.parts or ".." in relative.parts:
                        return None

                    original = Path(
                        execution.adapter.original_path(relative)
                    )

                    # Verify that the original selection belongs to
                    # an approved personal directory and has no
                    # symbolic-link components.
                    with selected_directory(self._home, original):
                        pass

                    # Use the portal descriptor, not the original
                    # host filesystem path, for the actual snapshot.
                    selection = open_relative_directory(
                        mount, relative
                    )
                    path = original

                else:
                    selection = selected_directory(
                        self._home, path
                    )

                with selection as descriptor:
                    authorization = FileShareAuthorization(
                        identity.application,
                        identity.session,
                        path,
                        0,
                        "read",
                    )

                    target = self.grant_directory_drop(
                        execution,
                        path,
                        descriptor,
                        authorization,
                    )

                return str(target) if target is not None else None

            if capability == "documents.import":
                if path.is_relative_to(mount):
                    path = execution.adapter.original_path(
                        path.relative_to(mount)
                    )
                with selected_file(path, self._home) as (descriptor, _):
                    resource = execution.session.create_working_copy(
                        descriptor, path.name
                    )
                return str(VirtualUserSpace(identity).session_file(
                    resource.document_id, path.name
                ))

            if access == "write" and path.is_relative_to(mount):
                path = execution.adapter.original_path(path.relative_to(mount))
            if access == "read" and path.is_relative_to(mount):
                selection = open_relative_file(mount, path.relative_to(mount))
            else:
                selection = selected_file(path, self._home)

            with selection as (descriptor, parent_fd):
                if remember:
                    self._check_projection_scope(identity.application, path)
                    self._lock_document_selection(
                        path, descriptor, parent_fd
                    )

                authorization = FileShareAuthorization(
                    identity.application,
                    identity.session,
                    path,
                    0,
                    access,
                )

                if capability == "documents.sync":
                    self.reconcile_document_revocations(execution)

                documents = getattr(
                    execution, "provisioned_documents", None
                )

                existing = (
                    documents.get(path)
                    if capability == "documents.sync"
                    and isinstance(documents, dict)
                    else None
                )

                target = existing

                if target is None:
                    target = self.grant_file_share(
                        execution,
                        self._home,
                        path,
                        descriptor,
                        parent_fd,
                        authorization,
                        sync_on_close=(capability == "documents.sync"),
                    )

                if target is None:
                    return None

                if remember:
                    try:
                        registry = self._registry()

                        previous = registry.find(
                            identity.application,
                            "documents.sync",
                            "file",
                            str(path),
                            "write",
                        )

                        if previous is None or previous["connection_id"] is not None:
                            identifier = registry.grant(
                                identity.application,
                                "documents.sync",
                                "file",
                                str(path),
                                "write",
                            )
                        else:
                            identifier = previous["id"]

                        self.bind_document_permission(
                            execution,
                            Path(target).parent.name,
                            identifier,
                            path,
                        )

                    except Exception as error:
                        if existing is None:
                            execution.session.discard_document(
                                Path(target).parent.name
                            )

                        raise ResourcePermissionError(
                            "Could not record persistent document permission."
                        ) from error

                if (
                    capability == "documents.sync"
                    and isinstance(documents, dict)
                ):
                    documents[path] = Path(target)

                return str(target)

        except (
            OSError,
            ValueError,
            TypeError,
            AttributeError,
            ResourcePermissionError,
        ):
            return None

    def grant_directory_drop(
        self, execution, path, descriptor, authorization
    ):
        """Provision a temporary read-only directory snapshot."""

        identity = execution.identity
        path = Path(path)

        if not isinstance(authorization, FileShareAuthorization):
            return None

        if (
            authorization.application != identity.application
            or authorization.session != identity.session
            or authorization.path != path
            or authorization.decision != 0
            or authorization.access != "read"
        ):
            return None

        resource = execution.session.create_directory_snapshot(
            descriptor,
            path.name,
        )

        return VirtualUserSpace(identity).session_file(
            resource.document_id,
            path.name,
        )

    def grant_file_share(
        self, execution, home, path,
        descriptor, parent_fd, authorization, *,
        sync_on_close=False,
    ):
        """Issue and provision an authorized resource grant."""

        if not isinstance(authorization, FileShareAuthorization):
            return None

        identity = execution.identity
        path = Path(path)

        if (
            authorization.application != identity.application
            or authorization.session != identity.session
            or authorization.path != path
        ):
            raise ResourcePermissionError(
                "File authorization does not match execution identity."
            )

        if authorization.access not in ("read", "write"):
            return None

        decision = authorization.decision

        if decision == 0:
            if authorization.access == "read":
                resource = execution.session.create_working_copy(
                    descriptor,
                    path.name,
                    read_only=True,
                )
            else:
                target = DocumentTarget.capture(home, path, descriptor, parent_fd)
                copy_options = (
                    {"sync_on_close": True} if sync_on_close else {}
                )
                resource = execution.session.create_working_copy(
                    descriptor,
                    path.name,
                    target=target,
                    **copy_options,
                )

            return VirtualUserSpace(
                identity
            ).session_file(
                resource.document_id,
                path.name,
            )

        # Persistent direct-file connections are incompatible with
        # mandatory Virtual User Space isolation.
        return None
