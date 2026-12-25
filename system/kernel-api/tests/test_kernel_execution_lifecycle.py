"""Execution cancellation across Kernel API boundaries."""

import unittest

from unittest.mock import Mock, patch

from nord_kernel_api.api import KernelAPI, KernelAPIError
from nord_kernel_api.adapters.linux import LinuxKernelAdapter
from nord_kernel_api.execution import (
    ExecutionCancellation,
    ExecutionCancelled,
)


class KernelExecutionLifecycleTests(unittest.TestCase):

    def setUp(self):
        self.adapter = Mock(spec=LinuxKernelAdapter)
        self.api = KernelAPI(adapter=self.adapter)

    def native(self, **options):
        return self.api.execute_confined(
            "/ApplicationSpace/NordOS/Applications/Example",
            "bin/example",
            "/data/example",
            **options,
        )

    def linux(self, **options):
        return self.api.execute_linux_runtime(
            "Debian",
            "/usr/bin/example",
            "/data/example",
            **options,
        )

    def test_native_cancellation_forwarded(self):
        token = ExecutionCancellation()
        self.native(cancellation=token)

        self.assertIs(
            self.adapter.execute_confined.call_args.kwargs[
                "cancellation"
            ],
            token,
        )

    def test_linux_cancellation_forwarded(self):
        token = ExecutionCancellation()
        self.linux(cancellation=token)

        self.assertIs(
            self.adapter.execute_linux_runtime.call_args.kwargs[
                "cancellation"
            ],
            token,
        )

    def test_cancelled_requests_never_reach_adapter(self):
        token = ExecutionCancellation()
        token.cancel()

        for launch in (self.native, self.linux):
            with self.subTest(launch=launch.__name__):
                with self.assertRaises(ExecutionCancelled):
                    launch(cancellation=token)

        self.adapter.execute_confined.assert_not_called()
        self.adapter.execute_linux_runtime.assert_not_called()

    def test_invalid_tokens_rejected(self):
        for launch in (self.native, self.linux):
            for token in (True, {}, "cancel"):
                with self.subTest(
                    launch=launch.__name__, token=token
                ):
                    with self.assertRaises(KernelAPIError):
                        launch(cancellation=token)

        self.adapter.execute_confined.assert_not_called()
        self.adapter.execute_linux_runtime.assert_not_called()

    def test_native_adapter_preserves_token(self):
        token = ExecutionCancellation()

        with patch(
            "nord_kernel_api.adapters.linux_confinement."
            "execute_confined"
        ) as execute:
            LinuxKernelAdapter().execute_confined(
                "/application",
                "bin/example",
                "/data",
                (),
                cancellation=token,
            )

            self.assertIs(
                execute.call_args.kwargs["cancellation"],
                token,
            )

    def test_linux_adapter_preserves_token(self):
        token = ExecutionCancellation()

        with patch(
            "nord_kernel_api.adapters.linux_runtime."
            "execute_linux_runtime"
        ) as execute:
            LinuxKernelAdapter().execute_linux_runtime(
                "Debian",
                "/usr/bin/example",
                "/data",
                (),
                cancellation=token,
            )

            self.assertIs(
                execute.call_args.kwargs["cancellation"],
                token,
            )


if __name__ == "__main__":
    unittest.main()
