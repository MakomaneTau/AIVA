from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError


class ToolArgumentValidator:
    """
    Validates tool arguments against each tool's JSON Schema.
    """

    @staticmethod
    def validate(
        schema: dict[str, Any],
        arguments: dict[str, Any],
    ) -> None:
        if not isinstance(schema, dict):
            raise ValueError("Tool input schema must be an object.")

        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must be an object.")

        try:
            Draft202012Validator.check_schema(schema)

            validator = Draft202012Validator(schema)
            errors = sorted(
                validator.iter_errors(arguments),
                key=lambda error: list(error.absolute_path),
            )

        except SchemaError as error:
            raise ValueError(
                "The registered tool has an invalid input schema."
            ) from error

        if errors:
            error = errors[0]

            location = ".".join(
                str(part) for part in error.absolute_path
            ) or "arguments"

            raise ValueError(
                f"Invalid tool arguments at '{location}': {error.message}"
            )
