"""Navegação HTTP dos formulários publicados pelo SIGAA, sem executar JavaScript."""

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup, Tag

from .config import Settings
from .errors import MonitorError
from .parsing import (
    Course,
    Grade,
    has_no_grades_notice,
    normalized,
    parse_classroom_courses,
    parse_consolidated_grades,
    parse_courses,
    parse_grades,
    resolve_classroom_course,
    sanitized_layout,
    text,
)


@dataclass(repr=False)
class HtmlPage:
    url: str
    html: str = field(repr=False)
    encoding: str = "utf-8"

    @property
    def soup(self) -> BeautifulSoup:
        return BeautifulSoup(self.html, "html.parser")


def form_values(form: Tag) -> dict[str, str]:
    values = {}
    for control in form.select("input[name], select[name], textarea[name]"):
        if control.find_parent("form") != form or control.has_attr("disabled"):
            continue
        kind = str(control.get("type", "text")).lower()
        if kind in {"submit", "button", "reset", "image", "file"}:
            continue
        if kind in {"radio", "checkbox"} and not control.has_attr("checked"):
            continue
        name = str(control["name"])
        if control.name == "textarea":
            values[name] = control.get_text()
        elif control.name == "select":
            option = control.select_one("option[selected]") or control.select_one("option")
            values[name] = str(option.get("value", text(option))) if option else ""
        else:
            values[name] = str(control.get("value", "on" if kind == "checkbox" else ""))
    return values


def jsf_action(soup: BeautifulSoup, anchor: Tag) -> tuple[Tag, dict[str, str]]:
    # Lê apenas pares literais do jsfcljs gerado pelo servidor. Nunca avalia JavaScript.
    literal = r"""(?:'[^'\\]*'|"[^"\\]*")"""
    action = str(anchor.get("onclick", ""))
    call = re.search(
        rf"jsfcljs\s*\(\s*document\.getElementById\(\s*({literal})\s*\)"
        rf"\s*,\s*\{{([^{{}}]*)\}}\s*,",
        action,
    )
    if not call:
        raise MonitorError(
            "Link JSF não reconhecido no transporte HTTP. Use SIGAA_TRANSPORT=browser."
        )
    form_id = call[1][1:-1]
    form = soup.find("form", id=form_id) or soup.find("form", attrs={"name": form_id})
    if form is None:
        raise MonitorError("Formulário JSF ausente na página recebida.")
    pairs = list(re.finditer(rf"({literal})\s*:\s*({literal})", call[2]))
    remainder = re.sub(rf"({literal})\s*:\s*({literal})", "", call[2])
    if not pairs or remainder.strip(" ,\r\n\t"):
        raise MonitorError("Parâmetros JSF não reconhecidos; coleta interrompida.")
    return form, {pair[1][1:-1]: pair[2][1:-1] for pair in pairs}


