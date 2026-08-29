from __future__ import annotations

import logging
import random
import time

import httpx

LOGGER = logging.getLogger(__name__)


class TelegramError(RuntimeError):
    pass


class TelegramNotifier:
    def __init__(
        self,
        token: str,
        chat_id: str,
        *,
        dry_run: bool = False,
        timeout: float = 10.0,
        max_retries: int = 4,
    ) -> None:
        self._token = token
        self.chat_id = chat_id
        self.dry_run = dry_run
        self.max_retries = max_retries
        self.client = httpx.Client(timeout=timeout)

    def send(self, message: str) -> None:
        if self.dry_run:
            LOGGER.info("telegram_dry_run message=%r", message)
            return
        url = f"https://api.telegram.org/bot{self._token}/sendMessage"
        for attempt in range(self.max_retries):
            try:
                response = self.client.post(
                    url,
                    json={"chat_id": self.chat_id, "text": message, "disable_web_page_preview": True},
                )
                response.raise_for_status()
                payload = response.json()
                if not payload.get("ok"):
                    raise TelegramError(payload.get("description", "unknown Telegram error"))
                LOGGER.info("telegram_sent chat_id_suffix=%s", self.chat_id[-4:])
                return
            except (httpx.HTTPError, ValueError, TelegramError) as exc:
                if attempt == self.max_retries - 1:
                    raise TelegramError(
                        "Telegram send failed; check bot credentials, chat ID, and network access"
                    ) from None
                delay = min(2**attempt + random.random(), 15)
                # HTTP client exceptions can include the request URL, which embeds
                # the bot token. Log only the exception type.
                LOGGER.warning(
                    "telegram_retry attempt=%d delay=%.1f error_type=%s",
                    attempt + 1,
                    delay,
                    type(exc).__name__,
                )
                time.sleep(delay)

    def close(self) -> None:
        self.client.close()
