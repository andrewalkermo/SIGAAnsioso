"""Exportação temporária, autenticada e criptografada de uma execução privada."""

import json
import os
from pathlib import Path

from sigaansioso.protected_state import seal, write_private


def main() -> None:
    if os.environ.get("REPOSITORY_PRIVATE") != "true":
        raise SystemExit("Exportação permitida apenas na execução privada de migração.")
    names = ["SIGAA_USERNAME", "SIGAA_PASSWORD", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]
    secrets = {name: os.environ[name] for name in names}
    if not all(secrets.values()):
        raise SystemExit("Configuração incompleta; exportação interrompida.")
    if os.environ.get("SIGAA_REGISTRATION"):
        secrets["SIGAA_REGISTRATION"] = os.environ["SIGAA_REGISTRATION"]
    state = json.loads(Path("data/state.json").read_text())
    payload = json.dumps({"secrets": secrets, "state": state}, ensure_ascii=False).encode()
    encrypted = seal(payload, os.environ["MONITOR_STATE_KEY"], purpose="migration")
    write_private(Path("data/migration.enc"), encrypted)
    print("Migração protegida preparada. Nenhuma mensagem enviada ao Telegram.")


if __name__ == "__main__":
    main()
