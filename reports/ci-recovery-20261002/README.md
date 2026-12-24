# October 2 content-sync recovery

The last successful transcript cursor was `22cde42fad75cf5619822a3a84690bfde0a17f16`.
The October 2 import introduced 32 conflicting recording hashes across filename
aliases. `duplicate-hash-reconciliation.json` records all candidates and the chosen
state. All candidates are official transcripts; in every decision the most recently
edited file supplies the state. The correction updates 34 files. Newest punctuation and capitalization also
propagate to equivalent sibling recordings and their aliases (65 hashes); existing
groups remain together, with zero revision-group splits. No recording hashes are removed.

The owner confirmed that structural content regeneration is already complete.
The CDN release metadata confirms `cns-rat` was published at
`2026-10-02T21:20:35.062831Z` and `cns` reached content revision 21 at
`2026-10-02T21:41:01.094138+00:00`.
`regeneration-approvals.json` acknowledges only the exact current character mapping
and the two version-specific audio filename overrides. Planning checks canonical JSON
SHA-256 and the corresponding published release identity/revision before acknowledging
a generator input. Unknown paths and future configuration changes still block.

Both CI planning and deployment pass this acknowledgement file explicitly. It does
not update structural content; that is handled by Historical Content regeneration.
It lets the transcript updater catch up from the old cursor against the regenerated
catalogs, including rebuilding history/lineage metadata for the transcript editor.

The published `cns-rat` release is also added to the chronological official history
version list. Its omission prevented history/lineage regeneration even after resolving
the transcript conflicts and acknowledging the completed structural regeneration.

## December 23: filename overrides of `deadlock-27609124`

The December 22 upload used an `audio-filename-overrides.json` that was never
committed. It was recovered from the checkout that made the upload. One entry differs
from that file: `yamato_select_03-imported` is parsed as `yamato_select_03_alt_01`, as
in `ognb`, because the original value would give the recording the official subtitle of
a different line ("Speaks Japanese") when the version is processed again.

With this file and the Broker rule of VLViewer-DL-Organizer, the speaker and topic tree
and the conversations rebuilt from the published file names equal the published ones
(0 of 83,130 files differ, at content revision 7). The approval covers only this file.
