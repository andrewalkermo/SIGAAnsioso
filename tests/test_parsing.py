from pathlib import Path

import pytest

from sigaansioso.errors import MonitorError
from sigaansioso.parsing import (
    Course,
    course_action_shape,
    page_structure,
    parse_classroom_courses,
    parse_consolidated_grades,
    parse_courses,
    parse_grades,
    report_structure,
    resolve_classroom_course,
    sanitized_layout,
)

FIXTURES = Path(__file__).parent / "fixtures"
COURSE = Course("101", "MAT101", "CÁLCULO A", "2026.2")


def test_switcher_discovers_five_courses_including_those_missing_from_portal():
    courses = parse_classroom_courses((FIXTURES / "classroom_courses.html").read_text())
    assert [c.id for c in courses] == ["101", "102", "103", "104", "105"]
    assert courses[2].code == "EST103" and courses[2].name == "ESTATÍSTICA"
    assert courses[3].name == "INGLÊS"
    assert courses[0].anchor_index == 1


def test_switcher_does_not_silently_skip_a_course_with_unknown_id():
    html = (
        (FIXTURES / "classroom_courses.html")
        .read_text()
        .replace("'idTurma':'103'", "'other':'103'")
    )
    with pytest.raises(MonitorError, match="Identificador da turma não reconhecido"):
        parse_classroom_courses(html)


@pytest.mark.parametrize(
    "action",
    [
        "document.getElementById('idTurma').value='103'",
        "document.forms['formTurma']['idTurma'].value=103",
        "trocarTurma('103')",
        "acessarTurma(103)",
    ],
)
def test_switcher_understands_explicit_classroom_form_assignments(action):
    html = (
        (FIXTURES / "classroom_courses.html")
        .read_text()
        .replace("enterCourse('103');return false; /* {'idTurma':'103'} */", action)
    )
    assert [c.id for c in parse_classroom_courses(html)] == ["101", "102", "103", "104", "105"]


def test_unknown_course_action_diagnostic_masks_values_and_urls():
    shape = course_action_shape(
        "change('private-password', 'https://private.test/?token=secret', '1234')"
    )
    assert "private" not in shape and "secret" not in shape and "1234" not in shape
    assert "change" in shape


def test_specific_course_id_has_priority_over_other_jsf_id():
    html = (
        (FIXTURES / "classroom_courses.html")
        .read_text()
        .replace("{'idTurma':'103'}", "{'id':'101', 'idTurma':'103'}")
    )
    courses = parse_classroom_courses(html)
    assert [c.id for c in courses] == ["101", "102", "103", "104", "105"]


def test_switcher_rejects_conflicting_ids():
    html = (
        (FIXTURES / "classroom_courses.html")
        .read_text()
        .replace("'idTurma':'103'", "'idTurma':'102'")
    )
    with pytest.raises(MonitorError, match="IDs conflitantes"):
        parse_classroom_courses(html)


def test_switcher_respects_configured_semester():
    with pytest.raises(MonitorError, match="semestre configurado"):
        parse_classroom_courses((FIXTURES / "classroom_courses.html").read_text(), "2026.1")


def test_switcher_uses_stable_course_codes_for_opaque_frontend_links():
    html = (FIXTURES / "classroom_courses.html").read_text()
    for identifier in range(101, 106):
        html = html.replace(
            f"'idTurma':'{identifier}'", f"'frontEndIdTurma':'opaque-session-a-{identifier}'"
        )
    first = parse_classroom_courses(html)
    second = parse_classroom_courses(html.replace("opaque-session-a-", "opaque-id:"))
    assert [c.id for c in first] == [
        "code:MAT101",
        "code:FIS102",
        "code:EST103",
        "code:LET104",
        "code:CMP105",
    ]
    assert [c.key for c in first] == [c.key for c in second]
    assert "opaque" not in str(first)


def test_existing_but_unrecognized_switcher_does_not_allow_partial_portal_fallback():
    with pytest.raises(MonitorError, match="sem matrículas reconhecidas"):
        parse_classroom_courses('<form id="formTurma"><div>Outro layout</div></form>')


def test_courses_use_latest_academic_period_and_stable_ids():
    courses = parse_courses((FIXTURES / "courses.html").read_text())
    assert [c.id for c in courses] == ["101", "102"]
    assert courses[0].semester == "2026.2"
    assert courses[0].code == "MAT101"
    assert courses[0].name == "CÁLCULO A"
    assert courses[0].anchor_index == 2


