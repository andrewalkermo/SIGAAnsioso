import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup, Tag

from .errors import MonitorError


def text(node: Tag) -> str:
    return " ".join(node.stripped_strings)


def normalized(value: str) -> str:
    return " ".join(
        "".join(c for c in unicodedata.normalize("NFKD", value) if not unicodedata.combining(c))
        .lower()
        .split()
    )


@dataclass(frozen=True)
class Course:
    id: str
    code: str
    name: str
    semester: str
    anchor_index: int = 0

    @property
    def key(self) -> str:
        return f"{self.semester}:{self.id}"


@dataclass(frozen=True)
class Grade:
    id: str
    label: str
    value: str | None


def _course_id(action: str) -> re.Match | None:
    for field in ("idTurma", "id"):
        match = re.search(rf"[\"']?{field}[\"']?\s*[:=]\s*[\"']?(\d+)", action)
        if match:
            return match
        match = re.search(
            rf"(?:getElementById\(['\"](?:[^'\"]*:)?{field}['\"]\)|"
            rf"\[['\"]{field}['\"]\]|\b{field})\s*\.value\s*=\s*['\"]?(\d+)",
            action,
        )
        if match:
            return match
    return re.search(
        r"\b(?:trocarTurma|selecionarTurma|acessarTurma)\s*\(\s*['\"]?(\d+)['\"]?\s*\)",
        action,
        re.I,
    )


def course_action_shape(action: str) -> str:
    """Mostra apenas a forma do manipulador para diagnosticar identificadores desconhecidos."""

    def mask(match: re.Match) -> str:
        value = match[2]
        is_key = action[match.end() :].lstrip().startswith(":")
        if value in {"idTurma", "id", "formTurma"} or (
            is_key and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_:.$-]{0,80}", value)
        ):
            safe = value
        else:
            safe = "<number>" if value.isdigit() else "<text>"
        return match[1] + safe + match[1]

    masked = re.sub(r"(['\"])((?:\\.|(?!\1).)*)\1", mask, action, flags=re.S)
    return re.sub(r"\d+", "N", masked)[:500]


def _period(value: str) -> str:
    match = re.search(r"\b(\d{4})\s*[.]\s*(\d+)\b", value)
    return f"{match[1]}.{match[2]}" if match else ""


def _course_name(anchor: Tag) -> re.Match | None:
    row = anchor.find_parent("tr")
    candidates = [text(anchor), str(anchor.get("title", ""))]
    if row:
        candidates.extend(text(cell) for cell in row.find_all("td", recursive=False))
        candidates.append(text(row))
    for candidate in candidates:
        match = re.search(r"\b([A-Za-z]+[\w.-]*\d[\w.-]*)\s*[-–:]\s*(.+)", candidate)
        if match:
            return match
    return None


def parse_classroom_courses(html: str, semester: str = "") -> list[Course]:
    """O seletor da sala virtual pode incluir matrículas ausentes do resumo do portal."""
    soup = BeautifulSoup(html, "html.parser")
    switcher = soup.select_one("form#formTurma")
    if switcher is None:
        return []
    links = switcher.select("a.linkTurma")
    if not links:
        raise MonitorError("Seletor Trocar de Turma presente, mas sem matrículas reconhecidas.")
    anchors = {id(a): i for i, a in enumerate(soup.select("a[onclick], a[href]"))}
    courses: dict[str, Course] = {}
    for link in links:
        name = text(link)
        period_match = re.search(r"\((\d{4}\s*\.\s*\d+)\)\s*$", name)
        code_match = re.match(r"([A-Za-z]+[\w.-]*\d[\w.-]*)\s*[-–]\s*(.+)", name)
        action = str(link.get("onclick", "")) + " " + str(link.get("href", ""))
        opaque_identifier = re.search(r"['\"]frontEndIdTurma['\"]\s*:\s*['\"][^'\"]+['\"]", action)
        identifier = None if opaque_identifier else _course_id(action)
        if not identifier and not opaque_identifier:
            raise MonitorError(
                "Identificador da turma não reconhecido no seletor; ação: "
                + course_action_shape(action)
            )
        if not period_match or not code_match or id(link) not in anchors:
            raise MonitorError(
                "Lista de troca de turmas incompleta; uma matrícula não foi reconhecida."
            )
        period = _period(period_match[1])
        title = re.sub(r"\s*(?:\(\d+\s*h\))?\s*\(\d{4}\s*\.\s*\d+\)\s*$", "", code_match[2])
        # O identificador do front end é opaco; não o usa como identidade persistente.
        stable_id = identifier[1] if identifier else f"code:{code_match[1].upper()}"
        course = Course(stable_id, code_match[1], title, period, anchors[id(link)])
        previous = courses.get(course.key)
        if previous is not None and (previous.code != course.code or not identifier):
            raise MonitorError("IDs conflitantes na lista de troca de turmas; coleta interrompida.")
        courses[course.key] = course
    selected = semester or max(
        (c.semester for c in courses.values()), key=lambda p: tuple(map(int, p.split(".")))
    )
    result = [c for c in courses.values() if c.semester == selected]
    if not result:
        raise MonitorError("Sem turmas no semestre configurado na lista de troca de turmas.")
    return result


