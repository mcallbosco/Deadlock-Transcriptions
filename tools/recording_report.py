"""Render portable local review pages with original audio for listening."""

from html import escape
import json


def render(output, snapshot, name):
    audio = output / "audio"
    audio.mkdir(exist_ok=True)
    with (output / f"{name}.jsonl").open(encoding="utf-8") as rows, (
        output / f"{name}.html"
    ).open("w", encoding="utf-8") as page:
        page.write("""<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Recording review</title><style>
body{max-width:900px;margin:auto;padding:18px;font:16px/1.5 system-ui;color:#18272a;background:#f4f6f5}
article{background:white;padding:16px;margin:16px auto;border-radius:8px;overflow-wrap:anywhere}
audio{display:block;width:min(100%,420px)}small{display:block;color:#536360}
</style><h1>Recording review</h1><p>Proposals only. Original recordings and transcript sources are unchanged.</p>""")
        for number, row in enumerate(rows, 1):
            entry = json.loads(row)
            page.write(f"<article><b>#{number}</b>")
            if name == "transcripts":
                page.write(f'<p>{escape(entry["reason"])} ({escape(entry["confidence"])})</p>')
                if entry["selected"] is None:
                    page.write("<p>Needs a decision</p>")
            else:
                for channel in entry["channels"]:
                    page.write(f'<p>Correlation {channel["correlation"]:.3%} · '
                               f'Level difference {abs(channel["gainDb"]):.2f} dB</p>')
            for digest, references in entry["references"].items():
                path = audio / f"{digest}.mp3"
                path.write_bytes(snapshot.audio(digest))
                page.write(f'<hr><small>{digest}</small><audio controls preload="none" src="audio/{digest}.mp3"></audio>')
                for filename, versions in references.items():
                    page.write(f'<p>{escape(filename)}<small>{escape(", ".join(versions))}</small></p>')
                for i, candidate in enumerate(entry.get("candidates", [])):
                    if candidate["sha256"] != digest:
                        continue
                    label = "Suggested · " if entry["selected"] == i else ""
                    page.write(f'<p><b>{label}{escape(candidate["source"])}</b> {escape(candidate["text"])}'
                               f'<small>{escape(", ".join(candidate["versions"]))}</small></p>')
                if digest in entry.get("missing", []):
                    page.write("<p>Missing transcript</p>")
            page.write("</article>")
