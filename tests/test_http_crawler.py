import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from bs4 import BeautifulSoup
from requests.adapters import BaseAdapter

from sigaansioso.config import Settings
from sigaansioso.crawler import SigaaCrawler
from sigaansioso.errors import MonitorError
from sigaansioso.http_crawler import HtmlPage, HttpSigaaCrawler, jsf_action

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "https://sigaa.example.test/sigaa"


class SigaaAdapter(BaseAdapter):
    """Servidor fictício que exige o ViewState da página atual, como o JSF real."""

    def __init__(self, *, wrong_course=False, all_reports=False):
        self.view = 0
        self.active = "101"
        self.visited = []
        self.calls = []
        self.wrong_course = wrong_course
        self.all_reports = all_reports

    def page(self, html):
        soup = BeautifulSoup(html, "html.parser")
        for form in soup.select("form"):
            hidden = soup.new_tag(
                "input",
                attrs={"name": "javax.faces.ViewState", "value": str(self.view), "type": "hidden"},
            )
            form.append(hidden)
            for link in form.select("a[onclick]"):
                number = re.search(r"enterCourse\('(\d+)'\)", link["onclick"])[1]
                field = "idTurma" if form["id"] == "turmas" else "frontEndIdTurma"
                value = number if field == "idTurma" else "opaque-" + number
                link["onclick"] = (
                    "if(typeof jsfcljs == 'function'){jsfcljs(document.getElementById('"
                    + form["id"]
                    + "'),{'source':'choose','"
                    + field
                    + "':'"
                    + value
                    + "'},'');}return false"
                )
        return str(soup)

    def classroom(self):
        code = {
            "101": "MAT101",
            "102": "FIS102",
            "103": "EST103",
            "104": "LET104",
            "105": "CMP105",
        }[self.active]
        return self.page((FIXTURES / "classroom_courses.html").read_text()).replace(
            "</body>",
            f"""<div id="linkCodigoTurma">{code} - Turma 01</div>
            <form id="formMenu" action="/sigaa/grades">
            <input name="javax.faces.ViewState" value="{self.view}">
            <a href="#" onclick="jsfcljs(document.getElementById('formMenu'),
            {{'show':'notes'}},'_blank');return false">Ver Notas</a></form></body>""",
        )

    def send(self, request, **kwargs):
        path = urlsplit(request.url).path
        self.calls.append((request.method, path))
        body = request.body or ""
        if isinstance(body, bytes):
            body = body.decode("ascii")
        data = parse_qs(body, encoding="utf-8", keep_blank_values=True)
        if request.method == "POST":
            assert data["javax.faces.ViewState"] == [str(self.view)]
        self.view += 1
        if path.endswith("verTelaLogin.do"):
            html = self.page("""<form name="loginForm" action="/sigaa/logar.do">
                <input name="user.login"><input name="user.senha" type="password">
                </form>""")
        elif path.endswith("logar.do"):
            assert data["user.login"] == ["test-user"]
            assert data["user.senha"] == ["test-password"]
            html = self.page((FIXTURES / "portal_courses.html").read_text())
        elif path.endswith("course"):
            self.active = data.get("frontEndIdTurma", data.get("idTurma"))[0].removeprefix(
                "opaque-"
            )
            html = self.classroom()
        elif path.endswith("index.jsf"):
            html = self.classroom()
        elif path.endswith("grades"):
            self.visited.append(self.active)
            if self.active == "105" or self.all_reports:
                code = {
                    "101": "MAT101",
                    "102": "FIS102",
                    "103": "EST103",
                    "104": "LET104",
                    "105": "CMP105",
                }[self.active]
                if self.wrong_course:
                    code = "WRONG999"
                html = f"""<div id="relatorio"><h3>{code} - SISTEMAS (2026.2)</h3>
                <table class="tabelaRelatorio"><thead><tr><th>Nome</th><th>Unid. 1</th>
                <th>Unid. 2</th></tr></thead><tbody><tr><td>Aluno fictício</td>
                <td>6,3</td><td>--</td></tr></tbody></table></div>"""
            else:
                html = (
                    self.classroom()
                    + """<ul class="warning"><li>
                Ainda não foram lançadas notas.</li></ul>"""
                )
        else:
            raise AssertionError(path)
        response = requests.Response()
        response.status_code = 200
        response.url = request.url
        response.encoding = "utf-8"
        response._content = html.encode()
        response._content_consumed = True
        return response

    def close(self):
        pass


