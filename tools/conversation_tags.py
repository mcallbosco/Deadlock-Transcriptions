"""Validate conversation ID assignments and preview them against local catalogs."""

import argparse
import json
from pathlib import Path

from .transcript_schema import TAG_ID_RE


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate conversation tag configuration key: {key!r}")
        result[key] = value
    return result


def load_conversation_tags(path: Path, game: str = "deadlock") -> dict:
    config = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_keys)
    if (
        not isinstance(config, dict)
        or set(config) - {"groups"} != {"schemaVersion", "game", "tags", "assignments"}
        or type(config["schemaVersion"]) is not int
        or config["schemaVersion"] != 1
        or config["game"] != game
        or not isinstance(config["tags"], dict)
        or not isinstance(config["assignments"], dict)
    ):
        raise ValueError(f"Expected schemaVersion 1, game {game!r}, tags and assignments objects")
    for tag, label in config["tags"].items():
        if not TAG_ID_RE.fullmatch(tag) or not tag[0].isalpha() or len(tag) > 64 or tag == "untagged" or not isinstance(label, str) or not label.strip():
            raise ValueError(f"Invalid tag ID or empty label for {tag!r}")
    groups = config.get("groups", {})
    if not isinstance(groups, dict) or any(
        key not in config["tags"] or group not in ("setting", "content")
        for key, group in groups.items()
    ):
        raise ValueError("Expected defined tag IDs mapped to setting or content")
    for conversation_id, tags in config["assignments"].items():
        if not conversation_id or conversation_id.strip() != conversation_id:
            raise ValueError(f"Invalid conversation ID: {conversation_id!r}")
        if not isinstance(tags, list) or not tags:
            raise ValueError(f"{conversation_id}: expected a non-empty tag list")
        for tag in tags:
            if not isinstance(tag, str) or tag not in config["tags"]:
                raise ValueError(f"{conversation_id}: unknown tag {tag!r}")
        if len(set(tags)) != len(tags):
            raise ValueError(f"{conversation_id}: repeated tag")
    return config


def preview(config: dict, catalogs: list[Path]) -> dict:
    """Look up exact IDs across versions without modifying recordings or their contentTags."""
    assignments = config["assignments"]
    unmatched = set(assignments)
    matches = []
    for path in catalogs:
        catalog = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(catalog, dict) or not isinstance(catalog.get("conversations"), list):
            raise ValueError(f"{path}: expected a conversations array")
        for conversation in catalog["conversations"]:
            cid = conversation.get("conversation_id") if isinstance(conversation, dict) else None
            if not isinstance(cid, str) or not cid.strip():
                raise ValueError(f"{path}: missing conversation_id")
            if cid in assignments:
                unmatched.discard(cid)
                tags = {"setting": [], "content": []}
                for tag in assignments[cid]:
                    tags[config.get("groups", {}).get(tag, "setting")].append(tag)
                matches.append({"catalog": str(path), "conversation_id": cid, "tags": tags})
    return {"conversationTagLabels": config["tags"], "matches": matches, "unmatched": sorted(unmatched)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalogs", type=Path, nargs="+")
    parser.add_argument("--config", type=Path, default=Path("config/deadlock/conversation-tags.json"))
    args = parser.parse_args()
    try:
        result = preview(load_conversation_tags(args.config), args.catalogs)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
