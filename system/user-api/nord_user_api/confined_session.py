"""Private User API communication for confined applications."""

import json
import os
from pathlib import PurePosixPath
import socket
import threading
from contextlib import contextmanager

from .api import API_VERSION
from .permissions import PermissionDenied, PermissionRequest
from .resource_grants import ResourcePermissionError
from .virtual_user_space import VirtualUserSpace


from .large_requests import (
    MAX_MESSAGE_BYTES,
    MAX_RESPONSE_BYTES,
    receive_request,
    send_large_response,
)

ALLOWED_OPERATIONS = {
    "session.lock": {"version", "operation"},
    "software.catalog": {"version", "operation"},
    "software.request_install": {"version", "operation", "artifact"},
    "applications.discover": {
        "version", "operation", "response_transport"
    },
    "capabilities.request": {
        "version", "operation", "capability",
        "resource", "access", "duration"
    },
    "documents.session": {"version", "operation"},
    "documents.commit": {"version", "operation", "document_id"},
    "documents.folders": {
        "version", "operation", "folder"
    },
    "documents.files": {
        "version", "operation", "folder"
    },
    "documents.import_text": {
        "version", "operation", "folder",
        "filename", "response_transport"
    },
    "documents.export_text": {
        "version", "operation", "folder",
        "filename", "text"
    },
    "documents.delete": {
        "version", "operation", "folder", "filename"
    },
}


def failure(message):
    return {
        "version": API_VERSION,
        "ok": False,
        "error": message,
    }


