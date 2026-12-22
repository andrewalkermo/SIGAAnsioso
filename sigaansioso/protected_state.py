"""Criptografia autenticada de artefatos usando a implementação Fernet da cryptography."""

import argparse
import os
import sys
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .errors import MonitorError

MAX_PLAINTEXT = 10 * 1024 * 1024


def _cipher(key: str) -> Fernet:
    try:
        return Fernet(key.strip().encode("ascii"))
    except (ValueError, UnicodeError):
        raise MonitorError("MONITOR_STATE_KEY ausente ou inválida.") from None


def validate_key(key: str) -> None:
    _cipher(key)


def seal(content: bytes, key: str, *, purpose: str = "state") -> bytes:
    if len(content) > MAX_PLAINTEXT:
        raise MonitorError("Conteúdo excede o limite de persistência criptografada.")
    prefix = f"SIGAAnsioso/v1/{purpose}\n".encode("ascii")
    return _cipher(key).encrypt(prefix + content)


def unseal(content: bytes, key: str, *, purpose: str = "state") -> bytes:
    if len(content) > 16 * 1024 * 1024:
        raise MonitorError("Artefato criptografado excede o limite de leitura.")
    try:
        plaintext = _cipher(key).decrypt(content)
    except InvalidToken:
        raise MonitorError(
            "Não foi possível autenticar o estado criptografado; chave ou arquivo inválido."
        ) from None
    prefix = f"SIGAAnsioso/v1/{purpose}\n".encode("ascii")
    if not plaintext.startswith(prefix) or len(plaintext) - len(prefix) > MAX_PLAINTEXT:
        raise MonitorError("Tipo ou tamanho do artefato criptografado inválido.")
    return plaintext[len(prefix) :]


def write_private(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".protected-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Protege ou recupera um backup local de estado.")
    parser.add_argument("operation", choices=["encrypt", "decrypt"])
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--purpose", choices=["state", "diagnostics"], default="state")
    args = parser.parse_args(argv)
    try:
        key = os.environ.get("MONITOR_STATE_KEY", "")
        operation = seal if args.operation == "encrypt" else unseal
        content = operation(args.input.read_bytes(), key, purpose=args.purpose)
        write_private(args.output, content)
        print(
            "Estado protegido." if args.operation == "encrypt" else "Backup recuperado localmente."
        )
        return 0
    except (MonitorError, OSError):
        print(
            "Não foi possível processar o estado; arquivo de destino preservado.", file=sys.stderr
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
