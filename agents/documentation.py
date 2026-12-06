
"""Documentation Agent: generates a README for the created web application."""

import json
import re
from pathlib import Path
from typing import Optional

from core.schemas import GeneratedFile, LLMCallable


DEFAULT_PROMPT_PATH = (
    Path(__file__).resolve().parent.parent
    / "prompts"
    / "documentation.txt"
)

_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")


class DocumentationAgentError(Exception):
    """Raised when documentation generation fails."""


def load_prompt_template(path: Path = DEFAULT_PROMPT_PATH) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DocumentationAgentError(
            f"Cannot read documentation prompt: {exc}"
        ) from exc


def build_prompt(
    requirements: dict,
    files: list[GeneratedFile],
    template: Optional[str] = None,
) -> str:
    """Prepare the documentation prompt."""

    if not isinstance(requirements, dict):
        raise DocumentationAgentError(
            "requirements must be a dictionary."
        )

    try:
        validated_files = [
            GeneratedFile.model_validate(file)
            for file in files
        ]

        requirements_json = json.dumps(
            requirements, indent=2, ensure_ascii=False
        )

        files_json = json.dumps(
            [file.model_dump() for file in validated_files],
            indent=2,
            ensure_ascii=False,
        )

    except (ValueError, TypeError) as exc:
        raise DocumentationAgentError(
            f"Invalid documentation input: {exc}"
        ) from exc

    if template is None:
        template = load_prompt_template()

    values = {
        "REQUIREMENTS": requirements_json,
        "FILES": files_json,
    }

    return _PLACEHOLDER.sub(
        lambda match: values.get(
            match.group(1), match.group(0)
        ),
        template,
    )


def parse_response(raw: str) -> GeneratedFile:
    """Validate the README returned by the LLM."""

    if not isinstance(raw, str):
        raise DocumentationAgentError(
            "LLM response must be a string."
        )

    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise DocumentationAgentError(
            f"Invalid JSON response: {exc}"
        ) from exc

    if not isinstance(data, dict):
        raise DocumentationAgentError(
            "LLM response must be a JSON object."
        )

    if set(data.keys()) != {"path", "content"}:
        raise DocumentationAgentError(
            "Response must contain only path and content."
        )

    if data["path"] != "README.md":
        raise DocumentationAgentError(
            "Documentation path must be README.md."
        )

    if (
        not isinstance(data["content"], str)
        or not data["content"].strip()
    ):
        raise DocumentationAgentError(
            "README content must be a non-empty string."
        )

    try:
        return GeneratedFile.model_validate(data)
    except ValueError as exc:
        raise DocumentationAgentError(
            f"Invalid README file: {exc}"
        ) from exc


class DocumentationAgent:
    def __init__(
        self,
        llm: LLMCallable,
        prompt_template: Optional[str] = None,
    ):
        self.llm = llm
        self.prompt_template = prompt_template

    def run(
        self,
        requirements: dict,
        files: list[GeneratedFile],
    ) -> GeneratedFile:
        """Generate README.md without writing to disk."""

        prompt = build_prompt(
            requirements,
            files,
            self.prompt_template,
        )

        try:
            raw = self.llm(prompt)
        except Exception as exc:
            raise DocumentationAgentError(
                f"LLM call failed: {exc}"
            ) from exc

        return parse_response(raw)

def create_documentation_hook(llm: LLMCallable):
    """Create a documentation callback compatible with run_project."""

    agent = DocumentationAgent(llm)

    def documentation(
        requirements: dict,
        architecture: dict,
        files: list,
    ) -> str:
        """Return README text for the orchestrator."""
        result = agent.run(requirements, files)
        return result.content

    return documentation
