# Transcript content tags

Transcript revisions may include `tags`, a set of category IDs from
`config/deadlock/content-tags.json`. Schema version remains 3. Missing tags and
`[]` both mean untagged. The initial vocabulary is `wrong-names`, `nicknames`,
and `insults`; definitions can be extended without changing publisher code.

`spoken-ixian` (Spoken Ixian) identifies recordings that contain speech in the
Ixian language, including phrases within otherwise English dialogue. References
to Ixia or Ixians, English translations, and dialogue in other languages do not
qualify on their own. Supported historical and unused recordings remain eligible.

The `spoken-french`, `spoken-spanish`, `spoken-japanese`, and `spoken-latin` tags
identify recordings containing speech in the named language. Mixed-language
lines may receive multiple tags. Use the recording's official language marker,
spoken wording, or a transcript tied to that exact recording. A translated
subtitle, a proper name, or a reference to a language alone does not establish
spoken language. Ambiguous speech-to-text guesses require review. For Latin,
English prayers and phrases used as ordinary English (such as “alma mater”) do
not qualify on their own.

`swears` (Swears) identifies spoken profanity, including mild swearing such as
“ass”, alongside stronger profanity and
compound forms such as “bullshit” and “jackass”. “Damn” and its variants
(including “goddamn”, “damned”, and “damnation”) do not qualify on their own;
“hell”, “helluva”, “bloody”, and “piss” (including “pissed”, “pisses”, and
“pissing”) also do not qualify on their own. A line containing another
qualifying swear still receives the tag. Literal blood descriptions,
place names such as Hell’s Kitchen, and unrelated words such as “Dickens” or
“cocktail” do not qualify. Tags can overlap with `insults`; a swear need not be
directed at someone. Historical and unused recordings remain eligible.
Assignments follow transcript evidence; obvious or uncertain generated
mishearings (for example, “Shiv” transcribed as “shit” in a spotting ping)
require audio review before tagging. This is editorial metadata, not an
automatic profanity detector or a guarantee that untagged audio is swear-free.
Use the existing group helper for future additions and corrections.

```json
{"sha256":["<recording hash>"],"text":"Example dialogue.","source":"official","tags":["nicknames"]}
```

Tags are editorial metadata independent of text authority. Every hash in a
revision inherits its tags. Corrections preserve tags, splits copy them, and
merges with different sets fail until a maintainer resolves the assignments.
Duplicate hashes and logical groups across filename aliases must agree. Logical
groups use existing filename lineages and exact trimmed text, including the
special non-speech group; unrelated matching text and blank effort recordings
do not gain assignments.

Maintenance reconciliation and phonetic-review tools check the resulting groups
across aliases before writing files. Equivalent tag orderings and missing versus
empty arrays compare as the same assignment; official linking preserves the
existing official metadata representation when it combines those groups.

Use the maintainer helper to update all entries in a group. It follows both
logical aliases and duplicate-hash memberships, validates the resulting
repository assignments, and prints the complete before/after changes. It does
not write unless `--apply` is present:

```sh
python -m tools.set_content_tags --repo . --filename hero/example.mp3 \
  --sha256 <recording-hash> --tags nicknames insults
# Repeat with --apply after reviewing the dry run. Use --tags with no values to clear.
```

Public correction operations cannot author tags. A tag assignment can be made
on official text without changing its source or making that text editable.
The research import and website filter controls ship separately.

## CDN contract

An optional `pageIntro` is displayed below the heading on the dedicated tag
page. Use `description` for the shared description shown in tag browsing
controls. Tags can supply either field independently. An optional `pageTitle` supplies the
HTML title and visible heading for the tag page. The short `label` remains
the name shown in tag browsing controls.

The optional `contentTagsCatalogUrl` in `deadlock/manifest.json` identifies an
immutable catalogue at `deadlock/tags/content/catalog/<sha256>.json`:

