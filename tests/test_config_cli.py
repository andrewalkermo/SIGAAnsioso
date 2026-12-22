from dataclasses import replace
from unittest.mock import patch

import pytest

from sigaansioso.cli import main, run_once, summary_messages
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
    state, _ = prepare_state(None, COLLECTED, account_scope(settings), notify_existing=True)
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


def test_telegram_test_does_not_need_sigaa_credentials():
    settings = Settings(bot_token="test", chat_id="test")
    with (
        patch("sigaansioso.cli.load_settings", return_value=settings),
        patch("sigaansioso.cli.TelegramNotifier") as telegram,
    ):
        assert main(["--test-telegram"]) == 0
        telegram.return_value.send.assert_called_once()


def test_cli_notify_current_is_a_single_run():
    settings = Settings(username="test", password="test", bot_token="test", chat_id="test")
    with (
        patch("sigaansioso.cli.load_settings", return_value=settings),
        patch("sigaansioso.cli.run_once") as run,
    ):
        assert main(["--notify-current"]) == 0
        run.assert_called_once_with(
            settings, dry_run=False, notify_current=True, send_summary=False
        )


def test_summary_includes_empty_courses_and_is_only_sent_when_requested(tmp_path):
    collected = COLLECTED + [(Course("2", "LET102", "Inglês", "2026.2"), [])]
    settings = Settings(state_file=tmp_path / "state.json")
    with (
        patch("sigaansioso.cli.SigaaCrawler") as crawler,
        patch("sigaansioso.cli.TelegramNotifier") as telegram,
    ):
        crawler.return_value.collect.return_value = collected
        run_once(settings, send_summary=True)
        sent = telegram.return_value.send.call_args.args[0]
        assert "2 matéria(s)" in sent and "MAT101" in sent and "LET102" in sent
        assert "P1: 8" in sent and "Sem notas lançadas nesta consulta" in sent
        run_once(settings)
        telegram.return_value.send.assert_called_once()


def test_summary_is_queued_before_telegram_failure(tmp_path):
    settings = Settings(state_file=tmp_path / "state.json")
    with (
        patch("sigaansioso.cli.SigaaCrawler") as crawler,
        patch("sigaansioso.cli.TelegramNotifier") as telegram,
    ):
        crawler.return_value.collect.return_value = COLLECTED
        telegram.return_value.send.side_effect = MonitorError("Telegram indisponível")
        with pytest.raises(MonitorError):
            run_once(settings, send_summary=True)
    state = load_state(settings.state_file, account_scope(settings))
    assert state["pending"] == summary_messages(COLLECTED)


def test_large_summary_respects_telegram_message_limit():
    collected = [
        (COLLECTED[0][0], [Grade(str(i), "Avaliação " + "x" * 300, "10") for i in range(100)])
    ]
    messages = summary_messages(collected)
    assert len(messages) > 1
    assert all(0 < len(message) <= 4000 for message in messages)
    assert sum(message.count(": 10") for message in messages) == 100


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
