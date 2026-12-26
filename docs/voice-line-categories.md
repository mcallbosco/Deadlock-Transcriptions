# Voice line categories

[voice-line-categories.json](../config/deadlock/voice-line-categories.json) defines the
standalone voice line tree. Organizer reads it when generating new exports.
Edits to this file or [conversation-tags.json](../config/deadlock/conversation-tags.json)
also run against published versions through content sync. Homepage character groups
and recording tags remain independent.

## Publishing changes

Review the pull request’s content sync summary for affected versions and counts.
An unmatched source blocks publication. After merge to main, the deployment checks
the live catalogs again, including custom versions. It updates changed catalogs,
release records and inventories, reconciles history and search, then writes the
game manifest last. No audio upload or manual version regeneration is needed.

Sync uses each recording’s original `comparisonCategoryPath` plus its filename
and version ID, so a second rename or removing an override works even after the
first edit went live. Legacy placements without that field use their current path
as the original. Unchanged catalogs keep their previous rules snapshot and revision.
A full baseline reconciliation also checks these rules.

## Editing

- Keep folder and category IDs stable when editing labels or moving branches.
  The dots in IDs are descriptive. Only the parent field determines nesting.
- A top-level folder has a null parent. Every category needs a folder parent.
  Use title case for display labels, retaining acronyms, scene codes and ability
  numbers. Keep ability names out of category labels.
- Each category lists its source paths from the original catalog, excluding
  speaker and target. Separate segments with ` > `. Retain previous paths in
  sources after a rename if older exports must continue to resolve.
- To split a single recording out of a group, map its full relative filename to
  a category ID in filenameOverrides. The match ignores case and slash direction.
  A versionOverrides entry maps a release ID to a source-path-to-category-ID
  object. The exception for deadlock-4147 keeps the ambiguous Kali label separate.

For example, the original `Use Power > Use power4` resolves to
`abilities.use.use-ability-4`. Its displayed path is
`Abilities > Use > Use Ability 4`. A character name or a translated ability
name can be displayed separately without adding a category.

## Previewing one version

From the repository root, run the following against a local standalone catalog.

```sh
python -m tools.voice_line_categories deadlock-4147 path/to/voicelines.json > preview.json
```

The JSON report includes the number of placements, changed paths and unmatched
placements, plus an example filename for each source-to-destination pair.
Exit status 1 means at least one path needs review. No source files are changed.

## Shared classifier

Use `Classifier.load(path)` and pass the parsed category path as a tuple to
`classify(path, filename=..., version=...)`. A parsed ping needs the Pings prefix.
The parser remains responsible for resolving speaker, target and raw filename
structure. The classifier checks full filename overrides, version exceptions,
then known paths including current destinations. Finally it tries a unique
leaf within the voice or ping scope. Matching ignores case, underscores and
repeated whitespace. Only recognized import markers and specific selection
or numbered power take patterns are stripped. Unknown or ambiguous matches
return None.

`regroup(classifier, catalog, version)` builds a new tree in memory from existing
placements and raises on unmatched paths. It shares line objects with the source
and preserves speaker and target keys. It never repairs inferred targets or
rewrites audio, transcripts or IDs. Use the preview to inspect changes first.

## Display order

Edit [voice-line-order.json](../config/deadlock/voice-line-order.json) to order
categories across all versions and mods. Use `root` for the top level and a full
folder ID for any deeper level. Each list accepts direct children by full ID or
by the suffix after the parent ID and dot. For example, you could add these
entries alongside `root` in the future.

```json
{
  "abilities": ["use", "upgrades"],
  "abilities.use": ["use-ability-4", "use-ability-1"]
}
```

Listed children appear first. Remaining roots follow folder declaration order.
Unlisted subcategories retain their existing order in each view. Remove a
folder entry to restore its default. Unknown, repeated or ambiguous children
block publication. Order edits alone update only the shared manifest.
`voiceLineCategoryOrder` holds root labels and the optional
`voiceLineSubcategoryOrders` holds full parent label paths and child labels.
