# Tuya LAN protocol 3.5 — wire format reference

This is the specification this SDK implements, written from the public
reverse-engineering record rather than from any Tuya SDK. Most of it is checkable
against `tools/reference_impl.py`, which implements the same rules and produces
the vectors in `docs/05-test-vectors.md` - but not all of it. That script decides
return codes the way tinytuya does, which is not the way either SDK here does, so
it is a check on the frame maths and not on the decoder's behaviour. Where the
three disagree the section says so.

Sources: the TinyTuya `PROTOCOL.md` and its `message_helper` / `header` /
`command_types` modules, the `localtuya` and `tuya-local` Home Assistant
integrations, and the protocol notes in the tinytuya discussion thread
"Protocol notes #260".

### How much each claim is worth

Every statement here carries one of four weights, and the difference matters:

- **AGREED** - the Kotlin implementation, the C# implementation and tinytuya all
  do the same thing. Safe to build on.
- **OBSERVED** - seen on one device or in one library, not corroborated. It may be
  firmware-specific. Treat it as a hint, not a rule.
- **DISAGREED** - the implementations differ. Not a fact about the protocol, a
  fact about this repository. Worth knowing before you copy one of them.
- **UNKNOWN** - not established by anything we have. Do not guess from this page.

An earlier revision of this page stated several OBSERVED things as if they were
AGREED, and one worked example that no implementation produced. The weights exist
so that cannot happen quietly again.

## 1. Versions at a glance

| Version | Handshake | Frame | Payload crypto | Integrity | Version header |
|---|---|---|---|---|---|
| 3.3 | none* | `0x000055AA` | AES-128-ECB, static local key | CRC-32 | 15 bytes |
| 3.4 | 3-message session key | `0x000055AA` | AES-128-ECB, session key | HMAC-SHA256 | 15 bytes, encrypted |
| **3.5** | **3-message session key** | **`0x00006699`** | **AES-128-GCM, session key** | **GCM tag** | **15 bytes, encrypted** |

\* No handshake is *required* on 3.3: the static local key works for the whole
session. tinytuya will still negotiate a session if one is offered, so "none" is a
simplification rather than a prohibition.

3.5 is not backward compatible with 3.4. **OBSERVED:** a 3.5 device refuses a
3.3/3.4 handshake, and the refusal is indistinguishable from a wrong local key.
No source in this repository proves that for every firmware, so treat it as a
reason to take the version from the discovery broadcast rather than as a fact
about the protocol.

Ports: TCP **6668** for control, UDP **6667** for encrypted announcements, UDP
**7000** for app-style discovery and 3.5 solicitation, UDP **6666** for plaintext
3.1 announcements.

## 2. The 3.5 frame

```
 offset  size  field
 ------  ----  -------------------------------------------------------------
   0      4    prefix        00 00 66 99
   4      2    reserved      00 00 (ignored on receive)
   6      4    sequence      uint32 big-endian
  10      4    command       uint32 big-endian
  14      4    length        uint32 big-endian
  18     12    iv / nonce    unique per packet
  30      n    ciphertext    payload, unpadded
 30+n    16    tag           AES-GCM authentication tag
 46+n     4    footer        00 00 99 66
```

* `length` counts from the first IV byte through the last tag byte and
  **excludes** the footer, so `length = 12 + n + 16`.
* Total frame size is `18 + length + 4`.
* The associated data authenticated (but not encrypted) by GCM is the 14 bytes
  after the prefix: `reserved(2) || sequence(4) || command(4) || length(4)`.
* The payload is not padded — GCM is a stream mode.
* The 3.5 header is 18 bytes: prefix(4) || reserved(2) || sequence(4) ||
  command(4) || length(4). The reserved field is always zero.
* All integers are big-endian.

### Return code

In a device-to-client data frame the first four decrypted bytes are usually a
big-endian return code (0 = success) followed by the JSON body. Client-to-device
frames do not carry one by default, and some firmware omits it in replies too, so
the library decides per frame, in this order:

1. If the first byte is `{` or `[`, there is no return code.
2. Otherwise, if byte 4 is `{` or `[`, there **is** one - four bytes of return code
   followed by a bare JSON body.
