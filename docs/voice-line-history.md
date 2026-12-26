# Voice-line history publication

Deadlock-Transcriptions CI is the sole owner of VLViewer's derived official
voice-line history. Historical Content continues to publish version catalogs
and audio, but it must not write objects below `deadlock/history/voicelines/`.

## Inputs and identity

The generator joins three authoritative inputs:

- official `voicelines.json` catalogs read directly from R2;
- official `conversations.json` catalogs read directly from R2; and
- transcript states from the checked-out Git commit, resolved by audio SHA-256.

`config/deadlock/voice-line-history.json` declares the immutable official
chronology from oldest to newest. Hidden official versions participate. Entries
whose root-manifest `kind` is `custom` never participate.

`config/deadlock/voice-line-history-correlations.json` contains reviewed groups
of normalized filenames that belong to the same permanent lineage even when
their audio SHA-256 values never match. Each group is an array of two or more
filenames. Groups are unordered and transitive; no ID, direction, reason, or
explicit canonical filename is required. Every configured filename must exist
in at least one official catalog. A filename may appear in only one manual
group.

History lookup identity remains the normalized full filename: trimmed,
slash-normalized, and case-folded. History itself uses permanent, transitive
recording lineages. If two filenames contain the same audio SHA-256 in any
official version, they are aliases in one lineage forever. If A shares a hash
with B and B later shares another hash with C, all three filenames belong to the
same lineage. Reviewed correlation groups add equivalent lineage edges for
renames accompanied by changed recordings. The complete lineage is published
below every alias lookup key.

Each lineage has a deterministic `lineageId`, an earliest-observed
`canonicalFilename`, and a sorted `aliases` array. The canonical filename is a
technical identity; clients should display the alias active in the selected
version, or the newest active alias by default. `voiceline_id` values remain
display/share metadata because they are not unique in published catalogs.

Schema-v2 history is expressed as consecutive version periods. A period lists
one or more recording variants, and every variant lists the filenames that use
it. A filename change therefore remains visible even when the audio SHA does
not change. If aliases that once shared a recording later diverge, the lineage
remains intact and the period contains parallel variants. Absence from an
official version breaks a period.

Manually connected filenames may coexist in one official version. Different
audio hashes remain separate variants within that version; manual correlation
does not discard or choose between recordings.

`hasTranscriptDifferences` compares exact transcription text across the whole
lineage. Filename-only renames, audio changes with identical text, and changes
only to `officialtranscription` do not qualify. A separate schema-v1 filename
index using criterion `transcription-text-differences` can therefore retain its
existing shape: qualifying lineage results are expanded to every alias before
the filename list is deduplicated and sorted.

Correlated filenames can expose punctuation-only transcript differences that
were previously hidden in separate lineages. Audit them against the cached
official history catalogs with:

```powershell
python tools/reconcile_correlated_punctuation.py `
  --output-json migration-reports/correlated-punctuation-review.json
```

The audit uses the schema-v3 transcript match key and resolves a unique
authoritative rendering with `official`, then `manual`, then `generated`
priority. Generated-only clusters and same-authority ties remain unresolved
until a reviewed decision file is supplied. Decisions may alter only
punctuation, whitespace, or casing; accepted review decisions become `manual`.
The apply mode rewrites only recording hashes present in the official history
catalogs and preserves unrelated hashes in split revision groups:

```powershell
python tools/reconcile_correlated_punctuation.py `
  --decisions migration-reports/correlated-punctuation-decisions.json `
  --output-json migration-reports/correlated-punctuation-reconciliation.json `
  --apply --approve-reconciliation
```

## Published contract

The mutable capability document is:

```text
deadlock/history/voicelines/manifest.json
```

It records the transcript commit, an ordered catalog fingerprint, exact
per-version voice-line and conversation JSON hashes, and a map from two-digit
buckets to immutable shard objects:

```text
deadlock/history/voicelines/shards/<sha256>.json
```

The bucket is the first byte of SHA-256 over the normalized filename. Shard
objects use one-year immutable caching. The manifest uses revalidation and is
published after all new shard objects. Unchanged shard hashes and URLs are
reused across complete logical regenerations.

The schema-v2 manifest declares `identity` as
`transitive-audio-sha256-lineage` and `lookupIdentity` as
`normalized-filename`. `historyLines` continues to count filename lookup
entries. `lineageCount` counts unique published lineages and
`branchedLineageCount` counts lineages with parallel variants in at least one
version. `transcriptDifferenceLines` is the required `lineCount` of the
alias-expanded schema-v1 `transcription-text-differences` filename index; its
compiler should fail rather than publish an index with a different count.
The backward-compatible `lineageSources` field identifies whether reviewed
manual correlations participated. `manualCorrelationGroups` records the group
count, and `manualCorrelationSha256` fingerprints the complete canonical config
so a config-only change produces an auditable history-manifest revision.

The manifest continues to reference the two schema-v1, content-addressed
filename indexes used for cheap frontend eligibility checks:

```text
deadlock/history/voicelines/presence/<sha256>.json
deadlock/history/voicelines/transcript-differences/<sha256>.json
```

The `presence` index contains every alias of a lineage with more than one
rendered period, except when a reviewed recording equivalence reduces otherwise
different MP3 sets to the same playback set across all periods. The `transcriptDifferences` index contains every alias of a
lineage with more than one exact transcription string. Both retain
`identity: normalized-filename`, sorted unique `filenames`, and a `lineCount`
equal to the array length. Rename-only lineages can enter `presence` but do not
enter `transcriptDifferences`, so a frontend that gates its history button on
transcript differences retains its current behavior.

