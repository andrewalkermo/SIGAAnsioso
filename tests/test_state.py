import json
from pathlib import Path

import pytest

from sigaansioso.errors import MonitorError
from sigaansioso.parsing import Course, Grade, parse_consolidated_grades, parse_grades
from sigaansioso.state import deliver_pending, load_state, prepare_state, save_state, state_lock

COURSE = Course("101", "MAT101", "Cálculo", "2026.2")
OTHER = Course("102", "FIS102", "Física", "2026.2")


def collect(value, course=COURSE):
    return [(course, [Grade("exam:1", "P1", value)])]


def test_first_run_is_silent_even_when_grades_already_exist():
    state, changes = prepare_state(None, collect("8"), "scope")
    assert changes == 0
    assert state["pending"] == []


def test_new_and_changed_grades_and_zero():
    initial, _ = prepare_state(None, collect(None), "scope")
    zero, changes = prepare_state(initial, collect("0"), "scope")
    assert changes == 1
    assert "Nova nota" in zero["pending"][0]
    same, changes = prepare_state(zero, collect("0"), "scope")
    assert changes == 0
    assert len(same["pending"]) == 1
    edited, changes = prepare_state(same, collect("9.5"), "scope")
    assert changes == 1
    assert "0 → 9.5" in edited["pending"][-1]


def test_reordering_or_disappearing_courses_does_not_change_comparison():
    initial, _ = prepare_state(None, collect("8") + collect("9", OTHER), "scope")
    reordered, changes = prepare_state(initial, collect("9", OTHER) + collect("8"), "scope")
    assert changes == 0
    missing, changes = prepare_state(reordered, collect("9", OTHER), "scope")
    assert changes == 0
    assert COURSE.key in missing["courses"]
    _, changes = prepare_state(missing, collect("8"), "scope")
    assert changes == 0


def test_new_course_is_not_silenced_after_baseline():
    initial, _ = prepare_state(None, collect("8"), "scope")
    _, changes = prepare_state(initial, collect("7", OTHER), "scope")
    assert changes == 1


def test_switcher_identity_migration_preserves_grades_and_does_not_resend():
    initial, _ = prepare_state(None, collect("8"), "scope")
    stable = Course("code:MAT101", COURSE.code, COURSE.name, COURSE.semester)
    migrated, changes = prepare_state(initial, collect("8", stable), "scope")
    assert changes == 0
    assert COURSE.key not in migrated["courses"]
    assert migrated["courses"][stable.key]["grades"]["exam:1"]["value"] == "8"
    assert COURSE.key in initial["courses"]
    changed, changes = prepare_state(migrated, collect("9", stable), "scope")
    assert changes == 1
    assert "8 → 9" in changed["pending"][0]


def test_unchanged_grades_never_get_replayed():
    initial, _ = prepare_state(None, collect("8") + collect("9", OTHER), "scope")
    current, changes = prepare_state(initial, collect("8"), "scope")
    assert changes == 0 and current["pending"] == []
    assert OTHER.key in current["courses"]
    assert current["courses"][COURSE.key] == initial["courses"][COURSE.key]
    _, changes = prepare_state(current, collect("8"), "scope")
    assert changes == 0


def test_notification_failure_preserves_queue_and_acknowledges_each_delivery(tmp_path):
    path = tmp_path / "state.json"
    initial, _ = prepare_state(None, collect(None) + collect(None, OTHER), "scope")
    state, _ = prepare_state(initial, collect("8") + collect("9", OTHER), "scope")
    save_state(path, state)
    calls = []

    def send(message):
        calls.append(message)
        if len(calls) == 2:
            raise MonitorError("Telegram offline")

    with pytest.raises(MonitorError):
        deliver_pending(state, path, send)
    restored = load_state(path, "scope")
    assert len(restored["pending"]) == 1
    assert "FIS102" in restored["pending"][0]
    assert deliver_pending(restored, path, calls.append) == 1
    assert load_state(path, "scope")["pending"] == []


