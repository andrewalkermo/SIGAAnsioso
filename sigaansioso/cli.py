import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path

from .config import Settings, load_settings
from .crawler import SigaaCrawler
from .errors import MonitorError
from .parsing import Course, Grade
from .state import (
    account_scope,
    deliver_pending,
    load_state,
    prepare_state,
    save_state,
    state_lock,
)
from .telegram import TelegramNotifier


def summary_messages(collected: list[tuple[Course, list[Grade]]]) -> list[str]:
    heading = f"Resumo da consulta ao SIGAA — {len(collected)} matéria(s)\n"
    messages, message = [], heading
    for course, grades in collected:
        published = [grade for grade in grades if grade.value is not None]
        detail = (
            "\n".join(f"{grade.label[:200]}: {grade.value}" for grade in published)
            if published
            else "Sem notas lançadas nesta consulta."
        )
        block = f"\n{course.code[:100]} — {course.name[:300]} ({course.semester})\n{detail}\n"
        # Divide também relatórios com muitas avaliações, sem truncar notas.
        for line in block.splitlines(keepends=True):
            if len(message) + len(line) > 3900:
                messages.append(message.rstrip())
                message = heading
            message += line
    messages.append(message.rstrip())
    return messages


def run_once(
    settings: Settings,
    *,
    dry_run: bool = False,
    notify_current: bool = False,
    send_summary: bool = False,
) -> None:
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
        state, changes = prepare_state(
            previous,
            collected,
            scope,
            notify_existing=settings.notify_existing,
            notify_current=notify_current,
        )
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
        if send_summary:
            state["pending"].extend(summary_messages(collected))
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
    mode.add_argument("--test-telegram", action="store_true", help="Envia uma mensagem de teste.")
    mode.add_argument(
        "--notify-current",
        action="store_true",
        help="Envia uma vez as notas atuais do período, preservando o histórico.",
    )
    mode.add_argument(
        "--summary",
        action="store_true",
        help="Envia um resumo das matérias consultadas, inclusive as sem notas.",
    )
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
            sigaa=not args.test_telegram,
            telegram=not (args.dry_run or args.diagnose),
        )
        if args.diagnose:
            print(SigaaCrawler(settings).diagnose())
            print("O monitor consulta as avaliações em cada turma: Alunos → Ver Notas.")
            return 0
        if args.test_telegram:
            TelegramNotifier(settings.bot_token, settings.chat_id).send(
                "SIGAAnsioso: Telegram configurado. As próximas mudanças de notas chegarão aqui."
            )
            print("Mensagem de teste confirmada pelo Telegram.")
            return 0
        while True:
            try:
                run_once(
                    settings,
                    dry_run=args.dry_run,
                    notify_current=args.notify_current,
                    send_summary=args.summary,
                )
            except (MonitorError, OSError) as error:
                if args.watch is None:
                    raise
                message = (
                    str(error) if isinstance(error, MonitorError) else "Falha de arquivo local."
                )
                print(f"Erro: {message}", file=sys.stderr, flush=True)
            if args.watch is None:
                return 0
            time.sleep(args.watch)
    except MonitorError as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 1
    except OSError:
        print(
            "Erro ao acessar arquivos locais; verifique permissões e espaço em disco.",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        return 130