def test_http_collects_all_five_using_fresh_forms_and_reports_empty_courses(capsys):
    settings = Settings(
        base_url=BASE,
        username="test-user",
        password="test-password",
        request_delay_seconds=0,
        grade_source="classrooms",
    )
    crawler = HttpSigaaCrawler(settings)
    adapter = SigaaAdapter()
    crawler.session.mount("https://", adapter)
    result = crawler.collect()
    assert len(result) == 5
    assert adapter.visited == ["101", "102", "103", "104", "105"]
    assert [c.id for c, _ in result] == [
        "code:MAT101",
        "code:FIS102",
        "code:EST103",
        "code:LET104",
        "code:CMP105",
    ]
    assert all(grades == [] for _, grades in result[:4])
    assert [g.value for g in result[4][1]] == ["6.3", None]
    log = capsys.readouterr().out
    assert log.count("ainda não foram lançadas notas") == 4
    assert "1 campo(s) preenchido(s) de 2" in log
    assert "test-password" not in log and "6.3" not in log
    assert not any(path.endswith("turmas.jsf") for _, path in adapter.calls)
    assert not any(path.endswith("index.jsf") for _, path in adapter.calls)


def test_http_rejects_report_for_a_different_course():
    crawler = HttpSigaaCrawler(
        Settings(
            base_url=BASE,
            request_delay_seconds=0,
            username="test-user",
            password="test-password",
            grade_source="classrooms",
        )
    )
    crawler.session.mount("https://", SigaaAdapter(wrong_course=True))
    with pytest.raises(MonitorError, match="não corresponde"):
        crawler.collect()


def test_http_reloads_classroom_after_a_report_without_switcher():
    crawler = HttpSigaaCrawler(
        Settings(
            base_url=BASE,
            username="test-user",
            password="test-password",
            request_delay_seconds=0,
            grade_source="classrooms",
        )
    )
    adapter = SigaaAdapter(all_reports=True)
    crawler.session.mount("https://", adapter)
    result = crawler.collect()
    assert len(result) == 5 and all(grades[0].value == "6.3" for _, grades in result)
    assert sum(path.endswith("index.jsf") for _, path in adapter.calls) == 4


@pytest.mark.parametrize("target", ["http://sigaa.example.test/login", "https://other.test/login"])
def test_http_refuses_external_form_before_sending_credentials(target, monkeypatch):
    crawler = HttpSigaaCrawler(Settings(base_url=BASE))
    page = HtmlPage(BASE, f'<form action="{target}"></form>')
    monkeypatch.setattr(crawler.session, "request", lambda *a, **kw: pytest.fail("sent"))
    with pytest.raises(MonitorError, match="fora do portal"):
        crawler._submit(page, page.soup.form, {"password": "secret"})


def test_http_refuses_external_redirect_before_following_it(monkeypatch):
    crawler = HttpSigaaCrawler(Settings(base_url=BASE))
    calls = []

    def redirect(*args, **kwargs):
        calls.append(args)
        response = requests.Response()
        response.status_code = 307
        response.headers["Location"] = "https://other.test/login"
        response._content = b""
        response._content_consumed = True
        return response

    monkeypatch.setattr(crawler.session, "request", redirect)
    with pytest.raises(MonitorError, match="fora do portal"):
        crawler._request("POST", BASE, "secret=value")
    assert len(calls) == 1


@pytest.mark.parametrize("source", ["classrooms", "consolidated"])
def test_http_never_retries_password_post_and_redacts_network_exception(monkeypatch, source):
    calls = []

    def unavailable(self, method, *args, **kwargs):
        calls.append(method)
        if method == "GET":
            if source == "consolidated":
                return HtmlPage(
                    BASE,
                    """<form id="form-login">
                    <input name="dynamic:user" type="text">
                    <input name="dynamic:password" type="password">
                    <input name="form-login:entrar" type="submit" value="Entrar"></form>""",
                )
            return HtmlPage(BASE, '<form name="loginForm"><input name="user.senha"></form>')
        raise requests.Timeout("private-password private-token")

    monkeypatch.setattr(HttpSigaaCrawler, "_request", unavailable)
    with pytest.raises(MonitorError) as error:
        HttpSigaaCrawler(Settings(base_url=BASE, grade_source=source)).collect()
    assert "private" not in str(error.value)
    assert calls == ["GET", "POST"]


def test_jsf_does_not_evaluate_nonliteral_parameters():
    soup = BeautifulSoup(
        """<form id="f"></form><a onclick="
        jsfcljs(document.getElementById('f'),{'id':evil()},'')">Ir</a>""",
        "html.parser",
    )
    with pytest.raises(MonitorError):
        jsf_action(soup, soup.a)


