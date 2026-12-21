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
