"""The npm publish workflow has to check the repo out before any step runs in `sdk/`.

Job-level `defaults.run.working-directory: sdk` applies to every `run:` step, and
before a checkout `sdk/` does not exist on the runner, so a `run:` step ahead of
`actions/checkout` fails to start. This test reads the workflow as text -- PyYAML
is not a dependency of the project, and a test that needs one would not run in CI.
"""

from __future__ import annotations

import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "publish-npm.yml"
GATE = "Refuse to publish without a token"
TOKEN_ERROR = (
    "::error title=NPM_TOKEN is missing::Tag ${GITHUB_REF_NAME} was pushed but NPM_TOKEN is not set"
)


def _steps(text: str) -> tuple[str, ...]:
    """Each step of the job, as its `uses:` or `name:` line, in the order the file declares them."""

    steps: list[str] = []
    inside = False
    for line in text.splitlines():
        if not inside:
            inside = line.strip() == "steps:"
            continue
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        if indent <= 4:
            break
        stripped = line.strip()
        if indent == 6 and stripped.startswith("- "):
            steps.append(stripped[2:])
    return tuple(steps)


class PublishWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.steps = _steps(self.text)

    def test_the_repository_is_checked_out_before_anything_runs(self) -> None:
        self.assertEqual(self.steps[0], "uses: actions/checkout@v7")
        self.assertEqual(sum(step.startswith("uses: actions/checkout@") for step in self.steps), 1)
        self.assertEqual(
            [step.split(": ", 1)[1] for step in self.steps],
            [
                "actions/checkout@v7",
                GATE,
                "actions/setup-python@v7",
                "Install the API the live test boots",
                "actions/setup-node@v7",
                "Check the tag matches the version",
                "Install the client's pinned dev dependencies",
                "Build the ESM package",
                "Test the client",
                "Publish to npm",
            ],
        )

    def test_the_publish_still_refuses_without_a_token_and_still_runs_in_the_client(self) -> None:
        self.assertEqual(self.steps[1], f"name: {GATE}")
        self.assertIn(TOKEN_ERROR, self.text)
        self.assertIn("working-directory: sdk", self.text)
        self.assertEqual(self.steps[-1], "name: Publish to npm")
        self.assertIn("npm publish --provenance --access public", self.text)


if __name__ == "__main__":
    unittest.main()