def test_legacy_routine_messages_are_discarded_but_real_pending_updates_are_kept(tmp_path):
    initial, _ = prepare_state(None, collect(None), "scope")
    state, _ = prepare_state(initial, collect("8"), "scope")
    update = state["pending"][0]
    state["pending"] = [
        "Resumo da consulta ao SIGAA — 5 matérias",
        update,
        "Nota consultada no SIGAA\nMAT101",
        "SIGAAnsioso: Telegram configurado.",
    ]
    path = tmp_path / "state.json"
    save_state(path, state)
    sent = []
    assert deliver_pending(state, path, sent.append) == 1
    assert sent == [update] and load_state(path, "scope")["pending"] == []


def test_invalid_or_other_account_state_is_preserved(tmp_path):
    path = tmp_path / "state.json"
    path.write_text('{"version":1}')
    with pytest.raises(MonitorError):
        load_state(path, "scope")
    assert path.read_text() == '{"version":1}'
    state, _ = prepare_state(None, collect("8"), "scope")
    save_state(path, state)
    with pytest.raises(MonitorError):
        load_state(path, "another-account")
    path.write_text("corrupt")
    with pytest.raises(MonitorError):
        load_state(path, "scope")


def test_empty_collection_is_not_a_new_baseline():
    with pytest.raises(MonitorError):
        prepare_state(None, [], "scope")


def test_state_lock_blocks_parallel_run(tmp_path):
    path = tmp_path / "state.json"
    with state_lock(path), pytest.raises(MonitorError), state_lock(path):
        pass


def test_state_is_private_atomic_json(tmp_path):
    path = tmp_path / "data/state.json"
    state, _ = prepare_state(None, collect("8"), "scope")
    save_state(path, state)
    assert json.loads(path.read_text()) == state
    assert path.stat().st_mode & 0o777 == 0o600


def test_switching_sources_deduplicates_unit_and_recovery_but_keeps_assessments():
    old_grades = [
        Grade("column:unidade 1 / media", "Unidade 1 / Média", "8"),
        Grade("column:recuperacao", "Recuperação", None),
        Grade("assessment:123", "Unid. 1 / Trabalho", "9"),
    ]
    previous, _ = prepare_state(None, [(COURSE, old_grades)], "scope")
    new_grades = [
        Grade("column:unid. 1", "Unidade. 1", "8"),
        Grade("column:reposicao", "Reposição", None),
    ]
    state, changes = prepare_state(previous, [(COURSE, new_grades)], "scope")
    assert changes == 0 and state["pending"] == []
    assert state["courses"][COURSE.key]["grades"]["assessment:123"]["value"] == "9"
    assert "column:unidade 1 / media" not in state["courses"][COURSE.key]["grades"]
    _, changes = prepare_state(state, [(COURSE, old_grades)], "scope")
    assert changes == 0


def test_full_source_cycle_does_not_republish_derived_classroom_result():
    consolidated = parse_consolidated_grades(
        (Path(__file__).parent / "fixtures/consolidated_grades.html").read_text()
    )
    course = consolidated[-1][0]
    classroom = """<div id="relatorio"><h3>CMP105 - SISTEMAS (2026.2)</h3>
        <table class="tabelaRelatorio"><thead><tr><th>Nome</th><th>Unid. 1</th>
        <th>Reposição</th><th>Resultado</th><th>Sit.</th></tr></thead><tbody><tr>
        <td>Aluno fictício</td><td>6,3</td><td></td><td>6,3</td><td>APR</td>
        </tr></tbody></table></div>"""
    initial, _ = prepare_state(None, consolidated, "scope")
    detailed, changes = prepare_state(initial, [(course, parse_grades(classroom, course))], "scope")
    assert changes == 0
    final, changes = prepare_state(detailed, consolidated, "scope")
    assert changes == 0 and final["pending"] == []
    assert (
        sum(g["value"] is not None for c in final["courses"].values() for g in c["grades"].values())
        == 1
    )


@pytest.mark.parametrize("timestamp", [None, True, -1, "secret", float("nan")])
def test_invalid_detail_check_timestamp_preserves_state(tmp_path, timestamp):
    state, _ = prepare_state(None, collect("8"), "scope")
    state["last_detailed_check"] = timestamp
    path = tmp_path / "state.json"
    save_state(path, state)
    with pytest.raises(MonitorError, match="Estado inválido"):
        load_state(path, "scope")
