"""Resolve approved corrections against the untouched official transcript."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import re

CATALOG_PATH = "config/deadlock/official-transcript-overrides.json"
MAX_SELECTORS = 100
HASH = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}")


def _fields(value, required, optional=()):
    return (
        isinstance(value, dict)
        and set(required) <= value.keys()
        and value.keys() <= set(required) | set(optional)
    )


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _selectors(values, pattern):
    return (
        isinstance(values, list)
        and 0 < len(values) <= MAX_SELECTORS
        and all(_matches(pattern, value) for value in values)
        and values == sorted(set(values))
    )


@dataclass(frozen=True)
class CorrectionRule:
    id: str
    revision: int
    enabled: bool
    match_text: str
    replacement_text: str | None
    recording_hashes: frozenset[str] | None
    version_ids: frozenset[str] | None
    wiki_credits: dict | None = None


@dataclass(frozen=True)
class TranscriptCorrection:
    rule_id: str
    revision: int
    original_text: str
    text: str
    wiki_credits: dict | None = None

    def metadata(self):
        return {
            "ruleId": self.rule_id,
            "ruleRevision": self.revision,
            "originalText": self.original_text,
            "language": "english",
            **({"wikiCredits": self.wiki_credits} if self.wiki_credits else {}),
        }


def _read_rule(value: object) -> CorrectionRule:
    required = ("id", "revision", "enabled", "language", "matchText", "action", "scope", "reason", "evidence")
    if not _fields(value, required, ("replacementText", "wikiCredits")):
        raise ValueError("Invalid official transcript correction fields")
    rule_id = value["id"]
    if (
        not _matches(IDENTIFIER, rule_id)
        or type(value["revision"]) is not int
        or value["revision"] < 1
        or type(value["enabled"]) is not bool
        or value["language"] != "english"
        or not _text(value["matchText"])
        or not _text(value["reason"])
    ):
        raise ValueError(f"Invalid official transcript correction: {rule_id!r}")

    scope = value["scope"]
    if not _fields(scope, ("kind",), ("audioSha256", "versionIds")):
        raise ValueError(f"Invalid scope for {rule_id!r}")
    if scope["kind"] == "recordings" and _selectors(scope.get("audioSha256"), HASH):
        recording_hashes = frozenset(scope["audioSha256"])
    elif scope["kind"] == "all_exact_matches" and "audioSha256" not in scope:
        recording_hashes = None
    else:
        raise ValueError(f"Invalid recording selector for {rule_id!r}")

    version_ids = None
    if "versionIds" in scope:
        if not _selectors(scope["versionIds"], IDENTIFIER):
            raise ValueError(f"Invalid version selector for {rule_id!r}")
        version_ids = frozenset(scope["versionIds"])

    replacement = value.get("replacementText")
    if value["action"] == "replace" and _text(replacement) and replacement != value["matchText"]:
        pass
    elif value["action"] == "retain_original" and "replacementText" not in value and recording_hashes:
        pass
    else:
        raise ValueError(f"Invalid correction action for {rule_id!r}")

    evidence = value["evidence"]
    if (
        not _fields(evidence, ("filename", "audioSha256", "versionId", "sourceCommit"), ("submissionIds",))
        or not _text(evidence["filename"])
        or not _matches(HASH, evidence["audioSha256"])
        or not _matches(IDENTIFIER, evidence["versionId"])
        or not _matches(COMMIT, evidence["sourceCommit"])
        or ("submissionIds" in evidence and not _selectors(evidence["submissionIds"], IDENTIFIER))
    ):
        raise ValueError(f"Invalid review evidence for {rule_id!r}")

    wiki_credits = value.get("wikiCredits")
    if "wikiCredits" in value and (
        value["action"] != "replace"
        or not _fields(wiki_credits, (), ("transcript", "translation"))
        or not wiki_credits
        or any(
            not _fields(credit, ("contributor",), ("revisionId",))
            or not _text(credit["contributor"])
            or ("revisionId" in credit and (type(credit["revisionId"]) is not int or credit["revisionId"] < 1))
            for credit in wiki_credits.values()
        )
    ):
        raise ValueError(f"Invalid wiki credits for {rule_id!r}")

    return CorrectionRule(rule_id, value["revision"], value["enabled"], value["matchText"],
                          replacement, recording_hashes, version_ids, wiki_credits)


def _overlap(left, right):
    return left is None or right is None or not left.isdisjoint(right)


class CorrectionCatalog:
    """Index enabled rules by the full underlying text and reject ambiguous rules."""

    def __init__(self, data: object):
        if (
            not _fields(data, ("schemaVersion", "game", "rules"))
            or type(data["schemaVersion"]) is not int
            or data["schemaVersion"] != 1
            or data["game"] != "deadlock"
            or not isinstance(data["rules"], list)
        ):
            raise ValueError("Invalid Deadlock official transcript correction catalog")
        seen = set()
        self._recording_rules = defaultdict(list)
        self._general_rules = defaultdict(list)
        for value in data["rules"]:
            rule = _read_rule(value)
            if rule.id in seen:
                raise ValueError(f"Duplicate correction rule ID: {rule.id}")
            seen.add(rule.id)
            if not rule.enabled:
                continue
            index = self._general_rules if rule.recording_hashes is None else self._recording_rules
            for prior in index[rule.match_text]:
                if (
                    _overlap(prior.recording_hashes, rule.recording_hashes)
                    and _overlap(prior.version_ids, rule.version_ids)
                ):
                    raise ValueError(f"Conflicting correction rules: {prior.id} and {rule.id}")
            index[rule.match_text].append(rule)

    def resolve(
        self, *, text: str, source: str, game: str, language: str, sha256: str, version_id: str,
    ) -> TranscriptCorrection | None:
        if (game, language, source) != ("deadlock", "english", "official"):
            return None
        for index in (self._recording_rules, self._general_rules):
            for rule in index.get(text, ()):
                if rule.recording_hashes is not None and sha256 not in rule.recording_hashes:
                    continue
                if rule.version_ids is not None and version_id not in rule.version_ids:
                    continue
                if rule.replacement_text is None:
                    return None
                return TranscriptCorrection(rule.id, rule.revision, text, rule.replacement_text, rule.wiki_credits)
        return None
