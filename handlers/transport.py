from .common import ActionError, Domain, number, text

TEMPO_RANGE = (20.0, 999.0)
DENOMINATORS = (1, 2, 4, 8, 16)


def _beats_per_bar(song):
    return song.signature_numerator * 4.0 / song.signature_denominator


def _timecode_seconds(timecode):
    try:
        parts = [float(part) for part in timecode.strip().split(':')]
    except ValueError:
        parts = []
    if not 1 <= len(parts) <= 3 or any(part < 0 for part in parts):
        raise ActionError('invalid timecode: %s' % timecode)
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds


class TransportHandler(Domain):
    actions = ('play', 'stop', 'record', 'toggle_record', 'locate', 'set_tempo', 'set_time_signature',
               'metronome_on', 'metronome_off', 'loop_on', 'loop_off', 'set_loop', 'undo', 'redo',
               'create_locator', 'rename_locator', 'delete_locator', 'locate_cue')

    def play(self, payload, target, song, application):
        if not song.is_playing:
            song.start_playing()

    def stop(self, payload, target, song, application):
        if song.is_playing:
            song.stop_playing()

    def record(self, payload, target, song, application):
        song.record_mode = True

    def toggle_record(self, payload, target, song, application):
        song.record_mode = not song.record_mode

    def locate(self, payload, target, song, application):
        """bars and beats are 1-based; a timecode assumes the current tempo holds from the start."""
        if 'timecode' in payload:
            seconds = _timecode_seconds(text(payload, 'timecode'))
            song.current_song_time = seconds * song.tempo / 60.0
            return
        bars = number(payload, 'bars', low=1)
        beats = number(payload, 'beats', low=1) if 'beats' in payload else 1
        beat_length = 4.0 / song.signature_denominator
        song.current_song_time = (bars - 1) * _beats_per_bar(song) + (beats - 1) * beat_length

    def set_tempo(self, payload, target, song, application):
        song.tempo = float(number(payload, 'bpm', *TEMPO_RANGE))

    def set_time_signature(self, payload, target, song, application):
        numerator = number(payload, 'numerator', 1, 99)
        denominator = number(payload, 'denominator')
        if int(numerator) != numerator or denominator not in DENOMINATORS:
            raise ActionError('unsupported time signature: %s/%s' % (numerator, denominator))
        song.signature_numerator = int(numerator)
        song.signature_denominator = int(denominator)

    def metronome_on(self, payload, target, song, application):
        song.metronome = True

    def metronome_off(self, payload, target, song, application):
        song.metronome = False

    def loop_on(self, payload, target, song, application):
        song.loop = True

    def loop_off(self, payload, target, song, application):
        song.loop = False

    def set_loop(self, payload, target, song, application):
        """startBars is 1-based; turns the loop on."""
        start = number(payload, 'startBars', low=1)
        length = number(payload, 'lengthBars')
        if length <= 0:
            raise ActionError('lengthBars out of range: %s' % length)
        bar = _beats_per_bar(song)
        song.loop_start = (start - 1) * bar
        song.loop_length = length * bar
        song.loop = True

    def undo(self, payload, target, song, application):
        if song.can_undo:
            song.undo()

    def redo(self, payload, target, song, application):
        if song.can_redo:
            song.redo()

    def create_locator(self, payload, target, song, application):
        position = self._position(payload, song)
        if any(abs(cue.time - position) < 0.0001 for cue in song.cue_points):
            raise ActionError('a locator already exists at position: %s' % position)
        previous = song.current_song_time
        song.current_song_time = position
        before = set(id(cue) for cue in song.cue_points)
        song.set_or_delete_cue()
        created = next((cue for cue in song.cue_points if id(cue) not in before), None)
        song.current_song_time = previous
        if created is None:
            raise ActionError('Live did not create a locator at the requested position')
        if payload.get('name') is not None:
            created.name = text(payload, 'name')
        return {'name': created.name, 'time': created.time}

    def rename_locator(self, payload, target, song, application):
        cue = self._cue(song, payload, target)
        cue.name = text(payload, 'name')

    def delete_locator(self, payload, target, song, application):
        cue = self._cue(song, payload, target)
        previous = song.current_song_time
        song.current_song_time = cue.time
        song.set_or_delete_cue()
        song.current_song_time = previous
        if cue in list(song.cue_points):
            raise ActionError('Live did not delete the requested locator')

    def locate_cue(self, payload, target, song, application):
        cue = self._cue(song, payload, target)
        cue.jump()
        if abs(song.current_song_time - cue.time) > 0.0001:
            raise ActionError('Live did not locate the requested locator')

    @staticmethod
    def _cue(song, payload, target):
        ref = payload.get('cue_name', payload.get('locator_name'))
        if ref is None and isinstance(target, dict):
            ref = target.get('cue_name', target.get('locator_name'))
        if ref is None and payload.get('cue_index') is not None:
            index = number(payload, 'cue_index', low=0)
            if int(index) == index and int(index) < len(song.cue_points):
                return song.cue_points[int(index)]
            raise ActionError('locator index out of range: %s' % index)
        if ref is None and payload.get('time') is not None:
            time = number(payload, 'time', low=0)
            found = next((cue for cue in song.cue_points if abs(cue.time - time) < 0.0001), None)
            if found is not None:
                return found
        if ref is not None:
            matches = [cue for cue in song.cue_points
                       if cue.name.strip().lower() == str(ref).strip().lower()]
            if len(matches) == 1:
                return matches[0]
        raise ActionError('locator not found: %s' % (ref if ref is not None else ''))

    def _position(self, payload, song):
        if 'time' in payload:
            return float(number(payload, 'time', low=0))
        if 'timecode' in payload:
            return _timecode_seconds(text(payload, 'timecode')) * song.tempo / 60.0
        if 'bars' in payload or 'beats' in payload:
            bars = number(payload, 'bars', low=1) if 'bars' in payload else 1
            beats = number(payload, 'beats', low=1) if 'beats' in payload else 1
            beat_length = 4.0 / song.signature_denominator
            return (bars - 1) * _beats_per_bar(song) + (beats - 1) * beat_length
        raise ActionError('missing locator position')
