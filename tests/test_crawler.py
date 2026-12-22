from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

from sigaansioso.config import Settings
from sigaansioso.crawler import SigaaCrawler
from sigaansioso.errors import MonitorError

FIXTURES = Path(__file__).parent / "fixtures"
LOGIN = """<form name="loginForm" action="/sigaa/logar.do" method="post">
<input name="user.login"><input name="user.senha" type="password">
<input type="submit" value="Entrar"></form>"""


def test_navigation_failure_reports_stage_without_raw_credentials():
    with patch(
        "sigaansioso.crawler.sync_playwright",
        side_effect=PlaywrightError(
            "https://example.test/?token=private-token "
            "net::ERR_CONNECTION_TIMED_OUT private-password"
        ),
    ):
        with pytest.raises(MonitorError) as error:
            SigaaCrawler(Settings(transport="browser")).collect()
    assert "inicialização do navegador" in str(error.value)
    assert "ERR_CONNECTION_TIMED_OUT" in str(error.value)
    assert "private-" not in str(error.value)
    assert "example.test" not in str(error.value)


def test_public_get_is_retried_once_on_timeout():
    page = Mock(url="https://sigaa.example.test/sigaa/verTelaLogin.do")
    page.goto.side_effect = [PlaywrightTimeout("private-url"), Mock(status=200)]
    settings = Settings(base_url="https://sigaa.example.test/sigaa", request_delay_seconds=0)
    SigaaCrawler(settings)._goto(page, "/verTelaLogin.do")
    assert page.goto.call_count == 2


def test_public_get_does_not_retry_forever():
    page = Mock(url="https://sigaa.example.test/sigaa/verTelaLogin.do")
    page.goto.side_effect = PlaywrightTimeout("private-url")
    settings = Settings(base_url="https://sigaa.example.test/sigaa", request_delay_seconds=0)
    with pytest.raises(PlaywrightTimeout):
        SigaaCrawler(settings)._goto(page, "/verTelaLogin.do")
    assert page.goto.call_count == 2


