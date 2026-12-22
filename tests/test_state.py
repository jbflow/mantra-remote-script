"""State snapshot: what build_state reports about the current Ableton session."""
import sys
import importlib.util
import json
import types
from contextlib import nullcontext
from pathlib import Path

import pytest

Live = pytest.importorskip("Live")

sys.path.insert(0, str(Path(__file__).parent.parent))
from State import EntityIds, StatePublisher, build_state  # noqa: E402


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


def test_selected_scene_and_detail_clip_are_resolved_by_identity(song, named_track):
    song.create_scene(-1)
    track = named_track('Bass')
    track.clip_slots[0].create_clip(4)
    song.view.selected_scene = song.scenes[0]
    song.view.detail_clip = track.clip_slots[0].clip
    ids = EntityIds()
    app = Live.Application.get_application()
    state = build_state(song, app, ids)
    by_id = {entity['id']: entity for entity in state['entities']}
    assert by_id[state['selected_scene_id']]['type'] == 'scene'
    assert by_id[state['selected_clip_id']]['type'] == 'clip'
    song.view.detail_clip = None
    assert build_state(song, app, ids)['selected_clip_id'] is None


def test_return_tracks_and_master(song):
    song.create_return_track()

    application = Live.Application.get_application()
    state = build_state(song, application)

    assert state['return_tracks'] == [{'index': 0, 'name': song.return_tracks[0].name}]
    assert state['master'] == {'volume': song.master_track.mixer_device.volume.display_value}


def test_arrangement_clips_are_not_read_on_group_return_or_master_tracks(song, named_track, monkeypatch):
    group = named_track('Group')
    group._update('is_foldable', True)
    normal = named_track('Audio', midi=False)
    song.create_return_track()
    clip = Live.Clip.Clip(name='Arrangement', is_audio_clip=True)
    normal._update('arrangement_clips', Live.Base.Vector([clip]))
    original = Live.Track.Track.arrangement_clips

    def arrangement_clips(track):
        if track in (group, song.return_tracks[0], song.master_track):
            raise RuntimeError('Main, Group and Return Tracks have no arrangement clips')
        return original.__get__(track)

    monkeypatch.setattr(Live.Track.Track, 'arrangement_clips', property(arrangement_clips))
    state = build_state(song, Live.Application.get_application())
    assert any(entity['name'] == 'Arrangement' and entity['location'] == 'arrangement'
               for entity in state['entities'])
    assert {entity['name'] for entity in state['entities'] if entity['type'] == 'track'} >= {
        'Group', 'Audio', song.return_tracks[0].name, song.master_track.name
    }


def test_entities_preserve_identity_and_parent_relationships(song, named_track, add_parameter):
    song.create_scene(-1).name = 'Intro'
    track = named_track('Drums')
    device = track.insert_device('Compressor')
    track.view._update('selected_device', device)
    add_parameter(device, 'Attack', 0, 100, 5)
    track.clip_slots[0].create_clip(4)
    track.clip_slots[0].clip.name = 'Verse'
    cue = Live.Song.CuePoint(name='Drop')
    song._update('cue_points', Live.Base.Vector([cue]))
    ids = EntityIds()
    app = Live.Application.get_application()
    state = build_state(song, app, ids)
    entities = state['entities']

    def entity(kind, name):
        return next(e for e in entities if e['type'] == kind and e['name'] == name)

    scene = entity('scene', 'Intro')
    track_entity = entity('track', 'Drums')
    device_entity = entity('device', 'Compressor')
    parameter = entity('parameter', 'Attack')
    slot = next(e for e in entities if e['type'] == 'clip_slot' and e['parent_id'] == track_entity['id'])
    clip = entity('clip', 'Verse')
    assert track_entity['parent_id'] == scene['parent_id'] == entity('cue_point', 'Drop')['parent_id'] == state['session_id']
    assert device_entity['parent_id'] == track_entity['id']
    assert parameter['parent_id'] == device_entity['id']
    assert slot['scene_id'] == scene['id']
    assert clip['parent_id'] == slot['id']
    assert clip['kind'] == 'midi'
    assert state['selected_track_id'] == track_entity['id']
    assert state['selected_device_id'] == device_entity['id']

    track.name = 'Renamed'
    device.name = 'Glue'
    cue.name = 'Break'
    renamed = build_state(song, app, ids)
    by_id = {entity['id']: entity for entity in renamed['entities']}
    assert by_id[track_entity['id']]['name'] == 'Renamed'
    assert by_id[device_entity['id']]['name'] == 'Glue'
    assert by_id[entity('cue_point', 'Drop')['id']]['name'] == 'Break'
    track.delete_device(0)
    after_delete = build_state(song, app, ids)
    assert device_entity['id'] not in {e['id'] for e in after_delete['entities']}
    assert parameter['id'] not in {e['id'] for e in after_delete['entities']}
    assert after_delete['selected_device_id'] is None
    assert after_delete['selected_device'] is None
    replacement = track.insert_device('Glue')
    replacement_state = build_state(song, app, ids)
    assert next(e['id'] for e in replacement_state['entities'] if e['type'] == 'device' and e['name'] == replacement.name) != device_entity['id']


