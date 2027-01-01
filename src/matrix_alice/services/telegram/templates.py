"""Quick-task templates: built-in prompts plus per-user custom ones."""

from __future__ import annotations

BUILTIN_TEMPLATES: tuple[dict, ...] = (
    {
        "name": "проверь сервер",
        "title": "Проверь сервер",
        "text": "Проверь состояние основного сервера: диск, память, load, сервисы и последние ошибки.",
    },
    {
        "name": "покажи работы",
        "title": "Покажи работы",
        "text": "Покажи активные и недавние работы OpenCode.",
    },
    {
        "name": "утренняя сводка",
        "title": "Утренняя сводка",
        "text": "Сделай краткую утреннюю сводку: дела, напоминания, сервер и работы.",
    },
    {
        "name": "проверь бэкапы",
        "title": "Проверь бэкапы",
        "text": "Проверь последние бэкапы и их размеры.",
    },
    {
        "name": "статус системы",
        "title": "Статус системы",
        "text": "Покажи полный статус Matrix Alice: сервисы, OpenCode, Telegram, задачи и сервер.",
    },
)

_BUILTIN_BY_NAME = {item["name"]: item for item in BUILTIN_TEMPLATES}


def _norm(name) -> str:
    return " ".join(str(name or "").lower().replace("ё", "е").split())


class TemplateService:
    """Lists built-in and user templates and renders them with arguments."""

    def __init__(self, store=None):
        self.store = store

    def list(self, user_id) -> list[dict]:
        result = [dict(item, builtin=True) for item in BUILTIN_TEMPLATES]
        seen = {item["name"] for item in result}
        if self.store is not None:
            try:
                for row in self.store.list_templates(user_id):
                    name = _norm(row.get("name"))
                    if not name or name in seen:
                        continue
                    seen.add(name)
                    result.append(
                        {
                            "name": name,
                            "title": str(row.get("name") or name),
                            "text": str(row.get("text") or ""),
                            "builtin": False,
                        }
                    )
            except Exception:
                pass
        return result

    def get(self, user_id, name):
        key = _norm(name)
        if not key:
            return None
        if key in _BUILTIN_BY_NAME:
            return dict(_BUILTIN_BY_NAME[key], builtin=True)
        if self.store is not None:
            try:
                row = self.store.get_template(user_id, key)
            except Exception:
                row = None
            if row is not None:
                return {
                    "name": key,
                    "title": str(row.get("name") or key),
                    "text": str(row.get("text") or ""),
                    "builtin": False,
                }
        for item in self.list(user_id):
            if _norm(item["name"]) == key:
                return item
        return None

    def add(self, user_id, name, text) -> bool:
        key = _norm(name)
        if not key or not str(text or "").strip():
            return False
        if self.store is None:
            return False
        try:
            return bool(self.store.upsert_template(user_id, key, text))
        except Exception:
            return False

    def delete(self, user_id, name) -> bool:
        if self.store is None:
            return False
        try:
            return bool(self.store.delete_template(user_id, name))
        except Exception:
            return False

    def render(self, user_id, name, args="") -> str | None:
        item = self.get(user_id, name)
        if item is None:
            return None
        text = str(item["text"])
        extra = str(args or "").strip()
        if "{args}" in text:
            return text.replace("{args}", extra)
        if extra:
            return f"{text}\n\nДополнительно: {extra}"
        return text


__all__ = ["BUILTIN_TEMPLATES", "TemplateService"]
