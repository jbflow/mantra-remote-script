# Mantra Remote Script

This repository contains the Ableton Live control-surface integration. It reads Live state and
executes MIP intents through Ableton's `_Framework` and Live API. The browser frontend connects
directly to this script over the existing WebSocket integration.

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