class SessionBroker:

    def __init__(
        self, user_api, application_id,
        execution_identity=None, execution=None, *, software_catalog=None
    ):
        if (
            not isinstance(application_id, str)
            or not application_id.strip()
            or len(application_id) > 200
            or any(ord(c) < 32 for c in application_id)
        ):
            raise ValueError("Invalid application identity.")

        self._user_api = user_api
        self._application_id = application_id

        from .resource_grants import ExecutionIdentity

        if execution_identity is None:
            execution_identity = ExecutionIdentity.create(
                application_id
            )
        elif (
            not isinstance(execution_identity, ExecutionIdentity)
            or execution_identity.application != application_id
        ):
            raise ValueError(
                "Execution identity does not match application."
            )

        self._execution_identity = execution_identity

        if (
            execution is not None
            and getattr(execution, "identity", None) is not execution_identity
        ):
            raise ValueError(
                "Resource execution identity mismatch."
            )

        self._execution = execution
        self._software_catalog = software_catalog

    @property
    def execution_identity(self):
        """Trusted host-side identity of this execution."""

        return self._execution_identity

    def _discover_applications(self):
        permission = PermissionRequest(
            application=self._application_id,
            operation="applications.discover",
            location="Applications",
            folder="",
            filename="",
        )
        manager = self._user_api.permission_manager
        if manager is None or not manager.authorize(permission):
            raise PermissionDenied("User authorization denied.")
        return self._user_api.discover_applications()

    def handle(self, message, *, max_bytes=MAX_MESSAGE_BYTES):
        if len(message) > max_bytes:
            return failure("Request too large.")

        try:
            request = json.loads(message)
        except (ValueError, RecursionError):
            return failure("Invalid request.")

        if not isinstance(request, dict):
            return failure("Invalid request.")

        if (
            type(request.get("version")) is not int
            or request["version"] != API_VERSION
        ):
            return failure("Unsupported API version.")

        operation = request.get("operation")
        if not isinstance(operation, str):
            return failure("Invalid operation.")

        try:
            allowed = ALLOWED_OPERATIONS.get(operation)

            if allowed is None:
                return failure("Operation not permitted.")

            # The application cannot supply an identity
            # or additional runtime privileges.

            if not request.keys() <= allowed:
                return failure("Unexpected request fields.")

            transport = request.pop(
                "response_transport", None
            )

            if transport not in (
                None, "sealed-memfd-v1"
            ):
                return failure(
                    "Unsupported response transport."
                )

            request["application"] = self._application_id

            if operation in ("software.catalog", "software.request_install"):
                from .software_catalog import STORE_ID

                if self._application_id != STORE_ID or self._execution is None:
                    return failure("Software management is not permitted.")
                if self._software_catalog is None:
                    return failure("No local catalog is available in this session.")
                try:
                    if operation == "software.catalog":
                        result = self._software_catalog.list_offers(self._discover_applications)
                    else:
                        result = self._software_catalog.request_install(request.get("artifact"))
                except (OSError, ValueError):
                    return failure("Package unavailable for review. Reload the catalog.")
                return {"version": API_VERSION, "ok": True, "result": result}

            if operation == "session.lock":
                if self._application_id != "org.nordos.toolkit-gallery":
                    return failure("Session lock request not permitted.")

                if self._execution is None:
                    return failure("Resource execution unavailable.")

                lock = getattr(self._user_api, "lock_session", None)

                if not callable(lock) or not lock():
                    return failure("Session lock service unavailable.")

                return {
                    "version": API_VERSION,
                    "ok": True,
                    "result": {"requested": True},
                }

            if operation == "applications.discover":
                if (
                    "response_transport" in request
                    and request["response_transport"] != "sealed-memfd-v1"
                ):
                    return failure("Unsupported response transport.")

                return {
                    "version": API_VERSION,
                    "ok": True,
                    "result": self._discover_applications(),
                }

            if operation == "documents.session":
                if self._execution is None:
                    return failure("Resource execution unavailable.")

                manager = self._user_api.permission_manager
                documents = manager.persistent_document_catalog(
                    self._execution
                )

                return {
                    "version": API_VERSION,
                    "ok": True,
                    "result": {"documents": documents, "revoked_permission_ids": manager.revoked_document_permission_ids(self._execution)},
                }


            if operation == "documents.commit":
                if self._execution is None:
                    return failure("Resource execution unavailable.")
                document_id = request.get("document_id")
                if not isinstance(document_id, str) or not 1 <= len(document_id) <= 64:
                    return failure("Invalid document identifier.")
                try:
                    self._execution.session.commit_document(document_id)
                except ResourcePermissionError as error:
                    return failure(str(error))
                return {
                    "version": API_VERSION,
                    "ok": True,
                    "result": {"committed": True, "document_id": document_id},
                }

            if operation == "capabilities.request":
                resource = request.get("resource")

                if (
                    not isinstance(resource, dict)
                    or set(resource) != {"kind"}
                ):
                    return failure("Invalid resource request.")

                manager = getattr(
                    self._user_api,
                    "permission_manager",
                    None
                )

                provision = getattr(
                    manager,
                    "provision_capability",
                    None
                )

                if self._execution is None or not callable(provision):
                    return failure(
                        "Resource execution unavailable."
                    )

                target = provision(
                    self._execution,
                    request.get("capability"),
                    resource.get("kind"),
                    request.get("access"),
                    request.get("duration"),
                )

                try:
                    target = os.fspath(target)
                except (TypeError, ValueError):
                    target = None

                if not isinstance(target, str):
                    return failure(
                        "Resource selection or authorization denied."
                    )

                target_path = PurePosixPath(target)
                session_root = PurePosixPath(VirtualUserSpace.SESSION)

                if (
                    not target_path.is_absolute()
                    or ".." in target_path.parts
                    or target_path == session_root
                    or not target_path.is_relative_to(session_root)
                ):
                    return failure(
                        "Resource selection or authorization denied."
                    )

                result = {
                    "approved": True,
                    "provisioned": True,
                    "path": target_path.as_posix(),
                }
                if request.get("capability") in ("documents.write", "documents.sync"):
                    parts = target_path.relative_to(session_root).parts
                    if len(parts) != 2:
                        return failure("Invalid writable document path.")
                    result["document_id"] = parts[0]

                    if request.get("capability") == "documents.sync":
                        catalog = manager.persistent_document_catalog(
                            self._execution
                        )
                        for document in catalog:
                            if document["path"] == result["path"]:
                                result["permission_id"] = document["permission_id"]
                                break


                return {"version": API_VERSION, "ok": True, "result": result}

            result = self._user_api.request(request)

            return {
                "version": API_VERSION,
                "ok": True,
                "result": result,
            }

        except PermissionDenied:
            return failure("User authorization denied.")

        except Exception:
            import logging
            resource = request.get('resource') if isinstance(request, dict) else None
            logging.getLogger(__name__).exception(
                'User API request failed: operation=%r, capability=%r, '
                'resource_kind=%r, access=%r',
                operation,
                request.get('capability') if isinstance(request, dict) else None,
                resource.get('kind') if isinstance(resource, dict) else None,
                request.get('access') if isinstance(request, dict) else None,
            )
            return failure("User API request failed.")

    def serve(self, channel):
        channel.settimeout(1.0)

        while True:
            if self._execution is not None:
                try:
                    self._user_api.permission_manager.reconcile_document_revocations(
                        self._execution
                    )
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception(
                        "Document revocation cleanup incomplete."
                    )

            try:
                message, limit = receive_request(channel)
            except socket.timeout:
                continue
            except OSError:
                return
            except ValueError as error:
                response = failure(str(error))
            else:
                if not message:
                    return

                response = self.handle(
                    message,
                    max_bytes=limit
                )

            encoded = json.dumps(
                response, ensure_ascii=False
            ).encode("utf-8", errors="backslashreplace")

            try:
                if len(encoded) > MAX_MESSAGE_BYTES:

                    large_response = False

                    if (
                        response.get("ok")
                        and len(encoded) <= MAX_RESPONSE_BYTES
                    ):
                        request = json.loads(message)

                        large_response = (
                            request.get("operation") in (
                                "documents.import_text",
                                "applications.discover",
                            )
                            and request.get("response_transport")
                            == "sealed-memfd-v1"
                        )

                    if large_response:
                        if not send_large_response(
                            channel, encoded
                        ):
                            return

                        continue

                    encoded = json.dumps(
                        failure("Response too large.")
                    ).encode("utf-8")

                if channel.send(encoded) != len(encoded):
                    return

            except OSError:
                return


