import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from matrix_alice.core.planning import (
    next_occurrence,
    parse_day_range,
    parse_event,
    parse_reminder,
)

TZ = "Europe/Moscow"
NOW_DT = datetime(2026, 12, 29, 10, 0, tzinfo=ZoneInfo(TZ))
NOW = NOW_DT.timestamp()


def ts(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(TZ)).timestamp()


class ScheduleTests(unittest.TestCase):
    def test_relative_minutes(self):
        parsed = parse_reminder("напомни через 5 минут позвонить маме", NOW)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.kind, "once")
        self.assertAlmostEqual(parsed.run_at, NOW + 300)
        self.assertEqual(parsed.text, "позвонить маме")
        self.assertEqual(parsed.action_kind, "notify")

    def test_relative_hours_and_minutes(self):
        parsed = parse_reminder(
            "напомни через 2 часа 30 минут выключить плиту", NOW
        )
        self.assertAlmostEqual(parsed.run_at, NOW + 9000)
        self.assertEqual(parsed.text, "выключить плиту")

    def test_relative_hour_half_hour_and_day(self):
        hour = parse_reminder("через час позвонить", NOW)
        self.assertAlmostEqual(hour.run_at, NOW + 3600)
        self.assertEqual(hour.text, "позвонить")

        half = parse_reminder("напомни через полчаса проверить духовку", NOW)
        self.assertAlmostEqual(half.run_at, NOW + 1800)
        self.assertEqual(half.text, "проверить духовку")
        self.assertEqual(half.action_kind, "agent")

        day = parse_reminder("напомни через 1 день оплатить интернет", NOW)
        self.assertAlmostEqual(day.run_at, NOW + 86400)
        self.assertEqual(day.text, "оплатить интернет")

    def test_fixed_time_passed_moves_to_tomorrow(self):
        parsed = parse_reminder("напомни в 8:30 позвонить маме", NOW)
        self.assertAlmostEqual(parsed.run_at, ts(2026, 12, 30, 8, 30))
        self.assertEqual(parsed.text, "позвонить маме")
        self.assertEqual(parsed.time_of_day, "08:30")
        self.assertEqual(parsed.kind, "once")

    def test_time_with_space_and_default_text(self):
        parsed = parse_reminder("напомни в 8 30 позвонить", NOW)
        self.assertAlmostEqual(parsed.run_at, ts(2026, 12, 30, 8, 30))
        self.assertEqual(parsed.text, "позвонить")

        empty = parse_reminder("напомни в 8:30", NOW)
        self.assertEqual(empty.text, "Напоминание")

    def test_evening_period_today(self):
        parsed = parse_reminder("напомни в 8 вечера выключить свет", NOW)
        self.assertAlmostEqual(parsed.run_at, ts(2026, 12, 29, 20, 0))
        self.assertEqual(parsed.text, "выключить свет")
        self.assertEqual(parsed.time_of_day, "20:00")

    def test_tomorrow_and_today_phrases(self):
        parsed = parse_reminder("напомни завтра в 9 позвонить врачу", NOW)
        self.assertAlmostEqual(parsed.run_at, ts(2026, 12, 30, 9, 0))
        self.assertEqual(parsed.text, "позвонить врачу")

        parsed = parse_reminder("напомни сегодня в 18:00 забрать посылку", NOW)
        self.assertAlmostEqual(parsed.run_at, ts(2026, 12, 29, 18, 0))
        self.assertEqual(parsed.text, "забрать посылку")

    def test_daily_morning_digest(self):
        parsed = parse_reminder("каждое утро в 8 утренняя сводка", NOW)
        self.assertEqual(parsed.kind, "daily")
        self.assertEqual(parsed.weekdays, ())
        self.assertEqual(parsed.time_of_day, "08:00")
        self.assertAlmostEqual(parsed.run_at, ts(2026, 12, 30, 8, 0))
        self.assertEqual(parsed.text, "утренняя сводка")
        self.assertEqual(parsed.action_kind, "digest")

    def test_daily_variants(self):
        day = parse_reminder("каждый день в 7:30 принять лекарство", NOW)
        self.assertEqual(day.kind, "daily")
        self.assertAlmostEqual(day.run_at, ts(2026, 12, 30, 7, 30))
        self.assertEqual(day.text, "принять лекарство")

        evening = parse_reminder("каждый вечер в 20 выключить свет", NOW)
        self.assertEqual(evening.kind, "daily")
        self.assertAlmostEqual(evening.run_at, ts(2026, 12, 29, 20, 0))

    def test_weekly_friday_agent(self):
        parsed = parse_reminder("каждую пятницу в 18 проверить сервер", NOW)
        self.assertEqual(parsed.kind, "weekly")
        self.assertEqual(parsed.weekdays, (4,))
        self.assertEqual(parsed.text, "проверить сервер")
        self.assertEqual(parsed.action_kind, "agent")
        self.assertAlmostEqual(parsed.run_at, ts(2027, 1, 1, 18, 0))

    def test_weekdays(self):
        parsed = parse_reminder("по будням в 9 зарядка", NOW)
        self.assertEqual(parsed.kind, "weekdays")
        self.assertEqual(parsed.weekdays, (0, 1, 2, 3, 4))
        self.assertEqual(parsed.time_of_day, "09:00")
        self.assertEqual(parsed.text, "зарядка")
        self.assertEqual(parsed.action_kind, "notify")
        self.assertAlmostEqual(parsed.run_at, ts(2026, 12, 30, 9, 0))

    def test_next_occurrence_advances_daily(self):
        parsed = parse_reminder("каждое утро в 8 утренняя сводка", NOW)
        nxt = next_occurrence(parsed, parsed.run_at)
        self.assertAlmostEqual(nxt, ts(2026, 12, 31, 8, 0))

    def test_next_occurrence_weekly_and_weekdays(self):
        weekly = parse_reminder("каждую пятницу в 18 проверить сервер", NOW)
        self.assertAlmostEqual(
            next_occurrence(weekly, weekly.run_at), ts(2027, 1, 8, 18, 0)
        )

        weekdays = parse_reminder("по будням в 9 зарядка", NOW)
        self.assertAlmostEqual(
            next_occurrence(weekdays, weekdays.run_at), ts(2026, 12, 31, 9, 0)
        )
        self.assertAlmostEqual(
            next_occurrence(weekdays, ts(2027, 1, 1, 9, 0)),
            ts(2027, 1, 4, 9, 0),
        )

    def test_next_occurrence_accepts_dict_and_once(self):
        as_dict = {
            "kind": "daily",
            "time_of_day": "08:00",
            "weekdays": [],
            "run_at": 0,
        }
        self.assertAlmostEqual(
            next_occurrence(as_dict, ts(2026, 12, 29, 10, 0)),
            ts(2026, 12, 30, 8, 0),
        )

        once = parse_reminder("напомни через 5 минут позвонить маме", NOW)
        self.assertAlmostEqual(next_occurrence(once, NOW + 1000), once.run_at)

    def test_parse_event_today_tomorrow_and_defaults(self):
        event = parse_event("добавь встречу завтра в 15:00 с врачом", NOW)
        self.assertEqual(event["title"], "с врачом")
        self.assertAlmostEqual(event["start_at"], ts(2026, 12, 30, 15, 0))
        self.assertAlmostEqual(event["end_at"], event["start_at"] + 3600)

        event = parse_event(
            "добавь событие сегодня в 18:30 ужин с друзьями", NOW
        )
        self.assertEqual(event["title"], "ужин с друзьями")
        self.assertAlmostEqual(event["start_at"], ts(2026, 12, 29, 18, 30))

        # Passed time without a date moves to tomorrow.
        event = parse_event("запланируй звонок в 8:00", NOW)
        self.assertEqual(event["title"], "звонок")
        self.assertAlmostEqual(event["start_at"], ts(2026, 12, 30, 8, 0))

        # Date without a time defaults to 09:00.
        event = parse_event("добавь встречу завтра с врачом", NOW)
        self.assertEqual(event["title"], "с врачом")
        self.assertAlmostEqual(event["start_at"], ts(2026, 12, 30, 9, 0))

        # Date or time is required.
        self.assertIsNone(parse_event("добавь встречу с врачом", NOW))
        self.assertIsNone(parse_event("просто текст", NOW))
        self.assertIsNone(parse_event("", NOW))

    def test_parse_day_range(self):
        today = parse_day_range("сегодня", NOW)
        self.assertAlmostEqual(today[0], ts(2026, 12, 29, 0, 0))
        self.assertAlmostEqual(today[1], ts(2026, 12, 30, 0, 0))
        self.assertEqual(parse_day_range("на сегодня", NOW), today)

        tomorrow = parse_day_range("что у меня завтра", NOW)
        self.assertAlmostEqual(tomorrow[0], ts(2026, 12, 30, 0, 0))
        self.assertAlmostEqual(tomorrow[1], ts(2026, 12, 31, 0, 0))

        self.assertIsNone(parse_day_range("планы на неделю", NOW))
        self.assertIsNone(parse_day_range("", NOW))


if __name__ == "__main__":
    unittest.main()