```json
{
  "schemaVersion": 1,
  "game": "deadlock",
  "identity": "audio-sha256",
  "tags": [{
    "id": "nicknames",
    "label": "Nicknames",
    "description": "Intentional alternative names, short forms, or distinctive aliases.",
    "membership": {
      "url": "https://cdn.vlviewer.com/deadlock/tags/content/memberships/<sha256>.json",
      "bytes": 123,
      "sha256": "<payload digest>",
      "recordingCount": 1
    }
  }]
}
```

Each membership payload has `schemaVersion`, `game`, `identity: "audio-sha256"`,
`tagId`, and `hashes`, a sorted unique array of lowercase audio SHA-256 values.
Paths and descriptor digests hash the exact compact UTF-8 JSON bytes. Catalogue
entries are sorted by ID. Counts describe the entire transcript repository,
including historical and conversation-only recordings, and are not page counts.
Publication provenance belongs to the sync report, not these immutable payloads.

Every generated conversation and its lines/variations receive a sorted
`contentTags` array. Untagged objects explicitly receive `[]`. The conversation
array is the union of its constituent lines; existing `tags.setting` and
`tags.content` stay intact. Recordings resolve by `audioKey`, never by matching
text or filenames. Older exports without the fields remain readable by existing
clients. Inline fields describe the loaded conversation export; consumers must
not replace them with memberships from another publication generation.

Historical search compression retains separate version states when the same
searchable text/destination has different tag memberships, without changing the
search wire format or embedding a full tag index in it.

## Publication and recovery

The existing serialized content-sync workflow validates definitions, assignments,
and alias consistency; builds memberships and catalogue; updates every affected
conversation export, inventory, and content revision; and advances discovery.
Tag-only changes and removals participate in change detection. Running against
unchanged output does not upload identical immutable objects again.

Memberships are uploaded and publicly verified before a new catalogue is
uploaded. Every catalogue dependency, including objects reused after an
interrupted upload, is publicly verified before the game manifest is written.
Conditional ETag writes and the existing final CDN verification remain in place;
the successful-deployment cursor advances only after verification. Immutable
objects with unexpected bytes block deployment. Old artifacts are retained.
Existing mutable conversation URLs retain the publisher's normal cache
purge/revalidation behavior; these objects are not an atomic multi-object snapshot.

The first deployment with the definitions file publishes empty memberships and
adds explicit empty arrays to existing conversations. No research assignments
are bundled with the compatibility release. Deploy tag-compatible correction
Worker, Manager, website draft logic, and Historical Content importer before
introducing tagged transcript data. After importing/publishing a new version,
run the serialized content sync/history reconciliation to update discovery and
membership projections. Keep using the existing publication coordination; do
not run independent publishers concurrently.

Remove a definition only after removing its source assignments. Retain an empty
definitions file if removing the entire vocabulary after publication. To recover
a partial run, recalculate its plan from the unchanged successful cursor and
retry; inventory checks reconcile already-uploaded conversation bytes.

## Adding Swears: deployment checks

Merge the transcript PR into this repository's `main`. Changes to both
`transcripts/**` and `config/deadlock/**` trigger **Deploy content sync** in
`.github/workflows/content-sync-deploy.yml`, using `incremental-deploy`.
No manual importer run, database migration, Worker deploy, or website rebuild
is required for this vocabulary/assignment-only change with the currently
tag-compatible services and website. The website's filter and recording-tag
panel read definitions from the runtime catalogue, including unfamiliar IDs.

After merging:

1. Confirm **Deploy content sync** finishes successfully (approve the
   `production-cdn` environment if GitHub requests an approval).
2. Follow `contentTagsCatalogUrl` from the live Deadlock manifest and confirm
   the catalogue contains `swears` / `Swears` with a nonzero membership count.
3. Reload the website, open **Filter by Tags**, and select **Swears**. Check a
   matching recording's tag panel and verify existing tags still appear.
   Open pages may retain the previous manifest until reloaded.