def test_http_is_default_transport(monkeypatch):
    monkeypatch.setattr(HttpSigaaCrawler, "collect", lambda self: ["http"])
    assert SigaaCrawler(Settings()).collect() == ["http"]


def test_consolidated_collection_uses_only_login_and_native_report():
    class ConsolidatedAdapter(SigaaAdapter):
        def send(self, request, **kwargs):
            path = urlsplit(request.url).path
            if path not in {"/sigaa/mobile/touch/menu.jsf", "/sigaa/mobile/touch/login.jsf"}:
                return super().send(request, **kwargs)
            self.calls.append((request.method, path))
            if request.method == "POST":
                data = parse_qs(request.body)
                assert data["javax.faces.ViewState"] == [str(self.view)]
            if path.endswith("login.jsf") and request.method == "GET":
                self.view += 1
                html = f'''<form id="form-login" action="/sigaa/mobile/touch/login.jsf">
                    <input name="javax.faces.ViewState" value="{self.view}">
                    <input name="form-login" value="form-login" type="hidden">
                    <input name="dynamic:username" type="text">
                    <input name="dynamic:password" type="password">
                    <input name="form-login:entrar" type="submit" value="Entrar"></form>'''
            elif path.endswith("menu.jsf") and request.method == "POST":
                assert "form-portal-discente:lnkMinhasNotas" in data
                html = (FIXTURES / "consolidated_grades.html").read_text()
            else:
                if path.endswith("login.jsf"):
                    assert data["dynamic:username"] == ["test-user"]
                    assert data["dynamic:password"] == ["test-password"]
                    assert data["form-login:entrar"] == ["Entrar"]
                self.view += 1
                html = f'''<form id="mobile" action="/sigaa/mobile/touch/menu.jsf">
                    <input name="javax.faces.ViewState" value="{self.view}">
                    <a id="form-portal-discente:lnkMinhasNotas" href="#" onclick="
                    jsfcljs(document.getElementById('mobile'),
                    {{'form-portal-discente:lnkMinhasNotas':'notes'}},'_blank')">Minhas Notas</a>
                    </form>'''
            response = requests.Response()
            response.status_code = 200
            response.encoding = "utf-8"
            response._content = html.encode()
            response._content_consumed = True
            return response

    crawler = HttpSigaaCrawler(
        Settings(
            base_url=BASE,
            username="test-user",
            password="test-password",
            request_delay_seconds=0,
            grade_source="consolidated",
        )
    )
    adapter = ConsolidatedAdapter()
    crawler.session.mount("https://", adapter)
    result = crawler.collect()
    assert len(result) == 5 and crawler.last_source == "consolidated"
    assert len(adapter.calls) == 3 and adapter.visited == []
    assert all("/mobile/touch/" in path for _, path in adapter.calls)


def test_auto_falls_back_to_classrooms_if_native_menu_is_unavailable(monkeypatch):
    crawler = HttpSigaaCrawler(
        Settings(
            base_url=BASE,
            username="test-user",
            password="test-password",
            request_delay_seconds=0,
        )
    )
    adapter = SigaaAdapter()
    crawler.session.mount("https://", adapter)
    monkeypatch.setattr(
        crawler,
        "_login",
        lambda: HtmlPage(BASE, adapter.page((FIXTURES / "portal_courses.html").read_text())),
    )
    original_get = crawler._get

    def get(path):
        if path == "/mobile/touch/menu.jsf":
            return HtmlPage(BASE, "<h1>Menu sem notas</h1>")
        if path == "/portais/discente/discente.jsf":
            return HtmlPage(BASE, adapter.page((FIXTURES / "portal_courses.html").read_text()))
        return original_get(path)

    monkeypatch.setattr(crawler, "_get", get)
    assert len(crawler.collect()) == 5
    assert crawler.last_source == "classrooms"


def test_http_form_respects_page_encoding_and_hidden_state(monkeypatch):
    crawler = HttpSigaaCrawler(Settings(base_url=BASE))
    page = HtmlPage(
        BASE,
        """<form action="/sigaa/course">
        <input name="javax.faces.ViewState" value="current-state">
        <input name="ignored" value="secret" disabled>
        <input name="unchecked" type="checkbox">
        <input name="button" type="submit" value="other-action">
        <input name="search" value="Ciência">
        </form>""",
        encoding="iso-8859-1",
    )
    sent = []
    monkeypatch.setattr(crawler, "_request", lambda *args: sent.append(args))
    crawler._submit(page, page.soup.form, {"action": "read"})
    data = parse_qs(sent[0][2], encoding="iso-8859-1")
    assert data == {
        "javax.faces.ViewState": ["current-state"],
        "search": ["Ciência"],
        "action": ["read"],
    }
    assert "Ci%EAncia" in sent[0][2]