def test_courses_can_select_old_period():
    courses = parse_courses((FIXTURES / "courses.html").read_text(), "2026.1")
    assert [c.id for c in courses] == ["10"]


def test_current_courses_can_be_read_from_student_portal():
    courses = parse_courses((FIXTURES / "portal_courses.html").read_text())
    assert [c.id for c in courses] == ["101", "102"]
    assert courses[0].semester == "2026.2"
    assert courses[0].anchor_index == 1


def test_portal_does_not_label_current_courses_as_another_semester():
    with pytest.raises(MonitorError, match="semestre configurado"):
        parse_courses((FIXTURES / "portal_courses.html").read_text(), "2026.1")


def test_portal_handles_unquoted_ids_and_course_name_outside_link():
    html = (FIXTURES / "portal_courses.html").read_text()
    html = html.replace("2026.2", "2026. 2").replace("'id':", "idTurma:")
    html = html.replace("MAT101 - CÁLCULO A</a>", "Entrar</a><span>MAT101 - CÁLCULO A</span>")
    courses = parse_courses(html)
    assert courses[0].id == "101"
    assert courses[0].code == "MAT101"
    assert courses[0].semester == "2026.2"


def test_portal_without_codes_resolves_code_inside_virtual_classroom():
    html = (FIXTURES / "portal_courses.html").read_text().replace("MAT101 - ", "")
    course = parse_courses(html)[0]
    assert course.id == "101" and course.code == "" and course.name == "CÁLCULO A"
    resolved = resolve_classroom_course('<a id="linkCodigoTurma">MAT101 -</a>', course)
    assert resolved.code == "MAT101"
    assert resolved.key == course.key


def test_classroom_code_is_required_and_must_match_known_course():
    with pytest.raises(MonitorError):
        resolve_classroom_course('<a id="linkCodigoTurma">FIS102 -</a>', COURSE)
    with pytest.raises(MonitorError):
        resolve_classroom_course("<h2>Bem-vindo</h2>", COURSE)


def test_explicit_no_grades_notice_is_a_valid_empty_course():
    html = """<p id="linkCodigoTurma">MAT101 - </p><div id="conteudo">
    <ul class="warning"><li>Ainda não foram lançadas notas.</li></ul></div>"""
    assert parse_grades(html, COURSE) == []
    with pytest.raises(MonitorError):
        parse_grades(html.replace("MAT101", "FIS102"), COURSE)


def test_structural_diagnostics_do_not_return_student_data():
    structure = page_structure(
        '<div id="turmas-portal">private-name private-grade</div>'
        '<input value="private-password"><a onclick="idTurma:123">A</a>'
    )
    assert structure["portal_courses"] is True
    assert "private-" not in str(structure)
    assert all(isinstance(value, (int, bool)) for value in structure.values())


def test_report_diagnostics_exclude_student_and_grade_rows():
    structure = report_structure((FIXTURES / "grades.html").read_text())
    assert structure["grade_tables"] == 1
    assert "Discente de teste" not in str(structure)
    assert "8,50" not in str(structure)


def test_debug_layout_removes_form_values_scripts_and_url_tokens():
    html = """<script>private-script</script><input value="private-password">
    <textarea>private-text</textarea><a onclick="private-handler()"
    href="/sigaa/report.jsf;jsessionid=private-session?token=private-token">Ver Notas</a>"""
    result = sanitized_layout(html)
    assert "private-" not in result
    assert "Ver Notas" in result and "/sigaa/report.jsf" in result


@pytest.mark.parametrize(
    "html,semester",
    [("<html>Sessão expirada</html>", ""), ((FIXTURES / "courses.html").read_text(), "2025.1")],
)
def test_invalid_or_missing_courses_fail(html, semester):
    with pytest.raises(MonitorError):
        parse_courses(html, semester)


def test_multirow_grade_headers_zero_and_blank_grades():
    grades = parse_grades((FIXTURES / "grades.html").read_text(), COURSE)
    assert [(g.id, g.value) for g in grades] == [
        ("assessment:501", "8.5"),
        ("assessment:502", None),
        ("column:unidade 1 / media", "8.5"),
        ("column:unidade 2", None),
        ("column:recuperacao", "0"),
        ("column:media final", None),
    ]
    assert grades[0].label == "Unidade 1 / Primeira prova"


