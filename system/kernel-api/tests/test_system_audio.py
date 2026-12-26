import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from nord_kernel_api import KernelAPI
from nord_user_api.api import UserAPI, APIError
from nord_user_api.system_capabilities import AUDIO_OPERATIONS
from nord_user_api.system_dispatcher import SystemDispatcher
from nord_user_api.system_session import (
    SystemSessionError,
    dispatch_system_request,
    validate_system_request,
)


class SystemAudioTests(unittest.TestCase):

    def setUp(self):
        self.adapter = Mock()
        self.adapter.audio_output_state.return_value = {
            "volume": 0.65,
            "muted": True,
        }
        self.adapter.set_audio_output_volume.return_value = True
        self.adapter.set_audio_output_muted.return_value = True
        self.audio = KernelAPI(self.adapter)
        self.user_api = Mock()

    def request(self, operation, **fields):
        return {
            "version": 1,
            "operation": operation,
            **fields,
        }

    def dispatch(self, operation, **fields):
        return dispatch_system_request(
            self.user_api,
            "nord-shell",
            self.request(operation, **fields),
            audio_api=self.audio,
        )

    def test_read_output(self):
        self.assertEqual(
            self.dispatch("audio.output.read"),
            {"volume": 0.65, "muted": True},
        )
        self.user_api.request.assert_not_called()

    def test_set_volume(self):
        self.dispatch("audio.output.volume.set", volume=0.65)
        self.adapter.set_audio_output_volume.assert_called_once_with(0.65)
        self.adapter.audio_output_state.assert_called_once()

    def test_set_mute(self):
        self.dispatch("audio.output.mute.set", muted=True)
        self.adapter.set_audio_output_muted.assert_called_once_with(True)

    def test_invalid_volume_denied(self):
        for value in (True, None, -1, 1.1, "0.5",
                      float("nan"), float("inf")):
            with self.subTest(value=value):
                with self.assertRaises(SystemSessionError):
                    self.dispatch("audio.output.volume.set", volume=value)

        self.adapter.set_audio_output_volume.assert_not_called()

    def test_invalid_mute_denied(self):
        for value in (None, 0, 1, "toggle"):
            with self.assertRaises(SystemSessionError):
                self.dispatch("audio.output.mute.set", muted=value)

        self.adapter.set_audio_output_muted.assert_not_called()

    def test_unknown_component_denied(self):
        for operation in AUDIO_OPERATIONS:
            with self.assertRaises(SystemSessionError):
                validate_system_request(
                    "nord-write", self.request(operation)
                )

    def test_extra_fields_denied(self):
        with self.assertRaises(SystemSessionError):
            self.dispatch("audio.output.read", device="injected")

    def test_audio_service_unavailable(self):
        with self.assertRaises(SystemSessionError):
            dispatch_system_request(
                self.user_api,
                "nord-shell",
                self.request("audio.output.read"),
            )

    def test_application_user_api_denied(self):
        with TemporaryDirectory() as home:
            api = UserAPI(home=home)

            for operation in AUDIO_OPERATIONS:
                with self.assertRaises(APIError):
                    api.request(self.request(operation))

    def test_dispatcher_integration(self):
        dispatcher = SystemDispatcher(
            lambda: self.user_api,
            "nord-shell",
            audio_api=self.audio,
        )

        try:
            future = dispatcher.submit(
                1, self.request("audio.output.read")
            )

            self.assertEqual(
                future.result(timeout=2),
                {"volume": 0.65, "muted": True},
            )
        finally:
            dispatcher.close()
            self.assertTrue(dispatcher.wait_closed(2))


if __name__ == "__main__":
    unittest.main()
