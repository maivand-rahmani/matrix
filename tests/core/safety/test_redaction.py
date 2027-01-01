import json
import unittest

from matrix_alice.core.safety.redaction import (
    REDACTED,
    redact,
    redact_mapping,
    redact_secrets,
    redact_text,
)


class RedactionTextTests(unittest.TestCase):
    SAMPLES = [
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop",
        "Authorization: Basic b3BlbmNvZGU6cGFzc3dvcmQ=",
        "header Basic dXNlcjpwYXNz done",
        "Cookie: session=abc123; csrf=def456",
        "POST /api?token=abc123&x=1",
        "PASSWORD=hunter2 TOKEN=abc123 API_KEY=xyz",
        'export DB_PASSWORD="p@ss w0rd"; echo ok',
        '{"password": "hunter2", "user": "alice"}',
        "key sk-1234567890abcdefghij",
        "opaque A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6 end",
        "postgres://user:s3cr3t@db.internal:5432/app",
        "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "fake telegram 123456789:AAbbCCddEEffGGhhIIjjKKllMMnnOOpp",
    ]

    def test_redacts_bearer_and_basic_auth(self):
        bearer = redact_text(
            "Authorization: Bearer abcdef123456 and Bearer xyz789"
        )
        self.assertNotIn("abcdef123456", bearer)
        self.assertNotIn("xyz789", bearer)
        self.assertIn("[REDACTED]", bearer)
        self.assertIn("Authorization", bearer)

        self.assertEqual(
            redact_text("header Basic dXNlcjpwYXNz done"),
            "header Basic [REDACTED] done",
        )
        # Ordinary prose is not a Basic auth credential.
        self.assertEqual(
            redact_text("Basic authentication is required"),
            "Basic authentication is required",
        )

    def test_redacts_authorization_and_cookie_headers(self):
        headers = (
            "{'Authorization': 'Basic dXNlcjpwYXNz', "
            "'Cookie': 'session=abc123; theme=dark'}"
        )
        redacted = redact_text(headers)
        self.assertNotIn("dXNlcjpwYXNz", redacted)
        self.assertNotIn("session=abc123", redacted)
        self.assertIn("Authorization", redacted)
        self.assertIn("Cookie", redacted)
        self.assertIn(REDACTED, redacted)

        cookie = redact_text("Cookie: session=abc123; csrf=def456")
        self.assertEqual(cookie, "Cookie: [REDACTED]")
        self.assertEqual(
            redact_text("Set-Cookie: sid=secret; HttpOnly"),
            "Set-Cookie: [REDACTED]",
        )

    def test_redacts_env_assignments_and_preserves_keys(self):
        self.assertEqual(
            redact_text("PASSWORD=hunter2 TOKEN=abc123 API_KEY=xyz"),
            "PASSWORD=[REDACTED] TOKEN=[REDACTED] API_KEY=[REDACTED]",
        )
        self.assertEqual(
            redact_text('export DB_PASSWORD="p@ss w0rd"; echo ok'),
            'export DB_PASSWORD="[REDACTED]"; echo ok',
        )
        self.assertEqual(
            redact_text("POST /api?token=abc123&x=1"),
            "POST /api?token=[REDACTED]&x=1",
        )
        # tokenizer is not an assignment key.
        self.assertEqual(
            redact_text("tokenizer=slow tokenizer_ready"),
            "tokenizer=slow tokenizer_ready",
        )

    def test_redacts_json_password(self):
        payload = '{"password": "hunter2", "user": "alice"}'
        redacted = redact_text(payload)
        self.assertNotIn("hunter2", redacted)
        parsed = json.loads(redacted)
        self.assertEqual(parsed["password"], REDACTED)
        self.assertEqual(parsed["user"], "alice")

    def test_redacts_known_token_formats(self):
        samples = [
            ("key sk-1234567890abcdefghij", "sk-1234567890abcdefghij"),
            (
                "jwt eyJhbGciOiJIUzI1NiJ9."
                "eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop",
                "eyJhbGciOiJIUzI1NiJ9",
            ),
            (
                "gh ghp_abcdefghijklmnopqrstuvwxyz0123456789",
                "ghp_abcdefghij",
            ),
            ("slack xoxb-1234567890-abcdef", "xoxb-1234567890"),
            ("aws AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
            ("google AIzaSyA1234567890abcdefghij", "AIzaSyA"),
            (
                "tg 123456789:AAbbCCddEEffGGhhIIjjKKllMMnnOOpp",
                "AAbbCCddEEffGGhhIIjjKKllMMnnOOpp",
            ),
        ]
        for text, secret in samples:
            with self.subTest(text=text):
                redacted = redact_text(text)
                self.assertNotIn(secret, redacted)
                self.assertIn(REDACTED, redacted)

    def test_redacts_long_secret_like_values(self):
        secret = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"
        self.assertEqual(
            redact_text(f"opaque {secret} end"), f"opaque {REDACTED} end"
        )
        hex_secret = "0123456789abcdef0123456789abcdef"
        self.assertEqual(
            redact_text(f"value {hex_secret}"), f"value {REDACTED}"
        )

    def test_redacts_url_credentials(self):
        redacted = redact_text(
            "postgres://user:s3cr3t@db.internal:5432/app"
        )
        self.assertNotIn("s3cr3t", redacted)
        self.assertEqual(
            redacted, f"postgres://user:{REDACTED}@db.internal:5432/app"
        )

    def test_redacts_pem_private_keys(self):
        pem = (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEA1234567890abcdef\n"
            "-----END RSA PRIVATE KEY-----"
        )
        redacted = redact_text(f"key: {pem} done")
        self.assertNotIn("MIIEowIBAAKCAQEA1234567890abcdef", redacted)
        self.assertIn(REDACTED, redacted)

    def test_preserves_readable_non_secrets(self):
        unchanged = [
            "request ok user=u1 status=200",
            "/home/developer/projects/personal/alisa-ai/"
            "src/matrix_alice/core/safety/redaction.py",
            "trace id 550e8400-e29b-41d4-a716-446655440000",
            "handler handle_request_v2_with_retries finished",
            "Basic authentication is required",
            "https://example.com/docs/architecture",
        ]
        for text in unchanged:
            with self.subTest(text=text):
                self.assertEqual(redact_text(text), text)

    def test_handles_empty_and_non_string_inputs(self):
        self.assertEqual(redact_text(None), "")
        self.assertEqual(redact_text(""), "")
        self.assertEqual(redact_text(12345), "12345")

    def test_aliases_point_to_redact_text(self):
        self.assertIs(redact, redact_text)
        self.assertIs(redact_secrets, redact_text)

    def test_idempotence(self):
        for sample in self.SAMPLES:
            once = redact_text(sample)
            twice = redact_text(once)
            with self.subTest(sample=sample):
                self.assertEqual(twice, once)
        combined = " | ".join(self.SAMPLES)
        once = redact_text(combined)
        self.assertEqual(redact_text(once), once)


class RedactionMappingTests(unittest.TestCase):
    def test_redacts_sensitive_keys_and_nested_strings_without_mutation(self):
        original = {
            "password": "hunter2",
            "Authorization": "Bearer abc123",
            "user": "alice",
            "nested": {"api_key": "key123", "text": "TOKEN=abc123"},
            "items": ["Bearer abc123", 42, None],
        }
        snapshot = json.loads(json.dumps(original))
        redacted = redact_mapping(original)

        self.assertEqual(original, snapshot)
        self.assertEqual(redacted["password"], REDACTED)
        self.assertEqual(redacted["Authorization"], REDACTED)
        self.assertEqual(redacted["user"], "alice")
        self.assertEqual(redacted["nested"]["api_key"], REDACTED)
        self.assertEqual(redacted["nested"]["text"], "TOKEN=[REDACTED]")
        self.assertEqual(redacted["items"][0], "Bearer [REDACTED]")
        self.assertEqual(redacted["items"][1], 42)
        self.assertIsNone(redacted["items"][2])

        # Mapping redaction is idempotent as well.
        self.assertEqual(redact_mapping(redacted), redacted)

    def test_non_sensitive_mapping_values_redact_text(self):
        redacted = redact_mapping(
            {
                "message": "login with sk-1234567890abcdef",
                "headers": {"X-Api-Key": "abc123"},
            }
        )
        self.assertNotIn("sk-1234567890abcdef", redacted["message"])
        self.assertEqual(redacted["headers"]["X-Api-Key"], REDACTED)


if __name__ == "__main__":
    unittest.main()
