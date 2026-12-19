from skills.base import ConfigSkill, SkillConfig
from skills.loader import SkillRegistry


def make_registry():
    registry = SkillRegistry()
    registry.register_from_config(
        {
            "name": "alpha",
            "description": "Handles   alpha   tasks.",
            "triggers": "alpha",
            "instructions": "ALPHA INSTRUCTIONS",
            "allowed_tools": "tool_a, tool_b",
        }
    )
    registry.register_from_config(
        {
            "name": "beta",
            "description": "Handles beta tasks.",
            "instructions": "BETA INSTRUCTIONS",
        }
    )
    registry.register_from_config(
        {
            "name": "restricted",
            "description": "Uses only tool_c.",
            "instructions": "RESTRICTED INSTRUCTIONS",
            "allowed_tools": ["tool_c"],
        }
    )
    return registry


def test_catalog_contains_only_unloaded_skills():
    registry = make_registry()
    catalog = registry.get_catalog(exclude={"alpha"})
    assert "# Available Skills" in catalog
    assert "`beta`" in catalog
    assert "Handles beta tasks." in catalog
    assert "`restricted`" in catalog
    assert "`alpha`" not in catalog
    assert "ALPHA INSTRUCTIONS" not in catalog


def test_catalog_is_empty_when_all_loaded_or_registry_empty():
    registry = make_registry()
    assert registry.get_catalog(exclude={"alpha", "beta", "restricted"}) == ""
    assert SkillRegistry().get_catalog() == ""


def test_format_active_skills_preserves_order_and_deduplicates():
    registry = make_registry()
    prompt, names = registry.format_active_skills(["beta", "alpha", "beta", "missing"])
    assert names == ["beta", "alpha"]
    assert prompt.index("BETA INSTRUCTIONS") < prompt.index("ALPHA INSTRUCTIONS")
    assert prompt.startswith("# Active Skills (2)")


def test_allowed_tools_restrictions():
    registry = make_registry()
    assert registry.get_allowed_tools(["beta"]) is None
    assert registry.get_allowed_tools(["alpha"]) == {"tool_a", "tool_b"}
    assert registry.get_allowed_tools(["alpha", "restricted"]) == {"tool_a", "tool_b", "tool_c"}
    assert registry.get_allowed_tools(["beta", "restricted"]) == {"tool_c"}


def test_empty_allowed_tools_is_restriction_not_unrestricted():
    config = SkillConfig(name="locked", description="Locked", allowed_tools=[])
    skill = ConfigSkill(config=config, content="LOCKED")
    registry = SkillRegistry()
    registry.register(skill)
    assert registry.get_allowed_tools(["locked"]) == set()


def test_keyword_matching_has_no_default_skill_limit():
    registry = SkillRegistry()
    for index in range(12):
        registry.register_from_config(
            {
                "name": f"skill-{index}",
                "description": f"Skill {index}",
                "triggers": "common",
                "instructions": f"INSTRUCTIONS {index}",
            }
        )

    matches = registry.match_query("common")
    assert len(matches) == 12
    prompt, names = registry.get_combined_prompt("common")
    assert len(names) == 12
    assert "INSTRUCTIONS 0" in prompt
    assert "INSTRUCTIONS 11" in prompt
