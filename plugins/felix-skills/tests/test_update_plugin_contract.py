"""验证 update-plugin 的双平台发现和仅用户触发契约。"""

from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
PLUGIN = ROOT / "plugins" / "felix-skills"
SKILL = PLUGIN / "skills" / "update-plugin"
SPEC = importlib.util.spec_from_file_location(
    "validate_skills", ROOT / "scripts" / "validate-skills.py"
)
assert SPEC is not None and SPEC.loader is not None
VALIDATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATOR)


class UpdatePluginContractTests(unittest.TestCase):
    def test_only_one_skill_entry_point(self) -> None:
        self.assertEqual(sorted(SKILL.rglob("SKILL.md")), [SKILL / "SKILL.md"])

    def test_both_platforms_discover_skill_once(self) -> None:
        discoverers = (
            (".claude-plugin", VALIDATOR.discover_claude_skill_dirs),
            (".codex-plugin", VALIDATOR.discover_codex_skill_dirs),
        )
        for platform, discover in discoverers:
            with self.subTest(platform=platform):
                manifest = json.loads(
                    (PLUGIN / platform / "plugin.json").read_text(encoding="utf-8")
                )
                skills, errors = discover(manifest)
                self.assertEqual(errors, [])
                self.assertEqual(
                    [path for path in skills if path.name == "update-plugin"],
                    [SKILL],
                )
                if platform == ".claude-plugin":
                    self.assertNotIn("./skills/update-plugin", manifest["skills"])

    def test_name_support_and_explicit_invocation_match(self) -> None:
        frontmatter = VALIDATOR.parse_frontmatter(SKILL / "SKILL.md")
        self.assertEqual(frontmatter["name"], "update-plugin")
        self.assertEqual(frontmatter["disable-model-invocation"], "true")
        display, description, implicit = VALIDATOR.parse_openai_sidecar(
            SKILL / "agents" / "openai.yaml"
        )
        self.assertEqual(display, "Update Plugin")
        self.assertTrue(description.strip())
        self.assertIs(implicit, False)
        compatibility = json.loads(
            (PLUGIN / "compatibility.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            compatibility["skills"]["update-plugin"]["support"],
            "claude-and-codex",
        )

    def test_readme_documents_manual_entry_point(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("/felix-skills:update-plugin", readme)
        self.assertIn(
            "[update-plugin](plugins/felix-skills/skills/update-plugin/SKILL.md)",
            readme,
        )


if __name__ == "__main__":
    unittest.main()
