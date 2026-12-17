import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.services.tools.base import BaseTool


class ApplicationLauncherTool(BaseTool):
    name = "launch_application"
    description = (
        "Launches an approved application on the Windows computer. "
        "Available applications: vscode, notepad, explorer, "
        "terminal, chrome and edge."
    )

    input_schema = {
        "type": "object",
        "properties": {
            "app_name": {
                "type": "string",
                "enum": [
                    "vscode",
                    "notepad",
                    "explorer",
                    "terminal",
                    "chrome",
                    "edge",
                ],
            }
        },
        "required": ["app_name"],
        "additionalProperties": False,
    }

    requires_confirmation = True

    ALLOWED_APPLICATIONS = {
        "vscode": {
            "executable": "code",
            "paths": [],
        },
        "notepad": {
            "executable": "notepad.exe",
            "paths": [
                r"C:\Windows\System32\notepad.exe",
            ],
        },
        "explorer": {
            "executable": "explorer.exe",
            "paths": [
                r"C:\Windows\explorer.exe",
            ],
        },
        "terminal": {
            "executable": "wt.exe",
            "paths": [],
        },
        "chrome": {
            "executable": "chrome.exe",
            "paths": [
                os.path.join(
                    os.environ.get("PROGRAMFILES", ""),
                    "Google",
                    "Chrome",
                    "Application",
                    "chrome.exe",
                ),
            ],
        },
        "edge": {
            "executable": "msedge.exe",
            "paths": [
                os.path.join(
                    os.environ.get("PROGRAMFILES(X86)", ""),
                    "Microsoft",
                    "Edge",
                    "Application",
                    "msedge.exe",
                ),
            ],
        },
    }

    def _resolve_application(self, app_name: str) -> str | None:
        application = self.ALLOWED_APPLICATIONS[app_name]

        # First check PATH.
        executable_path = shutil.which(application["executable"])

        if executable_path:
            return executable_path

        # Then check explicitly approved installation paths.
        for path in application["paths"]:
            if path and Path(path).is_file():
                return path

        return None

    def available_applications(self) -> list[str]:
        return [
            name for name in self.input_schema["properties"]["app_name"]["enum"]
            if name in self.ALLOWED_APPLICATIONS and self._resolve_application(name)
        ]

    def _application_target(self, arguments: dict[str, Any]) -> tuple[str, str]:
        if not isinstance(arguments, dict):
            raise ValueError("Arguments must be an object.")

        app_name = arguments.get("app_name")

        if not isinstance(app_name, str):
            raise ValueError("Application name must be a string.")

        app_name = app_name.strip().lower()

        if app_name not in self.ALLOWED_APPLICATIONS:
            raise ValueError(
                f"Application '{app_name}' is not approved."
            )

        executable_path = self._resolve_application(app_name)

        if not executable_path:
            raise ValueError(
                f"{app_name} could not be found on this computer."
            )
        return app_name, executable_path

    def approval_details(self, arguments: dict[str, Any]) -> dict[str, str]:
        app_name, executable = self._application_target(arguments)
        path = str(Path(executable).resolve())
        return {
            "application": app_name,
            "executable": path,
            "prompt": f'Launch {app_name} from "{path}"?',
        }

    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        app_name, executable_path = self._application_target(arguments)

        subprocess.Popen(
            [executable_path],
            shell=False,
            close_fds=True,
        )

        return {
            "application": app_name,
            "executable": executable_path,
            "status": "launched",
        }
