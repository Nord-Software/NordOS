import json
import unittest

from types import SimpleNamespace
from unittest.mock import Mock

from nord_user_api.confined_session import SessionBroker
from nord_user_api.resource_grants import ExecutionIdentity


class SessionLockTest(unittest.TestCase):

    def setUp(self):
        self.api = Mock()
        self.api.lock_session.return_value = True

    def request(
        self,
        caller="org.nordos.toolkit-gallery",
        execution=True,
        **fields
    ):
        identity = ExecutionIdentity.create(caller)

        broker = SessionBroker(
            self.api,
            caller,
            execution_identity=identity,
            execution=(
                SimpleNamespace(identity=identity)
                if execution else None
            ),
        )

        request = {
            "version": 1,
            "operation": "session.lock",
        }
        request.update(fields)

        return broker.handle(json.dumps(request).encode())

    def test_gallery_can_request_lock(self):
        response = self.request()
        self.assertTrue(response["ok"], response)
        self.assertTrue(response["result"]["requested"])
        self.api.lock_session.assert_called_once_with()

    def test_other_application_denied(self):
        response = self.request(caller="test.untrusted")
        self.assertFalse(response["ok"])
        self.api.lock_session.assert_not_called()

    def test_missing_execution_denied(self):
        response = self.request(execution=False)
        self.assertFalse(response["ok"])
        self.api.lock_session.assert_not_called()

    def test_identity_spoofing_denied(self):
        response = self.request(
            "test.untrusted",
            **{"application": "org.nordos.toolkit-gallery"}
        )
        self.assertFalse(response["ok"])
        self.api.lock_session.assert_not_called()

    def test_unlock_operation_denied(self):
        response = self.request(operation="session.unlock")
        self.assertFalse(response["ok"])
        self.api.lock_session.assert_not_called()

    def test_unavailable_service(self):
        self.api.lock_session.return_value = False
        response = self.request()
        self.assertFalse(response["ok"])


if __name__ == "__main__":
    unittest.main()
