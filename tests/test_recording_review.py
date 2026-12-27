import importlib.util
import json
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tools.recording_equivalence import recording_ids
from tools.recording_review import candidates, compare, exact_groups, fingerprint, playback_groups
from tools.recording_transcripts import recommend, choices
from tools.voiceline_history import build_history, history_shard
from tests.test_voiceline_history import catalog, record, SHA_A, SHA_B, SHA_C


def identities():
    return recording_ids({"schemaVersion": 1, "groups": [[SHA_B, SHA_A]]}, set())


class PlaybackTests(unittest.TestCase):
    def test_reviewed_playback_survives_new_exact_encodings_without_changing_exact_sets(self):
        exact = [[SHA_A, SHA_C]]
        reviewed = [[SHA_A, SHA_B]]
        result = playback_groups(exact, reviewed, [SHA_A, SHA_B, SHA_C])
        self.assertEqual(result, [sorted([SHA_A, SHA_B, SHA_C])])
        self.assertEqual(exact, [[SHA_A, SHA_C]])
        self.assertEqual(playback_groups(exact, result, [SHA_A, SHA_B, SHA_C]), result)

    def test_partial_snapshot_and_transitive_review_links_require_review(self):
        with self.assertRaisesRegex(ValueError, "Snapshot lacks"):
            playback_groups([], [[SHA_A, SHA_B]], [SHA_A])
        other = "d" * 64
        with self.assertRaisesRegex(ValueError, "bridges"):
            playback_groups([[SHA_B, SHA_C]], [[SHA_A, SHA_B], [SHA_C, other]],
                            [SHA_A, SHA_B, SHA_C, other])


    def test_config_rejects_silence_overlaps_and_invalid_hashes(self):
        for groups in ([[SHA_A, SHA_C]], [[SHA_A, SHA_A]], [[SHA_A, SHA_B], [SHA_B, "d"*64]],
                       [["bad", SHA_A]], [[SHA_B]]):
            with self.assertRaises(ValueError):
                recording_ids({"schemaVersion": 1, "groups": groups}, {SHA_C})
        self.assertEqual(identities(), {SHA_A: SHA_A, SHA_B: SHA_A})

    def test_equivalence_preserves_text_status_and_original_audio(self):
        name = "atlas/ping.mp3"
        old = catalog("a", record(name, SHA_A))
        new = catalog("b", record(name, SHA_B))
        states = {SHA_A: ("Atlas!", False), SHA_B: ("Dallas!", True)}
        before = build_history([old, new], states)
        after = build_history([old, new], states, recording_ids=identities())
        self.assertEqual(before.presence["filenames"], [name])
        self.assertEqual(after.presence["filenames"], [])
        self.assertEqual(after.transcript_differences["filenames"], [name])
        self.assertEqual(before.transcript_lineages, after.transcript_lineages)
        periods = after.shards[history_shard(name)]["lines"][name]["periods"]
        a, b = [p["variants"][0] for p in periods]
        self.assertNotEqual(a["audioKey"], b["audioKey"])
        self.assertEqual(a["recordingId"], b["recordingId"])
        self.assertNotIn("officialtranscription", a)
        self.assertTrue(b["officialtranscription"])
        states[SHA_C] = ("New take", False)
        third = catalog("c", record(name, SHA_C))
        result = build_history([old, new, third], states, recording_ids=identities())
        self.assertEqual(result.presence["filenames"], [name])

    def test_parallel_variants_are_compared_as_sets(self):
        x, y = "hero/a.mp3", "hero/b.mp3"
        first = catalog("a", record(x, SHA_A), record(y, SHA_C))
        second = catalog("b", record(x, SHA_B), record(y, SHA_C))
        states = {h: ("hello", False) for h in [SHA_A, SHA_B, SHA_C]}
        result = build_history([first, second], states, [[x, y]], recording_ids=identities())
        self.assertEqual(result.presence["filenames"], [])
        result = build_history([first, catalog("b", record(x, SHA_B))], states,
                               [[x, y]], recording_ids=identities())
        self.assertEqual(result.presence["filenames"], [x, y])

    def test_no_implicit_alias_merges(self):
        a, b = "hero/a.mp3", "hero/b.mp3"
        result = build_history([catalog("v1", record(a, SHA_A)), catalog("v2", record(b, SHA_B))],
                               {SHA_A: ("Hi", False), SHA_B: ("Hi", False)}, recording_ids=identities())
        self.assertEqual(result.transcript_lineages_count, 2)


