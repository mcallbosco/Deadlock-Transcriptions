"""Reapply Organizer's shared metadata to published Deadlock catalogs."""

import hashlib
import json
from pathlib import Path

from .conversation_tags import load_conversation_tags
from .voice_line_categories import Classifier, _unique, placements

ORDER_FILE = "voice-line-order.json"
RULE_FILES = {ORDER_FILE, "voice-line-categories.json", "conversation-tags.json"}


def category_order(directory: Path, rules: dict):
    path = directory / ORDER_FILE
    orders = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique) if path.exists() else {}
    if not isinstance(orders, dict):
        raise ValueError("Expected an object of category orders")
    folders = rules["folders"]
    nodes = {**folders, **rules["categories"]}
    roots = [key for key, folder in folders.items() if folder["parent"] is None]
    branches = []
    for key, children in orders.items():
        parent = None if key == "root" else key
        if parent is not None and parent not in folders:
            raise ValueError(f"Unknown parent folder {key}")
        if not isinstance(children, list) or not all(isinstance(item, str) for item in children):
            raise ValueError(f"Expected an array of child IDs for {key}")
        selected = []
        for child in children:
            candidates = {child, f"{parent}.{child}"} if parent else {child}
            matches = [cid for cid in candidates if cid in nodes and nodes[cid]["parent"] == parent]
            if len(matches) != 1 or matches[0] in selected:
                raise ValueError(f"Invalid or repeated child {child} under {key}")
            selected.append(matches[0])
        if parent is None:
            roots = selected + [cid for cid in roots if cid not in selected]
        elif selected:
            labels = []
            seen = set()
            while parent is not None:
                if parent in seen or parent not in folders:
                    raise ValueError(f"Invalid folder ancestry for {key}")
                seen.add(parent)
                labels.append(folders[parent]["label"])
                parent = folders[parent]["parent"]
            branches.append({"path": labels[::-1], "order": [nodes[cid]["label"] for cid in selected]})
    return [folders[cid]["label"] for cid in roots], branches


class CatalogRules:
    def __init__(self, directory: Path, commit: str):
        path = directory / "voice-line-categories.json"
        self.classifier = Classifier.load(path)
        self.tags = load_conversation_tags(directory / "conversation-tags.json")
        # Keep the snapshot digest identical to Organizer's category_export.
        rules = json.loads(path.read_text(encoding="utf-8-sig"))
        self.root_order, self.branch_orders = category_order(directory, rules)
        body = json.dumps([rules, self.tags], ensure_ascii=False).encode()
        self.stamp = {"sha256": hashlib.sha256(body).hexdigest(), "commit": commit}

    def regroup(self, catalog: dict, version: str) -> tuple[dict, int]:
        result = {}
        changed = 0
        for path, line in placements(catalog):
            # Replaying the display path would make removed overrides permanent.
            original = line.get("comparisonCategoryPath", " / ".join(path[2:]))
            if not isinstance(original, str) or not original.strip():
                raise ValueError(f"Invalid original category for {line['filename']}")
            cid = self.classifier.classify(
                tuple(original.split(" / ")), filename=line["filename"], version=version
            )
            if cid is None:
                raise ValueError(f"Unmatched category {original!r} for {line['filename']}")
            destination = self.classifier.paths[cid]
            if (destination != path[2:] or line.get("categoryId") != cid
                    or "comparisonCategoryPath" not in line):
                changed += 1
                line = dict(line, categoryId=cid, comparisonCategoryPath=original)
            branch = result
            for part in (*path[:2], *destination[:-1]):
                branch = branch.setdefault(part, {})
            branch.setdefault(destination[-1], []).append(line)
        return (result if changed else catalog), changed

    def conversations(self, catalog: dict) -> tuple[dict, int]:
        labels = self.tags["tags"]
        old = catalog.get("conversationTagLabels", {})
        if not isinstance(old, dict) or not isinstance(catalog.get("conversations"), list):
            raise ValueError("Invalid conversation catalog or label map")
        managed = set(old) | set(labels)
        groups = self.tags.get("groups", {})
        rows = []
        changed = 0
        for row in catalog["conversations"]:
            if not isinstance(row, dict) or not isinstance(row.get("conversation_id"), str):
                raise ValueError("Missing conversation ID")
            assigned = self.tags["assignments"].get(row["conversation_id"], [])
            existing = row.get("tags") or {}
            if not isinstance(existing, dict):
                raise ValueError(f"Invalid tags for {row['conversation_id']}")
            tags = dict(existing)
            for group in ("setting", "content"):
                values = existing.get(group, [])
                if not isinstance(values, list):
                    raise ValueError(f"Invalid {group} tags for {row['conversation_id']}")
                tags[group] = [tag for tag in values if tag not in managed]
            for tag in assigned:
                tags[groups.get(tag, "setting")].append(tag)
            updated = dict(row)
            updated.pop("conversationTags", None)
            if any(tags.values()):
                updated["tags"] = tags
            else:
                updated.pop("tags", None)
            if updated != row or any(old.get(tag) != labels[tag] for tag in assigned):
                changed += 1
            rows.append(updated)
        if not changed:
            return catalog, 0
        return dict(catalog, conversations=rows, conversationTagLabels=labels), changed
