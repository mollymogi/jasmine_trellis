from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jasmine_core import interpreter_cli
from jasmine_core.capture import antigravity_session


class CascadeStatusAndCaptureSkipTests(unittest.TestCase):
    def test_antigravity_normalize_skips_internal_interpreter_by_source_marker(self) -> None:
        sid = "11111111-2222-3333-4444-555555555555"
        with tempfile.TemporaryDirectory(prefix="jasmine-agy-interp-") as interp_dir, tempfile.TemporaryDirectory(
            prefix="user-proj-"
        ) as user_dir:
            base_payload = {
                "conversationId": sid,
                "invocationNum": 0,
                "initialNumSteps": 1,
                "lastUserInput": "You are a data-only Interpreter. Pasted by user.",
            }
            # Internal interpreter scratch dir is ignored
            self.assertIsNone(
                antigravity_session.normalize("PreInvocation", {**base_payload, "workspacePaths": [interp_dir]})
            )
            # Normal user directory is NOT ignored even if text mentions Interpreter prompt
            normal = antigravity_session.normalize("PreInvocation", {**base_payload, "workspacePaths": [user_dir]})
            self.assertIsNotNone(normal)
            self.assertEqual(normal["sid"], sid)

            # Env marker skips regardless of workspace path
            with mock.patch.dict(os.environ, {"JASMINE_INTERNAL_INTERPRETER": "1"}):
                self.assertIsNone(
                    antigravity_session.normalize("PreInvocation", {**base_payload, "workspacePaths": [user_dir]})
                )

    def test_magpie_extract_cascade_writes_event_id_and_phase_to_status_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status_file = Path(tmp) / "interpreter-cascade-status.json"
            observed_running: list[dict] = []

            class FakeResp:
                def __init__(self, body: bytes) -> None:
                    self._body = body

                def read(self, _n: int = -1) -> bytes:
                    return self._body

                def __enter__(self) -> "FakeResp":
                    return self

                def __exit__(self, *_args) -> None:
                    return None

            def fake_urlopen(_req, timeout=None):
                # Capture the in-flight running state before response returns
                if status_file.is_file():
                    observed_running.append(json.loads(status_file.read_text(encoding="utf-8")))
                payload = {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "schema_version": "interpretation.v1",
                                        "candidates": [],
                                        "no_action_reason": "casual_chat",
                                    }
                                )
                            }
                        }
                    ]
                }
                return FakeResp(json.dumps(payload).encode("utf-8"))

            source = {"event_id": "evt_TEST_CASCADE_123", "text": "hello", "source_type": "USER_EXPLICIT"}
            with mock.patch.dict(os.environ, {"JASMINE_CASCADE_STATUS_FILE": str(status_file)}), mock.patch.object(
                interpreter_cli, "_low_quota_providers", return_value=set()
            ), mock.patch.object(interpreter_cli.urllib.request, "urlopen", side_effect=fake_urlopen), mock.patch.object(
                interpreter_cli, "_normalize_magpie_payload", side_effect=lambda content, _src: content
            ):
                interpreter_cli._magpie_extract_cascade(
                    "prompt:", "codex/gpt-6.2-sol", source, 65536, 65536
                )

            self.assertTrue(observed_running, "should record running status before model call finishes")
            self.assertEqual(observed_running[0]["event_id"], "evt_TEST_CASCADE_123")
            self.assertEqual(observed_running[0]["phase"], "running")
            self.assertEqual(observed_running[0]["active_model"], "codex/gpt-6.2-sol")

            final_state = json.loads(status_file.read_text(encoding="utf-8"))
            self.assertEqual(final_state["event_id"], "evt_TEST_CASCADE_123")
            self.assertEqual(final_state["phase"], "completed")
            self.assertEqual(final_state["active_model"], "codex/gpt-6.2-sol")
            self.assertEqual(final_state["attempts"][-1]["status"], "ok")


if __name__ == "__main__":
    unittest.main()
