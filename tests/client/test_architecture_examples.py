"""The examples in architecture.md must stay valid against the schemas."""

import json
import re
from pathlib import Path

import yaml

from app_host_client import StatusFile, parse_description
from app_host_client._schema import schema_issues

ARCHITECTURE = Path(__file__).parents[2] / "architecture.md"


def code_blocks(language: str) -> list[str]:
    text = ARCHITECTURE.read_text("utf-8")
    return re.findall(rf"```{language}\n(.*?)```", text, re.DOTALL)


def test_description_example():
    [block] = [b for b in code_blocks("yaml") if "format_version" in b]
    description = parse_description(yaml.safe_load(block))
    assert description.name == "brau-app"


def test_status_example():
    [block] = [b for b in code_blocks("json") if "format_version" in b]
    data = json.loads(block)
    assert schema_issues("status", data) == []
    assert StatusFile.from_dict(data).to_dict() == data