def parse_courses(html: str, semester: str = "") -> list[Course]:
    soup = BeautifulSoup(html, "html.parser")
    anchors = {id(a): i for i, a in enumerate(soup.select("a[onclick], a[href]"))}
    courses: dict[str, Course] = {}
    for table in soup.select("table.listagem"):
        period = ""
        headers = [normalized(text(c)) for c in table.select("thead tr th, thead tr td")]
        title_index = next(
            (
                i
                for i, h in enumerate(headers)
                if h in {"disciplina", "componente curricular", "componente"}
            ),
            0,
        )
        for row in table.select("tbody > tr"):
            period_cell = row.select_one(".periodo")
            if period_cell is not None:
                period = _period(text(period_cell))
                continue
            for anchor in row.select("a[onclick], a[href]"):
                action = str(anchor.get("onclick", "")) + " " + str(anchor.get("href", ""))
                match = _course_id(action)
                if not match:
                    continue
                cells = row.find_all(["td", "th"], recursive=False)
                if not period or len(cells) <= title_index:
                    raise MonitorError("Lista de turmas sem período ou disciplina reconhecível.")
                full_name = text(cells[title_index])
                code_match = re.match(r"([A-Za-z]+[\w.-]*\d[\w.-]*)\s*[-–]\s*(.+)", full_name)
                if not code_match:
                    raise MonitorError("Código da disciplina não reconhecido na lista de turmas.")
                course = Course(match[1], code_match[1], code_match[2], period, anchors[id(anchor)])
                courses[course.key] = course
    if not courses:
        portal = soup.select_one("#turmas-portal")
        period_node = soup.select_one("#info-usuario .periodo-atual")
        portal_period = _period(text(period_node)) if period_node else ""
        if portal is not None and portal_period:
            for anchor in portal.select("a[onclick], a[href]"):
                action = str(anchor.get("onclick", "")) + " " + str(anchor.get("href", ""))
                match = _course_id(action)
                if not match:
                    continue
                code_match = _course_name(anchor)
                name = text(anchor)
                if not code_match and (not name or normalized(name) in {"entrar", "acessar"}):
                    continue
                course = Course(
                    match[1],
                    code_match[1] if code_match else "",
                    code_match[2] if code_match else name,
                    portal_period,
                    anchors[id(anchor)],
                )
                courses[course.key] = course
    if not courses:
        raise MonitorError(
            "Nenhuma turma reconhecida; verifique vínculo, sessão e layout do SIGAA."
        )
    selected = semester or max(
        (c.semester for c in courses.values()), key=lambda p: tuple(map(int, p.split(".")))
    )
    result = [c for c in courses.values() if c.semester == selected]
    if not result:
        raise MonitorError("Sem turmas no semestre configurado. Confira SIGAA_SEMESTER.")
    return result


