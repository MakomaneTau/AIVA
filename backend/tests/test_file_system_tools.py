
import pytest

from app.services.tools.file_system_tools import (
    ListDirectoryTool,
    SearchFilesTool,
    ReadTextFileTool,
    CreateFolderTool,
    MoveFileTool,
)
from app.services.tools import file_system_tools


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(file_system_tools, "WORKSPACE", tmp_path)
    return tmp_path


def test_list_directory(workspace):
    (workspace / "example.txt").write_text("Hello", encoding="utf-8")
    (workspace / "documents").mkdir()

    result = ListDirectoryTool().execute({})

    assert len(result["entries"]) == 2


def test_search_files(workspace):
    (workspace / "notes.txt").write_text("Testing", encoding="utf-8")
    (workspace / "report.md").write_text("Report", encoding="utf-8")

    result = SearchFilesTool().execute({"query": "notes"})

    assert result["total_found"] == 1
    assert result["results"] == ["notes.txt"]


def test_read_text_file(workspace):
    (workspace / "notes.txt").write_text(
        "Hello AIVA",
        encoding="utf-8"
    )

    result = ReadTextFileTool().execute({"path": "notes.txt"})

    assert result["content"] == "Hello AIVA"


def test_reject_parent_directory_traversal(workspace):
    with pytest.raises(ValueError):
        ListDirectoryTool().execute({"path": "../"})


def test_reject_absolute_path(workspace):
    with pytest.raises(ValueError):
        ReadTextFileTool().execute({"path": str(workspace / "test.txt")})


def test_reject_unsupported_file_type(workspace):
    (workspace / "secret.exe").write_bytes(b"not text")

    with pytest.raises(ValueError):
        ReadTextFileTool().execute({"path": "secret.exe"})


def test_create_folder(workspace):
    result = CreateFolderTool().execute({"path": "documents"})

    assert result["status"] == "created"
    assert (workspace / "documents").is_dir()


def test_move_file(workspace):
    (workspace / "old.txt").write_text("Hello", encoding="utf-8")

    result = MoveFileTool().execute({
        "source": "old.txt",
        "destination": "new.txt",
    })

    assert result["status"] == "moved"
    assert (workspace / "new.txt").exists()
    assert not (workspace / "old.txt").exists()


def test_move_does_not_overwrite(workspace):
    (workspace / "old.txt").write_text("Old", encoding="utf-8")
    (workspace / "new.txt").write_text("Existing", encoding="utf-8")

    with pytest.raises(ValueError):
        MoveFileTool().execute({
            "source": "old.txt",
            "destination": "new.txt",
        })

    assert (workspace / "new.txt").read_text() == "Existing"


def test_modification_tools_require_confirmation():
    assert CreateFolderTool.requires_confirmation is True
    assert MoveFileTool.requires_confirmation is True
