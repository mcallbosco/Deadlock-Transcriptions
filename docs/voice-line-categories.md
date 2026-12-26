# Voice line categories

[voice-line-categories.json](../config/deadlock/voice-line-categories.json) defines the
standalone voice line tree. Content sync validates it without publishing changes.
The homepage character groups, individual recording tags and conversation tags
are independent. Existing exports still use the legacy grouping rules until the
Organizer integration is enabled.

## Editing

- Keep folder and category IDs stable when editing labels or moving branches.
  The dots in IDs are descriptive. Only the parent field determines nesting.
  Entries are ordered as written in the configuration.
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