If publication fails, inspect its Actions summary and retry the serialized
workflow from `main` using `incremental-deploy`; retain the successful cursor
and avoid concurrent independent publishers or an unnecessary baseline reset.
A successful merge alone is not proof that the CDN publication succeeded.

## Shelly and Fairfax reference tags

`ms-shelly` (Miss Shelly) covers Shelly Fisher, including references to Bebop's
mother, creator, and sick charge. `maximilian-fairfax` (Maximilian Fairfax)
covers Pocket's father and contextual personal references to the Fairfax leader.
`fairfax-industries` (Fairfax Industries) separately covers the company, its
explicitly identified subsidiaries, employment, operations, and branded products.
Lines that refer to both the person and company can carry both tags.

Historical and unused recordings are eligible. Resolve indirect references from
speaker and neighboring dialogue; do not tag unrelated filler or infer either
Fairfax tag from a historical combat callout addressing Pocket as “Fairfax”.
See the [reviewed assignments and boundaries](../reports/person-reference-tags/README.md).
These definitions and assignments use the existing serialized content-sync rollout;
verify the catalogue and memberships after merge before treating them as live.

## Bear Pit, Cadenza, ETS, and Mendoza

`bear-pit` (Bear Pit) covers the venue and Bebop/Lash's established pit-fighting
careers. `cadenza` (Cadenza) covers the island/state and its political, industrial,
and location references. `eldritch-tactical-solutions` (Eldritch Tactical
Solutions) covers the Fairfax subsidiary, including the abbreviation ETS.
`mendoza` (Mendoza) covers the criminal boss and his explicitly identified
syndicate, including clear contextual references to their activities.

Resolve unnamed references using speaker and adjacent dialogue. Do not infer
Mendoza from every Ivy/Spanish Harlem reference, ETS from every Fairfax product,
or Bear Pit from generic combat. Historical revisions remain independently
assignable; uncertain generated-only claims require further review.
See the [reviewed evidence and boundaries](../reports/bear-pit-cadenza-ets-mendoza-tags/README.md).

## Arroyo family, Spanish Harlem, and Lost Whisper

`arroyo-family` (The Arroyo family) covers Ivy's household and individual family
members, including Carlos, Maria, and Sophia. `spanish-harlem` (Spanish Harlem)
covers the neighborhood, its community, and Ivy's associated title.
`lost-whisper` (Lost Whisper) covers the prison and clear references to its
incarceration, escape, execution, and personnel history.

Resolve unnamed references from speaker and adjacent dialogue. Generic family,
New York, prison, and combat escape references do not qualify merely by
association. Historical revisions remain independently assignable. See the
[reviewed evidence and boundaries](../reports/arroyo-harlem-lost-whisper-tags/README.md).

## Hank, The 7th Moon, The Troubadour, and The Baroness

`hank` (Hank) covers Infernus's friend and clear references to his business or
circumstances. `seventh-moon` (The 7th Moon) covers the organization, including
written-number variants and contextual descriptions of its operations.
`troubadour` (The Troubadour) covers the killer and clearly related pursuit or
identity dialogue. `baroness` (The Baroness) covers the hotel, guests, services,
and contextual hospitality dialogue.

Resolve unnamed references through speaker and adjacent dialogue. Generic
bartending, Yamato references, murder, hotel mentions, and conversation filenames
alone do not establish these subjects. Historical revisions remain independently
assignable, and identity speculation remains speculation. See the
[reviewed evidence and boundaries](../reports/hank-moon-troubadour-baroness-tags/README.md).

## Christmas

`christmas` includes Christmas dialogue across game versions, including
Dynamo’s retired holiday recordings, costume unlocks, greetings, songs,
gift exchanges, and references to Christmas stories or traditions in
otherwise unrelated conversations. Review seasonal headlines and shop
banter in context. A December release date, a mention of cold weather or
a misspelling of Holliday’s name is insufficient.
See the [Christmas review](../reports/christmas-tags/README.md).

