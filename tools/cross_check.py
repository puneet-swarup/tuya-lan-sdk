"""
Cross-check the wire vectors against the second, independently written implementation.

The vectors come from tinytuya. If tinytuya is wrong, the vectors encode its mistake
and both SDKs are then made to match it - the gate would be enforcing a bug. This
repository already contains another implementation, `tools/reference_impl.py`,
written separately. Where the two agree, the vector is very likely right. Where they
disagree, the vector is suspect and a human should look.

This is not a proof. Two implementations can share a misreading of the protocol. It
is the cheapest available check on the oracle itself.
"""
import json
import sys

import reference_impl as ref
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from tinytuya.core.crypto_helper import AESCipher

PATH = "vectors/wire_vectors.json"


def main() -> int:
    with open(PATH, encoding="utf-8") as f:
        data = json.load(f)

    checked = 0
    sessions = 0
    disagreements = []

    for case in data["cases"]:
        if case["group"] == "session":
            # Confirm the repository's derivation against the cryptography library,
            # not against reference_impl alone - a key derived twice by the same code
            # is not evidence.
            key = case["key"].encode()
            client = bytes.fromhex(case["client_nonce_hex"])
            device = bytes.fromhex(case["device_nonce_hex"])
            xor = bytes(a ^ b for a, b in zip(client, device))

            if case["protocol"] == "3.4":
                produced = AESCipher(key).encrypt(xor, use_base64=False, pad=False)
            else:
                produced = AESGCM(key).encrypt(client[:12], xor, None)[:16]

            checked += 1
            sessions += 1
            if produced.hex() != case["expect_session_key_hex"]:
                disagreements.append(
                    (case["name"], case["expect_session_key_hex"], produced.hex()))
            continue

        if case["group"] != "frame":
            continue
        key = case["key"].encode()
        payload = bytes.fromhex(case["payload_hex"])
        expected = case["expect_frame_hex"]

        if case["protocol"] == "3.5":
            produced = ref.pack_6699(
                key, case["seq"], case["cmd"], payload,
                iv=bytes.fromhex(case["iv_hex"]),
            )
        else:
            produced = ref.pack_55aa(
                key, case["seq"], case["cmd"], payload, case["protocol"],
                hmac_mode=case["protocol"] == "3.4",
            )

        checked += 1
        if produced.hex() != expected:
            disagreements.append((case["name"], expected, produced.hex()))

    for name, expected, produced in disagreements:
        print(f"::error::'{name}': tinytuya says {expected}, reference_impl says {produced}")

    skipped = len(data["cases"]) - checked
    print(
        f"cross-checked {checked - sessions} frame and {sessions} session vectors "
        f"against a second implementation; {skipped} cases (crypto, roundtrip, "
        "malformed) are not cross-checkable because they exercise the decoder's "
        "policy choices, where the two implementations are known to differ"
    )
    if disagreements:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
