
from pathlib import Path

from core.schemas import GeneratedFile, check_safe_path


def save_files(
    files: list[GeneratedFile],
    workspace_dir: str | Path,
) -> list[Path]:
    """Generated files are saved inside the workspace directory."""

    root = Path(workspace_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)

    saved_paths = []

    for file in files:
        # Check whether the relative file path is safe.
        safe_path = check_safe_path(file.path)

        # Determine the destination.
        destination = (root / safe_path.replace("\\", "/")).resolve()

        # Prevent writing outside the workspace.
        if not destination.is_relative_to(root):
            raise ValueError(
                f"File path escapes workspace: {file.path}"
            )

        # Create parent directories when needed.
        destination.parent.mkdir(parents=True, exist_ok=True)

        # Save the generated content.
        destination.write_text(file.content, encoding="utf-8")

        saved_paths.append(destination)

    return saved_paths