Both indexes are published as immutable objects before the mutable history
manifest. Empty indexes are still published so consumers always receive the
same schema-v1 contract.

The same manifest also advertises `transcriptLineages`, a compact pre-filter
for lineage-scoped transcript editing. Its immutable shards are published at:

```text
deadlock/history/voicelines/lineages/<sha256>.json
```

Every normalized filename maps to `lineageId`, `membershipSha256`,
`canonicalFilename`, and the complete sorted `aliases` array. Unlike rendered
history, this catalog includes components seen in only one official version;
the editor must be able to discover all current related transcript documents
even when there is no visible timeline event. `membershipSha256` is SHA-256 of
the canonical pretty-printed aliases array and changes whenever the editing
scope changes.

The public transcript Worker resolves one filename through this lookup, then
loads every transcript JSON document at the manifest's immutable
`sourceTranscriptCommit`. The lookup remains a pre-filter rather than a second
transcript store: transcript text and revision ownership continue to come from
Git. Consumers must reject partial lineages and verify the advertised shard
hash before presenting or accepting a multi-file edit.

The game manifest advertises the optional capability through:

```json
{
  "voiceLineHistoryManifestUrl":
    "https://cdn.vlviewer.com/deadlock/history/voicelines/manifest.json"
}
```

## Transcript correction deployment

Every qualifying push to protected `main` performs a complete deterministic
history calculation from the in-memory desired version catalogs. Only new
content-addressed shards are written. The history manifest changes only when
the represented catalogs, transcript-derived shard content, or provenance
changes.

History uses the existing conditional R2 writer. A failed run can be retried:
an immutable create that receives a precondition failure succeeds only after
the existing object is read back and proven byte-equivalent as JSON.

## New official game version

1. Add the new version ID to `officialVersions` in chronological order and
   merge the transcript/config commit.
2. Let normal transcript content sync advance its private Git cursor.
3. Publish the new official version as hidden through Historical Content.
4. Do not run the desktop publisher concurrently with content-sync CI.
5. Run **Deploy content sync** with `history-dry-run` and review the plan.
6. Run it again with `history-reconcile`.
7. Verify that the history manifest contains the hidden version's exact
   `voiceLineSha256` and `conversationSha256`.
8. Unhide or promote the version.
9. Compare the uploads with Git as described in
   [Uploads from the desktop publisher](content-sync-operations.md#uploads-from-the-desktop-publisher).

The history-only mode requires the private transcript cursor to equal the
checked-out target commit. It does not advance or bypass pending transcript
deployments. Its catalog fingerprint is independent of that Git cursor, so it
detects a newly published hidden version at the same transcript commit.

Historical Content must preserve the root capability URL when rewriting the
game manifest. Its root-manifest update and transcript CI should ultimately
share conditional-write/deployment-lock semantics; until then, the operational
rule prohibiting concurrent publication is required.

## Offline recording review

Run from the repository root against a local snapshot containing the
`deadlock/` tree or the packed `blob` and tab-separated `offsets` files
(byte offset, size, bucket key). Use a checkout with the matching official
version list and current transcript revisions.

```sh
python -m pip install -r requirements-recording-review.txt
python -m tools.recording_review /path/to/snapshot --waveforms --html
```

The command reads only the configured official versions, including conversation
lines. It never publishes or edits source files. Outputs live under
`.cache/recording-review/`. Keep the optional HTML files beside their local
`audio/` folder. These files include original recordings for listening.

- `recording-equivalence.json` proposes exact groups only. Each MP3 is checked
  against its content key. A local SQLite cache keys decoded fingerprints by
  decoder version and MP3 SHA-256. Fingerprints include sample rate, channel
  count and unmodified interleaved little-endian signed 16-bit samples.
  Registered silence and very quiet placeholders are excluded.
- `transcripts.jsonl` retains original sources, scoped corrections, paths, tags,
  and affected versions. A selected index points to an existing candidate.
  Official text outranks manual text, which outranks generated text. Intentional
  blanks remain protected. Review every suggestion before preparing a separate
  transcript contribution. Preserve source status and use the official correction
  workflow for Valve text.
- `--waveforms` adds `waveforms.jsonl`. The search uses filename families and
  normalized transcripts within a character directory, skipping buckets over 64
  hashes. It can miss unrelated renames. Each channel must pass aligned 48 kHz
  correlation of at least 0.995, a level gap of at most 1 dB and guards for
  duration, activity, offset and residual energy. These candidates never feed
  transcript selection or become automatic equivalences.

For contextual review, append `--agent /path/to/trusted-review-command` last.
The command and its arguments run once per substantive text disagreement.
It receives a JSON request on stdin with eligible indices, transcript candidates,
version references, vocabulary, character names and internal aliases. It must
write a single JSON object on stdout, for example
`{"selected":null,"confidence":"low","reason":"Listen to the historical name"}`.
The selected value must be null or an eligible zero-based index. Confidence is
low, medium or high. Failures and invalid answers require manual review.
Only run a trusted read-only command. No external reviewer runs by default.

### Playback identity

The sync planner optionally consumes a reviewed
`config/deadlock/recording-equivalence.json` with `schemaVersion` 1 and
`groups` containing disjoint arrays of at least two lowercase MP3 SHA-256s.
Reconcile new proposals with prior approvals before submitting the config.
An approved waveform pair can be grouped explicitly after listening. Never
infer approval of a third recording through a chain of near matches.

A group uses its smallest hash as a stable playback identifier for the
given membership. History variants retain the original `audioKey`, text,
source and version ranges alongside the optional `recordingId`. Playback
grouping stays within existing lineages. New filename links still require the
usual filename correlation review. Without the config, history output is
unchanged. The review command is separate from CI and requires no R2 credentials.
