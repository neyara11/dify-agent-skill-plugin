from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_strategy_parameters_are_renderable_by_dify_113_agent_form():
    schema = yaml.safe_load((ROOT / "strategies" / "skill_agent.yaml").read_text(encoding="utf-8"))
    parameters = {parameter["name"]: parameter for parameter in schema["parameters"]}

    supported_types = {
        "model-selector",
        "array[tools]",
        "string",
        "number",
        "boolean",
    }
    assert all(parameter["type"] in supported_types for parameter in parameters.values())
    assert "select" not in {parameter["type"] for parameter in parameters.values()}

    auto_selection = parameters["auto_skill_selection"]
    assert auto_selection["type"] == "boolean"
    assert auto_selection["default"] is False
    assert "skill_selection_mode" not in parameters
