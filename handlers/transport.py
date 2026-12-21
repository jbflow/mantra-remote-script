from .common import ActionError, Domain, find_cue, number, text

TEMPO_RANGE = (20.0, 999.0)
DENOMINATORS = (1, 2, 4, 8, 16)


def _beats_per_bar(song):
    return song.signature_numerator * 4.0 / song.signature_denominator


def _bar_position(song, payload):
    """Song time in beats for 1-based bars and beats."""
    bars = number(payload, 'bars', low=1)
    beats = number(payload, 'beats', low=1) if 'beats' in payload else 1
    beat_length = 4.0 / song.signature_denominator
    return (bars - 1) * _beats_per_bar(song) + (beats - 1) * beat_length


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
               'create_cue', 'rename_cue', 'delete_cue')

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
        """bars and beats are 1-based; a timecode assumes the current tempo holds from the start.
        A cue_name jumps to that cue point; Live quantises the jump when playing."""
        if 'cue_name' in payload:
            cue = find_cue(song, text(payload, 'cue_name'))
            cue.jump()
            return {'cue': cue.name}
        if 'timecode' in payload:
            seconds = _timecode_seconds(text(payload, 'timecode'))
            song.current_song_time = seconds * song.tempo / 60.0
            return
        song.current_song_time = _bar_position(song, payload)

    def create_cue(self, payload, target, song, application):
        """Adds a cue point at bars/beats, or at the playhead when no position is given.
        Live's set_or_delete_cue deletes a cue already at that position, so that case is refused."""
        at_bar = 'bars' in payload or 'beats' in payload
        if at_bar and song.is_playing:
            raise ActionError('stop playback to create a cue at a bar')
        name = text(payload, 'name') if 'name' in payload else None
        previous = song.current_song_time
        if at_bar:
            song.current_song_time = _bar_position(song, payload)
        try:
            if song.is_cue_point_selected():
                raise ActionError('a cue already exists at this position')
            before = set(cue.time for cue in song.cue_points)
            song.set_or_delete_cue()
            added = [cue for cue in song.cue_points if cue.time not in before]
        finally:
            if at_bar:
                song.current_song_time = previous
        if len(added) != 1:
            raise ActionError('Live did not create the cue')
        cue = added[0]
        if name is not None:
            cue.name = name
        return {'cue': cue.name, 'time': cue.time}

    def rename_cue(self, payload, target, song, application):
        cue = find_cue(song, text(payload, 'cue_name'))
        new_name = text(payload, 'new_name')
        previous = cue.name
        renaming_to_other = new_name.lower() != previous.strip().lower()
        if renaming_to_other and any(other.name.strip().lower() == new_name.lower() for other in song.cue_points):
            raise ActionError('a cue named %s already exists' % new_name)
        cue.name = new_name
        return {'cue': new_name, 'previous': previous}

    def delete_cue(self, payload, target, song, application):
        """Moves the playhead onto the cue so set_or_delete_cue deletes it, then puts the playhead back."""
        cue = find_cue(song, text(payload, 'cue_name'))
        if song.is_playing:
            raise ActionError('stop playback to delete a cue')
        name, time = cue.name, cue.time
        previous = song.current_song_time
        song.current_song_time = time
        try:
            if not song.is_cue_point_selected():
                raise ActionError('Live did not select the cue: %s' % name)
            song.set_or_delete_cue()
        finally:
            song.current_song_time = previous
        return {'cue': name}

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