def resolve_classroom_course(html: str, course: Course) -> Course:
    soup = BeautifulSoup(html, "html.parser")
    code_node = soup.select_one("#linkCodigoTurma")
    match = (
        re.match(r"([A-Za-z]+[\w.-]*\d[\w.-]*)\s*(?:[-–:]|$)", text(code_node))
        if code_node
        else None
    )
    if not match:
        raise MonitorError("Código da disciplina não identificado no cabeçalho da turma virtual.")
    if course.code and match[1].upper() != course.code.upper():
        raise MonitorError("A turma virtual aberta não corresponde à disciplina solicitada.")
    return Course(course.id, match[1], course.name, course.semester, course.anchor_index)


def has_no_grades_notice(html: str, course: Course) -> bool:
    soup = BeautifulSoup(html, "html.parser")
    notices = {normalized(text(node)).rstrip(".! ") for node in soup.select("ul.warning li")}
    if "ainda nao foram lancadas notas" not in notices:
        return False
    try:
        resolve_classroom_course(html, course)
    except MonitorError:
        return False
    return True


def page_structure(html: str) -> dict[str, int | bool]:
    """Somente contagens e marcadores conhecidos; nunca retorna texto ou valores do aluno."""
    soup = BeautifulSoup(html, "html.parser")
    body = normalized(soup.get_text(" ", strip=True))
    portal = soup.select_one("#turmas-portal")
    period_node = soup.select_one("#info-usuario .periodo-atual")
    portal_links = portal.select("a[onclick], a[href]") if portal else []
    return {
        "tables": len(soup.select("table")),
        "listagem": len(soup.select("table.listagem")),
        "portal_courses": bool(soup.select_one("#turmas-portal")),
        "current_period": bool(soup.select_one("#info-usuario .periodo-atual")),
        "course_id_links": sum(
            "idTurma" in str(a.get("onclick", "")) for a in soup.select("a[onclick]")
        ),
        "jsf_links": len(soup.select("a[onclick]")),
        "denied": any(
            message in body
            for message in ("acesso negado", "nao possui permissao", "nao tem permissao")
        ),
        "login_form": bool(soup.select_one('input[type="password"]')),
        "period_recognized": bool(period_node and _period(text(period_node))),
        "portal_links": len(portal_links),
        "portal_ids": sum(bool(_course_id(str(a.get("onclick", "")))) for a in portal_links),
        "portal_names": sum(bool(_course_name(a)) for a in portal_links),
    }


def report_structure(html: str) -> dict:
    """Inspeciona cabeçalhos e avisos de ausência; não inclui linhas com notas ou alunos."""
    soup = BeautifulSoup(html, "html.parser")
    messages = []
    for node in soup.select("li, p, .info, .warning, .mensagem, .mensagens"):
        value = text(node)
        folded = normalized(value)
        if len(value) <= 300 and any(
            w in folded for w in ("nenhum", "nenhuma", "nao ha", "nao exist", "nao foram lancadas")
        ):
            if any(w in folded for w in ("nota", "avaliac")):
                messages.append(value)
    return {
        "report_root": bool(soup.select_one("#relatorio")),
        "grade_tables": len(soup.select("table.tabelaRelatorio")),
        "tables": [
            {
                "classes": table.get("class", []),
                "headers": [text(cell)[:100] for cell in table.select("thead th, thead td")][:30],
                "body_rows": len(table.select("tbody > tr")),
            }
            for table in soup.select("table")
        ][:30],
        "empty_notices": list(dict.fromkeys(messages))[:5],
    }


def sanitized_layout(html: str) -> str:
    """Captura opcional de suporte: remove formulários sensíveis, scripts e tokens de URL."""
    soup = BeautifulSoup(html, "html.parser")
    for node in soup.select("script, style, input, textarea, meta"):
        node.decompose()
    for node in soup.find_all(True):
        for key in list(node.attrs):
            if key.lower().startswith("on"):
                del node.attrs[key]
        for key in ("href", "src", "action"):
            if key not in node.attrs:
                continue
            value = urlsplit(str(node[key]))
            if value.scheme.lower() in {"javascript", "data"}:
                del node.attrs[key]
                continue
            node[key] = urlunsplit(
                (value.scheme, value.netloc, value.path.split(";jsessionid", 1)[0], "", "")
            )
    return str(soup)