3. Otherwise, if a `3.x` version header appears at **offset 4**, there is one.
4. Otherwise there is **no** return code - the four bytes are kept as payload.

Step 2 is easy to miss and it matters: a reply of `00000000` followed by
`{"dps":{...}}` has a zero return code and a JSON body, and without step 2 the
decoder keeps four zero bytes glued to the front of the JSON.

The last step is the one to get right: an earlier version of this page said the
four bytes are taken as a return code by default, which would silently eat the
first four bytes of every non-JSON reply, including error strings and handshake
payloads. `RetcodePolicy.Always` / `.Never` override the guess.

One reply defeats the guess entirely: the 3.4/3.5 handshake response carries a
device nonce whose first byte is random, and some firmware prefixes it with a
return code anyway. The library accepts both shapes - 48 bytes and 52 bytes - by
length rather than by inspection.

The 3.3/3.4 frame family decides the same question differently: there the
ciphertext is always a whole number of 16-byte blocks, so a body that fits only
with a four-byte prefix must have one. That arithmetic is in the frame codec, not
here, because it depends on the block cipher.

## 3. Crypto

* Key: 16 bytes, the "local key" from the Tuya app or the cloud API.
* AES-128-GCM, 12-byte nonce, 16-byte tag.
* Every frame after the handshake uses a per-connection **session key**, not the
  static local key.

### Session key handshake

Three messages, all framed as ordinary 3.5 frames but encrypted with the
**static local key**:

1. Client → device, command `0x03` (SESS_KEY_NEG_START), payload = 16 random bytes
   (the client nonce).
2. Device → client, command `0x04` (SESS_KEY_NEG_RESP), payload =
   `device_nonce(16) || HMAC-SHA256(local_key, client_nonce)(32)`.
3. Client verifies the HMAC, then sends command `0x05` (SESS_KEY_NEG_FINISH),
   payload = `HMAC-SHA256(local_key, device_nonce)`.

Both sides then derive the same session key:

```
mixed       = client_nonce XOR device_nonce              (16 bytes)
session_key = AES-128-GCM-Encrypt(key = local_key,
                                  iv  = client_nonce[0..12],
                                  plaintext = mixed).ciphertext   (16 bytes)
```

That is: encrypt the XOR with GCM using the first 12 bytes of the client nonce as
the nonce, and keep the 16-byte ciphertext block (bytes 12..28 of the
`iv || ciphertext || tag` blob). **AGREED:** the additional authenticated data for
this one step is **empty** - not the 14-byte frame header that every other 3.5
frame uses. Getting this wrong derives a different key, and the handshake then
fails with a tag error that looks like a wrong local key. 3.4 uses the same XOR but derives the key with
AES-128-**ECB** instead, which yields a different key from the same nonces.

Handshake frames carry no version header (see below).

## 4. The 15-byte version header

Most payloads are prefixed with 15 bytes: the ASCII version label (`"3.3"`,
`"3.4"` or `"3.5"` - whichever the frame is, not always `"3.5"`) followed by 12
zero bytes. It is **inside** the encryption on 3.4 and 3.5, so it is only visible
after decryption. On 3.3 the placement is not settled - see the note below; the
library's default is inside the ciphertext, the same as 3.4.

It is **not** used for these commands:

| Command | Value | Carries version header |
|---|---|---|
| SESS_KEY_NEG_START | `0x03` | no |
| SESS_KEY_NEG_RESP | `0x04` | no |
| SESS_KEY_NEG_FINISH | `0x05` | no |
| HEART_BEAT | `0x09` | no |
| DP_QUERY | `0x0A` | no |
| DP_QUERY_NEW | `0x10` | no |
| UPDATEDPS | `0x12` | no |
| LAN_EXT_STREAM | `0x40` | no |
| CONTROL / STATUS / everything else | `0x07`, `0x08`, … | **yes** |

REQ_DEVINFO `0x25` is **not** in the exempt set, so by this rule the discovery
solicitation carries the header. Both SDKs here do that; tinytuya does not. See
section 7 - it is one of the places the three sources disagree.

