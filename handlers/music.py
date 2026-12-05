import re

from .common import ActionError, Domain, find_clip

try:
    from Live import Clip
except ImportError:
    Clip = None


PITCH_CLASSES = {
    'C': 0, 'C#': 1, 'DB': 1, 'D': 2, 'D#': 3, 'EB': 3,
    'E': 4, 'F': 5, 'F#': 6, 'GB': 6, 'G': 7, 'G#': 8,
    'AB': 8, 'A': 9, 'A#': 10, 'BB': 10, 'B': 11,
}


def _pitch(value):
    match = re.match(r'^([A-Ga-g])([#b]?)(-?\d+)$', str(value).strip())
    if not match:
        raise ActionError('invalid pitch: %s' % value)
    pitch_class = PITCH_CLASSES.get((match.group(1) + match.group(2)).upper())
    if pitch_class is None:
        raise ActionError('invalid pitch: %s' % value)
    return (int(match.group(3)) + 1) * 12 + pitch_class


def _selected(clip, selection):
    selected = list(clip.get_selected_notes_extended())
    notes = selected if not any(selection.values()) and selected else list(clip.get_all_notes_extended())
    note_ids = {str(value) for value in selection.get('note_ids', [])}
    pitches = {_pitch(value) for value in selection.get('pitches', [])}
    pitch_classes = {_pitch('%s4' % value) % 12 for value in selection.get('pitch_classes', [])}
    time_range = selection.get('time_range')
    velocity_range = selection.get('velocity_range')
    filtered = []
    for note in notes:
        if note_ids and str(note.note_id) not in note_ids:
            continue
        if pitches and note.pitch not in pitches:
            continue
        if pitch_classes and note.pitch % 12 not in pitch_classes:
            continue
        if time_range and not (time_range['start_beats'] <= note.start_time <= time_range['end_beats']):
            continue
        if velocity_range and not (velocity_range['min'] <= note.velocity / 127.0 <= velocity_range['max']):
            continue
        filtered.append(note)
    return filtered


def _clip(payload, target, song):
    clip = find_clip(song, target)
    if not clip.is_midi_clip:
        raise ActionError('target clip is not MIDI')
    return clip


class MusicHandler(Domain):
    actions = ('quantize', 'transpose', 'add_notes', 'remove_notes', 'edit_notes')

    def add_notes(self, payload, target, song, application):
        if Clip is None:
            raise ActionError('Live MIDI note API unavailable')
        clip = _clip(payload, target, song)
        notes = payload.get('notes')
        if not isinstance(notes, list) or not notes:
            raise ActionError('missing or invalid field: notes')
        specifications = [
            Clip.MidiNoteSpecification(
                _pitch(note.get('pitch')),
                float(note.get('start_beats')),
                float(note.get('duration_beats')),
                float(note.get('velocity', 0.8)) * 127.0,
            )
            for note in notes
        ]
        clip.add_new_notes(specifications)

    def remove_notes(self, payload, target, song, application):
        clip = _clip(payload, target, song)
        notes = _selected(clip, payload.get('selection') or {})
        clip.remove_notes_by_id([note.note_id for note in notes])

    def edit_notes(self, payload, target, song, application):
        clip = _clip(payload, target, song)
        notes = _selected(clip, payload.get('selection') or {})
        operation = payload.get('operation')
        if not isinstance(operation, dict):
            raise ActionError('missing or invalid field: operation')
        kind = operation.get('type')
        for note in notes:
            if kind == 'set_velocity':
                note.velocity = float(operation['velocity']) * 127.0
            elif kind == 'set_duration':
                note.duration = float(operation['duration_beats'])
            elif kind == 'set_start':
                note.start_time = float(operation['start_beats'])
            elif kind == 'set_pitch':
                note.pitch = _pitch(operation['pitch'])
            elif kind == 'transpose':
                note.pitch += int(operation['semitones'])
            elif kind == 'quantize':
                strength = float(operation['strength'])
                grid = 0.25
                note.start_time += (round(note.start_time / grid) * grid - note.start_time) * strength
            elif kind == 'humanize':
                amount = float(operation['amount'])
                note.start_time += ((note.note_id % 3) - 1) * amount * 0.02
            else:
                raise ActionError('unsupported note operation: %s' % kind)
        clip.apply_note_modifications(notes)

    def transpose(self, payload, target, song, application):
        self.edit_notes({
            'selection': {},
            'operation': {'type': 'transpose', 'semitones': payload['semitones']},
        }, target, song, application)

    def quantize(self, payload, target, song, application):
        self.edit_notes({
            'selection': {},
            'operation': {'type': 'quantize', 'strength': payload['strength']},
        }, target, song, application)
