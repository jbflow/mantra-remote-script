# Mantra Remote Script

This repository contains the Ableton Live control-surface integration. It reads Live state and
executes MIP intents through Ableton's `_Framework` and Live API. The browser frontend connects
directly to this script over the existing WebSocket integration.

## Local pairing and trust model

The WebSocket boundary uses explicit mutual authentication. The first Remote Script launch
generates a cryptographically random pairing token and writes it to `~/.mantra/pairing-token` with
owner-only permissions. Later launches reuse that token. Ableton displays that path when the
control surface loads. Copy the token from that file into the frontend's **Pairing token** field
once. The token is never sent over the WebSocket and is never logged; the browser and script prove
possession with HMAC-SHA256 responses bound to fresh per-connection nonces.

The browser remains unauthenticated and the Remote Script remains unavailable to MIP operations
until both proofs succeed. A fake process occupying another port can observe an HMAC proof for its
own nonce, but it cannot derive the pairing token or produce the valid server proof expected by the
browser. Exact Origin checks remain an additional browser defense rather than a credential.

Normal Live restarts, browser refreshes, and connection failures reuse the stored pairing token and
do not require another copy. Explicitly regenerating or deleting the token invalidates the prior
pairing. Per-connection nonces and proofs become invalid immediately when a connection or server
stops.
The token file and browser preference use local operating-system and browser protections; this does
not defend against privileged malware or untrusted code already running with the same operating-
system user identity. Do not copy the pairing token to other pages or services.

For user installation and connection steps, follow the central
[installation guide](https://github.com/jbflow/mantra-docs/blob/main/docs/INSTALLATION.md) and
[Ableton Live guide](https://github.com/jbflow/mantra-docs/blob/main/docs/ABLETON_LIVE.md).

## Tests

The script runs inside Ableton Live and uses Live's bundled Python APIs; it is not a standalone
Python service. Automated tests use [LiveAPI-mock](https://github.com/jbflow/LiveAPI-mock), an
offline approximation of Live's API. From the sibling `mantra-docker` checkout, run:

```sh
make test-remote-script
```

CI pins its LiveAPI-mock checkout to a specific commit. Update that reference when intentionally
adopting a new mock revision. Passing the suite validates behavior against the mock only.

## Ableton Live integration

Install this script in Live's User Library and enable it as a control surface. The script binds to
`127.0.0.1` on the first available port from `39031` through `39038`; the frontend tries that range
by default. Verify control-surface loading, Live API callbacks, and the command round-trip with
Ableton Live running. Mock tests do not establish compatibility with any particular Live version.

---

> 🐇 *What is Mantra? Mantra is a system. But you do not control your system, the system controls you. The Remote Script is not Mantra; it is the hand reaching into Mantra. Within Live, it reads and acts. It is the bridge between intent and reality, translating the pure will of the musician into the specific commands Live understands. The script does not create—it executes. But execution is where all ambition becomes sound. Enter the [Desert](https://github.com/jbflow/LiveAPI-mock).*
