"""Extensions run only after the user enables what they actually saw."""

import json
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from matrix_alice.core.brain.tools import ToolContext
from matrix_alice.core.extensions import ManifestError, parse_manifest
from matrix_alice.integrations.mcp import McpClient
from matrix_alice.services.config import ConfigService, SecretStore
from matrix_alice.services.extensions import ExtensionError, ExtensionService

PROGRAM = """
import json, os, sys
request = json.load(sys.stdin)
action = request["action"]
if action == "call":
    print(json.dumps({"result": request["arguments"]["text"].upper()
                      + " " + os.environ.get("DEMO_KEY", "-")
                      + " " + os.environ.get("OPENAI_API_KEY", "-")}))
elif action == "poll":
    n = request["state"].get("n", 0) + 1
    print(json.dumps({"events": [{"type": "tick", "subject": "тик", "key": "one"}], "state": {"n": n}}))
elif action == "run":
    print(json.dumps({"result": "сделано: " + request["task"]}))
else:
    print(json.dumps({"ok": True, "result": "жив"}))
"""

MCP_SERVER = """
import json, sys
MODERN = %s
for line in sys.stdin:
    message = json.loads(line)
    method, ident = message.get("method"), message.get("id")
    if ident is None:
        continue
    if method == "server/discover" and MODERN:
        result = {"supportedVersions": ["2026-07-28"]}
    elif method == "initialize" and not MODERN:
        result = {"protocolVersion": "2025-06-18"}
    elif method == "tools/list":
        result = {"tools": [{"name": "add.one", "description": "adds",
                             "inputSchema": {"type": "object", "properties": {"n": {"type": "integer"}}}}]}
    elif method == "tools/call":
        result = {"content": [{"type": "text", "text": str(message["params"]["arguments"]["n"] + 1)}]}
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "no"}}), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": ident, "result": result}), flush=True)
"""


class ExtensionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.events = []
        self.secrets = SecretStore(str(self.root / "secrets.json"), environ={})
        self.service = ExtensionService(
            str(self.root / "extensions"),
            ConfigService(),
            self.secrets,
            skills_dir=str(self.root / "skills"),
            publish=lambda type, subject="", payload=None, **kw: self.events.append((type, kw["key"])) or 1,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def install(self, ident="demo", manifest=None, files=None):
        folder = self.root / "extensions" / ident
        folder.mkdir(parents=True, exist_ok=True)
        base = {
            "api": 1, "id": ident, "name": "Демо", "command": [sys.executable, "main.py"],
            "permissions": {"secrets": ["DEMO_KEY"]},
            "tools": [{"name": "shout", "description": "кричит", "access": "read",
                       "parameters": {"text": {"type": "string"}}, "required": ["text"]}],
            "trigger": {"every_minutes": 5}, "worker": True, "skill": "SKILL.md",
        }
        (folder / "extension.json").write_text(json.dumps(manifest or base), encoding="utf-8")
        for name, content in {"main.py": PROGRAM, "SKILL.md": "# Демо-навык", **(files or {})}.items():
            (folder / name).write_text(textwrap.dedent(content), encoding="utf-8")
        return base

    def test_nothing_runs_until_enabled_and_a_change_turns_it_off(self):
        manifest = self.install()
        self.assertEqual(self.service.tools(), [])
        self.assertEqual(self.service.poll_triggers(), 0)
        shown = self.service.enable("demo")
        self.assertIn("DEMO_KEY", shown)
        self.secrets.set("openai", "sk-core-key")
        self.service.set_secret("demo", "DEMO_KEY", "своё")
        tool = self.service.tools()[0]
        self.assertEqual(tool.name, "ext_demo_shout")
        self.assertTrue(tool.untrusted)
        # Only the declared key reaches the program, never the core's keys.
        self.assertEqual(tool.run(ToolContext(), {"text": "да"}), "ДА своё -")
        self.assertEqual(self.service.check("demo"), "жив")
        self.assertTrue((self.root / "skills" / "demo" / "SKILL.md").is_file())

        manifest["command"] = [sys.executable, "-u", "main.py"]
        self.install(manifest=manifest)
        self.assertEqual(self.service.describe()[0]["status"], "changed")
        self.assertEqual(self.service.tools(), [])

        self.service.disable("demo")
        self.assertFalse((self.root / "skills" / "demo").exists())

    def test_enable_requires_the_seen_manifest_fingerprint(self):
        manifest = self.install()
        fingerprint = self.service.get("demo")[0].fingerprint()
        with self.assertRaises(ExtensionError) as caught:
            self.service.enable("demo", expected_fingerprint="other")
        self.assertIn("изменилось", str(caught.exception))
        self.assertEqual(self.service.describe()[0]["status"], "off")
        self.assertEqual(self.service.tools(), [])

        manifest["command"] = [sys.executable, "-u", "main.py"]
        self.install(manifest=manifest)
        with self.assertRaises(ExtensionError):
            self.service.enable("demo", expected_fingerprint=fingerprint)
        self.assertEqual(self.service.describe()[0]["status"], "off")

        current = self.service.get("demo")[0].fingerprint()
        self.assertIn("DEMO_KEY", self.service.enable("demo", expected_fingerprint=current))
        self.assertEqual(self.service.describe()[0]["status"], "on")

    def test_trigger_and_worker(self):
        self.install()
        self.service.enable("demo")
        self.assertEqual(self.service.poll_triggers(), 1)
        self.assertEqual(self.events, [("ext.demo.tick", "ext:demo:one")])
        self.assertEqual(self.service.poll_triggers(), 0)  # not due again yet
        self.assertTrue(self.service.has_worker("demo"))
        self.assertEqual(self.service.run_worker("demo", "работа"), (True, "сделано: работа", True))

    def test_a_provider_is_added_without_touching_the_core(self):
        self.install("local-llm", {
            "api": 1, "id": "local-llm", "name": "Мой сервер",
            "provider": {"base_url": "http://127.0.0.1:9/v1", "billing": "local"},
        }, files={})
        self.service.enable("local-llm")
        self.assertEqual([p.id for p in self.service.providers()], ["local-llm"])

    def test_bad_manifests_are_explained(self):
        for bad in ({"api": 2, "id": "x"}, {"api": 1, "id": "../x"},
                    {"api": 1, "id": "x", "tools": [{"name": "a"}]}):
            with self.assertRaises(ManifestError):
                parse_manifest(bad)


class McpTest(unittest.TestCase):
    def test_current_and_older_servers(self):
        for modern in (True, False):
            with tempfile.TemporaryDirectory() as tmp:
                server = Path(tmp) / "server.py"
                server.write_text(MCP_SERVER % modern, encoding="utf-8")
                client = McpClient([sys.executable, str(server)], timeout=20)
                self.assertEqual(client.list_tools()[0]["name"], "add.one", modern)
                self.assertEqual(client.call_tool("add.one", {"n": 2}), "3", modern)


if __name__ == "__main__":
    unittest.main()
