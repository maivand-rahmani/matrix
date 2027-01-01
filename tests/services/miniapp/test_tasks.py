"""Mini App task launcher service: validation, freezing, confirmation, safety."""

import copy
import json
import threading
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

from matrix_alice.config import Settings
from matrix_alice.core.agent.model_policy import AgentModel
from matrix_alice.core.nodes import (
    JOB_CANCELLED,
    JOB_DONE,
    JOB_FAILED,
    JOB_QUEUED,
    OPENCODE,
)
from matrix_alice.integrations.storage.job_store import JobStore
from matrix_alice.integrations.storage.miniapp_run_store import MiniAppRunStore
from matrix_alice.integrations.storage.node_store import NodeStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.brain.tasks import CancelRequestResult, TaskStartError
from matrix_alice.services.miniapp.tasks import MiniAppTaskService, RunError
from matrix_alice.services.nodes import NodeError, NodeService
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
            {
                "token",
                "expires_at",
                "task",
                "effort",
                "agent",
                "model",
                "working_dir",
                "target",
                "target_name",
                "reason",
            },
        )
        self.assertEqual(result["task"], "первая строка\n\tвторая  строка")
        self.assertEqual(result["effort"], "high")
        self.assertEqual(result["agent"], "build")
        self.assertEqual(result["model"], "opencode-go/model-a")
        self.assertEqual(result["target"], "server")
        self.assertEqual(result["target_name"], "server")
        self.assertEqual(result["working_dir"], self.settings.opencode_dir)
        self.assertEqual(result["reason"], "")
        self.assertEqual(result["expires_at"], 1300.0)
        record = self.runs.inspect(result["token"], OWNER)
        self.assertEqual(record["payload"]["task"], result["task"])
        self.assertEqual(
            set(record["payload"]),
            {
                "task",
                "effort",
                "agent",
                "model",
                "explicit_agent",
                "explicit_model",
                "explicit_effort",
                "working_dir",
                "target",
            },
        )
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
        for bad_effort in (None, 1, True, "normal", "deep", "Normal", " high", "high "):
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
        for bad_target in (None, 1, True, "laptop", "node:", "node:bad name", "node:missing"):
            with self.subTest(target=bad_target):
                self.assert_run_error(
                    "invalid_target", self.prepare, target=bad_target
                )
        for bad_dir in (
            1,
            True,
            ["/srv/work"],
            "relative/path",
            "srv/path",
            "/srv/\x00bad",
            "/" + "x" * 1025,
        ):
            with self.subTest(working_dir=bad_dir):
                self.assert_run_error(
                    "invalid_working_dir",
                    self.prepare,
                    working_dir=bad_dir,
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

    def test_effort_uses_real_variants_of_the_selected_model(self):
        default = self.prepare(task="обычная")
        explicit_low = self.prepare(task="обычная", effort="low")
        canonical = self.prepare(task="сложная", effort="HIGH")
        self.assertEqual(default["effort"], "high")
        self.assertEqual(default["model"], "opencode-go/model-a")
        self.assertEqual(explicit_low["effort"], "low")
        self.assertEqual(explicit_low["model"], "opencode-go/model-a")
        self.assertEqual(canonical["effort"], "high")
        self.assertEqual(canonical["model"], "opencode-go/model-a")
        no_variant = self.prepare(task="без вариантов", model="opencode-go/model-b")
        self.assertEqual(no_variant["effort"], "")
        self.assertEqual(no_variant["model"], "opencode-go/model-b")
        self.assert_run_error(
            "invalid_effort",
            self.prepare,
            model="opencode-go/model-b",
            effort="low",
        )
        self.assert_run_error(
            "invalid_effort",
            self.prepare,
            model="opencode-go/model-a",
            effort="max",
        )

    def test_catalogs_are_exact_and_filter_hidden_service_and_non_chat(self):
        result = self.service.options(OWNER)
        self.assertEqual(
            set(result),
            {
                "available",
                "working_dir",
                "agents",
                "models",
                "targets",
                "auto_model",
                "outdated_nodes",
            },
        )
        self.assertTrue(result["available"])
        self.assertEqual(result["working_dir"], self.settings.opencode_dir)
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
        self.assertEqual(
            result["targets"],
            [
                {
                    "id": "server",
                    "name": "server",
                    "online": True,
                    "working_dir": self.settings.opencode_dir,
                }
            ],
        )
        self.assertEqual(
            result["auto_model"],
            {
                "key": "opencode-go/model-a",
                "name": "Model A",
                "variants": ["low", "high"],
                "default_variant": "high",
            },
        )
        for agent in result["agents"]:
            self.assertNotEqual(agent["id"], "")
        for model in result["models"]:
            self.assertNotEqual(model["key"], "")

        explicit = self.prepare(
            task="сборка",
            agent="BUILD",
            model="opencode-go/model-a",
            effort="HIGH",
        )
        self.assertEqual(explicit["agent"], "build")
        self.assertEqual(explicit["model"], "opencode-go/model-a")
        self.assertEqual(explicit["effort"], "high")
        low = self.prepare(
            task="сборка",
            agent="plan",
            model="opencode-go/model-a",
            effort="low",
        )
        self.assertEqual(low["agent"], "plan")
        self.assertEqual(low["model"], "opencode-go/model-a")
        self.assertEqual(low["effort"], "low")
        no_variant = self.prepare(
            task="сборка", agent="build", model="opencode-go/model-b"
        )
        self.assertEqual(no_variant["model"], "opencode-go/model-b")
        self.assertEqual(no_variant["effort"], "")

        for model in (
            "opencode-go/model-a/high",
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
            model="opencode-go/model-a",
            effort="HIGH",
        )
        self.assertEqual(valid["agent"], "build")
        self.assertEqual(valid["model"], "opencode-go/model-a")
        self.assertEqual(valid["effort"], "high")


class FreezeAndConfirmTests(TaskServiceCase):
    def test_auto_defaults_are_frozen_and_survive_setting_changes(self):
        preview = self.prepare(task="  проверь диск  ")
        self.assertEqual(preview["agent"], "build")
        self.assertEqual(preview["model"], "opencode-go/model-a")
        self.assertEqual(preview["effort"], "high")
        self.assertEqual(preview["target"], "server")
        self.assertEqual(preview["target_name"], "server")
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
                "effort": "high",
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
        self.assertEqual(preview["model"], "opencode-go/model-b")
        self.assertEqual(preview["effort"], "")
        self.service.confirm(OWNER, preview["token"])
        self.assertEqual(
            self.runner.starts[0]["kwargs"]["model"],
            AgentModel("opencode-go", "model-b", ""),
        )

        self.runner.default_value = "opencode-go/model-a/low"
        variant_preview = self.prepare(task="через вариант")
        self.assertEqual(variant_preview["model"], "opencode-go/model-a")
        self.assertEqual(variant_preview["effort"], "low")
        self.service.confirm(OWNER, variant_preview["token"])
        self.assertEqual(
            self.runner.starts[1]["kwargs"]["model"],
            AgentModel("opencode-go", "model-a", "low"),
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
        self.assertEqual(empty["effort"], "")
        self.service.confirm(OWNER, empty["token"])
        call = self.runner.starts[2]
        self.assertIsNone(call["kwargs"]["model"])
        self.assertEqual(call["kwargs"]["agent"], "")
        self.assertIs(call["kwargs"]["strict_options"], True)
        self.assertIs(call["kwargs"]["require_job"], True)

    def test_explicit_strict_options_are_passed_exactly(self):
        preview = self.prepare(
            task="глубокая задача",
            effort="low",
            agent="plan",
            model="opencode-go/model-a",
        )
        self.assertEqual(preview["effort"], "low")
        self.assertEqual(preview["model"], "opencode-go/model-a")
        self.service.confirm(OWNER, preview["token"])
        self.assertEqual(
            self.runner.starts[0]["kwargs"],
            {
                "effort": "low",
                "model": AgentModel("opencode-go", "model-a", "low"),
                "agent": "plan",
                "require_job": True,
                "strict_options": True,
                "directory": self.settings.opencode_dir,
            },
        )

        plain = self.prepare(
            task="без варианта", agent="build", model="opencode-go/model-a"
        )
        self.assertEqual(plain["effort"], "")
        self.service.confirm(OWNER, plain["token"])
        self.assertEqual(
            self.runner.starts[1]["kwargs"]["model"],
            AgentModel("opencode-go", "model-a", ""),
        )

    def test_working_dir_is_user_selected_and_frozen(self):
        self.service.settings = replace(
            self.settings, opencode_dir="/srv/work-one"
        )
        preview = self.prepare(task="проверь папку")
        self.assertEqual(preview["working_dir"], "/srv/work-one")
        options = self.service.options(OWNER)
        self.assertEqual(options["working_dir"], "/srv/work-one")
        self.assertEqual(options["targets"][0]["working_dir"], "/srv/work-one")
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["payload"]["working_dir"],
            "/srv/work-one",
        )
        # A settings change must not invalidate or rewrite a frozen selection.
        self.service.settings = replace(
            self.settings, opencode_dir="/srv/work-two"
        )
        self.assertEqual(
            self.service.confirm(OWNER, preview["token"]),
            {"run_id": 42, "reused": False},
        )
        self.assertEqual(
            self.runner.starts[0]["kwargs"]["directory"], "/srv/work-one"
        )

        fresh = self.prepare(task="проверь папку")
        self.assertEqual(fresh["working_dir"], "/srv/work-two")
        explicit = self.prepare(
            task="своя папка",
            working_dir="  /srv/custom//project/../app  ",
        )
        self.assertEqual(explicit["working_dir"], "/srv/custom/app")
        self.assertEqual(
            self.service.confirm(OWNER, explicit["token"]),
            {"run_id": 42, "reused": False},
        )
        self.assertEqual(
            self.runner.starts[1]["kwargs"]["directory"], "/srv/custom/app"
        )

        self.service.settings = replace(self.settings, opencode_dir="")
        self.assert_run_error(
            "unavailable", self.prepare, task="нет папки", working_dir=""
        )
        custom = self.prepare(
            task="нет папки по умолчанию",
            working_dir="/srv/typed",
        )
        self.assertEqual(custom["working_dir"], "/srv/typed")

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
        self.assertEqual(retry["effort"], "")
        self.assertEqual(retry["working_dir"], "/srv/work-a")
        self.assertEqual(retry["target"], "server")
        self.assertEqual(retry["target_name"], "server")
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
                "target",
                "target_name",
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
        self.assertEqual(auto_retry["effort"], "")
        self.assertEqual(auto_retry["working_dir"], "/srv/work-b")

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
            model="opencode-go/model-a",
            effort="high",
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
            model="opencode-go/model-a",
            effort="high",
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
            model="opencode-go/model-a",
            effort="high",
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
                "model": "opencode-go/model-a",
                "effort": "high",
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
                "model": "opencode-go/model-a",
                "effort": "high",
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
            {
                "available": False,
                "working_dir": "",
                "agents": [],
                "models": [],
                "targets": [],
                "auto_model": None,
                "outdated_nodes": [],
            },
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
                    {
                        "available": False,
                        "working_dir": "",
                        "agents": [],
                        "models": [],
                        "targets": [],
                        "auto_model": None,
                        "outdated_nodes": [],
                    },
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
            {
                "available": False,
                "working_dir": "",
                "agents": [],
                "models": [],
                "targets": [],
                "auto_model": None,
                "outdated_nodes": [],
            },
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


class FakeDirectoryLister:
    def __init__(self, directories=None, *, error=None):
        self.directories = {
            key: list(value) for key, value in (directories or {}).items()
        }
        self.error = error
        self.calls = []

    def list_directory(self, path):
        self.calls.append(path)
        if self.error is not None:
            raise self.error
        if path in self.directories:
            return {
                "directory": path,
                "entries": list(self.directories[path]),
            }
        raise FileNotFoundError(path)


class BrowseTests(TaskServiceCase):
    def set_lister(self, directories=None, **kwargs):
        lister = FakeDirectoryLister(directories, **kwargs)
        self.runner.opencode = lister
        return lister

    def test_server_browse_lists_only_sorted_subdirectories(self):
        lister = self.set_lister({
            "/srv/work/docs": ["/srv/work/docs/guide"],
            "/srv/work": [
                "/srv/work/docs",
                "/srv/work/app",
                "/srv/work/app/assets",
                "/srv/work/file-only",
            ],
        })
        # The lister is expected to return directories only; malformed and
        # relative rows are ignored defensively.
        lister.directories["/srv/work"] = [
            "/srv/work/docs",
            "/srv/work/app",
            "relative/dir",
            "/srv/work/file-only",
        ]
        result = self.service.browse(
            OWNER, {"target": "server", "path": "/srv/work"}
        )
        self.assertEqual(
            result,
            {
                "target": "server",
                "path": "/srv/work",
                "exists": True,
                "directory": "/srv/work",
                "entries": [
                    {"name": "app", "path": "/srv/work/app"},
                    {"name": "docs", "path": "/srv/work/docs"},
                    {"name": "file-only", "path": "/srv/work/file-only"},
                ],
                "suggestions": [],
            },
        )
        self.assertEqual(lister.calls, ["/srv/work"])

    def test_missing_path_walks_parents_and_suggests_matching_folders(self):
        lister = self.set_lister({
            "/srv/work": [
                "/srv/work/app",
                "/srv/work/misc",
                "/srv/work/missing",
                "/srv/work/other",
            ],
            "/srv": [],
        })
        missing = self.service.browse(
            OWNER, {"target": "server", "path": "/srv/work/mis"}
        )
        self.assertEqual(missing["path"], "/srv/work/mis")
        self.assertFalse(missing["exists"])
        self.assertEqual(missing["directory"], "/srv/work")
        self.assertEqual(
            [item["name"] for item in missing["entries"]],
            ["app", "misc", "missing", "other"],
        )
        self.assertEqual(
            missing["suggestions"],
            [
                {"name": "misc", "path": "/srv/work/misc"},
                {"name": "missing", "path": "/srv/work/missing"},
            ],
        )
        self.assertEqual(
            lister.calls, ["/srv/work/mis", "/srv/work"]
        )

        lister.calls.clear()
        deep = self.service.browse(
            OWNER,
            {"target": "server", "path": "/srv/work/missing/deep"},
        )
        self.assertEqual(deep["directory"], "/srv/work")
        self.assertEqual(
            deep["suggestions"],
            [{"name": "missing", "path": "/srv/work/missing"}],
        )
        self.assertEqual(
            lister.calls,
            ["/srv/work/missing/deep", "/srv/work/missing", "/srv/work"],
        )

    def test_browse_empty_path_uses_target_default_and_trims(self):
        lister = self.set_lister({
            self.settings.opencode_dir: [],
        })
        result = self.service.browse(
            OWNER, {"target": "server", "path": "   "}
        )
        self.assertEqual(result["path"], self.settings.opencode_dir)
        self.assertTrue(result["exists"])
        self.assertEqual(result["entries"], [])
        self.assertEqual(lister.calls, [self.settings.opencode_dir])

        self.service.settings = replace(self.settings, opencode_dir="")
        self.assert_run_error(
            "invalid_path",
            self.service.browse,
            OWNER,
            {"target": "server", "path": ""},
        )

    def test_browse_rejects_bad_inputs_and_fails_closed(self):
        self.set_lister({"/srv/work": []})
        for bad in (None, [], "x", 5, True):
            with self.subTest(payload=bad):
                self.assert_run_error(
                    "invalid_request", self.service.browse, OWNER, bad
                )
        self.assert_run_error(
            "invalid_request",
            self.service.browse,
            OWNER,
            {"target": "server", "path": "/srv/work", "extra": "x"},
        )
        for target in (1, True, "laptop", "node:", "node:bad name", "node:missing"):
            with self.subTest(target=target):
                self.assert_run_error(
                    "invalid_target",
                    self.service.browse,
                    OWNER,
                    {"target": target, "path": "/srv/work"},
                )
        for path in (
            1,
            True,
            ["/srv/work"],
            "relative",
            "/srv/\x00bad",
            "/" + "x" * 1025,
        ):
            with self.subTest(path=path):
                self.assert_run_error(
                    "invalid_path",
                    self.service.browse,
                    OWNER,
                    {"target": "server", "path": path},
                )
        self.assert_run_error(
            "invalid_owner",
            self.service.browse,
            "   ",
            {"target": "server", "path": "/srv/work"},
        )

        for lister, expected in (
            (FakeDirectoryLister({}, error=RuntimeError("down")), "browse_failed"),
            (FakeDirectoryLister({}), "browse_failed"),
        ):
            self.runner.opencode = lister
            self.assert_run_error(
                expected,
                self.service.browse,
                OWNER,
                {"target": "server", "path": "/srv/work"},
            )
        self.runner.opencode = None
        self.assert_run_error(
            "browse_failed",
            self.service.browse,
            OWNER,
            {"target": "server", "path": "/srv/work"},
        )
        self.runner.opencode = SimpleNamespace(
            list_directory=lambda path: {"directory": "/srv/work", "entries": "bad"}
        )
        self.assert_run_error(
            "browse_failed",
            self.service.browse,
            OWNER,
            {"target": "server", "path": "/srv/work"},
        )

        empty = MiniAppTaskService(None, None, None, None, None)
        self.assert_run_error(
            "unavailable",
            empty.browse,
            OWNER,
            {"target": "server", "path": "/srv/work"},
        )


class NodeTaskCase(TaskServiceCase):
    def setUp(self):
        super().setUp()
        self.nodes = NodeService(NodeStore(self.db), clock=self.clock)
        self.nodes.on_job_finished = self.service.on_node_job_finished
        self.service.nodes = self.nodes
        self.register_node("laptop")

    def register_node(
        self,
        name="laptop",
        *,
        protocol="2",
        opencode=True,
        approved=True,
        allowed=True,
        info_dir="/Users/me/work",
    ):
        code = self.nodes.create_pairing()
        caps = ["system.info"] + (["opencode"] if opencode else [])
        self.nodes.register(code, name, "linux", caps)
        if approved:
            self.nodes.approve(name)
            if opencode and not allowed:
                self.nodes.allow(name, "opencode", False)
        node = self.nodes.get(name)
        self.nodes.poll(
            node,
            capabilities=caps,
            info={"protocol": str(protocol), "opencode_dir": info_dir},
        )
        return self.nodes.get(name)

    def node_jobs(self):
        return self.nodes.store.jobs()

    def local_payload(self, job_id):
        row = self.jobs.find_by_id(job_id, user_id=OWNER)
        return row, json.loads(row["payload"])


class NodeBrowseAndTargetTests(NodeTaskCase):
    def test_options_only_offer_approved_supported_opencode_nodes(self):
        self.register_node("oldnode", protocol="1")
        self.register_node("plain", opencode=False)
        self.register_node("pending", approved=False)
        options = self.service.options(OWNER)
        self.assertEqual(
            options["targets"],
            [
                {
                    "id": "server",
                    "name": "server",
                    "online": True,
                    "working_dir": self.settings.opencode_dir,
                },
                {
                    "id": "node:laptop",
                    "name": "laptop",
                    "online": True,
                    "working_dir": "/Users/me/work",
                },
            ],
        )
        self.clock.now += 100.0
        self.assertEqual(options["outdated_nodes"], ["oldnode"])
        offline = self.service.options(OWNER)
        laptop = next(
            item for item in offline["targets"] if item["id"] == "node:laptop"
        )
        self.assertFalse(laptop["online"])
        self.assertEqual(laptop["working_dir"], "/Users/me/work")
        self.assertEqual(offline["outdated_nodes"], ["oldnode"])

    def test_target_validation_checks_approval_opencode_and_protocol(self):
        self.register_node("oldnode", protocol="1")
        self.register_node("plain", opencode=False)
        self.register_node("pending", approved=False)
        preview = self.prepare(
            task="на ноутбуке",
            target="node:laptop",
            working_dir="/Users/me/work/proj/../app",
        )
        self.assertEqual(preview["target"], "node:laptop")
        self.assertEqual(preview["target_name"], "laptop")
        self.assertEqual(preview["working_dir"], "/Users/me/work/app")
        default = self.prepare(task="папка узла", target="node:laptop")
        self.assertEqual(default["working_dir"], "/Users/me/work")
        for target in (
            "node:oldnode",
            "node:plain",
            "node:pending",
            "node:missing",
            "node:",
            "node:bad name",
            "laptop",
        ):
            with self.subTest(target=target):
                self.assert_run_error(
                    "invalid_target", self.prepare, target=target
                )

    def test_online_node_browse_submits_list_job_and_normalizes_preview(self):
        preview_json = json.dumps(
            {
                "path": "/Users/me/work/proj",
                "exists": True,
                "directory": "/Users/me/work/proj",
                "entries": [
                    {"name": "src", "path": "/Users/me/work/proj/src"},
                    {"name": "docs", "path": "/Users/me/work/proj/docs"},
                    {"name": "bad", "path": "relative"},
                ],
                "suggestions": [],
            }
        )
        job = SimpleNamespace(status=JOB_DONE, result=preview_json, cancel=False)
        with mock.patch.object(
            self.nodes, "wait_for_job", return_value=job
        ) as waited:
            result = self.service.browse(
                OWNER,
                {"target": "node:laptop", "path": "/Users/me/work/proj"},
            )
        self.assertEqual(
            result,
            {
                "target": "node:laptop",
                "path": "/Users/me/work/proj",
                "exists": True,
                "directory": "/Users/me/work/proj",
                "entries": [
                    {"name": "docs", "path": "/Users/me/work/proj/docs"},
                    {"name": "src", "path": "/Users/me/work/proj/src"},
                ],
                "suggestions": [],
            },
        )
        self.assertEqual(waited.call_count, 1)
        (node_job_id,), kwargs = waited.call_args
        self.assertEqual(kwargs, {"timeout": 5.0})
        stored = self.nodes.job(node_job_id)
        self.assertIsNotNone(stored)
        self.assertEqual(stored.capability, OPENCODE)
        self.assertEqual(
            stored.args, {"action": "list", "path": "/Users/me/work/proj"}
        )
        self.assertEqual(stored.user_id, OWNER)
        self.assertIs(stored.expected, False)
        self.assertIs(stored.announce, False)
        self.assertEqual(self.nodes.job(node_job_id).status, "queued")

    def test_node_browse_offline_timeout_and_error_cases(self):
        self.clock.now += 100.0
        count = len(self.node_jobs())
        self.assert_run_error(
            "node_offline",
            self.service.browse,
            OWNER,
            {"target": "node:laptop", "path": "/Users/me/work"},
        )
        self.assertEqual(len(self.node_jobs()), count)

        self.register_node("second")
        with mock.patch.object(
            self.nodes,
            "wait_for_job",
            return_value=SimpleNamespace(
                status=JOB_QUEUED, result="", cancel=False
            ),
        ):
            self.assert_run_error(
                "browse_timeout",
                self.service.browse,
                OWNER,
                {"target": "node:second", "path": "/Users/me/work"},
            )
        cancel_job = self.node_jobs()[-1]
        self.assertEqual(cancel_job.status, JOB_CANCELLED)

        for job in (
            SimpleNamespace(status=JOB_FAILED, result="boom", cancel=False),
            SimpleNamespace(status=JOB_DONE, result="not json", cancel=False),
            SimpleNamespace(
                status=JOB_DONE,
                result=json.dumps({
                    "path": "relative",
                    "directory": "/Users/me/work",
                    "exists": True,
                    "entries": [],
                    "suggestions": [],
                }),
                cancel=False,
            ),
            None,
        ):
            with mock.patch.object(self.nodes, "wait_for_job", return_value=job):
                self.assert_run_error(
                    "browse_failed",
                    self.service.browse,
                    OWNER,
                    {"target": "node:second", "path": "/Users/me/work"},
                )

        with mock.patch.object(
            self.nodes, "submit", side_effect=NodeError("no room")
        ):
            self.assert_run_error(
                "browse_failed",
                self.service.browse,
                OWNER,
                {"target": "node:second", "path": "/Users/me/work"},
            )
        with mock.patch.object(
            self.nodes, "submit", side_effect=RuntimeError("down")
        ):
            self.assert_run_error(
                "unavailable",
                self.service.browse,
                OWNER,
                {"target": "node:second", "path": "/Users/me/work"},
            )


class NodeTaskTests(NodeTaskCase):
    def test_confirm_queues_node_job_tracks_result_and_retries(self):
        preview = self.prepare(
            task="  сборка на узле  ",
            target="node:laptop",
            working_dir="/Users/me/work/proj/../app",
            agent="build",
            model="opencode-go/model-a",
            effort="low",
        )
        outcome = self.service.confirm(OWNER, preview["token"])
        self.assertIs(outcome["reused"], False)
        run_id = outcome["run_id"]
        self.assertEqual(self.runner.starts, [])
        jobs = self.node_jobs()
        self.assertEqual(len(jobs), 1)
        node_job = jobs[0]
        self.assertEqual(
            node_job.args,
            {
                "action": "run",
                "task": "сборка на узле",
                "directory": "/Users/me/work/app",
                "agent": "build",
                "model": "opencode-go/model-a",
                "variant": "low",
            },
        )
        self.assertEqual(node_job.capability, OPENCODE)
        self.assertEqual(node_job.user_id, OWNER)
        self.assertIs(node_job.expected, False)
        self.assertIs(node_job.announce, False)
        row, payload = self.local_payload(run_id)
        self.assertEqual(row["status"], "running")
        self.assertEqual(row["kind"], "agent")
        self.assertIs(row["background"], True)
        self.assertEqual(
            payload,
            {
                "node": "laptop",
                "node_job": node_job.id,
                "target": "node:laptop",
                "working_dir": "/Users/me/work/app",
            },
        )
        live = self.service.get(OWNER, run_id)
        self.assertEqual(live["status"], "running")
        self.assertTrue(live["can_cancel"])
        self.assertFalse(live["cancel_requested"])
        self.assertFalse(live["retryable"])

        node = self.nodes.get("laptop")
        delivered = self.nodes.poll(
            node,
            capabilities=["system.info", "opencode"],
            info={"protocol": "2", "opencode_dir": "/Users/me/work"},
        )
        self.assertEqual([item["id"] for item in delivered["jobs"]], [node_job.id])
        self.assertEqual(self.nodes.job(node_job.id).status, "sent")
        self.assertEqual(self.service.get(OWNER, run_id)["status"], "running")

        self.assertTrue(
            self.nodes.result(node, node_job.id, True, "готово\nвторая строка")
        )
        row, _ = self.local_payload(run_id)
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["result"], "готово\nвторая строка")
        self.assertEqual(row["error"], "")
        got = self.service.get(OWNER, run_id)
        self.assertEqual(got["status"], "done")
        self.assertEqual(got["result"], "готово\nвторая строка")
        self.assertFalse(got["can_cancel"])
        self.assertFalse(got["cancel_requested"])
        self.assertTrue(got["retryable"])

        retry = self.service.retry_preview(OWNER, run_id)
        self.assertNotEqual(retry["token"], preview["token"])
        self.assertEqual(retry["target"], "node:laptop")
        self.assertEqual(retry["target_name"], "laptop")
        self.assertEqual(retry["working_dir"], "/Users/me/work/app")
        self.assertEqual(retry["agent"], "build")
        self.assertEqual(retry["model"], "opencode-go/model-a")
        self.assertEqual(retry["effort"], "low")
        self.assertEqual(
            self.runs.inspect(retry["token"], OWNER)["state"], "pending"
        )
        second = self.service.confirm(OWNER, retry["token"])
        self.assertIs(second["reused"], False)
        self.assertEqual(len(self.node_jobs()), 2)
        self.assertEqual(self.runner.starts, [])

    def test_failed_node_result_is_retryable_and_callback_ignores_unknown(self):
        preview = self.prepare(task="упадёт", target="node:laptop")
        run_id = self.service.confirm(OWNER, preview["token"])["run_id"]
        node_job = self.node_jobs()[-1]
        node = self.nodes.get("laptop")
        self.assertTrue(self.nodes.result(node, node_job.id, False, "boom"))
        got = self.service.get(OWNER, run_id)
        self.assertEqual(got["status"], "failed")
        self.assertEqual(got["error"], "boom")
        self.assertTrue(got["retryable"])
        retry = self.service.retry_preview(OWNER, run_id)
        self.assertEqual(retry["target"], "node:laptop")
        self.service.on_node_job_finished(None)
        self.service.on_node_job_finished("bad")
        self.service.on_node_job_finished(999999)

    def test_cancel_queued_and_sent_node_jobs_is_honest(self):
        queued_preview = self.prepare(task="отменить в очереди", target="node:laptop")
        queued_run = self.service.confirm(OWNER, queued_preview["token"])["run_id"]
        self.assertEqual(
            self.service.cancel(OWNER, queued_run), {"outcome": "requested"}
        )
        queued_job = self.node_jobs()[-1]
        self.assertEqual(queued_job.status, JOB_CANCELLED)
        row, _ = self.local_payload(queued_run)
        self.assertEqual(row["status"], "cancelled")
        got = self.service.get(OWNER, queued_run)
        self.assertEqual(got["status"], "cancelled")
        self.assertFalse(got["cancel_requested"])
        self.assertFalse(got["can_cancel"])
        self.assertEqual(
            self.service.cancel(OWNER, queued_run), {"outcome": "not_running"}
        )

        sent_preview = self.prepare(task="отменить в работе", target="node:laptop")
        sent_run = self.service.confirm(OWNER, sent_preview["token"])["run_id"]
        sent_job = self.node_jobs()[-1]
        node = self.nodes.get("laptop")
        delivered = self.nodes.poll(
            node,
            capabilities=["system.info", "opencode"],
            info={"protocol": "2", "opencode_dir": "/Users/me/work"},
        )
        self.assertIn(sent_job.id, [item["id"] for item in delivered["jobs"]])
        self.assertEqual(
            self.service.cancel(OWNER, sent_run), {"outcome": "requested"}
        )
        self.assertTrue(self.nodes.job(sent_job.id).cancel)
        requested = self.service.get(OWNER, sent_run)
        self.assertEqual(requested["status"], "running")
        self.assertTrue(requested["cancel_requested"])
        self.assertFalse(requested["can_cancel"])
        self.assertEqual(
            self.service.cancel(OWNER, sent_run), {"outcome": "requested"}
        )
        self.assertTrue(
            self.nodes.result(node, sent_job.id, False, "остановлено")
        )
        done = self.service.get(OWNER, sent_run)
        self.assertEqual(done["status"], "cancelled")
        self.assertEqual(done["error"], "остановлено")
        self.assertFalse(done["cancel_requested"])

    def test_node_start_failures_are_failed_closed_and_clean_up(self):
        preview = self.prepare(task="submit fails", target="node:laptop")
        with mock.patch.object(
            self.nodes, "submit", side_effect=NodeError("offline rejected")
        ):
            self.assert_run_error(
                "start_failed", self.service.confirm, OWNER, preview["token"]
            )
        self.assertEqual(
            self.runs.inspect(preview["token"], OWNER)["state"], "failed"
        )
        self.assertEqual(self.node_jobs(), [])
        self.assertEqual(self.runner.starts, [])

        preview2 = self.prepare(task="job store fails", target="node:laptop")
        with mock.patch.object(
            self.jobs, "create", side_effect=RuntimeError("db down")
        ):
            self.assert_run_error(
                "start_failed", self.service.confirm, OWNER, preview2["token"]
            )
        jobs = self.node_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].status, JOB_CANCELLED)
        self.assertEqual(
            self.runs.inspect(preview2["token"], OWNER)["state"], "failed"
        )

    def test_node_cancel_without_nodes_service_is_not_running(self):
        preview = self.prepare(task="no nodes", target="node:laptop")
        run_id = self.service.confirm(OWNER, preview["token"])["run_id"]
        self.service.nodes = None
        self.assertEqual(
            self.service.cancel(OWNER, run_id), {"outcome": "not_running"}
        )
        self.assert_run_error("not_found", self.service.get, OTHER, run_id)


if __name__ == "__main__":
    unittest.main()
