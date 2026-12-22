import copy
import fcntl
import hashlib
import json
import math
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .config import Settings
from .errors import MonitorError
from .parsing import Course, Grade, canonical_grade_label


def account_scope(settings: Settings) -> str:
    # Identifica a configuração sem gravar login/matrícula no arquivo de estado.
    identity = "\n".join((settings.base_url, settings.username, settings.registration))
    return hashlib.sha256(identity.encode()).hexdigest()


@contextmanager
def state_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(path.suffix + ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise MonitorError("Outra execução já está usando este arquivo de estado.") from None
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _valid_state(state: object) -> bool:
    if not isinstance(state, dict):
        return False
    if state.get("version") != 1 or not isinstance(state.get("scope"), str):
        return False
    last_detail = state.get("last_detailed_check", 0)
    if (
        isinstance(last_detail, bool)
        or not isinstance(last_detail, (int, float))
        or not math.isfinite(last_detail)
        or last_detail < 0
    ):
        return False
    courses, pending = state.get("courses"), state.get("pending")
    if not isinstance(courses, dict) or not isinstance(pending, list):
        return False
    if not all(isinstance(message, str) and 0 < len(message) <= 4000 for message in pending):
        return False
    for course in courses.values():
        if not isinstance(course, dict) or not isinstance(course.get("grades"), dict):
            return False
        if not all(isinstance(course.get(k), str) for k in ("code", "name", "semester")):
            return False
        for grade in course["grades"].values():
            if not isinstance(grade, dict) or not isinstance(grade.get("label"), str):
                return False
            if "value" not in grade or not isinstance(grade["value"], (str, type(None))):
                return False
    return True


def load_state(path: Path, scope: str) -> dict | None:
    if not path.exists():
        return None
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):
        raise MonitorError(
            "Estado ilegível; restaure um backup antes de executar novamente."
        ) from None
    if not _valid_state(state):
        raise MonitorError("Estado inválido ou versão incompatível; arquivo preservado.")
    if state["scope"] != scope:
        raise MonitorError("Estado pertence a outra conta/instância/vínculo. Use outro state_file.")
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".state-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as output:
            json.dump(state, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def prepare_state(
    previous: dict | None,
    collected: list[tuple[Course, list[Grade]]],
    scope: str,
) -> tuple[dict, int]:
    if not collected:
        raise MonitorError("Coleta vazia; o estado anterior será preservado.")
    state = (
        copy.deepcopy(previous)
        if previous is not None
        else {
            "version": 1,
            "scope": scope,
            "courses": {},
            "pending": [],
        }
    )
    count = 0
    for course, grades in collected:
        if course.key not in state["courses"] and course.id.startswith("code:"):
            matching = [
                key
                for key, old_course in state["courses"].items()
                if old_course["code"].upper() == course.code.upper()
                and old_course["semester"] == course.semester
            ]
            if len(matching) > 1:
                raise MonitorError("Há mais de uma turma com o mesmo código; histórico preservado.")
            if matching:
                state["courses"][course.key] = state["courses"].pop(matching[0])
        old = state["courses"].get(course.key, {}).get("grades", {})
        updated = copy.deepcopy(old)
        for grade in grades:
            if grade.id.startswith("column:") and grade.id not in old:
                aliases = [
                    key
                    for key, item in old.items()
                    if key.startswith("column:")
                    and canonical_grade_label(item["label"]) == canonical_grade_label(grade.label)
                ]
                if len(aliases) > 1:
                    raise MonitorError("Colunas equivalentes ambíguas; histórico preservado.")
                if aliases:
                    old[grade.id] = old.pop(aliases[0])
                    updated[grade.id] = updated.pop(aliases[0])
            before = old.get(grade.id, {}).get("value")
            if grade.value is not None and grade.value != before:
                if previous is not None:
                    kind = "Nova nota" if before is None else "Nota alterada"
                    change = grade.value if before is None else f"{before} → {grade.value}"
                    # Limita campos do portal para respeitar o tamanho de mensagem do Telegram.
                    state["pending"].append(
                        f"{kind} no SIGAA\n{course.code[:100]} — {course.name[:500]}\n"
                        f"Período: {course.semester}\n{grade.label[:500]}: {change}"
                    )
                    count += 1
            updated[grade.id] = {"label": grade.label, "value": grade.value}
        state["courses"][course.key] = {
            "code": course.code,
            "name": course.name,
            "semester": course.semester,
            "grades": updated,
        }
    return state, count


def deliver_pending(state: dict, path: Path, send: Callable[[str], None]) -> int:
    # Estados de versões anteriores podem conter resumos, testes ou reenvios de notas antigas.
    # Descarta somente essas mensagens; mantém avisos reais que ainda aguardam entrega.
    updates = [
        message
        for message in state["pending"]
        if message.startswith(("Nova nota no SIGAA\n", "Nota alterada no SIGAA\n"))
    ]
    if len(updates) != len(state["pending"]):
        state["pending"] = updates
        save_state(path, state)
    count = 0
    while state["pending"]:
        send(state["pending"][0])
        state["pending"].pop(0)
        # Confirma individualmente. Uma falha posterior não reenvia mensagens já confirmadas.
        save_state(path, state)
        count += 1
    return count