@contextmanager
def brokered_channel(
    user_api, application_id, execution_identity,
    execution=None
):
    """Provide an authenticated User API channel for one execution."""

    broker = SessionBroker(
        user_api,
        application_id,
        execution_identity=execution_identity,
        execution=execution
    )

    server, client = socket.socketpair(
        socket.AF_UNIX,
        socket.SOCK_SEQPACKET
    )

    worker = threading.Thread(
        target=broker.serve,
        args=(server,),
        daemon=True
    )

    try:
        worker.start()
        yield client
    finally:
        client.close()

        try:
            server.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

        if worker.ident is not None:
            worker.join()

        server.close()


def run_confined_session(
    user_api,
    kernel_api,
    application_id,
    application_root,
    executable,
    data_root,
    arguments=(),
    *,
    graphical=False,
    gpu=False,
    services=(),
    outbound=False,
    execution_identity=None,
    execution=None,
    software_catalog=None,
    cancellation=None
):
    """Run an isolated application with a private API channel.

    The trusted launcher must supply a verified identity.
    This helper is not itself an application registrar.
    """

    if cancellation is not None:
        cancellation.checkpoint()

    if execution is not None and execution_identity is None:
        execution_identity = execution.identity

    broker = SessionBroker(
        user_api,
        application_id,
        execution_identity=execution_identity,
        execution=execution,
        software_catalog=software_catalog,
    )

    server, client = socket.socketpair(
        socket.AF_UNIX,
        socket.SOCK_SEQPACKET
    )

    from contextlib import ExitStack

    with server, client, ExitStack() as stack:
        worker = threading.Thread(
            target=broker.serve,
            args=(server,)
        )

        worker.start()

        try:
            capabilities = {}

            if cancellation is not None:
                cancellation.checkpoint()
                capabilities["cancellation"] = cancellation

            if graphical:
                capabilities["graphical"] = True

            if gpu:
                capabilities["gpu"] = True

            if services:
                capabilities["services"] = services

            if outbound:
                capabilities["outbound"] = True

            if execution is not None:
                capabilities.update(execution.kernel_options())

                if graphical:
                    from .graphical_execution import graphical_execution

                    capabilities.update(stack.enter_context(
                        graphical_execution(
                            execution,
                            user_api.home
                        )
                    ))

            return kernel_api.execute_confined(
                application_root,
                executable,
                data_root,
                arguments,
                request_channel=client,
                **capabilities
            )

        finally:
            client.close()

            try:
                server.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

            worker.join()
