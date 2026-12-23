using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using TuyaLan.Protocol;
using Xunit;

namespace TuyaLan.Tests;

/// <summary>
/// The shared wire vectors, replayed through this implementation.
/// </summary>
/// <remarks>
/// <c>vectors/wire_vectors.json</c> holds byte-level cases whose expected values were
/// produced by tinytuya and Python's hashlib - implementations that are not this one.
/// The Kotlin suite replays the same file. If the two implementations drift, one of
/// them stops matching here, which is the whole point.
///
/// A missing file is a failure, not a skip. A test that quietly passes when it cannot
/// find its data is worse than no test.
/// </remarks>
public class WireVectorTests
{
    private static JsonElement Vectors()
    {
        var directory = new DirectoryInfo(AppContext.BaseDirectory);
        while (directory is not null)
        {
            var candidate = Path.Combine(directory.FullName, "vectors", "wire_vectors.json");
            if (File.Exists(candidate))
            {
                using var stream = File.OpenRead(candidate);
                return JsonDocument.Parse(stream).RootElement.Clone();
            }
            directory = directory.Parent;
        }

        throw new FileNotFoundException(
            $"vectors/wire_vectors.json not found above {AppContext.BaseDirectory}. " +
            "The vectors are the point of this test; a missing file is a failure.");
    }

    private static IEnumerable<JsonElement> Cases(string group)
    {
        var matching = Vectors().GetProperty("cases").EnumerateArray()
            .Where(c => c.GetProperty("group").GetString() == group)
            .ToList();
        Assert.True(matching.Count > 0, $"no '{group}' cases in the vector file");
        return matching;
    }

    private static byte[] Unhex(string hex) => Convert.FromHexString(hex);
    private static string Hex(byte[] bytes) => Convert.ToHexString(bytes).ToLowerInvariant();

    private static TuyaProtocolVersion Version(string label) => label switch
    {
        "3.3" => TuyaProtocolVersion.V33,
        "3.4" => TuyaProtocolVersion.V34,
        "3.5" => TuyaProtocolVersion.V35,
        _ => throw new ArgumentException($"unknown version {label}"),
    };

    [Fact]
    public void FramesMatchTheVectors()
    {
        foreach (var testCase in Cases("frame"))
        {
            var iv = testCase.TryGetProperty("iv_hex", out var ivElement)
                ? Unhex(ivElement.GetString()!)
                : null;

            var frame = TuyaFrameCodec.Pack(
                Version(testCase.GetProperty("protocol").GetString()!),
                System.Text.Encoding.ASCII.GetBytes(testCase.GetProperty("key").GetString()!),
                testCase.GetProperty("seq").GetUInt32(),
                testCase.GetProperty("cmd").GetUInt32(),
                Unhex(testCase.GetProperty("payload_hex").GetString()!),
                returnCode: null,
                iv: iv,
                headerMode: VersionHeaderMode.InsideCiphertext);

            Assert.True(
                testCase.GetProperty("expect_frame_hex").GetString() == Hex(frame),
                $"frame for '{testCase.GetProperty("name").GetString()}' does not match: " +
                $"expected {testCase.GetProperty("expect_frame_hex").GetString()}, got {Hex(frame)}");
        }
    }

