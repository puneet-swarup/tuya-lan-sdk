# The Tuya LAN protocol, as this repository implements it

This document exists so the Kotlin and .NET implementations have one description to
be measured against, instead of each other. Where they disagree, one of them is wrong,
and `vectors/wire_vectors.json` says which.

Every claim here was read out of the code in this repository and checked against
`tinytuya` 1.22.0, a third implementation written by other people. Claims that could
not be checked that way are marked **UNVERIFIED** and should not be relied on.

## Versions

| version | frame prefix | payload cipher | frame authentication | session key |
|---|---|---|---|---|
| 3.3 | `0x000055AA` | AES-128-ECB, PKCS#7 | CRC32 only | no |
| 3.4 | `0x000055AA` | AES-128-ECB, PKCS#7 | HMAC-SHA256 | yes |
| 3.5 | `0x00006699` | AES-128-GCM | GCM tag | yes |

The flags live in `TuyaProtocolVersion`: `usesSessionKey` and `usesHmac` are true for
3.4 and above, `usesGcm` only for 3.5.

## Frame layout, `0x55AA` (3.3 and 3.4)

All integers are big-endian.

| offset | size | field |
|---|---|---|
| 0 | 4 | prefix, `0x000055AA` |
| 4 | 4 | sequence number |
| 8 | 4 | command |
| 12 | 4 | length |
| 16 | n | payload (optionally a 4-byte return code first) |
| 16+n | 8 or 36 | trailer, then suffix |
| end | 4 | suffix, `0x0000AA55` |

- **The length field counts the trailer and the suffix but not the header.** Confirmed
  against `tinytuya`, which computes `len(payload) + calcsize(end_fmt)` where
  `end_fmt` is `>2I` (8 bytes) or `>32sI` (36 bytes).
- **The trailer is 8 bytes for 3.3** (a CRC32 followed by the suffix) and **36 bytes
  for 3.4** (a 32-byte HMAC-SHA256 followed by the suffix).
- **The return code is optional and its presence is not flagged.** The decoder infers
  it: the ciphertext is always a whole number of 16-byte blocks, so a body that fits
  only with a 4-byte return code must have one. This is `RetcodePolicy.AUTO`.

## Frame layout, `0x6699` (3.5)

| offset | size | field |
|---|---|---|
| 0 | 4 | prefix, `0x00006699` |
| 4 | 2 | reserved, always zero |
| 6 | 4 | sequence number |
| 10 | 4 | command |
| 14 | 4 | length |
| 18 | n | AES-GCM ciphertext and tag |
| 18+n | 4 | suffix, `0x00009966` |

The length field here counts the ciphertext, the tag and the 12-byte initialisation
vector, and 4 more bytes if a return code is present. Confirmed against `tinytuya`'s
`pack_message`, which computes `len(payload) + (calcsize(end_fmt) - 4) + 12`.

## The version header

Commands that carry a version header send the 3 ASCII bytes of the version (`"3.5"`)
followed by 12 zero bytes - 15 bytes in total. Two placements exist and are selected
by `VersionHeaderMode`:

- `PREPENDED` - the 15 bytes sit in the clear, before the ciphertext.
- `INSIDE_CIPHERTEXT` - they are part of the plaintext and are encrypted with it.

**UNVERIFIED:** which commands use which placement, and whether the choice is fixed
per version or negotiated. The code branches on `TuyaCommand.carriesVersionHeader`
and on `headerMode`, which is a constructor parameter, so a caller can choose. What
a real device expects for each command has not been established.

## Crypto

- **AES-128-ECB with PKCS#7** for 3.3 and 3.4 payloads. ECB is unauthenticated by
  design in this protocol; the frame HMAC is what authenticates 3.4.
- **AES-128-GCM** for 3.5. The nonce is the frame IV; the header bytes after the
  prefix are the additional authenticated data. **UNVERIFIED** against a device: the
  AAD range is taken from the code, not from a capture.
- **MD5** produces the well-known discovery key.
- **HMAC-SHA256** authenticates 3.4 frames and the 3.4/3.5 handshake nonce.

## Known discrepancy in this repository

`TuyaCrypto`'s header comment says AES-ECB is used for "3.3 / 3.4 payloads", while
`TuyaProtocolVersion` says 3.3 does not negotiate a session key. Both can be true -
3.3 encrypts with the local key and never upgrades it - but the wording has already
caused confusion once. The spec above is the authority.

## How this document is kept honest

`vectors/wire_vectors.json` holds byte-level cases whose expected values come from
`tinytuya` and Python's `hashlib`, not from either implementation here. Both test
suites replay that file. If this document and the vectors disagree, the vectors win
and the document is wrong.
