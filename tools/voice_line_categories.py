"""Shared, offline Deadlock category classifier and read-only catalog preview."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "config/deadlock/voice-line-categories.json"
SEPARATOR = " > "
ID = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)*")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate configuration key: {key}")
        result[key] = value
    return result


def _key(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Expected a non-empty string")
    return " ".join(text.casefold().replace("_", " ").split())


def _filename(path: str) -> str:
    return path.replace("\\", "/").casefold()


def _register(table, key, category):
    other = table.setdefault(key, category)
    if other != category:
        raise ValueError(f"Conflicting mapping for {key!r}: {other} and {category}")


class Classifier:
    @classmethod
    def load(cls, path: Path = DEFAULT_CONFIG, game: str = "deadlock") -> Classifier:
        return cls(json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique), game)

    def __init__(self, config: dict, game: str = "deadlock"):
        tables = {"folders", "categories", "filenameOverrides", "versionOverrides"}
        if (not isinstance(config, dict) or set(config) != tables | {"schemaVersion", "game"}
                or type(config["schemaVersion"]) is not int or config["schemaVersion"] != 1
                or config["game"] != game or any(not isinstance(config[t], dict) for t in tables)):
            raise ValueError(f"Invalid category configuration for {game}")
        folders, leaves = config["folders"], config["categories"]
        if not folders or not leaves or folders.keys() & leaves.keys():
            raise ValueError("Expected non-empty, disjoint folder and category IDs")
        nodes = {**folders, **leaves}
        siblings = {}
        for cid, node in nodes.items():
            fields = {"label", "parent"} if cid in folders else {"label", "parent", "sources"}
            if not ID.fullmatch(cid) or not isinstance(node, dict) or set(node) != fields:
                raise ValueError(f"Invalid node: {cid}")
            label, parent = node["label"], node["parent"]
            if (not isinstance(label, str) or not label or label.strip() != label
                    or any(s in label for s in (" > ", " - ", "|", "\n"))):
                raise ValueError(f"Invalid label for {cid}")
            if not (parent is None and cid in folders) and (not isinstance(parent, str) or parent not in folders):
                raise ValueError(f"{cid} must have a folder parent")
            _register(siblings, (parent, _key(label)), cid)
        self.paths = {}
        self.sources = {}
        self.topics = defaultdict(set)
        self.files = {}
        self.versions = {}
        used = set()
        for cid, node in leaves.items():
            chain = [cid]
            while (parent := nodes[chain[-1]]["parent"]) is not None:
                if parent in chain:
                    raise ValueError(f"Folder cycle through {parent}")
                chain.append(parent)
                used.add(parent)
            path = tuple(nodes[k]["label"] for k in reversed(chain))
            self.paths[cid] = path
            if not isinstance(node["sources"], list):
                raise ValueError(f"{cid} requires a list of source paths")
            for source in [*node["sources"], SEPARATOR.join(path)]:
                _register(self.sources, _key(source), cid)
                parts = source.split(SEPARATOR)
                scope = "ping" if _key(parts[0]) == "pings" else "voice"
                self.topics[scope, _key(parts[-1])].add(cid)
        if used != folders.keys():
            raise ValueError(f"Unused or cyclic folders: {sorted(folders.keys() - used)}")
        for filename, cid in config["filenameOverrides"].items():
            if not filename.strip() or not isinstance(cid, str) or cid not in leaves:
                raise ValueError(f"Invalid filename override: {filename}")
            _register(self.files, _filename(filename), cid)
        for version, rules in config["versionOverrides"].items():
            if not version.strip() or not isinstance(rules, dict):
                raise ValueError(f"Invalid version overrides: {version}")
            for source, cid in rules.items():
                if not isinstance(cid, str) or cid not in leaves:
                    raise ValueError(f"Invalid override for {version}: {source}")
                _register(self.versions, (version, _key(source)), cid)

    def classify(self, path: tuple[str, ...], *, filename: str = "", version: str = "") -> str | None:
        """Return a stable ID. Preserve scope and reject ambiguous leaf-only matches."""
        if filename and (override := self.files.get(_filename(filename))):
            return override
        key = _key(SEPARATOR.join(path))
        exact = self.versions.get((version, key)) or self.sources.get(key)
        if exact:
            return exact
        scope = "ping" if _key(path[0]) == "pings" else "voice"
        topic = _key(path[-1])
        candidates = self.topics.get((scope, topic))
        if candidates is None:
            # Only strip known take patterns. Scene numbers, tiers and ability slots matter.
            topic = re.sub(r"(?:-imported|-dup-filename)$", "", topic)
            topic = re.sub(r"^(select|(?:use|upgrade|desperation) power[1-6]) \d{2}(?: [a-z])?$",
                           r"\1", topic)
            candidates = self.topics.get((scope, topic))
        if candidates and len(candidates) == 1:
            return next(iter(candidates))
        return None


def placements(node, path=()):
    if isinstance(node, list):
        if len(path) < 3:
            raise ValueError(f"Missing speaker, target or category at {path}")
        for line in node:
            if (not isinstance(line, dict) or not isinstance(line.get("filename"), str)
                    or (not line["filename"].strip() and line.get("is_phantom") is not True)):
                raise ValueError(f"Missing recording filename at {path}")
            yield path, line
    elif isinstance(node, dict):
        for label, child in node.items():
            yield from placements(child, (*path, label))
    else:
        raise ValueError(f"Invalid catalog node at {path}")


def regroup(classifier: Classifier, catalog: dict, version: str) -> dict:
    """Build a fresh tree. Retain every line object, including repeated placements."""
    result = {}
    for path, line in placements(catalog):
        cid = classifier.classify(path[2:], filename=line["filename"], version=version)
        if cid is None:
            raise ValueError(f"Unmatched category in {version}: {path!r} ({line['filename']})")
        destination = classifier.paths[cid]
        branch = result
        for key in (*path[:2], *destination[:-1]):
            branch = branch.setdefault(key, {})
        branch.setdefault(destination[-1], []).append(line)
    return result


def preview(classifier: Classifier, catalog: dict, version: str) -> dict:
    counts = Counter()
    examples = {}
    for path, line in placements(catalog):
        source, filename = path[2:], line["filename"]
        cid = classifier.classify(source, filename=filename, version=version)
        counts[source, cid] += 1
        examples.setdefault((source, cid), filename)
    rows = []
    changed = unmatched = 0
    for (source, cid), count in counts.items():
        destination = classifier.paths.get(cid)
        if destination is None:
            unmatched += count
        elif source != destination:
            changed += count
        rows.append({"source": source, "categoryId": cid, "destination": destination,
                     "placements": count, "example": examples[source, cid]})
    return {"version": version, "placements": counts.total(), "changed": changed,
            "unmatched": unmatched, "mappings": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("version")
    parser.add_argument("catalog", type=Path)
    args = parser.parse_args()
    try:
        result = preview(Classifier.load(args.config), json.loads(args.catalog.read_bytes()), args.version)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["unmatched"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
