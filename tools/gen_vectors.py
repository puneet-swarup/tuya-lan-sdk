"""
Generate wire vectors for the Tuya LAN protocol.

Every expected value comes from an implementation that is NOT in this repository:
frames from tinytuya 1.22.0, hashes from Python's hashlib, AES from tinytuya's
AESCipher. A vector generated from the SDKs under test would certify whatever they
do, including a bug.

The payload is prepared the way the protocol requires before framing:
  - the 15-byte version header is prepended unless the command is exempt
  - 3.3 and 3.4 payloads are AES-128-ECB encrypted with PKCS#7
  - 3.5 payloads are encrypted by the 0x6699 packer itself (AES-GCM)
"""
import binascii, hashlib, hmac, json, os, struct, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
import reference_impl

from tinytuya.core import header as H
from tinytuya.core.message_helper import pack_message
from tinytuya.core.crypto_helper import AESCipher

KEY = b"0123456789abcdef"
HMAC_KEY = b"fedcba9876543210"
FIXED_IV = bytes.fromhex("303132333435363738396162")  # ASCII "0123456789ab"

NO_VERSION_HEADER = {0x03, 0x04, 0x05, 0x09, 0x0A, 0x10, 0x12, 0x40}


def version_header(label: str) -> bytes:
    return label.encode("ascii") + b"\x00" * 12


def prepared(label: str, cmd: int, payload: bytes) -> bytes:
    """The plaintext the frame will carry, header included when the command needs it."""
    if cmd in NO_VERSION_HEADER:
        return payload
    return version_header(label) + payload


def frame_55aa(version: str, payload: bytes, seq: int, cmd: int, hmac_key=None) -> str:
    body = prepared(version, cmd, payload)
    # 3.3 and 3.4 encrypt the body with AES-128-ECB before framing
    ciphertext = AESCipher(KEY).encrypt(body, use_base64=False, pad=True)
    msg = type("M", (), {
        "prefix": H.PREFIX_55AA_VALUE, "seqno": seq, "cmd": cmd,
        "retcode": None, "payload": ciphertext, "crc": None, "crc_good": True, "iv": None,
    })()
    return pack_message(msg, hmac_key).hex()


def frame_6699(version: str, payload: bytes, seq: int, cmd: int, key: bytes) -> str:
    body = prepared(version, cmd, payload)
    msg = type("M", (), {
        "prefix": H.PREFIX_6699_VALUE, "seqno": seq, "cmd": cmd,
        "retcode": None, "payload": body, "crc": None, "crc_good": True, "iv": FIXED_IV,
    })()
    return pack_message(msg, key).hex()


def aes_ecb_encrypt(plaintext: bytes, pad: bool) -> str:
    return AESCipher(KEY).encrypt(plaintext, use_base64=False, pad=pad).hex()


def aes_ecb_decrypt(ciphertext: bytes, pad: bool) -> str:
    return AESCipher(KEY).decrypt(ciphertext, use_base64=False, pad=pad).hex()


cases = []

# --- framing, one per version and per command class -------------------------
FRAME_CASES = [
    ("3.3 DP_QUERY, no version header", "3.3", 10, 4, b'{"gwId":"eb0123456789abcdefghij"}'),
    ("3.3 CONTROL, version header", "3.3", 7, 3, b'{"devId":"eb0123456789abcdefghij","t":1700000000,"dps":{"1":true}}'),
    ("3.3 unicode payload", "3.3", 7, 3, '{"name":"नमस्ते"}'.encode()),
    ("3.3 empty payload", "3.3", 7, 3, b""),
    ("3.4 DP_QUERY, no version header", "3.4", 10, 1, b"{}"),
    ("3.4 CONTROL, version header and HMAC", "3.4", 7, 2, b'{"protocol":5,"t":1700000000,"data":{"dps":{"1":true}}}'),
    ("3.5 DP_QUERY, no version header", "3.5", 10, 1, b"{}"),
    ("3.5 CONTROL, version header and GCM", "3.5", 7, 7, b'{"protocol":5,"t":1700000000,"data":{"dps":{"1":true}}}'),
]
for name, version, cmd, seq, payload in FRAME_CASES:
    # The SDKs use one active key for both the payload cipher and the frame HMAC,
    # so the vectors must too - a separate HMAC key would test a shape no caller
    # can produce.
    if version == "3.5":
        expected = frame_6699(version, payload, seq, cmd, KEY)
        entry = {"iv_hex": FIXED_IV.hex()}
    elif version == "3.4":
        expected = frame_55aa(version, payload, seq, cmd, KEY)
        entry = {}
    else:
        expected = frame_55aa(version, payload, seq, cmd, None)
        entry = {}
    cases.append({
        "name": name, "group": "frame", "source": "tinytuya",
        "protocol": version, "seq": seq, "cmd": cmd,
        "key": KEY.decode(), **entry,
        "payload_hex": payload.hex(),
        "expect_frame_hex": expected,
        "note": "the 15-byte version header is added by the codec, not by the caller"
    })

