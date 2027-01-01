import unittest
from email.message import Message

from matrix_alice.config import Settings
from matrix_alice.core.safety.security import (
    RateLimiter,
    check_skill_id,
    extract_user_ids,
    has_forwarding_headers,
    parse_allowlist,
    user_allowed,
)
from matrix_alice.services.security import GuardResult, RequestGuard


class FakeClock:
    def __init__(self, start=100.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class RateLimiterTests(unittest.TestCase):
    def test_allows_burst_then_denies_and_refills(self):
        clock = FakeClock()
        limiter = RateLimiter(60, 2, clock=clock)
        self.assertTrue(limiter.allow("user-1"))
        self.assertTrue(limiter.allow("user-1"))
        self.assertFalse(limiter.allow("user-1"))
        clock.advance(0.5)
        self.assertFalse(limiter.allow("user-1"))
        clock.advance(0.5)  # 1.0s total -> 1 token at 60/min
        self.assertTrue(limiter.allow("user-1"))
        self.assertFalse(limiter.allow("user-1"))
        clock.advance(60)  # refill capped at burst
        self.assertTrue(limiter.allow("user-1"))
        self.assertTrue(limiter.allow("user-1"))
        self.assertFalse(limiter.allow("user-1"))

    def test_keys_are_independent(self):
        limiter = RateLimiter(60, 1, clock=FakeClock())
        self.assertTrue(limiter.allow("a"))
        self.assertFalse(limiter.allow("a"))
        self.assertTrue(limiter.allow("b"))

    def test_invalid_config_fails_closed(self):
        self.assertFalse(RateLimiter(0, 5, clock=FakeClock()).allow("a"))
        self.assertFalse(RateLimiter(60, 0, clock=FakeClock()).allow("a"))
        self.assertFalse(RateLimiter(-1, -1, clock=FakeClock()).allow("a"))
        self.assertFalse(RateLimiter(None, None, clock=FakeClock()).allow("a"))


class SkillIdTests(unittest.TestCase):
    def test_empty_expected_disables_check(self):
        self.assertTrue(check_skill_id({}, ""))
        self.assertTrue(check_skill_id({"session": {"skill_id": "x"}}, ""))

    def test_exact_match_in_session_or_top_level(self):
        self.assertTrue(
            check_skill_id({"session": {"skill_id": "abc"}}, "abc")
        )
        self.assertTrue(check_skill_id({"skill_id": "abc"}, "abc"))
        self.assertFalse(
            check_skill_id({"session": {"skill_id": "other"}}, "abc")
        )
        self.assertFalse(check_skill_id({}, "abc"))
        self.assertFalse(check_skill_id({"skill_id": 123}, "abc"))
        self.assertFalse(check_skill_id({"skill_id": "abcd"}, "abc"))

    def test_session_skill_id_takes_precedence(self):
        self.assertFalse(
            check_skill_id(
                {"session": {"skill_id": "bad"}, "skill_id": "abc"}, "abc"
            )
        )
        self.assertTrue(
            check_skill_id(
                {"session": {"skill_id": ""}, "skill_id": "abc"}, "abc"
            )
        )


class AllowlistAndHeaderTests(unittest.TestCase):
    def test_parse_allowlist(self):
        self.assertEqual(parse_allowlist(""), set())
        self.assertEqual(parse_allowlist(None), set())
        self.assertEqual(
            parse_allowlist(" u1, u2  u3,\nu4 , "),
            {"u1", "u2", "u3", "u4"},
        )

    def test_extract_user_ids(self):
        payload = {
            "session": {"user": {"user_id": "u1"}, "user_id": "u2"},
            "user_id": "u3",
        }
        self.assertEqual(extract_user_ids(payload), {"u1", "u2", "u3"})
        self.assertEqual(
            extract_user_ids({"session": {"user": {"user_id": " u4 "}}}),
            {"u4"},
        )
        self.assertEqual(extract_user_ids({"session": {}, "user_id": ""}), set())
        self.assertEqual(extract_user_ids({}), set())
        self.assertEqual(extract_user_ids({"user_id": 42}), set())
        self.assertEqual(extract_user_ids(None), set())

    def test_user_allowed(self):
        self.assertTrue(user_allowed({}, set()))
        self.assertTrue(user_allowed({"user_id": "u1"}, {"u1", "u2"}))
        self.assertTrue(
            user_allowed(
                {"session": {"user": {"user_id": "u2"}}}, {"u1", "u2"}
            )
        )
        self.assertFalse(user_allowed({"user_id": "u3"}, {"u1", "u2"}))
        self.assertFalse(user_allowed({}, {"u1"}))

    def test_has_forwarding_headers_case_insensitive(self):
        self.assertFalse(has_forwarding_headers(None))
        self.assertFalse(has_forwarding_headers({}))
        self.assertFalse(has_forwarding_headers({"X-Forwarded-For": ""}))
        self.assertFalse(has_forwarding_headers({"X-Forwarded-For": "   "}))
        self.assertTrue(
            has_forwarding_headers({"X-Forwarded-For": "203.0.113.5"})
        )
        self.assertTrue(
            has_forwarding_headers({"x-forwarded-for": "203.0.113.5"})
        )
        self.assertTrue(
            has_forwarding_headers({"FORWARDED": "for=203.0.113.5"})
        )
        message = Message()
        message["X-Forwarded-For"] = "203.0.113.5"
        self.assertTrue(has_forwarding_headers(message))
        self.assertFalse(has_forwarding_headers(Message()))


class RequestGuardTests(unittest.TestCase):
    def _payload(self, skill="skill-1", user="u1"):
        return {"session": {"skill_id": skill, "user": {"user_id": user}}}

    def test_webhook_denies_wrong_skill_and_allows_correct(self):
        guard = RequestGuard(
            Settings(
                webhook_skill_id="skill-1",
                webhook_verify_skill_id=True,
                webhook_rate_limit_burst=10,
            )
        )
        denied = guard.check_webhook(self._payload(skill="wrong"))
        self.assertIsInstance(denied, GuardResult)
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.status, 403)
        self.assertEqual(denied.error, "forbidden skill")
        allowed = guard.check_webhook(self._payload(skill="skill-1"))
        self.assertTrue(allowed.allowed)
        self.assertEqual(allowed.status, 200)
        self.assertEqual(allowed.error, "")

    def test_skill_check_can_be_disabled(self):
        guard = RequestGuard(
            Settings(
                webhook_verify_skill_id=False,
                webhook_rate_limit_burst=10,
            )
        )
        result = guard.check_webhook({"user_id": "u1"})
        self.assertTrue(result.allowed)

    def test_webhook_allowlist(self):
        guard = RequestGuard(
            Settings(
                webhook_skill_id="skill-1",
                webhook_user_allowlist="u1, u2",
                webhook_rate_limit_burst=10,
            )
        )
        self.assertTrue(
            guard.check_webhook(self._payload(user="u1")).allowed
        )
        denied = guard.check_webhook(self._payload(user="u3"))
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.status, 403)
        self.assertEqual(denied.error, "forbidden user")
        no_user = guard.check_webhook({"session": {"skill_id": "skill-1"}})
        self.assertFalse(no_user.allowed)
        self.assertEqual(no_user.error, "forbidden user")

    def test_webhook_rate_limit_returns_429_after_burst(self):
        clock = FakeClock()
        limiter = RateLimiter(60, 2, clock=clock)
        guard = RequestGuard(
            Settings(webhook_skill_id="skill-1", webhook_rate_limit_burst=2),
            limiter=limiter,
        )
        self.assertTrue(
            guard.check_webhook(self._payload(user="u1")).allowed
        )
        self.assertTrue(
            guard.check_webhook(self._payload(user="u1")).allowed
        )
        denied = guard.check_webhook(self._payload(user="u1"))
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.status, 429)
        self.assertEqual(denied.error, "rate limit exceeded")

        # Other users and anonymous/client_ip buckets are independent.
        self.assertTrue(
            guard.check_webhook(self._payload(user="u2")).allowed
        )
        anon = {"session": {"skill_id": "skill-1"}}
        self.assertTrue(
            guard.check_webhook(anon, client_ip="10.0.0.9").allowed
        )
        self.assertTrue(
            guard.check_webhook(anon, client_ip="10.0.0.9").allowed
        )
        self.assertFalse(
            guard.check_webhook(anon, client_ip="10.0.0.9").allowed
        )
        clock.advance(1.0)
        self.assertTrue(
            guard.check_webhook(self._payload(user="u1")).allowed
        )

    def test_debug_endpoint_is_local_only_unless_overridden(self):
        guard = RequestGuard(
            Settings(debug_endpoints_allow_remote=False)
        )
        denied = guard.check_debug({"X-Forwarded-For": "203.0.113.5"})
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.status, 403)
        self.assertEqual(denied.error, "debug endpoints are local only")
        self.assertTrue(guard.check_debug({}).allowed)
        self.assertTrue(guard.check_debug(None).allowed)
        self.assertTrue(guard.check_debug({"X-Forwarded-For": ""}).allowed)

        remote_guard = RequestGuard(
            Settings(debug_endpoints_allow_remote=True)
        )
        self.assertTrue(
            remote_guard.check_debug(
                {"X-Forwarded-For": "203.0.113.5"}
            ).allowed
        )


if __name__ == "__main__":
    unittest.main()
