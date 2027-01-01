"""Direct Yandex Station cloud control via the Quasar API.

This is the same cloud path used by the AlexxIT/YandexStation integration, but
without Home Assistant or an external server.  It needs a Yandex x-token stored in
``/root/.secrets/yandex-x-token`` (or ``YANDEX_X_TOKEN``).

Commands:
    text_action   — send text to Alice as if it were spoken (<= 100 chars).
    phrase_action — make the station say text (<= ~550 chars, default voice).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time

try:  # Keep core tests/imports usable in environments without requests.
    import requests
except ImportError:  # pragma: no cover - runtime dependency on the VPS
    requests = None

from ...core.text import chunk_text

BASE_URL = "https://iot.quasar.yandex.ru/m"
TOKEN_PATH = os.environ.get("YANDEX_X_TOKEN_PATH", "/root/.secrets/yandex-x-token")
SESSION_PATH = os.environ.get(
    "YANDEX_SESSION_PATH", "/root/.cache/matrix-alice/yandex-session.json"
)
STATION_ID = os.environ.get("YANDEX_STATION_DEVICE_ID", "")

MAX_COMMAND_LEN = 100
# One spoken phrase. Community reports say the cloud cuts longer ones at about
# 100 characters; `yandex test-speech` shows what your speaker does.
MAX_PHRASE_LEN = 100
SPEAK_CPS = 14.0
MIN_REQUEST_INTERVAL = 0.3
CSRF_URLS = (
    "https://yandex.ru/iot",
    "https://yandex.ru/quasar",
)
CSRF_RETRY_COOLDOWN = 5.0
_CSRF_RE = re.compile(r'"csrfToken2"\s*:\s*"([^"]+)"')

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


class YandexError(RuntimeError):
    pass


def read_token(path=TOKEN_PATH):
    env = os.environ.get("YANDEX_X_TOKEN", "").strip()
    if env:
        return env
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


class YandexQuasar:
    def __init__(
        self,
        token=None,
        station_id=STATION_ID,
        session_path=SESSION_PATH,
        token_path=TOKEN_PATH,
        phrase_limit=MAX_PHRASE_LEN,
    ):
        if requests is None:
            raise RuntimeError(
                "The 'requests' package is required for YandexQuasar"
            )
        self.token = (token or read_token(token_path)).strip()
        self.station_id = station_id
        self.phrase_limit = max(20, int(phrase_limit or MAX_PHRASE_LEN))
        self.session_path = session_path
        self.http = requests.Session()
        self.http.headers.update(
            {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}
        )
        self.csrf = None
        self._lock = threading.RLock()
        self._last_request = 0.0
        self._session_ready = False
        self._csrf_retry_after = 0.0
        self._device = None
        self._load_session()
        self._session_ready = bool(self.csrf or len(self.http.cookies))

    @property
    def available(self):
        return bool(self.token)

    # --- session cache ----------------------------------------------------

    def _load_session(self):
        try:
            with open(self.session_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return
        for item in data.get("cookies") or []:
            try:
                self.http.cookies.set(
                    item["name"],
                    item["value"],
                    domain=item.get("domain") or "",
                    path=item.get("path") or "/",
                )
            except (KeyError, TypeError):
                continue
        self.csrf = data.get("csrf")
        device = data.get("device")
        if isinstance(device, dict) and device.get("id"):
            self._device = {
                "id": device["id"],
                "item_type": device.get("item_type") or "device",
                "name": device.get("name") or "",
                "platform_id": device.get("platform_id") or "",
            }

    def _save_session(self):
        try:
            parent = os.path.dirname(self.session_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            cookies = [
                {
                    "name": c.name,
                    "value": c.value,
                    "domain": c.domain,
                    "path": c.path,
                }
                for c in self.http.cookies
            ]
            data = {"cookies": cookies, "csrf": self.csrf}
            if self._device:
                data["device"] = self._device
            tmp = self.session_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.session_path)
        except OSError:
            pass

    # --- auth -------------------------------------------------------------

    def _login_token(self):
        if not self.token:
            raise YandexError("Yandex x-token is not configured")
        try:
            resp = self.http.post(
                "https://mobileproxy.passport.yandex.net/1/bundle/auth/x_token/",
                data={"type": "x-token", "retpath": "https://www.yandex.ru"},
                headers={"Ya-Consumer-Authorization": f"OAuth {self.token}"},
                timeout=15,
            )
            data = resp.json()
        except Exception as exc:
            raise YandexError(f"x-token login failed: {exc}") from exc
        if not isinstance(data, dict) or data.get("status") != "ok":
            raise YandexError(f"x-token login rejected: {str(data)[:200]}")
        host = data.get("passport_host")
        track_id = data.get("track_id")
        if not host or not track_id:
            raise YandexError("x-token login returned no track_id")
        try:
            resp = self.http.get(
                f"{host}/auth/session/",
                params={"track_id": track_id},
                allow_redirects=False,
                timeout=15,
            )
        except Exception as exc:
            raise YandexError(f"passport session failed: {exc}") from exc
        location = resp.headers.get("Location", "")
        if resp.status_code not in (200, 302, 303) and "/auth/finish" not in location:
            raise YandexError(f"passport session rejected: {resp.status_code}")
        self.csrf = None
        self._session_ready = True
        self._csrf_retry_after = 0.0
        self._save_session()

    def _ensure_session(self, force=False):
        if force:
            self._login_token()
            return
        if self._session_ready:
            return
        if not len(self.http.cookies):
            self._login_token()
            return
        self._session_ready = True

    def _csrf_token(self, force=False):
        if self.csrf and not force:
            return self.csrf
        now = time.monotonic()
        if not force and now < self._csrf_retry_after:
            raise YandexError("could not obtain Yandex CSRF token")
        for url in CSRF_URLS:
            try:
                resp = self.http.get(url, timeout=6)
                if resp.status_code != 200:
                    continue
                raw = resp.content.decode("utf-8", errors="replace")
                token = ""
                match = _CSRF_RE.search(raw)
                if match:
                    token = match.group(1)
                else:
                    try:
                        data = resp.json()
                    except ValueError:
                        data = None
                    if isinstance(data, dict):
                        token = (
                            (data.get("storage") or {}).get("csrfToken2") or ""
                        )
                if not token:
                    continue
                self.csrf = token
                self._csrf_retry_after = 0.0
                self._save_session()
                return self.csrf
            except Exception:
                continue
        self._csrf_retry_after = time.monotonic() + CSRF_RETRY_COOLDOWN
        raise YandexError("could not obtain Yandex CSRF token")

    # --- HTTP -------------------------------------------------------------

    def _request(self, method, path, **kwargs):
        url = path if path.startswith("http") else BASE_URL + path
        with self._lock:
            self._ensure_session()
            wait = self._last_request + MIN_REQUEST_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            for attempt in range(3):
                headers = dict(kwargs.get("headers") or {})
                if method.upper() != "GET":
                    headers["x-csrf-token"] = self._csrf_token()
                resp = self.http.request(
                    method, url, headers=headers, timeout=15, **kwargs
                )
                self._last_request = time.monotonic()
                if resp.status_code == 401:
                    self._login_token()
                    continue
                if resp.status_code == 403:
                    self.csrf = None
                    if attempt == 0:
                        continue
                    self._login_token()
                    continue
                if resp.status_code != 200:
                    raise YandexError(
                        f"{method.upper()} {url} -> {resp.status_code}: {resp.text[:300]}"
                    )
                self._save_session()
                return resp
        raise YandexError(f"{method.upper()} {url} failed after retries")

    def devices(self):
        resp = self._request("GET", "/v3/user/devices")
        data = resp.json()
        if data.get("status") not in (None, "ok"):
            raise YandexError(f"devices error: {str(data)[:200]}")
        return data

    def find_station(self):
        with self._lock:
            if self._device:
                return self._device
            data = self.devices()
            candidates = []
            for house in data.get("households") or []:
                for device in house.get("all") or []:
                    qinfo = device.get("quasar_info") or {}
                    platform_id = qinfo.get("device_id") or ""
                    if platform_id:
                        candidates.append(device)
                    # With no station configured, take the first speaker.
                    wanted = (
                        self.station_id in (platform_id, device.get("id"))
                        if self.station_id
                        else bool(platform_id)
                    )
                    if wanted:
                        self._device = {
                            "id": device["id"],
                            "item_type": device.get("item_type") or "device",
                            "name": device.get("name") or "",
                            "platform_id": platform_id,
                        }
                        self._save_session()
                        return self._device
            names = ", ".join(
                f"{d.get('name') or '?'} ({d.get('id')})"
                for d in candidates[:10]
            )
            raise YandexError(
                f"station {self.station_id} not found; available: {names or 'none'}"
            )

    def warm(self):
        """Preload session, station id and CSRF in the background."""
        with self._lock:
            try:
                self._ensure_session()
            except Exception:
                pass
            try:
                self.find_station()
            except Exception:
                pass
            try:
                self._csrf_token()
            except Exception:
                pass

    def _server_action(self, instance, value):
        device = self.find_station()
        body = {
            "actions": [
                {
                    "type": "devices.capabilities.quasar.server_action",
                    "state": {"instance": instance, "value": value},
                }
            ]
        }
        resp = self._request(
            "POST",
            f"/user/{device['item_type']}s/{device['id']}/actions",
            json=body,
        )
        data = resp.json()
        if data.get("status") not in (None, "ok"):
            raise YandexError(f"server_action failed: {str(data)[:200]}")
        return data

    # --- public API -------------------------------------------------------

    def send_command(self, text):
        text = " ".join(str(text).split())
        if not text:
            raise ValueError("empty command")
        if len(text) > MAX_COMMAND_LEN:
            raise ValueError(
                f"command is longer than {MAX_COMMAND_LEN} chars ({len(text)})"
            )
        return self._server_action("text_action", text)

    def say(self, text, limit=None):
        """Speak ``text``, split into phrases the speaker will not cut."""
        parts = chunk_text(str(text), limit or self.phrase_limit)
        if not parts:
            return 0
        for i, part in enumerate(parts):
            self._server_action("phrase_action", part)
            if i < len(parts) - 1:
                time.sleep(len(part) / SPEAK_CPS + 1.5)
        return len(parts)
