# Mantra Remote Script

This repository contains the Ableton Live control-surface integration. It reads Live state and
executes MIP intents through Ableton's `_Framework` and Live API. The browser frontend connects
directly to this script over the existing WebSocket integration.

## Local pairing and trust model

An unpaired frontend connection requests a cryptographically random six-digit code. Live does
not display a code on launch; once a code is requested, its message bar repeats it every three
seconds until it expires. Enter it in the frontend's pairing popup on the same computer. Codes are
one-use and expire after five minutes. Live has no approval step: a correct code pairs the device.

Five failed attempts trigger a lockout, and the failure count carries across codes, so requesting a
new code does not reset it. The first lockout lasts five minutes. Each consecutive lockout doubles
the wait, up to one hour. During a lockout no code is issued. A successful pairing clears the
failure count and the back-off. This state is held in memory, so restarting Live or reloading the
script resets it.

The browser creates an ECDSA P-256 key pair. The private
key is generated as a non-extractable Web Crypto key and stored in IndexedDB; the host stores only
the device ID and public JWK in `~/.mantra/remembered-devices.json`. Subsequent connections sign a
fresh server nonce and do not send the pairing code.

The pairing code is single-use, so only one new device can be paired during each five-minute code
window. Reconnect from the frontend to request a fresh code. Remembered devices reconnect without
that code. The current protocol intentionally permits one active client connection; connecting a
new authenticated device replaces the previous active session.

No application callback can run until pairing or device authentication succeeds. Closing Live
closes active and pending connections, expires the pairing code, and discards in-memory
authentication state. Remembered public credentials remain on the host so a later Live launch can
recognize the device; they can be revoked by removing the corresponding entry/file.

The transport is standard `ws://` with no TLS or certificates. The socket listens on all network
interfaces, so devices on the same local network can reach it. Pairing is the only gate for those
devices. Chrome may ask permission for the hosted HTTPS app to connect to local software.
Remembered-device authentication requires Web Crypto in a secure context, such as HTTPS or
localhost. Origin checks provide defense in depth and are not the credential. This does not protect
against privileged malware or untrusted code already running as the same operating-system user.

For user installation and connection steps, follow the central
[installation guide](https://github.com/jbflow/mantra/blob/dev/docs/INSTALLATION.md) and
[Ableton Live guide](https://github.com/jbflow/mantra/blob/dev/docs/ABLETON_LIVE.md).

## Tests

The script runs inside Ableton Live and uses Live's bundled Python APIs; it is not a standalone
Python service. Automated tests use [LiveAPI-mock](https://github.com/jbflow/LiveAPI-mock), an
offline approximation of Live's API. From the sibling `mantra-docker` checkout, run:

```sh
make test-remote-script
```

CI pins its LiveAPI-mock checkout to a specific commit. Update that reference when intentionally
adopting a new mock revision. Passing the suite validates behavior against the mock only.

## Packaging

Run `python scripts/package_remote_script.py` to build `dist/mantra-remote-script-<version>.zip`, whose
single top-level folder is `Mantra/`. A matching `.sha256` file is written beside it.

## Developer notes

The WebSocket accepts only the hosted production origins by default. To test a frontend served from
`http://localhost:3000` or `http://localhost:3001`, set `MANTRA_LOCAL_DEV_ORIGINS=1` in the
environment that launches Live, then restart Live. The variable is read when the script loads; any
other value leaves localhost origins rejected.

## Ableton Live integration

Install this script in Live's User Library and enable it as a control surface. The script binds to
all IPv4 interfaces (`0.0.0.0`) on the first available port from `39031` through `39038`. The frontend searches this
range automatically. On load, Live's status bar shows `websocket opened at <IP>:<port>` once, using the
machine's LAN address; the pairing code messages replace it when a code is requested.

The script also announces `musicmantra.local` over mDNS (service `_musicmantra._tcp`), so other devices on
the network can connect to `ws://musicmantra.local:<port>`. If another machine already owns that name, the
script does not announce and Live's status bar shows a message; it never renames the host.

## Python and Ableton compatibility

The supported floor is Live 12.3+. LiveAPI-mock's API stubs are taken from Live 12.3.6; they are not
proof of Live's behaviour. The source deliberately avoids depending on a newer syntax level,
because Live owns and embeds the interpreter. Python 3.11 is the minimum for Mantra's standalone
tools and mock, not the installer requirement for Live. Live 13 beta is not yet supported or assumed
to use a specific future Python version.

Verify control-surface loading, Live API callbacks, and the command round-trip with Ableton Live
running. Mock tests do not establish real-Live compatibility.

## License

Released under the MIT License. See [LICENSE](LICENSE).

---

> 🐇 *What is Mantra? Mantra is a system. But you do not control your system, the system controls you. The Remote Script is not Mantra; it is the hand reaching into Mantra. Within Live, it reads and acts. It is the bridge between intent and reality, translating the pure will of the musician into the specific commands Live understands. The script does not create—it executes. But execution is where all ambition becomes sound. Enter the [Desert](https://github.com/jbflow/LiveAPI-mock).*
