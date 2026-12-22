import pytest
from cryptography.fernet import Fernet

from sigaansioso.errors import MonitorError
from sigaansioso.protected_state import main, seal, unseal


def test_encrypted_backup_round_trip_preserves_content_without_plaintext():
    key = Fernet.generate_key().decode()
    content = b'{"version":1,"private_grade":"synthetic-value"}'
    encrypted = seal(content, key)
    assert b"synthetic-value" not in encrypted
    assert unseal(encrypted, key) == content


def test_another_key_cannot_restore_or_overwrite_a_backup(tmp_path, monkeypatch):
    key = Fernet.generate_key().decode()
    source = tmp_path / "state.enc"
    source.write_bytes(seal(b"private content", key))
    destination = tmp_path / "state.json"
    destination.write_text("preserved")
    monkeypatch.setenv("MONITOR_STATE_KEY", Fernet.generate_key().decode())
    assert main(["decrypt", "--input", str(source), "--output", str(destination)]) == 1
    assert destination.read_text() == "preserved"


def test_wrong_artifact_purpose_and_plaintext_are_rejected():
    key = Fernet.generate_key().decode()
    token = seal(b"migration content", key, purpose="migration")
    with pytest.raises(MonitorError):
        unseal(token, key)
    with pytest.raises(MonitorError):
        unseal(b'{"version":1}', key)


def test_sealing_requires_a_valid_key():
    with pytest.raises(MonitorError):
        seal(b"private", "")
