"""Run the multi-agent stages one by one and show the real error of the first failing stage.

run_project only logs "<Stage> failed."; this prints the exception and the model's raw answer.

    python -m evaluation.debug_pipeline todo
"""
from __future__ import annotations

import sys
import traceback

from core import llm as shared_llm
from evaluation.acceptance import load_task


def main(argv: list) -> int:
    from agents.architect import ArchitectAgent
    from agents.developer import DeveloperAgent
    from agents.manager import ManagerAgent
    from agents.qa import QAAgent
    from agents.reviewer import ReviewerAgent

    task_id = argv[0] if argv else "todo"
    last = {}

    def spy(prompt: str) -> str:
        last["raw"] = shared_llm.llm(prompt)
        return last["raw"]

    stages = []
    try:
        req = ManagerAgent(spy).run(load_task(task_id)["request"]); stages.append("Manager")
        arch = ArchitectAgent(spy).run(req); stages.append("Architect")
        print("planned files:", [f["path"] for f in arch["files"]])
        files = DeveloperAgent(spy).run(req, arch); stages.append("Developer")
        QAAgent(spy).run(req, arch); stages.append("QA")
        ReviewerAgent(spy).run(req, arch, files); stages.append("Reviewer")
    except Exception:
        print("OK:", ", ".join(stages) or "-")
        traceback.print_exc()
        raw = last.get("raw", "")
        print(f"---- raw model answer ({len(raw)} chars), start ----\n{raw[:600]}")
        print(f"---- end ----\n{raw[-400:]}")
        return 1
    print("OK:", ", ".join(stages))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
