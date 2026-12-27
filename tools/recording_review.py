"""Offline Deadlock review. Read official catalogs and audio, write local proposals only."""

import argparse
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import re
import sqlite3
import sys

from .recording_equivalence import CONFIG_NAME, recording_ids
from .transcript_schema import transcript_match_key
from .voiceline_history import _walk_records, audio_key_sha256, normalize_filename

CACHE_VERSION = "pcm-s16-v1"


class Snapshot:
    """Read an extracted bucket or the offset-indexed local audit copy."""

    def __init__(self, root):
        self.root = root
        self.index = {}
        if (root / "offsets").exists():
            with (root / "offsets").open() as rows:
                for row in rows:
                    start, size, name = row.rstrip("\n").split("\t", 2)
                    self.index[name] = int(start), int(size)

    def read(self, key):
        if not self.index:
            return (self.root / key).read_bytes()
        start, size = self.index[key]
        with (self.root / "blob").open("rb") as archive:
            archive.seek(start)
            return archive.read(size)

    def audio(self, digest):
        data = self.read(f"deadlock/audio/sha256/{digest[:2]}/{digest}.mp3")
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Incorrect MP3 content for {digest}")
        return data


def catalog(snapshot, versions):
    references = defaultdict(lambda: defaultdict(list))
    for version in versions:
        if not re.fullmatch(r"[a-z0-9_-]+", version):
            raise ValueError(f"Invalid version ID: {version}")
        for kind in ("voicelines", "conversations"):
            data = json.loads(snapshot.read(f"deadlock/versions/{version}/{kind}.json"))
            for record in _walk_records(data):
                digest = audio_key_sha256(record["audioKey"])
                name = normalize_filename(record["filename"])
                entries = references[digest][name]
                if not entries or entries[-1] != version:
                    entries.append(version)
    return references


