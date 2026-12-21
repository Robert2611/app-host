"""Loading the JSON Schemas shipped with this package and turning schema
errors into readable issues."""

import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError


@dataclass(frozen=True)
class Issue:
    """One problem in a file: where it is and what is wrong."""

    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}" if self.path else self.message


@cache
def validator(name: str) -> Draft202012Validator:
    """Validator for schemas/<name>.schema.json."""
    text = files(__package__).joinpath("schemas", f"{name}.schema.json").read_text("utf-8")
    schema = json.loads(text)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def format_path(parts) -> str:
    """settings, 1, name -> settings[1].name"""
    out = ""
    for part in parts:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else str(part)
    return out


def issue_from_error(error: ValidationError, prefix: tuple = ()) -> Issue:
    path = format_path((*prefix, *error.absolute_path))
    instance = error.instance
    if error.validator == "type" and "string" in _as_list(error.validator_value) and isinstance(instance, (int, float)):
        # YAML reads 1000:1000 or 03:00 as a number unless it is quoted
        return Issue(path, f"must be a string, got the number {instance!r}; put the value in quotes")
    if error.validator == "pattern":
        description = error.schema.get("description")
        if description:
            return Issue(path, f"{instance!r} is not valid: {description}")
        return Issue(path, f"{instance!r} does not match the pattern {error.validator_value}")
    if error.validator == "const":
        return Issue(path, f"must be {error.validator_value!r}, got {instance!r}")
    return Issue(path, error.message)


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def schema_issues(name: str, data, prefix: tuple = ()) -> list[Issue]:
    """All schema errors of data, sorted by their position."""
    errors = sorted(validator(name).iter_errors(data), key=lambda e: [str(p) for p in e.absolute_path])
    return [issue_from_error(e, prefix) for e in errors]
