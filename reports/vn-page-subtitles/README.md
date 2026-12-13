# Deadlock visual novel subtitles

[pages.tsv](pages.tsv) records the English dialogue and sound cues printed on
557 pages in build 4147. Each row uses the image basename from the book
layout. The final column contains plain text, with line wraps collapsed,
straight quotation marks and apostrophes, and three dots for an ellipsis.
The text follows the artwork even when the actor says something different.
For example, the repeated "be be" on `geist_scene_3c_17_jpg.vtex` appears
in the original. Chapter cards, choice buttons and background signs are
outside this index.

The source images were read with OCR and checked visually. The page order
and sound events come from `panorama/layout/books/book_test.xml` and
`book_inferno_1.xml`. Each event was resolved through
`soundevents/vo/generated_vo_misc.vsndevts`. The SHA-256 column identifies
the decoded build 4147 MP3, not the compiled game resource.

- 517 Oathkeeper pages have both a caption and a linked recording.
  Chapters 5g and 5i share the same opening recording and caption, leaving
  516 distinct page-linked transcripts. Scenes 3c page 21 and 4d page 23
  each have two speakers on one recording. Both boxes appear in speech order.
- Six Oathkeeper pages and 34 Infernus pages have captions without linked
  audio. Their three audio fields are empty. They have no transcript edits.
- The six sound effects and the uncaptioned `vn_geist_scene05g_10` were
  left alone, as were the separate Male Patron takes.

## Matching additional recordings

The import also covers three edits of the same performances. For each one,
the overlapping audio was aligned at 8 kHz mono and checked against the
corresponding page clips. Correlation exceeded 0.98 for each segment.

| Recording stem | Source for the subtitle |
| --- | --- |
| `vn_geist_scene02b_23` | Pages 2b 28–30 in order, matching 23a, 23b and 23c |
| `vn_geist_scene03c_17b` | The second speaker on page 3c 21 |
| `vn_geist_scene03c_19` | Pages 3c 24–26 in order, matching 19a, 19b and 19c |

Across the 519 files, 498 additional audio hashes matched the archived
recordings at the same decoded length and zero offset with normalized
waveform correlation of at least 0.9999 at 8 kHz mono. They share the
official subtitle. The other 42 hashes in 21 files retain their previous
text, source and model where present. No recording hashes or content tags
were added or removed.