**OBSERVED:** some 3.3 firmware takes the header prepended in the clear. The
`VersionHeaderMode` option exists because of that report; nothing in this
repository proves which firmware does which. **UNKNOWN:** how to tell the two
layouts apart from the bytes alone. If a 3.3 device answers with a decryption
error on a command that carries a header, try the other placement.

3.5 has no such ambiguity: the 6699 packer takes no header-placement parameter at
all, so the header is always inside the ciphertext.

`VersionHeaderMode` and `RetcodePolicy` are this library's knobs. They are not
part of the protocol. An implementation in another language needs the rule, not
the enum.

## 5. Commands

| Name | Value | Direction | Notes |
|---|---|---|---|
| CONTROL | `0x07` | client → device | set data points |
| STATUS | `0x08` | device → client | unsolicited DP report |
| HEART_BEAT | `0x09` | both | keepalive |
| DP_QUERY | `0x0A` | client → device | read data points |
| CONTROL_NEW | `0x0D` | client → device | "device22" variant of CONTROL |
| DP_QUERY_NEW | `0x10` | both | "device22" query; also a common status reply |
| UPDATEDPS | `0x12` | client → device | ask the device to refresh |
| UDP_NEW | `0x13` | broadcast | encrypted discovery on UDP 6667 |
| REQ_DEVINFO | `0x25` | client → broadcast | 3.5 solicitation on UDP 7000 |
| LAN_EXT_STREAM | `0x40` | both | gateway / sub-device operations |

"device22" devices are older units whose `gwId` is 22 characters; they want
`0x0D` and `0x10` instead of `0x07` and `0x0A`. `TuyaDeviceType.Device22` selects
those.

## 6. Data point payloads

Query (no version header):

```json
{"gwId":"eb0123456789abcdefghij","devId":"eb0123456789abcdefghij","uid":"eb0123456789abcdefghij","t":1700000000}
```

Control on 3.1-3.3 (version header prefixed before encryption):

```json
{"devId":"eb0123456789abcdefghij","uid":"eb0123456789abcdefghij","t":1700000000,"dps":{"1":true}}
```

Control on **3.4 and 3.5** uses a different body - no `devId`/`uid`, the data
points move inside `data`, and a `protocol` number is added:

```json
{"protocol":5,"t":1700000000,"data":{"dps":{"1":true}}}
```

This is not cosmetic. **OBSERVED:** one 3.5 plug answered the legacy body with
`data format error` and never changed the data point, while queries kept working -
so a wrong body looks like a dead control path rather than a rejected one.
`TuyaDeviceOptions.ProtocolNumber` / `TuyaDeviceOptions.protocolNumber` sets the
`protocol` value; it defaults to 5. **OBSERVED:** some firmware reports 4.
**UNKNOWN:** whether the value is per-device, per-firmware or per-category. Read it
from the device if it offers one.
A device that cannot use a control frame usually says so in a short plain-text
reply rather than failing silently, so both clients now raise
`TuyaProtocolException` when a control reply is an error string.

A status reply is either a bare `{"dps":{...}}` or a wrapper
`{"devId":"...","t":...,"data":{"dps":{...}}}`; some gateways double-encode the
wrapper as a JSON string. Sub-devices behind a gateway add `cid`.

## 7. Discovery

Announcement payload (JSON, before encryption):

```json
{"ip":"192.168.1.42","gwId":"eb0123456789abcdefghij","active":2,"ablilty":0,
 "encrypt":true,"productKey":"keydeadbeef12345","version":"3.5","token":true,"wf_cfg":true}
```

The `ablilty` misspelling is what the firmware actually sends.

* 3.1: plaintext JSON broadcast on UDP 6666.
* 3.3+: the JSON encrypted with AES-128-ECB under the public discovery key, on
  UDP 6667.
* 3.5: the same JSON inside a normal `0x00006699` GCM frame, keyed with the
  discovery key, on UDP 6667.

The discovery key is public by design — it protects the advertisement, never
control:

```
discovery_key = MD5("yGAdlopoPVldABfn") = 6c1ec8e2bb9bb59ab50b0daf649b410a
```

Newer 3.5 firmware does not broadcast at all. Instead the client sends