@pytest.mark.parametrize("popup", [False, True])
@pytest.mark.parametrize(
    "portal", [False, True, "names-only", "empty-first", "partial-portal", "opaque-switcher"]
)
def test_browser_login_classes_and_individual_grades(popup, portal):
    courses = (FIXTURES / "courses.html").read_text()
    portal_courses = (FIXTURES / "portal_courses.html").read_text()
    classroom_courses = (FIXTURES / "classroom_courses.html").read_text()
    has_complete_switcher = portal in {"partial-portal", "opaque-switcher"}
    if has_complete_switcher:
        portal_courses = portal_courses.replace(
            "</tbody>",
            """<tr><td><a href="#"
            onclick="enterCourse('105');return false; /* {'idTurma':'105'} */">
            CMP105 - SISTEMAS</a></td></tr></tbody>""",
        )
    if portal == "opaque-switcher":
        for identifier in range(101, 106):
            classroom_courses = classroom_courses.replace(
                f"'idTurma':'{identifier}'", f"'frontEndIdTurma':'opaque-{identifier}'"
            )
    if portal == "names-only":
        portal_courses = portal_courses.replace("MAT101 - ", "").replace("FIS102 - ", "")
    grades = (FIXTURES / "grades.html").read_text()
    settings = Settings(
        base_url="https://sigaa.example.test/sigaa",
        username="test-user",
        password="test-password",
        request_delay_seconds=0,
        timeout_seconds=5,
    )
    state = {"logged_in": False, "active_course": None, "visited": []}
    codes = {"101": "MAT101", "102": "FIS102", "103": "EST103", "104": "LET104", "105": "CMP105"}

    def classroom_page():
        code = codes[state["active_course"]]
        target = 'target="_blank"' if popup else ""
        menu = f"""<div id="linkCodigoTurma">{code} -</div>
            <button onclick="document.getElementById('students').hidden=false">Alunos</button>
            <div id="students" hidden><a href="/sigaa/grades" {target}>
            <div class="itemMenu">Ver Notas</div></a></div>"""
        if has_complete_switcher:
            return classroom_courses.replace("</body>", menu + "</body>")
        return menu

    def handle(route):
        request = route.request
        path = request.url.split(".test")[-1]
        if path == "/sigaa/verTelaLogin.do":
            body = LOGIN
        elif path == "/sigaa/logar.do":
            assert parse_qs(request.post_data) == {
                "user.login": ["test-user"],
                "user.senha": ["test-password"],
            }
            state["logged_in"] = True
            body = courses
        elif path == "/sigaa/portais/discente/turmas.jsf":
            assert state["logged_in"]
            body = "<h2>Acesso não disponível</h2>" if portal else courses
        elif path == "/sigaa/portais/discente/discente.jsf":
            assert state["logged_in"]
            body = portal_courses
        elif path == "/sigaa/course":
            state["active_course"] = parse_qs(request.post_data)["idTurma"][0]
            body = classroom_page()
        elif path == "/sigaa/ava/index.jsf":
            assert has_complete_switcher
            body = classroom_page()
        elif path == "/sigaa/grades":
            state["visited"].append(state["active_course"])
            body = grades
            if state["active_course"] != "101":
                body = body.replace("MAT101", codes[state["active_course"]])
            elif portal == "empty-first":
                body = """<p id="linkCodigoTurma">MAT101 - </p><div id="conteudo">
                <ul class="warning"><li>Ainda não foram lançadas notas.</li></ul></div>"""
        else:
            raise AssertionError(f"Unexpected request: {path}")
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            context = browser.new_context()
            context.route("**/*", handle)
            page = context.new_page()
            page.set_default_timeout(5000)
            crawler = SigaaCrawler(settings)
            crawler._login(page)
            collected = crawler._collect(page)
            expected = (
                ["101", "102", "103", "104", "105"] if has_complete_switcher else ["101", "102"]
            )
            expected_ids = (
                [f"code:{codes[item]}" for item in expected]
                if portal == "opaque-switcher"
                else expected
            )
            assert [c.id for c, _ in collected] == expected_ids
            assert state["visited"] == expected
            if portal == "empty-first":
                assert collected[0][1] == []
                assert collected[1][1][0].value == "8.5"
            else:
                assert [values[0].value for _, values in collected] == ["8.5"] * len(expected)
            assert len(context.pages) == 1
        finally:
            browser.close()


def test_rejected_login_fails_without_exposing_credentials():
    settings = Settings(
        base_url="https://sigaa.example.test/sigaa",
        username="private-user",
        password="private-password",
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            context = browser.new_context()
            context.route(
                "**/*",
                lambda route: route.fulfill(status=200, content_type="text/html", body=LOGIN),
            )
            with pytest.raises(MonitorError, match="Login recusado") as error:
                SigaaCrawler(settings)._login(context.new_page())
            assert "private-password" not in str(error.value)
        finally:
            browser.close()


@pytest.mark.parametrize(
    "result,expected",
    [
        ("<h2>Relatório de Notas do Aluno</h2><table><tr><td>Teste</td></tr></table>", "acessível"),
        ("<h2>Acesso Negado</h2>", "recusada"),
    ],
)
def test_general_report_diagnosis(result, expected):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            context = browser.new_context()
            context.route(
                "**/*",
                lambda route: route.fulfill(
                    status=200, content_type="text/html; charset=utf-8", body=result
                ),
            )
            page = context.new_page()
            page.set_content("""<button onmouseover="document.querySelector('a').hidden=false">
                Ensino</button><a hidden href="https://sigaa.example.test/grades">
                Consultar Minhas Notas</a>""")
            assert expected in SigaaCrawler(Settings(timeout_seconds=5))._check_general_access(page)
        finally:
            browser.close()