class TranscriptTests(unittest.TestCase):
    def test_priority_and_terminal_blanks(self):
        entries = [{"source": s, "text": s} for s in ["generated", "manual", "official"]]
        self.assertEqual(recommend(entries, {})["selected"], 2)
        self.assertEqual(recommend(entries[:2], {})["selected"], 1)
        self.assertIsNone(recommend(entries + [{"source": "skippedeffort", "text": ""}], {})["selected"])

    def test_scoped_official_corrections_keep_original(self):
        corrections = Mock()
        corrections.resolve.side_effect = [None, SimpleNamespace(text="Atlas", rule_id="fix")]
        records = {SHA_A: [{"text": "Dallas", "source": "official"}]}
        rows = choices([SHA_A], {SHA_A: {"a.mp3": ["a", "b"]}}, records, corrections)
        self.assertEqual(rows[1]["originalText"], "Dallas")
        self.assertEqual(rows[1]["versions"], ["b"])
        self.assertIsNone(recommend(rows, {})["selected"])

    @patch("tools.recording_transcripts.subprocess.run")
    def test_reviewer_cannot_promote_or_invent(self, run):
        entries = [{"source": "generated", "text": "Dallas"},
                   {"source": "manual", "text": "Atlas"}, {"source": "manual", "text": "Abrams"}]
        for answer in (0, 1, 3, True, None):
            run.return_value.stdout = json.dumps({"selected": answer, "confidence": "high", "reason": "name"})
            result = recommend(entries, {"atlas": "Abrams"}, ["review"])
            self.assertEqual(result["selected"], 1 if type(answer) is int and answer == 1 else None)
            self.assertTrue(result["needsReview"])
        run.return_value.stdout = "bad"
        self.assertIsNone(recommend(entries, {}, ["review"])["selected"])

    def test_waveform_candidates_skip_accepted_encodings(self):
        refs = {SHA_A: {"hero/ping_01.mp3": []}, SHA_B: {"hero/ping_01-imported.mp3": []}}
        self.assertEqual(list(candidates(refs, {}, {})), [(SHA_A, SHA_B)])
        self.assertEqual(list(candidates(refs, {}, identities())), [])


@unittest.skipUnless(all(importlib.util.find_spec(name) for name in ("miniaudio", "numpy", "scipy")),
                     "requires offline review dependencies")
class AudioTests(unittest.TestCase):
    @patch("miniaudio.mp3_read_s16")
    def test_native_samples_format_silence_and_cache(self, decode):
        audio = SimpleNamespace(samples=[300] * 2000, sample_rate=44100, nchannels=1)
        decode.return_value = audio
        digest = fingerprint(b"a")
        audio.nchannels = 2
        self.assertNotEqual(digest, fingerprint(b"b"))
        audio.nchannels = 1
        audio.sample_rate = 48000
        self.assertNotEqual(digest, fingerprint(b"c"))
        snapshot = Mock()
        with sqlite3.connect(":memory:") as cache:
            for _ in range(2):
                groups = exact_groups(snapshot, [SHA_B, SHA_A, SHA_C], {SHA_C}, cache)
                self.assertEqual(groups, [[SHA_A, SHA_B]])
        self.assertEqual(snapshot.audio.call_count, 2)
        audio.samples = [0] * 1000
        self.assertIsNone(fingerprint(b"quiet"))

    def test_aligned_waveforms_and_gain_guard(self):
        import numpy as np
        x = np.random.default_rng(7).normal(0, 1000, (1, 48000)).astype("f")
        y = np.pad(x, ((0, 0), (40, 0)))
        self.assertEqual(compare(x, y)[0]["offsetSamples"], -40)
        self.assertIsNone(compare(x, x * 2))
        self.assertIsNone(compare(x, np.vstack((x, x))))
        self.assertIsNone(compare(x, np.zeros_like(x)))
        self.assertIsNone(compare(x, x[:, ::-1]))


class ListeningReportTests(unittest.TestCase):
    def test_proposals_are_escaped_and_never_change_source_text(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from tools.recording_report import render
        from tools.recording_transcripts import review, sources

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("character-names", "character-mappings", "transcription-vocabulary"):
                (root / f"{name}.json").write_text("{}")
            (root / "official-transcript-overrides.json").write_text(json.dumps({
                "schemaVersion": 1, "game": "deadlock", "rules": [],
            }))
            (root / "transcripts").mkdir()
            source = root / "transcripts/line.mp3.json"
            original = json.dumps({
                "filename": "line.mp3",
                "revisions": [
                    {"source": "manual", "text": "<Heavy breathing>", "sha256": [SHA_A]},
                    {"source": "generated", "text": "", "sha256": [SHA_B]},
                ],
            })
            source.write_text(original)
            refs = {h: {"line.mp3": ["v1"]} for h in (SHA_A, SHA_B)}
            review(root, root, [[SHA_A, SHA_B]], refs, sources(root, refs), None)
            report = json.loads((root / "transcripts.jsonl").read_text())
            self.assertEqual(report["selected"], 0)
            self.assertEqual(report["missing"], [SHA_B])
            snapshot = Mock()
            snapshot.audio.return_value = b"fixture"
            render(root, snapshot, "transcripts")
            self.assertIn("&lt;Heavy breathing&gt;", (root / "transcripts.html").read_text())
            self.assertEqual(source.read_text(), original)
