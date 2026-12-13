"""Time budgets read from the environment (core/budgets.py) and where they are used."""

import contextlib
import time
from unittest.mock import Mock

import pytest

from core import budgets, orchestrator
from testing import runner as runner_module

ENV_NAMES = ("PROJECT_TIMEOUT_SECONDS", "TEST_SUITE_TIMEOUT_SECONDS", "TEST_SUITE_SECONDS_PER_CASE",
             "TEST_STEP_TIMEOUT_MS")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def test_defaults_are_the_old_values():
    assert budgets.project_timeout_seconds() == 300
    assert budgets.project_timeout_seconds(900) == 900
    assert budgets.test_suite_timeout_seconds() == 120
    assert budgets.test_suite_timeout_seconds(50) == 120  # no scaling unless asked for
    assert budgets.test_step_timeout_ms() == 5000


def test_values_from_env(monkeypatch):
    monkeypatch.setenv("PROJECT_TIMEOUT_SECONDS", " 1800 ")
    monkeypatch.setenv("TEST_SUITE_TIMEOUT_SECONDS", "240")
    monkeypatch.setenv("TEST_STEP_TIMEOUT_MS", "8000")
    assert budgets.project_timeout_seconds() == 1800
    assert budgets.project_timeout_seconds(900) == 1800  # env wins over the caller's default
    assert budgets.test_suite_timeout_seconds() == 240
    assert budgets.test_step_timeout_ms() == 8000


def test_blank_value_means_default(monkeypatch):
    monkeypatch.setenv("PROJECT_TIMEOUT_SECONDS", "  ")
    assert budgets.project_timeout_seconds() == 300


def test_suite_budget_scales_with_case_count(monkeypatch):
    monkeypatch.setenv("TEST_SUITE_SECONDS_PER_CASE", "6")
    assert budgets.test_suite_timeout_seconds(10) == 120  # 60 < base
    assert budgets.test_suite_timeout_seconds(40) == 240
    assert budgets.test_suite_timeout_seconds() == 120


@pytest.mark.parametrize("name,value", [
    ("PROJECT_TIMEOUT_SECONDS", "abc"),
    ("PROJECT_TIMEOUT_SECONDS", "0"),
    ("PROJECT_TIMEOUT_SECONDS", "-5"),
    ("TEST_SUITE_TIMEOUT_SECONDS", "inf"),
    ("TEST_SUITE_SECONDS_PER_CASE", "-1"),
    ("TEST_STEP_TIMEOUT_MS", "nan"),
])
def test_bad_values_are_rejected_with_the_name(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(budgets.BudgetConfigurationError, match=name):
        budgets.project_timeout_seconds()
        budgets.test_suite_timeout_seconds(3)
        budgets.test_step_timeout_ms()
        raise AssertionError("not rejected")


def test_per_case_zero_is_allowed(monkeypatch):
    monkeypatch.setenv("TEST_SUITE_SECONDS_PER_CASE", "0")
    assert budgets.test_suite_timeout_seconds(100) == 120


# --- TestRunner ---------------------------------------------------------------------

def test_runner_step_timeout_from_env(monkeypatch):
    monkeypatch.setenv("TEST_STEP_TIMEOUT_MS", "7000")
    assert runner_module.TestRunner().action_timeout_ms == 7000
    assert runner_module.TestRunner(action_timeout_ms=100).action_timeout_ms == 100


def _fake_browser_run(monkeypatch, case_count, case_seconds=0.02):
    """Run TestRunner._run_all with a fake browser; each case takes ``case_seconds``."""
    browser = Mock()
    playwright = Mock(chromium=Mock(launch=Mock(return_value=browser)))
    monkeypatch.setattr(runner_module, "sync_playwright", lambda: contextlib.nullcontext(playwright))

    def run_case(self, browser, base_url, case):
        time.sleep(case_seconds)
        return "passed", ""

    monkeypatch.setattr(runner_module.TestRunner, "_run_case", run_case)
    cases = [{"id": f"TC-{i}", "criterion_id": "AC-1", "description": "x", "steps": []} for i in range(case_count)]
    report = runner_module.TestRunner()._run_all("http://127.0.0.1:1", cases)
    return [c["message"] for c in report["cases"]]


def test_runner_suite_budget_from_env(monkeypatch):
    monkeypatch.setenv("TEST_SUITE_TIMEOUT_SECONDS", "0.01")
    messages = _fake_browser_run(monkeypatch, 3)
    assert messages[0] == ""
    assert messages[1:] == ["Skipped: total test suite time budget exceeded."] * 2


def test_runner_suite_budget_scales_with_cases(monkeypatch):
    monkeypatch.setenv("TEST_SUITE_TIMEOUT_SECONDS", "0.01")
    monkeypatch.setenv("TEST_SUITE_SECONDS_PER_CASE", "10")
    assert _fake_browser_run(monkeypatch, 3) == ["", "", ""]


# --- run_project ----------------------------------------------------------------------

def test_project_budget_from_env(monkeypatch):
    monkeypatch.setenv("PROJECT_TIMEOUT_SECONDS", "2")
    monkeypatch.setattr(orchestrator, "ManagerAgent", Mock(return_value=Mock(run=Mock(return_value={
        "id": "x", "description": "x", "acceptance_criteria": [{"id": "AC-1", "text": "x"}]}))))
    architect = Mock(side_effect=AssertionError("Architect must not start after the budget"))
    monkeypatch.setattr(orchestrator, "ArchitectAgent", Mock(return_value=Mock(run=architect)))
    clock = Mock(side_effect=[10, 10, 13])  # start, before Manager, before Architect
    monkeypatch.setattr(orchestrator.time, "monotonic", clock)

    result = orchestrator.run_project("Build a counter.")

    assert result["status"] == "stopped"
    assert "Project time budget reached." in result["logs"]


def test_explicit_timeout_still_wins(monkeypatch):
    monkeypatch.setenv("PROJECT_TIMEOUT_SECONDS", "abc")  # not read when the caller passes a value
    monkeypatch.setattr(orchestrator, "ManagerAgent", Mock(side_effect=RuntimeError("stop here")))
    result = orchestrator.run_project("Build a counter.", timeout_seconds=50)
    assert result["status"] == "failed"


@pytest.mark.parametrize("name", ENV_NAMES)
def test_bad_env_fails_before_any_llm_call(monkeypatch, name):
    monkeypatch.setenv(name, "abc")
    manager = Mock()
    monkeypatch.setattr(orchestrator, "ManagerAgent", manager)
    with pytest.raises(budgets.BudgetConfigurationError, match=name):
        orchestrator.run_project("Build a counter.")
    manager.assert_not_called()
