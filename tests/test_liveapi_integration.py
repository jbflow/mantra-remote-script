"""Smoke tests showing the Live mock used the way the remote script uses Live."""
import json
from pathlib import Path

import pytest

Live = pytest.importorskip("Live")

from handlers import execute_batch  # noqa: E402

# Envelopes the engine's template core produces for the Phase C gate commands.
CORE_INTENTS = json.loads((Path(__file__).parent / 'fixtures' / 'core_intents.json').read_text())


@pytest.fixture
def gate(song, named_track):
    """A session with Bass (selected) and Lead, plus the app, for replaying core intents."""
    bass = named_track('Bass')
    lead = named_track('Lead')
    song.view.selected_track = bass
    return {'song': song, 'app': Live.Application.get_application(), 'bass': bass, 'lead': lead}


def _replay(gate, utterance):
    case = next(c for c in CORE_INTENTS['cases'] if c['utterance'] == utterance)
    [result] = execute_batch([dict(case['envelope'], id=utterance)], gate['song'], gate['app'])
    assert result['status'] == 'ok', result
    return result


@pytest.mark.parametrize('utterance', [c['utterance'] for c in CORE_INTENTS['cases']])
def test_every_core_intent_is_handled_by_the_remote_script(gate, utterance):
    _replay(gate, utterance)


def test_core_tempo_and_transport_reach_live(gate):
    song = gate['song']
    _replay(gate, 'set tempo to 120')
    assert song.tempo == 120
    _replay(gate, 'tempo 128')
    assert song.tempo == 128
    _replay(gate, 'play')
    assert song.is_playing
    _replay(gate, 'stop')
    assert not song.is_playing


def test_core_mute_select_and_arm_reach_live(gate):
    bass, lead = gate['bass'], gate['lead']
    _replay(gate, 'mute bass')
    assert bass.mute
    _replay(gate, 'unmute bass')
    assert not bass.mute
    _replay(gate, 'mute it')
    assert bass.mute
    _replay(gate, 'select lead')
    assert gate['song'].view.selected_track == lead
    _replay(gate, 'arm lead')
    assert lead.arm
    _replay(gate, 'disarm lead')
    assert not lead.arm


def test_timer_matches_how_the_remote_script_creates_it():
    ticks = []
    timer = Live.Base.Timer(callback=lambda: ticks.append(1), interval=20, repeat=True)
    timer.start()
    timer.tick()
    assert ticks == [1]


def test_create_track_and_load_device(mock_live_session):
    song = mock_live_session
    track = song.create_midi_track()
    browser = Live.Application.get_application().browser
    item = next(i for i in browser.instruments.children if i.name == "Operator")
    browser.load_item(item)
    assert [d.name for d in track.devices] == ["Operator"]


def test_assert_on_calls_made(mock_live_session):
    mock_live_session.tempo = 128.0
    mock_live_session.start_playing()
    assert [(r.kind, r.name) for r in Live.call_log if r.name in ("tempo", "start_playing")] == [
        ("set", "tempo"), ("call", "start_playing")]