def test_nested_devices_and_arrangement_clips_are_catalogued(song, named_track):
    track = named_track('Bass')
    nested = Live.Device.Device(name='Nested', class_name='NestedDevice')
    nested._update('parameters', Live.Device.ATimeableValueVector([]))
    chain = Live.Chain.Chain(name='Chain')
    chain._update('devices', Live.Base.Vector([nested]))
    rack = Live.RackDevice.RackDevice(name='Rack', class_name='RackDevice', can_have_chains=True)
    rack._update('parameters', Live.Device.ATimeableValueVector([]))
    rack._update('chains', Live.Base.Vector([chain]))
    track._update('devices', Live.Base.Vector([rack]))
    clip = Live.Clip.Clip(name='Arrangement', is_midi_clip=True)
    track._update('arrangement_clips', Live.Base.Vector([clip]))
    entities = build_state(song, Live.Application.get_application())['entities']
    by_name = {e['name']: e for e in entities}
    assert by_name['Chain']['parent_id'] == by_name['Rack']['id']
    assert by_name['Nested']['parent_id'] == by_name['Chain']['id']
    assert by_name['Arrangement']['parent_id'] == by_name['Bass']['id']
    assert by_name['Arrangement']['location'] == 'arrangement'


def test_group_tracks_take_lanes_and_deleted_selection(song, named_track):
    child = named_track('Child')
    group = named_track('Group')
    group._update('is_foldable', True)
    child._update('is_grouped', True)
    child._update('group_track', group)
    take = Live.TakeLane.TakeLane(name='Take 1')
    clip = Live.Clip.Clip(name='Take Clip', is_midi_clip=True)
    take._update('arrangement_clips', Live.Base.Vector([clip]))
    child._update('take_lanes', Live.Base.Vector([take]))
    song.view._update('selected_track', child)
    ids = EntityIds()
    app = Live.Application.get_application()
    before = build_state(song, app, ids)
    by_name = {e['name']: e for e in before['entities']}
    assert by_name['Child']['parent_id'] == by_name['Group']['id']
    assert by_name['Child']['group_id'] == by_name['Group']['id']
    assert by_name['Group']['is_group'] is True
    assert by_name['Take 1']['parent_id'] == by_name['Child']['id']
    assert by_name['Take Clip']['parent_id'] == by_name['Take 1']['id']
    assert by_name['Take Clip']['location'] == 'arrangement'
    assert before['visible_track_ids'] == [by_name['Child']['id'], by_name['Group']['id']]
    song.delete_track(0)
    song.view._update('selected_track', child)
    after = build_state(song, app, ids)
    assert after['selected_track'] is None
    assert after['selected_track_id'] is None
    assert not {'Take 1', 'Take Clip'} & {e['name'] for e in after['entities']}


def test_clip_playback_and_cue_movement_publish_changes(song, named_track):
    song.create_scene(-1)
    song.create_scene(-1)
    track = named_track('Drums')
    for slot in track.clip_slots[:2]:
        slot.create_clip(4)
    cue = Live.Song.CuePoint(name='Drop', time=8.0)
    song._update('cue_points', Live.Base.Vector([cue]))
    messages = []
    publisher = StatePublisher(lambda: song, Live.Application.get_application,
                               lambda message: messages.append(json.loads(message)) or True)
    track.clip_slots[0].fire()
    publisher.publish()
    assert song.is_playing
    track.clip_slots[1].fire()
    publisher.publish()
    assert len(messages) == 2
    slots = [e for e in messages[-1]['state']['entities'] if e['type'] == 'clip_slot']
    assert [slot['is_playing'] for slot in slots[:2]] == [False, True]
    cue._update('time', 12.5)
    publisher.publish()
    assert len(messages) == 3
    assert next(e for e in messages[-1]['state']['entities'] if e['type'] == 'cue_point')['time'] == 12.5
    publisher.close()


