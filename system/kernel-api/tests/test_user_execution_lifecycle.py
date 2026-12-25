"""User API execution lifecycle and authority tests."""

import unittest

from unittest.mock import Mock, patch

from nord_kernel_api.execution import (
    ExecutionCancellation,
    ExecutionCancelled,
)
from nord_user_api.api import UserAPI, APIError
from nord_user_api.backends import ISOLATED_PROFILES


class UserExecutionLifecycleTests(unittest.TestCase):

    def setUp(self):
        self.api = UserAPI()
        self.backend = Mock()
        self.backend.available = True

        self.api.backends = {
            "nordos": self.backend,
            "linux": self.backend,
        }

        self.api.information = Mock()

        caller = patch(
            "nord_user_api.api.assert_application_caller"
        )
        caller.start()
        self.addCleanup(caller.stop)

    def test_native_cancellation_forwarded(self):
        token = ExecutionCancellation()

        self.api.information.return_value = {
            "id": "example",
            "environment": "nordos",
            "runtime_profile": next(iter(ISOLATED_PROFILES)),
        }

        with patch(
            "nord_user_api.runtime.launch_isolated"
        ) as launch:
            self.api.launch(
                "example",
                cancellation=token,
            )

            self.assertIs(
                launch.call_args.kwargs["cancellation"],
                token,
            )

        self.backend.launch.assert_not_called()

    def test_linux_cancellation_forwarded(self):
        token = ExecutionCancellation()

        self.api.information.return_value = {
            "id": "example",
            "environment": "linux",
        }

        self.api.launch(
            "example",
            cancellation=token,
        )

        options = self.backend.launch.call_args.kwargs

        self.assertIs(options["cancellation"], token)
        self.assertTrue(options["resource_access"])
        self.assertIs(options["user_api"], self.api)

    def test_cancelled_launch_rejected_before_resolution(self):
        token = ExecutionCancellation()
        token.cancel()

        with self.assertRaises(ExecutionCancelled):
            self.api.launch(
                "example",
                cancellation=token,
            )

        self.api.information.assert_not_called()
        self.backend.launch.assert_not_called()

    def test_invalid_cancellation_rejected(self):
        for token in (True, {}, "cancel"):
            with self.subTest(token=token):
                with self.assertRaises(APIError):
                    self.api.launch(
                        "example",
                        cancellation=token,
                    )

        self.api.information.assert_not_called()
        self.backend.launch.assert_not_called()

    def test_cancellable_legacy_launch_rejected(self):
        self.api.information.return_value = {
            "id": "example",
            "environment": "nordos",
        }

        with self.assertRaises(APIError):
            self.api.launch(
                "example",
                cancellation=ExecutionCancellation(),
            )

        self.backend.launch.assert_not_called()

    def test_existing_legacy_contract_preserved(self):
        self.api.information.return_value = {
            "id": "example",
            "environment": "nordos",
        }

        self.api.launch("example")

        self.assertNotIn(
            "cancellation",
            self.backend.launch.call_args.kwargs,
        )


if __name__ == "__main__":
    unittest.main()