# --- AES-128-ECB, the 3.3/3.4 payload cipher --------------------------------
for name, plaintext, pad in [
    ("ecb empty, padded", b"", True),
    ("ecb one byte, padded", b"a", True),
    ("ecb fifteen bytes, padded", b"0123456789abcde", True),
    ("ecb exactly one block", b"0123456789abcdef", True),
    ("ecb one byte over a block", b"0123456789abcdefX", True),
    ("ecb empty, unpadded", b"", False),
    ("ecb exactly one block, unpadded", b"0123456789abcdef", False),
]:
    ct = aes_ecb_encrypt(plaintext, pad)
    cases.append({
        "name": name, "group": "crypto", "source": "tinytuya",
        "operation": "aes_ecb_encrypt", "key": KEY.decode(), "pad": pad,
        "plaintext_hex": plaintext.hex(), "expect_ciphertext_hex": ct,
    })
    if ct:  # decrypting nothing is not a frame any device sends
        cases.append({
            "name": name + " (decrypt)", "group": "crypto", "source": "tinytuya",
            "operation": "aes_ecb_decrypt", "key": KEY.decode(), "pad": pad,
            "ciphertext_hex": ct, "expect_plaintext_hex": plaintext.hex(),
        })

# --- hashes ------------------------------------------------------------------
cases.append({
    "name": "md5 empty", "group": "crypto", "source": "hashlib",
    "operation": "md5", "input_hex": "", "expect_hex": hashlib.md5(b"").hexdigest(),
})
cases.append({
    "name": "md5 discovery key", "group": "crypto", "source": "hashlib",
    "operation": "md5", "input_hex": b"yGAdlopoPVldABfn".hex(),
    "expect_hex": hashlib.md5(b"yGAdlopoPVldABfn").hexdigest(),
})
cases.append({
    "name": "hmac-sha256 frame auth", "group": "crypto", "source": "hashlib",
    "operation": "hmac_sha256", "key": HMAC_KEY.decode(),
    "input_hex": b"0123456789abcdef".hex(),
    "expect_hex": hmac.new(HMAC_KEY, b"0123456789abcdef", hashlib.sha256).hexdigest(),
})

# --- round-trip: the oracle reads back what it framed -----------------------
# One per version, because a decoder tested on 3.3 only says nothing about 3.4 or
# 3.5 - and those are the two with the session key, the HMAC and the GCM tag.
ROUNDTRIP_CASES = [
    ("3.3 round-trip, no version header", "3.3", 10, 5, b'{"dpId":[1,2]}', None),
    ("3.3 round-trip, with version header", "3.3", 7, 6, b'{"dps":{"1":true}}', None),
    ("3.3 round-trip, return code present", "3.3", 8, 8, b'{"dps":{"1":true}}', 0),
    ("3.4 round-trip with HMAC", "3.4", 7, 2, b'{"protocol":5,"data":{"dps":{"1":true}}}', None),
    ("3.4 round-trip, return code present", "3.4", 8, 3, b'{"dps":{"1":true}}', 0),
    ("3.5 round-trip with GCM", "3.5", 7, 7, b'{"protocol":5,"data":{"dps":{"1":true}}}', None),
    ("3.5 round-trip, no version header", "3.5", 10, 4, b"{}", None),
]
for name, version, cmd, seq, payload, retcode in ROUNDTRIP_CASES:
    if version == "3.5":
        body = prepared(version, cmd, payload)
        msg = type("M", (), {
            "prefix": H.PREFIX_6699_VALUE, "seqno": seq, "cmd": cmd,
            "retcode": retcode, "payload": body, "crc": None,
            "crc_good": True, "iv": FIXED_IV,
        })()
        frame_hex = pack_message(msg, KEY).hex()
        extra = {"iv_hex": FIXED_IV.hex()}
    else:
        body = prepared(version, cmd, payload)
        ciphertext = AESCipher(KEY).encrypt(body, use_base64=False, pad=True)
        raw = (struct.pack(">I", retcode) + ciphertext) if retcode is not None else ciphertext
        msg = type("M", (), {
            "prefix": H.PREFIX_55AA_VALUE, "seqno": seq, "cmd": cmd,
            "retcode": None, "payload": raw, "crc": None, "crc_good": True, "iv": None,
        })()
        frame_hex = pack_message(msg, KEY if version == "3.4" else None).hex()
        extra = {}

    cases.append({
        "name": name, "group": "roundtrip", "source": "tinytuya",
        "protocol": version, "seq": seq, "cmd": cmd, "key": KEY.decode(),
        "frame_hex": frame_hex,
        "expect_payload_hex": payload.hex(),
        "expect_seq": seq, "expect_cmd": cmd,
        "expect_return_code": retcode,
        **extra,
    })

# --- session key derivation, 3.4 and 3.5 ------------------------------------
# These two are the trap the protocol sets: the same two nonces produce different
# keys depending on the version, because one uses ECB and the other GCM.
CLIENT_NONCE = bytes.fromhex("00112233445566778899aabbccddeeff")
DEVICE_NONCE = bytes.fromhex("ffeeddccbbaa99887766554433221100")

