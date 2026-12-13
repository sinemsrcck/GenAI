
from pathlib import Path

from core.schemas import GeneratedFile, check_safe_path


def save_files(
    files: list[GeneratedFile | dict],
    workspace_dir: str | Path,
) -> list[Path]:
    """Safely save multiple generated files inside a workspace."""

    root = Path(workspace_dir).resolve()

    # Validate all files before writing anything.
    prepared_files = []
    seen_paths = set()

    for file in files:
        validated_file = GeneratedFile.model_validate(file)
        safe_path = check_safe_path(validated_file.path)

        # Normalize Windows and POSIX separators.
        relative_path = safe_path.replace("\\", "/")
        destination = (root / relative_path).resolve()

        # Prevent writing outside the workspace.
        if not destination.is_relative_to(root):
            raise ValueError(
                f"File path escapes workspace: {validated_file.path}"
            )

        # Detect duplicate paths, including case differences on Windows.
        normalized_key = str(destination).casefold()

        if normalized_key in seen_paths:
            raise ValueError(
                f"Duplicate file path: {validated_file.path}"
            )

        seen_paths.add(normalized_key)
        prepared_files.append(
            (destination, validated_file.content)
        )

    # Create workspace only after validation succeeds.
    root.mkdir(parents=True, exist_ok=True)

    saved_paths = []

    for destination, content in prepared_files:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")
        saved_paths.append(destination)

    return saved_paths