def _grid(rows: list[Tag]) -> list[list[Tag | None]]:
    """Expande rowspan/colspan para alinhar cabeçalhos de unidades e avaliações."""
    occupied: dict[tuple[int, int], Tag] = {}
    for r, row in enumerate(rows):
        col = 0
        for cell in row.find_all(["th", "td"], recursive=False):
            while (r, col) in occupied:
                col += 1
            try:
                rowspan = int(str(cell.get("rowspan", 1)))
                colspan = int(str(cell.get("colspan", 1)))
            except ValueError:
                raise MonitorError("Cabeçalho de notas inválido.") from None
            if not 1 <= rowspan <= 50 or not 1 <= colspan <= 100:
                raise MonitorError("Dimensões inesperadas na tabela de notas.")
            for y in range(r, r + rowspan):
                for x in range(col, col + colspan):
                    occupied[y, x] = cell
            col += colspan
    width = max((c for _, c in occupied), default=-1) + 1
    return [[occupied.get((r, c)) for c in range(width)] for r in range(len(rows))]


def _grade_value(value: str) -> str | None:
    if normalized(value) in {
        "",
        "-",
        "--",
        "---",
        "–",
        "—",
        "nao informada",
        "nao informado",
        "nao lancada",
        "nao lancado",
    }:
        return None
    try:
        number = Decimal(value.replace(",", "."))
    except InvalidOperation:
        raise MonitorError("Valor de nota desconhecido; estado anterior preservado.") from None
    if not number.is_finite() or number < 0 or number > 100:
        raise MonitorError("Nota fora do formato esperado; estado anterior preservado.")
    return format(number.normalize(), "f")


def parse_grades(html: str, course: Course, registration: str = "") -> list[Grade]:
    if has_no_grades_notice(html, course):
        return []
    soup = BeautifulSoup(html, "html.parser")
    report = soup.select_one("#relatorio")
    headings = report.select("h3") if report else []
    if not any(
        re.search(rf"(?<!\w){re.escape(course.code)}(?!\w)", text(h), re.I) for h in headings
    ):
        raise MonitorError("Relatório de notas não corresponde à disciplina solicitada.")
    tables = soup.select("table.tabelaRelatorio")
    if len(tables) != 1:
        raise MonitorError("Tabela de notas não encontrada ou ambígua.")
    table = tables[0]
    header = _grid(table.select("thead > tr"))
    rows = [row for row in table.select("tbody > tr") if row.find("td", recursive=False)]
    if registration:
        rows = [row for row in rows if any(text(c) == registration for c in row.find_all("td"))]
    if not header or len(rows) != 1:
        raise MonitorError("Relatório sem uma linha única para o discente; verifique a matrícula.")
    cells = _grid(rows)[0]
    if len(cells) != len(header[0]):
        raise MonitorError("Colunas de notas desalinhadas; estado anterior preservado.")
    situation = ""
    for index, cell in enumerate(header[0]):
        if cell and normalized(text(cell)) in {"sit.", "sit", "situacao"}:
            situation = normalized(text(cells[index]))
    final_result = bool(
        re.fullmatch(r"apr[nf]?|rep[nf]?", situation)
        or situation.startswith(("aprovad", "reprovad"))
    )
    ignored = {
        "",
        "matricula",
        "nome",
        "sit.",
        "sit",
        "situacao",
        "faltas",
        "total de faltas",
        "frequencia",
        "% frequencia",
    }
    grades = []
    for col, value_cell in enumerate(cells):
        labels: list[str] = []
        leaf = None
        for level in header:
            cell = level[col]
            if cell is not None:
                leaf = cell
                label = text(cell)
                if label and (not labels or labels[-1] != label):
                    labels.append(label)
        if not labels or normalized(labels[0]) in ignored:
            continue
        # Na UFBA a sala pode repetir a média parcial em Resultado, mesmo com Sit. "--".
        # O consolidado deixa o resultado final vazio nesse caso. Não mistura os dois valores.
        if normalized(labels[0]) == "resultado" and not final_result:
            continue
        if value_cell is None or leaf is None:
            raise MonitorError("Célula de nota ausente.")
        assessment_id = str(leaf.get("id", ""))
        match = re.fullmatch(r"(?:nota|aval)_(\d+)", assessment_id)
        label = " / ".join(labels)
        if match:
            name = soup.find("input", id=f"denAval_{match[1]}")
            if name and name.get("value"):
                label = f"{labels[0]} / {name['value']}"
            key = f"assessment:{match[1]}"
        else:
            key = f"column:{normalized(' / '.join(labels))}"
        grades.append(Grade(key, label, _grade_value(text(value_cell))))
    if not grades or len({g.id for g in grades}) != len(grades):
        raise MonitorError("Avaliações ausentes ou duplicadas; revise o layout da tabela.")
    return grades


