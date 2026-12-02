import unittest
from pathlib import Path

from tracemind import SkillLoadError, load_skill

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "tests" / "fixtures" / "skills"


class SkillLoaderTests(unittest.TestCase):
    def test_loads_structured_selector(self) -> None:
        skill = load_skill(SKILLS / "fixture_skill.md")
        self.assertEqual(skill.id, "fixture_skill_decline")
        self.assertEqual(skill.action, "decline")
        self.assertEqual(skill.applies_when[0].field, "fixture_flag")
        self.assertEqual(skill.applies_when[0].op, "eq")
        self.assertIs(skill.applies_when[0].value, True)

    def test_rejects_prose_with_no_selector(self) -> None:
        with self.assertRaises(SkillLoadError) as caught:
            load_skill(SKILLS / "prose_only.md")
        self.assertIn("prose is not a selector", str(caught.exception))

    def test_rejects_prose_clause_instead_of_inferring(self) -> None:
        with self.assertRaises(SkillLoadError) as caught:
            load_skill(SKILLS / "prose_selector.md")
        self.assertIn("not prose", str(caught.exception))

    def test_rejects_missing_applies_when(self) -> None:
        path = SKILLS / "missing_selector.md"
        path.write_text(
            '```json\n{"id": "bare", "action": "decline"}\n```\n',
            encoding="utf-8",
        )
        self.addCleanup(path.unlink)
        with self.assertRaises(SkillLoadError) as caught:
            load_skill(path)
        self.assertIn("no applies_when", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
