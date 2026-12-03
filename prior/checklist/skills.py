"""Load a skill from markdown. The selector is a JSON block. Prose is not a selector."""

from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import ValidationError

from prior.checklist.models import Skill

_FENCE = re.compile(
    r"^[ \t]*```(?:json|tracemind-skill)[^\n]*\n(.*?)^[ \t]*```[ \t]*$",
    re.MULTILINE | re.DOTALL,
)


class SkillLoadError(ValueError):
    """The file has no structured applies_when selector. Nothing was inferred."""


def load_skill(path: Path | str) -> Skill:
    text = Path(path).read_text(encoding="utf-8")
    blocks = _FENCE.findall(text)
    if len(blocks) != 1:
        raise SkillLoadError(
            "skill file needs exactly one ```json or ```tracemind-skill block; prose is not a selector"
        )
    try:
        payload = json.loads(blocks[0])
    except json.JSONDecodeError as exc:
        raise SkillLoadError("skill block is not JSON; refusing to infer a selector") from exc
    if not isinstance(payload, dict):
        raise SkillLoadError("skill block must be a JSON object")
    applies = payload.get("applies_when", _MISSING)
    if applies is _MISSING or applies is None:
        raise SkillLoadError("skill has no applies_when selector")
    if not isinstance(applies, list) or not applies:
        raise SkillLoadError(
            "applies_when must be a non-empty list of {field, op, value} clauses, not prose"
        )
    for clause in applies:
        if not isinstance(clause, dict) or not isinstance(clause.get("field"), str) or not clause["field"].strip():
            raise SkillLoadError("applies_when clause is not structured; refusing to infer a selector")
        if "op" not in clause:
            raise SkillLoadError("applies_when clause is missing op")
    try:
        return Skill.model_validate(payload)
    except ValidationError as exc:
        raise SkillLoadError(f"skill selector failed validation: {exc}") from exc


_MISSING = object()
