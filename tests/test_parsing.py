from pathlib import Path

import pytest

from sigaansioso.errors import MonitorError
from sigaansioso.parsing import (
    Course,
    page_structure,
    parse_courses,
    parse_grades,
    report_structure,
    resolve_classroom_course,
    sanitized_layout,
)

FIXTURES = Path(__file__).parent / "fixtures"
COURSE = Course("101", "MAT101", "CÁLCULO A", "2026.2")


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