def fingerprint(data):
    import miniaudio
    import numpy as np

    audio = miniaudio.mp3_read_s16(data)
    samples = np.asarray(audio.samples, dtype="<i2")
    if not samples.size or not np.any(np.abs(samples.astype("i4")) > 12):
        return None
    # Screen quiet placeholders without trimming or changing any hashed sample.
    width = max(1, audio.sample_rate // 100) * audio.nchannels
    frames = samples[:samples.size // width * width].astype("f").reshape(-1, width)
    if not len(frames) or (frames ** 2).mean(axis=1).max() <= 12 ** 2:
        return None
    digest = sha256(f"{audio.sample_rate}/{audio.nchannels}/".encode())
    digest.update(samples)
    return digest.hexdigest()


def exact_groups(snapshot, hashes, silent, cache):
    import miniaudio

    groups = defaultdict(list)
    version = f"{CACHE_VERSION}/{miniaudio.__version__}"
    cache.execute("CREATE TABLE IF NOT EXISTS pcm (version TEXT, sha TEXT, identity TEXT, "
                  "PRIMARY KEY(version, sha))")
    for index, digest in enumerate(hashes):
        if digest in silent:
            continue
        row = cache.execute("SELECT identity FROM pcm WHERE version=? AND sha=?",
                            (version, digest)).fetchone()
        if row is None:
            identity = fingerprint(snapshot.audio(digest))
            cache.execute("INSERT INTO pcm VALUES (?,?,?)", (version, digest, identity))
            if index % 500 == 0:
                cache.commit()
        else:
            identity = row[0]
        if identity:
            groups[identity].append(digest)
    cache.commit()
    return sorted(sorted(group) for group in groups.values() if len(group) > 1)


def candidates(references, texts, identities):
    # Bounded candidate search for renamed imports, repeated takes and revisions.
    buckets = defaultdict(set)
    for digest, paths in references.items():
        for name in paths:
            stem = re.sub(r"(-imported|_old)(?=_|\.)", "", name)
            stem = re.sub(r"_\d+(?=\.mp3$)", "", stem)
            buckets["file", stem].add(digest)
            for text in texts.get(digest, ()):
                key = transcript_match_key(text)
                if len(key) >= 4:
                    buckets[name.split("/")[0], key].add(digest)
    seen = set()
    for values in buckets.values():
        if len(values) > 64:
            continue
        for pair in combinations(sorted(values), 2):
            a, b = pair
            if identities.get(a, a) != identities.get(b, b) and pair not in seen:
                seen.add(pair)
                yield pair


def compare(a, b):
    """Conservative review candidates only. No inferred or transitive approvals."""
    import numpy as np
    from scipy.signal import correlate

    if a.shape[0] != b.shape[0] or abs(a.shape[1] - b.shape[1]) > 16800:
        return None
    scores = []
    for x, y in zip(a, b):
        for signal in (x, y):
            frames = signal[:len(signal) // 480 * 480].reshape(-1, 480)
            energy = (frames ** 2).mean(axis=1)
            if len(energy) < 30 or (energy > max(12 ** 2, energy.max() * .0005)).sum() < 30:
                return None
        nx, ny = np.linalg.norm(x), np.linalg.norm(y)
        gain = float(20 * np.log10(nx / ny))
        if abs(gain) > 1:
            return None
        corr = correlate(x, y, method="fft")
        peak = int(corr.argmax())
        lag = peak - len(y) + 1
        score = min(1., float(corr[peak] / (nx * ny)))
        if score < .995 or abs(lag) > 12000:
            return None
        left, right = max(-lag, 0), max(lag, 0)
        delta = np.zeros(((max(left + len(x), right + len(y)) + 4799) // 4800) * 4800, "f")
        delta[left:left + len(x)] = x / nx
        delta[right:right + len(y)] -= y / ny
        if (delta.reshape(-1, 4800) ** 2).sum(axis=1).max() > .003:
            return None
        scores.append({"correlation": score, "offsetSamples": lag, "gainDb": gain})
    return scores or None


def waveform_review(snapshot, pairs):
    import miniaudio
    import numpy as np

    @lru_cache(maxsize=32)
    def decode(digest):
        data = snapshot.audio(digest)
        channels = miniaudio.mp3_get_info(data).nchannels
        audio = miniaudio.decode(data, output_format=miniaudio.SampleFormat.SIGNED16,
                                 sample_rate=48000, nchannels=channels)
        return np.asarray(audio.samples, dtype="f").reshape(-1, channels).T.copy()

    for a, b in pairs:
        scores = compare(decode(a), decode(b))
        if scores:
            yield {"sha256": [a, b], "channels": scores}


def playback_groups(exact, reviewed, hashes):
    """Carry reviewed playback links forward without using them as transcript evidence."""
    available = set(hashes)
    groups = {min(group): set(group) for group in exact}
    roots = {sha: root for root, group in groups.items() for sha in group}
    claimed = set()
    for group in reviewed:
        missing = set(group) - available
        if missing:
            raise ValueError(f"Snapshot lacks reviewed recordings: {sorted(missing)}")
        members = {roots.get(sha, sha) for sha in group}
        if len(members) < 2:
            continue
        if claimed.intersection(members):
            raise ValueError("New exact match bridges reviewed playback groups. Review manually.")
        claimed.update(members)
        merged = set()
        for root in members:
            merged.update(groups.pop(root, {root}))
        groups[min(merged)] = merged
    return sorted(sorted(group) for group in groups.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--html", action="store_true", help="Stage local listening pages and MP3 copies")
    parser.add_argument("--waveforms", action="store_true")
    parser.add_argument("--agent", nargs=argparse.REMAINDER, help="Optional local reviewer executable reading JSON on stdin")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    config = repo / "config/deadlock"
    output = repo / ".cache/recording-review"
    output.mkdir(parents=True, exist_ok=True)
    snapshot = Snapshot(args.snapshot)
    versions = json.loads((config / "voice-line-history.json").read_bytes())["officialVersions"]
    silent = set(json.loads((config / "silent-recordings.json").read_bytes())["sha256"])
    refs = catalog(snapshot, versions)
    for digest in silent:
        refs.pop(digest, None)
    hashes = list(refs)
    if snapshot.index:
        hashes.sort(key=lambda h: snapshot.index[f"deadlock/audio/sha256/{h[:2]}/{h}.mp3"][0])
    with sqlite3.connect(output / "fingerprints.sqlite") as cache:
        groups = exact_groups(snapshot, hashes, silent, cache)
    playback = groups
    if (config / CONFIG_NAME).exists():
        reviewed = json.loads((config / CONFIG_NAME).read_bytes())
        recording_ids(reviewed, silent)
        playback = playback_groups(groups, reviewed["groups"], hashes)
    proposal = {"schemaVersion": 1, "groups": playback}
    identities = recording_ids(proposal, silent)
    (output / CONFIG_NAME).write_text(json.dumps(proposal, indent=2) + "\n")
    from .recording_transcripts import review, sources
    records = sources(repo, refs if args.waveforms else {sha for group in groups for sha in group})
    review(config, output, groups, refs, records, args.agent)
    if args.waveforms:
        texts = {sha: [item["text"] for item in entries] for sha, entries in records.items()}
        pairs = candidates(refs, texts, identities)
        with (output / "waveforms.jsonl").open("w") as out:
            for result in waveform_review(snapshot, pairs):
                result["references"] = [refs[h] for h in result["sha256"]]
                print(json.dumps(result, ensure_ascii=False), file=out)
    if args.html:
        from .recording_report import render
        render(output, snapshot, "transcripts")
        if args.waveforms:
            render(output, snapshot, "waveforms")
    print(f"{len(groups)} exact groups. Local review files in {output}", file=sys.stderr)


if __name__ == "__main__":
    main()
