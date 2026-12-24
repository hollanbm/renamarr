import json
from dataclasses import asdict
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft7Validator
from schema import Schema

from config_schema import CONFIG_SCHEMA, MAX_INTERVAL_DAYS

EDITOR_SCHEMA = json.loads(Path("docs/config.schema.json").read_text())
FULL_CONFIG = Path("example/config.full.yml.example")


def test_editor_schema_is_valid() -> None:
    Draft7Validator.check_schema(EDITOR_SCHEMA)


@pytest.mark.parametrize("path", sorted(Path("example").rglob("config*.yml.example")))
def test_example_matches_editor_and_runtime_schemas(path: Path) -> None:
    config = yaml.safe_load(path.read_text())
    Draft7Validator(EDITOR_SCHEMA).validate(config)
    Schema(CONFIG_SCHEMA).validate(config)


def test_full_config_shows_runtime_defaults() -> None:
    config = yaml.safe_load(FULL_CONFIG.read_text())
    documented = config["sonarr"][0].pop("renamarr")
    defaults = Schema(CONFIG_SCHEMA).validate(config)["sonarr"][0]["renamarr"]
    defaults["schedule"]["interval"] = defaults["schedule"]["interval"]._asdict()
    defaults["command_polling"] = asdict(defaults["command_polling"])
    assert documented == defaults


def _field_paths(node: dict[str, object], prefix: str = "") -> set[str]:
    # The editor schema shares definitions via $ref. The runtime schema uses allOf.
    if "$ref" in node:
        name = str(node["$ref"]).removeprefix("#/definitions/")
        return _field_paths(EDITOR_SCHEMA["definitions"][name], prefix)

    paths: set[str] = set()
    if isinstance(properties := node.get("properties"), dict):
        for name, field in properties.items():
            path = f"{prefix}.{name}" if prefix else name
            paths.add(path)
            paths.update(_field_paths(field, path))
    if isinstance(parts := node.get("allOf"), list):
        for part in parts:
            paths.update(_field_paths(part, prefix))
    if isinstance(items := node.get("items"), dict):
        paths.update(_field_paths(items, prefix))
    return paths


def test_editor_offers_every_runtime_field() -> None:
    runtime = Schema(CONFIG_SCHEMA).json_schema("renamarr")
    assert _field_paths(EDITOR_SCHEMA) == _field_paths(runtime)


def test_editor_defaults_match_full_config() -> None:
    job = yaml.safe_load(FULL_CONFIG.read_text())["sonarr"][0]["renamarr"]
    definitions = EDITOR_SCHEMA["definitions"]
    for section, settings in (
        ("job", job),
        ("schedule", job["schedule"]),
        ("command_polling", job["command_polling"]),
    ):
        properties = definitions[section]["properties"]
        for name, value in settings.items():
            if "$ref" not in properties[name]:
                assert properties[name]["default"] == value, (section, name)

    units = definitions["schedule"]["properties"]["interval"]["properties"]
    for unit, per_day in (("days", 1), ("hours", 24), ("minutes", 1440)):
        assert units[unit]["maximum"] == MAX_INTERVAL_DAYS * per_day
        assert units[unit]["default"] == 0


@pytest.mark.parametrize(
    "instance",
    [
        pytest.param({}, id="missing-key"),
        pytest.param({"api_key": "  "}, id="blank-key"),
        pytest.param({"api_key": "${KEY}", "api_key_file": "key"}, id="two-keys"),
        pytest.param({"api_key_file": "key", "dry_run": True}, id="unknown-option"),
        pytest.param(
            {"api_key_file": "key", "renamarr": {"enabled": "true"}},
            id="string-boolean",
        ),
    ],
)
def test_editor_rejects_invalid_instance(instance: dict[str, object]) -> None:
    connection = {"name": "tv", "url": "https://sonarr.example.org"}
    assert not Draft7Validator(EDITOR_SCHEMA).is_valid(
        {"sonarr": [connection | instance]}
    )
