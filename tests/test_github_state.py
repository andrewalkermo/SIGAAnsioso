import io
import json
import zipfile
from unittest.mock import Mock

import pytest
import requests
from cryptography.fernet import Fernet

from scripts.github_state import RestoreError, restore
from sigaansioso.protected_state import seal


def response(data=None, content=b""):
    value = Mock(content=content)
    value.json.return_value = data
    return value


def artifact(expired=False, created_at="2026-12-21T12:00:00Z", run_id=123):
    return {
        "workflow_run": {"head_branch": "main", "id": run_id},
        "created_at": created_at,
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


@pytest.mark.parametrize("job_name", ["monitor", "monitor / collect", "monitor_fallback / collect"])
def test_deleted_state_after_success_is_not_silently_reset(tmp_path, job_name):
    session = Mock()
    session.get.side_effect = [
        response({"artifacts": []}),
        response({"workflow_runs": [{"event": "schedule", "id": 123}]}),
        response({"jobs": [{"name": job_name, "conclusion": "success"}]}),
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


def test_restore_chooses_creation_time_even_when_api_ids_are_out_of_order(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("state.json", json.dumps({"version": 1, "marker": "newest"}))
    session = Mock()
    session.get.side_effect = [
        response(
            {
                "artifacts": [
                    artifact(created_at="2026-12-21T10:00:00Z", run_id=999),
                    artifact(created_at="2026-12-21T12:00:00Z", run_id=123),
                ]
            }
        ),
        response(run()),
        response(content=buffer.getvalue()),
    ]
    destination = tmp_path / "state.json"
    restore(session, "owner/repo", "main", destination)
    assert session.get.call_args_list[1].args[0].endswith("/actions/runs/123")
    assert json.loads(destination.read_text())["marker"] == "newest"


def test_restore_finds_newest_state_on_later_api_page(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("state.json", '{"version":1}')
    session = Mock()
    session.get.side_effect = [
        response({"artifacts": [artifact(created_at="2026-12-20T12:00:00Z")] * 100}),
        response({"artifacts": [artifact(run_id=456)]}),
        response(run()),
        response(content=buffer.getvalue()),
    ]
    restore(session, "owner/repo", "main", tmp_path / "state.json")
    assert session.get.call_args_list[1].kwargs["params"]["page"] == 2
    assert session.get.call_args_list[2].args[0].endswith("/actions/runs/456")


def test_missing_creation_time_cannot_restore_a_possibly_stale_state(tmp_path):
    item = artifact()
    del item["created_at"]
    session = Mock()
    session.get.return_value = response({"artifacts": [item]})
    destination = tmp_path / "state.json"
    destination.write_text("preserved")
    with pytest.raises(RestoreError, match="Data de criação"):
        restore(session, "owner/repo", "main", destination)
    assert destination.read_text() == "preserved"


def test_repository_rename_keeps_state_when_immutable_identity_matches(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("state.json", '{"version":1}')
    details = run()
    details["head_repository"] = {"full_name": "owner/previous-name", "id": 456}
    session = Mock()
    session.get.side_effect = [
        response({"artifacts": [artifact()]}),
        response(details),
        response(content=buffer.getvalue()),
    ]
    assert restore(session, "owner/new-name", "main", tmp_path / "state.json", repository_id=456)


def test_another_repository_id_cannot_supply_state_even_if_name_matches(tmp_path):
    details = run()
    details["head_repository"]["id"] = 999
    session = Mock()
    session.get.side_effect = [
        response({"artifacts": [artifact()]}),
        response(details),
        response({"workflow_runs": []}),
    ]
    assert not restore(session, "owner/repo", "main", tmp_path / "state.json", repository_id=456)


def encrypted_archive(content, key):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("state.enc", seal(json.dumps(content).encode(), key))
    return buffer.getvalue()


def test_encrypted_state_is_authenticated_before_being_restored(tmp_path):
    key = Fernet.generate_key().decode()
    state = {"version": 1, "scope": "test", "courses": {}, "pending": []}
    session = Mock()
    session.get.side_effect = [
        response({"artifacts": [artifact()]}),
        response(run()),
        response(content=encrypted_archive(state, key)),
    ]
    path = tmp_path / "state.json"
    assert restore(session, "owner/repo", "main", path, encryption_key=key)
    assert json.loads(path.read_text()) == state
    assert path.stat().st_mode & 0o777 == 0o600


def test_plaintext_artifact_is_refused_in_encrypted_mode(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("state.json", '{"version":1}')
    session = Mock()
    session.get.side_effect = [
        response({"artifacts": [artifact()]}),
        response(run()),
        response(content=buffer.getvalue()),
    ]
    path = tmp_path / "state.json"
    path.write_text("preserved")
    with pytest.raises(RestoreError, match="sem criptografia"):
        restore(session, "owner/repo", "main", path, encryption_key=Fernet.generate_key().decode())
    assert path.read_text() == "preserved"


def test_invalid_encrypted_artifact_does_not_fall_back_to_an_old_bootstrap(tmp_path):
    key = Fernet.generate_key().decode()
    session = Mock()
    session.get.side_effect = [
        response({"artifacts": [artifact()]}),
        response(run()),
        response(content=encrypted_archive({"version": 1}, Fernet.generate_key().decode())),
    ]
    with pytest.raises(RestoreError, match="autenticar"):
        restore(
            session,
            "owner/repo",
            "main",
            tmp_path / "state.json",
            encryption_key=key,
            bootstrap=seal(b'{"version":1}', key).decode(),
        )
    assert not (tmp_path / "state.json").exists()


def test_encrypted_bootstrap_preserves_existing_reference_on_migration(tmp_path):
    key = Fernet.generate_key().decode()
    state = {"version": 1, "scope": "existing", "courses": {}, "pending": []}
    session = Mock()
    session.get.return_value = response({"artifacts": []})
    destination = tmp_path / "state.json"
    assert restore(
        session,
        "owner/repo",
        "main",
        destination,
        encryption_key=key,
        bootstrap=seal(json.dumps(state).encode(), key).decode(),
    )
    assert json.loads(destination.read_text()) == state
    assert session.get.call_count == 1
