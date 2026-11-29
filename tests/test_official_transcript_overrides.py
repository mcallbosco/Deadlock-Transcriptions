import json
from pathlib import Path
import tempfile
import unittest

from tools.content_sync import validate_repository
from tools.official_transcript_overrides import CATALOG_PATH, CorrectionCatalog

SHA = "a" * 64
OTHER_SHA = "b" * 64


def rule(id="recording", **overrides):
    return {
        "id": id,
        "revision": 1,
        "enabled": True,
        "language": "english",
        "matchText": "Your ready.",
        "action": "replace",
        "replacementText": "You're ready.",
        "scope": {"kind": "recordings", "audioSha256": [SHA]},
        "reason": "Fix the contraction.",
        "evidence": {
            "filename": "hero/line.mp3", "audioSha256": SHA, "versionId": "release-a", "sourceCommit": "c" * 40,
        },
        **overrides,
    }


def catalog(*rules):
    return CorrectionCatalog({"schemaVersion": 1, "game": "deadlock", "rules": list(rules)})


def resolve(corrections, **occurrence):
    return corrections.resolve(**{
        "text": "Your ready.", "source": "official", "game": "deadlock", "language": "english",
        "sha256": SHA, "version_id": "release-a", **occurrence,
    })


class OfficialTranscriptOverrideTests(unittest.TestCase):
    def test_committed_catalog_is_valid(self):
        CorrectionCatalog(json.loads((Path(__file__).resolve().parents[1] / CATALOG_PATH).read_text()))

    def test_repository_validation_reports_bad_catalog(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "transcripts").mkdir()
            path = root / CATALOG_PATH
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"schemaVersion": 1, "game": "deadlock", "rules": [rule(), rule("overlap")]}))
            report = validate_repository(root)
            self.assertIn(
                f"{CATALOG_PATH}: Conflicting correction rules: recording and overlap", report.errors,
            )

    def test_exact_match_and_reviewed_recording_only(self):
        corrections = catalog(rule())
        resolved = resolve(corrections)
        self.assertEqual(resolved.text, "You're ready.")
        self.assertEqual(resolved.metadata(), {
            "ruleId": "recording", "ruleRevision": 1, "originalText": "Your ready.", "language": "english",
        })
        self.assertEqual(resolve(corrections, version_id="release-b"), resolved)
        for occurrence in (
            {"text": "your ready."}, {"text": "Your ready!"}, {"text": "You're ready."},
            {"source": "manual"}, {"source": "generated"}, {"language": "russian"},
            {"game": "overwatch"}, {"sha256": OTHER_SHA},
        ):
            with self.subTest(occurrence=occurrence):
                self.assertIsNone(resolve(corrections, **occurrence))

    def test_wiki_credits_are_published_with_the_correction(self):
        credits = {
            "transcript": {"contributor": "Wiki editor", "revisionId": 123},
            "translation": {"contributor": "Wiki translator"},
        }
        self.assertEqual(resolve(catalog(rule(wikiCredits=credits))).metadata()["wikiCredits"], credits)
        with self.assertRaisesRegex(ValueError, "Invalid wiki credits"):
            catalog(rule(wikiCredits={"transcript": {"contributor": "Wiki editor", "revisionId": True}}))

    def test_version_scope_and_disabled_rules(self):
        selected = {"kind": "recordings", "audioSha256": [SHA], "versionIds": ["release-a"]}
        corrections = catalog(rule(scope=selected), rule("disabled", enabled=False))
        self.assertIsNotNone(resolve(corrections))
        self.assertIsNone(resolve(corrections, version_id="release-b"))

    def test_recording_exception_shadows_general_rule(self):
        general = rule("general", scope={"kind": "all_exact_matches"})
        retain = rule(action="retain_original")
        del retain["replacementText"]
        corrections = catalog(general, retain)
        self.assertIsNone(resolve(corrections))
        self.assertEqual(resolve(corrections, sha256=OTHER_SHA).rule_id, "general")

    def test_same_tier_conflicts_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Conflicting correction rules"):
            catalog(rule(), rule("overlap"))
        with self.assertRaisesRegex(ValueError, "Duplicate correction rule"):
            catalog(rule(), rule(enabled=False))
        corrections = catalog(
            rule(),
            rule("separate", scope={"kind": "recordings", "audioSha256": [OTHER_SHA]}),
        )
        self.assertEqual(resolve(corrections, sha256=OTHER_SHA).rule_id, "separate")

    def test_replacements_are_not_chained(self):
        corrections = catalog(rule(), rule("second", matchText="You're ready.", replacementText="Ready?"))
        self.assertEqual(resolve(corrections).text, "You're ready.")


if __name__ == "__main__":
    unittest.main()
