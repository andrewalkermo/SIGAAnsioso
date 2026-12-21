import io
import json
import zipfile
from unittest.mock import Mock

import pytest
import requests

from scripts.github_state import RestoreError, restore


def response(data=None, content=b""):
    value = Mock(content=content)
    value.json.return_value = data
    return value


def artifact(expired=False):
    return {
        "workflow_run": {"head_branch": "main", "id": 123},
        "expired": expired,
        "archive_download_url": "https://api.github.com/download",
    }


def run(event="schedule"):
    return {
        "path": ".github/workflows/monitor.yml",
        "event": event,
        "head_repository": {"full_name": "owner/repo"},
    }


def test_restore_state_from_last_run_even_if_monitor_failed(tmp_path):
    content = {"version": 1, "scope": "test", "courses": {}, "pending": ["pending"]}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("state.json", json.dumps(content))
    session = Mock()
    session.get.side_effect = [
        response({"artifacts": [artifact()]}),
        response(run()),
        response(content=buffer.getvalue()),
    ]
    destination = tmp_path / "data/state.json"
    assert restore(session, "owner/repo", "main", destination)
    assert json.loads(destination.read_text()) == content


def test_first_run_has_no_previous_state(tmp_path):
    session = Mock()
    session.get.side_effect = [response({"artifacts": []}), response({"workflow_runs": []})]
    assert not restore(session, "owner/repo", "main", tmp_path / "state.json")


def test_expired_state_is_not_silently_reset(tmp_path):
    session = Mock()
    session.get.side_effect = [response({"artifacts": [artifact(expired=True)]}), response(run())]
    with pytest.raises(RestoreError, match="expirou"):
        restore(session, "owner/repo", "main", tmp_path / "state.json")


def test_pull_request_artifact_is_ignored(tmp_path):
    session = Mock()
    session.get.side_effect = [
        response({"artifacts": [artifact()]}),
        response(run("pull_request")),
        response({"workflow_runs": []}),
    ]
    assert not restore(session, "owner/repo", "main", tmp_path / "state.json")


def test_github_api_error_does_not_reset_state(tmp_path):
    destination = tmp_path / "state.json"
    destination.write_text("original")
    session = Mock()
    session.get.side_effect = requests.Timeout()
    with pytest.raises(requests.Timeout):
        restore(session, "owner/repo", "main", destination)
    assert destination.read_text() == "original"


def test_deleted_state_after_success_is_not_silently_reset(tmp_path):
    session = Mock()
    session.get.side_effect = [
        response({"artifacts": []}),
        response({"workflow_runs": [{"event": "schedule", "id": 123}]}),
        response({"jobs": [{"name": "monitor", "conclusion": "success"}]}),
    ]
    with pytest.raises(RestoreError, match="execuções anteriores"):
        restore(session, "owner/repo", "main", tmp_path / "state.json")


def test_runs_waiting_for_secrets_do_not_block_first_baseline(tmp_path):
    session = Mock()
    session.get.side_effect = [
        response({"artifacts": []}),
        response({"workflow_runs": [{"event": "workflow_dispatch", "id": 123}]}),
        response(
            {
                "jobs": [
                    {"name": "configuration", "conclusion": "success"},
                    {"name": "monitor", "conclusion": "skipped"},
                ]
            }
        ),
    ]
    assert not restore(session, "owner/repo", "main", tmp_path / "state.json")
