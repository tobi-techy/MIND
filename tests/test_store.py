import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import prior.checklist.store as store_mod
from prior.checklist import (
    Context,
    Decision,
    Episode,
    EpisodeExistsError,
    Fact,
    decide,
    list_episodes,
    point_in_time_filter,
    read_context,
    read_episode,
    write_episode,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_EPISODES = ROOT / "tests" / "fixtures" / "episodes"
T0 = datetime(2025, 6, 1, tzinfo=timezone.utc)
KNOWN = datetime(2025, 7, 15, tzinfo=timezone.utc)


def episode(episode_id: str, *, synthetic: bool = True, reason: str | None = None) -> Episode:
    action = "accept" if reason is None else "decline"
    return Episode(
        id=episode_id,
        run_id="fixture-run",
        ts=KNOWN,
        decision_time=T0,
        context_ref=f"contexts/{episode_id}.json",
        retrieved_ids=[],
        decision=Decision(action=action, reason=reason),
        rationale="Fixture. Not a real token.",
        outcome_label="pending" if reason else "survivor",
        outcome_known_time=None if reason else KNOWN,
        synthetic=synthetic,
    )


def context() -> Context:
    return Context(
        mint="fixture",
        synthetic=True,
        decision_time=T0,
        facts={
            "mint_authority_active": Fact(value=False, as_of=T0, source="fixture"),
            "freeze_authority_active": Fact(value=False, as_of=T0, source="fixture"),
            "liquidity_usd": Fact(value=20_000, as_of=T0, source="fixture"),
            "token_age_hours": Fact(value=72, as_of=T0, source="fixture"),
        },
    )


class StoreTests(unittest.TestCase):
    def test_refuses_to_overwrite_existing_id(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        first = episode("fixture-episode-write")
        path = write_episode(
            root / "episodes",
            first,
            context(),
            context_directory=root / "contexts",
            allow_synthetic=True,
        )
        original = path.read_text(encoding="utf-8")
        replacement = episode("fixture-episode-write", reason="mint_authority")
        with self.assertRaises(EpisodeExistsError):
            write_episode(
                root / "episodes",
                replacement,
                context(),
                context_directory=root / "contexts",
                allow_synthetic=True,
            )
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertEqual(read_episode(root / "episodes", first.id).run_id, "fixture-run")

    def test_refuses_id_collision_under_a_different_filename(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        episode_dir = root / "episodes"
        episode_dir.mkdir()
        (episode_dir / "not-the-id.json").write_text(
            episode("fixture-hidden").model_dump_json(),
            encoding="utf-8",
        )
        contexts = root / "contexts"
        contexts.mkdir()
        (contexts / "fixture-hidden.json").write_text(
            context().model_dump_json(),
            encoding="utf-8",
        )
        with self.assertRaises(EpisodeExistsError):
            write_episode(episode_dir, episode("fixture-hidden"), allow_synthetic=True)

    def test_refuses_fixture_in_real_store(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        with self.assertRaises(ValueError):
            write_episode(root / "episodes", episode("fixture-episode-write"), context())
        self.assertFalse((root / "episodes").exists() and any((root / "episodes").glob("*.json")))

    def test_refuses_fact_without_as_of(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        blind = Context(
            mint="fixture",
            synthetic=True,
            decision_time=T0,
            facts={"liquidity_usd": Fact(value=1, as_of=None, source="fixture")},
        )
        with self.assertRaises(ValueError):
            write_episode(
                root / "episodes",
                episode("fixture-blind"),
                blind,
                context_directory=root / "contexts",
                allow_synthetic=True,
            )

    def test_list_and_read_fixture_directory(self) -> None:
        listed = list_episodes(FIXTURE_EPISODES)
        self.assertEqual([item.id for item in listed], ["fixture-episode-1"])
        loaded = read_episode(FIXTURE_EPISODES, "fixture-episode-1")
        self.assertTrue(loaded.synthetic)
        self.assertEqual(loaded.outcome_label, "survivor")
        snapshot = read_context(FIXTURE_EPISODES, loaded)
        self.assertEqual(snapshot.mint, "fixture")
        self.assertTrue(snapshot.synthetic)
        self.assertEqual(decide(snapshot, []).action, "accept")

    def test_cli_lists_and_reads(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        listed = subprocess.run(
            [sys.executable, "-m", "prior.checklist", "list", str(FIXTURE_EPISODES)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertIn("fixture-episode-1", listed.stdout)
        self.assertIn("synthetic", listed.stdout)
        shown = subprocess.run(
            [sys.executable, "-m", "prior.checklist", "read", str(FIXTURE_EPISODES), "fixture-episode-1"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertIn('"mint": "fixture"', shown.stdout)
        self.assertIn("Fixture. Not a real token.", shown.stdout)

    def test_omitted_context_still_refuses_fixture_snapshot(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        contexts = root / "contexts"
        contexts.mkdir()
        (contexts / "real-looking.json").write_text(context().model_dump_json(), encoding="utf-8")
        real = episode("real-looking", synthetic=False)
        with self.assertRaises(ValueError):
            write_episode(root / "episodes", real)
        self.assertFalse((root / "episodes").exists() and any((root / "episodes").glob("*.json")))

    def test_omitted_context_refuses_future_fact(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        leaked = context()
        leaked.facts["liquidity_usd"] = Fact(value=1, as_of=T0 + timedelta(days=1), source="fixture")
        contexts = root / "contexts"
        contexts.mkdir()
        (contexts / "fixture-future.json").write_text(leaked.model_dump_json(), encoding="utf-8")
        with self.assertRaises(ValueError):
            write_episode(root / "episodes", episode("fixture-future"), allow_synthetic=True)
        self.assertEqual(list((root / "episodes").glob("*.json")), [])

    def test_subsecond_outcome_time_survives_and_stays_hidden(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        decision_at = datetime(2025, 6, 1, 0, 0, 0, 500000, tzinfo=timezone.utc)
        known_at = datetime(2025, 6, 1, 0, 0, 0, 900000, tzinfo=timezone.utc)
        stored = Episode(
            id="fixture-subsecond",
            run_id="fixture-run",
            ts=known_at,
            decision_time=decision_at,
            context_ref="contexts/fixture-subsecond.json",
            retrieved_ids=[],
            decision=Decision(action="accept", reason=None),
            rationale="Fixture. Not a real token.",
            outcome_label="survivor",
            outcome_known_time=known_at,
            synthetic=True,
        )
        snapshot = context().model_copy(update={"decision_time": decision_at})
        write_episode(
            root / "episodes",
            stored,
            snapshot,
            context_directory=root / "contexts",
            allow_synthetic=True,
        )
        loaded = read_episode(root / "episodes", stored.id)
        self.assertEqual(loaded.outcome_known_time, known_at)
        self.assertEqual(loaded.decision_time, decision_at)
        self.assertEqual(point_in_time_filter([loaded], decision_at), [])

    def test_partial_file_does_not_block_a_later_write(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        episode_dir = root / "episodes"
        episode_dir.mkdir()
        (episode_dir / ".fixture-episode-write.json.1.partial").write_text("", encoding="utf-8")
        path = write_episode(
            episode_dir,
            episode("fixture-episode-write"),
            context(),
            context_directory=root / "contexts",
            allow_synthetic=True,
        )
        self.assertTrue(path.is_file())
        self.assertEqual([item.id for item in list_episodes(episode_dir)], ["fixture-episode-write"])

    def test_failed_publish_does_not_leave_an_orphan_snapshot(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        real_link = store_mod.os.link

        def fail_episode_link(src: str, dst: str) -> None:
            if str(dst).endswith("/fixture-retry.json") and "/episodes/" in str(dst):
                raise OSError("simulated publish failure")
            real_link(src, dst)

        store_mod.os.link = fail_episode_link
        try:
            with self.assertRaises(OSError):
                write_episode(
                    root / "episodes",
                    episode("fixture-retry"),
                    context(),
                    context_directory=root / "contexts",
                    allow_synthetic=True,
                )
        finally:
            store_mod.os.link = real_link
        self.assertFalse((root / "contexts" / "fixture-retry.json").exists())
        path = write_episode(
            root / "episodes",
            episode("fixture-retry"),
            context(),
            context_directory=root / "contexts",
            allow_synthetic=True,
        )
        self.assertEqual(read_episode(path.parent, "fixture-retry").id, "fixture-retry")

    def test_unreferenced_snapshot_does_not_block_retry(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        contexts = root / "contexts"
        contexts.mkdir()
        (contexts / "fixture-orphan.json").write_text("{not json", encoding="utf-8")
        write_episode(
            root / "episodes",
            episode("fixture-orphan"),
            context(),
            context_directory=contexts,
            allow_synthetic=True,
        )
        self.assertEqual(read_context(root / "episodes", read_episode(root / "episodes", "fixture-orphan")).mint, "fixture")

    def test_referenced_snapshot_is_not_replaced(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        episodes = root / "episodes"
        contexts = root / "contexts"
        episodes.mkdir()
        contexts.mkdir()
        owner = episode("fixture-other").model_copy(update={"context_ref": "contexts/fixture-shared.json"})
        (episodes / "fixture-other.json").write_text(owner.model_dump_json(), encoding="utf-8")
        (contexts / "fixture-shared.json").write_text("keep-me", encoding="utf-8")
        with self.assertRaises(EpisodeExistsError):
            write_episode(
                episodes,
                episode("fixture-shared"),
                context(),
                context_directory=contexts,
                allow_synthetic=True,
            )
        self.assertEqual((contexts / "fixture-shared.json").read_text(encoding="utf-8"), "keep-me")

    def test_concurrent_writers_keep_the_winners_snapshot(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        younger = context()
        older = context().model_copy(
            update={
                "facts": {
                    **context().facts,
                    "token_age_hours": Fact(value=100, as_of=T0, source="fixture"),
                }
            }
        )
        written: list[int] = []
        errors: list[BaseException] = []

        def attempt(snapshot: Context, age: int) -> None:
            try:
                write_episode(
                    root / "episodes",
                    episode("fixture-race"),
                    snapshot,
                    context_directory=root / "contexts",
                    allow_synthetic=True,
                )
                written.append(age)
            except EpisodeExistsError as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=attempt, args=(younger, 72)),
            threading.Thread(target=attempt, args=(older, 100)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        loaded = read_episode(root / "episodes", "fixture-race")
        snapshot = read_context(root / "episodes", loaded)
        self.assertEqual(len(written), 1)
        self.assertEqual(len(errors), 1)
        self.assertEqual(snapshot.facts["token_age_hours"].value, written[0])

    def test_concurrent_same_id_leaves_one_complete_episode(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        errors: list[BaseException] = []

        def attempt(reason: str | None) -> None:
            try:
                write_episode(
                    root / "episodes",
                    episode("fixture-race", reason=reason),
                    context(),
                    context_directory=root / "contexts",
                    allow_synthetic=True,
                )
            except EpisodeExistsError as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=attempt, args=(None,)),
            threading.Thread(target=attempt, args=("mint_authority",)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        loaded = read_episode(root / "episodes", "fixture-race")
        self.assertIn(loaded.decision.reason, (None, "mint_authority"))
        self.assertEqual(len(errors), 1)

    def test_written_timestamps_use_zulu(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        path = write_episode(
            root / "episodes",
            episode("fixture-zulu"),
            context(),
            context_directory=root / "contexts",
            allow_synthetic=True,
        )
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(payload["decision_time"].endswith("Z"))


if __name__ == "__main__":
    unittest.main()
