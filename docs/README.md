# Documentation

| file | what is in it |
|---|---|
| [01-protocol-3.5.md](01-protocol-3.5.md) | the wire format: frames, crypto, handshake, payload bodies for each protocol version |
| [02-csharp-guide.md](02-csharp-guide.md) | using the .NET client |
| [03-android-guide.md](03-android-guide.md) | using the Kotlin client on Android |
| [04-cloud-api.md](04-cloud-api.md) | the Tuya Cloud API: signing, endpoints, regions |
| [../vectors/wire_vectors.json](../vectors/wire_vectors.json) | known-answer vectors, replayed by both SDKs in CI |
| [06-device-console.md](06-device-console.md) | the test console: web page, REST API, `--try` |
| [07-publishing.md](07-publishing.md) | releasing to NuGet and Maven Central |

Start with the guide for your language, and keep
[01-protocol-3.5.md](01-protocol-3.5.md) open when something behaves oddly — most
surprises are a firmware disagreement described there.
