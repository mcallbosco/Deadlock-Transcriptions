import json
import tempfile
import unittest
from pathlib import Path

from tools.content_sync import classify_config_path, validate_repository
from tools.conversation_tags import load_conversation_tags, preview


class ConversationTagsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "transcripts").mkdir()
        self.path = self.root / "config/deadlock/conversation-tags.json"
        self.path.parent.mkdir(parents=True)
        self.config = {"schemaVersion": 1, "game": "deadlock",
                       "tags": {"story": "Story", "extra": "Extra"},
                       "assignments": {"lady geist_mo&krill": ["story", "extra"], "old": ["story"]}}
        self.path.write_text(json.dumps(self.config))

    def test_exact_ids_across_catalogs(self):
        config = load_conversation_tags(self.path)
        config["groups"] = {"extra": "content"}
        paths = [self.root / name for name in ("official", "mod")]
        raw = json.dumps({"conversations": [
            {"conversation_id": "lady geist_mo&krill", "contentTags": ["existing"]},
            {"conversation_id": "other", "topic": "oathkeeper"},
            {"conversation_id": "Lady geist_mo&krill"},
        ]})
        for path in paths:
            path.write_text(raw)
        result = preview(config, paths)
        self.assertEqual(result["unmatched"], ["old"])
        self.assertEqual([m["tags"] for m in result["matches"]], [{"setting": ["story"], "content": ["extra"]}] * 2)
        self.assertEqual(paths[0].read_text(), raw)

    def test_invalid_assignments(self):
        for cid, tags in [(" bad", ["story"]), ("", ["story"]), ("a", []), ("b", ["story", "story"]),
                          ("c", ["unknown"]), ("d", "story"), ("f", [{}])]:
            with self.subTest(cid=cid), self.assertRaises(ValueError):
                self.path.write_text(json.dumps(dict(self.config, assignments={cid: tags})))
                load_conversation_tags(self.path)

    def test_duplicate_id_rejected_in_repository_validation(self):
        self.path.write_text(self.path.read_text().replace('"old":', '"old": ["extra"], "old":'))
        self.assertTrue(any("Duplicate conversation" in e for e in validate_repository(self.root).errors))

    def test_sync_input_validation(self):
        self.assertEqual(classify_config_path("config/deadlock/conversation-tags.json", "deadlock")[0],
                         "catalog_rules")
        for change in [{"schemaVersion": True}, {"game": "other"}, {"tags": {"bad id": "Tag"}},
                       {"tags": {"story": ""}}, {"assignments": []}, {"groups": {"extra": "invalid"}}, {"groups": {"unknown": "setting"}}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.path.write_text(json.dumps(dict(self.config, **change)))
                load_conversation_tags(self.path)
