import requests

from .errors import MonitorError


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str):
        self.token = token
        self.chat_id = chat_id

    def send(self, message: str) -> None:
        reason = "falha de rede ou resposta inválida"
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
            if isinstance(response.status_code, int):
                reason = f"HTTP {response.status_code}"
            result = response.json()
            if isinstance(result, dict):
                code = result.get("error_code", response.status_code)
                description = str(result.get("description", "")).lower()
                if code == 401:
                    reason = "token do bot recusado (HTTP 401)"
                elif code == 404:
                    reason = "token ou endereço do bot inválido (HTTP 404)"
                elif "chat not found" in description:
                    reason = "chat não encontrado; confira o chat ID e envie /start ao bot"
                elif "bot was blocked" in description:
                    reason = "o bot está bloqueado neste chat"
                elif "can't initiate conversation" in description:
                    reason = "o bot ainda não pode iniciar a conversa; envie /start a ele"
                elif "bots can't send messages to bots" in description:
                    reason = "o chat ID pertence a outro bot"
                elif code == 429:
                    reason = "limite de envios do Telegram (HTTP 429)"
            response.raise_for_status()
            if not isinstance(result, dict) or result.get("ok") is not True:
                raise ValueError("Telegram refused message")
        except (requests.RequestException, ValueError):
            # Não imprime URL (contém token) nem corpo (pode conter o chat e a nota).
            # Sem retry automático: o servidor pode ter aceitado antes de um timeout.
            raise MonitorError(
                f"Telegram não confirmou a entrega: {reason}. "
                "A notificação continua pendente para a próxima execução."
            ) from None
