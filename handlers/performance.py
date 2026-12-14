from .common import ActionError, Domain, boolean, find_clip_slot, find_scene, find_track


class PerformanceHandler(Domain):
    actions = ('trigger_scene', 'trigger_clip', 'stop_clip', 'stop_scene', 'stop_all_clips',
               'record_clip')

    def trigger_scene(self, payload, target, song, application):
        find_scene(song, _name_or_number(payload, 'scene_name')).fire()

    def trigger_clip(self, payload, target, song, application):
        track = find_track(song, target)
        find_clip_slot(track, _name_or_number(payload, 'clip_name')).fire()

    def stop_clip(self, payload, target, song, application):
        track = find_track(song, target)
        slot = find_clip_slot(track, _name_or_number(payload, 'clip_name'))
        if not slot.has_clip:
            raise ActionError('clip slot is empty')
        slot.stop()

    def stop_scene(self, payload, target, song, application):
        scene = find_scene(song, _name_or_number(payload, 'scene_name'))
        scene_index = list(song.scenes).index(scene)
        stopped = 0
        for track in list(song.tracks) + list(song.return_tracks):
            if scene_index < len(track.clip_slots):
                track.clip_slots[scene_index].stop()
                stopped += 1
        return {'stopped_clip_slots': stopped}

    def stop_all_clips(self, payload, target, song, application):
        quantized = boolean(payload, 'quantized') if 'quantized' in payload else True
        song.stop_all_clips(quantized)

    def record_clip(self, payload, target, song, application):
        track = find_track(song, target)
        if not getattr(track, 'can_be_armed', False):
            raise ActionError('track cannot be armed: %s' % track.name)
        ref = payload.get('clip_slot')
        if ref is None:
            ref = payload.get('scene_name', payload.get('clip_name'))
        if ref is None:
            raise ActionError('missing or invalid field: clip_slot')
        slot = find_clip_slot(track, ref)
        if slot.has_clip:
            raise ActionError('clip slot is not empty')
        was_armed, old_record_mode = track.arm, song.record_mode
        track.arm = True
        song.record_mode = True
        if not getattr(slot, 'will_record_on_start', False):
            track.arm = was_armed
            song.record_mode = old_record_mode
            raise ActionError('Live does not report that this slot can record on launch')
        slot.fire()
        if not getattr(slot, 'is_recording', False):
            raise ActionError('Live did not start clip recording')


def _name_or_number(payload, key):
    """Scenes and clips can be named or given by their 1-based position."""
    value = payload.get(key)
    if value is None or value == '':
        raise ActionError('missing or invalid field: %s' % key)
    return value
