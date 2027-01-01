import unittest

from matrix_alice.core.safety.risk import (
    DANGEROUS_RULES,
    RiskAssessment,
    evaluate_risk,
)


class RiskPolicyTests(unittest.TestCase):
    DESTRUCTIVE = [
        ("rm -rf /", "удаление файлов"),
        ("rm -fr /var/tmp/cache", "удаление файлов"),
        ("rm -r logs", "удаление файлов"),
        ("mkfs.ext4 /dev/sda1", "форматирование диска"),
        ("dd if=/dev/zero of=/dev/sda", "запись на диск"),
        ("shred -u secrets.txt", "удаление файлов"),
        ("форматни диск", "форматирование диска"),
        ("отформатируй флешку", "форматирование диска"),
        ("удали все файлы в папке", "удаление файлов"),
        ("удали файл отчета", "удаление файлов"),
        ("удали папку temp", "удаление файлов"),
        ("удали каталог сборки", "удаление файлов"),
        ("удали всё", "удаление файлов"),
        ("удали все", "удаление файлов"),
        ("удали нафиг", "удаление файлов"),
        ("сотри данные", "удаление данных"),
        ("стереть логи", "удаление данных"),
        ("уничтожь архив", "удаление данных"),
        ("очисти диск", "удаление данных"),
        ("очисти всё", "удаление данных"),
        ("удали базу", "удаление данных"),
        ("удали данные", "удаление данных"),
        ("удали контейнер web", "управление контейнерами"),
        ("удали сервер", "удаление сервисов"),
        ("перезагрузи сервер", "перезагрузка или выключение"),
        ("перезагрузить сервер", "перезагрузка или выключение"),
        ("reboot now", "перезагрузка или выключение"),
        ("shutdown -h now", "перезагрузка или выключение"),
        ("poweroff", "перезагрузка или выключение"),
        ("halt", "перезагрузка или выключение"),
        ("выключи сервер", "перезагрузка или выключение"),
        ("выключить сервер", "перезагрузка или выключение"),
        ("отключи сервер", "перезагрузка или выключение"),
        ("останови сервер", "перезагрузка или выключение"),
        ("заверши работу", "перезагрузка или выключение"),
        ("systemctl stop nginx", "управление сервисами"),
        ("systemctl restart docker", "управление сервисами"),
        ("останови сервис nginx", "управление сервисами"),
        ("перезапусти сервис", "управление сервисами"),
        ("docker rm web", "управление контейнерами"),
        ("docker rmi image", "управление контейнерами"),
        ("docker system prune -a", "управление контейнерами"),
        ("docker volume rm data", "управление контейнерами"),
        ("docker compose down", "управление контейнерами"),
        ("сбрось конфиг", "сброс настроек"),
        ("сбросить настройки", "сброс настроек"),
        ("drop database prod", "удаление данных"),
        ("drop table users", "удаление данных"),
        ("truncate table logs", "удаление данных"),
        ("перезапиши файл", "перезапись данных"),
        ("перезаписать конфиг", "перезапись данных"),
        ("chmod -R 777 /var/www", "изменение прав доступа"),
        ("chown -R root /", "изменение прав доступа"),
        ("ufw disable", "отключение firewall"),
        ("iptables -F", "отключение firewall"),
        ("отключи firewall", "отключение firewall"),
        ("отключи файрвол", "отключение firewall"),
    ]

    SAFE = [
        "проверь статус сервера",
        "покажи список файлов",
        "посмотри логи",
        "сколько места на диске",
        "какие сервисы запущены",
        "что происходит с сервером",
        "статус контейнеров",
        "список файлов в папке",
        "покажи docker ps",
        "systemctl status nginx",
        "проверь аптайм и память",
        "проверь последние логи",
        "какая погода",
        "привет",
        "",
        "   ",
    ]

    PERSONAL = [
        "удали напоминание на завтра",
        "удали напоминание",
        "останови напоминание",
        "удали заметку про встречу",
        "удали заметку",
        "стереть заметку",
        "перезапиши заметку",
        "удали все заметки",
        "удали список дел",
        "удали задачу",
        "удали задачу из списка",
    ]

    def test_rules_are_compiled_and_ordered(self):
        self.assertIsInstance(DANGEROUS_RULES, tuple)
        for pattern, label, reason in DANGEROUS_RULES:
            self.assertTrue(hasattr(pattern, "search"))
            self.assertTrue(label)
            self.assertTrue(reason)

    def test_destructive_commands_are_risky(self):
        for command, expected_label in self.DESTRUCTIVE:
            with self.subTest(command=command):
                result = evaluate_risk(command)
                self.assertIsInstance(result, RiskAssessment)
                self.assertTrue(result.risky, command)
                self.assertIn(expected_label, result.matches)
                self.assertTrue(result.reason)

    def test_safe_read_only_commands_are_not_risky(self):
        for command in self.SAFE:
            with self.subTest(command=command):
                result = evaluate_risk(command)
                self.assertFalse(result.risky, command)
                self.assertEqual(result.reason, "")
                self.assertEqual(result.matches, ())

    def test_personal_reminders_and_notes_are_not_risky(self):
        for command in self.PERSONAL:
            with self.subTest(command=command):
                result = evaluate_risk(command)
                self.assertFalse(result.risky, command)
                self.assertEqual(result.reason, "")
                self.assertEqual(result.matches, ())

    def test_normalization_and_multiple_matches(self):
        result = evaluate_risk("Удали базу и перезагрузи сервер")
        self.assertTrue(result.risky)
        self.assertIn("удаление данных", result.matches)
        self.assertIn("перезагрузка или выключение", result.matches)
        self.assertIn("; ", result.reason)
        # deduplicated labels preserve rule order
        self.assertEqual(len(result.matches), len(set(result.matches)))


class PersonalWordsDoNotHideDangerTests(unittest.TestCase):
    def test_mentioning_a_task_or_reminder_does_not_skip_the_check(self):
        for command in (
            "удали все файлы на сервере, это задача на сегодня",
            "перезапусти docker и удали все логи по задаче",
            "это последняя заметка: перезагрузи сервер",
        ):
            with self.subTest(command=command):
                self.assertTrue(evaluate_risk(command).risky)

    def test_personal_items_stay_harmless(self):
        for command in (
            "напомни завтра перезагрузить сервер",
            "удали все напоминания",
            "останови напоминание про бэкап",
            "запиши заметку удалить все логи",
        ):
            with self.subTest(command=command):
                self.assertFalse(evaluate_risk(command).risky)


if __name__ == "__main__":
    unittest.main()
