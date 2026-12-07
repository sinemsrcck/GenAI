
import os
import stat
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def create_zip(workspace_dir: str | Path) -> bytes:
    """Package workspace files into a ZIP without following links."""

    root = Path(workspace_dir).resolve()

    if not root.is_dir():
        raise FileNotFoundError(
            f"Workspace directory not found: {root}"
        )

    zip_buffer = BytesIO()

    with ZipFile(zip_buffer, "w", compression=ZIP_DEFLATED) as archive:

        def add_directory(directory: Path) -> None:
            with os.scandir(directory) as entries:
                items = sorted(entries, key=lambda entry: entry.name)

            for entry in items:
                path = Path(entry.path)

                # Reject symbolic links and Windows junctions.
                info = entry.stat(follow_symlinks=False)

                is_reparse_point = bool(
                    getattr(info, "st_file_attributes", 0)
                    & stat.FILE_ATTRIBUTE_REPARSE_POINT
                )

                if entry.is_symlink() or is_reparse_point:
                    raise ValueError(
                        f"Links are not allowed in workspace: {path}"
                    )

                resolved = path.resolve()

                if not resolved.is_relative_to(root):
                    raise ValueError(
                        f"File escapes workspace: {path}"
                    )

                if entry.is_dir(follow_symlinks=False):
                    add_directory(path)

                elif entry.is_file(follow_symlinks=False):
                    relative_path = path.relative_to(root)
                    archive.write(
                        path,
                        arcname=relative_path.as_posix(),
                    )

        add_directory(root)

    return zip_buffer.getvalue()
