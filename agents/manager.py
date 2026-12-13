"""Turn a natural-language web app request into validated requirements."""

import json
from pathlib import Path

from core import llm as shared_llm
from core.schemas import LLMCallable, SchemaValidationError, validate_output

DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "manager.txt"
MAX_RETRY_DETAIL_CHARS = 1500


class ManagerAgentError(Exception):
    """Raised for invalid requests or failed requirements generation.

    ``detail`` may quote model output: it is only sent back to the model on a retry.
    """

    def __init__(self, message: str, detail: str | None = None):
        super().__init__(message)
        self.detail = detail


def build_prompt(request: str, template: str | None = None) -> str:
    """Render a validated request as JSON in the Manager prompt."""
    if not isinstance(request, str) or not request.strip():
        raise ManagerAgentError("Request must be a non-empty string.")
    if template is None:
        try:
            template = DEFAULT_PROMPT_PATH.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raise ManagerAgentError("Cannot read the Manager prompt template.") from None
    return template.replace("{{REQUEST}}", json.dumps(request, ensure_ascii=False))


def _reject_duplicate_keys(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ManagerAgentError("LLM response JSON contains a duplicate key.")
        result[key] = value
    return result


def parse_response(raw: str) -> dict:
    """Validate the model response without exposing its contents in errors."""
    if not isinstance(raw, str):
        raise ManagerAgentError("LLM response must be a string.")
    try:
        data = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    except (ValueError, RecursionError):
        raise ManagerAgentError("LLM response is not valid JSON.") from None

    # Checked before the schema, so a retry removes the field instead of repairing it.
    # The orchestrator cannot build feature by feature yet.
    if isinstance(data, dict) and data.get("features"):
        raise ManagerAgentError('Requirements must not contain a "features" field; remove it.')

    try:
        requirements = validate_output("requirements", data)
    except SchemaValidationError as exc:
        # Schema errors may contain model-supplied keys or values.
        raise ManagerAgentError(
            "LLM response does not match the requirements schema.", detail=str(exc)
        ) from None

    if not requirements["id"].strip() or not requirements["description"].strip():
        raise ManagerAgentError("Requirements id and description must be non-empty.")

    seen_ids = set()
    for index, criterion in enumerate(requirements["acceptance_criteria"]):
        criterion_id = criterion["id"].strip()
        if not criterion_id or not criterion["text"].strip():
            raise ManagerAgentError(f"Acceptance criterion {index + 1} must have a non-empty id and text.")
        if criterion_id in seen_ids:
            raise ManagerAgentError("Acceptance criterion ids must be unique.")
        seen_ids.add(criterion_id)
    return requirements


class ManagerAgent:
    """Generate structured requirements through an injectable LLM callable."""

    def __init__(self, llm: LLMCallable | None = None, prompt_template: str | None = None):
        self.llm = shared_llm.llm if llm is None else llm
        self.prompt_template = prompt_template

    def _ask(self, prompt: str) -> str:
        try:
            return self.llm(prompt)
        except Exception:
            raise ManagerAgentError("LLM call failed while generating requirements.") from None

    def run(self, request: str) -> dict:
        """Return a Requirements-compatible dict.

        An answer that fails validation is retried once, with the error appended to the
        prompt. A failed LLM call is not retried.
        """
        prompt = build_prompt(request, self.prompt_template)
        raw = self._ask(prompt)
        try:
            return parse_response(raw)
        except ManagerAgentError as exc:
            first = exc
        reason = (first.detail or str(first))[:MAX_RETRY_DETAIL_CHARS]
        raw = self._ask(
            f"{prompt}\n\nYOUR PREVIOUS ANSWER WAS REJECTED:\n{reason}\n"
            "Return a new, complete JSON object that fixes this problem."
        )
        try:
            return parse_response(raw)
        except ManagerAgentError as second:
            # Raised inside the except block: the orchestrator classifies it by its context.
            raise ManagerAgentError(
                f"Requirements are still invalid after one retry. "
                f"First attempt: {first} Second attempt: {second}"
            ) from None
