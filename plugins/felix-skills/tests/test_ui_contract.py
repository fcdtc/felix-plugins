"""Regression tests for the single, explicit-only ui skill entry point."""

from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
PLUGIN = ROOT / "plugins" / "felix-skills"
UI = PLUGIN / "skills" / "ui"
SPEC = importlib.util.spec_from_file_location(
    "validate_skills", ROOT / "scripts" / "validate-skills.py"
)
assert SPEC is not None and SPEC.loader is not None
VALIDATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATOR)


class UiContractTests(unittest.TestCase):
    def test_ui_has_only_one_skill_entry_point(self) -> None:
        self.assertEqual(sorted(UI.rglob("SKILL.md")), [UI / "SKILL.md"])
        self.assertTrue((UI / "references" / "motion-effect" / "guide.md").is_file())

    def test_both_platforms_discover_ui_once(self) -> None:
        discoverers = (
            (".claude-plugin", VALIDATOR.discover_claude_skill_dirs),
            (".codex-plugin", VALIDATOR.discover_codex_skill_dirs),
        )
        for platform, discover in discoverers:
            with self.subTest(platform=platform):
                manifest = json.loads((PLUGIN / platform / "plugin.json").read_text())
                skills, errors = discover(manifest)
                self.assertEqual(errors, [])
                self.assertEqual([path for path in skills if path.name == "ui"], [UI])
                self.assertNotIn("oil-ui", [path.name for path in skills])
                self.assertNotIn("oil-motion-effect", [path.name for path in skills])

    def test_ui_name_and_invocation_policy_match(self) -> None:
        frontmatter = VALIDATOR.parse_frontmatter(UI / "SKILL.md")
        self.assertEqual(frontmatter["name"], "ui")
        self.assertEqual(frontmatter["disable-model-invocation"], "true")
        display, description, implicit = VALIDATOR.parse_openai_sidecar(
            UI / "agents" / "openai.yaml"
        )
        self.assertEqual(display, "ui")
        self.assertTrue(description.strip())
        self.assertIs(implicit, False)
        compatibility = json.loads((PLUGIN / "compatibility.json").read_text())
        self.assertEqual(compatibility["skills"]["ui"]["support"], "claude-and-codex")

    def test_entry_point_does_not_use_upstream_installers(self) -> None:
        text = (UI / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("oil-ui-pro", text)
        self.assertNotIn("check_update.sh", text)
        self.assertNotIn("check_update.py", text)
        self.assertNotIn("allowed-tools", VALIDATOR.parse_frontmatter(UI / "SKILL.md"))

    def test_internal_markdown_links_resolve(self) -> None:
        errors = [
            error
            for path in UI.rglob("*.md")
            for error in VALIDATOR.validate_markdown_links(path)
        ]
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
