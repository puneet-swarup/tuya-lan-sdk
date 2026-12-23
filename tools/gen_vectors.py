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
import binascii, hashlib, hmac, json, struct, sys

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
for name, version, cmd, seq, payload in [
    ("3.3 round-trip, no header", "3.3", 10, 5, b'{"dpId":[1,2]}'),
    ("3.3 round-trip, with header", "3.3", 7, 6, b'{"dps":{"1":true}}'),
]:
    frame_hex = frame_55aa(version, payload, seq, cmd)
    cases.append({
        "name": name, "group": "roundtrip", "source": "tinytuya",
        "protocol": version, "seq": seq, "cmd": cmd, "key": KEY.decode(),
        "frame_hex": frame_hex,
        "expect_payload_hex": payload.hex(),
        "expect_seq": seq, "expect_cmd": cmd,
        "expect_version_header": cmd not in NO_VERSION_HEADER,
    })

# --- malformed: frames the decoder must refuse ------------------------------
good = bytes.fromhex(frame_55aa("3.3", b"{}", 1, 10))
MALFORMED = [
    ("truncated before the header", good[:8]),
    ("header only, no body", good[:16]),
    ("length claims more than is present", good[:12] + struct.pack(">I", 4096) + good[16:]),
    ("unknown prefix", b"\x00\x00\x00\x00" + good[4:]),
    ("zero length", good[:12] + struct.pack(">I", 0) + good[16:]),
    ("length smaller than the trailer", good[:12] + struct.pack(">I", 4) + good[16:]),
]
for name, blob in MALFORMED:
    cases.append({
        "name": name, "group": "malformed", "source": "tinytuya",
        "protocol": "3.3", "key": KEY.decode(),
        "frame_hex": blob.hex(), "expect_rejected": True,
    })

out = {
    "version": 1,
    "description": (
        "Wire-level cases for the Tuya LAN protocol. Every expected value comes from "
        "an implementation that is not in this repository: frames from tinytuya, "
        "hashes from Python's hashlib, AES from tinytuya's AESCipher. A case generated "
        "from this repository's own code would certify whatever it does, including a "
        "bug. Payloads are prepared per the protocol: version header prepended unless "
        "the command is exempt, then AES-ECB for 3.3/3.4 or AES-GCM for 3.5."
    ),
    "sources": {
        "tinytuya": "tinytuya 1.22.0 - pack_message / AESCipher",
        "hashlib": "Python 3.12 hashlib / hmac",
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
