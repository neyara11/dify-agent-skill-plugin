"""
Validation tests for the frontmatter-based custom_skills parser.

Covers all scenarios from the implementation plan:
- Single skill in new format -> successful registration
- Multiple skills -> all registered
- Comma-separated triggers -> correctly parsed into list
- YAML-list triggers -> work as before
- Empty input -> error, no crash
- Text without --- -> informative error
- Broken YAML in one block -> other blocks still load
"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from skills.loader import SkillRegistry
from skills.base import SkillConfig


def test_single_skill():
    """Один скил в новом формате — успешная регистрация."""
    registry = SkillRegistry()
    text = """---
name: my-skill
description: Test skill
triggers: test, example
priority: 5
---
# My Skill
These are the instructions.
"""
    count, err = registry.register_from_yaml(text)
    assert count == 1, f"Expected 1 skill, got {count}"
    assert err is None, f"Expected no error, got {err}"
    skill = registry.get("my-skill")
    assert skill is not None
    assert skill.config.name == "my-skill"
    assert skill.config.triggers == ["test", "example"]
    assert skill.config.priority == 5
    assert "These are the instructions" in skill.content
    print("PASS: test_single_skill")


def test_multiple_skills():
    """Несколько скилов — все регистрируются."""
    registry = SkillRegistry()
    text = """---
name: skill-a
description: Skill A
triggers: a1, a2
priority: 3
---
Instructions for skill A.

---
name: skill-b
description: Skill B
triggers:
  - b1
  - b2
priority: 7
---
Instructions for skill B.
"""
    count, err = registry.register_from_yaml(text)
    assert count == 2, f"Expected 2 skills, got {count}"
    assert err is None, f"Expected no error, got {err}"
    assert registry.get("skill-a") is not None
    assert registry.get("skill-b") is not None
    print("PASS: test_multiple_skills")


def test_comma_triggers():
    """Триггеры через запятую — корректно разбираются в список."""
    config = SkillConfig(
        name="test",
        description="test",
        triggers="word1, word2,  word3",
        priority=0,
    )
    assert config.triggers == ["word1", "word2", "word3"], \
        f"Expected ['word1', 'word2', 'word3'], got {config.triggers}"
    print("PASS: test_comma_triggers")


def test_yaml_list_triggers():
    """Триггеры YAML-списком — работают как раньше."""
    config = SkillConfig(
        name="test",
        description="test",
        triggers=["WORD1", " Word2 "],
        priority=0,
    )
    assert config.triggers == ["word1", "word2"], \
        f"Expected ['word1', 'word2'], got {config.triggers}"
    print("PASS: test_yaml_list_triggers")


def test_empty_input():
    """Пустой ввод — ошибка, не крашится."""
    registry = SkillRegistry()
    count, err = registry.register_from_yaml("")
    assert count == 0
    assert err == "Empty input", f"Expected 'Empty input', got {err}"
    count, err = registry.register_from_yaml("   ")
    assert count == 0
    assert err == "Empty input"
    print("PASS: test_empty_input")


def test_no_frontmatter():
    """Текст без --- — информативная ошибка."""
    registry = SkillRegistry()
    count, err = registry.register_from_yaml("just plain text")
    assert count == 0
    assert "No frontmatter blocks found" in err, f"Got: {err}"
    print("PASS: test_no_frontmatter")


def test_broken_yaml_one_block():
    """Битый YAML в одном блоке — остальные блоки грузятся."""
    registry = SkillRegistry()
    text = """---
name: good-skill
description: This one is valid
triggers: test
---
Good instructions.

---
: broken yaml !!! this is not valid
---
Broken instructions.

---
name: another-good
description: Also valid
triggers: another
---
More good instructions.
"""
    count, err = registry.register_from_yaml(text)
    assert count == 2, f"Expected 2 skills (broken block skipped), got {count}"
    assert err is not None  # should have error for broken block
    assert "YAML parse error" in err
    assert registry.get("good-skill") is not None
    assert registry.get("another-good") is not None
    print("PASS: test_broken_yaml_one_block")


def test_missing_name():
    """Нет name в блоке — пропускается с ошибкой."""
    registry = SkillRegistry()
    text = """---
description: No name here
triggers: test
---
Instructions.
"""
    count, err = registry.register_from_yaml(text)
    assert count == 0
    assert "Missing 'name' field" in err
    print("PASS: test_missing_name")


def test_empty_instructions():
    """Пустое тело инструкций — ок, пустые инструкции."""
    registry = SkillRegistry()
    text = """---
name: empty-body
description: No instructions
triggers: test
---
"""
    count, err = registry.register_from_yaml(text)
    assert count == 1, f"Expected 1 skill, got {count}"
    assert err is None
    skill = registry.get("empty-body")
    assert skill is not None
    assert skill.content == ""
    print("PASS: test_empty_instructions")


def test_trailing_separator():
    """Висячий --- в конце без тела — ок, пустое тело."""
    registry = SkillRegistry()
    text = """---
name: trailing
description: Trailing separator
triggers: test
---
"""
    count, err = registry.register_from_yaml(text)
    assert count == 1, f"Expected 1 skill, got {count}"
    assert err is None
    print("PASS: test_trailing_separator")


def test_text_before_first_separator_ignored():
    """Текст до первого --- игнорируется."""
    registry = SkillRegistry()
    text = """Some preamble text here.

---
name: real-skill
description: Real skill
triggers: real
---
Instructions after preamble.
"""
    count, err = registry.register_from_yaml(text)
    assert count == 1, f"Expected 1 skill, got {count}"
    assert err is None
    assert registry.get("real-skill") is not None
    print("PASS: test_text_before_first_separator_ignored")


if __name__ == "__main__":
    test_single_skill()
    test_multiple_skills()
    test_comma_triggers()
    test_yaml_list_triggers()
    test_empty_input()
    test_no_frontmatter()
    test_broken_yaml_one_block()
    test_missing_name()
    test_empty_instructions()
    test_trailing_separator()
    test_text_before_first_separator_ignored()
    print("\nAll tests passed!")
