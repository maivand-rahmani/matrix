"""Cross-channel profile linking service (Yandex <-> Telegram)."""

from __future__ import annotations

import time

from ...core.dialogue.models import SpokenReply
from ...core.identity import (
    LINK_CODE_LENGTH,
    LINK_CODE_TTL_SECONDS,
    STATUS_CONFLICT,
    STATUS_EXPIRED,
    STATUS_INVALID,
    STATUS_LINKED,
    STATUS_SAME_IDENTITY,
    STATUS_USED,
    IdentityProfile,
    LinkResult,
    channel_label,
    generate_link_code,
    normalize_identity,
    normalize_link_code,
    parse_identity_command,
)


class LinkService:
    """User-facing Russian linking workflow on top of IdentityStore."""

    def __init__(
        self,
        store,
        settings=None,
        now_fn=None,
        code_ttl=None,
        code_length=None,
        rng=None,
        on_linked=None,
    ):
        # Tolerate reversed (settings, store) construction order.
        if (
            settings is not None
            and not hasattr(store, "get_canonical_id")
            and hasattr(settings, "get_canonical_id")
        ):
            store, settings = settings, store
        self.store = store
        self.settings = settings
        self._now_fn = now_fn or time.time
        self.rng = rng
        self.on_linked = on_linked
        if code_ttl is None:
            code_ttl = (
                getattr(self.settings, "identity_link_ttl_seconds", None)
                or getattr(self.settings, "identity_code_ttl_sec", None)
                or getattr(self.settings, "identity_code_ttl", None)
                or LINK_CODE_TTL_SECONDS
            )
        try:
            self.code_ttl = float(code_ttl)
        except (TypeError, ValueError):
            self.code_ttl = float(LINK_CODE_TTL_SECONDS)
        if self.code_ttl <= 0:
            self.code_ttl = float(LINK_CODE_TTL_SECONDS)
        if code_length is None:
            code_length = getattr(
                self.settings, "identity_code_length", LINK_CODE_LENGTH
            )
        try:
            self.code_length = max(1, int(code_length or LINK_CODE_LENGTH))
        except (TypeError, ValueError):
            self.code_length = LINK_CODE_LENGTH

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings, "identity_enabled", True))

    # -- clock -----------------------------------------------------------

    def now(self) -> float:
        value = self._now_fn()
        if hasattr(value, "timestamp"):
            return float(value.timestamp())
        return float(value)

    # -- code creation ---------------------------------------------------

    def _new_code(self) -> str:
        for _ in range(100):
            code = generate_link_code(self.code_length, rng=self.rng)
            if self.store.get_code(code) is None:
                return code
        raise RuntimeError("Не удалось создать уникальный код привязки.")

    def create_code(self, user_id, channel=None) -> str:
        """Create a fresh single-use link code for the user's profile."""
        if not str(user_id or "").strip():
            raise ValueError("user_id is required to create a link code")
        if not self.enabled:
            return ""
        now = self.now()
        normalized_channel, key = normalize_identity(user_id, channel)
        canonical = self.store.get_canonical_id(key)
        if not canonical:
            canonical = self.store.link_identity(
                key,
                channel=normalized_channel,
                canonical_user_id=key,
                linked_at=now,
            )
        else:
            # Ensure an identity row exists for the code creator.
            if self.store.get_identity(key) is None:
                self.store.link_identity(
                    key,
                    channel=normalized_channel,
                    canonical_user_id=canonical,
                    linked_at=now,
                )
        # Only the most recent code should stay valid for this identity.
        self.store.delete_codes_for_identity(key)
        code = self._new_code()
        self.store.save_link_code(
            code,
            key,
            channel=normalized_channel,
            canonical_user_id=canonical,
            created_at=now,
            expires_at=now + self.code_ttl,
        )
        return code

    create_link_code = create_code

    # -- redeem / link ---------------------------------------------------

    @staticmethod
    def _result(ok: bool, status: str, canonical: str, message: str):
        return LinkResult(
            ok=ok, status=status, canonical_id=canonical, message=message
        )

    def link_identity(self, user_id, code, channel=None) -> LinkResult:
        """Redeem a one-time code from one channel to link both identities."""
        if not self.enabled:
            return self._result(
                False,
                STATUS_INVALID,
                "",
                "Привязка профилей отключена.",
            )
        normalized_channel, key = normalize_identity(user_id, channel)
        if not key:
            return self._result(
                False,
                STATUS_INVALID,
                "",
                "Не удалось определить пользователя.",
            )
        normalized_code = normalize_link_code(code)
        if normalized_code is None:
            return self._result(
                False,
                STATUS_INVALID,
                "",
                "Код должен состоять из 6 цифр.",
            )
        record = self.store.get_code(normalized_code)
        if record is None:
            return self._result(
                False,
                STATUS_INVALID,
                "",
                "Код не подошёл. Проверь цифры.",
            )
        now = self.now()
        if record.used_at is not None:
            return self._result(
                False,
                STATUS_USED,
                "",
                "Этот код уже использован. Запроси новый код привязки.",
            )
        if record.is_expired(now):
            return self._result(
                False,
                STATUS_EXPIRED,
                "",
                "Код истёк. Запроси новый код привязки.",
            )
        if key == record.user_id:
            return self._result(
                False,
                STATUS_SAME_IDENTITY,
                "",
                "Этот код создан в этом же канале. Назови его в другом канале.",
            )
        target = (
            self.store.get_canonical_id(record.user_id)
            or record.canonical_user_id
            or record.user_id
        )
        existing = self.store.get_canonical_id(key)
        if existing and existing != target:
            return self._result(
                False,
                STATUS_CONFLICT,
                existing,
                "Этот профиль уже привязан к другому профилю. "
                "Сначала отвяжи его.",
            )
        if not self.store.consume_code(normalized_code, now):
            return self._result(
                False,
                STATUS_USED,
                "",
                "Этот код уже использован. Запроси новый код привязки.",
            )
        # Ensure the code creator's canonical mapping exists, then link the
        # redeeming channel to the same canonical profile.
        if self.store.get_canonical_id(record.user_id) is None:
            self.store.link_identity(
                record.user_id,
                channel=record.channel,
                canonical_user_id=target,
                linked_at=now,
            )
        self.store.link_identity(
            key,
            channel=normalized_channel,
            canonical_user_id=target,
            linked_at=now,
        )
        old_canonical = existing or key
        if (
            old_canonical
            and old_canonical != target
            and callable(self.on_linked)
        ):
            try:
                self.on_linked(old_canonical, target)
            except Exception:
                pass
        return self._result(
            True,
            STATUS_LINKED,
            target,
            "Готово, профиль привязан.",
        )

    def verify_code(self, user_id, code, channel=None) -> LinkResult:
        return self.link_identity(user_id, code, channel)

    verify_and_link = verify_code
    redeem_code = verify_code
    link = link_identity
    verify = verify_code

    # -- unlink ----------------------------------------------------------

    def unlink(self, user_id, channel=None) -> bool:
        """Detach this channel identity from its canonical profile.

        If the caller is the canonical identity itself, every linked channel
        is detached so both channels split back into separate profiles.
        """
        if not self.enabled:
            return False
        _, key = normalize_identity(user_id, channel)
        if not key:
            return False
        record = self.store.get_identity(key)
        if record is not None and record.canonical_user_id == key:
            removed = self.store.unlink_canonical(key) > 0
        else:
            removed = self.store.unlink_identity(key)
        self.store.delete_codes_for_identity(key)
        return removed

    unlink_identity = unlink
    unlink_profile = unlink

    def unlink_all(self, user_id, channel=None) -> int:
        """Detach every channel identity belonging to the user's profile."""
        if not self.enabled:
            return 0
        canonical = self.resolve(user_id, channel)
        if not canonical:
            return 0
        return self.store.unlink_canonical(canonical)

    def adopt(self, old_id, new_id) -> bool:
        """Make ``new_id`` the id that replaces ``old_id``, moving its data once.

        Used when a channel starts sending a better id for the same person.
        """
        _, old = normalize_identity(old_id)
        _, new = normalize_identity(new_id)
        if not self.enabled or not old or not new or old == new:
            return False
        current = self.store.get_canonical_id(old) or old
        known = self.store.get_canonical_id(new)
        if current == new or known == current:
            return False
        if current != old:
            # The old id was already linked to another profile: join it.
            if known:
                return False
            self.store.link_identity(new, canonical_user_id=current, linked_at=self.now())
            return True
        target = known or new
        # Channels that were linked to the old id follow it.
        self.store.repoint_canonical(old, target)
        self.store.link_identity(old, canonical_user_id=target, linked_at=self.now())
        if callable(self.on_linked):
            try:
                self.on_linked(old, target)
            except Exception:
                pass
        return True

    # -- resolution ------------------------------------------------------

    def resolve(self, user_id, channel=None) -> str:
        """Return the canonical profile id (or the id itself if unlinked)."""
        if not user_id:
            return ""
        if not self.enabled:
            return str(user_id)
        _, key = normalize_identity(user_id, channel)
        if not key:
            return ""
        return self.store.get_canonical_id(key) or key

    resolve_canonical_id = resolve
    canonical_user_id = resolve

    def resolve_profile(self, user_id, channel=None) -> IdentityProfile:
        normalized_channel, key = normalize_identity(user_id, channel)
        canonical = self.resolve(key, normalized_channel)
        records = self.store.list_identities(canonical) if canonical else []
        return IdentityProfile(
            canonical_id=canonical,
            user_id=key,
            channel=normalized_channel if key else "",
            identities=tuple(records),
        )

    get_profile = resolve_profile

    def describe(self, user_id, channel=None) -> str:
        profile = self.resolve_profile(user_id, channel)
        if not profile.canonical_id:
            return "Не удалось определить профиль."
        labels = [
            channel_label(item)
            for item in profile.linked_channels
            if item
        ]
        if profile.linked and len(set(profile.linked_channels)) > 1:
            return "Профиль привязан: " + ", ".join(labels) + "."
        return (
            "Профиль не привязан. Скажи «код привязки» в одном канале "
            "и «привязать код» в другом."
        )

    # -- Russian command entry point ------------------------------------

    def handle(
        self,
        raw_command: str,
        normalized: str = "",
        user_id: str = "",
        channel=None,
    ) -> SpokenReply | None:
        if not self.enabled:
            return None
        command = parse_identity_command(raw_command, normalized)
        if command is None:
            return None
        action = command.get("action")
        if action == "create":
            if not str(user_id or "").strip():
                return SpokenReply(
                    "Не удалось определить пользователя.", end_session=False
                )
            try:
                code = self.create_code(user_id, channel)
            except Exception:
                return SpokenReply(
                    "Не получилось создать код привязки. Попробуй ещё раз.",
                    end_session=False,
                )
            minutes = max(1, int(round(self.code_ttl / 60.0)))
            return SpokenReply(
                f"Код привязки: {code}. Скажи его в другом канале: "
                f"«привязать {code}». Код действует {minutes} "
                f"{_minutes_word(minutes)}.",
                end_session=False,
            )
        if action == "link":
            result = self.link_identity(
                user_id, command.get("code"), channel
            )
            return SpokenReply(result.message, end_session=False)
        if action == "unlink":
            removed = self.unlink(user_id, channel)
            text = (
                "Готово, профиль отвязан."
                if removed
                else "Профиль и так не привязан."
            )
            return SpokenReply(text, end_session=False)
        if action == "profile":
            return SpokenReply(
                self.describe(user_id, channel), end_session=False
            )
        return None


def _minutes_word(minutes: int) -> str:
    n = abs(int(minutes))
    if n % 10 == 1 and n % 100 != 11:
        return "минуту"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "минуты"
    return "минут"


__all__ = ["LinkService", "IdentityProfile", "LinkResult"]
