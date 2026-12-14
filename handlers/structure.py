from .common import (ActionError, Domain, boolean, find_browser_item, find_device, find_track,
                     focus_track, find_clip_slot, find_scene, insertion_index, locate_track,
                     number, pick, text)

# Roles that have no Live track to create.
UNCREATABLE_ROLES = ('master', 'group')


def _device(song, target, payload):
    """Resolves a track and its device, and selects the track the way the device controls always did."""
    track = find_track(song, target)
    focus_track(song, track)
    return track, find_device(track, payload)


class StructureHandler(Domain):
    actions = ('create_track', 'rename_track', 'duplicate_track', 'remove_track', 'select_track',
               'arm_track', 'disarm_track', 'mute', 'unmute', 'solo', 'unsolo', 'load_device',
               'select_device', 'rename_device', 'delete_device', 'select_clip', 'rename_clip',
               'delete_clip', 'duplicate_clip', 'select_scene', 'rename_scene', 'delete_scene',
               'duplicate_scene', 'move_track', 'group_tracks', 'set_track_monitoring',
               'set_track_routing', 'set_track_visibility', 'duplicate_device', 'move_device',
               'create_rack', 'select_chain', 'move_chain', 'duplicate_chain', 'delete_chain',
               'set_macro', 'create_clip', 'move_clip', 'set_clip_properties', 'create_scene',
               'move_scene')

    def create_track(self, payload, target, song, application):
        kind = payload.get('type') or 'audio'
        role = text(payload, 'role') if payload.get('role') is not None else None
        if kind not in ('audio', 'midi', 'return'):
            raise ActionError('invalid track type: %s' % kind)
        if role and role.lower() in UNCREATABLE_ROLES:
            raise ActionError('cannot create a track for role: %s' % role)
        if kind == 'return':
            track = song.create_return_track()
            if track is None:
                track = song.return_tracks[len(song.return_tracks) - 1]
        else:
            create = song.create_midi_track if kind == 'midi' else song.create_audio_track
            track = create()
            if track is None:
                track = song.tracks[len(song.tracks) - 1]
        if role:
            track.name = role.replace('_', ' ').title()
        return {'track_name': track.name}

    def rename_track(self, payload, target, song, application):
        name = text(payload, 'name')
        find_track(song, target).name = name

    def duplicate_track(self, payload, target, song, application):
        name = text(payload, 'name') if payload.get('name') is not None else None
        kind, index = locate_track(song, find_track(song, target))
        if kind != 'track':
            raise ActionError('only regular tracks can be duplicated')
        song.duplicate_track(index)
        if name:
            song.tracks[index + 1].name = name

    def remove_track(self, payload, target, song, application):
        kind, index = locate_track(song, find_track(song, target))
        if kind == 'track':
            song.delete_track(index)
        elif kind == 'return':
            song.delete_return_track(index)
        else:
            raise ActionError('the master track cannot be removed')

    def select_track(self, payload, target, song, application):
        focus_track(song, find_track(song, target))

    def arm_track(self, payload, target, song, application):
        self._set_flag(payload, target, song, 'arm', True)

    def disarm_track(self, payload, target, song, application):
        self._set_flag(payload, target, song, 'arm', False)

    def mute(self, payload, target, song, application):
        self._set_flag(payload, target, song, 'mute', True)

    def unmute(self, payload, target, song, application):
        self._set_flag(payload, target, song, 'mute', False)

    def solo(self, payload, target, song, application):
        self._set_flag(payload, target, song, 'solo', True)

    def unsolo(self, payload, target, song, application):
        self._set_flag(payload, target, song, 'solo', False)

    def load_device(self, payload, target, song, application):
        device = text(payload, 'device')
        kind = payload.get('kind')
        if kind not in ('instrument', 'effect'):
            raise ActionError('missing or invalid field: kind')
        track = find_track(song, target)
        browser = application.browser
        item = find_browser_item(browser, device, kind)
        focus_track(song, track)
        browser.load_item(item)
        return {'device': item.name}

    def select_device(self, payload, target, song, application):
        track, device = _device(song, target, payload)
        if track.view.selected_device != device:
            song.view.select_device(device)

    def rename_device(self, payload, target, song, application):
        track, device = _device(song, target, payload)
        device.name = text(payload, 'name')

    def delete_device(self, payload, target, song, application):
        track, device = _device(song, target, payload)
        track.delete_device(list(track.devices).index(device))

    def select_clip(self, payload, target, song, application):
        track = find_track(song, target)
        slot = self._clip_slot(track, target)
        focus_track(song, track)
        song.view.detail_clip = slot.clip
        song.view.selected_scene = song.scenes[list(track.clip_slots).index(slot)]

    def rename_clip(self, payload, target, song, application):
        clip = self._clip_slot(find_track(song, target), target).clip
        clip.name = text(payload, 'name')

    def delete_clip(self, payload, target, song, application):
        self._clip_slot(find_track(song, target), target).delete_clip()

    def duplicate_clip(self, payload, target, song, application):
        track = find_track(song, target)
        source = self._clip_slot(track, target)
        slots = list(track.clip_slots)
        destination = next((slot for slot in slots[slots.index(source) + 1:] if not slot.has_clip), None)
        if destination is None:
            raise ActionError('no empty clip slot after the selected clip')
        source.duplicate_clip_to(destination)
        if payload.get('name') is not None:
            destination.clip.name = text(payload, 'name')

    def select_scene(self, payload, target, song, application):
        song.view.selected_scene = self._scene(song, target)

    def rename_scene(self, payload, target, song, application):
        self._scene(song, target).name = text(payload, 'name')

    def delete_scene(self, payload, target, song, application):
        scene = self._scene(song, target)
        song.delete_scene(list(song.scenes).index(scene))

    def duplicate_scene(self, payload, target, song, application):
        scene = self._scene(song, target)
        index = list(song.scenes).index(scene)
        song.duplicate_scene(index)
        if payload.get('name') is not None and index + 1 < len(song.scenes):
            song.scenes[index + 1].name = text(payload, 'name')

    def move_track(self, payload, target, song, application):
        self._unsupported('move_track', 'Live does not expose a track move operation')

    def group_tracks(self, payload, target, song, application):
        self._unsupported('group_tracks', 'Live does not expose track grouping')

    def set_track_monitoring(self, payload, target, song, application):
        track = find_track(song, target)
        state = payload.get('state', payload.get('monitoring'))
        if isinstance(state, str):
            aliases = {'auto': 1, 'in': 0, 'off': 2, 'on': 0}
            if state.strip().lower() not in aliases:
                raise ActionError('invalid monitoring state: %s' % state)
            state = aliases[state.strip().lower()]
        elif isinstance(state, (int, float)) and not isinstance(state, bool):
            if int(state) != state or state not in (0, 1, 2):
                raise ActionError('invalid monitoring state: %s' % state)
            state = int(state)
        else:
            raise ActionError('missing or invalid field: state')
        track.current_monitoring_state = state

    def set_track_routing(self, payload, target, song, application):
        track = find_track(song, target)
        routing = payload.get('routing')
        values = dict(routing) if isinstance(routing, dict) else dict(payload)
        assignments = (
            ('input_type', 'current_input_routing', 'available_input_routing_types',
             'input_routing_type'),
            ('input', 'current_input_routing', 'available_input_routing_types',
             'input_routing_type'),
            ('output_type', 'current_output_routing', 'available_output_routing_types',
             'output_routing_type'),
            ('output', 'current_output_routing', 'available_output_routing_types',
             'output_routing_type'),
            ('input_sub_routing', 'current_input_sub_routing',
             'available_input_routing_channels', 'input_routing_channel'),
            ('input_channel', 'current_input_sub_routing',
             'available_input_routing_channels', 'input_routing_channel'),
            ('output_sub_routing', 'current_output_sub_routing',
             'available_output_routing_channels', 'output_routing_channel'),
            ('output_channel', 'current_output_sub_routing',
             'available_output_routing_channels', 'output_routing_channel'),
        )
        changed = False
        for key, attribute, available_name, object_attribute in assignments:
            if key in values:
                value = values[key]
                if isinstance(value, dict):
                    value = value.get('name')
                if not isinstance(value, str) or not value.strip():
                    raise ActionError('missing or invalid field: %s' % key)
                route = None
                available = list(getattr(track, available_name, ()) or ())
                if available:
                    route = next((item for item in available
                                  if str(getattr(item, 'display_name', getattr(item, 'name', item)))
                                  .strip().lower() == value.strip().lower()), None)
                    if route is None:
                        raise ActionError('routing is not available: %s' % value)
                try:
                    if route is not None:
                        setattr(track, object_attribute, route)
                    else:
                        setattr(track, attribute, value.strip())
                except (AttributeError, RuntimeError):
                    raise ActionError('Live did not accept routing: %s' % value)
                changed = True
        if not changed:
            raise ActionError('missing routing fields')

    def set_track_visibility(self, payload, target, song, application):
        track = find_track(song, target)
        if 'visible' in payload:
            visible = boolean(payload, 'visible')
        elif 'collapsed' in payload:
            visible = not boolean(payload, 'collapsed')
        else:
            raise ActionError('missing or invalid field: visible')
        if hasattr(track, 'is_foldable') and track.is_foldable:
            track.fold_state = not visible
            return
        if hasattr(track, 'view') and hasattr(type(track.view), 'is_collapsed'):
            track.view.is_collapsed = not visible
            return
        self._unsupported('set_track_visibility', 'Live does not expose this track visibility control')

    def duplicate_device(self, payload, target, song, application):
        track = find_track(song, target)
        container = track
        chain = payload.get('chain')
        if chain is not None:
            rack, container = self._chain(track, payload)
        device = find_device(container, payload)
        container.duplicate_device(list(container.devices).index(device))
        return {'device': device.name}

    def move_device(self, payload, target, song, application):
        self._unsupported('move_device', 'Live does not expose a device move operation')

    def create_rack(self, payload, target, song, application):
        track = find_track(song, target)
        kind = payload.get('kind', 'audio_effect')
        names = {
            'audio': 'Audio Effect Rack', 'audio_effect': 'Audio Effect Rack',
            'effect': 'Audio Effect Rack', 'midi': 'MIDI Effect Rack',
            'midi_effect': 'MIDI Effect Rack', 'instrument': 'Instrument Rack',
        }
        if kind not in names:
            raise ActionError('invalid rack kind: %s' % kind)
        focus_track(song, track)
        item = find_browser_item(application.browser, names[kind])
        application.browser.load_item(item)
        if not track.devices:
            raise ActionError('Live did not create the requested rack')
        rack = track.devices[-1]
        if not getattr(rack, 'can_have_chains', False):
            raise ActionError('Live loaded the device, but did not expose a rack')
        if payload.get('name') is not None:
            rack.name = text(payload, 'name')
        return {'rack': rack.name}

    def select_chain(self, payload, target, song, application):
        track = find_track(song, target)
        rack, chain = self._chain(track, payload)
        focus_track(song, track)
        song.view.select_device(rack)
        if hasattr(song.view, 'selected_chain'):
            song.view.selected_chain = chain

    def move_chain(self, payload, target, song, application):
        self._unsupported('move_chain', 'Live does not expose a chain move operation')

    def duplicate_chain(self, payload, target, song, application):
        self._unsupported('duplicate_chain', 'Live does not expose a chain duplication operation')

    def delete_chain(self, payload, target, song, application):
        self._unsupported('delete_chain', 'Live does not expose a chain deletion operation')

    def set_macro(self, payload, target, song, application):
        track = find_track(song, target)
        rack = find_device(track, payload)
        if not getattr(rack, 'can_have_chains', False) or not hasattr(rack, 'macros_mapped'):
            raise ActionError('device is not a rack with macros')
        macros = list(getattr(rack, 'parameters', ()))
        name = payload.get('macro_name', payload.get('name'))
        if name is not None:
            matches = [parameter for parameter in macros
                       if parameter.name.strip().lower() == str(name).strip().lower()]
            if len(matches) != 1:
                raise ActionError('macro not found: %s' % name)
            parameter = matches[0]
        elif payload.get('macro_index', payload.get('index')) is not None:
            parameter = self._indexed(
                macros, payload.get('macro_index', payload.get('index')), 'macro')
        else:
            raise ActionError('missing macro selector')
        value = number(payload, 'value')
        low = getattr(parameter, 'min', None)
        high = getattr(parameter, 'max', None)
        if low is not None and (value < low or value > high):
            raise ActionError('value out of range: %s' % value)
        parameter.value = value

    def create_clip(self, payload, target, song, application):
        destination = payload.get('destination') or {}
        destination_target = destination.get('target', destination.get('track')) \
            if isinstance(destination, dict) else None
        track = find_track(song, destination_target or target)
        kind, index = locate_track(song, track)
        if kind != 'track':
            raise ActionError('clips can only be created on regular tracks')
        location = payload.get('location') or (
            destination.get('location', destination.get('kind'))
            if isinstance(destination, dict) else None) or 'session'
        if location == 'arrangement':
            position = destination.get('time', destination.get('position', 0)) \
                if isinstance(destination, dict) else 0
            position = float(number({'position': position}, 'position', low=0))
            if payload.get('file_path'):
                if not hasattr(track, 'create_audio_clip'):
                    raise ActionError('Live does not expose audio arrangement clip creation')
                clip = track.create_audio_clip(text(payload, 'file_path'), position)
            else:
                length = float(number(payload, 'length', low=0))
                if length <= 0:
                    raise ActionError('length out of range: %s' % length)
                clip = track.create_midi_clip(position, length)
        elif location == 'session':
            if isinstance(destination, dict) and destination.get('scene_name') is not None:
                scene = find_scene(song, destination['scene_name'])
                slot_index = list(song.scenes).index(scene)
            else:
                slot_index = destination.get('scene_index', destination.get('index')) \
                    if isinstance(destination, dict) else destination
            if slot_index is None:
                raise ActionError('missing clip destination')
            slot = self._indexed(list(track.clip_slots), slot_index, 'clip slot')
            if slot.has_clip:
                raise ActionError('destination clip slot is not empty')
            if payload.get('file_path'):
                clip = slot.create_audio_clip(text(payload, 'file_path'))
            else:
                length = float(number(payload, 'length', low=0))
                if length <= 0:
                    raise ActionError('length out of range: %s' % length)
                clip = slot.create_clip(length)
        else:
            raise ActionError('invalid clip location: %s' % location)
        if payload.get('name') is not None:
            clip.name = text(payload, 'name')
        return {'clip': clip.name, 'location': location}

    def move_clip(self, payload, target, song, application):
        track = find_track(song, target)
        source_slot = self._clip_slot(track, target)
        destination = payload.get('destination')
        if not isinstance(destination, dict):
            raise ActionError('missing or invalid field: destination')
        destination_target = destination.get('target') or destination.get('track') or destination
        destination_track = find_track(song, destination_target)
        destination_location = destination.get('location', 'session')
        if destination_location != 'session':
            raise ActionError('moving into Arrangement is not supported by the Live clip API')
        if destination.get('scene_name') is not None:
            slot_index = list(song.scenes).index(find_scene(song, destination['scene_name']))
        else:
            slot_index = destination.get('scene_index', destination.get('index'))
        destination_slot = self._indexed(list(destination_track.clip_slots), slot_index, 'clip slot')
        if destination_slot.has_clip:
            raise ActionError('destination clip slot is not empty')
        source_slot.duplicate_clip_to(destination_slot)
        if not destination_slot.has_clip:
            raise ActionError('Live did not duplicate the clip to the destination')
        source_slot.delete_clip()

    def set_clip_properties(self, payload, target, song, application):
        clip = self._clip_slot(find_track(song, target), target).clip
        aliases = {'loop': 'looping', 'gain_db': 'gain', 'start': 'start_marker',
                   'end': 'end_marker', 'transpose': 'pitch_coarse'}
        properties = dict(payload)
        for source, destination in aliases.items():
            if source in properties and destination not in properties:
                properties[destination] = properties[source]
        allowed = ('name', 'looping', 'muted', 'gain', 'loop_start', 'loop_end',
                   'start_marker', 'end_marker', 'position', 'pitch_coarse', 'pitch_fine',
                   'warping', 'color', 'color_index', 'legato', 'ram_mode', 'velocity_amount')
        changed = False
        for key in allowed:
            if key not in properties:
                continue
            value = properties[key]
            if key == 'name':
                value = text(payload, key)
            elif key in ('looping', 'muted', 'warping', 'legato', 'ram_mode'):
                if not isinstance(value, bool):
                    raise ActionError('missing or invalid field: %s' % key)
            elif isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ActionError('missing or invalid field: %s' % key)
            try:
                setattr(clip, key, value)
            except (AttributeError, RuntimeError):
                raise ActionError('clip property is not available for this clip: %s' % key)
            changed = True
        if not changed:
            raise ActionError('missing clip properties')

    def create_scene(self, payload, target, song, application):
        index = insertion_index(list(song.scenes), payload.get('destination'), 'scene')
        scene = song.create_scene(index if index < len(song.scenes) else -1)
        if payload.get('name') is not None:
            scene.name = text(payload, 'name')
        return {'scene': scene.name}

    def move_scene(self, payload, target, song, application):
        self._unsupported('move_scene', 'Live does not expose a scene move operation')

    @staticmethod
    def _scene(song, target):
        name = target.get('scene_name') if isinstance(target, dict) else None
        if name is None or name == '':
            selected = song.view.selected_scene
            if selected is None:
                raise ActionError('no scene selected')
            return selected
        return find_scene(song, name)

    @staticmethod
    def _clip_slot(track, target):
        clip_name = target.get('clip_name') if isinstance(target, dict) else None
        if clip_name is None or clip_name == '':
            raise ActionError('missing or invalid field: clip_name')
        slot = find_clip_slot(track, clip_name)
        if not slot.has_clip:
            raise ActionError('clip slot is empty')
        return slot

    def _set_flag(self, payload, target, song, attribute, value):
        track = find_track(song, target)
        if attribute == 'arm' and not getattr(track, 'can_be_armed', True):
            raise ActionError('track cannot be armed: %s' % track.name)
        setattr(track, attribute, value)

    @staticmethod
    def _unsupported(action, reason):
        raise ActionError('%s is unsupported: %s' % (action, reason))

    @staticmethod
    def _indexed(items, index, label):
        if isinstance(index, bool) or not isinstance(index, (int, float)):
            raise ActionError('missing or invalid %s index' % label)
        if int(index) != index or index < 0 or index >= len(items):
            raise ActionError('%s index out of range: %s' % (label, index))
        return items[int(index)]

    @classmethod
    def _chain(cls, track, payload):
        rack = find_device(track, payload)
        if not getattr(rack, 'can_have_chains', False):
            raise ActionError('device is not a rack with chains')
        return rack, pick(rack.chains, payload, 'chain_index', 'chain_name', 'chain')