def test_browser_catalogue_is_cached_and_refreshed(song, monkeypatch):
    app = Live.Application.get_application()
    browser = app.browser
    messages = []
    publisher = StatePublisher(lambda: song, lambda: app,
                               lambda message: messages.append(json.loads(message)) or True)
    children = Live.Browser.BrowserItem.children.fget
    reads = []

    def counted_children(item):
        reads.append(item)
        return children(item)

    monkeypatch.setattr(Live.Browser.BrowserItem, 'children', property(counted_children))
    publisher.publish()
    first = messages[-1]['state']
    operator = next(e for e in first['entities'] if e['type'] == 'browser_item' and e['name'] == 'Operator')
    parent = next(e for e in first['entities'] if e['id'] == operator['parent_id'])
    assert parent['name'] == 'Instruments'
    assert operator['is_loadable'] and operator['is_device'] and operator['uri']
    count = len(reads)
    publisher.publish()
    assert len(reads) == count
    assert len(messages) == 1
    from Live._behaviors import add_browser_item
    add_browser_item(browser, 'instruments', 'New Synth')
    browser._notify('full_refresh')
    publisher.publish()
    refreshed = messages[-1]['state']
    assert len(reads) > count
    assert next(e for e in refreshed['entities'] if e['name'] == 'Operator')['id'] == operator['id']
    assert any(e['type'] == 'browser_item' and e['name'] == 'New Synth' for e in refreshed['entities'])
    folder = browser.instruments
    folder._update('children', Live.Browser.BrowserItemVector(
        [item for item in folder.children if item.name != 'New Synth']))
    browser._notify('full_refresh')
    publisher.publish()
    assert not any(e['name'] == 'New Synth' for e in messages[-1]['state']['entities'])
    publisher.close()


def test_nonfinite_values_are_valid_json_and_snapshot_errors_invalidate(song, named_track):
    track = named_track('Bass')
    track.mixer_device.volume.display_value = float('-inf')
    messages = []
    publisher = StatePublisher(lambda: song, Live.Application.get_application,
                               lambda message: messages.append(json.loads(message)) or True)
    publisher.publish()
    assert messages[-1]['state']['tracks'][0]['volume'] == '-inf'
    publisher.song = lambda: (_ for _ in ()).throw(RuntimeError('Live unavailable'))
    publisher.publish()
    assert messages[-1] == {'type': 'state', 'state': None}
    publisher.song = lambda: song
    publisher.publish()
    assert messages[-1]['state']['tracks'][0]['name'] == 'Bass'


def test_unavailable_display_values_do_not_invalidate_state_and_recover(song, named_track, add_parameter, monkeypatch, caplog):
    track = named_track('Bass')
    parameter = add_parameter(track.insert_device('Compressor'), 'Threshold', 0, 100, 5)
    unavailable = {id(parameter), id(track.mixer_device.volume), id(song.master_track.mixer_device.volume)}
    original = Live.DeviceParameter.DeviceParameter.display_value

    def read_display_value(item):
        if id(item) in unavailable:
            raise RuntimeError('Invalid display value')
        return original.__get__(item)

    monkeypatch.setattr(Live.DeviceParameter.DeviceParameter, 'display_value', property(read_display_value))
    messages = []
    publisher = StatePublisher(lambda: song, Live.Application.get_application,
                               lambda message: messages.append(json.loads(message)) or True)
    assert publisher.publish()
    state = messages[-1]['state']
    entity = next(e for e in state['entities'] if e['type'] == 'parameter' and e['name'] == 'Threshold')
    assert entity['value'] == 5 and entity['display_value'] is None
    assert state['tracks'][0]['volume'] is None
    assert state['master']['volume'] is None
    assert publisher.publish(force=True)
    assert len([r for r in caplog.records if 'Display value unavailable' in r.message]) == 3

    unavailable.clear()
    assert publisher.publish()
    recovered = messages[-1]['state']
    assert next(e for e in recovered['entities'] if e['id'] == entity['id'])['display_value'] == 5
    assert recovered['tracks'][0]['volume'] is not None
    assert recovered['master']['volume'] is not None
    publisher.close()


def test_unexpected_display_value_errors_still_invalidate_state(song, named_track, monkeypatch):
    named_track('Bass')

    def fail(_parameter):
        raise RuntimeError('Live unavailable')

    monkeypatch.setattr(Live.DeviceParameter.DeviceParameter, 'display_value', property(fail))
    messages = []
    publisher = StatePublisher(lambda: song, Live.Application.get_application,
                               lambda message: messages.append(json.loads(message)) or True)
    assert not publisher.publish()
    assert messages[-1] == {'type': 'state', 'state': None}
    publisher.close()


