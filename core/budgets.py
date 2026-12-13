"""Time budgets for the pipeline, configurable from the environment (.env).

Every value has a default equal to the value the code used before, so nothing changes
unless a variable is set. Values are read when they are needed (not at import), so a
changed .env takes effect on the next run.

    PROJECT_TIMEOUT_SECONDS      Whole pipeline (Manager .. Documentation).
                                 Default: 300 for run_project(), 900 in the Streamlit UI.
    TEST_SUITE_TIMEOUT_SECONDS   Browser test suite, all cases together. Default: 120.
    TEST_SUITE_SECONDS_PER_CASE  Optional scaling: the suite budget becomes
                                 max(TEST_SUITE_TIMEOUT_SECONDS, cases * this). Default: 0 (off).
    TEST_STEP_TIMEOUT_MS         One browser action or assertion (click, fill, wait ...),
                                 also the page load. Default: 5000.

LLM request timeouts are separate and stay in core/llm.py (LLM_TIMEOUT_SECONDS).
"""

from __future__ import annotations

import math
import os
from typing import Optional

from core.revision_policy import DEFAULT_TIMEOUT_SECONDS as DEFAULT_PROJECT_TIMEOUT_SECONDS

DEFAULT_TEST_SUITE_TIMEOUT_SECONDS = 120.0
DEFAULT_TEST_SUITE_SECONDS_PER_CASE = 0.0
DEFAULT_TEST_STEP_TIMEOUT_MS = 5000


class BudgetConfigurationError(ValueError):
    """An environment variable holds a value that is not a valid time budget."""


def env_number(name: str, default: float, *, allow_zero: bool = False) -> float:
    """Read a finite positive number (or >= 0 with allow_zero) from the environment.

    An unset or blank variable gives ``default``. Anything else that is not such a
    number raises BudgetConfigurationError naming the variable.
    """
    raw = os.getenv(name, "").strip()
    if not raw:
        return float(default)
    try:
        value = float(raw)
    except ValueError:
        raise BudgetConfigurationError(f"{name} must be a number, got {raw!r}.") from None
    if not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
        limit = "zero or positive" if allow_zero else "positive"
        raise BudgetConfigurationError(f"{name} must be a finite {limit} number, got {raw!r}.")
    return value


def project_timeout_seconds(default: float = DEFAULT_PROJECT_TIMEOUT_SECONDS) -> float:
    """Whole-pipeline budget: PROJECT_TIMEOUT_SECONDS, else ``default``."""
    return env_number("PROJECT_TIMEOUT_SECONDS", default)


def test_suite_timeout_seconds(case_count: Optional[int] = None) -> float:
    """Browser test-suite budget, scaled by the number of cases when
    TEST_SUITE_SECONDS_PER_CASE is set: max(base, case_count * per_case)."""
    base = env_number("TEST_SUITE_TIMEOUT_SECONDS", DEFAULT_TEST_SUITE_TIMEOUT_SECONDS)
    per_case = env_number("TEST_SUITE_SECONDS_PER_CASE", DEFAULT_TEST_SUITE_SECONDS_PER_CASE, allow_zero=True)
    if case_count is None or case_count <= 0 or per_case == 0:
        return base
    return max(base, case_count * per_case)


def test_step_timeout_ms() -> int:
    """Timeout of one browser action or assertion: TEST_STEP_TIMEOUT_MS, else 5000."""
    return max(1, round(env_number("TEST_STEP_TIMEOUT_MS", DEFAULT_TEST_STEP_TIMEOUT_MS)))


# Not tests: keep pytest from collecting the test_* helpers when they are imported into a test file.
test_suite_timeout_seconds.__test__ = False
test_step_timeout_ms.__test__ = False