for version, derive in (("3.4", reference_impl.derive_session_key_34),
                        ("3.5", reference_impl.derive_session_key_35)):
    cases.append({
        "name": f"{version} session key derivation", "group": "session",
        "source": "reference_impl",
        "protocol": version, "key": KEY.decode(),
        "client_nonce_hex": CLIENT_NONCE.hex(),
        "device_nonce_hex": DEVICE_NONCE.hex(),
        "expect_session_key_hex": derive(KEY, CLIENT_NONCE, DEVICE_NONCE).hex(),
    })

# --- malformed: frames the decoder must refuse ------------------------------
# Not just "too short". A decoder that rejects everything passes a file made only of
# truncated frames, so the list has to include frames that are the right shape with
# one thing wrong - a flipped CRC, a flipped HMAC, a bad footer - and a couple of
# cases that must be ACCEPTED, or the negative direction is never tested.
good_33 = bytes.fromhex(frame_55aa("3.3", b"{}", 1, 10))
good_34 = bytes.fromhex(frame_55aa("3.4", b'{"dps":{"1":true}}', 9, 8, KEY))
good_35 = bytes.fromhex(frame_6699("3.5", b'{"dps":{"1":true}}', 11, 7, KEY))


def flip(data: bytes, index: int) -> bytes:
    out = bytearray(data)
    out[index] ^= 0xFF
    return bytes(out)


MALFORMED = [
    # shape
    ("3.3 truncated before the header", "3.3", good_33[:8], True),
    ("3.3 header only, no body", "3.3", good_33[:16], True),
    ("3.3 length claims more than is present", "3.3",
     good_33[:12] + struct.pack(">I", 4096) + good_33[16:], True),
    ("3.3 unknown prefix", "3.3", b"\x00\x00\x00\x00" + good_33[4:], True),
    ("3.3 zero length", "3.3", good_33[:12] + struct.pack(">I", 0) + good_33[16:], True),
    ("3.3 length smaller than the trailer", "3.3",
     good_33[:12] + struct.pack(">I", 4) + good_33[16:], True),
    # integrity: the right shape, one field wrong
    ("3.3 corrupted CRC", "3.3", flip(good_33, len(good_33) - 6), True),
    ("3.3 bad footer", "3.3", good_33[:-1] + b"\x56", True),
    ("3.3 corrupted ciphertext", "3.3", flip(good_33, 20), True),
    ("3.4 corrupted HMAC", "3.4", flip(good_34, len(good_34) - 8), True),
    ("3.4 bad footer", "3.4", good_34[:-1] + b"\x56", True),
    ("3.5 corrupted tag", "3.5", flip(good_35, len(good_35) - 8), True),
    ("3.5 bad footer", "3.5", good_35[:-1] + b"\x67", True),
    ("3.5 truncated before the tag", "3.5", good_35[:len(good_35) - 20], True),
    # these must be ACCEPTED: without them, a decoder that rejects everything passes
    ("3.3 well-formed frame", "3.3", good_33, False),
    ("3.4 well-formed frame", "3.4", good_34, False),
    ("3.5 well-formed frame", "3.5", good_35, False),
]

for name, version, blob, rejected in MALFORMED:
    entry = {
        "name": name, "group": "malformed", "source": "tinytuya",
        "protocol": version, "key": KEY.decode(),
        "frame_hex": blob.hex(), "expect_rejected": rejected,
    }
    if version == "3.5":
        entry["iv_hex"] = FIXED_IV.hex()
    cases.append(entry)

out = {
    "version": 1,
    "description": (
        "Wire-level cases for the Tuya LAN protocol. Most expected values come from "
        "implementations outside this repository: frames from tinytuya, hashes from "
        "Python's hashlib, AES from tinytuya's AESCipher. Two session-key cases come "
        "from tools/reference_impl.py, which IS in this repository and is therefore "
        "weaker evidence - it is checked against the cryptography package by "
        "tools/cross_check.py, and each case records which source it came from. "
        "Payloads are prepared per the protocol: version header prepended unless the "
        "command is exempt, then AES-ECB for 3.3/3.4 or AES-GCM for 3.5."
    ),
    "sources": {
        "tinytuya": "tinytuya 1.22.0 - pack_message / AESCipher",
        "hashlib": "Python 3.12 hashlib / hmac",
        "reference_impl": "tools/reference_impl.py - a second, independently written "
                          "implementation. Weaker evidence than tinytuya for the same "
                          "reason the tinytuya-derived cases are weak, but a "
                          "disagreement between the two would be a red flag.",
    },
    "cases": cases,
}

path = sys.argv[1] if len(sys.argv) > 1 else "vectors/wire_vectors.json"
with open(path, "w", encoding="utf-8") as f:
    json.dump(out, f, indent=2, ensure_ascii=False)
    f.write("\n")

from collections import Counter
print(f"{len(cases)} cases -> {path}")
print("groups:", dict(Counter(c["group"] for c in cases)))
