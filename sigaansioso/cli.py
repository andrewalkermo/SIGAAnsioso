import argparse
import io
import os
import sys
import time
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path

from .config import Settings, load_settings
from .crawler import SigaaCrawler
from .errors import MonitorError
from .state import (
    account_scope,
    deliver_pending,
    load_state,
    prepare_state,
    save_state,
    state_lock,
)
from .telegram import TelegramNotifier


def _public_runner() -> bool:
    return os.environ.get("GITHUB_ACTIONS", "").lower() == "true"


def _error_message(error: Exception) -> str:
    if not _public_runner():
        return str(error) if isinstance(error, MonitorError) else "Falha de arquivo local."
    for category in ("ConnectTimeout", "ReadTimeout", "SSLError", "ConnectionError"):
        if f"({category})" in str(error):
            return f"Falha de conexão com o SIGAA ({category}); referência preservada."
    return "Falha na consulta ou entrega; consulte o diagnóstico criptografado."


@contextmanager
def _private_output():
    if not _public_runner():
        yield
        return
    captured = io.StringIO()
    try:
        with redirect_stdout(captured), redirect_stderr(captured):
            yield
    except Exception as error:
        key = os.environ.get("MONITOR_STATE_KEY", "")
        if key:
            from .protected_state import seal, write_private

            details = captured.getvalue() + f"\n{type(error).__name__}: {error}\n"
            try:
                write_private(
                    Path("diagnostics/monitor.enc"),
                    seal(details.encode(), key, purpose="diagnostics"),
                )
            except (MonitorError, OSError):
                pass
        raise


def run_once(settings: Settings, *, dry_run: bool = False) -> None:
    with state_lock(settings.state_file):
        scope = account_scope(settings)
        previous = load_state(settings.state_file, scope)
        notifier = TelegramNotifier(settings.bot_token, settings.chat_id)
        sent = 0
        # Entrega uma fila já persistida mesmo que o SIGAA esteja indisponível nesta execução.
        if previous is not None and not dry_run:
            sent = deliver_pending(previous, settings.state_file, notifier.send)
        crawl_settings = settings
        if settings.transport == "http" and settings.grade_source == "auto":
            last_detail = (previous or {}).get("last_detailed_check", 0)
            if time.time() - last_detail >= settings.detail_interval_seconds:
                print(
                    "Consulta detalhada das matérias: intervalo de verificação atingido.",
                    flush=True,
                )
                crawl_settings = replace(settings, grade_source="classrooms")
        crawler = SigaaCrawler(crawl_settings)
        collected = crawler.collect()
        if previous and getattr(crawler, "last_source", "") == "consolidated":
            periods = {course.semester for course, _ in collected}
            expected = {
                (course["semester"], course["code"])
                for course in previous["courses"].values()
                if course["semester"] in periods
            }
            found = {(course.semester, course.code) for course, _ in collected}
            if expected - found:
                if settings.grade_source != "auto":
                    raise MonitorError("O relatório consolidado omitiu disciplinas já monitoradas.")
                print("Relatório incompleto; conferindo a lista completa por matéria.", flush=True)
                crawl_settings = replace(settings, grade_source="classrooms")
                crawler = SigaaCrawler(crawl_settings)
                collected = crawler.collect()
        state, changes = prepare_state(previous, collected, scope)
        if dry_run:
            print(
                f"Simulação: {len(collected)} turma(s), {changes} mudança(s) notificável(is). "
                f"{len(state['pending'])} mensagem(ns) na fila projetada. Estado preservado."
            )
            return
        if (
            settings.transport == "browser"
            or crawl_settings.grade_source == "classrooms"
            or getattr(crawler, "last_source", "") == "classrooms"
        ):
            state["last_detailed_check"] = time.time()
        save_state(settings.state_file, state)
        sent += deliver_pending(state, settings.state_file, notifier.send)
        if previous is None:
            print(f"Referência inicial salva: {len(collected)} turma(s).")
        print(f"Verificação concluída: {len(collected)} turma(s), {sent} notificação(ões).")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Acompanha suas notas no SIGAA via Telegram.")
    parser.add_argument("--config", type=Path, default=Path("settings.toml"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Consulta sem enviar ou salvar notas.")
    mode.add_argument(
        "--diagnose",
        action="store_true",
        help="Verifica acesso ao relatório geral sem enviar notas.",
    )
    mode.add_argument("--watch", type=int, metavar="SEGUNDOS", help="Repete a consulta localmente.")
    args = parser.parse_args(argv)
    if args.watch is not None and args.watch < 60:
        parser.error("--watch deve ser de pelo menos 60 segundos")
    try:
        settings = load_settings(args.config)
        settings.validate(
            telegram=not (args.dry_run or args.diagnose),
        )
        if args.diagnose:
            with _private_output():
                print(SigaaCrawler(settings).diagnose())
            if _public_runner():
                print("Diagnóstico concluído; dados acadêmicos omitidos do log público.")
            return 0
        while True:
            try:
                with _private_output():
                    run_once(settings, dry_run=args.dry_run)
                if _public_runner():
                    print("Verificação concluída; dados acadêmicos protegidos.")
            except (MonitorError, OSError) as error:
                if args.watch is None:
                    raise
                message = _error_message(error)
                print(f"Erro: {message}", file=sys.stderr, flush=True)
            if args.watch is None:
                return 0
            time.sleep(args.watch)
    except MonitorError as error:
        print(f"Erro: {_error_message(error)}", file=sys.stderr)
        return 1
    except OSError:
        print(
            "Erro ao acessar arquivos locais; verifique permissões e espaço em disco.",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        if not _public_runner():
            raise
        print(f"Erro: {_error_message(error)}", file=sys.stderr)
        return 1
