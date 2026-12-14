"""Build and publish the Ableton session snapshot on Live's main thread."""

import json
import math
import uuid
from collections import deque

try:
    from .Targets import BROWSER_ALL
except ImportError:
    from Targets import BROWSER_ALL

try:
    from .Logging import logger
except ImportError:
    import logging
    logger = logging.getLogger("mantra")


class EntityIds:
    """IDs remain stable while a Live object is present in consecutive snapshots."""

    def __init__(self):
        self._ids = {}
        self._seen = set()
        self._browser_ids = {}
        self._browser_seen = set()
        self.unavailable_display_values = set()

    def begin(self):
        self._seen = set()

    def get(self, obj, kind):
        key = self.key(obj, kind)
        return self._get(key, obj)

    def key(self, obj, kind):
        pointer = getattr(obj, '_live_ptr', None)
        return (kind, 'live', pointer) if pointer else (kind, 'python', id(obj))

    def _get(self, key, obj):
        self._seen.add(key)
        if key not in self._ids:
            self._ids[key] = (uuid.uuid4().hex, obj)
        return self._ids[key][0]

    def browser_item(self, item, parent_id):
        uri = item.uri
        key = ('browser_item', parent_id, uri) if uri else self.key(item, 'browser_item')
        self._browser_seen.add(key)
        if key not in self._browser_ids:
            self._browser_ids[key] = (uuid.uuid4().hex, None if uri else item)
        return self._browser_ids[key][0]

    def begin_browser(self):
        self._browser_seen = set()

    def finish_browser(self):
        self._browser_ids = {key: value for key, value in self._browser_ids.items()
                             if key in self._browser_seen}

    def existing(self, obj, kind):
        key = self.key(obj, kind)
        return self._ids[key][0] if key in self._seen else None

    def finish(self):
        self._ids = {key: value for key, value in self._ids.items() if key in self._seen}
        self.unavailable_display_values.intersection_update(self._seen)