def test_ufba_numeric_result_is_a_grade_and_situation_remains_ignored():
    html = (FIXTURES / "grades.html").read_text()
    html = html.replace("Média Final", "Resultado").replace(
        "<td>--</td><td>4</td><td>MATRICULADO</td>",
        "<td>7,25</td><td>4</td><td>APR</td>",
    )
    grades = parse_grades(html, COURSE)
    result = next(grade for grade in grades if grade.id == "column:resultado")
    assert result.value == "7.25"
    assert len(grades) == 6


@pytest.mark.parametrize("situation", ["--", "MATRICULADO", "CURSANDO"])
def test_ufba_provisional_result_is_not_a_second_published_grade(situation):
    html = (FIXTURES / "grades.html").read_text().replace("Média Final", "Resultado")
    html = html.replace("<td>--</td><td>4</td>", "<td>8,5</td><td>4</td>")
    html = html.replace("MATRICULADO", situation)
    grades = parse_grades(html, COURSE)
    assert not any(grade.id == "column:resultado" for grade in grades)


def test_ufba_final_zero_result_remains_a_valid_grade():
    html = (FIXTURES / "grades.html").read_text().replace("Média Final", "Resultado")
    html = html.replace("<td>--</td><td>4</td>", "<td>0,0</td><td>4</td>")
    html = html.replace("MATRICULADO", "REP")
    grade = next(g for g in parse_grades(html, COURSE) if g.id == "column:resultado")
    assert grade.value == "0"


def test_consolidated_current_period_lists_five_and_preserves_blank_grades():
    collected = parse_consolidated_grades((FIXTURES / "consolidated_grades.html").read_text())
    assert len(collected) == 5
    assert all(course.semester == "2026.2" for course, _ in collected)
    assert all(grade.value is None for _, grades in collected[:4] for grade in grades)
    assert [(g.id, g.value) for g in collected[4][1]] == [
        ("column:unid. 1", "6.3"),
        ("column:reposicao", None),
        ("column:resultado", None),
    ]
    old = parse_consolidated_grades((FIXTURES / "consolidated_grades.html").read_text(), "2026.1")
    assert len(old) == 1 and old[0][1][0].value == "8.5"


@pytest.mark.parametrize(
    "before,after",
    [
        ("Relatório de Notas do Aluno(a)", "Portal Discente"),
        ("<caption>2026.1</caption>", "<caption>2026.2</caption>"),
        ("<td>CMP105</td>", "<td>MAT101</td>"),
        ("<td>6,3</td>", ""),
        ("<td>6,3</td>", "<td>indisponível</td>"),
        ("<th>Resultado</th>", "<th>Desconhecido</th>"),
    ],
)
def test_consolidated_unknown_or_partial_layout_fails(before, after):
    html = (FIXTURES / "consolidated_grades.html").read_text().replace(before, after)
    with pytest.raises(MonitorError):
        parse_consolidated_grades(html)


@pytest.mark.parametrize(
    "replace",
    [
        ("MAT101 - CÁLCULO", "FIS102 - CÁLCULO"),
        ('class="tabelaRelatorio"', 'class="unexpected"'),
        ("8,50", "indisponível"),
        ("8,50", "NaN"),
        ("8,50", "101"),
        ("<td>4</td>", ""),
    ],
)
def test_wrong_course_and_unknown_layout_fail(replace):
    html = (FIXTURES / "grades.html").read_text().replace(*replace)
    with pytest.raises(MonitorError):
        parse_grades(html, COURSE)


def test_registration_mismatch_fails():
    with pytest.raises(MonitorError):
        parse_grades((FIXTURES / "grades.html").read_text(), COURSE, "999999999")


def test_reordered_assessments_keep_ids():
    html = (FIXTURES / "grades.html").read_text()
    before = {g.id for g in parse_grades(html, COURSE)}
    html = html.replace('id="nota_501">P1', 'id="nota_502">TP')
    html = html.replace(
        'id="nota_502">TP</th><th id="nota_502"', 'id="nota_502">TP</th><th id="nota_501"'
    )
    assert {g.id for g in parse_grades(html, COURSE)} == before
