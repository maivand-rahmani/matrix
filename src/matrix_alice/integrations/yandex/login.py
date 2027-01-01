"""One-time Yandex QR login for the direct Quasar API.

Gets a Yandex x-token (same flow as AlexxIT/YandexStation and alice-notify)
and saves it to a local file.  The token is never printed.

    python scripts/yandex_login.py --out /path/to/yandex-x-token
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

CLIENT_ID = "c0ebe342af7d48fbbbfcf2d2eedb8f9e"
CLIENT_SECRET = "ad0a908f0aa341a182a37ecd75bc319e"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
POLL_SECONDS = 3
POLL_TIMEOUT = 180

DEFAULT_CACHE_DIR = Path.home() / ".cache" / "matrix-alice"
DEFAULT_OUT = str(DEFAULT_CACHE_DIR / "yandex-x-token")
DEFAULT_QR = str(DEFAULT_CACHE_DIR / "yandex-login-qr.png")


def make_qr(link, path):
    try:
        import qrcode

        qrcode.make(link).save(path)
        return True
    except Exception as exc:
        print(f"Could not render QR ({exc}); use the link manually.")
        return False


def login(out_path, qr_path, no_open=False):
    try:
        import requests
    except ImportError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    try:
        # 1. CSRF token
        r = session.get("https://passport.yandex.ru/pwl-yandex", timeout=20)
        r.raise_for_status()
        m = re.search(r'__CSRF__ = "([^"]+)', r.text)
        if not m:
            print("Could not find passport CSRF token", file=sys.stderr)
            return 1
        auth_headers = {"X-CSRF-Token": m.group(1)}

        # 2. track_id
        r = session.post(
            "https://passport.yandex.ru/pwl-yandex/api/passport/auth/password/submit",
            json={"retpath": "https://passport.yandex.ru/"},
            headers=auth_headers,
            timeout=20,
        )
        r.raise_for_status()
        auth_json = r.json()
        if "track_id" not in auth_json:
            print(f"Unexpected password/submit response: {auth_json}", file=sys.stderr)
            return 1

        # 3. QR link
        r = session.post(
            "https://passport.yandex.ru/pwl-yandex/api/passport/auth/magic/code",
            data={
                "location_id": "0",
                "magic_track_id": auth_json["track_id"],
                "track_id": "",
            },
            headers=auth_headers,
            timeout=20,
        )
        r.raise_for_status()
        link = r.json().get("link")
        if not link:
            print(f"Could not get QR link: {r.json()}", file=sys.stderr)
            return 1

        qr_file = Path(qr_path)
        qr_file.parent.mkdir(parents=True, exist_ok=True)
        have_qr = make_qr(link, qr_file)
        print("QR_LINK=" + link)
        if have_qr:
            print("QR_FILE=" + str(qr_file))
            if not no_open and sys.platform == "darwin":
                try:
                    subprocess.run(["open", str(qr_file)], check=False)
                except Exception:
                    pass

        # 4. Wait for confirmation in the Yandex app
        deadline = time.time() + POLL_TIMEOUT
        status = {}
        while time.time() < deadline:
            r = session.post(
                "https://passport.yandex.ru/pwl-yandex/api/passport/auth/magic/code/status",
                json=auth_json,
                headers=auth_headers,
                timeout=20,
            )
            r.raise_for_status()
            status = r.json()
            if status.get("state") == "otp_auth_finished":
                break
            time.sleep(POLL_SECONDS)
        else:
            print("Timed out waiting for QR confirmation", file=sys.stderr)
            return 1

        # 5. Session cookies
        r = session.post(
            "https://passport.yandex.ru/pwl-yandex/api/passport/sessions/get_session",
            data={"track_id": status["trackId"]},
            headers=auth_headers,
            timeout=20,
        )
        r.raise_for_status()

        # 6. Cookies -> x-token
        cookies = "; ".join(
            f"{c.name}={c.value}"
            for c in session.cookies
            if (c.domain or "").endswith("yandex.ru")
        )
        r = session.post(
            "https://mobileproxy.passport.yandex.net/1/bundle/oauth/token_by_sessionid",
            data={"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET},
            headers={
                "Ya-Client-Host": "passport.yandex.ru",
                "Ya-Client-Cookie": cookies,
            },
            timeout=20,
        )
        r.raise_for_status()
        token = r.json().get("access_token")
        if not token:
            print(f"Could not obtain x-token: {r.json()}", file=sys.stderr)
            return 1

        # 7. Validate
        info = session.get(
            "https://mobileproxy.passport.yandex.net/1/bundle/account/short_info/?avatar_size=islands-300",
            headers={"Authorization": f"OAuth {token}"},
            timeout=20,
        ).json()
        display_login = (
            info.get("display_login") or info.get("display_name") or "?"
        )

        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(token, encoding="utf-8")
        os.chmod(out, 0o600)
        print(f"SUCCESS account={display_login} saved={out}")
        return 0
    except requests.exceptions.ConnectionError:
        print("error: could not reach passport.yandex.ru\n"
              "  try: check this computer's network, then run login again", file=sys.stderr)
        return 1
    except requests.exceptions.Timeout:
        print("error: passport.yandex.ru did not answer in time\n"
              "  try: run login again", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--out",
        default=DEFAULT_OUT,
        help="where to save the x-token",
    )
    parser.add_argument(
        "--qr",
        default=DEFAULT_QR,
        help="where to save the QR image",
    )
    parser.add_argument("--no-open", action="store_true", help="do not open the QR image")
    args = parser.parse_args(argv)
    return login(args.out, args.qr, args.no_open)


if __name__ == "__main__":
    raise SystemExit(main())
