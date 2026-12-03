
from unittest.mock import patch

import pytest

from app.services.tools.application_tools import ApplicationLauncherTool
from app.services.tools.tool_setup import create_tool_executor


def test_application_is_on_allowlist():
    tool = ApplicationLauncherTool()

    assert "vscode" in tool.ALLOWED_APPLICATIONS
    assert "notepad" in tool.ALLOWED_APPLICATIONS
    assert "explorer" in tool.ALLOWED_APPLICATIONS


def test_reject_unapproved_application():
    tool = ApplicationLauncherTool()

    with pytest.raises(ValueError):
        tool.execute({"app_name": "unknown_application"})


def test_reject_missing_application_name():
    tool = ApplicationLauncherTool()

    with pytest.raises(ValueError):
        tool.execute({})


@patch("app.services.tools.application_tools.subprocess.Popen")
@patch("app.services.tools.application_tools.shutil.which")
def test_launch_approved_application(mock_which, mock_popen):
    mock_which.return_value = r"C:\Windows\System32\notepad.exe"

    tool = ApplicationLauncherTool()
    result = tool.execute({"app_name": "notepad"})

    assert result["status"] == "launched"
    assert result["application"] == "notepad"

    mock_popen.assert_called_once_with(
        [r"C:\Windows\System32\notepad.exe"],
        shell=False,
        close_fds=True,
    )


@patch("app.services.tools.application_tools.shutil.which")
def test_application_not_found(mock_which):
    mock_which.return_value = None

    tool = ApplicationLauncherTool()

    with pytest.raises(ValueError):
        tool.execute({"app_name": "vscode"})


def test_launcher_requires_confirmation():
    tool = ApplicationLauncherTool()

    assert tool.requires_confirmation is True


def test_launcher_registered():
    executor = create_tool_executor()

    assert executor.registry.has_tool("launch_application")


@patch("app.services.tools.application_tools.subprocess.Popen")
@patch("app.services.tools.application_tools.shutil.which")
@patch("app.services.tools.application_tools.Path.is_file")
def test_chrome_resolves_from_installation_path(
    mock_is_file,
    mock_which,
    mock_popen,
):
    mock_which.return_value = None
    mock_is_file.return_value = True

    tool = ApplicationLauncherTool()
    result = tool.execute({"app_name": "chrome"})

    assert result["status"] == "launched"
    assert result["application"] == "chrome"


@patch("app.services.tools.application_tools.subprocess.Popen")
@patch("app.services.tools.application_tools.shutil.which")
@patch("app.services.tools.application_tools.Path.is_file")
def test_edge_resolves_from_installation_path(
    mock_is_file,
    mock_which,
    mock_popen,
):
    mock_which.return_value = None
    mock_is_file.return_value = True

    tool = ApplicationLauncherTool()
    result = tool.execute({"app_name": "edge"})

    assert result["status"] == "launched"
    assert result["application"] == "edge"
