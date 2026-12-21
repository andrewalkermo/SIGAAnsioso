import requests

from .errors import MonitorError


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str):
        self.token = token
        self.chat_id = chat_id

    def send(self, message: str) -> None:
        try:
            response = requests.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={
                    "chat_id": self.chat_id,
                    "text": message,
                    "link_preview_options": {"is_disabled": True},
                },
                timeout=(10, 30),
            )
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict) or result.get("ok") is not True:
                raise ValueError("Telegram refused message")
        except (requests.RequestException, ValueError):
            # Não imprime URL (contém token) nem corpo (pode conter o chat e a nota).
            # Sem retry automático: o servidor pode ter aceitado antes de um timeout.
            raise MonitorError(
                "Telegram não confirmou a entrega. Verifique token, chat e /start no bot. "
                "A notificação continua pendente para a próxima execução."
            ) from None
