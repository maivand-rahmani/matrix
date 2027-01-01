"""Telegram voice pipeline: download, STT and TTS adapters with limits."""

from __future__ import annotations

import json
import time
import uuid
from urllib.parse import urlencode

from ...integrations.http import HttpConnectionPool
from ...observability import log, read_secret_optional


class VoiceError(RuntimeError):
    """Base voice processing error."""


class VoiceUnavailable(VoiceError):
    """STT/TTS provider is not configured or not reachable."""


def _multipart(fields: dict, file_field: str, filename: str, content: bytes, mime: str):
    boundary = "----MatrixAliceVoice" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for name, value in (fields or {}).items():
        if value is None:
            continue
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        )
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")
    safe_name = str(filename or "voice.ogg").replace('"', "_")
    chunks.append(f"--{boundary}\r\n".encode())
    chunks.append(
        (
            f'Content-Disposition: form-data; name="{file_field}"; '
            f'filename="{safe_name}"\r\n'
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(bytes(content or b""))
    chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class TelegramVoiceService:
    """Converts Telegram voice notes to text and text answers to voice."""

    def __init__(
        self,
        settings,
        client=None,
        pool=None,
        *,
        stt_fn=None,
        tts_fn=None,
        sleep=None,
    ):
        self.settings = settings
        self.client = client
        self.pool = pool or getattr(client, "pool", None) or HttpConnectionPool()
        self.stt_fn = stt_fn
        self.tts_fn = tts_fn
        self._sleep = sleep or time.sleep
        # ("stt" | "tts") -> (base_url, key, model) of a chosen model, or None.
        self.role_target = lambda prefix: None

    # -- limits / config -------------------------------------------------

    @property
    def max_voice_seconds(self) -> int:
        try:
            return max(
                1, int(getattr(self.settings, "telegram_max_voice_seconds", 300))
            )
        except (TypeError, ValueError):
            return 300

    @property
    def max_upload_bytes(self) -> int:
        try:
            mb = max(1, int(getattr(self.settings, "telegram_max_upload_mb", 20)))
        except (TypeError, ValueError):
            mb = 20
        return mb * 1024 * 1024

    def _key(self, prefix: str) -> str:
        value = str(getattr(self.settings, f"telegram_{prefix}_api_key", "") or "").strip()
        if value:
            return value
        path = str(
            getattr(self.settings, f"telegram_{prefix}_api_key_path", "") or ""
        ).strip()
        if not path:
            return ""
        try:
            return str(read_secret_optional(path) or "").strip()
        except Exception:
            return ""

    def _provider(self, prefix: str) -> tuple[str, str, str, str]:
        """``(provider, base_url, key, model)``; a chosen model wins."""
        chosen = self.role_target(prefix)
        if chosen:
            return ("openai", chosen[0].rstrip("/"), chosen[1], chosen[2])

        def setting(name):
            return str(getattr(self.settings, f"telegram_{prefix}_{name}", "") or "").strip()

        return (
            setting("provider").lower(),
            setting("base_url").rstrip("/"),
            self._key(prefix),
            setting("model"),
        )

    @property
    def stt_configured(self) -> bool:
        if self.role_target("stt"):
            return True
        if callable(self.stt_fn):
            return True
        return bool(
            str(getattr(self.settings, "telegram_stt_provider", "") or "").strip()
        )

    @property
    def tts_configured(self) -> bool:
        if self.role_target("tts"):
            return True
        if callable(self.tts_fn):
            return True
        return bool(
            str(getattr(self.settings, "telegram_tts_provider", "") or "").strip()
        )

    # -- inbound voice ---------------------------------------------------

    def download_voice(self, voice: dict) -> tuple[bytes, str]:
        if not isinstance(voice, dict):
            raise VoiceError("Некорректное голосовое сообщение.")
        duration = voice.get("duration")
        try:
            if duration is not None and int(duration) > self.max_voice_seconds:
                raise VoiceError(
                    f"Голосовое сообщение слишком длинное "
                    f"(максимум {self.max_voice_seconds} сек)."
                )
        except (TypeError, ValueError):
            pass
        file_id = voice.get("file_id")
        if not file_id:
            raise VoiceError("В голосовом сообщении нет file_id.")
        client = self.client
        if client is None or not callable(getattr(client, "get_file", None)):
            raise VoiceUnavailable("Telegram-клиент недоступен для скачивания голоса.")
        try:
            info = client.get_file(file_id) or {}
        except Exception as exc:
            raise VoiceError("Не удалось получить файл голосового сообщения.") from exc
        size = info.get("file_size")
        if size is not None:
            try:
                if int(size) > self.max_upload_bytes:
                    raise VoiceError("Голосовое сообщение слишком большое.")
            except (TypeError, ValueError):
                pass
        file_path = info.get("file_path")
        if not file_path:
            raise VoiceError("Telegram не вернул путь к файлу голоса.")
        try:
            content = client.download_file(
                file_path, max_bytes=self.max_upload_bytes
            )
        except Exception as exc:
            raise VoiceError("Не удалось скачать голосовое сообщение.") from exc
        if not content:
            raise VoiceError("Голосовое сообщение пустое.")
        return bytes(content), str(voice.get("mime_type") or "audio/ogg")

    def transcribe_bytes(
        self,
        content: bytes,
        filename: str = "voice.ogg",
        mime: str = "audio/ogg",
    ) -> str:
        if not content:
            raise VoiceError("Пустой аудиофайл.")
        if callable(self.stt_fn):
            try:
                result = self.stt_fn(content, filename)
            except Exception as exc:
                raise VoiceUnavailable(
                    f"Распознавание речи недоступно: {exc}"
                ) from exc
            return self._extract_text(result)
        provider, base_url, key, model = self._provider("stt")
        if not provider:
            raise VoiceUnavailable(
                "Распознавание голоса не настроено. Напишите текстом или включите STT."
            )
        model = model or ("whisper-1" if provider != "yandex" else "general")
        if provider in ("yandex", "speechkit"):
            if not key:
                raise VoiceUnavailable("Не задан ключ Yandex SpeechKit для STT.")
            url = base_url or "https://stt.api.cloud.yandex.net"
            if not url.endswith("/speech/v1/stt:recognize"):
                url = url + "/speech/v1/stt:recognize"
            query = urlencode({"lang": "ru-RU", "format": "oggopus"})
            url = f"{url}?{query}"
            headers = {
                "Authorization": f"Api-Key {key}",
                "Content-Type": mime or "audio/ogg",
            }
            body = bytes(content)
        else:
            if not base_url:
                raise VoiceUnavailable("Не задан URL STT-провайдера.")
            if not key and provider not in ("local",):
                raise VoiceUnavailable("Не задан ключ STT-провайдера.")
            url = base_url
            if not url.endswith("/audio/transcriptions"):
                url = url + "/audio/transcriptions"
            body, content_type = _multipart(
                {"model": model, "response_format": "json"},
                "file",
                filename,
                content,
                mime or "audio/ogg",
            )
            headers = {"Content-Type": content_type}
            if key:
                headers["Authorization"] = f"Bearer {key}"
        try:
            resp = self.pool.request(
                "POST", url, headers=headers, body=body, timeout=60.0
            )
        except Exception as exc:
            raise VoiceUnavailable(
                "Сервис распознавания речи недоступен."
            ) from exc
        status = getattr(resp, "status", 0)
        if status >= 400:
            raise VoiceUnavailable(
                f"STT вернул ошибку {status}."
            )
        try:
            payload = resp.json()
        except Exception:
            payload = None
        if isinstance(payload, dict):
            text = (
                payload.get("text")
                or payload.get("result")
                or (payload.get("data") or {}).get("text")
                if isinstance(payload.get("data"), dict)
                else payload.get("text") or payload.get("result")
            )
            if isinstance(text, str):
                return text.strip()
        raw = str(getattr(resp, "text", "") or "").strip()
        if raw and not raw.startswith("{"):
            return raw
        raise VoiceUnavailable("Не удалось разобрать ответ STT.")

    @staticmethod
    def _extract_text(result) -> str:
        if isinstance(result, str):
            return result.strip()
        if isinstance(result, dict):
            for key in ("text", "result", "transcript"):
                value = result.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        raise VoiceUnavailable("STT вернул пустой ответ.")

    def transcribe_voice(self, voice: dict) -> str:
        content, mime = self.download_voice(voice)
        filename = "voice.ogg"
        if "mpeg" in mime or "mp3" in mime:
            filename = "voice.mp3"
        elif "mp4" in mime or "m4a" in mime:
            filename = "voice.m4a"
        return self.transcribe_bytes(content, filename=filename, mime=mime)

    # -- outbound voice --------------------------------------------------

    def synthesize(self, text: str) -> tuple[bytes, str, int | None]:
        clean = " ".join(str(text or "").split())
        if not clean:
            raise VoiceError("Пустой текст для озвучивания.")
        if len(clean) > 4000:
            clean = clean[:4000]
        if callable(self.tts_fn):
            try:
                result = self.tts_fn(clean)
            except Exception as exc:
                raise VoiceUnavailable(f"Синтез речи недоступен: {exc}") from exc
            if isinstance(result, (bytes, bytearray)):
                return bytes(result), "audio/ogg", None
            if isinstance(result, dict):
                data = result.get("audio") or result.get("content") or b""
                mime = str(result.get("mime_type") or "audio/ogg")
                duration = result.get("duration")
                return bytes(data), mime, duration
            raise VoiceUnavailable("TTS вернул некорректный ответ.")
        provider, base_url, key, model = self._provider("tts")
        if not provider:
            raise VoiceUnavailable("Синтез речи не настроен.")
        model = model or ("tts-1" if provider != "yandex" else "ru-RU")
        voice = str(
            getattr(self.settings, "telegram_tts_voice", "") or ""
        ).strip() or ("alloy" if provider != "yandex" else "filipp")
        if provider in ("yandex", "speechkit"):
            if not key:
                raise VoiceUnavailable("Не задан ключ Yandex SpeechKit для TTS.")
            url = base_url or "https://tts.api.cloud.yandex.net"
            if not url.endswith("/speech/v1/tts:synthesize"):
                url = url + "/speech/v1/tts:synthesize"
            form = urlencode(
                {
                    "text": clean,
                    "lang": "ru-RU",
                    "voice": voice,
                    "format": "oggopus",
                    "folderId": str(
                        getattr(self.settings, "telegram_tts_folder_id", "") or ""
                    ),
                }
            )
            headers = {
                "Authorization": f"Api-Key {key}",
                "Content-Type": "application/x-www-form-urlencoded",
            }
            body = form.encode("utf-8")
            mime = "audio/ogg"
        else:
            if not base_url:
                raise VoiceUnavailable("Не задан URL TTS-провайдера.")
            if not key and provider not in ("local",):
                raise VoiceUnavailable("Не задан ключ TTS-провайдера.")
            url = base_url
            if not url.endswith("/audio/speech"):
                url = url + "/audio/speech"
            payload = {
                "model": model,
                "input": clean,
                "voice": voice,
                "response_format": "opus",
            }
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers = {"Content-Type": "application/json"}
            if key:
                headers["Authorization"] = f"Bearer {key}"
            mime = "audio/ogg"
        try:
            resp = self.pool.request(
                "POST", url, headers=headers, body=body, timeout=60.0
            )
        except Exception as exc:
            raise VoiceUnavailable("Сервис синтеза речи недоступен.") from exc
        if getattr(resp, "status", 0) >= 400:
            raise VoiceUnavailable(
                f"TTS вернул ошибку {getattr(resp, 'status', 0)}."
            )
        content = bytes(getattr(resp, "body", b"") or b"")
        if not content:
            raise VoiceUnavailable("Сервис синтеза речи вернул пустой ответ.")
        return content, mime, None

    def synthesize_voice(self, text: str) -> dict:
        content, mime, duration = self.synthesize(text)
        ext = "ogg"
        if "mpeg" in mime or "mp3" in mime:
            ext = "mp3"
        elif "mp4" in mime or "m4a" in mime:
            ext = "m4a"
        return {
            "filename": f"reply.{ext}",
            "content": content,
            "mime_type": mime,
            "duration": duration,
        }


__all__ = ["TelegramVoiceService", "VoiceError", "VoiceUnavailable"]
