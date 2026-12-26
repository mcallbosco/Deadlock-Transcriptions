# Deadlock Transcripts

Transcripts and content configuration used to generate VLViewer data.

Audio transcripts are stored below `transcripts/` at paths that mirror the audio files.
Each schema-v3 revision shares one subtitle across an array of audio SHA-256 values.
Grouping ignores case, Unicode punctuation, and whitespace; stored text is selected by
source authority (`official`, then `manual`, then `generated`).

Edit a revision's `text`, set `source` to `manual`, remove `model`, preview locally,
then commit. Split a hash into a separate revision when one recording needs different text.

## Voice line categories

[Edit the standalone category tree and preview changes](docs/voice-line-categories.md).
Pull requests preview the affected catalogs. After merge to main, content sync
updates changed versions, including mods, without rebuilding audio.

## Conversation tags

Edit [conversation-tags.json](config/deadlock/conversation-tags.json) to manage badges for whole conversations.
Define each stable tag ID and its display label in `tags`. Under `assignments`, map the exact
`conversation_id` to a list of tag IDs. Copy spaces, punctuation and capitalization exactly.

```json
{
  "schemaVersion": 1,
  "game": "deadlock",
  "tags": {
    "oathkeeper-vn": "Oathkeeper VN",
    "flashback": "Flashback"
  },
  "groups": {"oathkeeper-vn": "setting", "flashback": "content"},
  "assignments": {
    "abrams_dynamo_convo01_oathkeeper": ["oathkeeper-vn", "flashback"]
  }
}
```

Use `groups` to choose the website filter for each tag. The default is `setting`.
Use `content` for content types. The second tag above illustrates multiple assignments. Rename a label in one place by keeping
its ID. To clear a conversation, remove its assignment. The same ID matches across releases
and mods. New IDs require explicit entries even when the topic or filename mentions a VN.

Preview one or more downloaded catalogs from the repository root with
`python -m tools.conversation_tags current/conversations.json older/conversations.json`.
The output includes matched conversations and any assigned IDs absent from all supplied
catalogs. A missing ID may belong to another version. After merge, content sync applies
the assignments across all published releases and mods. Removing an assignment clears
its managed tags. Recording-level `contentTags` remain independent.

## Cross-file phonetic lineage review

To find cross-file transcript variants inside the permanent voice-line lineages, run:

```powershell
python tools/audit_phonetic_lineage_merges.py
```

The audit follows both shared-audio-hash edges and reviewed manual filename
correlations. It writes separate strong and lower-confidence JSON/Markdown tables
below `migration-reports/phonetic-lineage-merges/`. Strong candidates are limited to
normalized spoken equivalents or near-identical wording. The lower-confidence table
retains recognizable speech-to-text mishearings and wording variants for review.

Strong same-authority pairs require an explicit decision; generated-only decisions
remain `generated` with their transcription model. Different-authority pairs use `official`, then `manual`, then
`generated`. Validate the reviewed batch first, then apply it with:

```powershell
python tools/apply_phonetic_lineage_merges.py
python tools/apply_phonetic_lineage_merges.py `
  --apply --approve-reviewed-phonetic-merges
```

The application preserves every represented recording hash, propagates the selected
state to every filename containing a targeted hash, and leaves lower-confidence
candidates unchanged.

## Acknowledging completed structural regeneration

The transcript updater blocks changes to generator inputs until Historical Content
has regenerated and published the affected content. After that operation, pass
`--regeneration-approvals <report.json>` to `tools.content_sync_cli plan` or `deploy`.
Each approval names an exact generator configuration path, its canonical JSON SHA-256,
and published release evidence (`version`, `publishedAt`, and minimum `contentRevision`).
Changed configurations and missing or older releases remain blocked. Record the operator's
confirmation and evidence alongside the approval; release metadata confirms publication,
while the operator confirms which configuration was used for regeneration.

The October 2 recovery is documented in `reports/ci-recovery-20261002/README.md`.

Content tag authoring, CDN payloads, and rollout requirements are documented in
[Content tags](docs/content-tags.md).