    [Fact]
    public void CryptoPrimitivesMatchTheVectors()
    {
        foreach (var testCase in Cases("crypto"))
        {
            var name = testCase.GetProperty("name").GetString();
            switch (testCase.GetProperty("operation").GetString())
            {
                case "aes_ecb_encrypt":
                    Assert.Equal(
                        testCase.GetProperty("expect_ciphertext_hex").GetString(),
                        Hex(TuyaCrypto.AesEcbEncrypt(
                            System.Text.Encoding.ASCII.GetBytes(testCase.GetProperty("key").GetString()!),
                            Unhex(testCase.GetProperty("plaintext_hex").GetString()!),
                            testCase.GetProperty("pad").GetBoolean())));
                    break;

                case "aes_ecb_decrypt":
                    Assert.Equal(
                        testCase.GetProperty("expect_plaintext_hex").GetString(),
                        Hex(TuyaCrypto.AesEcbDecrypt(
                            System.Text.Encoding.ASCII.GetBytes(testCase.GetProperty("key").GetString()!),
                            Unhex(testCase.GetProperty("ciphertext_hex").GetString()!),
                            testCase.GetProperty("pad").GetBoolean())));
                    break;

                case "md5":
                    Assert.Equal(
                        testCase.GetProperty("expect_hex").GetString(),
                        Hex(TuyaCrypto.Md5(Unhex(testCase.GetProperty("input_hex").GetString()!))));
                    break;

                case "hmac_sha256":
                    Assert.Equal(
                        testCase.GetProperty("expect_hex").GetString(),
                        Hex(TuyaCrypto.HmacSha256(
                            System.Text.Encoding.ASCII.GetBytes(testCase.GetProperty("key").GetString()!),
                            Unhex(testCase.GetProperty("input_hex").GetString()!))));
                    break;

                default:
                    Assert.Fail($"unknown operation in '{name}'");
                    break;
            }
        }
    }

    [Fact]
    public void SessionKeysMatchTheVectors()
    {
        foreach (var testCase in Cases("session"))
        {
            var name = testCase.GetProperty("name").GetString();
            var session = new TuyaSession(
                Version(testCase.GetProperty("protocol").GetString()!),
                System.Text.Encoding.ASCII.GetBytes(testCase.GetProperty("key").GetString()!));

            // DeriveSessionKey returns the key; it does not install it.
            var derived = session.DeriveSessionKey(
                Unhex(testCase.GetProperty("client_nonce_hex").GetString()!),
                Unhex(testCase.GetProperty("device_nonce_hex").GetString()!));

            Assert.True(
                testCase.GetProperty("expect_session_key_hex").GetString() == Hex(derived),
                $"session key for '{name}' does not match");
        }
    }

    [Fact]
    public void FramesRoundTripBackToTheirPayload()
    {
        foreach (var testCase in Cases("roundtrip"))
        {
            var message = TuyaFrameCodec.Unpack(
                Version(testCase.GetProperty("protocol").GetString()!),
                System.Text.Encoding.ASCII.GetBytes(testCase.GetProperty("key").GetString()!),
                Unhex(testCase.GetProperty("frame_hex").GetString()!),
                RetcodePolicy.Auto,
                VersionHeaderMode.InsideCiphertext);

            var name = testCase.GetProperty("name").GetString();
            Assert.Equal(testCase.GetProperty("expect_seq").GetUInt32(), message.SequenceNumber);
            Assert.Equal(testCase.GetProperty("expect_cmd").GetUInt32(), message.Command);
            Assert.True(
                testCase.GetProperty("expect_payload_hex").GetString() == Hex(message.Payload),
                $"payload for '{name}' does not match");

            var expectedReturnCode = testCase.TryGetProperty("expect_return_code", out var rc) &&
                                     rc.ValueKind != JsonValueKind.Null
                ? rc.GetUInt32()
                : (uint?)null;
            Assert.Equal(expectedReturnCode, message.ReturnCode);
        }
    }

    [Fact]
    public void MalformedFramesAreRejected()
    {
        foreach (var testCase in Cases("malformed"))
        {
            var name = testCase.GetProperty("name").GetString();
            // Only the two exception types the codec is allowed to throw count as a
            // rejection. Catching Exception would let an index-out-of-range - the
            // frame being read past its end because a bound check was removed -
            // masquerade as validation, which is exactly the bug this test is for.
            var rejected = false;
            try
            {
                TuyaFrameCodec.Unpack(
                    Version(testCase.GetProperty("protocol").GetString()!),
                    System.Text.Encoding.ASCII.GetBytes(testCase.GetProperty("key").GetString()!),
                    Unhex(testCase.GetProperty("frame_hex").GetString()!));
            }
            catch (TuyaProtocolException)
            {
                rejected = true;
            }
            catch (TuyaCryptoException)
            {
                rejected = true;
            }

            // Both directions. A file of only-must-reject cases cannot tell a strict
            // decoder from one that rejects everything.
            Assert.Equal(testCase.GetProperty("expect_rejected").GetBoolean(), rejected);
        }
    }
}
