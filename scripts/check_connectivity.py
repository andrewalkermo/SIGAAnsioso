"""Verifica somente a página pública de login; não recebe credenciais nem consulta notas."""

import json
import os
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path


def main() -> int:
    host = "sigaa.ufba.br"
    try:
        addresses = sorted(
            {item[4][0] for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
        )
    except OSError:
        addresses = []
    print(json.dumps({"runner": os.environ.get("RUNNER_OS"), "addresses": addresses}))
    successes = 0
    for attempt in range(1, 3):
        started = time.monotonic()
        result = {"attempt": attempt}
        try:
            request = urllib.request.Request(
                f"https://{host}/sigaa/mobile/touch/login.jsf",
                headers={"User-Agent": "SIGAAnsioso/0.1"},
            )
            with urllib.request.urlopen(request, timeout=8) as response:
                response.read(512)
                result["status"] = response.status
                successes += int(response.status == 200)
        except (OSError, urllib.error.URLError) as error:
            result["error"] = type(getattr(error, "reason", error)).__name__
        result["seconds"] = round(time.monotonic() - started, 2)
        print(json.dumps(result), flush=True)
    reachable = successes == 2
    if output := os.environ.get("GITHUB_OUTPUT"):
        with Path(output).open("a") as stream:
            stream.write(f"reachable={str(reachable).lower()}\n")
    return 0 if reachable else 1


if __name__ == "__main__":
    raise SystemExit(main())
