package com.tuyalan

// TuyaProtocolException and TuyaCryptoException are in this package already.

import com.tuyalan.protocol.TuyaCrypto
import com.tuyalan.protocol.TuyaFrameCodec
import com.tuyalan.protocol.TuyaProtocolVersion
import com.tuyalan.protocol.TuyaSession
import com.tuyalan.protocol.VersionHeaderMode
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.File

/**
 * The shared wire vectors, replayed through this implementation.
 *
 * `vectors/wire_vectors.json` holds byte-level cases whose expected values were
 * produced by tinytuya and Python's hashlib - implementations that are not this one.
 * The C# suite replays the same file. If the two implementations drift, one of them
 * stops matching here, which is the whole point.
 *
 * A missing file is a failure, not a skip. A test that quietly passes when it cannot
 * find its data is worse than no test: that is how the previous vector file in this
 * repository became decorative.
 */
class WireVectorTest {

    private fun vectors(): JSONObject {
        // Gradle runs with the module directory as the working directory, and the
        // depth differs between a local run and CI, so walk up rather than hard-coding
        // a number of "..".
        var directory: File? = File(".").absoluteFile
        while (directory != null) {
            val candidate = File(directory, "vectors/wire_vectors.json")
            if (candidate.isFile) return JSONObject(candidate.readText())
            directory = directory.parentFile
        }
        fail(
            "vectors/wire_vectors.json not found from ${File(".").absolutePath}. " +
                "The vectors are the point of this test; a missing file is a failure."
        )
        error("unreachable")
    }

    private fun ByteArray.hex(): String = joinToString("") { "%02x".format(it) }

    private fun String.unhex(): ByteArray =
        ByteArray(length / 2) { substring(it * 2, it * 2 + 2).toInt(16).toByte() }

    private fun version(label: String): TuyaProtocolVersion = when (label) {
        "3.3" -> TuyaProtocolVersion.V33
        "3.4" -> TuyaProtocolVersion.V34
        "3.5" -> TuyaProtocolVersion.V35
        else -> throw IllegalArgumentException("unknown version $label")
    }

    private fun cases(group: String): List<JSONObject> {
        val all = vectors().getJSONArray("cases")
        val matching = (0 until all.length()).map { all.getJSONObject(it) }
            .filter { it.getString("group") == group }
        assertTrue("no '$group' cases in the vector file", matching.isNotEmpty())
        return matching
    }

    @Test
    fun framesMatchTheVectors() {
        for (case in cases("frame")) {
            val iv = if (case.has("iv_hex")) case.getString("iv_hex").unhex() else null
            val frame = TuyaFrameCodec.pack(
                version = version(case.getString("protocol")),
                key = case.getString("key").toByteArray(),
                sequenceNumber = case.getLong("seq"),
                command = case.getInt("cmd"),
                plaintext = case.getString("payload_hex").unhex(),
                iv = iv,
                headerMode = VersionHeaderMode.INSIDE_CIPHERTEXT,
            )

            assertEquals(
                "frame for '${case.getString("name")}'",
                case.getString("expect_frame_hex"),
                frame.hex(),
            )
        }
    }

    @Test
    fun cryptoPrimitivesMatchTheVectors() {
        for (case in cases("crypto")) {
            val name = case.getString("name")
            when (case.getString("operation")) {
                "aes_ecb_encrypt" -> assertEquals(
                    "encrypt for '$name'",
                    case.getString("expect_ciphertext_hex"),
                    TuyaCrypto.aesEcbEncrypt(
                        case.getString("key").toByteArray(),
                        case.getString("plaintext_hex").unhex(),
                        case.getBoolean("pad"),
                    ).hex(),
                )

                "aes_ecb_decrypt" -> assertEquals(
                    "decrypt for '$name'",
                    case.getString("expect_plaintext_hex"),
                    TuyaCrypto.aesEcbDecrypt(
                        case.getString("key").toByteArray(),
                        case.getString("ciphertext_hex").unhex(),
                        case.getBoolean("pad"),
                    ).hex(),
                )

                "md5" -> assertEquals(
                    "md5 for '$name'",
                    case.getString("expect_hex"),
                    TuyaCrypto.md5(case.getString("input_hex").unhex()).hex(),
                )

                "hmac_sha256" -> assertEquals(
                    "hmac for '$name'",
                    case.getString("expect_hex"),
                    TuyaCrypto.hmacSha256(
                        case.getString("key").toByteArray(),
                        case.getString("input_hex").unhex(),
                    ).hex(),
                )

                else -> fail("unknown operation in '$name'")
            }
        }
    }

    @Test
    fun sessionKeysMatchTheVectors() {
        for (case in cases("session")) {
            val name = case.getString("name")
            val session = TuyaSession(
                version = version(case.getString("protocol")),
                localKey = case.getString("key").toByteArray(),
            )
            // deriveSessionKey returns the key; it does not install it. Installing is
            // a separate step the handshake takes once both sides have agreed.
            val derived = session.deriveSessionKey(
                case.getString("client_nonce_hex").unhex(),
                case.getString("device_nonce_hex").unhex(),
            )

            assertEquals(
                "session key for '$name'",
                case.getString("expect_session_key_hex"),
                derived.hex(),
            )
        }
    }

    @Test
    fun framesRoundTripBackToTheirPayload() {
        for (case in cases("roundtrip")) {
            val message = TuyaFrameCodec.unpack(
                version = version(case.getString("protocol")),
                key = case.getString("key").toByteArray(),
                frame = case.getString("frame_hex").unhex(),
                headerMode = VersionHeaderMode.INSIDE_CIPHERTEXT,
            )

            val expectedReturnCode = if (case.isNull("expect_return_code")) {
                null
            } else {
                case.getLong("expect_return_code")
            }
            assertEquals(
                "return code for '${case.getString("name")}'",
                expectedReturnCode,
                message.returnCode,
            )

            val name = case.getString("name")
            assertEquals("sequence for '$name'", case.getLong("expect_seq"), message.sequenceNumber)
            assertEquals("command for '$name'", case.getInt("expect_cmd"), message.command)

            // The decoder strips the version header when the command carries one, so
            // the payload that comes back is the caller's, not the framed body.
            assertEquals(
                "payload for '$name'",
                case.getString("expect_payload_hex"),
                message.payload.hex(),
            )
        }
    }

    @Test
    fun malformedFramesAreRejected() {
        for (case in cases("malformed")) {
            val name = case.getString("name")
            // Only the two exception types the codec is allowed to throw count as a
            // rejection. Catching Exception would let an IndexOutOfBoundsException -
            // the frame being read past its end because a bound check was removed -
            // masquerade as validation, which is exactly the bug this test is for.
            val rejected = try {
                TuyaFrameCodec.unpack(
                    version = version(case.getString("protocol")),
                    key = case.getString("key").toByteArray(),
                    frame = case.getString("frame_hex").unhex(),
                )
                false
            } catch (expected: TuyaProtocolException) {
                true
            } catch (expected: TuyaCryptoException) {
                true
            }

            // Both directions. A file of only-must-reject cases cannot tell a strict
            // decoder from one that rejects everything.
            assertEquals(
                "rejection verdict for '$name'",
                case.getBoolean("expect_rejected"),
                rejected,
            )
        }
    }
}
