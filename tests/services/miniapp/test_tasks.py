"""Mini App task launcher service: validation, freezing, confirmation, safety."""

import copy
import threading
import unittest
from dataclasses import replace
from unittest import mock

from matrix_alice.config import Settings
from matrix_alice.core.agent.model_policy import AgentModel
from matrix_alice.integrations.storage.job_store import JobStore
from matrix_alice.integrations.storage.miniapp_run_store import MiniAppRunStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.brain.tasks import CancelRequestResult, TaskStartError
from matrix_alice.services.miniapp.tasks import MiniAppTaskService, RunError
from matrix_alice.services.telegram.settings import TelegramAgentSettingsService

OWNER = "owner-1"
OTHER = "owner-2"


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class FakeCatalogClient:
    def __init__(self):
        self.agents = [
            {"id": "build", "name": "Build Agent", "hidden": False},
            {"id": "plan", "name": "Plan", "hidden": False},
            {"id": "title", "name": "Title", "hidden": False},
            {"id": "secret", "name": "Secret", "hidden": True},
        ]
        self.models = [
            {
                "providerID": "opencode-go",
                "modelID": "model-a",
                "name": "Model A",
                "type": "chat",
                "variants": ["low", "high"],
            },
            {
                "providerID": "opencode-go",
                "modelID": "model-b",
                "name": "Model B",
                "type": "chat",
                "variants": [],
            },
            {
                "providerID": "opencode-go",
                "modelID": "embed",
                "name": "Embed",
                "type": "embedding",
                "variants": [],
            },
        ]

    def list_agents(self):
        return copy.deepcopy(self.agents)

    def list_models(self):
        return copy.deepcopy(self.models)


class FakeRunner:
    def __init__(self):
        self.default_value = None
        self.default_model = lambda: self.default_value
        self.starts = []
        self.live = {}
        self.live_error = None
        self.cancel_calls = []
        self.cancel_outcomes = []
        self.cancel_error = None
        self.start_error = None
        self.start_result = 42
        self.on_start = None

    def start(self, user_id, channel, task, **kwargs):
        call = {
            "user_id": user_id,
            "channel": channel,
            "task": task,
            "kwargs": dict(kwargs),
        }
        self.starts.append(call)
        if self.on_start is not None:
            self.on_start(call)
        if self.start_error is not None:
            error = self.start_error
            if callable(error) and not isinstance(error, BaseException):
                error = error()
            raise error
        return self.start_result

    def live_status(self, user_id, number):
        if self.live_error is not None:
            raise self.live_error
        value = self.live.get((user_id, number))
        return copy.deepcopy(value) if value is not None else None

    def request_cancel(self, user_id, number):
        self.cancel_calls.append((user_id, number))
        if self.cancel_error is not None:
            raise self.cancel_error
        if self.cancel_outcomes:
            outcome = self.cancel_outcomes.pop(0)
            if callable(outcome):
                return outcome(user_id, number)
            if isinstance(outcome, CancelRequestResult):
                return outcome
            return CancelRequestResult(
                number, str(outcome), retryable=str(outcome) == "interrupt_failed"
            )
        return CancelRequestResult(number, "requested")


