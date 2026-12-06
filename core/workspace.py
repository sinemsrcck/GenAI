
from pathlib import Path

from core.schemas import GeneratedFile, check_safe_path


def save_files(
    files: list[GeneratedFile | dict],
    workspace_dir: str | Path,
) -> list[Path]:
    """Safely save generated files inside the workspace directory."""

    root = Path(workspace_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)

    saved_paths = []

    for file in files:
        # Support both dictionaries and GeneratedFile objects.
        validated_file = GeneratedFile.model_validate(file)

        # Validate the relative path.
        safe_path = check_safe_path(validated_file.path)

        # Resolve the destination.
        destination = (root / safe_path.replace("\\", "/")).resolve()

        # Prevent writing outside the workspace.
        if not destination.is_relative_to(root):
            raise ValueError(
                f"File path escapes workspace: {validated_file.path}"
            )

        # Create parent directories.
        destination.parent.mkdir(parents=True, exist_ok=True)

        # Write UTF-8 content.
        destination.write_text(
            validated_file.content,
            encoding="utf-8",
        )

        saved_paths.append(destination)

    return saved_paths