```json
{"from":"app","ip":"<client ip>"}
```

as a GCM frame under the discovery key to the subnet broadcast address on **UDP
7000**, and the device replies directly to the client on port 7000.

The command is `0x00000025` (REQ_DEVINFO) and the reply comes back on the same
command. **DISAGREED:** the sequence number. Both SDKs here send **1**, hardcoded
rather than counted because there is no session to count against; tinytuya sends
**0**. Since a device answers both, the field appears not to be checked - but the
document cannot call it AGREED when two of three sources disagree.

**DISAGREED:** whether the solicitation carries the 15-byte version header. Both
SDKs here prepend it (REQ_DEVINFO is not in the exempt set); tinytuya does not.
Again a device answers either way, so this is a compatibility question, not a
protocol rule - and the one place where copying tinytuya would break our code.

**UNKNOWN:** the IV the device uses for its reply. The client reads it from the
frame, so the reply is self-describing and the solicitation need not be.

**UNKNOWN:** the discovery frames are the least certain part of this document.
Neither SDK builds the 3.5 announcement frame in a test, so nothing here is
pinned by a vector. If discovery breaks, start by capturing the broadcast and
comparing it with `tools/reference_impl.py`.

## 8. Worked example

Local key `"0123456789abcdef"`, nonce `"0123456789ab"`, command CONTROL, sequence
7.

**Read this first:** the body below is the 3.1-3.3 shape. A 3.4/3.5 device expects
the `{"protocol":5,...,"data":{...}}` body from section 6 instead, and has been
observed rejecting this one with `data format error`. The frame here pins the
*framing* - header, length, AAD, tag - which is identical whatever the body. The
frame a real 3.5 device accepts is at the end of this section.

Payload
`{"devId":"eb0123456789abcdefghij","t":1700000000,"dps":{"1":true}}` (66 bytes).

CONTROL is **not** in the no-version-header set, so the 15-byte header
`"3.5"` followed by 12 zero bytes is prepended to the plaintext before encryption.
That makes the plaintext 81 bytes, the ciphertext 81 bytes, and the length field
`12 + 81 + 16 = 109 = 0x6d`:

```
00006699 0000 00000007 00000007 0000006d
         ^^^^ ^^^^^^^^ ^^^^^^^^ ^^^^^^^^
         |    |        |        +-- length 109 = 12 + 81 + 16
         |    |        +----------- command 0x07 CONTROL
         |    +-------------------- sequence 7
         +------------------------- reserved
303132333435363738396162          <- 12-byte IV, ASCII "0123456789ab"
516c38fb2e602d89030377e484daa388
  b4ec131e23df673946fa134046a0e8ba
  cecf993fbaedebbb644faec7b918feab
  00939a4237e843f353d886385f2487b9
  189591b12b13fdc466bb000d2b9f2af9
  99
                                   ^ 81-byte ciphertext
                                     (15-byte version header + 66-byte payload)
a134657804d53382f36628f48e2d438c  <- 16-byte GCM tag
00009966                            <- footer
```

Concatenated, that is the 131-byte frame asserted by both test suites:

```
00006699000000000007000000070000006d303132333435363738396162516c38fb2e602d89030377e4
84daa388b4ec131e23df673946fa134046a0e8bacecf993fbaedebbb644faec7b918feab00939a4237e8
43f353d886385f2487b9189591b12b13fdc466bb000d2b9f2af999a134657804d53382f36628f48e2d43
8c00009966
```

The exact bytes, including the tag, are in `tools/test_vectors.json` and are
asserted by both test suites.

### The body a 3.5 device actually accepts

Same key, same nonce, same command and sequence, with the section 6 body
`{"protocol":5,"t":1700000000,"data":{"dps":{"1":true}}}` (55 bytes). The plaintext is 70 bytes, so the length field is
`12 + 70 + 16 = 98 = 0x62` and the frame is 124 bytes:

```
00006699000000000007000000070000006630313233343536373839616262420dfb1d4e1889030377e4
84daa3f39688761348cb376c10f0121f1bb0e1bbd7dbda25b9bdbee8301af890e141a4a50ed58f146cfb
4eb8418cc67b4d2eccb70bd3dbb67b5ce39b2ae472989dfcec9b12b2c29306f08bf04f9100009966
```

