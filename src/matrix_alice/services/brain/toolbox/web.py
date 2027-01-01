"""Reading a public page. Longer research goes to OpenCode."""

from __future__ import annotations

from ....core.brain.tools import Tool, text_param


def build(deps) -> list:
    if deps.fetch_page is None:
        return []
    return [
        Tool(
            name="web_fetch",
            description=(
                "Прочитать публичную веб-страницу по ссылке. Для поиска в интернете "
                "используй run_on_server."
            ),
            parameters={"url": text_param("http(s) ссылка")},
            required=("url",),
            run=lambda context, arguments: deps.fetch_page(arguments["url"]),
            untrusted=True,
            url_argument="url",
            status="Читаю страницу",
            status_en="Reading the page",
        )
    ]
