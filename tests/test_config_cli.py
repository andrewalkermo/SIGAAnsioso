from dataclasses import replace
from unittest.mock import patch

import pytest

from sigaansioso.cli import main, run_once
from sigaansioso.config import Settings, load_settings
from sigaansioso.errors import MonitorError
from sigaansioso.parsing import Course, Grade
from sigaansioso.state import account_scope, load_state, prepare_state, save_state

COLLECTED = [(Course("1", "MAT101", "Cálculo", "2026.2"), [Grade("exam:1", "P1", "8")])]


def test_env_overrides_toml_and_secrets_do_not_appear_in_repr(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('[sigaa]\nusername="file-user"\npassword="file-password"\nheadless=false')
    monkeypatch.setenv("SIGAA_USERNAME", "env-user")
    monkeypatch.setenv("SIGAA_HEADLESS", "true")
    settings = load_settings(path)
    assert settings.username == "env-user"
    assert settings.headless is True
    assert settings.password == "file-password"
    assert "file-password" not in repr(settings)
    assert "env-user" not in repr(settings)


@pytest.mark.parametrize(
    "url",
    [
        "http://sigaa.test/sigaa",
        "https://user:password@sigaa.test",
        "https://sigaa.test/?token=secret",
    ],
)
def test_credentials_only_over_configured_https(url):
    with pytest.raises(MonitorError):
        Settings(base_url=url).validate(sigaa=False, telegram=False)


@pytest.mark.parametrize(
    "values",
    [
        {"timeout_seconds": float("nan")},
        {"request_delay_seconds": float("inf")},
        {"base_url": "https://[invalid"},
        {"base_url": "https://sigaa.test:invalid"},
    ],
)
def test_malformed_network_settings_are_reported_without_traceback(values):
    with pytest.raises(MonitorError):
        Settings(**values).validate(sigaa=False, telegram=False)


def test_cli_invalid_config_does_not_leak_values(tmp_path, capsys):
    path = tmp_path / "config.toml"
    path.write_text('password="secret"\ninvalid syntax')
    assert main(["--config", str(path)]) == 1
    assert "secret" not in capsys.readouterr().err


def test_dry_run_does_not_require_telegram_or_change_state(tmp_path):
    path = tmp_path / "state.json"
    settings = Settings(state_file=path)
    with (
        patch("sigaansioso.cli.SigaaCrawler") as crawler,
        patch("sigaansioso.cli.TelegramNotifier") as telegram,
    ):
        crawler.return_value.collect.return_value = COLLECTED
        run_once(settings, dry_run=True)
        assert not path.exists()
        telegram.return_value.send.assert_not_called()


def test_crawl_failure_preserves_previous_snapshot(tmp_path):
    settings = Settings(state_file=tmp_path / "state.json")
    state, _ = prepare_state(None, COLLECTED, account_scope(settings))
    save_state(settings.state_file, state)
    before = settings.state_file.read_bytes()
    with patch("sigaansioso.cli.SigaaCrawler") as crawler:
        crawler.return_value.collect.side_effect = MonitorError("SIGAA indisponível")
        with pytest.raises(MonitorError):
            run_once(settings)
    assert settings.state_file.read_bytes() == before


def test_saved_pending_messages_are_sent_even_if_sigaa_is_offline(tmp_path):
    settings = Settings(state_file=tmp_path / "state.json")
    initial, _ = prepare_state(None, [(COLLECTED[0][0], [])], account_scope(settings))
    state, _ = prepare_state(initial, COLLECTED, account_scope(settings))
    save_state(settings.state_file, state)
    with (
        patch("sigaansioso.cli.SigaaCrawler") as crawler,
        patch("sigaansioso.cli.TelegramNotifier") as telegram,
    ):
        crawler.return_value.collect.side_effect = MonitorError("SIGAA indisponível")
        with pytest.raises(MonitorError):
            run_once(settings)
        telegram.return_value.send.assert_called_once()
    assert load_state(settings.state_file, account_scope(settings))["pending"] == []


def test_end_to_end_monitor_deduplicates_and_detects_edits(tmp_path):
    settings = Settings(state_file=tmp_path / "state.json")
    with (
        patch("sigaansioso.cli.SigaaCrawler") as crawler,
        patch("sigaansioso.cli.TelegramNotifier") as telegram,
    ):
        crawler.return_value.collect.return_value = COLLECTED
        run_once(settings)
        telegram.return_value.send.assert_not_called()
        course = COLLECTED[0][0]
        crawler.return_value.collect.return_value = [(course, [Grade("exam:1", "P1", "9")])]
        run_once(settings)
        run_once(settings)
        telegram.return_value.send.assert_called_once()
        assert "8 → 9" in telegram.return_value.send.call_args.args[0]


def test_diagnose_needs_only_sigaa_credentials(monkeypatch, tmp_path):
    settings = replace(Settings(), username="test", password="test")
    with (
        patch("sigaansioso.cli.load_settings", return_value=settings),
        patch("sigaansioso.cli.SigaaCrawler") as crawler,
    ):
        crawler.return_value.diagnose.return_value = "Diagnóstico concluído"
        assert main(["--diagnose", "--config", str(tmp_path / "absent.toml")]) == 0


@pytest.mark.parametrize("option", ["--summary", "--notify-current", "--test-telegram"])
def test_routine_or_replay_notification_options_are_unavailable(option):
    with patch("sigaansioso.cli.TelegramNotifier") as telegram, pytest.raises(SystemExit):
        main([option])
    telegram.assert_not_called()


def test_legacy_notify_existing_config_cannot_send_old_grades(tmp_path, monkeypatch):
    path = tmp_path / "settings.toml"
    path.write_text("[monitor]\nnotify_existing=true\n")
    monkeypatch.setenv("MONITOR_NOTIFY_EXISTING", "true")
    settings = replace(load_settings(path), state_file=tmp_path / "state.json")
    with (
        patch("sigaansioso.cli.SigaaCrawler") as crawler,
        patch("sigaansioso.cli.TelegramNotifier") as telegram,
    ):
        crawler.return_value.collect.return_value = COLLECTED
        run_once(settings)
        run_once(settings)
        telegram.return_value.send.assert_not_called()


def test_pending_summary_is_discarded_without_notifying_even_if_sigaa_is_offline(tmp_path):
    settings = Settings(state_file=tmp_path / "state.json")
    state, _ = prepare_state(None, COLLECTED, account_scope(settings))
    state["pending"] = ["Resumo da consulta ao SIGAA — 5 matérias"]
    save_state(settings.state_file, state)
    with (
        patch("sigaansioso.cli.SigaaCrawler") as crawler,
        patch("sigaansioso.cli.TelegramNotifier") as telegram,
    ):
        crawler.return_value.collect.side_effect = MonitorError("SIGAA indisponível")
        with pytest.raises(MonitorError):
            run_once(settings)
        telegram.return_value.send.assert_not_called()
    assert load_state(settings.state_file, account_scope(settings))["pending"] == []


def test_github_logs_hide_academic_output_even_on_success(monkeypatch, capsys):
    settings = Settings(username="test", password="test", bot_token="test", chat_id="test")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with (
        patch("sigaansioso.cli.load_settings", return_value=settings),
        patch("sigaansioso.cli.run_once", side_effect=lambda *a, **kw: print("PRIVATE_MAT: 8.73")),
    ):
        assert main([]) == 0
    output = capsys.readouterr()
    assert "PRIVATE_MAT" not in output.out and "8.73" not in output.out
    assert "Verificação concluída" in output.out


@pytest.mark.parametrize("error", [MonitorError("PRIVATE_MAT: 8.73"), RuntimeError("PRIVATE_MAT")])
def test_github_failure_details_are_encrypted_and_not_printed(tmp_path, monkeypatch, capsys, error):
    from cryptography.fernet import Fernet

    from sigaansioso.protected_state import unseal

    settings = Settings(username="test", password="test", bot_token="test", chat_id="test")
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("MONITOR_STATE_KEY", key)
    monkeypatch.chdir(tmp_path)
    with (
        patch("sigaansioso.cli.load_settings", return_value=settings),
        patch("sigaansioso.cli.run_once", side_effect=error),
    ):
        assert main([]) == 1
    output = capsys.readouterr()
    assert "PRIVATE_MAT" not in output.out + output.err
    token = (tmp_path / "diagnostics/monitor.enc").read_bytes()
    assert b"PRIVATE_MAT" not in token
    assert b"PRIVATE_MAT" in unseal(token, key, purpose="diagnostics")


def test_invalid_transport_is_reported():
    with pytest.raises(MonitorError, match="SIGAA_TRANSPORT"):
        Settings(transport="invalid").validate(sigaa=False, telegram=False)


def test_auto_uses_fast_source_between_six_hour_detail_checks(tmp_path):
    settings = Settings(state_file=tmp_path / "state.json")
    with (
        patch("sigaansioso.cli.SigaaCrawler") as crawler,
        patch("sigaansioso.cli.TelegramNotifier"),
        patch("sigaansioso.cli.time.time", return_value=100000) as now,
    ):
        crawler.return_value.collect.return_value = COLLECTED
        crawler.return_value.last_source = ""
        run_once(settings)
        assert crawler.call_args.args[0].grade_source == "classrooms"
        assert (
            load_state(settings.state_file, account_scope(settings))["last_detailed_check"]
            == 100000
        )
        now.return_value = 100000 + 1800
        run_once(settings)
        assert crawler.call_args.args[0].grade_source == "auto"
        assert (
            load_state(settings.state_file, account_scope(settings))["last_detailed_check"]
            == 100000
        )
        now.return_value = 100000 + 21600
        run_once(settings)
        assert crawler.call_args.args[0].grade_source == "classrooms"


def test_incomplete_consolidated_report_cannot_remove_a_monitored_course(tmp_path):
    settings = Settings(state_file=tmp_path / "state.json", grade_source="consolidated")
    previous, _ = prepare_state(
        None, COLLECTED + [(Course("2", "LET102", "Inglês", "2026.2"), [])], account_scope(settings)
    )
    save_state(settings.state_file, previous)
    before = settings.state_file.read_bytes()
    with patch("sigaansioso.cli.SigaaCrawler") as crawler:
        crawler.return_value.collect.return_value = COLLECTED
        crawler.return_value.last_source = "consolidated"
        with pytest.raises(MonitorError, match="omitiu disciplinas"):
            run_once(settings)
    assert settings.state_file.read_bytes() == before


def test_auto_confirms_missing_consolidated_course_with_detailed_collector(tmp_path):
    from unittest.mock import Mock

    settings = Settings(state_file=tmp_path / "state.json")
    complete = COLLECTED + [(Course("2", "LET102", "Inglês", "2026.2"), [])]
    previous, _ = prepare_state(None, complete, account_scope(settings))
    previous["last_detailed_check"] = 100000
    save_state(settings.state_file, previous)
    fast, detailed = Mock(last_source="consolidated"), Mock(last_source="classrooms")
    fast.collect.return_value, detailed.collect.return_value = COLLECTED, complete
    with (
        patch("sigaansioso.cli.SigaaCrawler", side_effect=[fast, detailed]) as crawler,
        patch("sigaansioso.cli.TelegramNotifier"),
        patch("sigaansioso.cli.time.time", return_value=101800),
    ):
        run_once(settings)
        assert crawler.call_count == 2
        assert crawler.call_args.args[0].grade_source == "classrooms"
    assert load_state(settings.state_file, account_scope(settings))["last_detailed_check"] == 101800