Both frames are valid 3.5 frames. They differ only in what a device will do with
them, which is the distinction that matters and the one this page got wrong
before.

## 9. Reference frames for 3.3 / 3.4

Kept for context because the same library talks to those devices:

```
3.3/3.4:  000055aa | seq(4) | cmd(4) | length(4) | [retcode(4)] | ciphertext | trailer | 0000aa55
```

* Header is 16 bytes; the whole frame is `16 + length`. **AGREED** across Kotlin,
  C# and tinytuya.
* `length` counts everything after the length field, including the trailer.
  **AGREED.**
* Trailer is CRC-32 + footer (8 bytes) on 3.3, HMAC-SHA256 + footer (36 bytes) on
  3.4. **AGREED.**
* **3.3:** the CRC-32 (IEEE, zlib polynomial) covers the frame from the prefix up
  to the start of the CRC. **AGREED.**
* **3.4:** the HMAC-SHA256 covers the frame from the prefix up to the start of the
  tag. Its key is **whatever key the payload was encrypted with** - after the
  handshake that is the session key, and the static local key only before it.
  **AGREED**, and the one fact a second implementation is most likely to get
  wrong: use the active key, not a hardcoded local key.

  The 3.4 vector in `docs/05-test-vectors.md` is sealed with the **local** key,
  because it exercises the codec without a handshake. It is a codec test, not a
  frame a 3.4 device would accept after connecting. The rule above is the runtime
  one; the vector is the unit one; they are not in conflict but they are not the
  same thing either.
* The return code, when present, sits in the clear between the length field and
  the ciphertext. **AGREED.**
* Payloads are PKCS#7 padded AES-128-ECB. **AGREED.**

### How 3.3/3.4 decides whether a return code is present

Not by sniffing the first byte. On this frame family the ciphertext is always a
whole number of 16-byte blocks, so the decoder tries both shapes and keeps the one
that lands on a block boundary:

- body length divisible by 16, and `body - 4` not divisible by 16: no return code
- `body - 4` divisible by 16, and body not: a 4-byte return code
- both divisible: a return code is assumed absent
- neither: also assumed absent, and the frame is passed on to be decrypted

That last line is what the code does, not what it ought to do. A frame whose body
fits neither shape is not rejected at this point; it fails later, when the cipher
complains about the length. Worth knowing when reading a confusing padding error
on a 3.3/3.4 device.

**AGREED** between the Kotlin and C# codecs. tinytuya does not do this - it always
consumes four bytes on the device path - which is why a frame that both SDKs read
correctly can confuse it, and vice versa. If a 3.3/3.4 reply decodes to garbage in
one implementation and not the other, this is the first thing to check.

## 10. Which vector file is authoritative

Two exist on this branch, and that is one too many. Be clear about which is which:

| file | generated by | status |
|---|---|---|
| `tools/test_vectors.json` | `tools/reference_impl.py --emit-vectors`, in this repository | current; matches `docs/05-test-vectors.md` |
| `vectors/wire_vectors.json` | `tinytuya` and Python's `hashlib`, outside this repository | proposed replacement |

The second has a weaker provenance claim in one sense - it was produced by a
script rather than by the repository's own reference implementation - and a
stronger one in another: `tools/reference_impl.py` is code in this repository,
written by the same author as the two SDKs, so a mistake in its understanding of
the protocol would appear in the vectors as though it were truth. tinytuya is
written by other people and deployed against real devices by a large user base.

Until one file has a consumer in CI, neither enforces anything. The plan is that
`vectors/wire_vectors.json` becomes the single file, that both test suites read
it, and that `tools/test_vectors.json` is deleted rather than left to drift
alongside it.

## 11. What this document does not cover

* Zigbee sub-device specifics beyond the `cid` field.
* `LAN_EXT_STREAM` sub-protocols for gateways.
* Device provisioning (AP config / token bind).
* IR blaster and other category-specific DP encodings — those are payload-level
  conventions, not protocol-level.
