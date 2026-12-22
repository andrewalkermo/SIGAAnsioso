import json
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .config import Settings
from .errors import MonitorError
from .parsing import (
    Course,
    Grade,
    has_no_grades_notice,
    page_structure,
    parse_classroom_courses,
    parse_courses,
    parse_grades,
    report_structure,
    resolve_classroom_course,
    sanitized_layout,
)


class SigaaCrawler:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.stage = "inicialização do navegador"
        self.course_list_path = "/portais/discente/turmas.jsf"
        self.download_count = 0
        self.document_types: set[str] = set()

    def _observe_page(self, page: Page) -> None:
        page.on("download", lambda _: setattr(self, "download_count", self.download_count + 1))

    def _observe_response(self, response) -> None:
        if response.request.resource_type == "document":
            mime = response.headers.get("content-type", "").split(";", 1)[0]
            if mime in {"text/html", "application/pdf", "application/octet-stream"}:
                self.document_types.add(mime)

    def _progress(self, stage: str) -> None:
        self.stage = stage
        print(f"SIGAA: {stage}.", flush=True)

    def collect(self) -> list[tuple[Course, list[Grade]]]:
        if self.settings.transport == "http":
            from .http_crawler import HttpSigaaCrawler

            crawler = HttpSigaaCrawler(self.settings)
            collected = crawler.collect()
            self.last_source = crawler.last_source
            return collected
        with self._session() as page:
            self._login(page)
            return self._collect(page)

    def diagnose(self) -> str:
        if self.settings.transport == "http":
            from .http_crawler import HttpSigaaCrawler

            return HttpSigaaCrawler(self.settings).diagnose()
        with self._session() as page:
            self._login(page)
            self._goto(page, "/portais/discente/discente.jsf")
            self._check_session(page)
            return self._check_general_access(page)

    def _check_general_access(self, page: Page) -> str:
        link = page.get_by_text(re.compile(r"^\s*Consultar Minhas Notas\s*$", re.I))
        if not link.count():
            return "Menu 'Consultar Minhas Notas' não encontrado neste perfil."
        if not link.first.is_visible():
            page.get_by_text("Ensino", exact=True).first.hover()
        link.first.click()
        deadline = time.monotonic() + self.settings.timeout_seconds
        while time.monotonic() < deadline:
            for candidate in reversed(page.context.pages):
                self._check_session(candidate)
                denied = candidate.get_by_text(
                    re.compile(
                        r"acesso negado|n[aã]o possui permiss[aã]o|n[aã]o tem permiss[aã]o",
                        re.I,
                    )
                )
                if denied.count():
                    return "Consulta geral recusada pelo SIGAA para este perfil."
                report = candidate.get_by_text(re.compile(r"relat[oó]rio de notas", re.I))
                if report.count() and candidate.locator("table").count():
                    return (
                        "Relatório geral de notas acessível neste perfil. "
                        "Isso não garante que contenha todas as avaliações parciais das turmas."
                    )
            page.wait_for_timeout(100)
        return "Consulta geral inconclusiva: menu encontrado, mas relatório não reconhecido."

    @contextmanager
    def _session(self) -> Iterator[Page]:
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=self.settings.headless)
                try:
                    context = browser.new_context(locale="pt-BR")
                    context.on("page", self._observe_page)
                    context.on("response", self._observe_response)
                    page = context.new_page()
                    page.set_default_timeout(self.settings.timeout_seconds * 1000)
                    yield page
                finally:
                    browser.close()
        except PlaywrightError as error:
            # Erros do navegador podem conter URLs de sessão e valores de formulários.
            network_error = re.search(r"\bnet::ERR_[A-Z0-9_]+", str(error))
            category = network_error[0] if network_error else type(error).__name__
            raise MonitorError(
                f"Falha na navegação do SIGAA na etapa '{self.stage}' ({category}). "
                "Use SIGAA_HEADLESS=false localmente para observar a navegação."
            ) from None

    def _goto(self, page: Page, path: str) -> None:
        self._progress(f"abrindo {path}")
        try:
            response = page.goto(self.settings.base_url + path, wait_until="domcontentloaded")
        except PlaywrightTimeout:
            # Apenas GET é repetido. Nunca repete automaticamente o formulário com a senha.
            self._progress(f"nova tentativa de abertura de {path}")
            time.sleep(self.settings.request_delay_seconds)
            response = page.goto(self.settings.base_url + path, wait_until="domcontentloaded")
        if response is None or response.status >= 400:
            raise MonitorError("SIGAA indisponível ou sem permissão para consultar a página.")
        if urlsplit(page.url).netloc != urlsplit(self.settings.base_url).netloc:
            raise MonitorError("SIGAA redirecionou para outro portal; login externo não suportado.")

    @staticmethod
    def _check_session(page: Page) -> None:
        if page.locator('input[type="password"]').count():
            raise MonitorError(
                "Login recusado ou sessão expirada. Confira as credenciais do SIGAA."
            )

    def _select_registration(self, page: Page) -> None:
        """Nunca escolhe automaticamente um vínculo acadêmico ambíguo."""
        if not page.get_by_text(re.compile("Vínculos Encontrados", re.I)).count():
            return
        if not self.settings.registration:
            raise MonitorError(
                "Há múltiplos vínculos. Configure SIGAA_REGISTRATION com a matrícula."
            )
        rows = page.locator("tr").filter(
            has=page.get_by_text(self.settings.registration, exact=True)
        )
        if rows.count() != 1:
            raise MonitorError("Matrícula não identificada na seleção de vínculos.")
        links = rows.locator("a[onclick], a[href]")
        if links.count() != 1:
            raise MonitorError("Seleção de vínculo não reconhecida. Revise o layout de vínculos.")
        links.click()
        page.wait_for_load_state("domcontentloaded")

    def _login(self, page: Page) -> None:
        self._goto(page, "/verTelaLogin.do")
        self._progress("preenchendo formulário de login")
        page.locator('input[name="user.login"]').fill(self.settings.username)
        page.locator('input[name="user.senha"]').fill(self.settings.password)
        self._progress("enviando formulário de login")
        page.locator('form[name="loginForm"] input[type="submit"]').click()
        page.wait_for_load_state("domcontentloaded")
        self._check_session(page)
        self._select_registration(page)
        self._goto(page, "/portais/discente/turmas.jsf")
        self._check_session(page)
        self._select_registration(page)

    def _collect(self, page: Page) -> list[tuple[Course, list[Grade]]]:
        try:
            courses = parse_courses(page.content(), self.settings.semester)
        except MonitorError:
            print(
                "SIGAA: estrutura da lista: " + json.dumps(page_structure(page.content())),
                flush=True,
            )
            self._progress("consultando as turmas no Portal Discente")
            self.course_list_path = "/portais/discente/discente.jsf"
            self._goto(page, self.course_list_path)
            self._check_session(page)
            try:
                courses = parse_courses(page.content(), self.settings.semester)
            except MonitorError:
                print(
                    "SIGAA: estrutura do portal: " + json.dumps(page_structure(page.content())),
                    flush=True,
                )
                raise
        self._progress("conferindo a lista completa no seletor Trocar de Turma")
        page.locator("a[onclick], a[href]").nth(courses[0].anchor_index).click()
        page.wait_for_load_state("domcontentloaded")
        self._check_session(page)
        classroom_courses = parse_classroom_courses(page.content(), courses[0].semester)
        if classroom_courses:
            if len(classroom_courses) < len(courses):
                raise MonitorError(
                    "O seletor de turmas não contém todas as turmas já identificadas."
                )
            courses = classroom_courses
            self.course_list_path = "/ava/index.jsf"
        self._progress(f"{len(courses)} turma(s) encontrada(s) no período {courses[0].semester}")
        result = []
        for index, course in enumerate(courses, 1):
            time.sleep(self.settings.request_delay_seconds)
            # Atualiza tokens JSF e índices a cada disciplina; não reutiliza formulários antigos.
            self._goto(page, self.course_list_path)
            self._check_session(page)
            if self.course_list_path == "/ava/index.jsf":
                fresh_courses = parse_classroom_courses(page.content(), course.semester)
            else:
                fresh_courses = parse_courses(page.content(), course.semester)
            current = next((c for c in fresh_courses if c.key == course.key), None)
            if current is None:
                raise MonitorError("Uma turma desapareceu durante a coleta; tente novamente.")
            self._progress(f"abrindo turma {index} de {len(courses)}")
            target = page.locator("a[onclick], a[href]").nth(current.anchor_index)
            if self.course_list_path == "/ava/index.jsf" and not target.is_visible():
                page.get_by_role("button", name="Trocar de Turma", exact=True).click()
                # PrimeFaces pode mover o diálogo no DOM ao abri-lo; renova o índice.
                opened_courses = parse_classroom_courses(page.content(), course.semester)
                current = next((c for c in opened_courses if c.key == course.key), None)
                if current is None:
                    raise MonitorError("Uma turma desapareceu ao abrir o seletor de disciplinas.")
                target = page.locator("a[onclick], a[href]").nth(current.anchor_index)
            target.click()
            page.wait_for_load_state("domcontentloaded")
            self._check_session(page)
            if not current.code:
                current = resolve_classroom_course(page.content(), current)
            grades_link = page.get_by_text(re.compile(r"^\s*Ver Notas\s*$", re.I))
            self._progress("abrindo menu Ver Notas")
            if grades_link.count() and not grades_link.first.is_visible():
                page.get_by_text("Alunos", exact=True).first.click()
            grades_link.first.click()
            self._progress("aguardando relatório de notas")
            report_page = self._wait_report(page, current)
            try:
                grades = parse_grades(report_page.content(), current, self.settings.registration)
            except MonitorError:
                print(
                    "SIGAA: estrutura das notas: "
                    + json.dumps(report_structure(report_page.content()), ensure_ascii=False),
                    flush=True,
                )
                raise
            result.append((current, grades))
            if report_page != page:
                report_page.close()
        return result

    def _wait_report(self, page: Page, course: Course) -> Page:
        deadline = time.monotonic() + self.settings.timeout_seconds
        while time.monotonic() < deadline:
            # Algumas instalações abrem o relatório em outra aba; outras usam a mesma.
            for candidate in reversed(page.context.pages):
                if candidate.is_closed():
                    continue
                self._check_session(candidate)
                if candidate.locator("table.tabelaRelatorio").count():
                    return candidate
                if has_no_grades_notice(candidate.content(), course):
                    self._progress("turma sem notas lançadas; continuando a coleta")
                    return candidate
            page.wait_for_timeout(100)
        for candidate in page.context.pages:
            for frame in candidate.frames:
                if os.environ.get("MONITOR_DEBUG_LAYOUT", "").lower() == "true":
                    directory = Path("diagnostics")
                    directory.mkdir(exist_ok=True)
                    index = len(list(directory.glob("report-layout-*.html")))
                    (directory / f"report-layout-{index}.html").write_text(
                        sanitized_layout(frame.content())
                    )
                print(
                    "SIGAA: estrutura do relatório: "
                    + json.dumps(report_structure(frame.content()), ensure_ascii=False),
                    flush=True,
                )
        print(
            f"SIGAA: downloads={self.download_count}; documentos={sorted(self.document_types)}.",
            flush=True,
        )
        raise MonitorError("O SIGAA não apresentou o relatório de notas no tempo esperado.")
