"""Builds a snapshot of the current Ableton session to report back to the frontend.

TLKBCK continuously scanned the Live set (MakeConfig.init_scan) and pushed the result over the
socket on connect and after every command, so the UI always knew what the session looked like.
Mantra lost that reporting when the remote script was rewritten around MIP; this restores it in a
form that matches the current protocol (a single 'state' message) instead of TLKBCK's per-noun
batches.
"""


def _track_info(track, index):
    return {
        'index': index,
        'name': track.name,
        'mute': bool(track.mute),
        'solo': bool(track.solo),
        'arm': bool(track.arm),
        'volume': track.mixer_device.volume.display_value,
        'devices': [device.name for device in track.devices],
        'clips': [slot.clip.name if slot.has_clip else None for slot in track.clip_slots],
    }


def _scene_info(scene, index):
    return {'index': index, 'name': scene.name}


def build_state(song, application):
    """A snapshot of tracks, scenes, selection and transport, sent on connect and after each batch."""
    selected_track = song.view.selected_track
    selected_track_name = selected_track.name if selected_track and selected_track.name else None
    selected_device = selected_track.view.selected_device if selected_track is not None else None
    selected_device_name = selected_device.name if selected_device and selected_device.name else None
    return {
        'tracks': [_track_info(track, index) for index, track in enumerate(song.tracks)],
        'return_tracks': [{'index': index, 'name': track.name}
                           for index, track in enumerate(song.return_tracks)],
        'master': {'volume': song.master_track.mixer_device.volume.display_value},
        'scenes': [_scene_info(scene, index) for index, scene in enumerate(song.scenes)],
        'selected_track': selected_track_name,
        'selected_device': selected_device_name,
        'tempo': song.tempo,
        'time_signature': '%d/%d' % (song.signature_numerator, song.signature_denominator),
        'is_playing': bool(song.is_playing),
        'record_mode': bool(song.record_mode),
        'loop': bool(song.loop),
    }
