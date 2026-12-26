import copy
import json
import tempfile
import unittest
from pathlib import Path

from tools.content_sync import classify_config_path, validate_repository
from tools.voice_line_categories import Classifier, DEFAULT_CONFIG, preview, regroup


class CategoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Classifier.load()

    def test_all_destinations_are_nested_and_round_trip(self):
        for cid, path in self.engine.paths.items():
            self.assertGreaterEqual(len(path), 2)
            self.assertEqual(self.engine.classify(path), cid)

    def test_slot_scope_and_take_suffixes(self):
        classify = self.engine.classify
        cast = classify(("Use Power", "Use power4"))
        self.assertEqual(self.engine.paths[cast], ("Abilities", "Use", "Use Ability 4"))
        self.assertEqual(classify(("use_power4_98-imported",)), cast)
        self.assertNotEqual(classify(("Use power5",)), cast)
        self.assertNotEqual(classify(("Pings", "Use ability4")), cast)
        self.assertNotEqual(classify(("Pings", "Attack")), classify(("Attack",)))
        self.assertEqual(classify(("Select 22 a",)), classify(("Hero Selection", "Select")))
        self.assertIsNone(classify(("Scene02b 99z",)))

    def test_billy_meta_is_separate_from_patron_and_other_hero_lines(self):
        source = ("Use Power", "Bespoke ability line")
        for number in range(1, 16):
            filename = f"punkgoat/punkgoat_bespoke_ability_line_{number:02}.mp3"
            self.assertEqual(self.engine.classify(source, filename=filename), "abilities.use.meta")
        self.assertEqual(
            self.engine.classify(source, filename="artist/artist_bespoke_ability_line_01.mp3"),
            "abilities.use.bespoke-ability-line",
        )
        self.assertEqual(self.engine.classify(("Bespoke for",)), "announcements.patrons.bespoke-for")

    def test_legacy_spellings_and_tutorial_filenames(self):
        self.assertEqual(
            self.engine.classify(("Item Usage", "Use amp grendade")),
            self.engine.classify(("Item Usage", "Use amp grenade")),
        )
        self.assertEqual(
            self.engine.classify(("Guide",), filename="newscaster/guide_base_guardians.mp3"),
            "tutorial.guides.guide-base-guardians",
        )
        self.assertEqual(
            self.engine.classify(("Hero Training",), filename="shopkeeper/hero_training_controls.mp3"),
            "tutorial.hero-lessons.hero-training-controls",
        )

    def test_historical_exception(self):
        original = ("Weak praise kali",)
        special = self.engine.classify(original, version="deadlock-4147")
        self.assertEqual(self.engine.paths[special][-1], "Praise Kali")
        self.assertNotEqual(special, self.engine.classify(original))

    def test_preview_counts_phantoms_and_unknowns_without_modifying_catalog(self):
        catalog = {"apollo": {"Self": {
            "Use Power": {"Use power4 end": [{"filename": "", "is_phantom": True}]},
            "New topic": [{"filename": "unseen.mp3"}],
        }}}
        before = copy.deepcopy(catalog)
        result = preview(self.engine, catalog, "new")
        self.assertEqual(catalog, before)
        self.assertEqual((result["placements"], result["changed"], result["unmatched"]), (2, 1, 1))
        del catalog["apollo"]["Self"]["Use Power"]["Use power4 end"][0]["is_phantom"]
        with self.assertRaises(ValueError):
            preview(self.engine, catalog, "new")

    def test_filename_override_and_ambiguous_leaf(self):
        config = json.loads(DEFAULT_CONFIG.read_text())
        config["filenameOverrides"]["Hero/file.mp3"] = "match.hero-selection.select"
        engine = Classifier(config)
        self.assertEqual(engine.classify(("Attack",), filename=r"hero\FILE.mp3"),
                         "match.hero-selection.select")
        self.assertIsNone(engine.classify(("Unknown group", "Buy armor")))

    def test_regroup_appends_aliases_and_preserves_targets(self):
        first = {"filename": "a.mp3", "contentTags": ["tag"]}
        second = {"filename": "b.mp3", "transcription": "Keep me"}
        data = {"sinclair": {"Self": {"Select 02 a": [first], "Select 03 a": [second]},
                             "other": {"Select 02 a": [first]}}}
        result = regroup(self.engine, data, "old")
        self.assertEqual(result["sinclair"]["Self"]["Match"]["Hero Selection"]["Select"],
                         [first, second])
        self.assertEqual(result["sinclair"]["other"]["Match"]["Hero Selection"]["Select"], [first])
        self.assertEqual(regroup(self.engine, result, "old"), result)
        data["sinclair"]["Self"]["New topic"] = [first]
        with self.assertRaisesRegex(ValueError, "Unmatched"):
            regroup(self.engine, data, "old")

    def test_invalid_trees(self):
        for change in [
            {"parent": None}, {"parent": "missing"}, {"label": "Use Ability 3"},
            {"label": "Bad | label"}, {"sources": ["Use Power > Use power3"]},
        ]:
            config = json.loads(DEFAULT_CONFIG.read_text())
            config["categories"]["abilities.use.use-ability-4"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                Classifier(config)
        config = json.loads(DEFAULT_CONFIG.read_text())
        config["folders"]["abilities"]["parent"] = "abilities.use"
        with self.assertRaisesRegex(ValueError, "cycle"):
            Classifier(config)

    def test_sync_validates_catalog_rules(self):
        relative = "config/deadlock/voice-line-categories.json"
        self.assertEqual(classify_config_path(relative, "deadlock")[0], "catalog_rules")
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "transcripts").mkdir()
            (repo / relative).parent.mkdir(parents=True)
            (repo / relative).write_text('{"folders": {}, "folders": {}}')
            self.assertTrue(any("Duplicate configuration" in e for e in validate_repository(repo).errors))
