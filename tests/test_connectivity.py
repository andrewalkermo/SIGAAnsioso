from unittest.mock import Mock

import pytest

from scripts.check_connectivity import main


@pytest.mark.parametrize(
    ("statuses", "reachable"),
    [([200, 200], True), ([200, TimeoutError()], False), ([TimeoutError()] * 2, False)],
)
def test_preflight_requires_two_successes_and_publishes_decision(
    monkeypatch, tmp_path, capsys, statuses, reachable
):
    output = tmp_path / "output"
    output.write_text("previous=value\n")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr("socket.getaddrinfo", lambda *args, **kwargs: [])
    responses = []
    for status in statuses:
        if isinstance(status, Exception):
            responses.append(status)
        else:
            response = Mock(status=status)
            context = Mock()
            context.__enter__ = Mock(return_value=response)
            context.__exit__ = Mock(return_value=False)
            responses.append(context)
    request = Mock(side_effect=responses)
    monkeypatch.setattr("urllib.request.urlopen", request)
    assert main() == (0 if reachable else 1)
    assert output.read_text() == f"previous=value\nreachable={str(reachable).lower()}\n"
    assert request.call_count == 2
    for call in request.call_args_list:
        assert call.kwargs["timeout"] == 8
        assert not call.args[0].has_header("Authorization")
    assert "password" not in capsys.readouterr().out