def build_state(song, application, ids=None, browser_cache=None):
    """Return one complete snapshot; legacy fields remain available to the parser."""
    ids = ids if ids is not None else EntityIds()
    ids.begin()
    session_id = ids.get(song, 'session')
    entities = []

    def number(value):
        return value if math.isfinite(value) else str(value)

    def display_value(parameter):
        key = ids.key(parameter, 'parameter')
        try:
            value = parameter.display_value
        except RuntimeError as error:
            if str(error) != 'Invalid display value':
                raise
            if key not in ids.unavailable_display_values:
                logger.warning("Display value unavailable for parameter %s: %s", parameter.name, error)
                ids.unavailable_display_values.add(key)
            return None
        ids.unavailable_display_values.discard(key)
        return number(value)

    def readable(obj, name, default=None):
        try:
            return getattr(obj, name, default)
        except (AttributeError, RuntimeError):
            return default

    def add(obj, entity_type, name, parent_id, index, **fields):
        entity_id = ids.get(obj, entity_type)
        entities.append(dict(id=entity_id, type=entity_type, name=name, parent_id=parent_id,
                             index=index, **fields))
        return entity_id

    scene_ids = [
        add(scene, 'scene', scene.name, session_id, index)
        for index, scene in enumerate(song.scenes)
    ]
    for index, cue in enumerate(song.cue_points):
        add(cue, 'cue_point', cue.name, session_id, index, time=number(cue.time))

    if browser_cache is None:
        browser_cache = {}
    if browser_cache.get('dirty', True) or browser_cache.get('session_id') != session_id:
        browser = application.browser
        roots = []
        for attr in BROWSER_ALL + ('colors',):
            item = getattr(browser, attr, None)
            if item is not None:
                roots.extend(item if attr in ('user_folders', 'colors') else [item])
        browser_entities = []
        ids.begin_browser()
        pending = deque((item, session_id, index) for index, item in enumerate(roots))
        while pending:
            item, parent_id, index = pending.popleft()
            entity_id = ids.browser_item(item, parent_id)
            browser_entities.append(dict(
                id=entity_id, type='browser_item', name=item.name, parent_id=parent_id, index=index,
                uri=item.uri, is_folder=bool(item.is_folder), is_loadable=bool(item.is_loadable),
                is_device=bool(item.is_device)))
            pending.extend((child, entity_id, child_index) for child_index, child in enumerate(item.children))
        ids.finish_browser()
        browser_cache.update(entities=browser_entities, session_id=session_id, dirty=False)
    entities.extend(browser_cache['entities'])

    def add_parameters(parameters, device_id):
        for index, parameter in enumerate(parameters):
            add(parameter, 'parameter', parameter.name, device_id, index,
                value=number(parameter.value), display_value=display_value(parameter),
                is_quantized=bool(parameter.is_quantized))

    def add_devices(devices, parent_id):
        for index, device in enumerate(devices):
            device_id = add(device, 'device', device.name, parent_id, index, kind=device.class_name)
            add_parameters(device.parameters, device_id)
            if device.can_have_chains:
                for chain_index, chain in enumerate(device.chains):
                    chain_id = add(chain, 'chain', chain.name, device_id, chain_index)
                    add_devices(chain.devices, chain_id)

    def add_clip(clip, parent_id, index, location):
        kind = 'midi' if clip.is_midi_clip else 'audio' if clip.is_audio_clip else 'unknown'
        selected_note_ids = []
        if clip is song.view.detail_clip and kind == 'midi':
            selected_note_ids = [str(note.note_id) for note in clip.get_selected_notes_extended()]
        add(clip, 'clip', clip.name, parent_id, index, kind=kind, location=location,
            is_playing=bool(clip.is_playing), is_triggered=bool(clip.is_triggered),
            selected_note_ids=selected_note_ids)

    def add_track(track, index, kind):
        group_id = ids.existing(track.group_track, 'track') if track.is_grouped else None
        track_id = add(track, 'track', track.name, group_id or session_id, index, kind=kind,
                       group_id=group_id, is_group=bool(track.is_foldable),
                       monitoring_state=int(readable(track, 'current_monitoring_state', -1))
                       if kind not in ('return', 'master') else None,
                       input_routing=readable(track, 'current_input_routing'),
                       input_sub_routing=readable(track, 'current_input_sub_routing'),
                       output_routing=readable(track, 'current_output_routing'),
                       output_sub_routing=readable(track, 'current_output_sub_routing'),
                       is_collapsed=bool(readable(track.view, 'is_collapsed', False)))
        mixer = track.mixer_device
        mixer_id = add(mixer, 'device', 'Mixer', track_id, -1, kind='mixer')
        add_parameters([mixer.volume, mixer.panning] + list(mixer.sends), mixer_id)
        add_devices(track.devices, track_id)
        for slot_index, slot in enumerate(track.clip_slots):
            slot_id = add(slot, 'clip_slot', 'Clip Slot %d' % (slot_index + 1),
                          track_id, slot_index, has_clip=bool(slot.has_clip),
                          scene_id=scene_ids[slot_index] if slot_index < len(scene_ids) else None,
                          is_playing=bool(slot.is_playing), is_triggered=bool(slot.is_triggered))
            if slot.has_clip:
                add_clip(slot.clip, slot_id, slot_index, 'session')
        if kind not in ('return', 'master') and not track.is_foldable:
            for clip_index, clip in enumerate(track.arrangement_clips):
                add_clip(clip, track_id, clip_index, 'arrangement')
        for lane_index, lane in enumerate(track.take_lanes):
            lane_id = add(lane, 'take_lane', lane.name, track_id, lane_index)
            for clip_index, clip in enumerate(lane.arrangement_clips):
                add_clip(clip, lane_id, clip_index, 'arrangement')
        return track_id

    tracks = []
    for track in list(song.tracks) + list(song.return_tracks) + [song.master_track]:
        ids.get(track, 'track')
    for index, track in enumerate(song.tracks):
        kind = 'midi' if track.has_midi_input else 'audio' if track.has_audio_input else 'other'
        add_track(track, index, kind)
        tracks.append({
            'index': index,
            'name': track.name,
            'mute': bool(track.mute),
            'solo': bool(track.solo),
            'arm': bool(track.arm),
            'volume': display_value(track.mixer_device.volume),
            'devices': [device.name for device in track.devices],
            'clips': [slot.clip.name if slot.has_clip else None for slot in track.clip_slots],
        })

    for index, track in enumerate(song.return_tracks):
        add_track(track, index, 'return')
    add_track(song.master_track, 0, 'master')

    visible_track_ids = [ids.existing(track, 'track') for track in song.visible_tracks]
    if any(track_id is None for track_id in visible_track_ids):
        raise ValueError('Visible track is missing from the session catalogue')

    selected_track = song.view.selected_track
    selected_track_id = ids.existing(selected_track, 'track') if selected_track is not None else None
    selected_track_name = selected_track.name if selected_track_id else None
    selected_device = selected_track.view.selected_device if selected_track_id else None
    selected_device_id = ids.existing(selected_device, 'device') if selected_device is not None else None
    by_id = {entity['id']: entity for entity in entities if entity['type'] != 'browser_item'}
    ancestor = by_id.get(selected_device_id)
    while ancestor and ancestor['id'] != selected_track_id:
        ancestor = by_id.get(ancestor['parent_id'])
    if ancestor is None:
        selected_device_id = None
    selected_device_name = selected_device.name if selected_device_id else None
    selected_chain = song.view.selected_chain if selected_track_id else None
    selected_chain_id = ids.existing(selected_chain, 'chain') if selected_chain is not None else None
    state = {
        'session_id': session_id,
        'entities': entities,
        'visible_track_ids': visible_track_ids,
        'tracks': tracks,
        'return_tracks': [{'index': index, 'name': track.name}
                          for index, track in enumerate(song.return_tracks)],
        'master': {'volume': display_value(song.master_track.mixer_device.volume)},
        'scenes': [{'index': index, 'name': scene.name} for index, scene in enumerate(song.scenes)],
        'selected_track': selected_track_name,
        'selected_device': selected_device_name,
        'selected_track_id': selected_track_id,
        'selected_device_id': selected_device_id,
        'selected_chain_id': selected_chain_id,
        'selected_chain': selected_chain.name if selected_chain_id else None,
        'selected_scene_id': ids.existing(song.view.selected_scene, 'scene')
        if song.view.selected_scene is not None else None,
        'selected_clip_slot_id': ids.existing(song.view.highlighted_clip_slot, 'clip_slot')
        if song.view.highlighted_clip_slot is not None else None,
        'selected_clip_id': ids.existing(song.view.detail_clip, 'clip')
        if song.view.detail_clip is not None else None,
        'tempo': song.tempo,
        'time_signature': '%d/%d' % (song.signature_numerator, song.signature_denominator),
        'is_playing': bool(song.is_playing),
        'record_mode': bool(song.record_mode),
        'loop': bool(song.loop),
    }
    ids.finish()
    return state


class StatePublisher:
    def __init__(self, song, application, send):
        self.song = song
        self.application = application
        self.send = send
        self.ids = EntityIds()
        self.last_state = None
        self.invalidated = False
        self.browser_cache = {}
        self.browser = None

    def invalidate_browser(self):
        self.browser_cache['dirty'] = True

    def close(self):
        if self.browser is not None:
            self.browser.remove_full_refresh_listener(self.invalidate_browser)
            self.browser = None

    def publish(self, force=False):
        try:
            application = self.application()
            if self.browser is None:
                browser = application.browser
                browser.add_full_refresh_listener(self.invalidate_browser)
                self.browser = browser
            state = build_state(self.song(), application, self.ids, self.browser_cache)
        except Exception:
            if force or not self.invalidated:
                logger.exception('Error building session state')
            self.last_state = None
            if force or not self.invalidated:
                self.invalidated = bool(self.send(json.dumps({'type': 'state', 'state': None})))
            return False
        if force or state != self.last_state:
            if self.send(json.dumps({'type': 'state', 'state': state})):
                self.last_state = state
                self.invalidated = False
                return True
            return False
        return True
