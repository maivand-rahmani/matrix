import unittest

from matrix_alice.core.agent.progress import describe_progress


def tool_msg(name, command, status="running"):
    return {
        "type": "assistant",
        "content": [
            {
                "type": "tool",
                "name": name,
                "state": {"status": status, "input": {"command": command}},
            }
        ],
    }


class ProgressTests(unittest.TestCase):
    def test_docker_on_main_server(self):
        messages = [tool_msg("shell", "docker ps")]
        self.assertEqual(
            describe_progress(messages, "проверь основной сервер"),
            "Проверяю контейнеры на основном сервере.",
        )

    def test_ssh_to_second_server(self):
        messages = [
            tool_msg("shell", "ssh root@203.0.113.10 'docker ps'")
        ]
        self.assertEqual(
            describe_progress(messages, "проверь второй сервер"),
            "Подключаюсь ко второму серверу и выполняю команду.",
        )

    def test_completed_shell_uses_command_topic(self):
        messages = [tool_msg("shell", "uptime", status="completed")]
        self.assertEqual(
            describe_progress(messages, "проверь сервер"),
            "Проверяю состояние на основном сервере.",
        )

    def test_web_tools(self):
        self.assertEqual(
            describe_progress(
                [tool_msg("websearch", "query", status="completed")], "новости"
            ),
            "Ищу информацию в интернете.",
        )
        self.assertEqual(
            describe_progress(
                [tool_msg("webfetch", "https://example.com", status="completed")],
                "новости",
            ),
            "Открываю источники и проверяю данные.",
        )

    def test_file_tool_and_text(self):
        self.assertEqual(
            describe_progress(
                [tool_msg("read", "file", status="completed")], "что там"
            ),
            "Изучаю файлы и данные.",
        )
        messages = [
            {
                "type": "assistant",
                "content": [{"type": "text", "text": "готовлю ответ"}],
            }
        ]
        self.assertEqual(
            describe_progress(messages, "вопрос"),
            "Обрабатываю результат и готовлю ответ.",
        )

    def test_fallbacks(self):
        self.assertEqual(
            describe_progress([], "проверь основной сервер"),
            "Работаю с основным сервером.",
        )
        self.assertEqual(
            describe_progress([], "проверь второй сервер"),
            "Работаю со вторым сервером.",
        )
        self.assertEqual(
            describe_progress([], "расскажи анекдот"),
            "Ещё работаю над задачей.",
        )


if __name__ == "__main__":
    unittest.main()
