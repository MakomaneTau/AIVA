import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from app.services.tools.base import BaseTool


WORKSPACE = Path(__file__).resolve().parents[4] / "workspace"

MAX_FILE_SIZE = 1_000_000  # 1 MB

ALLOWED_TEXT_EXTENSIONS = {
    ".txt", ".md", ".py", ".js", ".ts",
    ".tsx", ".jsx", ".json", ".html",
    ".css", ".sql", ".yaml", ".yml",
    ".toml", ".ini", ".csv", ".log",
}


def resolve_workspace_path(relative_path: str) -> Path:
    """
    Resolve a user-supplied path while preventing access outside
    the configured workspace.
    """

    if not isinstance(relative_path, str):
        raise ValueError("Path must be a string.")

    relative_path = relative_path.strip() or "."

    supplied_path = Path(relative_path)

    if supplied_path.anchor:
        raise ValueError("Paths must be relative to the workspace.")

    if ".." in supplied_path.parts:
        raise ValueError("Parent directory traversal is not allowed.")

    root = WORKSPACE.resolve()
    candidate = root

    # Reject symbolic links in every existing path component.
    for part in supplied_path.parts:
        if part in ("", "."):
            continue

        if os.name == "nt" and (part.endswith((".", " ")) or ":" in part):
            raise ValueError("Windows path components cannot end in a dot or space or contain a colon.")
        if any(ord(character) < 32 for character in part):
            raise ValueError("Path components cannot contain control characters.")

        candidate = candidate / part

        if candidate.is_symlink():
            raise ValueError("Symbolic links are not allowed.")

    target = candidate.resolve()

    if not target.is_relative_to(root):
        raise ValueError("Access outside the workspace is not allowed.")

    return target


class ListDirectoryTool(BaseTool):
    name = "list_directory"
    description = "Lists files and folders inside the AIVA workspace."

    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
        },
        "required": [],
        "additionalProperties": False,
    }

    def execute(self, arguments: dict[str, Any]) -> dict:
        path = resolve_workspace_path(arguments.get("path", "."))

        if not path.exists() or not path.is_dir():
            raise ValueError("Directory does not exist.")

        entries = []

        for item in sorted(path.iterdir(), key=lambda p: p.name.lower()):
            if item.is_symlink():
                continue

            entries.append({
                "name": item.name,
                "type": "directory" if item.is_dir() else "file",
                "size_bytes": item.stat().st_size if item.is_file() else None,
            })

        return {
            "path": str(path.relative_to(WORKSPACE.resolve())),
            "entries": entries,
        }


class SearchFilesTool(BaseTool):
    name = "search_files"
    description = "Searches for files by name inside the AIVA workspace."

    input_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
        },
        "required": ["query"],
        "additionalProperties": False,
    }

    def execute(self, arguments: dict[str, Any]) -> dict:
        query = arguments.get("query")

        if not isinstance(query, str) or not query.strip():
            raise ValueError("A search query is required.")

        query = query.strip().lower()
        root = resolve_workspace_path(".")

        results = []

        for current, directories, files in os.walk(
            root, followlinks=False
        ):
            # Do not traverse symbolic-link directories.
            directories[:] = [
                name for name in directories
                if not (Path(current) / name).is_symlink()
            ]

            for filename in files:
                file_path = Path(current) / filename

                if file_path.is_symlink():
                    continue

                if query in filename.lower():
                    results.append(
                        str(file_path.relative_to(root))
                    )

        return {
            "query": query,
            "results": results[:100],
            "total_found": len(results),
        }


class ReadTextFileTool(BaseTool):
    name = "read_text_file"
    description = (
        "Reads a supported text file inside the AIVA workspace. "
        "Maximum file size is 1 MB."
    )

    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
        },
        "required": ["path"],
        "additionalProperties": False,
    }

    def execute(self, arguments: dict[str, Any]) -> dict:
        path = resolve_workspace_path(arguments.get("path"))

        if not path.is_file():
            raise ValueError("File does not exist.")

        if path.is_symlink():
            raise ValueError("Symbolic links are not allowed.")

        if path.suffix.lower() not in ALLOWED_TEXT_EXTENSIONS:
            raise ValueError("This file type is not supported.")

        if path.stat().st_size > MAX_FILE_SIZE:
            raise ValueError("File exceeds the 1 MB size limit.")

        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise ValueError("File is not valid UTF-8 text.")

        return {
            "path": str(path.relative_to(WORKSPACE.resolve())),
            "content": content,
            "size_bytes": path.stat().st_size,
        }