## Unique Pings

`unique-pings` (Unique Pings) covers bespoke character dialogue in in-game ping
recordings: jokes, relationships, lore, and expressive calls beyond shared
communication templates. Compare wording across characters and ping events;
rarity or a different hero/ability name alone is insufficient. All pre-game and
post-game pings and ability callouts (use, readiness, cooldown, ultimate status,
and targeted ability requests) are excluded, even when they contain bespoke jokes
or lore. Enemy sightings remain eligible when they mention an enemy's abilities. Prototype-name
substitutions, ordinary role descriptions, routine readiness/location calls,
and transcription errors do not qualify by themselves.

Historical recordings remain eligible. Apply shared-hash and logical-text-group
consistency as with other tags. See the
[comparison evidence and boundaries](../reports/unique-ping-tags/README.md).

## Baxter Society, OSIC, Macomb, Djinn, and The Sideshow

These subjects include explicit names and contextual references whose referents
are established by the dialogue. `baxter-society` includes membership, recruitment,
retirement, and the Society's work. `osic` includes its expanded name, Curator and
Sandman divisions, and clearly identified agency operations. Ordinary uses of
“society” or unrelated government organizations do not qualify.

`macomb` covers Holliday's hometown, the massacre there, and clear references to
her home. `djinn` includes Nashala, her vessel and ambassadorship, the Djinn as a
people, and their effort to secure a homeland. It does not tag all Mirage lines.
`circus` (The Sideshow) covers Celeste's sideshow, its found family, and Lenny,
including his troubles outside the venue. No proper troupe name was established;
unrelated Coney Island attractions, the Bleak Carnival, and figurative uses of
“circus” are excluded. Generic conversation acknowledgements are not tagged merely
for adjacency. Historical revisions remain eligible. See
`reports/lore-organizations-places-circus-tags/` for reviewed assignments.

## Prototype Names

`prototype-names` identifies spoken development or superseded character names,
including historical patron names. A legacy filename alone does not qualify.
Assignments use both transcript text and the identified character; ordinary uses
of words such as “forge,” “ghost,” and “patience” are excluded. Fairfax company,
family, and Maximilian references are distinct from old Pocket callouts.

Historical stock calls using development identifiers such as Fencer, Bookworm,
Artist, or Chessmaster qualify when they identify the corresponding hero. General
occupational descriptions and modern nicknames are not automatically old names.
Spelling-only aliases, intentional wrong-name jokes, and unchanged names of
unreleased characters do not qualify. Ambiguous cases remain unassigned pending
better evidence. See `reports/prototype-name-tags/` for the mapping and inventory.

## Laughter

`laughter` (Laughter) identifies performed laughter, including chuckles, giggles,
cackles, mocking laughter, and laughter mixed with speech. Explicit performance
cues such as `<laughs>` and transcribed laughter such as “Ha ha!” qualify.
Merely mentioning laughter (“Who's laughing now?”), a single ambiguous “Ha!”,
and apparent generated mishearings do not qualify on their own.

Historical and unused recordings remain eligible. Initial assignments use
transcript evidence, not a new audio review; untagged recordings may still contain
laughter omitted from their captions. Existing shared-recording and logical-group
rules apply. See the [assignment evidence and exclusions](../reports/laughter-tags/README.md).
The existing content-sync workflow publishes this definition and its memberships
on merge; no schema migration or frontend change is required.

## Neon Prime Lore

`neon-prime-lore` covers Fracture, its election battle, factions, locations
and character histories. A line can qualify through its wording and the
surrounding character exchange. For example, Chrono's victory quip about
stealing an election makes sense in Fracture, where combat decides the mayor.

Use `prototype-names` for spoken former names. A line can carry both tags.
Routine pings, mechanics, an early filename, and a character or organization
that also appears in Deadlock are insufficient on their own.
See the [review notes and assignments](../reports/neon-prime-lore-tags/README.md).
