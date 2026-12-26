"""Playback-only recording identities. Never change catalog or transcript identities."""

from .transcript_schema import SHA256_RE


CONFIG_NAME = "recording-equivalence.json"


def recording_ids(value: dict, silent: set[str]) -> dict[str, str]:
    if (not isinstance(value, dict) or set(value) != {"schemaVersion", "groups"}
            or value["schemaVersion"] != 1 or not isinstance(value["groups"], list)):
        raise ValueError("Expected schemaVersion 1 and a groups array")
    result = {}
    for index, group in enumerate(value["groups"]):
        if not isinstance(group, list) or len(group) < 2 or any(
            not isinstance(sha, str) or not SHA256_RE.fullmatch(sha) for sha in group
        ):
            raise ValueError(f"groups[{index}] requires at least two lowercase MP3 SHA-256s")
        identity = min(group)
        for sha in group:
            if sha in silent or sha in result:
                raise ValueError(f"Silent or repeated recording in groups[{index}]: {sha}")
            result[sha] = identity
    return result
