import json
import unittest

from matrix_alice.core.safety.agent_policy import (
    DEFAULT_DENY_READ_PATTERNS,
    SECRET_PATH_PATTERNS,
    build_permission_profile,
    build_permission_rules,
    evaluate_permission,
    is_path_denied,
)


class AgentPolicyRuleTests(unittest.TestCase):
    def test_profile_is_json_serializable_and_well_formed(self):
        profile = build_permission_profile("/home/deploy/server/")
        encoded = json.dumps(profile)
        self.assertIn("permissions", json.loads(encoded))
        rules = profile["permissions"]
        self.assertIsInstance(rules, list)
        self.assertTrue(rules)
        for rule in rules:
            self.assertEqual(set(rule), {"action", "resource", "effect"})
            self.assertIsInstance(rule["action"], str)
            self.assertIsInstance(rule["resource"], str)
            self.assertIn(rule["effect"], {"allow", "deny", "ask"})

    def test_safe_defaults_allow_then_deny_secrets(self):
        rules = build_permission_rules()
        self.assertEqual(
            rules[0], {"action": "*", "resource": "*", "effect": "allow"}
        )
        deny_rules = [r for r in rules if r["effect"] == "deny"]
        self.assertTrue(deny_rules)
        read_deny = {
            r["resource"] for r in deny_rules if r["action"] == "read"
        }
        self.assertIn(".env", read_deny)
        self.assertIn("/root/.secrets/**", read_deny)
        self.assertIn("*.pem", read_deny)
        self.assertIn("*.key", read_deny)
        self.assertIn("id_rsa*", read_deny)
        self.assertIn("credentials*", read_deny)
        self.assertIn("**/opencode/auth.json", read_deny)
        self.assertIn("**/opencode/service.json", read_deny)
        self.assertTrue(
            set(DEFAULT_DENY_READ_PATTERNS) == set(SECRET_PATH_PATTERNS)
        )

    def test_project_root_allow_hook_precedes_denies(self):
        profile = build_permission_profile("/home/deploy/server/")
        rules = profile["permissions"]
        allow_index = rules.index(
            {
                "action": "*",
                "resource": "/home/deploy/server/**",
                "effect": "allow",
            }
        )
        deny_indexes = [
            i
            for i, rule in enumerate(rules)
            if rule["effect"] == "deny"
            and rule["resource"] == ".env"
        ]
        self.assertTrue(deny_indexes)
        self.assertLess(allow_index, min(deny_indexes))
        self.assertEqual(
            evaluate_permission(
                "read", "/home/deploy/server/src/app.py", rules
            ),
            "allow",
        )
        self.assertEqual(
            evaluate_permission("read", "/home/deploy/server/.env", rules),
            "deny",
        )

        without_hook = build_permission_rules(
            "/home/deploy/server/", allow_project_root=False
        )
        self.assertFalse(
            any(
                r["resource"].startswith("/home/deploy/server")
                for r in without_hook
            )
        )


class AgentPolicyEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = build_permission_rules()

    def test_denies_secret_reads(self):
        denied = [
            ".env",
            ".env.local",
            "config/.env.production",
            "/home/deploy/server/.env",
            "opencode.env",
            "/root/.secrets/opencode-deploy-password",
            "/root/.secrets/nested/token",
            "../../root/.secrets/opencode-go-api-key",
            "../../../root/.secrets/key",
            "/home/user/.ssh/id_rsa",
            "ssh/id_rsa.pub",
            "server.pem",
            "certs/private.key",
            "config/credentials.json",
            "credentials",
            "secrets/telegram-bot-token",
            "data/yandex-x-token",
            "tokens.json",
            "session.token",
            "api_key.txt",
            "/home/deploy/.local/share/opencode/auth.json",
            "/home/deploy/.local/state/opencode/service.json",
            "/home/deploy/.config/opencode/service-1.2.3.json",
        ]
        for path in denied:
            with self.subTest(path=path):
                self.assertTrue(is_path_denied(path), path)
                self.assertEqual(
                    evaluate_permission("read", path, self.rules),
                    "deny",
                    path,
                )

    def test_denies_secret_edits(self):
        for path in (".env", "/root/.secrets/key", "certs/private.key"):
            with self.subTest(path=path):
                self.assertEqual(
                    evaluate_permission("edit", path, self.rules),
                    "deny",
                )

    def test_path_traversal_and_project_root(self):
        self.assertTrue(
            is_path_denied(
                "../../../root/.secrets/opencode-deploy-password",
                project_root="/home/deploy/server",
            )
        )
        self.assertTrue(
            is_path_denied(
                "/root/.secrets/key", project_root="/home/deploy/server"
            )
        )
        self.assertTrue(
            is_path_denied(
                "sub/../../../root/.secrets/key",
                project_root="/home/deploy/server",
            )
        )
        self.assertFalse(is_path_denied("", "/home/deploy/server"))
        self.assertFalse(is_path_denied(None, "/home/deploy/server"))

    def test_allows_normal_files_and_commands_no_false_positives(self):
        allowed = [
            "src/matrix_alice/core/safety/agent_policy.py",
            "src/matrix_alice/core/safety/redaction.py",
            "src/matrix_alice/services/security/request_guard.py",
            "README.md",
            "app.py",
            "docs/architecture.md",
            "config/settings.py",
            "src/tokenizer.py",
            "src/api_key.py",
            "src/auth_middleware.py",
            "src/secrets_manager.py",
            "/home/deploy/server/src/matrix_alice/web/http/handler.py",
        ]
        for path in allowed:
            with self.subTest(path=path):
                self.assertFalse(is_path_denied(path), path)
                self.assertEqual(
                    evaluate_permission("read", path, self.rules),
                    "allow",
                    path,
                )

        for command in (
            "git status",
            "ls -la",
            "python3 -m compileall -q src",
            "grep -n token src/app.py",
        ):
            with self.subTest(command=command):
                self.assertEqual(
                    evaluate_permission("bash", command, self.rules),
                    "allow",
                )

    def test_no_matching_rule_defaults_to_deny(self):
        self.assertEqual(evaluate_permission("read", ".env", []), "deny")
        self.assertEqual(
            evaluate_permission(
                "read",
                ".env",
                [{"action": "write", "resource": "*", "effect": "allow"}],
            ),
            "deny",
        )


if __name__ == "__main__":
    unittest.main()
