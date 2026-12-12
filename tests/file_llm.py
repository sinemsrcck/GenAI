"""Fake LLM helpers for agents that generate one raw file per call (agents/file_generation.py)."""

import re


def file_answer(path, content):
    """A valid model answer for one file."""
    return f"<<<FILE {path}>>>\n{content}\n<<<END FILE {path}>>>"


def requested_path(prompt):
    """The file that the prompt asks for."""
    return re.search(r"^<<<FILE (.+)>>>$", prompt, re.MULTILINE).group(1)


class FileLLM:
    """Answers each prompt with the requested file.

    ``special`` maps a path to a list of raw answers (or exceptions) that are used first, in order.
    """

    def __init__(self, files, special=None):
        self.files = {f["path"]: f["content"] for f in files}
        self.special = {path: list(answers) for path, answers in (special or {}).items()}
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        path = requested_path(prompt)
        if self.special.get(path):
            answer = self.special[path].pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        return file_answer(path, self.files[path])

    @property
    def requested(self):
        return [requested_path(p) for p in self.prompts]