def canonical_grade_label(label: str) -> str:
    value = normalized(label)
    unit = re.fullmatch(r"unid(?:ade)?\.?\s*(\d+)(?:\s*/\s*(?:nota|media))?", value)
    if unit:
        return f"unid. {int(unit[1])}"
    return "reposicao" if value == "recuperacao" else value


def parse_consolidated_grades(html: str, semester: str = "") -> list[tuple[Course, list[Grade]]]:
    """Relatório nativo aberto por Minhas Notas no menu móvel da UFBA."""
    soup = BeautifulSoup(html, "html.parser")
    report = soup.select_one("#relatorio")
    if report is None or not any(
        normalized(text(h)).startswith("relatorio de notas do aluno")
        for h in report.select("h1,h2,h3")
    ):
        raise MonitorError("Relatório consolidado de notas não reconhecido.")
    tables = {}
    for table in report.select("table.tabelaRelatorio"):
        caption = table.find("caption", recursive=False)
        period = _period(text(caption)) if caption else ""
        if not period or period in tables:
            raise MonitorError("Período ausente ou duplicado no relatório consolidado.")
        tables[period] = table
    if not tables:
        raise MonitorError("Relatório consolidado sem tabelas de notas.")
    selected = semester or max(tables, key=lambda p: tuple(map(int, p.split("."))))
    if selected not in tables:
        raise MonitorError("Sem notas do semestre configurado no relatório consolidado.")
    table = tables[selected]
    header = _grid(table.select("thead > tr"))
    if len(header) != 1 or any(cell is None for cell in header[0]):
        raise MonitorError("Cabeçalho consolidado desconhecido; use a consulta por matéria.")
    labels = [text(cell) for cell in header[0]]
    columns = [normalized(label) for label in labels]
    if columns[:2] != ["codigo", "disciplina"]:
        raise MonitorError("Identificação das disciplinas ausente no relatório consolidado.")
    grade_columns = []
    ignored = {"faltas", "situacao", "sit.", "sit", "total de faltas"}
    for index, label in enumerate(labels[2:], 2):
        key = canonical_grade_label(label)
        if key in ignored:
            continue
        if not (
            re.fullmatch(r"unid\. \d+", key)
            or key
            in {
                "reposicao",
                "resultado",
                "media final",
                "nota final",
                "media",
            }
        ):
            raise MonitorError("Coluna desconhecida no relatório consolidado.")
        grade_columns.append((index, key, label))
    if not grade_columns or len({key for _, key, _ in grade_columns}) != len(grade_columns):
        raise MonitorError("Colunas de notas ausentes ou duplicadas no relatório consolidado.")
    result, codes = [], set()
    for row in table.select("tbody > tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) != len(labels):
            raise MonitorError("Linha de disciplina desalinhada no relatório consolidado.")
        code, name = text(cells[0]), text(cells[1])
        if not re.fullmatch(r"[A-Za-z]+[\w.-]*\d[\w.-]*", code) or not name or code in codes:
            raise MonitorError("Disciplina inválida ou duplicada no relatório consolidado.")
        codes.add(code)
        course = Course(f"code:{code}", code, name, selected)
        grades = [
            Grade(f"column:{key}", label, _grade_value(text(cells[index])))
            for index, key, label in grade_columns
        ]
        result.append((course, grades))
    if not result:
        raise MonitorError("Sem disciplinas no relatório consolidado.")
    return result