class CreateFileTool(BaseTool):
    name = "create_file"
    description = (
        "Create a new UTF-8 text or source file after user approval. "
        "Supply a workspace-relative path such as hello.py and the complete file content. "
        "Existing files cannot be overwritten. Maximum size 1 MB."
    )
    requires_confirmation = True
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "minLength": 1},
            "content": {"type": "string", "description": "Literal file text, without Markdown code fences."},
        },
        "required": ["path", "content"],
        "additionalProperties": False,
    }

    @staticmethod
    def _target(arguments: dict[str, Any]) -> tuple[Path, bytes]:
        path = resolve_workspace_path(arguments["path"])
        if path.suffix.lower() not in ALLOWED_TEXT_EXTENSIONS:
            raise ValueError("This file type is not supported.")
        if path.exists():
            raise ValueError("The destination already exists.")
        if path.parent != WORKSPACE.resolve() and not path.parent.is_dir():
            raise ValueError("Destination directory does not exist.")
        data = arguments["content"].encode("utf-8")
        if len(data) > MAX_FILE_SIZE:
            raise ValueError("File exceeds the 1 MB size limit.")
        return path, data

    def approval_details(self, arguments: dict[str, Any]) -> dict[str, str]:
        path, data = self._target(arguments)
        return {
            "workspace": str(WORKSPACE.resolve()),
            "destination": str(path),
            "prompt": f'Create file "{path}" with {len(data)} bytes?',
        }

    def execute(self, arguments: dict[str, Any]) -> dict:
        path, data = self._target(arguments)
        root = WORKSPACE.resolve()
        root.mkdir(exist_ok=True)
        # Publish only a complete file, without replacing a concurrent creation.
        with TemporaryDirectory(dir=path.parent) as staging:
            draft = Path(staging) / "content"
            draft.write_bytes(data)
            try:
                os.link(draft, path)
            except FileExistsError:
                raise ValueError("The destination already exists.") from None
        return {"status": "created", "path": str(path.relative_to(root)), "size_bytes": len(data)}


class CreateFolderTool(BaseTool):
    name = "create_folder"
    description = "Creates a new folder inside the AIVA workspace."

    requires_confirmation = True

    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
        },
        "required": ["path"],
        "additionalProperties": False,
    }

    def approval_details(self, arguments: dict[str, Any]) -> dict[str, str]:
        workspace = WORKSPACE.resolve()
        destination = resolve_workspace_path(arguments["path"])
        return {
            "workspace": str(workspace),
            "destination": str(destination),
            "prompt": f'Create folder "{destination}" inside workspace "{workspace}"?',
        }

    def execute(self, arguments: dict[str, Any]) -> dict:
        path = resolve_workspace_path(arguments.get("path"))

        if path.exists():
            raise ValueError("The folder or path already exists.")

        path.mkdir(parents=True, exist_ok=False)

        return {
            "status": "created",
            "path": str(path.relative_to(WORKSPACE.resolve())),
        }


class MoveFileTool(BaseTool):
    name = "move_file"
    description = (
        "Moves a file from one location to another within the "
        "AIVA workspace. Existing destinations are never overwritten."
    )

    requires_confirmation = True

    input_schema = {
        "type": "object",
        "properties": {
            "source": {"type": "string"},
            "destination": {"type": "string"},
        },
        "required": ["source", "destination"],
        "additionalProperties": False,
    }

    @staticmethod
    def _paths(arguments: dict[str, Any]) -> tuple[Path, Path]:
        return (
            resolve_workspace_path(arguments.get("source")),
            resolve_workspace_path(arguments.get("destination")),
        )

    def approval_details(self, arguments: dict[str, Any]) -> dict[str, str]:
        source, destination = self._paths(arguments)
        return {
            "workspace": str(WORKSPACE.resolve()),
            "source": str(source),
            "destination": str(destination),
            "prompt": f'Move file "{source}" to "{destination}"?',
        }

    def execute(self, arguments: dict[str, Any]) -> dict:
        source, destination = self._paths(arguments)

        if source.is_symlink() or destination.is_symlink():
            raise ValueError("Symbolic links are not allowed.")

        if not source.is_file():
            raise ValueError("Source must be an existing file.")

        if destination.exists():
            raise ValueError("Destination already exists.")

        if not destination.parent.is_dir():
            raise ValueError("Destination directory does not exist.")

        shutil.move(str(source), str(destination))

        return {
            "status": "moved",
            "source": str(source.relative_to(WORKSPACE.resolve())),
            "destination": str(destination.relative_to(WORKSPACE.resolve())),
        }