class TaskServiceCase(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.clock = FakeClock(1000.0)
        self.runs = MiniAppRunStore(
            self.db, clock=self.clock, ttl_seconds=300
        )
        self.jobs = JobStore(self.db)
        self.settings = Settings(
            opencode_agent="build",
            agent_model_provider="opencode-go",
            agent_model_quick="model-a",
            agent_variant_quick="low",
            agent_model_standard="model-a",
            agent_variant_standard="high",
            agent_model_deep="model-a",
            agent_variant_deep="low",
        )
        self.client = FakeCatalogClient()
        self.catalog = TelegramAgentSettingsService(
            self.settings,
            opencode=self.client,
            now_fn=self.clock,
            cache_ttl=0.0,
        )
        self.runner = FakeRunner()
        self.service = MiniAppTaskService(
            self.runner,
            self.runs,
            self.catalog,
            self.jobs,
            self.settings,
        )

    def prepare(self, owner=OWNER, **overrides):
        payload = {"task": "проверь диск"}
        payload.update(overrides)
        return self.service.prepare(owner, payload)

    def assert_run_error(self, code, function, *args, **kwargs):
        with self.assertRaises(RunError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(str(caught.exception), code)
        return caught.exception

    def add_job(
        self,
        owner=OWNER,
        *,
        status="running",
        result="",
        error="",
        session_id="",
        command="task",
    ):
        job_id = self.jobs.create(
            owner,
            command,
            background=True,
            kind="agent",
            session_id=session_id,
        )
        if status != "running" or result or error:
            self.jobs.mark_status(
                job_id, status, result=result, error=error
            )
        return job_id


class PrepareValidationTests(TaskServiceCase):
    def test_task_is_trimmed_at_edges_but_internal_text_is_exact(self):
        raw = "  первая строка\n\tвторая  строка  "
        result = self.prepare(task=raw)
        self.assertEqual(
            set(result),
            {"token", "expires_at", "task", "effort", "agent", "model", "working_dir", "reason"},
        )
        self.assertEqual(result["task"], "первая строка\n\tвторая  строка")
        self.assertEqual(result["effort"], "normal")
        self.assertEqual(result["agent"], "build")
        self.assertEqual(result["model"], "opencode-go/model-a/high")
        self.assertEqual(result["reason"], "")
        self.assertEqual(result["expires_at"], 1300.0)
        record = self.runs.inspect(result["token"], OWNER)
        self.assertEqual(record["payload"]["task"], result["task"])
        row = self.db.query_one(
            "SELECT COUNT(*) AS n FROM miniapp_run_requests"
        )
        self.assertEqual(row["n"], 1)
        stored_row = self.db.query_one(
            "SELECT * FROM miniapp_run_requests"
        )
        self.assertNotIn(result["token"], repr(dict(stored_row)))

        second = self.prepare(task="другая задача")
        self.assertNotEqual(second["token"], result["token"])
        self.assertEqual(second["expires_at"], 1300.0)

    def test_prepare_accepts_only_exact_fields_and_safe_text(self):
        for bad in (None, [], "task", 5, True):
            with self.subTest(bad=bad):
                self.assert_run_error(
                    "invalid_request", self.service.prepare, OWNER, bad
                )
        extras = (
            {"user_id": OWNER},
            {"channel": "miniapp"},
            {"destructive": True},
            {"extra": "x"},
        )
        for extra in extras:
            with self.subTest(extra=extra):
                self.assert_run_error(
                    "invalid_request",
                    self.prepare,
                    task="проверь",
                    **extra,
                )
        for bad_task in (
            None,
            5,
            True,
            ["x"],
            {},
            "",
            "   \n\t ",
            "a\x00b",
            "a\rb",
            "a\x1bb",
            "a\x7fb",
            "a\x85b",
        ):
            with self.subTest(task=bad_task):
                self.assert_run_error(
                    "invalid_task",
                    self.service.prepare,
                    OWNER,
                    {"task": bad_task},
                )
        self.assert_run_error(
            "invalid_task", self.service.prepare, OWNER, {}
        )
        for bad_effort in (None, 1, True, "quick", "Normal", " normal "):
            with self.subTest(effort=bad_effort):
                self.assert_run_error(
                    "invalid_effort",
                    self.prepare,
                    effort=bad_effort,
                )
        for bad_agent in (None, 1, True, "   "):
            with self.subTest(agent=bad_agent):
                self.assert_run_error(
                    "invalid_agent", self.prepare, agent=bad_agent
                )
        for bad_model in (None, 1, True, "   "):
            with self.subTest(model=bad_model):
                self.assert_run_error(
                    "invalid_model", self.prepare, model=bad_model
                )
        self.assert_run_error(
            "invalid_task", self.prepare, task="x" * 4001
        )
        row = self.db.query_one(
            "SELECT COUNT(*) AS n FROM miniapp_run_requests"
        )
        self.assertEqual(row["n"], 0)

        at_limit = self.prepare(task=" " + "x" * 4000 + "  ")
        self.assertEqual(len(at_limit["task"]), 4000)
        self.assertIn("a\nb\tc", self.prepare(task="a\nb\tc")["task"])

    def test_effort_defaults_normal_and_deep_selects_deep_model(self):
        normal_default = self.prepare(task="обычная")
        normal_explicit = self.prepare(task="обычная", effort="normal")
        deep = self.prepare(task="сложная", effort="deep")
        self.assertEqual(normal_default["effort"], "normal")
        self.assertEqual(normal_explicit["model"], "opencode-go/model-a/high")
        self.assertEqual(deep["effort"], "deep")
        self.assertEqual(deep["model"], "opencode-go/model-a/low")

    def test_catalogs_are_exact_and_filter_hidden_service_and_non_chat(self):
        result = self.service.options(OWNER)
        self.assertEqual(
            set(result), {"available", "working_dir", "agents", "models"}
        )
        self.assertTrue(result["available"])
        self.assertEqual(
            result["agents"],
            [
                {"id": "build", "name": "Build Agent"},
                {"id": "plan", "name": "Plan"},
            ],
        )
        self.assertEqual(
            result["models"],
            [
                {
                    "key": "opencode-go/model-a",
                    "name": "Model A",
                    "variants": ["low", "high"],
                },
                {
                    "key": "opencode-go/model-b",
                    "name": "Model B",
                    "variants": [],
                },
            ],
        )
        for agent in result["agents"]:
            self.assertNotEqual(agent["id"], "")
        for model in result["models"]:
            self.assertNotEqual(model["key"], "")

        explicit = self.prepare(
            task="сборка",
            agent="BUILD",
            model="opencode-go/model-a/HIGH",
        )
        self.assertEqual(explicit["agent"], "build")
        self.assertEqual(explicit["model"], "opencode-go/model-a/high")
        low = self.prepare(
            task="сборка", agent="plan", model="opencode-go/model-a/low"
        )
        self.assertEqual(low["agent"], "plan")
        self.assertEqual(low["model"], "opencode-go/model-a/low")
        no_variant = self.prepare(
            task="сборка", agent="build", model="opencode-go/model-b"
        )
        self.assertEqual(no_variant["model"], "opencode-go/model-b")

        for model in (
            "opencode-go/model-b/low",
            "opencode-go/model-a/medium",
            "opencode-go/missing",
            "opencode-go/embed",
            "opencode-go",
            "not a model",
        ):
            with self.subTest(model=model):
                self.assert_run_error(
                    "invalid_model", self.prepare, model=model
                )
        for agent in ("secret", "title", "Build Agent", "missing"):
            with self.subTest(agent=agent):
                self.assert_run_error(
                    "invalid_agent", self.prepare, agent=agent
                )

    def test_malformed_model_references_are_rejected_not_canonicalized(self):
        for bad in (
            "/opencode-go/model-a",
            "opencode-go/model-a/",
            "opencode-go//model-a",
            "opencode-go/model-a//",
            "/opencode-go/model-a/high",
            "opencode-go/model-a/high/",
            "opencode-go//model-a/high",
            "opencode-go/model-a//high",
            "opencode-go/model-a///",
            "opencode-go/model-a/high/extra",
            "opencode-go/model-a/ high",
            " opencode-go/model-a",
        ):
            with self.subTest(bad=bad):
                self.assert_run_error(
                    "invalid_model", self.prepare, model=bad
                )
        row = self.db.query_one(
            "SELECT COUNT(*) AS n FROM miniapp_run_requests"
        )
        self.assertEqual(row["n"], 0)
        valid = self.prepare(
            task="канон",
            agent="BUILD",
            model="opencode-go/model-a/HIGH",
        )
        self.assertEqual(valid["agent"], "build")
        self.assertEqual(valid["model"], "opencode-go/model-a/high")


class FreezeAndConfirmTests(TaskServiceCase):
    def test_auto_defaults_are_frozen_and_survive_setting_changes(self):
        preview = self.prepare(task="  проверь диск  ", effort="normal")
        self.assertEqual(preview["agent"], "build")
        self.assertEqual(preview["model"], "opencode-go/model-a/high")
        self.service.settings = replace(
            self.settings,
            opencode_agent="plan",
            agent_model_standard="model-b",
            agent_variant_standard="",
            agent_model_deep="model-b",
            agent_variant_deep="",
        )
        self.runner.default_value = "opencode-go/model-b/low"
        outcome = self.service.confirm(OWNER, preview["token"])
        self.assertEqual(outcome, {"run_id": 42, "reused": False})
        self.assertEqual(len(self.runner.starts), 1)
        call = self.runner.starts[0]
        self.assertEqual(call["user_id"], OWNER)
        self.assertEqual(call["channel"], "miniapp")
        self.assertEqual(call["task"], "проверь диск")
        self.assertEqual(
            call["kwargs"],
            {
                "effort": "normal",
                "model": AgentModel("opencode-go", "model-a", "high"),
                "agent": "build",
                "require_job": True,
                "strict_options": True,
                "directory": self.settings.opencode_dir,
            },
        )
        record = self.runs.inspect(preview["token"], OWNER)
        self.assertEqual(record["state"], "started")
        self.assertEqual(record["job_id"], 42)

    def test_runner_default_model_override_and_empty_auto_snapshot(self):
        self.runner.default_value = "opencode-go/model-b/low"
        preview = self.prepare(task="через default")
        self.assertEqual(preview["model"], "opencode-go/model-b/low")
        self.service.confirm(OWNER, preview["token"])
        self.assertEqual(
            self.runner.starts[0]["kwargs"]["model"],
            AgentModel("opencode-go", "model-b", "low"),
        )

        self.service.settings = replace(
            self.settings,
            opencode_agent="",
            agent_model_provider="",
        )
        self.runner.default_value = None
        empty = self.prepare(task="пустые опции")
        self.assertEqual(empty["agent"], "")
        self.assertEqual(empty["model"], "")
        self.service.confirm(OWNER, empty["token"])
        call = self.runner.starts[1]
        self.assertIsNone(call["kwargs"]["model"])
        self.assertEqual(call["kwargs"]["agent"], "")
        self.assertIs(call["kwargs"]["strict_options"], True)
        self.assertIs(call["kwargs"]["require_job"], True)

    def test_explicit_strict_options_are_passed_exactly(self):
        preview = self.prepare(
            task="глубокая задача",
            effort="deep",
            agent="plan",
            model="opencode-go/model-b",
        )
        self.service.confirm(OWNER, preview["token"])
        self.assertEqual(
            self.runner.starts[0]["kwargs"],
            {
                "effort": "deep",
                "model": AgentModel("opencode-go", "model-b", ""),
                "agent": "plan",
                "require_job": True,
                "strict_options": True,
                "directory": self.settings.opencode_dir,
            },
        )

    def test_working_dir_is_fixed_frozen_and_revalidated(self):
        self.service.settings = replace(
            self.settings, opencode_dir="/srv/work-one"
        )
        preview = self.prepare(task="проверь папку")
        self.assertEqual(preview["working_dir"], "/srv/work-one")
        self.assertEqual(
            self.service.options(OWNER)["working_dir"], "/srv/work-one"
        )
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["payload"]["working_dir"],
            "/srv/work-one",
        )
        self.service.settings = replace(
            self.settings, opencode_dir="/srv/work-two"
        )
        self.assert_run_error(
            "confirmation_changed",
            self.service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(self.runner.starts, [])
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "failed"
        )

        fresh = self.prepare(task="проверь папку")
        self.assertEqual(fresh["working_dir"], "/srv/work-two")
        self.assertEqual(
            self.service.confirm(OWNER, fresh["token"]),
            {"run_id": 42, "reused": False},
        )
        self.assertEqual(
            self.runner.starts[0]["kwargs"]["directory"], "/srv/work-two"
        )

    def test_retry_preview_is_fresh_confirmed_and_revalidates_intent(self):
        self.service.settings = replace(
            self.settings, opencode_dir="/srv/work-a"
        )
        initial = self.prepare(
            task="повторить сборку", agent="build", model="opencode-go/model-b"
        )
        job_id = self.add_job(OWNER, status="failed")
        self.runner.start_result = job_id
        self.assertEqual(
            self.service.confirm(OWNER, initial["token"])["run_id"], job_id
        )
        self.runner.start_result = 43

        retry = self.service.retry_preview(OWNER, job_id)
        self.assertEqual(retry["task"], "повторить сборку")
        self.assertEqual(retry["agent"], "build")
        self.assertEqual(retry["model"], "opencode-go/model-b")
        self.assertEqual(retry["working_dir"], "/srv/work-a")
        self.assertNotEqual(retry["token"], initial["token"])
        self.assertEqual(
            set(retry),
            {
                "token",
                "expires_at",
                "task",
                "effort",
                "agent",
                "model",
                "working_dir",
                "reason",
            },
        )
        self.assertEqual(
            self.runs.inspect(retry["token"], OWNER)["state"], "pending"
        )
        self.assertEqual(len(self.runner.starts), 1)
        self.assertEqual(
            self.service.confirm(OWNER, retry["token"]),
            {"run_id": 43, "reused": False},
        )
        self.assertEqual(len(self.runner.starts), 2)

        self.assert_run_error(
            "not_found",
            self.service.retry_preview,
            OTHER,
            job_id,
        )
        self.service.settings = replace(
            self.settings, opencode_dir="/srv/work-b"
        )
        auto_initial = self.prepare(task="авто")
        auto_job = self.add_job(OWNER, status="done")
        self.runner.start_result = auto_job
        self.service.confirm(OWNER, auto_initial["token"])
        self.service.settings = replace(
            self.settings,
            opencode_dir="/srv/work-c",
            agent_model_standard="model-b",
            agent_variant_standard="",
        )
        self.runner.default_value = None
        auto_retry = self.service.retry_preview(OWNER, auto_job)
        self.assertEqual(auto_retry["model"], "opencode-go/model-b")
        self.assertEqual(auto_retry["working_dir"], "/srv/work-c")

        self.client.agents = [
            agent for agent in self.client.agents if agent["id"] != "build"
        ]
        self.assert_run_error(
            "invalid_agent",
            self.service.retry_preview,
            OWNER,
            job_id,
        )

        legacy_job = self.add_job(OWNER, status="failed")
        self.assert_run_error(
            "not_retryable",
            self.service.retry_preview,
            OWNER,
            legacy_job,
        )
        running_initial = self.prepare(task="ещё идёт")
        running_job = self.add_job(OWNER, status="running")
        self.runner.start_result = running_job
        self.service.confirm(OWNER, running_initial["token"])
        self.assert_run_error(
            "not_retryable",
            self.service.retry_preview,
            OWNER,
            running_job,
        )

    def test_get_reports_retryable_only_for_owner_terminal_run_record(self):
        preview = self.prepare(task="retryable")
        job_id = self.add_job(OWNER, status="failed")
        self.runner.start_result = job_id
        self.service.confirm(OWNER, preview["token"])
        self.assertTrue(self.service.get(OWNER, job_id)["retryable"])

        running_job = self.add_job(OWNER, status="running")
        legacy = self.add_job(OWNER, status="done")
        self.assertFalse(self.service.get(OWNER, running_job)["retryable"])
        self.assertFalse(self.service.get(OWNER, legacy)["retryable"])

        self.runs.find_by_job = lambda owner, ident: None
        self.assertFalse(self.service.get(OWNER, job_id)["retryable"])

    def test_reason_is_deterministic_for_normalized_text(self):
        safe = self.prepare(task="  проверь диск  ")
        first = self.prepare(task="  перезагрузи сервер  ")
        second = self.prepare(task="перезагрузи сервер")
        self.assertEqual(safe["reason"], "")
        self.assertTrue(first["reason"])
        self.assertEqual(first["reason"], second["reason"])
        self.assertIn("перезагрузка", first["reason"])
        self.assertEqual(second["task"], "перезагрузи сервер")

    def test_reason_change_atomically_invalidates_pending(self):
        preview = self.prepare(task="проверь диск")
        with mock.patch(
            "matrix_alice.services.miniapp.tasks.confirmation_reason",
            return_value="policy changed",
        ):
            self.assert_run_error(
                "confirmation_changed",
                self.service.confirm,
                OWNER,
                preview["token"],
            )
        self.assertEqual(self.runner.starts, [])
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "failed"
        )
        self.assert_run_error(
            "confirmation_failed",
            self.service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(self.runner.starts, [])
        fresh = self.prepare(task="проверь диск")
        self.assertEqual(
            self.service.confirm(OWNER, fresh["token"]),
            {"run_id": 42, "reused": False},
        )

    def test_changed_catalog_choices_invalidate_pending_before_claim(self):
        preview = self.prepare(
            task="сборка",
            agent="build",
            model="opencode-go/model-a/high",
        )
        self.client.agents = [
            agent for agent in self.client.agents if agent["id"] != "build"
        ]
        self.assert_run_error(
            "confirmation_changed",
            self.service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(self.runner.starts, [])
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "failed"
        )
        self.assert_run_error(
            "confirmation_failed",
            self.service.confirm,
            OWNER,
            preview["token"],
        )

        self.client.agents = FakeCatalogClient().agents
        second = self.prepare(
            task="сборка",
            agent="build",
            model="opencode-go/model-a/high",
        )
        for model in self.client.models:
            if model["modelID"] == "model-a":
                model["variants"] = ["low"]
        self.assert_run_error(
            "confirmation_changed",
            self.service.confirm,
            OWNER,
            second["token"],
        )
        self.assertEqual(self.runner.starts, [])
        self.assertEqual(
            self.runs.inspect(second["token"], OWNER)["state"], "failed"
        )

        self.client.models = FakeCatalogClient().models
        third = self.prepare(
            task="сборка",
            agent="build",
            model="opencode-go/model-a/high",
        )
        self.assertEqual(
            self.service.confirm(OWNER, third["token"]),
            {"run_id": 42, "reused": False},
        )

    def test_changed_confirmation_never_hides_a_concurrent_start(self):
        preview = self.prepare(task="одновременно меняется", agent="build")

        def race_started(*args, **kwargs):
            outcome, _ = self.runs.claim(preview["token"], OWNER)
            self.assertEqual(outcome, "claimed")
            self.assertTrue(self.runs.mark_started(preview["token"], OWNER, 77))
            raise RunError("confirmation_changed")

        with mock.patch.object(
            self.service, "_revalidate_choices", side_effect=race_started
        ):
            self.assertEqual(
                self.service.confirm(OWNER, preview["token"]),
                {"run_id": 77, "reused": True},
            )
        self.assertEqual(self.runner.starts, [])

    def test_changed_confirmation_never_hides_a_concurrent_claim(self):
        preview = self.prepare(task="одновременно занято", agent="build")

        def race_starting(*args, **kwargs):
            outcome, _ = self.runs.claim(preview["token"], OWNER)
            self.assertEqual(outcome, "claimed")
            raise RunError("confirmation_changed")

        with mock.patch.object(
            self.service, "_revalidate_choices", side_effect=race_starting
        ):
            self.assert_run_error(
                "confirmation_unknown",
                self.service.confirm,
                OWNER,
                preview["token"],
            )
        self.assertEqual(self.runner.starts, [])
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "starting"
        )

    def test_expired_missing_wrong_owner_and_failed_tokens_reject(self):
        preview = self.prepare(task="срок")
        self.assert_run_error(
            "confirmation_unknown",
            self.service.confirm,
            OTHER,
            preview["token"],
        )
        for token in (None, "", "  ", "unknown-token", 5):
            with self.subTest(token=token):
                self.assert_run_error(
                    "confirmation_unknown",
                    self.service.confirm,
                    OWNER,
                    token,
                )
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "pending"
        )
        self.clock.now = 1300.0
        self.assert_run_error(
            "confirmation_expired",
            self.service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(self.runner.starts, [])
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "pending"
        )

        failed = self.prepare(task="провал")
        outcome, _ = self.runs.claim(failed["token"], OWNER)
        self.assertEqual(outcome, "claimed")
        self.assertTrue(self.runs.mark_failed(failed["token"], OWNER))
        self.assert_run_error(
            "confirmation_failed",
            self.service.confirm,
            OWNER,
            failed["token"],
        )
        self.assertEqual(self.runner.starts, [])

    def test_starting_is_never_retried_after_expiry_or_restart(self):
        preview = self.prepare(task="в процессе")
        outcome, _ = self.runs.claim(preview["token"], OWNER)
        self.assertEqual(outcome, "claimed")
        self.clock.now += 100_000.0
        self.assert_run_error(
            "confirmation_unknown",
            self.service.confirm,
            OWNER,
            preview["token"],
        )
        restarted = MiniAppTaskService(
            self.runner,
            self.runs,
            self.catalog,
            self.jobs,
            self.settings,
        )
        self.assert_run_error(
            "confirmation_unknown",
            restarted.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(self.runner.starts, [])
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "starting"
        )

    def test_started_replay_returns_same_job_id(self):
        preview = self.prepare(task="повтор")
        first = self.service.confirm(OWNER, preview["token"])
        self.assertEqual(first, {"run_id": 42, "reused": False})
        self.clock.now += 100_000.0
        second = self.service.confirm(OWNER, preview["token"])
        self.assertEqual(second, {"run_id": 42, "reused": True})
        self.assertEqual(len(self.runner.starts), 1)

    def test_typed_start_error_marks_failed_and_does_not_retry(self):
        preview = self.prepare(task="нет job")
        self.runner.start_error = TaskStartError("no persisted job")
        self.assert_run_error(
            "start_failed",
            self.service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "failed"
        )
        self.assert_run_error(
            "confirmation_failed",
            self.service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(len(self.runner.starts), 1)

    def test_generic_start_exception_leaves_starting_without_relaunch(self):
        preview = self.prepare(task="неизвестный запуск")
        self.runner.start_error = RuntimeError("secret after launch")
        error = self.assert_run_error(
            "confirmation_unknown",
            self.service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertNotIn("secret", str(error))
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "starting"
        )
        self.assert_run_error(
            "confirmation_unknown",
            self.service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(len(self.runner.starts), 1)

    def test_mark_started_failure_is_ambiguous_and_never_relaunches(self):
        preview = self.prepare(task="сбой записи")
        with mock.patch.object(
            self.runs,
            "mark_started",
            side_effect=RuntimeError("db down"),
        ):
            self.assert_run_error(
                "confirmation_unknown",
                self.service.confirm,
                OWNER,
                preview["token"],
            )
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "starting"
        )
        self.assert_run_error(
            "confirmation_unknown",
            self.service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(len(self.runner.starts), 1)

        preview2 = self.prepare(task="сбой записи 2")
        with mock.patch.object(self.runs, "mark_started", return_value=False):
            self.assert_run_error(
                "confirmation_unknown",
                self.service.confirm,
                OWNER,
                preview2["token"],
            )
        self.assertEqual(
            self.runs.inspect(preview2["token"], OWNER)["state"], "starting"
        )
        self.assertEqual(len(self.runner.starts), 2)

    def test_concurrent_confirmation_claims_once_and_starts_once(self):
        preview = self.prepare(task="одновременно")
        entered = threading.Event()
        release = threading.Event()
        results = []
        errors = []

        def hold(call):
            entered.set()
            release.wait(5)

        self.runner.on_start = hold

        def first():
            try:
                results.append(
                    self.service.confirm(OWNER, preview["token"])
                )
            except RunError as exc:
                errors.append(exc.code)

        worker = threading.Thread(target=first)
        worker.start()
        self.assertTrue(entered.wait(5))
        second_error = self.assert_run_error(
            "confirmation_unknown",
            self.service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertNotIn("одновременно", str(second_error))
        release.set()
        worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(results, [{"run_id": 42, "reused": False}])
        self.assertEqual(len(self.runner.starts), 1)
        self.runner.on_start = None
        self.assertEqual(
            self.service.confirm(OWNER, preview["token"]),
            {"run_id": 42, "reused": True},
        )
        self.assertEqual(len(self.runner.starts), 1)


class CatalogRefreshTests(TaskServiceCase):
    def cached_service(self):
        catalog = TelegramAgentSettingsService(
            self.settings,
            opencode=self.client,
            now_fn=self.clock,
            cache_ttl=45.0,
        )
        runner = FakeRunner()
        service = MiniAppTaskService(
            runner, self.runs, catalog, self.jobs, self.settings
        )
        return service, runner, catalog

    def test_confirmation_forces_agent_refresh_before_ttl_expires(self):
        service, runner, _catalog = self.cached_service()
        preview = service.prepare(
            OWNER, {"task": "сборка", "agent": "build"}
        )
        self.client.agents = [
            agent for agent in self.client.agents if agent["id"] != "build"
        ]
        self.clock.now += 1.0  # still inside the 45 second TTL
        self.assert_run_error(
            "confirmation_changed",
            service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(runner.starts, [])
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "failed"
        )

    def test_confirmation_forces_variant_and_model_refresh_before_ttl(self):
        service, runner, catalog = self.cached_service()
        preview = service.prepare(
            OWNER,
            {
                "task": "вариант",
                "model": "opencode-go/model-a/high",
            },
        )
        for model in self.client.models:
            if model["modelID"] == "model-a":
                model["variants"] = ["low"]
        self.clock.now += 1.0
        self.assert_run_error(
            "confirmation_changed",
            service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(runner.starts, [])
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "failed"
        )

        self.client.models = FakeCatalogClient().models
        catalog.list_models(force=True)
        preview2 = service.prepare(
            OWNER,
            {"task": "удаление модели", "model": "opencode-go/model-b"},
        )
        self.client.models = [
            model
            for model in self.client.models
            if model["modelID"] != "model-b"
        ]
        self.clock.now += 1.0
        self.assert_run_error(
            "confirmation_changed",
            service.confirm,
            OWNER,
            preview2["token"],
        )
        self.assertEqual(runner.starts, [])
        self.assertEqual(
            self.runs.inspect(preview2["token"], OWNER)["state"], "failed"
        )

    def test_confirmation_catalog_refresh_failure_fails_closed(self):
        service, runner, _catalog = self.cached_service()
        preview = service.prepare(
            OWNER, {"task": "сбой агента", "agent": "build"}
        )
        original_agents = self.client.list_agents

        def fail_agents():
            raise RuntimeError("agent catalog down")

        self.client.list_agents = fail_agents
        self.clock.now += 1.0
        self.assert_run_error(
            "unavailable",
            service.confirm,
            OWNER,
            preview["token"],
        )
        self.assertEqual(runner.starts, [])
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "pending"
        )
        self.client.list_agents = original_agents

        preview2 = service.prepare(
            OWNER,
            {
                "task": "сбой модели",
                "model": "opencode-go/model-a/high",
            },
        )
        original_models = self.client.list_models

        def fail_models():
            raise RuntimeError("model catalog down")

        self.client.list_models = fail_models
        self.clock.now += 1.0
        self.assert_run_error(
            "unavailable",
            service.confirm,
            OWNER,
            preview2["token"],
        )
        self.assertEqual(runner.starts, [])
        self.assertEqual(
            self.runs.inspect(preview2["token"], OWNER)["state"], "pending"
        )
        self.client.list_models = original_models


class InspectionAndCancelTests(TaskServiceCase):
    def test_get_is_owner_scoped_and_validates_positive_int_id(self):
        own = self.add_job(
            OWNER,
            status="done",
            result="готово",
            error="",
        )
        other = self.add_job(OTHER, status="done", result="чужое")
        result = self.service.get(OWNER, own)
        self.assertEqual(
            set(result),
            {
                "id",
                "status",
                "result",
                "error",
                "can_cancel",
                "cancel_requested",
                "result_truncated",
                "error_truncated",
                "retryable",
            },
        )
        self.assertEqual(result["id"], own)
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["result"], "готово")
        self.assertEqual(result["error"], "")
        self.assertFalse(result["can_cancel"])
        self.assertFalse(result["cancel_requested"])
        self.assertFalse(result["result_truncated"])
        self.assertFalse(result["error_truncated"])
        self.assertFalse(result["retryable"])
        self.assert_run_error("not_found", self.service.get, OWNER, other)
        self.assertEqual(self.service.get(OTHER, other)["id"], other)
        for bad in (True, False, 0, -1, "1", 1.0, None):
            with self.subTest(bad=bad):
                self.assert_run_error(
                    "invalid_id", self.service.get, OWNER, bad
                )
        self.assert_run_error("not_found", self.service.get, OWNER, 999)

    def test_get_live_status_overrides_db_and_never_promises_stale_runs(self):
        job = self.add_job(
            OWNER,
            status="retry",
            result="старый результат",
            error="старая ошибка",
        )
        stale = self.service.get(OWNER, job)
        self.assertEqual(stale["status"], "unknown")
        self.assertFalse(stale["can_cancel"])
        self.assertFalse(stale["cancel_requested"])

        self.runner.live[(OWNER, job)] = {
            "number": job,
            "status": "выполняется",
            "running": True,
            "result": "живой результат",
            "cancel_requested": True,
            "can_cancel": False,
            "session_id": "ses_should_never_leak",
        }
        live = self.service.get(OWNER, job)
        self.assertEqual(live["status"], "running")
        self.assertEqual(live["result"], "живой результат")
        self.assertEqual(live["error"], "")
        self.assertFalse(live["can_cancel"])
        self.assertTrue(live["cancel_requested"])
        self.assertNotIn(
            "ses_should_never_leak", repr(live)
        )

        self.runner.live = {(OTHER, job): dict(self.runner.live[(OWNER, job)])}
        other_view = self.service.get(OWNER, job)
        self.assertEqual(other_view["status"], "unknown")

        self.runner.live = {
            (OWNER, job): {
                "running": False,
                "can_cancel": True,
                "cancel_requested": False,
            }
        }
        not_running = self.service.get(OWNER, job)
        self.assertEqual(not_running["status"], "unknown")
        self.assertFalse(not_running["can_cancel"])

    def test_get_reflects_persisted_unresolved_states_without_live_or_restart(
        self,
    ):
        restarted_runner = FakeRunner()
        restarted = MiniAppTaskService(
            restarted_runner,
            self.runs,
            self.catalog,
            self.jobs,
            self.settings,
        )
        jobs = {}
        for owner in (OWNER, OTHER):
            for state in ("cancel_requested", "unknown"):
                jobs[(owner, state)] = self.add_job(owner, status=state)

        for state in ("cancel_requested", "unknown"):
            with self.subTest(owner=OWNER, state=state):
                result = restarted.get(OWNER, jobs[(OWNER, state)])
                self.assertEqual(result["status"], state)
                self.assertEqual(result["result"], "")
                self.assertEqual(result["error"], "")
                self.assertFalse(result["can_cancel"])
                self.assertIs(
                    result["cancel_requested"], state == "cancel_requested"
                )
                stored = self.jobs.find_by_id(
                    jobs[(OWNER, state)], user_id=OWNER
                )
                self.assertEqual(stored["status"], state)
                self.assertIsNone(stored["finished_at"])

            with self.subTest(owner="isolation", state=state):
                self.assert_run_error(
                    "not_found",
                    restarted.get,
                    OWNER,
                    jobs[(OTHER, state)],
                )
                self.assert_run_error(
                    "not_found",
                    restarted.get,
                    OTHER,
                    jobs[(OWNER, state)],
                )

        other_cancel = restarted.get(
            OTHER, jobs[(OTHER, "cancel_requested")]
        )
        self.assertEqual(other_cancel["status"], "cancel_requested")
        self.assertTrue(other_cancel["cancel_requested"])
        self.assertFalse(other_cancel["can_cancel"])
        other_unknown = restarted.get(OTHER, jobs[(OTHER, "unknown")])
        self.assertEqual(other_unknown["status"], "unknown")
        self.assertFalse(other_unknown["cancel_requested"])
        self.assertFalse(other_unknown["can_cancel"])
        self.assertEqual(restarted_runner.starts, [])

        self.runner.live[(OWNER, jobs[(OWNER, "cancel_requested")])] = {
            "running": False,
            "can_cancel": True,
            "cancel_requested": False,
        }
        not_controllable = self.service.get(
            OWNER, jobs[(OWNER, "cancel_requested")]
        )
        self.assertEqual(not_controllable["status"], "cancel_requested")
        self.assertTrue(not_controllable["cancel_requested"])
        self.assertFalse(not_controllable["can_cancel"])

    def test_get_redacts_clips_and_preserves_lines(self):
        session_id = "ses_secretidvalue"
        secret = "sk-testnotreal123456"
        result_text = (
            "первая строка\n"
            "Authorization: Bearer abcdefghijklmnop\n"
            "сессия " + session_id + "\n"
            + ("x" * 7000)
            + "\nпоследняя"
        )
        error_text = (
            "Traceback (most recent call last):\n"
            '  File "/secret/path.py", line 1, in <module>\n'
            "    raise ValueError('" + secret + "')\n"
            "ValueError: password=hunter2 " + session_id + "\n"
            "последняя строка"
        )
        job_id = self.add_job(
            OWNER,
            status="failed",
            result=result_text,
            error=error_text,
            session_id=session_id,
        )
        result = self.service.get(OWNER, job_id)
        self.assertLessEqual(len(result["result"]), 6000)
        self.assertEqual(len(result["result"]), 6000)
        self.assertTrue(result["result_truncated"])
        self.assertFalse(result["error_truncated"])
        self.assertIn("\n", result["result"])
        self.assertTrue(result["result"].startswith("первая строка\n"))
        self.assertIn("Authorization: Bearer [REDACTED]", result["result"])
        self.assertNotIn("abcdefghijklmnop", result["result"])
        self.assertNotIn(session_id, result["result"])
        self.assertNotIn(session_id, repr(result))
        self.assertNotIn(secret, result["error"])
        self.assertNotIn("hunter2", result["error"])
        self.assertNotIn("Traceback", result["error"])
        self.assertNotIn("File \"", result["error"])
        self.assertIn("ValueError:", result["error"])
        self.assertIn("последняя строка", result["error"])
        self.assertIn("password=[REDACTED]", result["error"])
        self.assertNotIn("user_id", result)
        self.assertNotIn("command", result)

    def test_cancel_checks_ownership_and_maps_requested(self):
        own = self.add_job(OWNER, status="running")
        other = self.add_job(OTHER, status="running")
        self.assertEqual(
            self.service.cancel(OWNER, other), {"outcome": "not_found"}
        )
        self.assertEqual(self.runner.cancel_calls, [])
        self.assertEqual(
            self.service.cancel(OWNER, 999), {"outcome": "not_found"}
        )
        for bad in (True, False, 0, -1, "1", 1.0, None):
            with self.subTest(bad=bad):
                self.assert_run_error(
                    "invalid_id", self.service.cancel, OWNER, bad
                )
        self.assertEqual(
            self.service.cancel(OWNER, own), {"outcome": "requested"}
        )
        self.assertEqual(self.runner.cancel_calls, [(OWNER, own)])
        job = self.jobs.find_by_id(own, user_id=OWNER)
        self.assertEqual(job["status"], "running")

    def test_cancel_interrupt_failure_stays_retryable(self):
        job = self.add_job(OWNER, status="running")
        self.runner.cancel_outcomes = [
            CancelRequestResult(job, "interrupt_failed", retryable=True),
            CancelRequestResult(job, "requested"),
        ]
        self.assertEqual(
            self.service.cancel(OWNER, job),
            {"outcome": "interrupt_failed"},
        )
        self.assertEqual(
            self.jobs.find_by_id(job, user_id=OWNER)["status"], "running"
        )
        self.assertEqual(
            self.service.cancel(OWNER, job), {"outcome": "requested"}
        )
        self.assertEqual(
            self.runner.cancel_calls, [(OWNER, job), (OWNER, job)]
        )

    def test_cancel_terminal_unavailable_and_unsupported_runner(self):
        done = self.add_job(OWNER, status="done")
        self.assertEqual(
            self.service.cancel(OWNER, done), {"outcome": "not_running"}
        )
        self.assertEqual(self.runner.cancel_calls, [])

        running = self.add_job(OWNER, status="running")
        self.runner.cancel_outcomes = [
            CancelRequestResult(None, "unavailable")
        ]
        self.assertEqual(
            self.service.cancel(OWNER, running),
            {"outcome": "not_running"},
        )

        class RunnerWithoutCancel:
            def live_status(self, user_id, number):
                return None

        self.service.runner = RunnerWithoutCancel()
        self.assertEqual(
            self.service.cancel(OWNER, running),
            {"outcome": "not_running"},
        )


class FailClosedTests(TaskServiceCase):
    def test_invalid_owner_is_rejected_everywhere(self):
        preview = self.prepare(task="владелец")
        job = self.add_job(OWNER, status="running")
        for bad in ("", "   ", None, 5, True):
            with self.subTest(bad=bad):
                self.assert_run_error(
                    "invalid_owner", self.service.options, bad
                )
                self.assert_run_error(
                    "invalid_owner",
                    self.service.prepare,
                    bad,
                    {"task": "x"},
                )
                self.assert_run_error(
                    "invalid_owner",
                    self.service.confirm,
                    bad,
                    preview["token"],
                )
                self.assert_run_error(
                    "invalid_owner", self.service.get, bad, job
                )
                self.assert_run_error(
                    "invalid_owner", self.service.cancel, bad, job
                )

    def test_missing_dependencies_are_unavailable_and_constructor_is_safe(self):
        empty = MiniAppTaskService(None, None, None, None, None)
        self.assertEqual(
            empty.options(OWNER),
            {"available": False, "working_dir": "", "agents": [], "models": []},
        )
        self.assert_run_error("unavailable", empty.prepare, OWNER, {"task": "x"})
        self.assert_run_error("unavailable", empty.confirm, OWNER, "token")
        self.assert_run_error("unavailable", empty.get, OWNER, 1)
        self.assert_run_error("unavailable", empty.cancel, OWNER, 1)

        preview = self.prepare(task="зависимости")
        base = [
            self.runner,
            self.runs,
            self.catalog,
            self.jobs,
            self.settings,
        ]
        for index in range(len(base)):
            deps = list(base)
            deps[index] = None
            service = MiniAppTaskService(*deps)
            with self.subTest(index=index):
                self.assertEqual(
                    service.options(OWNER),
                    {"available": False, "working_dir": "", "agents": [], "models": []},
                )
                self.assert_run_error(
                    "unavailable",
                    service.prepare,
                    OWNER,
                    {"task": "x"},
                )
                self.assert_run_error(
                    "unavailable", service.confirm, OWNER, preview["token"]
                )
                self.assert_run_error("unavailable", service.get, OWNER, 1)
                self.assert_run_error("unavailable", service.cancel, OWNER, 1)
        self.assertEqual(self.runner.starts, [])

    def test_catalog_failure_fails_closed(self):
        class BrokenCatalog:
            def list_agents(self):
                raise RuntimeError("catalog down")

            def list_models(self):
                raise RuntimeError("catalog down")

            def is_service_agent(self, agent):
                return False

        broken = MiniAppTaskService(
            self.runner,
            self.runs,
            BrokenCatalog(),
            self.jobs,
            self.settings,
        )
        self.assertEqual(
            broken.options(OWNER),
            {"available": False, "working_dir": "", "agents": [], "models": []},
        )
        self.assert_run_error(
            "unavailable",
            broken.prepare,
            OWNER,
            {"task": "x", "agent": "build"},
        )
        self.assert_run_error(
            "unavailable",
            broken.prepare,
            OWNER,
            {"task": "x", "model": "opencode-go/model-a"},
        )

    def test_storage_outage_fails_closed_without_any_fallback(self):
        preview = self.prepare(task="до сбоя")
        running = self.add_job(OWNER, status="running")
        self.db.close()
        self.assert_run_error(
            "unavailable",
            self.service.prepare,
            OWNER,
            {"task": "после сбоя"},
        )
        self.assert_run_error(
            "unavailable", self.service.confirm, OWNER, preview["token"]
        )
        self.assert_run_error(
            "unavailable", self.service.confirm, OWNER, preview["token"]
        )
        self.assert_run_error("unavailable", self.service.get, OWNER, running)
        self.assert_run_error(
            "unavailable", self.service.cancel, OWNER, running
        )
        self.assertEqual(self.runner.starts, [])
        self.assertEqual(self.runner.cancel_calls, [])


if __name__ == "__main__":
    unittest.main()
