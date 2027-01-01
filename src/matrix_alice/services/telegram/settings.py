"""Surface/chat/user aware agent and model settings with live validation."""

from __future__ import annotations

import time

from ...core.agent.model_policy import AgentModel, DirectModel
from ...core.telegram.settings import (
    SETTING_KEYS,
    SURFACES,
    normalize_surface,
    parse_agent_model_ref,
    parse_direct_model_ref,
    resolution_chain,
    validate_setting_value,
)
from ...observability import log

_SERVICE_AGENTS = {"compaction", "title", "summary"}
_MODEL_TTL_SECONDS = 45.0


class AgentSettingsError(RuntimeError):
    """A user-facing settings validation or availability error."""


def _lower(value) -> str:
    return str(value or "").strip().casefold()


def _variant_names(raw) -> list[str]:
    names: list[str] = []
    if isinstance(raw, dict):
        names = [str(key) for key in raw.keys()]
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, dict):
                name = item.get("name") or item.get("id") or item.get("value")
                if name:
                    names.append(str(name))
            elif item is not None:
                names.append(str(item))
    elif isinstance(raw, str) and raw.strip():
        names = [part.strip() for part in raw.split(",") if part.strip()]
    return names


class TelegramAgentSettingsService:
    """Caches live agent/model catalogs and resolves effective overrides."""

    def __init__(
        self,
        settings,
        opencode=None,
        store=None,
        registry=None,
        opencode_go=None,
        *,
        now_fn=time.time,
        cache_ttl: float = _MODEL_TTL_SECONDS,
    ):
        self.settings = settings
        self.opencode = opencode
        self.store = store
        self.registry = registry
        self.opencode_go = opencode_go
        self._now = now_fn
        self.cache_ttl = float(cache_ttl)
        self._agents_cache = None
        self._agents_at = 0.0
        self._models_cache = None
        self._models_at = 0.0
        self._direct_cache = None
        self._direct_at = 0.0

    # -- catalogs --------------------------------------------------------

    @property
    def _client(self):
        if self.opencode is not None:
            return self.opencode
        registry = self.registry
        client = getattr(registry, "_opencode", None)
        return client

    def _cached(self, cache_name, at_name, ttl, fetch, force=False):
        now = float(self._now())
        cached = getattr(self, cache_name)
        cached_at = float(getattr(self, at_name) or 0.0)
        if not force and cached is not None and (now - cached_at) < ttl:
            return cached
        data = fetch()
        setattr(self, cache_name, data)
        setattr(self, at_name, now)
        return data

    def list_agents(self, force: bool = False) -> list[dict]:
        def fetch():
            client = self._client
            method = getattr(client, "list_agents", None)
            if not callable(method):
                raise AgentSettingsError(
                    "OpenCode не поддерживает список агентов."
                )
            try:
                raw_items = method() or []
            except Exception as exc:
                log("agent list failed", repr(exc))
                raise AgentSettingsError(
                    "Не удалось получить список агентов из OpenCode."
                ) from exc
            agents = []
            for item in raw_items:
                if not isinstance(item, dict):
                    continue
                agent_id = str(item.get("id") or item.get("name") or "").strip()
                if not agent_id:
                    continue
                agents.append(
                    {
                        "id": agent_id,
                        "name": str(item.get("name") or agent_id).strip(),
                        "description": str(item.get("description") or "").strip(),
                        "hidden": bool(item.get("hidden")),
                        "mode": str(item.get("mode") or "").strip(),
                        "model": item.get("model"),
                    }
                )
            agents.sort(key=lambda item: item["id"].casefold())
            return agents

        return self._cached(
            "_agents_cache",
            "_agents_at",
            self.cache_ttl,
            fetch,
            force=force,
        )

    @staticmethod
    def _normalize_model(item) -> dict | None:
        if isinstance(item, str):
            raw = item.strip().strip("/")
            if "/" not in raw:
                return None
            provider, model = raw.split("/", 1)
            model_id = model
            name = raw
            mtype = "chat"
            variants = []
        elif isinstance(item, dict):
            provider = str(
                item.get("providerID")
                or item.get("provider")
                or item.get("providerId")
                or ""
            ).strip()
            model_id = str(
                item.get("modelID")
                or item.get("model")
                or item.get("modelId")
                or item.get("id")
                or ""
            ).strip()
            if "/" in model_id and not provider:
                provider, model_id = model_id.split("/", 1)
            name = str(item.get("name") or "").strip()
            mtype = str(item.get("type") or "chat").strip().lower()
            variants = _variant_names(item.get("variants"))
        else:
            return None
        if not provider or not model_id:
            return None
        key = f"{provider}/{model_id}"
        return {
            "provider": provider,
            "id": model_id,
            "modelID": model_id,
            "providerID": provider,
            "key": key,
            "name": name or key,
            "type": mtype,
            "variants": variants,
        }

    def list_models(self, force: bool = False) -> list[dict]:
        def fetch():
            client = self._client
            method = getattr(client, "list_models", None)
            if not callable(method):
                raise AgentSettingsError(
                    "OpenCode не поддерживает список моделей."
                )
            try:
                raw_items = method() or []
            except Exception as exc:
                log("model list failed", repr(exc))
                raise AgentSettingsError(
                    "Не удалось получить список моделей из OpenCode."
                ) from exc
            models = []
            seen = set()
            for item in raw_items:
                normalized = self._normalize_model(item)
                if normalized is None or normalized["key"] in seen:
                    continue
                seen.add(normalized["key"])
                models.append(normalized)
            models.sort(key=lambda item: (item["provider"].casefold(), item["id"].casefold()))
            return models

        return self._cached(
            "_models_cache",
            "_models_at",
            self.cache_ttl,
            fetch,
            force=force,
        )

    def list_direct_models(self, force: bool = False) -> list[dict]:
        def fetch():
            models = []
            seen = set()

            def add(item: dict) -> None:
                if not isinstance(item, dict):
                    return
                ident = str(item.get("id") or "").strip()
                if not ident or ident in seen:
                    return
                seen.add(ident)
                models.append(item)

            client = self.opencode_go
            method = getattr(client, "list_models", None)
            if callable(method):
                try:
                    raw = method() or []
                except Exception as exc:
                    log("direct model list failed", repr(exc))
                    raw = []
                for item in raw:
                    add(self._normalize_model(item))
            if not models:
                # Offline fallback: configured OpenCode Go models.
                for name in (
                    getattr(self.settings, "opencode_go_model", ""),
                    getattr(self.settings, "direct_deep_model", ""),
                    getattr(self.settings, "direct_fallback_model", ""),
                ):
                    value = str(name or "").strip()
                    if value:
                        add(
                            {
                                "provider": "opencode-go",
                                "id": value,
                                "modelID": value,
                                "providerID": "opencode-go",
                                "key": value,
                                "name": value,
                                "type": "chat",
                                "variants": [
                                    v
                                    for v in (
                                        str(
                                            getattr(
                                                self.settings,
                                                "direct_reasoning_effort",
                                                "",
                                            )
                                            or ""
                                        ),
                                        str(
                                            getattr(
                                                self.settings,
                                                "direct_deep_reasoning_effort",
                                                "",
                                            )
                                            or ""
                                        ),
                                    )
                                    if v
                                ],
                            }
                        )
            # The same OpenCode Go subscription serves the direct path; its
            # OpenCode provider catalog is the full list of available models.
            try:
                catalog = self.list_models()
            except Exception:
                catalog = []
            for item in catalog:
                if not isinstance(item, dict):
                    continue
                if _lower(item.get("provider")) != "opencode-go":
                    continue
                ident = str(item.get("id") or "").strip()
                if not ident or ident in seen:
                    continue
                seen.add(ident)
                variants = item.get("variants") or []
                if isinstance(variants, dict):
                    variants = list(variants)
                models.append(
                    {
                        "provider": "opencode-go",
                        "id": ident,
                        "modelID": ident,
                        "providerID": "opencode-go",
                        "key": "opencode-go/" + ident,
                        "name": str(item.get("name") or ident),
                        "type": "chat",
                        "variants": [str(v) for v in variants if str(v).strip()],
                    }
                )
            return models

        return self._cached(
            "_direct_cache",
            "_direct_at",
            self.cache_ttl,
            fetch,
            force=force,
        )

    # -- validation ------------------------------------------------------

    @staticmethod
    def is_service_agent(agent) -> bool:
        if not isinstance(agent, dict):
            return False
        return bool(
            agent.get("hidden")
            or str(agent.get("id") or "").casefold() in _SERVICE_AGENTS
        )

    def find_agents(self, query="", *, include_hidden=False) -> list[dict]:
        agents = self.list_agents()
        needle = _lower(query)
        matches = []
        for agent in agents:
            if not include_hidden and self.is_service_agent(agent):
                continue
            haystack = f"{agent['id']} {agent['name']} {agent['description']}".casefold()
            if needle and needle not in haystack:
                continue
            matches.append(agent)
        return matches

    def validate_agent(self, agent_id, *, allow_hidden=False) -> str:
        wanted = _lower(agent_id)
        if not wanted:
            raise AgentSettingsError("Укажите id агента: /agent set <id>.")
        agents = self.list_agents()
        for agent in agents:
            if _lower(agent["id"]) == wanted:
                if self.is_service_agent(agent) and not allow_hidden:
                    raise AgentSettingsError(
                        f"Агент {agent['id']} служебный и скрыт. "
                        "Укажите --force, если действительно нужно."
                    )
                return agent["id"]
        similar = [
            agent["id"]
            for agent in agents
            if wanted in _lower(agent["id"])
        ][:5]
        hint = (
            " Похожие: " + ", ".join(similar) + "."
            if similar
            else " Список: /agent list."
        )
        raise AgentSettingsError(f"Агент «{agent_id}» не найден.{hint}")

    def find_models(self, query="", *, provider="", kind="all") -> list[dict]:
        if kind == "direct":
            models = self.list_direct_models()
        else:
            models = self.list_models()
        needle = _lower(query)
        provider_needle = _lower(provider)
        matches = []
        for model in models:
            if kind != "direct" and model.get("type") not in ("", "chat", "all"):
                continue
            if provider_needle and _lower(model["provider"]) != provider_needle:
                continue
            haystack = f"{model['key']} {model.get('name', '')}".casefold()
            if needle and needle not in haystack:
                continue
            matches.append(model)
        return matches

    def validate_agent_model(self, value) -> AgentModel:
        try:
            ref = parse_agent_model_ref(value)
        except ValueError as exc:
            raise AgentSettingsError(str(exc)) from exc
        models = self.list_models()
        exact = None
        for model in models:
            if (
                _lower(model["provider"]) == _lower(ref.provider)
                and _lower(model["id"]) == _lower(ref.model)
            ):
                exact = model
                break
        if exact is None:
            candidates = [
                m["key"]
                for m in models
                if _lower(ref.model) in _lower(m["id"])
            ][:5]
            if not candidates:
                candidates = [
                    m["key"]
                    for m in models
                    if _lower(ref.provider) == _lower(m["provider"])
                ][:5]
            hint = (
                " Похожие: " + ", ".join(candidates) + "."
                if candidates
                else " Список: /model list."
            )
            raise AgentSettingsError(
                f"Модель {ref.key} не найдена в OpenCode.{hint}"
            )
        variants = exact.get("variants") or []
        variant = ref.variant
        if variant and variants:
            matched = next(
                (v for v in variants if _lower(v) == _lower(variant)),
                None,
            )
            if matched is None:
                raise AgentSettingsError(
                    f"У модели {exact['key']} нет варианта «{variant}». "
                    f"Доступно: {', '.join(variants)}."
                )
            variant = matched
        elif not variant and variants:
            variant = ""
        return AgentModel(
            provider=exact["provider"],
            model=exact["id"],
            variant=variant,
        )

    def validate_direct_model(self, value) -> DirectModel:
        try:
            ref = parse_direct_model_ref(value)
        except ValueError as exc:
            raise AgentSettingsError(str(exc)) from exc
        models = self.list_direct_models()
        if models:
            exact = next(
                (
                    m
                    for m in models
                    if _lower(m["id"]) == _lower(ref.model)
                    or _lower(m["key"]) == _lower(ref.model)
                ),
                None,
            )
            if exact is None:
                keys = [m["id"] for m in models][:8]
                raise AgentSettingsError(
                    f"Модель прямого ответа {ref.model} недоступна. "
                    f"Доступно: {', '.join(keys)}."
                )
            ref = DirectModel(exact["id"], ref.reasoning_effort)
        return ref

    def validate_agent_name(self, agent_id, *, allow_hidden=False) -> str:
        return self.validate_agent(agent_id, allow_hidden=allow_hidden)

    # -- effective values ------------------------------------------------

    def _global_value(self, key: str):
        if key == "agent":
            return str(getattr(self.settings, "opencode_agent", "") or "").strip()
        if key == "agent_model":
            provider = str(
                getattr(self.settings, "agent_model_provider", "") or ""
            ).strip()
            model = str(
                getattr(self.settings, "agent_model_standard", "") or ""
            ).strip()
            variant = str(
                getattr(self.settings, "agent_variant_standard", "") or ""
            ).strip()
            if provider and model:
                return AgentModel(provider, model, variant).key
            return ""
        if key == "direct_model":
            model = str(
                getattr(self.settings, "opencode_go_model", "") or ""
            ).strip()
            effort = str(
                getattr(self.settings, "direct_reasoning_effort", "") or ""
            ).strip()
            if model:
                return DirectModel(model, effort).key
            return ""
        if key == "response_style":
            return ""
        if key == "notify":
            return "1"
        if key == "voice_replies":
            return str(
                getattr(self.settings, "telegram_voice_replies_default", "off")
                or "off"
            )
        return ""

    def effective_setting(
        self, key, *, surface="telegram_text", chat_id="", user_id=""
    ) -> tuple[str, str]:
        key = str(key or "").strip()
        surf = normalize_surface(surface)
        if self.store is not None:
            for scope_type, scope_id, scope_surface in resolution_chain(
                surf, chat_id=chat_id, user_id=user_id
            ):
                try:
                    value = self.store.get_setting(
                        scope_type, scope_id, scope_surface, key
                    )
                except Exception:
                    value = None
                if value is not None:
                    if scope_type == "chat":
                        source = f"chat:{scope_id}"
                    elif scope_type == "channel":
                        source = f"channel:{scope_surface}"
                    else:
                        source = f"user:{scope_id}"
                    return str(value), source
        return str(self._global_value(key) or ""), "global"

    def effective(self, key, *, surface, chat_id="", user_id=""):
        value, source = self.effective_setting(
            key, surface=surface, chat_id=chat_id, user_id=user_id
        )
        return {"key": key, "value": value, "source": source}

    def snapshot(self, *, surface, chat_id="", user_id="") -> dict:
        result = {}
        for key in SETTING_KEYS:
            value, source = self.effective_setting(
                key, surface=surface, chat_id=chat_id, user_id=user_id
            )
            result[key] = {
                "value": value,
                "source": source,
                "global": self._global_value(key),
            }
        return result

    # -- writes ----------------------------------------------------------

    def _scope_target(
        self, *, scope, surface, chat_id, user_id
    ) -> tuple[str, str, str]:
        surf = normalize_surface(surface)
        scope = str(scope or "").strip().lower()
        if scope in ("", "chat"):
            if chat_id:
                return "chat", str(chat_id), surf
            if scope == "chat" and not chat_id:
                raise AgentSettingsError(
                    "Настройка чата недоступна без chat_id."
                )
        if scope == "channel":
            return "channel", surf, surf
        if scope == "user":
            if not user_id:
                raise AgentSettingsError("Нет пользователя для настройки.")
            return "user", str(user_id), surf
        raise AgentSettingsError(f"Неизвестная область настройки: {scope}")

    def set_setting(
        self,
        key,
        value,
        *,
        surface="telegram_text",
        chat_id="",
        user_id="",
        scope="chat",
        updated_by="",
        validate=True,
    ) -> str:
        if self.store is None:
            raise AgentSettingsError(
                "Хранилище недоступно: не могу сохранить настройку."
            )
        key = str(key or "").strip().lower()
        if key not in SETTING_KEYS:
            raise AgentSettingsError(f"Неизвестная настройка: {key}")
        try:
            normalized = self._validate_value(key, value, validate=validate)
        except AgentSettingsError:
            raise
        except ValueError as exc:
            raise AgentSettingsError(str(exc)) from exc
        scope_type, scope_id, surf = self._scope_target(
            scope=scope,
            surface=surface,
            chat_id=chat_id,
            user_id=user_id,
        )
        self.store.set_setting(
            scope_type,
            scope_id,
            surf,
            key,
            normalized,
            updated_by=updated_by,
        )
        return normalized

    def _validate_value(self, key, value, *, validate=True) -> str:
        if key == "agent":
            if validate:
                return self.validate_agent(value)
            return validate_setting_value("agent", value)
        if key == "agent_model":
            if validate:
                return self.validate_agent_model(value).key
            return validate_setting_value("agent_model", value)
        if key == "direct_model":
            if validate:
                return self.validate_direct_model(value).key
            return validate_setting_value("direct_model", value)
        return validate_setting_value(key, value)

    def reset_setting(
        self,
        key,
        *,
        surface="telegram_text",
        chat_id="",
        user_id="",
        scope="chat",
    ) -> bool:
        if self.store is None:
            raise AgentSettingsError("Хранилище недоступно.")
        key = str(key or "").strip().lower()
        if key not in SETTING_KEYS:
            raise AgentSettingsError(f"Неизвестная настройка: {key}")
        scope_type, scope_id, surf = self._scope_target(
            scope=scope,
            surface=surface,
            chat_id=chat_id,
            user_id=user_id,
        )
        return self.store.delete_setting(scope_type, scope_id, surf, key)

    # -- state/session application --------------------------------------

    def apply_to_state(self, st) -> dict:
        """Resolve effective overrides onto a UserState object."""
        surface = getattr(st, "surface", "") or (
            "telegram_text"
            if str(getattr(st, "transport", "") or "").lower()
            in ("telegram", "tg")
            else "yandex_voice"
        )
        chat_id = str(getattr(st, "chat_id", "") or "")
        user_id = str(
            getattr(st, "canonical_user_id", "")
            or getattr(st, "user_id", "")
            or ""
        )
        applied = {}
        agent_value, agent_source = self.effective_setting(
            "agent", surface=surface, chat_id=chat_id, user_id=user_id
        )
        st.agent_override = agent_value or ""
        applied["agent"] = (agent_value, agent_source)

        model_value, model_source = self.effective_setting(
            "agent_model", surface=surface, chat_id=chat_id, user_id=user_id
        )
        try:
            st.agent_model_override = (
                parse_agent_model_ref(model_value) if model_value else None
            )
        except ValueError:
            st.agent_model_override = None
        applied["agent_model"] = (model_value, model_source)

        direct_value, direct_source = self.effective_setting(
            "direct_model", surface=surface, chat_id=chat_id, user_id=user_id
        )
        try:
            st.direct_model_override = (
                parse_direct_model_ref(direct_value) if direct_value else None
            )
        except ValueError:
            st.direct_model_override = None
        applied["direct_model"] = (direct_value, direct_source)

        style_value, style_source = self.effective_setting(
            "response_style", surface=surface, chat_id=chat_id, user_id=user_id
        )
        if style_source == "global":
            style_value = ""
        st.response_style_override = style_value
        applied["response_style"] = (style_value, style_source)

        notify_value, notify_source = self.effective_setting(
            "notify", surface=surface, chat_id=chat_id, user_id=user_id
        )
        st.notify_override = notify_value
        st.notify_source = notify_source
        voice_value, voice_source = self.effective_setting(
            "voice_replies", surface=surface, chat_id=chat_id, user_id=user_id
        )
        st.voice_replies_override = voice_value
        st.voice_replies_source = voice_source
        st.effective_settings = applied
        return applied

    def apply_to_session(self, st, key, value=None) -> dict:
        """Apply a changed model/agent to the user's active OpenCode session."""
        key = str(key or "").strip().lower()
        if getattr(st, "busy", False):
            return {
                "applied": False,
                "deferred": True,
                "message": "Применю к следующей задаче — сейчас выполняется текущая.",
            }
        sid = getattr(st, "oc_session", None)
        if not sid:
            return {
                "applied": False,
                "deferred": True,
                "message": "Будет применено к следующей задаче (активной сессии нет).",
            }
        if key == "agent_model":
            if value is None:
                value = getattr(st, "agent_model_override", None)
            model = value if isinstance(value, AgentModel) else None
            if model is None and value:
                try:
                    model = parse_agent_model_ref(value)
                except ValueError:
                    model = None
            if model is None:
                return {
                    "applied": False,
                    "deferred": True,
                    "message": "Модель будет применена к следующей задаче.",
                }
            set_model = getattr(self.opencode, "set_model", None)
            ok = False
            if callable(set_model):
                try:
                    ok = bool(set_model(sid, model))
                except Exception as exc:
                    log("active session model switch failed", repr(exc))
                    ok = False
            if ok:
                st.oc_model_key = model.key
                return {
                    "applied": True,
                    "deferred": False,
                    "message": "Применено к текущей сессии.",
                }
            return {
                "applied": False,
                "deferred": True,
                "message": "Не удалось переключить модель текущей сессии; применится к следующей задаче.",
            }
        if key == "agent":
            agent_id = str(value or getattr(st, "agent_override", "") or "").strip()
            if not agent_id:
                return {
                    "applied": False,
                    "deferred": True,
                    "message": "Агент будет применён к следующей задаче.",
                }
            set_agent = getattr(self.opencode, "set_agent", None)
            ok = False
            if callable(set_agent):
                try:
                    ok = bool(set_agent(sid, agent_id))
                except Exception as exc:
                    log("active session agent switch failed", repr(exc))
                    ok = False
            if ok and self._session_agent_matches(sid, agent_id):
                st.oc_agent_key = agent_id
                return {
                    "applied": True,
                    "deferred": False,
                    "message": "Применено к текущей сессии.",
                }
            # Switching agent on an existing session is unsupported or
            # verification failed: rotate the session for the next task.
            try:
                st.drop_session(delete=True)
            except Exception:
                pass
            return {
                "applied": False,
                "deferred": False,
                "rotated": True,
                "message": "Текущая сессия сброшена: новый агент начнёт работу в новой сессии.",
            }
        return {
            "applied": False,
            "deferred": True,
            "message": "Сохранено, применится к следующей задаче.",
        }

    def _session_agent_matches(self, session_id, agent_id) -> bool:
        get_session = getattr(self.opencode, "get_session", None)
        if not callable(get_session):
            return True
        try:
            info = get_session(session_id) or {}
        except Exception:
            return True
        current = info.get("agent") if isinstance(info, dict) else None
        if isinstance(current, dict):
            current = current.get("id") or current.get("name")
        if current is None:
            return True
        return _lower(current) == _lower(agent_id)


__all__ = ["AgentSettingsError", "TelegramAgentSettingsService"]
