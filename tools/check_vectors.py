"""
Check the shared wire vector file.

Run in CI. This is a schema and coverage check, not a value check - the values are
proven by regenerating the file from tinytuya and comparing byte for byte. What this
adds is everything the regeneration cannot: that the file still says what it claims
to say.

Fails when the file is missing, unparseable, has a group it does not know, carries a
case with no provenance, has fewer cases than the coverage floor, or has a case that
asserts nothing.
"""
import json
import sys
from collections import Counter

PATH = "vectors/wire_vectors.json"

# A floor per group, so coverage cannot quietly shrink to one case. Raise these when
# you add cases; never lower them to make a change pass.
MINIMUM_CASES = {
    "frame": 8,
    "crypto": 16,
    "roundtrip": 7,
    "session": 2,
    "malformed": 17,
}

# The fields a case must carry to be replayable, per group.
REQUIRED_FIELDS = {
    "frame": {"protocol", "seq", "cmd", "key", "payload_hex", "expect_frame_hex"},
    "crypto": {"operation"},
    "roundtrip": {"protocol", "seq", "cmd", "key", "frame_hex", "expect_payload_hex"},
    "session": {"protocol", "key", "client_nonce_hex", "device_nonce_hex",
                "expect_session_key_hex"},
    "malformed": {"protocol", "key", "frame_hex", "expect_rejected"},
}


def fail(message: str) -> int:
    print(f"::error::{message}")
    return 1


def main() -> int:
    try:
        with open(PATH, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return fail(f"{PATH} is missing. It is the drift guard for both SDKs.")
    except json.JSONDecodeError as exc:
        return fail(f"{PATH} is not valid JSON: {exc}")

    if not isinstance(data, dict):
        return fail(f"{PATH} must be a JSON object, not a {type(data).__name__}")

    version = data.get("version")
    if version != 1:
        return fail(f"{PATH} has version {version!r}; this checker understands version 1")

    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        return fail(f"{PATH} has no cases")

    sources = data.get("sources")
    if not isinstance(sources, dict) or not sources:
        return fail(f"{PATH} does not record where its values came from")

    groups = Counter()
    names = set()
    frame_bytes = {}

    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            return fail(f"{PATH} case {index} is a {type(case).__name__}, not an object")

        name = case.get("name")
        if not name:
            return fail(f"{PATH} case {index} has no name")
        if name in names:
            return fail(f"{PATH} has two cases called '{name}'")
        names.add(name)

        group = case.get("group")
        if group not in MINIMUM_CASES:
            return fail(
                f"{PATH} case '{name}' is in group {group!r}, which no test suite reads. "
                f"Known groups: {sorted(MINIMUM_CASES)}"
            )
        groups[group] += 1

        source = case.get("source")
        if not source:
            return fail(f"{PATH} case '{name}' does not say where its value came from")
        if source not in sources:
            return fail(f"{PATH} case '{name}' cites an unknown source {source!r}")

        missing = REQUIRED_FIELDS[group] - set(case)
        if missing:
            return fail(f"{PATH} case '{name}' is missing {sorted(missing)}")

        # Each operation carries its own inputs; a case with the wrong ones is not
        # replayable even though it has the group's required fields.
        if group == "crypto":
            operation = case["operation"]
            needed = {
                "aes_ecb_encrypt": {"key", "pad", "plaintext_hex"},
                "aes_ecb_decrypt": {"key", "pad", "ciphertext_hex"},
                "md5": {"input_hex"},
                "hmac_sha256": {"key", "input_hex"},
            }.get(operation)
            if needed is None:
                return fail(f"{PATH} case '{name}' has unknown operation {operation!r}")
            lacking = needed - set(case)
            if lacking:
                return fail(f"{PATH} case '{name}' ({operation}) is missing {sorted(lacking)}")

        # Two cases with identical frame bytes are one case wearing two hats, which
        # is how "corrupted CRC" and "corrupted ciphertext" ended up flipping the same
        # byte and testing the same thing twice.
        blob = case.get("frame_hex") or case.get("expect_frame_hex")
        if blob:
            if blob in frame_bytes:
                return fail(
                    f"{PATH} cases '{frame_bytes[blob]}' and '{name}' have identical "
                    "frame bytes - one of them is not testing what its name says"
                )
            frame_bytes[blob] = name

        # A case whose expectation is missing asserts nothing. An empty hex string
        # is a real value - decrypting a padding block returns zero bytes - so only
        # non-hex expectations are held to the stricter rule.
        expects = [k for k in case if k.startswith("expect_")]
        if not expects:
            return fail(f"{PATH} case '{name}' has no expectation to check")
        for key in expects:
            value = case[key]
            if key == "expect_return_code":
                continue  # null means "this frame carries no return code", which is a claim
            if value is None or (value == [] or value == {}):
                return fail(f"{PATH} case '{name}' has an empty '{key}'")
            if not key.endswith("_hex") and value == "":
                return fail(f"{PATH} case '{name}' has an empty '{key}'")

    short = {g: (groups[g], m) for g, m in MINIMUM_CASES.items() if groups[g] < m}
    if short:
        detail = ", ".join(f"{g}: {have} < {need}" for g, (have, need) in short.items())
        return fail(f"{PATH} is below the coverage floor ({detail})")

    # Both directions must be represented, or a decoder that rejects everything passes.
    verdicts = {c["expect_rejected"] for c in cases if c["group"] == "malformed"}
    if verdicts != {True, False}:
        return fail(
            f"{PATH} malformed cases must include both accepted and rejected frames; "
            f"found {sorted(verdicts)}"
        )

    print(f"{len(cases)} cases across {len(groups)} groups: {dict(groups)}")
    for source, description in sources.items():
        count = sum(1 for case in cases if case["source"] == source)
        print(f"  {count:3d} from {source} - {description}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