def test_http_public_get_only_retries_once(monkeypatch):
    crawler = HttpSigaaCrawler(Settings(base_url=BASE, request_delay_seconds=0))
    calls = []

    def unavailable(*args, **kwargs):
        calls.append(args)
        raise requests.Timeout("private-url")

    monkeypatch.setattr(crawler, "_request", unavailable)
    with pytest.raises(requests.Timeout):
        crawler._get("/verTelaLogin.do")
    assert len(calls) == 2


def test_connection_timeout_is_bounded_and_password_post_is_not_retried(monkeypatch):
    crawler = HttpSigaaCrawler(Settings(base_url=BASE, timeout_seconds=45))
    calls = []

    def unavailable(*args, **kwargs):
        calls.append(kwargs)
        raise requests.ConnectTimeout()

    monkeypatch.setattr(crawler.session, "request", unavailable)
    with pytest.raises(requests.ConnectTimeout):
        crawler._request("POST", BASE, "synthetic=form")
    assert len(calls) == 1 and calls[0]["timeout"] == (8, 45)


def test_http_stops_when_login_is_refused(monkeypatch):
    crawler = HttpSigaaCrawler(Settings(base_url=BASE))
    page = HtmlPage(
        BASE,
        """<form name="loginForm">
        <input name="user.senha" type="password"></form>""",
    )
    monkeypatch.setattr(crawler, "_get", lambda path: page)
    monkeypatch.setattr(crawler, "_submit", lambda *args: page)
    with pytest.raises(MonitorError, match="Login recusado"):
        crawler.collect()


def test_mobile_login_refusal_never_sends_password_to_classic_login(monkeypatch):
    crawler = HttpSigaaCrawler(Settings(base_url=BASE))
    login = HtmlPage(
        BASE,
        """<form id="form-login">
        <input type="text" name="dynamic:user"><input type="password" name="dynamic:password">
        <input type="submit" name="form-login:entrar" value="Entrar"></form>""",
    )
    paths, submissions = [], []

    def get(path):
        paths.append(path)
        return login

    def submit(*args):
        submissions.append(args)
        return login

    monkeypatch.setattr(crawler, "_get", get)
    monkeypatch.setattr(crawler, "_submit", submit)
    with pytest.raises(MonitorError, match="Login recusado"):
        crawler.collect()
    assert paths == ["/mobile/touch/login.jsf"] and len(submissions) == 1


def test_missing_mobile_login_uses_classic_form_before_sending_credentials(monkeypatch):
    crawler = HttpSigaaCrawler(Settings(base_url=BASE))
    paths, submissions = [], []

    def get(path):
        paths.append(path)
        html = (
            '<form name="loginForm"><input name="user.senha" type="password"></form>'
            if path == "/verTelaLogin.do"
            else "<h1>Mobile indisponível</h1>"
        )
        return HtmlPage(BASE, html)

    def submit(*args):
        submissions.append(args)
        return HtmlPage(BASE, "<h1>Portal Discente</h1>")

    monkeypatch.setattr(crawler, "_get", get)
    monkeypatch.setattr(crawler, "_submit", submit)
    crawler._login()
    assert paths == ["/mobile/touch/login.jsf", "/verTelaLogin.do"]
    assert len(submissions) == 1


@pytest.mark.parametrize(
    "reply, expected",
    [
        ("<h1>Usuário Não Autorizado</h1>", "acesso recusado"),
        ("<h1>O endereço digitado não é válido</h1>", "navegação recusada"),
        ("%PDF-1.4", "devolveu PDF"),
        ("<table><tr><td>Aluno</td></tr></table>", "1 tabela(s) HTML"),
    ],
)
def test_http_diagnoses_mobile_notes_from_actual_menu_link(monkeypatch, tmp_path, reply, expected):
    crawler = HttpSigaaCrawler(Settings(base_url=BASE))
    menu = HtmlPage(BASE, """<a id="form-portal-discente:lnkMinhasNotas">Minhas Notas</a>""")
    monkeypatch.setattr(crawler, "_login", lambda: None)
    monkeypatch.setattr(crawler, "_get", lambda path: menu)
    monkeypatch.setattr(crawler, "_click", lambda page, anchor: HtmlPage(BASE, reply))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MONITOR_DEBUG_LAYOUT", "true")
    assert expected in crawler.diagnose()
    diagnostic = tmp_path / "diagnostics" / "report-layout-mobile.html"
    assert diagnostic.exists() is not reply.startswith("%PDF")
