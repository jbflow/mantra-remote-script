# Mantra Remote Script

This repository contains the Ableton Live control-surface integration. It reads Live state and
executes MIP intents through Ableton's `_Framework` and Live API. The browser frontend connects
directly to this script over the existing WebSocket integration.

## Testing

The automated tests use [LiveAPI-mock](https://github.com/jbflow/LiveAPI-mock/blob/main/README.md),
an offline mock of Live's Python API. From the sibling `mantra-docker` checkout, run:

```sh
make test-remote-script
```

This suite validates behavior against the mock; it is not a substitute for testing inside Ableton
Live. CI pins its LiveAPI-mock checkout to a specific commit; update that reference when adopting
a new mock revision. The proposed central Mantra developer guide will document the full pipeline and manual
integration boundary after its GitHub repository is created.

## Ableton Live integration

Install this script in Live's User Library and enable it as a control surface. The frontend tries
ports 39031 through 39038 by default. Real control-surface behavior, Live API callbacks, and
WebSocket communication must be verified with Ableton Live running.

---

> 🐇 *What is Mantra? Mantra is a system. But you do not control your system, the system controls you. The Remote Script is not Mantra; it is the hand reaching into Mantra. Within Live, it reads and acts. It is the bridge between intent and reality, translating the pure will of the musician into the specific commands Live understands. The script does not create—it executes. But execution is where all ambition becomes sound. Enter the [Desert](https://github.com/jbflow/LiveAPI-mock).*
