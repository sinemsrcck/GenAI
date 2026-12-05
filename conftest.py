"""Empty on purpose: its presence makes pytest add the repo root to sys.path
regardless of how pytest is invoked (plain `pytest`, `python -m pytest`, an IDE
runner, ...), so `import agents.*`, `core.*`, `testing.*` resolve consistently.
"""