def test_mock_timer_publishes_independent_live_changes(song, named_track, monkeypatch):
    shown = []
    package = types.ModuleType('mantra_test')
    package.__path__ = [str(Path(__file__).parent.parent)]
    framework = types.ModuleType('_Framework')
    surface_module = types.ModuleType('_Framework.ControlSurface')

    class ControlSurface:
        def __init__(self, *args, **kwargs):
            pass

        def component_guard(self):
            return nullcontext()

        def song(self):
            return song

        def application(self):
            return Live.Application.get_application()

        def disconnect(self):
            pass

        def show_message(self, message):
            shown.append(message)

    class FakeSocket:
        def __init__(
            self,
            instance,
            on_message,
            on_connect_callback=None,
            pairing_notification_callback=None,
        ):
            self.connection = None
            self.bound_port = None
            self.on_connect = on_connect_callback
            self.sent = []

        def start(self):
            pass

        def send_message(self, message):
            self.sent.append(json.loads(message))
            return True

        def disconnect(self):
            self.connection = None

        def refresh_pairing_notification(self):
            pass

    surface_module.ControlSurface = ControlSurface
    monkeypatch.setitem(sys.modules, 'mantra_test', package)
    monkeypatch.setitem(sys.modules, '_Framework', framework)
    monkeypatch.setitem(sys.modules, '_Framework.ControlSurface', surface_module)
    spec = importlib.util.spec_from_file_location('mantra_test.Mantra', Path(package.__path__[0]) / 'Mantra.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'Socket', FakeSocket)
    monkeypatch.setattr(module, 'lan_ip_address', lambda: '192.168.1.20')
    script = module.Mantra(None)
    script.socket.bound_port = 39031
    script.socket.connection = object()
    script.socket.on_connect(script.socket.connection)
    script.check_queue.tick()
    script.check_queue.tick()
    assert shown == ['websocket opened at 192.168.1.20:39031']
    assert script.socket.sent[-1]['state']['tracks'] == []
    script.check_state.tick()
    assert len(script.socket.sent) == 1

    track = named_track('Drums')
    scene = song.create_scene(-1)
    scene.name = 'Intro'
    device = track.insert_device('Compressor')
    slot = track.clip_slots[0]
    slot.create_clip(4)
    slot.clip.name = 'Verse'
    cue = Live.Song.CuePoint(name='Drop')
    song._update('cue_points', Live.Base.Vector([cue]))
    script.check_state.tick()
    created = script.socket.sent[-1]['state']
    assert {'Drums', 'Intro', 'Compressor', 'Verse', 'Drop'} <= {e['name'] for e in created['entities']}

    track.name = 'Kit'
    device.name = 'Glue'
    slot.clip.name = 'Fill'
    cue.name = 'Break'
    scene.name = 'Chorus'
    script.check_state.tick()
    renamed = script.socket.sent[-1]['state']
    assert {'Kit', 'Glue', 'Fill', 'Break', 'Chorus'} <= {e['name'] for e in renamed['entities']}
    assert 'Verse' not in {e['name'] for e in renamed['entities']}

    device.parameters[0].value = 0.5
    script.check_state.tick()
    changed = script.socket.sent[-1]['state']
    device_entity = next(e for e in changed['entities'] if e['type'] == 'device' and e['name'] == 'Glue')
    assert next(e for e in changed['entities'] if e['type'] == 'parameter' and e['parent_id'] == device_entity['id'])['value'] == 0.5

    slot.delete_clip()
    track.delete_device(0)
    song._update('cue_points', Live.Base.Vector([]))
    song.delete_scene(0)
    song.delete_track(0)
    script.check_state.tick()
    deleted = script.socket.sent[-1]['state']
    assert not {'Kit', 'Glue', 'Fill', 'Break', 'Chorus'} & {e['name'] for e in deleted['entities']}
    count = len(script.socket.sent)
    script.check_state.tick()
    assert len(script.socket.sent) == count
    old_connection = script.socket.connection
    script.socket_callback('old command', old_connection)
    script.socket.connection = object()
    from Live._behaviors import add_browser_item
    add_browser_item(Live.Application.get_application().browser, 'instruments', 'Reconnect Synth')
    script.check_state.tick()
    assert any(e['name'] == 'Reconnect Synth' for e in script.socket.sent[-1]['state']['entities'])
    script.socket_callback('new command', script.socket.connection)
    handled = []
    monkeypatch.setattr(script, '_handle_message', handled.append)
    script.check_queue.tick()
    assert handled == ['new command']
    script.disconnect()