class HttpSigaaCrawler:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "SIGAAnsioso/0.1", "Accept-Language": "pt-BR"})
        self.requests_count = 0
        self.last_response = 0.0
        self.stage = "inicialização HTTP"
        self.last_source = ""

    def _progress(self, stage: str) -> None:
        self.stage = stage
        print(f"SIGAA HTTP: {stage}.", flush=True)

    def _url(self, target: str, relative_to: str = "") -> str:
        url = urljoin(relative_to or self.settings.base_url + "/", target)
        expected, actual = urlsplit(self.settings.base_url), urlsplit(url)
        if (
            actual.scheme != "https"
            or (actual.hostname, actual.port or 443) != (expected.hostname, expected.port or 443)
            or actual.username
            or actual.password
        ):
            raise MonitorError("Navegação HTTP fora do portal configurado recusada.")
        return url

    def _request(self, method: str, url: str, data: str | None = None) -> HtmlPage:
        url = self._url(url)
        for _ in range(10):
            delay = self.last_response + self.settings.request_delay_seconds - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.requests_count += 1
            # Redirects são seguidos aqui para validar a origem ANTES de enviar cookies/formulários.
            with self.session.request(
                method,
                url,
                data=data,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=(min(8, self.settings.timeout_seconds), self.settings.timeout_seconds),
                allow_redirects=False,
                stream=True,
            ) as response:
                self.last_response = time.monotonic()
                if response.is_redirect:
                    url = self._url(response.headers["Location"], url)
                    if response.status_code == 303 or (
                        response.status_code in {301, 302} and method == "POST"
                    ):
                        method, data = "GET", None
                    continue
                if response.status_code >= 400:
                    raise MonitorError(f"SIGAA indisponível (HTTP {response.status_code}).")
                body = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    body.extend(chunk)
                    if len(body) > 8 * 1024 * 1024:
                        raise MonitorError("Resposta do SIGAA acima do limite de leitura HTML.")
                encoding = response.encoding or "iso-8859-1"
                return HtmlPage(url, body.decode(encoding, errors="replace"), encoding)
        raise MonitorError("SIGAA excedeu o limite de redirecionamentos.")

    def _get(self, path: str) -> HtmlPage:
        # Somente GET tem uma nova tentativa; o envio de credenciais nunca é repetido.
        for attempt in range(2):
            try:
                return self._request("GET", self.settings.base_url + path)
            except (requests.Timeout, requests.ConnectionError):
                if attempt:
                    raise
                self.last_response = time.monotonic()
        raise AssertionError("unreachable")

    @staticmethod
    def _check(page: HtmlPage) -> None:
        if page.soup.select_one('input[type="password"]'):
            raise MonitorError(
                "Login recusado ou sessão expirada. Confira as credenciais do SIGAA."
            )

    def _submit(self, page: HtmlPage, form: Tag, extra: dict[str, str]) -> HtmlPage:
        target = self._url(str(form.get("action") or page.url), page.url)
        values = form_values(form)
        values.update(extra)
        body = urlencode(values, encoding=page.encoding, errors="strict")
        return self._request("POST", target, body)

    def _click(self, page: HtmlPage, anchor: Tag) -> HtmlPage:
        if "jsfcljs" in str(anchor.get("onclick", "")):
            form, values = jsf_action(page.soup, anchor)
            result = self._submit(page, form, values)
        elif not anchor.get("onclick") and anchor.get("href") not in {None, "", "#"}:
            result = self._request("GET", self._url(str(anchor["href"]), page.url))
        else:
            raise MonitorError("Link não suportado por HTTP. Use SIGAA_TRANSPORT=browser.")
        self._check(result)
        return result

    def _login_form(self) -> tuple[HtmlPage, Tag, dict[str, str]]:
        if self.settings.grade_source != "classrooms":
            self._progress("abrindo login da versão móvel")
            page = self._get("/mobile/touch/login.jsf")
            form = page.soup.select_one("form#form-login")
            if form is not None:
                users = form.select('input[type="text"][name]')
                passwords = form.select('input[type="password"][name]')
                buttons = form.select('input[type="submit"][name$=":entrar"]')
                if len(users) != 1 or len(passwords) != 1 or len(buttons) != 1:
                    raise MonitorError(
                        "Campos do login móvel não reconhecidos; coleta interrompida."
                    )
                return (
                    page,
                    form,
                    {
                        str(users[0]["name"]): self.settings.username,
                        str(passwords[0]["name"]): self.settings.password,
                        str(buttons[0]["name"]): str(buttons[0].get("value", "Entrar")),
                    },
                )
            # Só tenta outra tela antes de enviar credenciais; nunca repete um login recusado.
            self._progress("login móvel ausente; usando formulário clássico")
        self._progress("abrindo formulário de login")
        page = self._get("/verTelaLogin.do")
        form = page.soup.find("form", attrs={"name": "loginForm"})
        if form is None or not form.select_one('input[name="user.senha"]'):
            raise MonitorError("Formulário de login direto não encontrado no SIGAA.")
        return (
            page,
            form,
            {"user.login": self.settings.username, "user.senha": self.settings.password},
        )

    def _login(self) -> HtmlPage:
        page, form, credentials = self._login_form()
        self._progress("enviando formulário de login")
        page = self._submit(page, form, credentials)
        self._check(page)
        for _ in range(4):
            soup = page.soup
            if "telaAvisoLogon" in page.url:
                button = soup.select_one('form input[type="submit"][name]')
                if button is None:
                    raise MonitorError("Aviso pós-login não reconhecido.")
                page = self._submit(
                    page,
                    button.find_parent("form"),
                    {str(button["name"]): str(button.get("value", ""))},
                )
            elif "vinculos.jsf" in page.url or re.search(
                r"Vínculos Encontrados|Selecione o vínculo", soup.get_text(), re.I
            ):
                if not self.settings.registration:
                    raise MonitorError("Há múltiplos vínculos. Configure SIGAA_REGISTRATION.")
                rows = [
                    row
                    for row in soup.select("tr")
                    if any(text(cell) == self.settings.registration for cell in row.select("td"))
                ]
                links = rows[0].select("a[onclick], a[href]") if len(rows) == 1 else []
                if len(links) != 1:
                    raise MonitorError("Matrícula não identificada na seleção de vínculos.")
                page = self._click(page, links[0])
            else:
                return page
            self._check(page)
        raise MonitorError("Não foi possível concluir as etapas de acesso ao portal.")

    def _courses(self, page: HtmlPage) -> tuple[HtmlPage, list[Course]]:
        for path in (None, "/portais/discente/turmas.jsf", "/portais/discente/discente.jsf"):
            if path:
                page = self._get(path)
                self._check(page)
            try:
                courses = parse_courses(page.html, self.settings.semester)
            except MonitorError:
                continue
            first = page.soup.select("a[onclick], a[href]")[courses[0].anchor_index]
            classroom = self._click(page, first)
            complete = parse_classroom_courses(classroom.html, courses[0].semester)
            if not complete or len(complete) < len(courses):
                raise MonitorError("Lista completa de turmas não reconhecida por HTTP.")
            return classroom, complete
        raise MonitorError("Nenhuma lista de turmas reconhecida no portal.")

    def diagnose(self) -> str:
        try:
            self._login()
            self._progress("verificando Minhas Notas na versão móvel")
            page = self._get("/mobile/touch/menu.jsf")
            self._check(page)
            links = [
                a for a in page.soup.select("a[id]") if str(a["id"]).endswith(":lnkMinhasNotas")
            ]
            if len(links) != 1:
                return "Atalho mobile 'Minhas Notas' não encontrado neste perfil."
            page = self._click(page, links[0])
            if os.environ.get(
                "MONITOR_DEBUG_LAYOUT", ""
            ).lower() == "true" and not page.html.startswith("%PDF"):
                directory = Path("diagnostics")
                directory.mkdir(exist_ok=True)
                (directory / "report-layout-mobile.html").write_text(sanitized_layout(page.html))
            content = normalized(page.soup.get_text(" ", strip=True))
            if any(
                phrase in content
                for phrase in (
                    "usuario nao autorizado",
                    "acesso negado",
                    "nao possui permissao",
                    "nao tem permissao",
                )
            ):
                return "Atalho mobile 'Minhas Notas' encontrado, mas acesso recusado neste vínculo."
            if "o endereco digitado nao e valido" in content:
                return "Atalho mobile 'Minhas Notas' encontrado, mas navegação recusada pelo SIGAA."
            if page.html.startswith("%PDF"):
                return (
                    "Atalho mobile 'Minhas Notas' devolveu PDF; "
                    "avaliações parciais não verificadas."
                )
            if "comportamento inesperado" in content:
                return "Atalho mobile 'Minhas Notas' devolveu erro interno do SIGAA."
            try:
                collected = parse_consolidated_grades(page.html, self.settings.semester)
            except MonitorError:
                pass
            else:
                return (
                    "Relatório consolidado nativo reconhecido: "
                    f"{len(collected)} matéria(s) no período {collected[0][0].semester}."
                )
            return (
                "Atalho mobile 'Minhas Notas' respondeu; "
                f"{len(page.soup.select('table'))} tabela(s) HTML. "
                "Conteúdo ainda precisa ser comparado às avaliações de cada turma."
            )
        except requests.RequestException:
            raise MonitorError(
                "Falha de conexão ao verificar Minhas Notas no SIGAA mobile."
            ) from None
        finally:
            self.session.close()

    def _collect_consolidated(self, page: HtmlPage) -> list[tuple[Course, list[Grade]]]:
        self._progress("abrindo relatório consolidado pelo menu móvel")
        if not page.soup.select_one('a[id$=":lnkMinhasNotas"]'):
            page = self._get("/mobile/touch/menu.jsf")
        self._check(page)
        links = [a for a in page.soup.select("a[id]") if str(a["id"]).endswith(":lnkMinhasNotas")]
        if len(links) != 1:
            raise MonitorError("Atalho Minhas Notas não encontrado no menu móvel.")
        page = self._click(page, links[0])
        result = parse_consolidated_grades(page.html, self.settings.semester)
        for course, grades in result:
            count = sum(g.value is not None for g in grades)
            self._progress(f"{course.code}: relatório consolidado; {count} campo(s) preenchido(s)")
        self.last_source = "consolidated"
        return result

    def _finish(self, result, started):
        self._progress(
            f"coleta completa em {time.monotonic() - started:.1f}s; "
            f"{self.requests_count} requisições HTTP (incluindo redirects)"
        )
        return result

    def collect(self) -> list[tuple[Course, list[Grade]]]:
        started = time.monotonic()
        try:
            page = self._login()
            if self.settings.grade_source != "classrooms":
                try:
                    result = self._collect_consolidated(page)
                except MonitorError:
                    if self.settings.grade_source != "auto":
                        raise
                    self._progress("relatório consolidado indisponível; consultando por matéria")
                    page = self._get("/portais/discente/discente.jsf")
                    self._check(page)
                else:
                    return self._finish(result, started)
            page, courses = self._courses(page)
            self._progress(
                f"{len(courses)} turma(s) encontrada(s) no período {courses[0].semester}"
            )
            result = []
            for index, course in enumerate(courses, 1):
                self._progress(f"consultando {course.code} ({index}/{len(courses)})")
                # A resposta "sem notas" já contém o seletor com ViewState atualizado.
                # Só recarrega a sala quando o relatório anterior não oferece esse formulário.
                if not page.soup.select_one("form#formTurma"):
                    page = self._get("/ava/index.jsf")
                    self._check(page)
                fresh = parse_classroom_courses(page.html, course.semester)
                current = next((item for item in fresh if item.key == course.key), None)
                if current is None:
                    raise MonitorError("Uma turma desapareceu durante a coleta HTTP.")
                anchor = page.soup.select("a[onclick], a[href]")[current.anchor_index]
                page = self._click(page, anchor)
                current = resolve_classroom_course(page.html, current)
                links = [a for a in page.soup.select("a") if text(a) == "Ver Notas"]
                if len(links) != 1:
                    raise MonitorError("Menu Ver Notas não identificado na turma atual.")
                page = self._click(page, links[0])
                grades = parse_grades(page.html, current, self.settings.registration)
                published = sum(grade.value is not None for grade in grades)
                status = (
                    "SIGAA informou que ainda não foram lançadas notas"
                    if has_no_grades_notice(page.html, current)
                    else f"relatório lido; {published} campo(s) preenchido(s) de {len(grades)}"
                )
                self._progress(f"{current.code}: {status}")
                result.append((current, grades))
            self.last_source = "classrooms"
            return self._finish(result, started)
        except requests.RequestException as error:
            raise MonitorError(
                f"Falha de conexão HTTP com o SIGAA na etapa '{self.stage}' "
                f"({type(error).__name__})."
            ) from None
        except (UnicodeError, LookupError):
            raise MonitorError("Codificação de formulário não reconhecida no SIGAA.") from None
        finally:
            self.session.close()
