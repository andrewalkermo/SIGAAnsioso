from unittest.mock import Mock, patch

import pytest
import requests

from sigaansioso.errors import MonitorError
from sigaansioso.telegram import TelegramNotifier


@pytest.mark.parametrize("failure", ["network", "http", "api", "json"])
def test_telegram_failures_are_redacted(failure):
    response = Mock()
    response.json.return_value = {"ok": failure != "api"}
    if failure == "http":
        response.raise_for_status.side_effect = requests.HTTPError("private-token")
    if failure == "json":
        response.json.side_effect = ValueError("private-message")
    with patch("sigaansioso.telegram.requests.post", return_value=response) as post:
        if failure == "network":
            post.side_effect = requests.Timeout("private-token")
        with pytest.raises(MonitorError) as error:
            TelegramNotifier("private-token", "private-chat").send("private-message")
        assert "private-" not in str(error.value)
        assert post.call_count == 1


def test_telegram_plain_text_and_api_success():
    response = Mock()
    response.json.return_value = {"ok": True}
    with patch("sigaansioso.telegram.requests.post", return_value=response) as post:
        TelegramNotifier("test-token", "test-chat").send("Nota <8> & matéria _X_")
        payload = post.call_args.kwargs["json"]
        assert "parse_mode" not in payload
        assert payload["text"] == "Nota <8> & matéria _X_"
        assert post.call_args.kwargs["timeout"] == (10, 30)


@pytest.mark.parametrize(
    "status,description,expected",
    [
        (401, "Unauthorized private-token", "token do bot recusado"),
        (404, "Not Found private-token", "token ou endereço"),
        (400, "Bad Request: chat not found private-chat", "chat não encontrado"),
        (403, "Forbidden: bot was blocked by the user private-chat", "bot está bloqueado"),
        (403, "Forbidden: bot can't initiate conversation with a user", "envie /start"),
        (429, "Too Many Requests private-token", "limite de envios"),
    ],
)
def test_api_errors_explain_required_fix_without_raw_response(status, description, expected):
    response = Mock(status_code=status)
    response.json.return_value = {"ok": False, "error_code": status, "description": description}
    response.raise_for_status.side_effect = requests.HTTPError("private-token")
    with patch("sigaansioso.telegram.requests.post", return_value=response):
        with pytest.raises(MonitorError) as error:
            TelegramNotifier("private-token", "private-chat").send("private-grade")
    assert expected in str(error.value)
    assert "private-" not in str(error.value)
