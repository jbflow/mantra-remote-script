"""Focused coverage for the MIP v0.3 execution surface."""
import pytest

Live = pytest.importorskip('Live')


def _result(run, domain, action, **fields):
    result = run(domain, action, **fields)
    assert result['id'] == 'e1'
    return result


def test_locator_operations_only_claim_runtime_changes(song, run):
    cue = Live.Song.CuePoint(name='Drop', time=8)
    song._update('cue_points', Live.Base.Vector([cue]))
    assert _result(run, 'transport', 'rename_locator', cue_name='Drop',
                   name='Break')['status'] == 'ok'
    assert _result(run, 'transport', 'locate_cue',
                   cue_name='Break')['status'] == 'error'

    created = _result(run, 'transport', 'create_locator', time=12, name='Outro')
    deleted = _result(run, 'transport', 'delete_locator', cue_name='Break')
    assert created['status'] == deleted['status'] == 'error'


def test_expanded_track_controls_and_device_duplication(song, ok, run, named_track):
    track = named_track('Bass')
    device = track.insert_device('Compressor')
    ok('structure', 'set_track_monitoring', target={'track_name': 'Bass'}, state='off')
    assert track.current_monitoring_state == 2
    ok('structure', 'set_track_routing', target={'track_name': 'Bass'},
       output='Master')
    assert track.current_output_routing == 'Master'
    ok('structure', 'set_track_visibility', target={'track_name': 'Bass'},
       visible=False)
    assert track.view.is_collapsed
    ok('structure', 'duplicate_device', target={'track_name': 'Bass'},
       device_name=device.name)
    assert [item.name for item in track.devices] == ['Compressor', 'Compressor']


@pytest.mark.parametrize('action', [
    'move_track', 'group_tracks', 'move_device', 'move_chain',
    'duplicate_chain', 'delete_chain', 'move_scene',
])
def test_live_unsupported_structure_actions_are_errors(song, run, action):
    result = _result(run, 'structure', action)
    assert result['status'] == 'error'
    assert 'unsupported' in result['details']['message']


def test_clip_creation_movement_and_properties(song, ok, run, named_track):
    song.create_scene(-1)
    song.create_scene(-1)
    track = named_track('Keys')
    ok('structure', 'create_clip', target={'track_name': 'Keys'},
       destination={'location': 'session', 'scene_index': 0}, length=4, name='Verse')
    clip = track.clip_slots[0].clip
    assert clip.name == 'Verse'
    ok('structure', 'set_clip_properties', target={
        'track_name': 'Keys', 'clip_name': 'Verse',
    }, name='Chorus', muted=True, looping=False)
    assert (clip.name, clip.muted, clip.looping) == ('Chorus', True, False)
    moved = _result(run, 'structure', 'move_clip', target={
        'track_name': 'Keys', 'clip_name': 'Chorus',
    }, destination={'track': {'track_name': 'Keys'}, 'scene_index': 1})
    assert moved['status'] == 'error'
    assert track.clip_slots[0].clip.name == 'Chorus'
    assert not track.clip_slots[1].has_clip


def test_scene_creation_uses_destination(song, ok):
    first = song.create_scene(-1)
    first.name = 'First'
    ok('structure', 'create_scene', destination={
        'scene_name': 'First', 'placement': 'after',
    }, name='Second')
    assert [scene.name for scene in song.scenes] == ['First', 'Second']


def test_stop_actions_and_unavailable_recording_are_explicit(song, ok, run, named_track):
    track = named_track('Drums')
    scene = song.create_scene(-1)
    track.clip_slots[0].create_clip(4).fire()
    ok('performance', 'stop_clip', target={'track_name': 'Drums'}, clip_name=1)
    assert not track.clip_slots[0].clip.is_playing
    track.clip_slots[0].clip.fire()
    ok('performance', 'stop_scene', scene_name=1)
    track.clip_slots[0].delete_clip()
    result = _result(run, 'performance', 'record_clip',
                     target={'track_name': 'Drums'}, clip_slot=1)
    assert result['status'] == 'error'
    assert 'can record' in result['details']['message']
    ok('performance', 'stop_all_clips')


def test_browser_navigation_search_selection_and_load(song, ok):
    ok('browser', 'navigate', path='Instruments')
    selected = ok('browser', 'search', query='Operator')
    assert selected['details']['name'] == 'Operator'
    assert ok('browser', 'back')['details']['name'] == 'Instruments'
    assert ok('browser', 'select', item='Reverb')['details']['is_loadable']
    assert ok('browser', 'navigate', path='Instruments/Operator')['details']['name'] == 'Operator'
    track = song.create_midi_track()
    song.view.selected_track = track
    ok('browser', 'load', item='Operator')
    assert track.devices[-1].name == 'Operator'


def test_rack_and_macro_runtime_limitations_are_not_reported_as_success(song, run, named_track):
    track = named_track('Keys')
    result = _result(run, 'structure', 'create_rack', target={'track_name': 'Keys'},
                     kind='instrument')
    assert result['status'] == 'error'
    assert 'did not expose a rack' in result['details']['message']

    rack = Live.RackDevice.RackDevice(name='Manual Rack', class_name='Rack', can_have_chains=True)
    track._update('devices', Live.Base.Vector([rack]))
    result = _result(run, 'structure', 'set_macro', target={'track_name': 'Keys'},
                     device_name='Manual Rack', macro_index=0, value=0.5)
    assert result['status'] == 'error'
