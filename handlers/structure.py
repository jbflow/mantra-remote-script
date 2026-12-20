from .common import (ActionError, Domain, find_browser_item, find_device, find_track, focus_track,
                     find_clip_slot, find_scene, locate_track, number, text)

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
               'delete_clip', 'duplicate_clip', 'create_clip', 'select_scene', 'rename_scene',
               'delete_scene', 'duplicate_scene', 'create_scene', 'move_device')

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

    def create_clip(self, payload, target, song, application):
        track = find_track(song, target)
        if not track.has_midi_input:
            raise ActionError('clips can only be created on MIDI tracks: %s' % track.name)
        slot = self._empty_clip_slot(track, payload)
        length = number(payload, 'length_beats', low=0.0001)
        slot.create_clip(length)
        if payload.get('name') is not None:
            slot.clip.name = text(payload, 'name')
        return {'clip_name': slot.clip.name}

    def create_scene(self, payload, target, song, application):
        selected = song.view.selected_scene
        index = list(song.scenes).index(selected) + 1 if selected is not None else len(song.scenes)
        song.create_scene(index)
        scene = song.scenes[index]
        if payload.get('name') is not None:
            scene.name = text(payload, 'name')
        return {'scene_name': scene.name}

    def move_device(self, payload, target, song, application):
        track, device = _device(song, target, payload)
        devices = list(track.devices)
        current = devices.index(device)
        if 'to_index' in payload:
            position = int(number(payload, 'to_index', low=0, high=len(devices) - 1))
        else:
            direction = payload.get('direction')
            if direction not in ('left', 'right'):
                raise ActionError('move_device needs to_index or direction left/right')
            position = current - 1 if direction == 'left' else current + 1
            if not 0 <= position < len(devices):
                raise ActionError('device cannot move %s from position %d' % (direction, current))
        if position == current:
            return {'index': current}
        # Live's move_device places the device before the device currently at target_position,
        # so moving towards the end needs one extra slot.
        song.move_device(device, track, position + 1 if position > current else position)
        return {'index': list(track.devices).index(device)}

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
    def _empty_clip_slot(track, payload):
        """Creating a clip needs an empty slot, which name lookup cannot find, so the slot is given by its 1-based number."""
        slot_number = payload.get('slot')
        if isinstance(slot_number, bool) or not isinstance(slot_number, int) or slot_number < 1:
            raise ActionError('create_clip needs slot set to a 1-based slot number')
        slots = list(track.clip_slots)
        if slot_number > len(slots):
            raise ActionError('clip slot not found: %s' % slot_number)
        slot = slots[slot_number - 1]
        if slot.has_clip:
            raise ActionError('clip slot is not empty')
        return slot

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
