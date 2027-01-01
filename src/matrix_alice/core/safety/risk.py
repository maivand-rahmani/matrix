"""Deterministic lexical risk policy for destructive commands.

Pure text evaluation (no I/O, no network): matches medium-broad Russian and
English phrases for destructive or service-affecting operations while keeping
ordinary read-only requests and personal reminders/notes safe.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class RiskAssessment:
    risky: bool
    reason: str = ""
    matches: tuple[str, ...] = ()


# Optional filler words between a Russian verb and its object, e.g.
# "удали все старые файлы на сервере".
_RU_FILLER = (
    r"(?:(?:все|всех|всю|этот|эту|эти|старые|старый|на|с|из|в|по|же|"
    r"пожалуйста|срочно|просто|сейчас|прямо|немедленно|нафиг|нахрен|"
    r"сервере|диске|папке|каталоге|системе|хосте)\s+){0,3}"
)

_DELETE_VERB = r"\bудал(?:и|ите|ить|яй|яйте)\b\s+"

DANGEROUS_RULES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    # --- file deletion / formatting ---
    (
        re.compile(r"\brm\s+-[a-z]*[rf]", re.IGNORECASE),
        "удаление файлов",
        "удаление файлов командой rm",
    ),
    (
        re.compile(r"\bmkfs\b", re.IGNORECASE),
        "форматирование диска",
        "форматирование файловой системы",
    ),
    (
        re.compile(r"\bdd\s+if=", re.IGNORECASE),
        "запись на диск",
        "прямая запись на диск командой dd",
    ),
    (
        re.compile(r"\bshred\b", re.IGNORECASE),
        "удаление файлов",
        "безвозвратное удаление файлов",
    ),
    (
        re.compile(r"\bформатни(?:те)?\b", re.IGNORECASE),
        "форматирование диска",
        "форматирование диска",
    ),
    (
        re.compile(r"\bотформатируй(?:те)?\b", re.IGNORECASE),
        "форматирование диска",
        "форматирование диска",
    ),
    (
        re.compile(
            _DELETE_VERB + _RU_FILLER + r"(?:файл|папк|каталог|диск|том)\w*",
            re.IGNORECASE,
        ),
        "удаление файлов",
        "удаление файлов, папок или дисков",
    ),
    (
        re.compile(
            _DELETE_VERB + _RU_FILLER + r"(?:все|нафиг|нахрен)\b",
            re.IGNORECASE,
        ),
        "удаление файлов",
        "удаление всех файлов или данных",
    ),
    # --- data deletion ---
    (
        re.compile(
            _DELETE_VERB + _RU_FILLER + r"(?:баз|данн|лог)\w*",
            re.IGNORECASE,
        ),
        "удаление данных",
        "удаление базы данных или данных",
    ),
    (
        re.compile(
            _DELETE_VERB + _RU_FILLER + r"(?:контейнер|сервис|сервер)\w*",
            re.IGNORECASE,
        ),
        "удаление сервисов",
        "удаление сервиса, контейнера или сервера",
    ),
    (
        re.compile(r"\b(?:сотр|стер)(?:еть|и|ите|ет)\b", re.IGNORECASE),
        "удаление данных",
        "стирание данных",
    ),
    (
        re.compile(r"\bуничтож(?:ь|ить|ите|ает|аем)\b", re.IGNORECASE),
        "удаление данных",
        "уничтожение данных",
    ),
    (
        re.compile(
            r"\bочист(?:и|ите|ить)\b\s+"
            + _RU_FILLER
            + r"(?:диск|систем|все|данн|файл|лог)\w*",
            re.IGNORECASE,
        ),
        "удаление данных",
        "очистка диска или данных",
    ),
    # --- reboot / shutdown / power ---
    (
        re.compile(r"\b(?:reboot|shutdown|poweroff|halt)\b", re.IGNORECASE),
        "перезагрузка или выключение",
        "перезагрузка или выключение сервера",
    ),
    (
        re.compile(r"\bперезагруз(?:и|ите|ить)\b", re.IGNORECASE),
        "перезагрузка или выключение",
        "перезагрузка сервера",
    ),
    (
        re.compile(
            r"\b(?:выключ|отключ|останов)(?:и|ите|ить)\s+"
            r"(?:сервер|компьютер|систему|пк|пи)\b",
            re.IGNORECASE,
        ),
        "перезагрузка или выключение",
        "выключение или остановка сервера",
    ),
    (
        re.compile(r"\bзаверш(?:и|ите|ить)\s+работу\b", re.IGNORECASE),
        "перезагрузка или выключение",
        "завершение работы сервера",
    ),
    # --- services / containers ---
    (
        re.compile(
            r"\bsystemctl\s+(?:stop|restart|disable|mask)\b",
            re.IGNORECASE,
        ),
        "управление сервисами",
        "остановка или перезапуск системных сервисов",
    ),
    (
        re.compile(
            r"\b(?:останов|перезапуст|удал)(?:и|ите|ить)\s+"
            r"(?:сервис|служб)\w*",
            re.IGNORECASE,
        ),
        "управление сервисами",
        "остановка или перезапуск сервиса",
    ),
    (
        re.compile(
            r"\b(?:останов|перезапуст|удал)(?:и|ите|ить)\s+контейнер\w*",
            re.IGNORECASE,
        ),
        "управление контейнерами",
        "удаление или остановка контейнера",
    ),
    (
        re.compile(
            r"\bdocker\s+(?:rm|rmi|system\s+prune|volume\s+rm|"
            r"compose\s+down)\b",
            re.IGNORECASE,
        ),
        "управление контейнерами",
        "удаление контейнеров или образов Docker",
    ),
    (
        re.compile(
            r"\bсброс(?:ь|ить|ьте)\b\s+"
            + _RU_FILLER
            + r"(?:конфиг|настройк)\w*",
            re.IGNORECASE,
        ),
        "сброс настроек",
        "сброс конфигурации или настроек",
    ),
    # --- data ---
    (
        re.compile(r"\bdrop\s+(?:database|table)\b", re.IGNORECASE),
        "удаление данных",
        "удаление таблицы или базы данных SQL",
    ),
    (
        re.compile(r"\btruncate\b", re.IGNORECASE),
        "удаление данных",
        "очистка таблицы или файла",
    ),
    (
        re.compile(r"\bперезапиш(?:и|ите|ет)\b", re.IGNORECASE),
        "перезапись данных",
        "перезапись файлов или данных",
    ),
    (
        re.compile(r"\bперезапис(?:ать|ыва\w*)\b", re.IGNORECASE),
        "перезапись данных",
        "перезапись файлов или данных",
    ),
    # --- security / permissions ---
    (
        re.compile(r"\bchmod\s+-r\b", re.IGNORECASE),
        "изменение прав доступа",
        "рекурсивное изменение прав доступа",
    ),
    (
        re.compile(r"\bchown\s+-r\b", re.IGNORECASE),
        "изменение прав доступа",
        "рекурсивное изменение владельца файлов",
    ),
    (
        re.compile(r"\bufw\s+disable\b", re.IGNORECASE),
        "отключение firewall",
        "отключение межсетевого экрана ufw",
    ),
    (
        re.compile(r"\biptables\s+-f\b", re.IGNORECASE),
        "отключение firewall",
        "сброс правил iptables",
    ),
    (
        re.compile(
            r"\bотключ(?:и|ите|ить)\s+(?:firewall|файрвол)\w*",
            re.IGNORECASE,
        ),
        "отключение firewall",
        "отключение firewall",
    ),
)

# A command that starts like this only stores text for later, so the words in
# it are content and not an order ("напомни перезагрузить сервер").
_NOTE_TAKING_RE = re.compile(
    r"^\W*(?:напомни|запомни|запиши\s+заметку|новая\s+заметка|сохрани\s+заметку|"
    r"добавь\s+(?:в\s+список|задачу|напоминание|заметку))"
)

# Deleting or stopping personal items is harmless: "удали напоминание".
_PERSONAL_OBJECT_RE = re.compile(
    r"\b(?:удал|отмен|убер|останов|очист|сброс|стер|сотр|перезапиш|перезапис)\w*\s+(?:(?:все|всю|мои|эту|это)\s+)?"
    r"(?:напоминани\w*|заметк\w*|задач\w*|список\s+дел|из\s+списка\s+дел\s+\w+)"
)


def evaluate_risk(command: str) -> RiskAssessment:
    """Evaluate a command against the deterministic dangerous-command rules."""
    text = (command or "").lower().replace("ё", "е")
    if not text.strip() or _NOTE_TAKING_RE.search(text):
        return RiskAssessment(False)
    text = _PERSONAL_OBJECT_RE.sub(" ", text)
    labels: list[str] = []
    reasons: list[str] = []
    for pattern, label, reason in DANGEROUS_RULES:
        if pattern.search(text):
            if label not in labels:
                labels.append(label)
            if reason not in reasons:
                reasons.append(reason)
    if not labels:
        return RiskAssessment(False)
    return RiskAssessment(True, "; ".join(reasons), tuple(labels))
