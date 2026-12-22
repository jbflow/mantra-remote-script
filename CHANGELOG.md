# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.1] - 2026-12-22

### Added
- `scripts/package_remote_script.py` builds the `Mantra/` release zip and its `.sha256` file.
- Release workflow: a push to `dev` (alpha; moves to `main` at 1.0.0) with a new `version.py` version creates the `v<version>` tag and a GitHub Release, using the matching CHANGELOG section as notes.
- Install smoke test: the packaged zip is unpacked and imported with LiveAPI-mock in CI.

### Fixed
- Pairing back-off persists across code windows. Failed attempts are counted across codes, so a new code cannot reset a lockout. Each consecutive lockout doubles the wait (five minutes, capped at one hour), and a successful pairing clears it.
- WebSocket origin check accepts only `https://mantra.taoflowaudio.com`, `https://mantra-dev.taoflowaudio.com`, and `http://localhost:3000` or `3001`. Loopback addresses on other ports and suffix-attack domains are rejected.

### Changed
- README pairing section describes the six-digit popup flow and the lockout back-off. The supported Live floor is documented as 12.3+ (was 12.3.6).

## [0.4.0] - 2026-12-21

### Changed
- Pairing codes are six digits (was four), valid for five minutes (was 30 seconds), and allow five failed attempts per code.
- After the attempt limit the code is cleared and stays locked until its window ends.
- The host waits for the pairing response for the full code lifetime, not a 30-second cap.
- The pairing code is shown in Ableton Live's status bar every 3 seconds until it expires (was every second).

## [0.3.0] - 2026-12-21

### Added
- `version.py` with `__version__` (script version) and `PROTOCOL_VERSION` (currently 2).
- The `auth_challenge` message reports the script and protocol versions so clients can check compatibility before pairing.
- Routing and cue point handlers (Sprint 3).

### Fixed
- The MIP examples contract test is skipped when the examples folder is not beside the repository, instead of failing.

## [0.2.0-alpha.1] - 2026-12-20

### Added
- Mixer domain with increase, decrease and set for volume, pan and sends.
- `create_scene`, `create_clip` and `move_device` structure handlers.
- Core intents are sent over the Remote Script socket and replayed against LiveAPI-mock for the Phase C gate.

### Changed
- Demand-driven device pairing is preserved independently of intents.
- Mixer sends match by letter or return track name.

### Removed
- Dead code from the `feat/ws` work.

## [0.1.0-alpha.1] - 2026-12-13

### Added
- JSON protocol over a WebSocket server, replacing the TLKBCK base.
- Secure localhost connections with device pairing.
- WebSocket hardening: exact origins, localhost bind, frame and handshake limits.
- Transport, structure and performance MIP handlers, plus device and performance MIP execution tests.
- Ableton session state reporting and session catalogue synchronisation.
- Execution of selected clips, scenes and MIDI notes.
- GitHub Actions CI with the generated Live mock.

### Removed
- SysEx and MakeConfig.
