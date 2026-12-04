import pytest

from app.services.tools.validator import ToolArgumentValidator


SCHEMA = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
        },
        "recursive": {
            "type": "boolean",
        },
    },
    "required": ["path"],
    "additionalProperties": False,
}


def test_accepts_valid_arguments():
    ToolArgumentValidator.validate(
        SCHEMA,
        {"path": "documents", "recursive": True},
    )


def test_rejects_missing_required_arguments():
    with pytest.raises(ValueError, match="path"):
        ToolArgumentValidator.validate(
            SCHEMA,
            {},
        )


def test_rejects_incorrect_argument_types():
    with pytest.raises(ValueError, match="string"):
        ToolArgumentValidator.validate(
            SCHEMA,
            {"path": 123},
        )


def test_rejects_unknown_arguments():
    with pytest.raises(ValueError):
        ToolArgumentValidator.validate(
            SCHEMA,
            {
                "path": "documents",
                "unknown": "value",
            },
        )

def test_rejects_non_object_arguments():
    with pytest.raises(ValueError, match="object"):
        ToolArgumentValidator.validate(
            SCHEMA,
            ["documents"],
        )
