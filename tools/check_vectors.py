"""
Check the shared wire vector file.

Run in CI. Fails when the file is missing, empty, missing a group, or carries a case
whose provenance is not recorded - because a vector file that has quietly stopped
being real is worse than no vector file at all: it looks like a guarantee.
"""
import json
import sys
from collections import Counter

PATH = "vectors/wire_vectors.json"
REQUIRED_GROUPS = {"frame", "crypto", "roundtrip", "malformed"}


def main() -> int:
    try:
        with open(PATH, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        print(f"::error::{PATH} is missing. It is the drift guard for both SDKs.")
        return 1
    except json.JSONDecodeError as exc:
        print(f"::error::{PATH} is not valid JSON: {exc}")
        return 1

    cases = data.get("cases", [])
    if not cases:
        print(f"::error::{PATH} has no cases.")
        return 1

    groups = Counter(case.get("group") for case in cases)
    missing = REQUIRED_GROUPS - set(groups)
    if missing:
        print(f"::error::{PATH} has no cases for: {sorted(missing)}")
        return 1

    sources = data.get("sources", {})
    for case in cases:
        name = case.get("name", "<unnamed>")
        if "source" not in case:
            print(f"::error::case '{name}' does not say where its value came from")
            return 1
        if case["source"] not in sources:
            print(f"::error::case '{name}' cites an unknown source '{case['source']}'")
            return 1

    print(f"{len(cases)} cases across {len(groups)} groups: {dict(groups)}")
    for source, description in sources.items():
        count = sum(1 for case in cases if case["source"] == source)
        print(f"  {count:3d} from {source} - {description}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
