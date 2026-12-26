from __future__ import annotations

import copy
import http.client
import io
import json
import subprocess
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

from tools.content_sync import (
    ConflictApproval,
    ContentSyncError,
    ContentSyncPlanner,
    PlannedWrite,
    PublicJsonStore,
    R2JsonStore,
    RepositoryValidation,
    StoredJson,
    SyncPlan,
    canonical_json,
    compact_json,
    deploy_plan,
    load_conflict_approvals,
    load_regeneration_approvals,
    sha256_bytes,
    validate_repository,
    walk_audio_records,
    verify_public_writes,
)


SHA = "a" * 64
SHA_B = "b" * 64
CDN = "https://cdn.example.test"


class PublicJsonStoreTests(unittest.TestCase):
    def test_retries_transient_read_timeout(self) -> None:
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b'{"value": 1}'
        response.__enter__.return_value.headers = {"ETag": '"etag"'}
        with (
            mock.patch(
                "tools.content_sync.urllib.request.urlopen",
                side_effect=[TimeoutError("slow CDN"), response],
            ) as urlopen,
            mock.patch("tools.content_sync.time.sleep") as sleep,
        ):
            stored = PublicJsonStore(
                CDN, read_attempts=2, retry_delay_seconds=0.25
            ).get_json("deadlock/release.json")

        self.assertEqual(stored.value, {"value": 1})
        self.assertEqual(stored.etag, '"etag"')
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once_with(0.25)

    def test_retries_closed_connection(self) -> None:
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b'{"value": 1}'
        response.__enter__.return_value.headers = {}
        with mock.patch(
            "tools.content_sync.urllib.request.urlopen",
            side_effect=[http.client.RemoteDisconnected("closed"), response],
        ):
            stored = PublicJsonStore(CDN, retry_delay_seconds=0).get_json("deadlock/release.json")

        self.assertEqual(stored.value, {"value": 1})

    def test_retries_truncated_response_without_reusing_partial_bytes(self) -> None:
        interrupted = mock.MagicMock()
        interrupted.__enter__.return_value.read.side_effect = http.client.IncompleteRead(
            b'{"value":'
        )
        complete = mock.MagicMock()
        complete.__enter__.return_value.read.return_value = b'{"value": 2}'
        complete.__enter__.return_value.headers = {"ETag": '"complete"'}
        with (
            mock.patch(
                "tools.content_sync.urllib.request.urlopen",
                side_effect=[interrupted, complete],
            ) as urlopen,
            mock.patch("tools.content_sync.time.sleep") as sleep,
        ):
            stored = PublicJsonStore(
                CDN, read_attempts=2, retry_delay_seconds=0.25
            ).get_json("deadlock/release.json")

        self.assertEqual(stored.value, {"value": 2})
        self.assertEqual(stored.body, b'{"value": 2}')
        self.assertEqual(stored.etag, '"complete"')
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once_with(0.25)
        interrupted.__exit__.assert_called_once()

    def test_reports_truncated_response_after_bounded_retries(self) -> None:
        interrupted = mock.MagicMock()
        interrupted.__enter__.return_value.read.side_effect = http.client.IncompleteRead(
            b'{"value":'
        )
        with (
            mock.patch(
                "tools.content_sync.urllib.request.urlopen", return_value=interrupted
            ) as urlopen,
            mock.patch("tools.content_sync.time.sleep") as sleep,
        ):
            with self.assertRaisesRegex(
                ContentSyncError, "Could not read .*deadlock/release.json"
            ) as caught:
                PublicJsonStore(
                    CDN, read_attempts=2, retry_delay_seconds=0.25
                ).get_json("deadlock/release.json")

        self.assertIsInstance(caught.exception.__cause__, http.client.IncompleteRead)
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once_with(0.25)


class MemoryStore:
    def __init__(self, values: dict[str, dict[str, Any]]) -> None:
        self.values = values
        self.bodies: dict[str, bytes] = {}
        self.events: list[str] = []

    def get_json(self, key: str) -> StoredJson:
        value = self.values.get(key)
        body = self.bodies.get(key, compact_json(value)) if value is not None else None
        return StoredJson(key, value, body, f'"etag-{key}"' if value is not None else None)

    def put_json(self, write: PlannedWrite) -> None:
        self.events.append(write.key)
        self.values[write.key] = write.value
        self.bodies[write.key] = write.body()


class PublicMemoryStore(MemoryStore):
    def url(self, key: str) -> str:
        return f"{CDN}/{key}"


class FakeR2Client:
    def __init__(self) -> None:
        self.puts: list[dict[str, Any]] = []

    def put_object(self, **kwargs: Any) -> None:
        self.puts.append(kwargs)


class ContentSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp_dir.name)
        (self.repo / "transcripts" / "hero").mkdir(parents=True)
        (self.repo / "config" / "deadlock").mkdir(parents=True)
        self.transcript_path = self.repo / "transcripts" / "hero" / "line.mp3.json"
        self.write_transcript("old text", "official")
        self.write_json(
            self.repo / "config" / "deadlock" / "transcription-vocabulary.json",
            {},
        )
        self.git("init", "--initial-branch=main")
        self.git("config", "user.name", "Tests")
        self.git("config", "user.email", "tests@example.test")
        self.commit("base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def git(self, *args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(self.repo), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        return result.stdout.decode("utf-8")

    def commit(self, message: str) -> None:
        self.git("add", ".")
        self.git("commit", "-m", message)

    @staticmethod
    def write_json(path: Path, value: dict[str, Any], indent: int | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=indent) + "\n", encoding="utf-8")

    def write_transcript(self, text: str, source: str) -> None:
        revision: dict[str, Any] = {"sha256": [SHA], "text": text, "source": source}
        if source == "generated":
            revision["model"] = "test-model"
        self.write_json(
            self.transcript_path,
            {
                "schemaVersion": 3,
                "filename": "hero/line.mp3",
                "revisions": [revision],
            },
            indent=2,
        )

    def published(self, text: str = "old text", official: bool = True) -> dict[str, dict[str, Any]]:
        prefix = "deadlock/versions/v1"
        record = {
            "filename": "hero/line.mp3",
            "audioKey": f"sha256/{SHA[:2]}/{SHA}.mp3",
            "transcription": text,
            "keep": "unchanged",
        }
        if official:
            record["officialtranscription"] = True
        voice = {"hero": {"lines": [dict(record)]}}
        conversation = {
            "conversations": [
                {
                    "conversation_id": "hero_convo01",
                    "speakers": ["hero"],
                    "lines": [dict(record)],
                }
            ]
        }
        inventory_files = {}
        for name, value in (("voicelines.json", voice), ("conversations.json", conversation)):
            body = compact_json(value)
            inventory_files[name] = {
                "size": len(body),
                "sha256": sha256_bytes(body),
                "contentType": "application/json; charset=utf-8",
                "mutable": True,
            }
        entry = {
            "id": "v1",
            "label": "Version 1",
            "contentRevision": 2,
            "voiceLineUrl": f"{CDN}/{prefix}/voicelines.json",
            "conversationUrl": f"{CDN}/{prefix}/conversations.json",
        }
        return {
            "deadlock/manifest.json": {
                "schemaVersion": 1,
                "game": "deadlock",
                "latestVersion": "v1",
                "versions": [entry],
            },
            f"{prefix}/voicelines.json": voice,
            f"{prefix}/conversations.json": conversation,
            f"{prefix}/publish-inventory.json": {
                "schemaVersion": 2,
                "contentRevision": 2,
                "files": inventory_files,
            },
            f"{prefix}/release.json": {
                "schemaVersion": 1,
                "id": "v1",
                "contentRevision": 2,
                "fileCount": 2,
                "totalBytes": sum(item["size"] for item in inventory_files.values()),
            },
        }

    def target_plan(self, store: MemoryStore) -> SyncPlan:
        self.write_transcript("corrected text", "manual")
        self.commit("correct transcript")
        return ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)

    def add_version_metadata(self, values: dict[str, dict[str, Any]], version: str) -> None:
        entry = next(item for item in values["deadlock/manifest.json"]["versions"] if item["id"] == version)
        prefix = f"deadlock/versions/{version}"
        files = {}
        for name in ("voicelines.json", "conversations.json"):
            body = compact_json(values[f"{prefix}/{name}"])
            files[name] = {"size": len(body), "sha256": sha256_bytes(body), "mutable": True}
        values[f"{prefix}/publish-inventory.json"] = {
            "contentRevision": entry["contentRevision"], "files": files,
        }
        values[f"{prefix}/release.json"] = {
            **entry, "fileCount": len(files), "totalBytes": sum(item["size"] for item in files.values()),
        }

    def formatted_store(self) -> MemoryStore:
        store = MemoryStore(self.published())
        for key, value in store.values.items():
            store.bodies[key] = canonical_json(value)
        inventory = store.values["deadlock/versions/v1/publish-inventory.json"]
        for name, info in inventory["files"].items():
            body = store.bodies[f"deadlock/versions/v1/{name}"]
            info.update(size=len(body), sha256=sha256_bytes(body))
        release = store.values["deadlock/versions/v1/release.json"]
        release["totalBytes"] = sum(info["size"] for info in inventory["files"].values())
        for key in ("deadlock/versions/v1/publish-inventory.json", "deadlock/versions/v1/release.json"):
            store.bodies[key] = canonical_json(store.values[key])
        return store

    def test_manual_source_backfills_existing_catalog_and_clears_on_generated_revision(self):
        self.write_transcript("old text", "manual")
        self.commit("record manual source")
        manual_commit = self.git("rev-parse", "HEAD").strip()
        store = MemoryStore(self.published(official=False))
        planner = lambda: ContentSyncPlanner(self.repo, store, cdn_base_url=CDN)
        plan = planner().build(base=manual_commit)
        self.assertTrue(plan.deployable, plan.to_markdown())
        for write in plan.sorted_writes():
            store.put_json(write)
        voice_key = "deadlock/versions/v1/voicelines.json"
        get_line = lambda: store.values[voice_key]["hero"]["lines"][0]
        self.assertEqual(get_line()["transcriptSource"], "manual")

        self.write_transcript("old text", "generated")
        self.commit("restore generated source")
        plan = planner().build(base=manual_commit)
        self.assertTrue(plan.deployable, plan.to_markdown())
        for write in plan.sorted_writes():
            store.put_json(write)
        self.assertNotIn("transcriptSource", get_line())

    def test_catalog_only_correction_applies_and_withdraws_without_touching_raw_text(self):
        from tools.official_transcript_overrides import CATALOG_PATH
        from test_official_transcript_overrides import rule

        store = MemoryStore(self.published())
        voice_key = "deadlock/versions/v1/voicelines.json"
        get_line = lambda: store.values[voice_key]["hero"]["lines"][0]
        get_line()["transcriptSource"] = "official"
        raw = self.transcript_path.read_bytes()
        catalog_path = self.repo / CATALOG_PATH
        self.write_json(catalog_path, {
            "schemaVersion": 1,
            "game": "deadlock",
            "rules": [rule(matchText="old text", replacementText="new text")],
        })
        self.commit("approve correction")
        approved = self.git("rev-parse", "HEAD").strip()
        plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
        self.assertTrue(plan.deployable, plan.to_markdown())
        for write in plan.sorted_writes():
            store.put_json(write)
        self.assertEqual(get_line()["transcription"], "new text")
        self.assertEqual(get_line()["transcriptSource"], "official-corrected")
        self.assertEqual(get_line()["transcriptCorrection"], {"ruleId": "recording", "originalText": "old text"})
        repeated = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
        self.assertTrue(repeated.deployable, repeated.to_markdown())
        self.assertEqual(repeated.writes, [])

        def published_as(*changes):
            other = copy.deepcopy(store)
            for change in changes:
                change(other.values[voice_key]["hero"]["lines"][0])
            other.bodies[voice_key] = compact_json(other.values[voice_key])
            return other

        other_forms = {
            "fields that are no longer published": lambda line: line["transcriptCorrection"].update(
                ruleRevision=1, language="english"
            ),
            "plain official source": lambda line: line.update(transcriptSource="official"),
        }
        other_rule = lambda line: line["transcriptCorrection"].update(ruleId="other-rule")
        for form, change in other_forms.items():
            for scope in ({"base": approved}, {"base": self.base}, {"baseline": True}):
                with self.subTest(form=form, **scope):
                    other = published_as(change)
                    migrated = ContentSyncPlanner(self.repo, other, cdn_base_url=CDN).build(**scope)
                    self.assertTrue(migrated.deployable, migrated.to_markdown())
                    for write in migrated.sorted_writes():
                        other.put_json(write)
                    self.assertEqual(other.values[voice_key]["hero"]["lines"][0], get_line())
                    repeated = ContentSyncPlanner(self.repo, other, cdn_base_url=CDN).build(**scope)
                    self.assertTrue(repeated.deployable, repeated.to_markdown())
                    self.assertEqual(repeated.writes, [])
                    if "base" in scope:
                        drifted = published_as(change, other_rule)
                        blocked = ContentSyncPlanner(self.repo, drifted, cdn_base_url=CDN).build(**scope)
                        self.assertEqual(blocked.conflict_count, 1, blocked.to_markdown())
        catalog_path.unlink()
        self.commit("withdraw correction")
        for form, change in {"current form": lambda line: None, **other_forms}.items():
            with self.subTest(withdrawn=form):
                other = published_as(change)
                withdrawn = ContentSyncPlanner(self.repo, other, cdn_base_url=CDN).build(base=approved)
                self.assertTrue(withdrawn.deployable, withdrawn.to_markdown())
                for write in withdrawn.sorted_writes():
                    other.put_json(write)
                line = other.values[voice_key]["hero"]["lines"][0]
                self.assertEqual(line["transcription"], "old text")
                self.assertNotIn("transcriptCorrection", line)
        self.assertEqual(self.transcript_path.read_bytes(), raw)

    def test_upstream_edit_stops_latest_correction_and_preserves_older_occurrence(self):
        from tools.official_transcript_overrides import CATALOG_PATH
        from test_official_transcript_overrides import rule

        values = self.published()
        manifest = values["deadlock/manifest.json"]
        latest = {**manifest["versions"][0], "id": "v2", "label": "Version 2"}
        for field, name in [("voiceLineUrl", "voicelines.json"), ("conversationUrl", "conversations.json")]:
            latest[field] = f"{CDN}/deadlock/versions/v2/{name}"
            values[f"deadlock/versions/v2/{name}"] = copy.deepcopy(values[f"deadlock/versions/v1/{name}"])
        manifest.update(latestVersion="v2", versions=[*manifest["versions"], latest])
        self.add_version_metadata(values, "v2")
        store = MemoryStore(values)
        self.write_json(self.repo / CATALOG_PATH, {
            "schemaVersion": 1, "game": "deadlock",
            "rules": [rule(matchText="old text", replacementText="corrected text")],
        })
        self.commit("approve correction")
        approved = self.git("rev-parse", "HEAD").strip()
        plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
        self.assertTrue(plan.deployable, plan.to_markdown())
        for write in plan.sorted_writes():
            store.put_json(write)

        self.write_transcript("new Valve text", "official")
        self.commit("update official source")
        plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=approved)
        self.assertTrue(plan.deployable, plan.to_markdown())
        for write in plan.sorted_writes():
            store.put_json(write)
        old = store.values["deadlock/versions/v1/voicelines.json"]["hero"]["lines"][0]
        new = store.values["deadlock/versions/v2/voicelines.json"]["hero"]["lines"][0]
        self.assertEqual(old["transcription"], "corrected text")
        self.assertEqual(old["transcriptCorrection"]["originalText"], "old text")
        self.assertEqual(new["transcription"], "new Valve text")
        self.assertNotIn("transcriptCorrection", new)

    def test_update_minifies_unchanged_content_and_advances_revision_once(self) -> None:
        store = self.formatted_store()
        voice_key = "deadlock/versions/v1/voicelines.json"
        voice = store.values[voice_key]
        voice["text"] = '  Héllo 世界 👋 "quote"\n\t  '
        store.bodies[voice_key] = canonical_json(voice)
        original = json.loads(store.bodies[voice_key])

        plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)

        self.assertTrue(plan.deployable, plan.to_markdown())
        self.assertEqual(plan.record_changes, [])
        self.assertEqual(plan.version_revisions[0]["proposed"], 3)
        writes = {write.key: write for write in plan.writes}
        self.assertEqual(json.loads(writes[voice_key].body()), original)
        self.assertLess(len(writes[voice_key].body()), len(store.bodies[voice_key]))
        for write in plan.sorted_writes():
            self.assertEqual(write.body(), compact_json(write.value))
            store.put_json(write)
        inventory = store.values["deadlock/versions/v1/publish-inventory.json"]
        for name, info in inventory["files"].items():
            body = store.bodies[f"deadlock/versions/v1/{name}"]
            self.assertEqual(info["size"], len(body))
            self.assertEqual(info["sha256"], sha256_bytes(body))
        release = store.values["deadlock/versions/v1/release.json"]
        self.assertEqual(release["totalBytes"], sum(info["size"] for info in inventory["files"].values()))
        second = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
        self.assertTrue(second.deployable, second.to_markdown())
        self.assertEqual(second.writes, [])
        self.assertEqual(second.version_revisions, [])

    def test_minification_resumes_after_each_upload_without_another_revision(self) -> None:
        for completed in range(6):
            with self.subTest(completed=completed):
                store = self.formatted_store()
                first = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
                self.assertTrue(first.deployable, first.to_markdown())
                self.assertEqual(len(first.writes), 5)
                for write in first.sorted_writes()[:completed]:
                    store.put_json(write)
                second = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
                self.assertTrue(second.deployable, second.to_markdown())
                for write in second.sorted_writes():
                    store.put_json(write)
                self.assertEqual(store.values["deadlock/manifest.json"]["versions"][0]["contentRevision"], 3)
                third = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
                self.assertTrue(third.deployable, third.to_markdown())
                self.assertEqual(third.writes, [])

    def test_minification_checks_other_versions_and_mutable_inventory_json(self) -> None:
        values = self.published()
        prefix = "deadlock/versions/v0"
        values[f"{prefix}/voicelines.json"] = {"hero": {"lines": []}}
        values[f"{prefix}/conversations.json"] = {"conversations": []}
        values["deadlock/manifest.json"]["versions"].append({
            "id": "v0", "contentRevision": 1,
            "voiceLineUrl": f"{CDN}/{prefix}/voicelines.json",
            "conversationUrl": f"{CDN}/{prefix}/conversations.json",
        })
        self.add_version_metadata(values, "v0")
        names_key = "deadlock/character-names.json"
        values["deadlock/manifest.json"]["characterNamesUrl"] = f"{CDN}/{names_key}"
        values[names_key] = {"names": {"hero": "Héro"}}
        files = values[f"{prefix}/publish-inventory.json"]["files"]
        for name, mutable in (("localization/english.json", True), ("history.json", False)):
            value = {"text": "unchanged"}
            values[f"{prefix}/{name}"] = value
            body = canonical_json(value)
            files[name] = {"size": len(body), "sha256": sha256_bytes(body), "mutable": mutable}
        store = MemoryStore(values)
        formatted_keys = [names_key, f"{prefix}/voicelines.json", f"{prefix}/localization/english.json", f"{prefix}/history.json"]
        for key in formatted_keys:
            store.bodies[key] = canonical_json(values[key])

        plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)

        self.assertTrue(plan.deployable, plan.to_markdown())
        self.assertEqual(plan.affected_versions, ["v0"])
        self.assertEqual(plan.version_revisions[0]["proposed"], 2)
        writes = {write.key: write for write in plan.writes}
        for key in formatted_keys[:-1]:
            self.assertEqual(writes[key].body(), compact_json(values[key]))
        self.assertNotIn(f"{prefix}/history.json", writes)
        self.assertNotIn("deadlock/versions/v1/voicelines.json", writes)

    def test_public_verification_rejects_formatted_copy_of_compact_write(self) -> None:
        write = PlannedWrite("deadlock/data.json", {"text": "Héllo"}, None, "content", "minify", compact=True)
        public = PublicMemoryStore({write.key: write.value})
        public.bodies[write.key] = canonical_json(write.value)
        with self.assertRaisesRegex(ContentSyncError, "planned compact bytes"):
            verify_public_writes([write], public, attempts=1)
        public.bodies[write.key] = write.body()
        verify_public_writes([write], public, attempts=1)

    def enable_history(self, *version_ids: str) -> None:
        self.write_json(
            self.repo / "config" / "deadlock" / "voice-line-history.json",
            {
                "schemaVersion": 1,
                "game": "deadlock",
                "shardCount": 256,
                "officialVersions": list(version_ids),
            },
            indent=2,
        )

    def test_updates_every_occurrence_and_metadata_once(self) -> None:
        plan = self.target_plan(MemoryStore(self.published()))

        self.assertTrue(plan.deployable, plan.to_markdown())
        self.assertEqual(plan.matched_records, 2)
        self.assertEqual(len(plan.record_changes), 2)
        self.assertTrue(
            all(
                change["sourcePaths"] == ["transcripts/hero/line.mp3.json"]
                for change in plan.record_changes
            )
        )
        self.assertEqual(plan.affected_versions, ["v1"])
        self.assertEqual(
            [write.phase for write in plan.sorted_writes()],
            ["content", "content", "metadata", "metadata", "manifest"],
        )
        for key in (
            "deadlock/versions/v1/voicelines.json",
            "deadlock/versions/v1/conversations.json",
        ):
            write = next(write for write in plan.writes if write.key == key)
            self.assertEqual(write.body(), compact_json(write.value))
            aggregate = next(write.value for write in plan.writes if write.key == key)
            record = next(item for item, _path, _sha in self._walk(aggregate))
            self.assertEqual(record["transcription"], "corrected text")
            self.assertNotIn("officialtranscription", record)
            self.assertEqual(record["keep"], "unchanged")
        manifest = next(write.value for write in plan.writes if write.key == "deadlock/manifest.json")
        self.assertEqual(manifest["versions"][0]["contentRevision"], 3)

    def test_history_reconciliation_uses_immutable_shards_and_manifest_last(self) -> None:
        self.enable_history("v0", "v1")
        self.commit("configure voice-line history")
        values = self.published()
        old_record = {
            "filename": "hero/line.mp3",
            "audioKey": f"sha256/{SHA[:2]}/{SHA}.mp3",
            "transcription": "old text",
            "officialtranscription": True,
        }
        values["deadlock/versions/v0/voicelines.json"] = {
            "hero": {"lines": [old_record]}
        }
        values["deadlock/versions/v0/conversations.json"] = {
            "conversations": []
        }
        values["deadlock/manifest.json"]["versions"].append(
            {
                "id": "v0",
                "label": "Version 0",
                "contentRevision": 1,
                "voiceLineUrl": f"{CDN}/deadlock/versions/v0/voicelines.json",
                "conversationUrl": f"{CDN}/deadlock/versions/v0/conversations.json",
            }
        )
        self.add_version_metadata(values, "v0")
        store = MemoryStore(values)

        plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(
            base=self.base
        )

        self.assertTrue(plan.deployable, plan.to_markdown())
        self.assertEqual(plan.history["versions"], 2)
        self.assertEqual(plan.history["lines"], 1)
        self.assertEqual(plan.history["presenceLines"], 0)
        self.assertEqual(plan.history["transcriptDifferenceLines"], 0)
        shard = next(
            write
            for write in plan.writes
            if "/history/voicelines/shards/" in write.key
        )
        self.assertRegex(
            shard.key,
            r"^deadlock/history/voicelines/shards/[0-9a-f]{64}\.json$",
        )
        self.assertEqual(shard.cache_control, "public, max-age=31536000, immutable")
        history_manifest = next(
            write for write in plan.writes if write.phase == "history-manifest"
        )
        self.assertEqual(history_manifest.value["schemaVersion"], 2)
        self.assertEqual(
            history_manifest.value["identity"],
            "transitive-audio-sha256-lineage",
        )
        self.assertEqual(
            history_manifest.value["lookupIdentity"], "normalized-filename"
        )
        self.assertEqual(history_manifest.value["historyLines"], 1)
        self.assertEqual(history_manifest.value["lineageCount"], 1)
        self.assertEqual(history_manifest.value["aliasedLineageCount"], 0)
        self.assertEqual(history_manifest.value["branchedLineageCount"], 0)
        self.assertEqual(history_manifest.value["transcriptDifferenceLines"], 0)
        self.assertEqual(history_manifest.value["maxAliasesPerLineage"], 1)
        self.assertEqual(history_manifest.value["maxVariantsPerPeriod"], 1)
        transcript_lineage = next(
            write
            for write in plan.writes
            if "/history/voicelines/lineages/" in write.key
        )
        self.assertRegex(
            transcript_lineage.key,
            r"^deadlock/history/voicelines/lineages/[0-9a-f]{64}\.json$",
        )
        self.assertEqual(transcript_lineage.value["schemaVersion"], 1)
        transcript_lineages = history_manifest.value["transcriptLineages"]
        self.assertEqual(transcript_lineages["schemaVersion"], 1)
        self.assertEqual(
            transcript_lineages["identity"],
            "transitive-audio-sha256-lineage",
        )
        self.assertEqual(transcript_lineages["lookupIdentity"], "normalized-filename")
        self.assertEqual(transcript_lineages["lineCount"], 1)
        self.assertEqual(transcript_lineages["lineageCount"], 1)
        self.assertEqual(
            next(iter(transcript_lineages["shards"].values()))["url"],
            f"{CDN}/{transcript_lineage.key}",
        )
        self.assertEqual(shard.value["schemaVersion"], 2)
        self.assertEqual(
            next(iter(history_manifest.value["shards"].values()))["url"],
            f"{CDN}/{shard.key}",
        )
        presence = next(
            write
            for write in plan.writes
            if "/history/voicelines/presence/" in write.key
        )
        transcript_differences = next(
            write
            for write in plan.writes
            if "/history/voicelines/transcript-differences/" in write.key
        )
        self.assertEqual(presence.cache_control, "public, max-age=31536000, immutable")
        self.assertEqual(
            transcript_differences.cache_control,
            "public, max-age=31536000, immutable",
        )
        self.assertEqual(presence.value["schemaVersion"], 1)
        self.assertEqual(transcript_differences.value["schemaVersion"], 1)
        self.assertEqual(presence.value["filenames"], [])
        self.assertEqual(transcript_differences.value["filenames"], [])
        self.assertEqual(
            history_manifest.value["presence"]["url"], f"{CDN}/{presence.key}"
        )
        self.assertEqual(
            history_manifest.value["presence"]["criterion"], "multiple-events"
        )
        self.assertEqual(
            history_manifest.value["transcriptDifferences"]["url"],
            f"{CDN}/{transcript_differences.key}",
        )
        self.assertEqual(
            history_manifest.value["transcriptDifferences"]["criterion"],
            "transcription-text-differences",
        )
        search_index = next(
            write
            for write in plan.writes
            if "/search/voicelines/" in write.key
        )
        self.assertRegex(
            search_index.key,
            r"^deadlock/search/voicelines/[0-9a-f]{64}\.json$",
        )
        self.assertTrue(search_index.compact)
        self.assertEqual(
            len(search_index.body()),
            plan.history["searchIndexBytes"],
        )
        self.assertEqual(plan.history["searchIndexLineages"], 1)
        self.assertEqual(plan.history["searchIndexStates"], 2)
        self.assertEqual(
            [write.phase for write in plan.sorted_writes()],
            [
                "history-content",
                "history-content",
                "history-content",
                "history-content",
                "history-content",
                "history-manifest",
                "manifest",
            ],
        )
        root = next(write.value for write in plan.writes if write.phase == "manifest")
        self.assertEqual(
            root["voiceLineHistoryManifestUrl"],
            f"{CDN}/deadlock/history/voicelines/manifest.json",
        )
        self.assertEqual(root["voiceLineSearchIndexUrl"], f"{CDN}/{search_index.key}")

        for write in plan.sorted_writes():
            store.put_json(write)
        second = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(
            base=self.git("rev-parse", "HEAD").strip()
        )
        self.assertTrue(second.deployable, second.to_markdown())
        self.assertEqual(second.writes, [])

    def test_history_reconciliation_applies_manual_filename_correlations(self) -> None:
        self.write_json(
            self.repo / "transcripts" / "hero" / "old_line.mp3.json",
            {
                "schemaVersion": 3,
                "filename": "hero/old_line.mp3",
                "revisions": [
                    {
                        "sha256": [SHA_B],
                        "text": "prototype text",
                        "source": "official",
                    }
                ],
            },
            indent=2,
        )
        self.commit("add historical recording transcript")
        correlation_base = self.git("rev-parse", "HEAD").strip()
        self.enable_history("v0", "v1")
        correlations = {
            "schemaVersion": 1,
            "correlations": [["hero/line.mp3", "hero/old_line.mp3"]],
        }
        self.write_json(
            self.repo
            / "config"
            / "deadlock"
            / "voice-line-history-correlations.json",
            correlations,
            indent=2,
        )
        self.commit("configure manual history correlation")
        values = self.published()
        values["deadlock/versions/v0/voicelines.json"] = {
            "hero": {
                "lines": [
                    {
                        "filename": "hero/old_line.mp3",
                        "audioKey": f"sha256/{SHA_B[:2]}/{SHA_B}.mp3",
                        "transcription": "prototype text",
                        "officialtranscription": True,
                    }
                ]
            }
        }
        values["deadlock/versions/v0/conversations.json"] = {"conversations": []}
        values["deadlock/manifest.json"]["versions"].append(
            {
                "id": "v0",
                "label": "Version 0",
                "contentRevision": 1,
                "voiceLineUrl": f"{CDN}/deadlock/versions/v0/voicelines.json",
                "conversationUrl": f"{CDN}/deadlock/versions/v0/conversations.json",
            }
        )

        self.add_version_metadata(values, "v0")
        plan = ContentSyncPlanner(
            self.repo,
            MemoryStore(values),
            cdn_base_url=CDN,
        ).build(base=correlation_base)

        self.assertTrue(plan.deployable, plan.to_markdown())
        self.assertEqual(plan.history["manualCorrelationGroups"], 1)
        self.assertEqual(plan.history["lineages"], 1)
        self.assertEqual(plan.history["lines"], 2)
        history_manifest = next(
            write.value for write in plan.writes if write.phase == "history-manifest"
        )
        self.assertEqual(
            history_manifest["lineageSources"],
            ["audio-sha256", "manual-correlations"],
        )
        self.assertEqual(history_manifest["manualCorrelationGroups"], 1)
        self.assertEqual(
            history_manifest["manualCorrelationSha256"],
            sha256_bytes(canonical_json(correlations)),
        )
        search = next(
            write.value
            for write in plan.writes
            if "/search/voicelines/" in write.key
        )
        self.assertEqual(
            search["lineageSources"],
            ["audio-sha256", "manual-correlations"],
        )

        # A playback equivalence must not discard the original transcript or MP3.
        self.write_json(
            self.repo / "config/deadlock/recording-equivalence.json",
            {"schemaVersion": 1, "groups": [[SHA, SHA_B]]},
            indent=2,
        )
        self.commit("configure recording equivalence")
        grouped = ContentSyncPlanner(self.repo, MemoryStore(values), cdn_base_url=CDN).build(
            base=correlation_base
        )
        self.assertTrue(grouped.deployable, grouped.to_markdown())
        self.assertEqual(grouped.history["presenceLines"], 0)
        shard = next(w.value for w in grouped.writes if "/history/voicelines/shards/" in w.key)
        variants = [p["variants"][0] for p in next(iter(shard["lines"].values()))["periods"]]
        self.assertEqual(len({v["audioKey"] for v in variants}), 2)
        self.assertEqual({v["recordingId"] for v in variants}, {min(SHA, SHA_B)})

    @staticmethod
    def _walk(value: Any):
        from tools.content_sync import walk_audio_records

        return walk_audio_records(value)

    def test_third_state_blocks_without_becoming_deployable(self) -> None:
        values = self.published()
        values["deadlock/versions/v1/conversations.json"]["conversations"][0]["lines"][0][
            "transcription"
        ] = "out-of-band edit"
        plan = self.target_plan(MemoryStore(values))

        self.assertFalse(plan.deployable)
        self.assertEqual(plan.conflict_count, 1)

    def test_exact_conflict_approval_allows_overwrite(self) -> None:
        values = self.published()
        values["deadlock/versions/v1/conversations.json"]["conversations"][0]["lines"][0][
            "transcription"
        ] = "out-of-band edit"
        self.write_transcript("corrected text", "manual")
        self.commit("correct transcript")

        blocked = ContentSyncPlanner(
            self.repo, MemoryStore(values), cdn_base_url=CDN
        ).build(base=self.base)
        conflict = next(item for item in blocked.record_changes if item["status"] == "conflict")
        approval = ConflictApproval.from_json(
            {
                **{
                    field: conflict[field]
                    for field in ("version", "key", "jsonPath", "sha256")
                },
                "current": conflict["current"],
                "desired": {
                    "text": conflict["desired"]["text"],
                    "officialtranscription": conflict["desired"]["officialtranscription"],
                },
            },
            0,
        )
        approved = ContentSyncPlanner(
            self.repo,
            MemoryStore(values),
            cdn_base_url=CDN,
            conflict_approvals=[approval],
        ).build(base=self.base)

        self.assertTrue(approved.deployable, approved.to_markdown())
        self.assertEqual(approved.conflict_count, 0)
        self.assertEqual(
            sum(item["status"] == "approved_update" for item in approved.record_changes),
            1,
        )
        conversation = next(
            write.value
            for write in approved.writes
            if write.key == "deadlock/versions/v1/conversations.json"
        )
        record = conversation["conversations"][0]["lines"][0]
        self.assertEqual(record["transcription"], "corrected text")

    def test_changed_conflict_identity_or_state_is_not_approved(self) -> None:
        values = self.published()
        values["deadlock/versions/v1/conversations.json"]["conversations"][0]["lines"][0][
            "transcription"
        ] = "new third state"
        self.write_transcript("corrected text", "manual")
        self.commit("correct transcript")
        approval = ConflictApproval(
            version="v1",
            key="deadlock/versions/v1/conversations.json",
            json_path="$/conversations/0/lines/0",
            sha256=SHA,
            current_text="new third state",
            current_official=True,
            desired_text="corrected text",
            desired_official=False,
        )

        for field, changed in {
            "version": "v2",
            "key": "deadlock/versions/v1/voicelines.json",
            "json_path": "$/conversations/0/lines/1",
            "sha256": SHA_B,
            "current_text": "different approved state",
            "current_official": False,
            "desired_text": "different target text",
            "desired_official": True,
        }.items():
            with self.subTest(field=field):
                plan = ContentSyncPlanner(
                    self.repo,
                    MemoryStore(values),
                    cdn_base_url=CDN,
                    conflict_approvals=[replace(approval, **{field: changed})],
                ).build(base=self.base)

                self.assertFalse(plan.deployable)
                self.assertEqual(plan.conflict_count, 1)

    def test_conflict_approval_loader_rejects_duplicates(self) -> None:
        approval = {
            "version": "v1",
            "key": "deadlock/versions/v1/conversations.json",
            "jsonPath": "$/conversations/0/lines/0",
            "sha256": SHA,
            "current": {"text": "third state", "officialtranscription": False},
            "desired": {"text": "corrected text", "officialtranscription": False},
        }
        path = self.repo / "approvals.json"
        path.write_text(
            json.dumps({"schemaVersion": 1, "approvals": [approval, approval]}),
            encoding="utf-8",
        )

        with self.assertRaisesRegex(ContentSyncError, "duplicate"):
            load_conflict_approvals(path)

    def test_ambiguous_base_may_converge_to_one_target_state(self) -> None:
        alias_path = self.repo / "transcripts" / "hero" / "line_alias.mp3.json"
        self.write_json(
            alias_path,
            {
                "schemaVersion": 3,
                "filename": "hero/line_alias.mp3",
                "revisions": [
                    {
                        "sha256": [SHA],
                        "text": "generated base text",
                        "source": "generated",
                        "model": "test-model",
                    }
                ],
            },
            indent=2,
        )
        self.commit("add conflicting hash alias")
        ambiguous_base = self.git("rev-parse", "HEAD").strip()

        self.write_transcript("corrected text", "official")
        self.write_json(
            alias_path,
            {
                "schemaVersion": 3,
                "filename": "hero/line_alias.mp3",
                "revisions": [
                    {"sha256": [SHA], "text": "corrected text", "source": "official"}
                ],
            },
            indent=2,
        )
        self.commit("converge hash aliases")

        plan = ContentSyncPlanner(
            self.repo, MemoryStore(self.published()), cdn_base_url=CDN
        ).build(base=ambiguous_base)

        self.assertTrue(plan.deployable, plan.to_markdown())
        self.assertEqual(plan.conflict_count, 0)
        self.assertEqual(len(plan.record_changes), 2)
        for change in plan.record_changes:
            self.assertEqual(len(change["expectedOldStates"]), 2)

    def test_incremental_plan_accepts_schema_v2_only_in_historical_base(self) -> None:
        value = json.loads(self.transcript_path.read_text(encoding="utf-8"))
        value["schemaVersion"] = 2
        value["revisions"][0]["sha256"] = SHA
        self.write_json(self.transcript_path, value, indent=2)
        self.commit("legacy v2 base")
        legacy_base = self.git("rev-parse", "HEAD").strip()

        self.write_transcript("corrected text", "official")
        self.commit("migrate and correct transcript")

        plan = ContentSyncPlanner(
            self.repo, MemoryStore(self.published()), cdn_base_url=CDN
        ).build(base=legacy_base)

        self.assertTrue(plan.deployable, plan.to_markdown())
        self.assertEqual(plan.conflict_count, 0)
        self.assertEqual(len(plan.record_changes), 2)
        self.assertTrue(all(change["status"] == "update" for change in plan.record_changes))

    def test_current_worktree_still_rejects_schema_v2(self) -> None:
        value = json.loads(self.transcript_path.read_text(encoding="utf-8"))
        value["schemaVersion"] = 2
        value["revisions"][0]["sha256"] = SHA
        self.write_json(self.transcript_path, value, indent=2)

        report = validate_repository(self.repo)

        self.assertFalse(report.valid)
        self.assertTrue(any("schemaVersion must be 3" in item for item in report.errors))

    def test_validation_rejects_duplicate_manual_correlation_filenames(self) -> None:
        self.write_json(
            self.repo
            / "config"
            / "deadlock"
            / "voice-line-history-correlations.json",
            {
                "schemaVersion": 1,
                "correlations": [
                    ["hero/first.mp3", "hero/shared.mp3"],
                    ["hero/second.mp3", "hero/shared.mp3"],
                ],
            },
            indent=2,
        )

        report = validate_repository(self.repo)

        self.assertFalse(report.valid)
        self.assertTrue(
            any("duplicates a filename" in error for error in report.errors)
        )

    def test_silent_projection_can_match_version_local_audio(self) -> None:
        record = {"filename": "hero/line.mp3"}
        inventory = {"audio/hero/line.mp3": {"sha256": SHA}}
        self.assertEqual(list(walk_audio_records({"rows": [record]}, version_audio=inventory)),
                         [(record, "$/rows/0", SHA)])
        self.assertEqual(list(walk_audio_records({"rows": [record]})), [])
        record["audioKey"] = f"sha256/{SHA[:2]}/{SHA}.mp3"
        record["audioUrl"] = "https://cdn.example/replacement.mp3"
        self.assertEqual(list(walk_audio_records(record, version_audio=inventory)), [])
        record["audioUrl"] = f"https://cdn.example/audio/{record['audioKey']}?revision=2"
        self.assertEqual(list(walk_audio_records(record, version_audio=inventory)), [(record, "$", SHA)])

    def test_silent_registry_projects_inline_and_clears_removed_hashes(self) -> None:
        registry = {"schemaVersion": 1, "sha256": [SHA]}
        path = self.repo / "config" / "deadlock" / "silent-recordings.json"
        self.write_json(path, registry)
        self.commit("register silent recording")
        plan = ContentSyncPlanner(
            self.repo, MemoryStore(self.published()), cdn_base_url=CDN
        ).build(base=self.base)
        self.assertTrue(plan.deployable, plan.to_markdown())
        self.assertEqual(plan.affected_versions, ["v1"])
        writes = {write.key: write.value for write in plan.writes}
        self.assertNotIn("deadlock/silent-recordings.json", writes)
        self.assertEqual(writes["deadlock/manifest.json"]["silentRecordingHashes"], [SHA])
        entry = writes["deadlock/manifest.json"]["versions"][0]
        for field in ("voiceLineUrl", "conversationUrl"):
            item = writes[entry[field].removeprefix(f"{CDN}/")]
            self.assertTrue(all(record.get("silent") is True for record, _, _ in walk_audio_records(item)))
        registered = self.git("rev-parse", "HEAD").strip()
        self.write_json(path, {"schemaVersion": 1, "sha256": []})
        self.commit("clear the registry")
        cleared = ContentSyncPlanner(
            self.repo, MemoryStore({**self.published(), **writes}), cdn_base_url=CDN
        ).build(base=registered)
        self.assertTrue(cleared.deployable, cleared.to_markdown())
        cleared_writes = {write.key: write.value for write in cleared.writes}
        self.assertEqual(cleared_writes["deadlock/manifest.json"]["silentRecordingHashes"], [])
        for field in ("voiceLineUrl", "conversationUrl"):
            item = cleared_writes[entry[field].removeprefix(f"{CDN}/")]
            self.assertTrue(all("silent" not in record for record, _, _ in walk_audio_records(item)))

        self.write_json(path, {"schemaVersion": 1, "sha256": [SHA, SHA]})
        report = validate_repository(self.repo)
        self.assertFalse(report.valid)
        self.assertTrue(any("silent-recordings.json" in error for error in report.errors))

    def test_formatting_only_direct_config_change_is_source_noop(self) -> None:
        path = self.repo / "config" / "deadlock" / "versions" / "v1" / "character-names.json"
        value = {"schemaVersion": 1, "game": "deadlock", "names": {"hero": "Hero"}}
        self.write_json(path, value)
        self.commit("add overlay")
        config_base = self.git("rev-parse", "HEAD").strip()
        path.write_text(json.dumps(value, indent=4) + "\n", encoding="utf-8")
        self.commit("format overlay")
        published = self.published()
        published["deadlock/versions/v1/character-names.json"] = value

        plan = ContentSyncPlanner(
            self.repo, MemoryStore(published), cdn_base_url=CDN
        ).build(base=config_base)

        self.assertTrue(plan.deployable, plan.to_markdown())
        self.assertEqual(plan.config_changes[0]["status"], "source_noop")
        self.assertEqual(plan.writes, [])
        self.assertEqual(plan.affected_versions, [])

    def catalog_fixture(self):
        config = self.repo / "config/deadlock"
        self.rules_path = config / "voice-line-categories.json"
        self.tags_path = config / "conversation-tags.json"
        self.rules = {
            "schemaVersion": 1, "game": "deadlock",
            "folders": {"abilities": {"label": "Abilities", "parent": None}},
            "categories": {
                "cast": {"label": "Cast", "parent": "abilities", "sources": ["Use Power > Power4"]},
                "upgrade": {"label": "Upgrade", "parent": "abilities", "sources": []},
            },
            "filenameOverrides": {}, "versionOverrides": {},
        }
        self.tags = {
            "schemaVersion": 1, "game": "deadlock", "tags": {"story": "Story"},
            "assignments": {"hero_convo01": ["story"]},
        }
        self.write_json(self.rules_path, self.rules)
        self.write_json(self.tags_path, self.tags)
        values = self.published()
        self.prefix = "deadlock/versions/v1/"
        voice = values[self.prefix + "voicelines.json"]
        line = voice["hero"].pop("lines")[0]
        voice["hero"]["Self"] = {"Use Power": {"Power4": [line, dict(line)]}}
        conversation = values[self.prefix + "conversations.json"]["conversations"][0]
        conversation.update(tags={"content": ["other"]}, contentTags=["recording"])
        self.add_version_metadata(values, "v1")
        return MemoryStore(values)

    def test_nested_order_updates_and_clears_only_manifest(self):
        store = self.catalog_fixture()
        self.rules["folders"]["abilities.use"] = {"label": "Use", "parent": "abilities"}
        self.rules["categories"]["cast"]["parent"] = "abilities.use"
        self.write_json(self.rules_path, self.rules)
        self.commit("add nested folder")
        plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
        self.assertTrue(plan.deployable, plan.errors)
        path = self.rules_path.with_name("voice-line-order.json")
        for config in ({"abilities": ["use"], "abilities.use": ["cast"]}, {}):
            for write in plan.sorted_writes():
                store.put_json(write)
            self.write_json(path, config)
            self.commit("change order")
            plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=plan.target_commit)
            self.assertTrue(plan.deployable, plan.errors)
            self.assertEqual([write.key for write in plan.writes], ["deadlock/manifest.json"])
            manifest = plan.writes[0].value
            if config:
                self.assertEqual(manifest["voiceLineSubcategoryOrders"], [
                    {"path": ["Abilities"], "order": ["Use"]},
                    {"path": ["Abilities", "Use"], "order": ["Cast"]},
                ])
            else:
                self.assertNotIn("voiceLineSubcategoryOrders", manifest)
        for bad in ({"root": ["cast"]}, {"abilities": ["use", "abilities.use"]}, {"cast": []}):
            self.write_json(path, bad)
            self.commit("invalid order")
            invalid = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=plan.target_commit)
            self.assertFalse(invalid.deployable)
            self.assertTrue(invalid.validation.errors)

    def test_root_order_alone_updates_only_the_shared_manifest(self):
        store = self.catalog_fixture()
        self.rules["folders"]["other"] = {"label": "Other", "parent": None}
        self.rules["categories"]["upgrade"]["parent"] = "other"
        self.write_json(self.rules_path, self.rules)
        self.commit("add second root")
        first = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
        self.assertTrue(first.deployable, first.errors)
        for write in first.sorted_writes():
            store.put_json(write)
        self.rules["folders"] = dict(reversed(self.rules["folders"].items()))
        self.write_json(self.rules_path, self.rules)
        self.commit("reorder roots")
        plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=first.target_commit)
        self.assertTrue(plan.deployable, plan.errors)
        self.assertEqual(plan.affected_versions, [])
        self.assertEqual([write.key for write in plan.writes], ["deadlock/manifest.json"])
        self.assertEqual(plan.writes[0].value["voiceLineCategoryOrder"], ["Other", "Abilities"])

    def test_catalog_sync_preserves_transcript_edits_and_replays_original_paths(self):
        store = self.catalog_fixture()
        self.rules["filenameOverrides"]["hero/line.mp3"] = "upgrade"
        self.write_json(self.rules_path, self.rules)
        plan = self.target_plan(store)
        self.assertTrue(plan.deployable, plan.errors)
        self.assertEqual(plan.affected_versions, ["v1"])
        for write in plan.sorted_writes():
            store.put_json(write)
        voice = store.values[self.prefix + "voicelines.json"]["hero"]["Self"]["Abilities"]
        self.assertEqual(len(voice["Upgrade"]), 2)
        for line in voice["Upgrade"]:
            self.assertEqual(line["categoryId"], "upgrade")
            self.assertEqual(line["comparisonCategoryPath"], "Use Power / Power4")
            self.assertEqual(line["transcription"], "corrected text")
        catalog = store.values[self.prefix + "conversations.json"]
        row = catalog["conversations"][0]
        self.assertEqual(row["tags"], {"content": ["other"], "setting": ["story"]})
        self.assertEqual(row["contentTags"], ["recording"])
        self.assertEqual(row["lines"][0]["transcription"], "corrected text")
        self.assertEqual(store.values[self.prefix + "release.json"]["contentRevision"], 3)
        self.assertEqual(catalog["categoryRules"]["commit"], plan.target_commit)

        self.rules["filenameOverrides"].clear()
        self.rules["categories"]["cast"]["label"] = "Renamed"
        self.tags["groups"] = {"story": "content"}
        self.write_json(self.rules_path, self.rules)
        self.write_json(self.tags_path, self.tags)
        self.commit("move and rename")
        second = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=plan.target_commit)
        self.assertTrue(second.deployable, second.errors)
        for write in second.sorted_writes():
            store.put_json(write)
        lines = store.values[self.prefix + "voicelines.json"]["hero"]["Self"]["Abilities"]["Renamed"]
        self.assertEqual([line["categoryId"] for line in lines], ["cast", "cast"])
        row = store.values[self.prefix + "conversations.json"]["conversations"][0]
        self.assertEqual(row["tags"], {"content": ["other", "story"], "setting": []})

        self.tags["assignments"].clear()
        self.write_json(self.tags_path, self.tags)
        self.commit("clear assignment")
        third = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=second.target_commit)
        self.assertTrue(third.deployable, third.errors)
        self.assertNotIn(self.prefix + "voicelines.json", [w.key for w in third.writes])
        for write in third.sorted_writes():
            store.put_json(write)
        row = store.values[self.prefix + "conversations.json"]["conversations"][0]
        self.assertEqual(row["tags"], {"content": ["other"], "setting": []})

    def test_catalog_resume_and_mod_only_override(self):
        store = self.catalog_fixture()
        entry = store.values["deadlock/manifest.json"]["versions"][0]
        mod = dict(entry, id="mod", kind="custom", basedOnVersion="v1")
        for field in ("voiceLineUrl", "conversationUrl"):
            mod[field] = entry[field].replace("/v1/", "/mod/")
        store.values["deadlock/manifest.json"]["versions"].append(mod)
        for name in ("voicelines.json", "conversations.json"):
            store.values["deadlock/versions/mod/" + name] = copy.deepcopy(store.values[self.prefix + name])
        self.add_version_metadata(store.values, "mod")
        self.tags["assignments"].clear()
        self.write_json(self.tags_path, self.tags)
        self.commit("apply rules")

        def build():
            return ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
        first = build()
        self.assertTrue(first.deployable, first.errors)
        # Simulate just the voice upload finishing before a parallel worker failed.
        voice_only = copy.deepcopy(store)
        voice_only.put_json(next(w for w in first.writes if w.key == self.prefix + "voicelines.json"))
        retry = ContentSyncPlanner(self.repo, voice_only, cdn_base_url=CDN).build(base=self.base)
        self.assertTrue(retry.deployable, retry.errors)
        for write in retry.sorted_writes():
            voice_only.put_json(write)
        self.assertEqual(voice_only.values[self.prefix + "release.json"]["categoryRules"]["commit"],
                         first.target_commit)
        self.assertIn("2 placements", first.to_markdown())
        for count in range(len(first.writes) + 1):
            partial = copy.deepcopy(store)
            for write in first.sorted_writes()[:count]:
                partial.put_json(write)
            resumed = ContentSyncPlanner(self.repo, partial, cdn_base_url=CDN).build(base=self.base)
            self.assertTrue(resumed.deployable, resumed.errors)
            for write in resumed.sorted_writes():
                partial.put_json(write)
            for item in partial.values["deadlock/manifest.json"]["versions"]:
                self.assertEqual(item["contentRevision"], 3)
                self.assertEqual(item["categoryRules"]["commit"], first.target_commit)
        for write in first.sorted_writes():
            store.put_json(write)
        self.assertFalse(build().writes)
        self.base = first.target_commit
        self.rules["versionOverrides"]["mod"] = {"Use Power > Power4": "upgrade"}
        self.write_json(self.rules_path, self.rules)
        self.commit("override mod")
        plan = build()
        self.assertTrue(plan.deployable, plan.errors)
        self.assertEqual(plan.affected_versions, ["mod"])

    def test_tag_label_change_updates_only_versions_using_the_tag(self):
        store = self.catalog_fixture()
        self.commit("first assignments")
        initial = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
        for write in initial.sorted_writes():
            store.put_json(write)
        self.tags["tags"]["story"] = "Revised title"
        self.write_json(self.tags_path, self.tags)
        self.commit("rename displayed tag")
        plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=initial.target_commit)
        self.assertTrue(plan.deployable, plan.errors)
        changes = {w.key: w.value for w in plan.writes}
        self.assertNotIn(self.prefix + "voicelines.json", changes)
        catalog = changes[self.prefix + "conversations.json"]
        self.assertEqual(catalog["conversationTagLabels"], {"story": "Revised title"})
        for write in plan.sorted_writes():
            store.put_json(write)
        self.tags["tags"]["unused"] = "Unused"
        self.write_json(self.tags_path, self.tags)
        self.commit("add unused label")
        noop = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=plan.target_commit)
        self.assertTrue(noop.deployable, noop.errors)
        self.assertFalse(noop.writes)

    def test_unmatched_catalog_or_removed_config_blocks_publication(self):
        store = self.catalog_fixture()
        self.rules["categories"]["cast"]["sources"] = []
        self.write_json(self.rules_path, self.rules)
        self.commit("drop source")
        plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
        self.assertFalse(plan.deployable)
        self.assertIn("Unmatched category", str(plan.errors))
        self.tags_path.unlink()
        self.commit("remove configuration")
        plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)
        self.assertFalse(plan.deployable)
        self.assertIn("conversation-tags.json", str(plan.errors))

    def test_generator_input_change_blocks_phase_one(self) -> None:
        self.write_json(
            self.repo / "config" / "deadlock" / "character-mappings.json",
            {},
        )
        self.commit("change generator input")
        plan = ContentSyncPlanner(
            self.repo, MemoryStore(self.published()), cdn_base_url=CDN
        ).build(base=self.base)

        self.assertFalse(plan.deployable)
        self.assertEqual(
            plan.unsupported_paths,
            ["config/deadlock/character-mappings.json"],
        )

    def test_regeneration_acknowledgement_requires_exact_config_and_published_release(self) -> None:
        self.check_regeneration_acknowledgement("config/deadlock/character-mappings.json")

    def test_groups_regeneration_acknowledgement_requires_exact_config_and_published_release(self) -> None:
        groups = {
            "schemaVersion": 1,
            "unmatched": {"voice": "keep-topic-at-root", "ping": "keep-topic-at-pings-root"},
            "pingRoot": "Pings",
            "groups": [],
            "overrides": [],
        }
        self.check_regeneration_acknowledgement(
            "config/deadlock/voiceline-groups.json", groups,
            {**groups, "rootTopicOrder": ["hero_debut"]})

    def check_regeneration_acknowledgement(self, config_path: str, config=None, changed_config=None) -> None:
        config = {} if config is None else config
        changed_config = {"newhero": ["newhero"]} if changed_config is None else changed_config
        self.write_json(self.repo / config_path, config)
        self.commit("regenerated config")
        evidence = {"version": "v1", "publishedAt": "2026-10-02T21:20:35Z", "contentRevision": 1}
        approval = {"path": config_path, "sha256": sha256_bytes(canonical_json(config)), "releases": [evidence]}
        published = self.published()
        published["deadlock/versions/v1/release.json"].update(id="v1", publishedAt=evidence["publishedAt"], contentRevision=2)
        plan = ContentSyncPlanner(self.repo, MemoryStore(published), cdn_base_url=CDN,
            regeneration_approvals={config_path: approval}).build(base=self.base)
        self.assertTrue(plan.deployable, plan.to_markdown())
        self.assertIn(config_path, plan.ignored_paths)
        self.assertTrue(any("Regeneration already completed" in item for item in plan.warnings))
        for field, value in [("publishedAt", "different"), ("contentRevision", 0), ("id", "other")]:
            with self.subTest(field=field):
                changed = json.loads(json.dumps(published))
                changed["deadlock/versions/v1/release.json"][field] = value
                blocked = ContentSyncPlanner(self.repo, MemoryStore(changed), cdn_base_url=CDN,
                    regeneration_approvals={config_path: approval}).build(base=self.base)
                self.assertFalse(blocked.deployable)
                self.assertIn(config_path, blocked.unsupported_paths)
        self.write_json(self.repo / config_path, changed_config)
        self.commit("new config requires another regeneration")
        blocked = ContentSyncPlanner(self.repo, MemoryStore(published), cdn_base_url=CDN,
            regeneration_approvals={config_path: approval}).build(base=self.base)
        self.assertFalse(blocked.deployable)
        self.assertIn(config_path, blocked.unsupported_paths)

    def test_regeneration_approval_loader_rejects_missing_evidence_and_duplicate_paths(self) -> None:
        path = self.repo / "approvals.json"
        entry = {"path": "config/deadlock/character-mappings.json", "sha256": SHA,
                 "releases": [{"version": "v1", "publishedAt": "2026-10-02", "contentRevision": 1}]}
        self.write_json(path, {"schemaVersion": 1, "approvals": [entry]})
        self.assertEqual(load_regeneration_approvals(path), {entry["path"]: entry})
        for entries in [[entry, entry], [{**entry, "releases": []}], [{**entry, "sha256": "bad"}]]:
            self.write_json(path, {"schemaVersion": 1, "approvals": entries})
            with self.assertRaises(ContentSyncError):
                load_regeneration_approvals(path)

    def test_planning_rejects_uncommitted_content(self) -> None:
        self.write_transcript("uncommitted", "manual")
        with self.assertRaisesRegex(ContentSyncError, "clean committed content tree"):
            ContentSyncPlanner(
                self.repo, MemoryStore(self.published()), cdn_base_url=CDN
            ).build(base=self.base)

    def test_incremental_plan_rejects_removed_recording_hash(self) -> None:
        value = json.loads(self.transcript_path.read_text(encoding="utf-8"))
        value["revisions"] = []
        self.write_json(self.transcript_path, value, indent=2)
        self.commit("remove recording hash")

        plan = ContentSyncPlanner(
            self.repo, MemoryStore(self.published()), cdn_base_url=CDN
        ).build(base=self.base)

        self.assertFalse(plan.deployable)
        self.assertTrue(
            any(
                "Recording hashes may be moved" in error and SHA in error
                for error in plan.errors
            )
        )

    def test_incremental_plan_allows_recording_hash_move(self) -> None:
        original = json.loads(self.transcript_path.read_text(encoding="utf-8"))
        original["revisions"] = []
        self.write_json(self.transcript_path, original, indent=2)
        moved = self.repo / "transcripts" / "hero" / "moved.mp3.json"
        self.write_json(
            moved,
            {
                "schemaVersion": 3,
                "filename": "hero/moved.mp3",
                "revisions": [
                    {"sha256": [SHA], "text": "old text", "source": "official"}
                ],
            },
            indent=2,
        )
        self.commit("move recording hash")

        plan = ContentSyncPlanner(
            self.repo, MemoryStore(self.published()), cdn_base_url=CDN
        ).build(base=self.base)

        self.assertTrue(plan.deployable, plan.to_markdown())
        self.assertFalse(any("must not be deleted" in error for error in plan.errors))

    def test_validation_enforces_transcript_schema(self) -> None:
        value = json.loads(self.transcript_path.read_text(encoding="utf-8"))
        value["extra"] = True
        value["revisions"][0].pop("source")
        self.write_json(self.transcript_path, value)
        report = validate_repository(self.repo)
        self.assertFalse(report.valid)
        self.assertTrue(any("unexpected fields" in item for item in report.errors))
        self.assertTrue(any("missing source" in item for item in report.errors))

    def test_validation_rejects_conflicting_duplicate_hash_states(self) -> None:
        duplicate = self.repo / "transcripts" / "hero" / "alias.mp3.json"
        self.write_json(
            duplicate,
            {
                "schemaVersion": 3,
                "filename": "hero/alias.mp3",
                "revisions": [
                    {"sha256": [SHA], "text": "different", "source": "manual"}
                ],
            },
            indent=2,
        )

        report = validate_repository(self.repo)

        self.assertFalse(report.valid)
        self.assertTrue(
            any("conflicting repository states" in item for item in report.errors)
        )

    def test_r2_writes_use_create_and_replace_preconditions(self) -> None:
        client = FakeR2Client()
        store = R2JsonStore("bucket", "https://account.r2.example", client=client)
        store.put_json(PlannedWrite("replace.json", {"a": 1}, '"etag"', "content", "test"))
        store.put_json(PlannedWrite("create.json", {"a": 1}, None, "content", "test"))
        store.put_json(
            PlannedWrite(
                "compact.json",
                {"a": 1},
                None,
                "history-content",
                "test",
                compact=True,
            )
        )
        self.assertEqual(client.puts[0]["IfMatch"], '"etag"')
        self.assertEqual(client.puts[1]["IfNoneMatch"], "*")
        self.assertEqual(client.puts[2]["Body"], b'{"a":1}')

    def test_r2_precondition_failure_stops_the_write(self) -> None:
        class PreconditionFailed(Exception):
            response = {
                "Error": {"Code": "PreconditionFailed"},
                "ResponseMetadata": {"HTTPStatusCode": 412},
            }

        class FailingClient:
            @staticmethod
            def put_object(**_kwargs: Any) -> None:
                raise PreconditionFailed()

        store = R2JsonStore("bucket", "https://account.r2.example", client=FailingClient())
        with self.assertRaisesRegex(ContentSyncError, "precondition failed"):
            store.put_json(
                PlannedWrite("replace.json", {"a": 1}, '"etag"', "content", "test")
            )

    def test_immutable_r2_rerun_accepts_identical_existing_object(self) -> None:
        value = {"schemaVersion": 1, "lines": {}}

        class PreconditionFailed(Exception):
            response = {
                "Error": {"Code": "PreconditionFailed"},
                "ResponseMetadata": {"HTTPStatusCode": 412},
            }

        class ExistingImmutableClient:
            @staticmethod
            def put_object(**_kwargs: Any) -> None:
                raise PreconditionFailed()

            @staticmethod
            def get_object(**_kwargs: Any) -> dict[str, Any]:
                return {"Body": io.BytesIO(canonical_json(value)), "ETag": '"existing"'}

        store = R2JsonStore(
            "bucket", "https://account.r2.example", client=ExistingImmutableClient()
        )
        store.put_json(
            PlannedWrite(
                "deadlock/history/voicelines/shards/hash.json",
                value,
                None,
                "history-content",
                "test retry",
                cache_control="public, max-age=31536000, immutable",
            )
        )

    def test_compact_immutable_r2_rerun_requires_identical_bytes(self) -> None:
        value = {"schemaVersion": 1, "records": [[1, 2, 3]]}

        class PreconditionFailed(Exception):
            response = {
                "Error": {"Code": "PreconditionFailed"},
                "ResponseMetadata": {"HTTPStatusCode": 412},
            }

        class ExistingCompactClient:
            @staticmethod
            def put_object(**_kwargs: Any) -> None:
                raise PreconditionFailed()

            @staticmethod
            def get_object(**_kwargs: Any) -> dict[str, Any]:
                return {"Body": io.BytesIO(compact_json(value)), "ETag": '"existing"'}

        store = R2JsonStore(
            "bucket", "https://account.r2.example", client=ExistingCompactClient()
        )
        store.put_json(
            PlannedWrite(
                "deadlock/search/voicelines/hash.json",
                value,
                None,
                "history-content",
                "test compact retry",
                cache_control="public, max-age=31536000, immutable",
                compact=True,
            )
        )

    def test_compact_immutable_r2_rerun_rejects_different_serialization(self) -> None:
        value = {"schemaVersion": 1, "records": [[1, 2, 3]]}

        class PreconditionFailed(Exception):
            response = {
                "Error": {"Code": "PreconditionFailed"},
                "ResponseMetadata": {"HTTPStatusCode": 412},
            }

        class ExistingPrettyClient:
            @staticmethod
            def put_object(**_kwargs: Any) -> None:
                raise PreconditionFailed()

            @staticmethod
            def get_object(**_kwargs: Any) -> dict[str, Any]:
                return {"Body": io.BytesIO(canonical_json(value)), "ETag": '"existing"'}

        store = R2JsonStore(
            "bucket", "https://account.r2.example", client=ExistingPrettyClient()
        )
        with self.assertRaisesRegex(ContentSyncError, "precondition failed"):
            store.put_json(
                PlannedWrite(
                    "deadlock/search/voicelines/hash.json",
                    value,
                    None,
                    "history-content",
                    "test mismatched retry",
                    cache_control="public, max-age=31536000, immutable",
                    compact=True,
                )
            )

    def test_partial_rerun_finishes_metadata_without_second_revision(self) -> None:
        store = MemoryStore(self.published())
        first = self.target_plan(store)
        for write in first.sorted_writes():
            if write.phase == "content" or write.key.endswith("publish-inventory.json"):
                store.put_json(write)

        second = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)

        self.assertTrue(second.deployable, second.to_markdown())
        self.assertEqual(second.version_revisions[0]["proposed"], 3)
        self.assertEqual(
            [write.key for write in second.sorted_writes()],
            ["deadlock/versions/v1/release.json", "deadlock/manifest.json"],
        )

    def test_manifest_precedes_verified_private_cursor_only(self) -> None:
        validation = RepositoryValidation(repo=self.repo)
        plan = SyncPlan(
            repository="owner/repo",
            base_commit=self.base,
            target_commit="b" * 40,
            game="deadlock",
            baseline=False,
            created_at="2026-01-01T00:00:00Z",
            validation=validation,
            writes=[
                PlannedWrite("deadlock/manifest.json", {"phase": 3}, '"m"', "manifest", "m"),
                PlannedWrite("deadlock/v/content.json", {"phase": 1}, '"c"', "content", "c"),
                PlannedWrite("deadlock/v/release.json", {"phase": 2}, '"r"', "metadata", "r"),
            ],
        )
        values = {write.key: write.value for write in plan.writes}
        r2 = MemoryStore({})
        public = PublicMemoryStore(values)
        result = deploy_plan(
            plan,
            r2,  # type: ignore[arg-type]
            public,  # type: ignore[arg-type]
            StoredJson("cursor", None, None, None),
            "deadlock/_internal/transcript-sync.json",
        )
        self.assertEqual(
            r2.events,
            [
                "deadlock/v/content.json",
                "deadlock/v/release.json",
                "deadlock/manifest.json",
                "deadlock/_internal/transcript-sync.json",
            ],
        )
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(
            result["completedWrites"],
            [
                "deadlock/v/content.json",
                "deadlock/v/release.json",
                "deadlock/manifest.json",
            ],
        )
        self.assertTrue(result["cursorWritten"])

    def deploy_writes(self, store: MemoryStore, writes: list[PlannedWrite]) -> dict[str, Any]:
        return deploy_plan(
            replace(self.target_plan(MemoryStore(self.published())), writes=writes),
            store,  # type: ignore[arg-type]
            PublicMemoryStore({write.key: write.value for write in writes}),  # type: ignore[arg-type]
            StoredJson("cursor", None, None, None),
            "cursor.json",
            result_path=self.repo / "result.json",
        )

    def test_uploads_overlap_within_a_phase_but_not_across_phases(self) -> None:
        both_uploading = threading.Barrier(2, timeout=10)

        class ObservingStore(MemoryStore):
            def put_json(self, write: PlannedWrite) -> None:
                if write.phase == "content":
                    both_uploading.wait()
                    time.sleep(0.05)  # An overlapping later phase would overtake now.
                super().put_json(write)

        store = ObservingStore({})
        result = self.deploy_writes(
            store,
            [
                PlannedWrite("manifest.json", {}, None, "manifest", "test"),
                PlannedWrite("a.json", {}, None, "content", "test"),
                PlannedWrite("b.json", {}, None, "content", "test"),
                PlannedWrite("release.json", {}, None, "metadata", "test"),
            ],
        )

        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(set(store.events[:2]), {"a.json", "b.json"})
        self.assertEqual(store.events[2:], ["release.json", "manifest.json", "cursor.json"])

    def test_failed_upload_stops_later_phases_and_keeps_the_cursor(self) -> None:
        class FailingStore(MemoryStore):
            def put_json(self, write: PlannedWrite) -> None:
                if write.key == "b.json":
                    raise ContentSyncError("another writer changed it")
                super().put_json(write)

        store = FailingStore({})
        with self.assertRaisesRegex(ContentSyncError, "another writer changed it"):
            self.deploy_writes(
                store,
                [
                    PlannedWrite("a.json", {}, None, "content", "test"),
                    PlannedWrite("b.json", {}, None, "content", "test"),
                    PlannedWrite("manifest.json", {}, None, "manifest", "test"),
                ],
            )

        self.assertEqual(store.events, ["a.json"])
        result = json.loads((self.repo / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["completedWrites"], ["a.json"])

    def test_planner_reads_each_object_once(self) -> None:
        self.enable_history("v1")
        self.commit("configure voice-line history")
        store = MemoryStore(self.published())
        with mock.patch.object(store, "get_json", wraps=store.get_json) as get_json:
            plan = ContentSyncPlanner(self.repo, store, cdn_base_url=CDN).build(base=self.base)

        self.assertEqual(plan.history["versions"], 1)
        keys = [call.args[0] for call in get_json.call_args_list]
        self.assertCountEqual(keys, set(keys))
        self.assertEqual(plan.object_reads, len(keys))

    def test_public_verification_retries_transient_read_errors(self) -> None:
        write = PlannedWrite(
            "deadlock/categories.json",
            {"schemaVersion": 1},
            '"etag"',
            "content",
            "test",
        )

        class FlakyPublicStore(PublicMemoryStore):
            calls = 0

            def get_json(self, key: str) -> StoredJson:
                self.calls += 1
                if self.calls == 1:
                    raise ContentSyncError(
                        f"Could not read {self.url(key)}: HTTP 403"
                    )
                return super().get_json(key)

        public = FlakyPublicStore({write.key: write.value})
        delays: list[float] = []
        verify_public_writes([write], public, attempts=3, sleep_fn=delays.append)

        self.assertEqual(public.calls, 2)
        self.assertEqual(delays, [1])


if __name__ == "__main__":
    unittest.main()
