"""State snapshot: what build_state reports about the current Ableton session."""
import sys
from pathlib import Path

import pytest

Live = pytest.importorskip("Live")

sys.path.insert(0, str(Path(__file__).parent.parent))
from State import build_state  # noqa: E402


def test_empty_session(song):
    application = Live.Application.get_application()
    state = build_state(song, application)
    assert state['tracks'] == []
    assert state['return_tracks'] == []
    assert state['scenes'] == []
    assert state['selected_track'] is None
    assert state['selected_device'] is None
    assert state['tempo'] == song.tempo
    assert state['time_signature'] == '4/4'
    assert state['is_playing'] is False
    assert state['record_mode'] is False
    assert state['loop'] is False


def test_track_flags_devices_and_clips(song, named_track):
    song.create_scene(-1)
    drums = named_track('Drums')
    drums.mute = True
    drums.solo = True
    drums.arm = True
    drums.insert_device('Compressor')
    drums.clip_slots[0].create_clip(4)
    drums.clip_slots[0].clip.name = 'Verse'

    application = Live.Application.get_application()
    state = build_state(song, application)

    assert state['tracks'] == [{
        'index': 0,
        'name': 'Drums',
        'mute': True,
        'solo': True,
        'arm': True,
        'volume': drums.mixer_device.volume.display_value,
        'devices': ['Compressor'],
        'clips': ['Verse'] + [None] * (len(drums.clip_slots) - 1),
    }]


def test_selection_scenes_and_transport(song, named_track):
    bass = named_track('Bass')
    song.view.selected_track = bass
    bass.insert_device('EQ Eight')
    bass.view._update('selected_device', bass.devices[0])
    song.create_scene(-1)
    song.tracks[0].name = 'Bass'
    song.scenes[0].name = 'Intro'
    song.tempo = 128.0
    song.signature_numerator = 3
    song.signature_denominator = 4
    song.start_playing()
    song.record_mode = True
    song.loop = True

    application = Live.Application.get_application()
    state = build_state(song, application)

    assert state['scenes'] == [{'index': 0, 'name': 'Intro'}]
    assert state['selected_track'] == 'Bass'
    assert state['selected_device'] == 'EQ Eight'
    assert state['tempo'] == 128.0
    assert state['time_signature'] == '3/4'
    assert state['is_playing'] is True
    assert state['record_mode'] is True
    assert state['loop'] is True


def test_return_tracks_and_master(song):
    song.create_return_track()

    application = Live.Application.get_application()
    state = build_state(song, application)

    assert state['return_tracks'] == [{'index': 0, 'name': song.return_tracks[0].name}]
    assert state['master'] == {'volume': song.master_track.mixer_device.volume.display_value}
