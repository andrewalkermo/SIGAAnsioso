"""Restaura um estado privado sem gravar notas no histórico Git nem depender do cache de 7 dias."""

import argparse
import io
import json
import os
import sys
import zipfile
from datetime import datetime
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ARTIFACT_NAME = "sigaansioso-state"
WORKFLOW_PATH = ".github/workflows/monitor.yml"


class RestoreError(Exception):
    pass


def restore(
    session: requests.Session,
    repository: str,
    branch: str,
    destination: Path,
    *,
    repository_id: int | None = None,
) -> bool:
    api = f"https://api.github.com/repos/{repository}"
    artifacts = []
    # IDs/ordem da API não acompanham necessariamente a criação (inclusive em reruns).
    # Pagina antes de escolher: o estado mais novo pode estar em outra página.
    for page in range(1, 101):
        response = session.get(
            f"{api}/actions/artifacts",
            params={"name": ARTIFACT_NAME, "per_page": 100, "page": page},
            timeout=30,
        )
        response.raise_for_status()
        batch = response.json()["artifacts"]
        artifacts.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise RestoreError(
            "Busca de estado excedeu 10.000 artefatos; restaure um backup manualmente."
        )
    try:
        artifacts.sort(key=lambda item: datetime.fromisoformat(item["created_at"]), reverse=True)
    except (KeyError, TypeError, ValueError):
        raise RestoreError("Data de criação ausente ou inválida nos artefatos do GitHub.") from None
    # Nunca reutiliza artefatos de PRs, de outro repositório ou de outro workflow.
    for artifact in artifacts:
        run = artifact.get("workflow_run") or {}
        if run.get("head_branch") != branch:
            continue
        response = session.get(f"{api}/actions/runs/{run['id']}", timeout=30)
        response.raise_for_status()
        details = response.json()
        head_repository = details.get("head_repository") or {}
        same_repository = (
            head_repository.get("id") == repository_id
            if repository_id is not None
            else head_repository.get("full_name") == repository
        )
        if (
            details.get("path") != WORKFLOW_PATH
            or details.get("event") not in {"schedule", "workflow_dispatch"}
            or not same_repository
        ):
            continue
        if artifact["expired"]:
            raise RestoreError(
                "O último estado expirou. Restaure um backup ou execute manualmente com "
                "reset_state=true para criar uma nova referência."
            )
        response = session.get(artifact["archive_download_url"], timeout=60)
        response.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            # Lê somente o arquivo esperado, sem extrair caminhos do ZIP.
            info = archive.getinfo("state.json")
            if info.file_size > 10 * 1024 * 1024:
                raise RestoreError("Arquivo de estado maior que o esperado.")
            content = archive.read(info)
        state = json.loads(content)
        if not isinstance(state, dict) or state.get("version") != 1:
            raise RestoreError("O artefato contém um estado inválido.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        destination.chmod(0o600)
        print(
            f"Estado anterior restaurado: execução {run['id']}, criado em {artifact['created_at']}."
        )
        return True
    # O GitHub pode excluir completamente um artefato expirado, em vez de listá-lo como expired.
    response = session.get(
        f"{api}/actions/workflows/monitor.yml/runs",
        params={"branch": branch, "status": "success", "per_page": 100},
        timeout=30,
    )
    response.raise_for_status()
    for run in response.json()["workflow_runs"]:
        if run.get("event") not in {"schedule", "workflow_dispatch"}:
            continue
        response = session.get(
            f"{api}/actions/runs/{run['id']}/jobs",
            params={"per_page": 100},
            timeout=30,
        )
        response.raise_for_status()
        # Execuções que apenas aguardaram Secrets não chegaram a criar uma referência.
        if any(
            job.get("name") == "monitor" and job.get("conclusion") == "success"
            for job in response.json()["jobs"]
        ):
            raise RestoreError(
                "Há execuções anteriores, mas o estado não foi encontrado. "
                "Restaure um backup ou execute manualmente com reset_state=true."
            )
    print("Sem estado anterior: será criada a referência inicial.")
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("data/state.json"))
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    if args.reset:
        print("Nova referência solicitada manualmente; restauração ignorada.")
        return 0
    try:
        with requests.Session() as session:
            session.headers.update(
                {
                    "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                }
            )
            session.mount(
                "https://",
                HTTPAdapter(
                    max_retries=Retry(
                        total=3,
                        backoff_factor=1,
                        status_forcelist=[429, 500, 502, 503, 504],
                        allowed_methods={"GET"},
                    )
                ),
            )
            restore(
                session,
                os.environ["GITHUB_REPOSITORY"],
                os.environ["DEFAULT_BRANCH"],
                args.output,
                repository_id=int(os.environ["GITHUB_REPOSITORY_ID"])
                if os.environ.get("GITHUB_REPOSITORY_ID")
                else None,
            )
        return 0
    except RestoreError as error:
        print(f"Erro: {error}", file=sys.stderr)
    except (requests.RequestException, ValueError, KeyError, OSError, zipfile.BadZipFile):
        # Falhar evita tratar perda de acesso à API como ausência de notas anteriores.
        print("Falha ao restaurar o estado do GitHub; monitor não executado.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
