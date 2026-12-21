"""Transport actions against the Live mock."""
import pytest

Live = pytest.importorskip("Live")


def calls(name):
    return [r for r in Live.call_log if r.name == name]


def test_play(song, ok):
    ok('transport', 'play')
    assert song.is_playing
    assert len(calls('start_playing')) == 1


def test_stop(song, ok):
    song.start_playing()
    ok('transport', 'stop')
    assert not song.is_playing


def test_record(song, ok):
    ok('transport', 'record')
    assert song.record_mode


def test_toggle_record(song, ok):
    ok('transport', 'toggle_record')
    assert song.record_mode
    ok('transport', 'toggle_record')
    assert not song.record_mode


def test_locate_bars_and_beats(song, ok):
    ok('transport', 'locate', bars=3)
    assert song.current_song_time == 8.0
    ok('transport', 'locate', bars=2, beats=3)
    assert song.current_song_time == 6.0


def test_locate_uses_the_time_signature(song, ok):
    song.signature_numerator, song.signature_denominator = 6, 8
    ok('transport', 'locate', bars=3)
    assert song.current_song_time == 6.0


def test_locate_timecode(song, ok):
    song.tempo = 120.0
    ok('transport', 'locate', timecode='0:01:30')
    assert song.current_song_time == 180.0


def test_locate_rejects_bad_input(run):
    assert run('transport', 'locate', bars=0)['status'] == 'error'
    assert run('transport', 'locate', timecode='soon')['status'] == 'error'
    assert run('transport', 'locate')['status'] == 'error'


def test_set_tempo(song, ok):
    ok('transport', 'set_tempo', bpm=128)
    assert song.tempo == 128.0


@pytest.mark.parametrize('bpm', [0, 19, 1000, '120', None])
def test_set_tempo_rejects_out_of_range(song, run, bpm):
    result = run('transport', 'set_tempo', bpm=bpm)
    assert result['status'] == 'error'
    assert song.tempo == 120.0


def test_set_time_signature(song, ok):
    ok('transport', 'set_time_signature', numerator=7, denominator=8)
    assert (song.signature_numerator, song.signature_denominator) == (7, 8)


def test_set_time_signature_rejects_bad_denominator(song, run):
    assert run('transport', 'set_time_signature', numerator=4, denominator=5)['status'] == 'error'
    assert (song.signature_numerator, song.signature_denominator) == (4, 4)


def test_metronome_on_off(song, ok):
    ok('transport', 'metronome_on')
    assert song.metronome
    ok('transport', 'metronome_off')
    assert not song.metronome


def test_loop_on_off(song, ok):
    ok('transport', 'loop_on')
    assert song.loop
    ok('transport', 'loop_off')
    assert not song.loop


def test_set_loop(song, ok):
    ok('transport', 'set_loop', startBars=3, lengthBars=2)
    assert (song.loop_start, song.loop_length, song.loop) == (8.0, 8.0, True)


def test_undo_and_redo(song, ok):
    ok('transport', 'set_tempo', bpm=140)
    ok('transport', 'undo')
    assert song.tempo == 120.0
    ok('transport', 'redo')
    assert song.tempo == 140.0


def test_undo_with_nothing_to_undo_is_a_no_op(song, ok):
    result = ok('transport', 'undo')
    assert result == {'id': 'e1', 'status': 'ok'}
    assert song.tempo == 120.0


@pytest.fixture
def cues(song, monkeypatch):
    """Two cue points, with set_or_delete_cue, is_cue_point_selected and jump behaving as Live documents them."""
    from Live import _runtime

    def at_playhead(s):
        return [cue for cue in s.cue_points if cue.time == s.current_song_time]

    def set_or_delete_cue(s):
        here = at_playhead(s)
        if here:
            s._update('cue_points', [cue for cue in s.cue_points if cue not in here])
        else:
            s._update('cue_points', list(s.cue_points) + [Live.Song.CuePoint(name='', time=s.current_song_time)])

    def jump(cue):
        song.current_song_time = cue.time

    monkeypatch.setitem(_runtime.BEHAVIORS, 'Song.Song.is_cue_point_selected', lambda s: bool(at_playhead(s)))
    monkeypatch.setitem(_runtime.BEHAVIORS, 'Song.Song.set_or_delete_cue', set_or_delete_cue)
    monkeypatch.setitem(_runtime.BEHAVIORS, 'Song.CuePoint.jump', jump)
    song._update('cue_points', [Live.Song.CuePoint(name='Intro', time=0.0),
                                Live.Song.CuePoint(name='Chorus', time=16.0)])
    return song


def cue_names(song):
    return [cue.name for cue in song.cue_points]


def test_locate_jumps_to_a_cue_by_name(cues, ok):
    result = ok('transport', 'locate', cue_name='chorus')
    assert cues.current_song_time == 16.0
    assert result['details'] == {'cue': 'Chorus'}


def test_locate_unknown_cue_lists_what_live_reports(cues, run):
    result = run('transport', 'locate', cue_name='Bridge')
    assert result['status'] == 'error'
    assert "'Intro', 'Chorus'" in result['details']['message']


def test_locate_duplicate_cue_names_is_an_error(cues, run):
    cues._update('cue_points', list(cues.cue_points) + [Live.Song.CuePoint(name='chorus', time=32.0)])
    result = run('transport', 'locate', cue_name='Chorus')
    assert result['status'] == 'error'
    assert 'more than one' in result['details']['message']


def test_create_cue_at_a_bar_with_a_name_keeps_the_playhead(cues, ok):
    cues.current_song_time = 4.0
    result = ok('transport', 'create_cue', name='Verse', bars=3)
    assert result['details'] == {'cue': 'Verse', 'time': 8.0}
    assert cue_names(cues) == ['Intro', 'Chorus', 'Verse']
    assert cues.current_song_time == 4.0


def test_create_cue_at_the_playhead(cues, ok):
    cues.current_song_time = 24.0
    ok('transport', 'create_cue')
    assert [cue.time for cue in cues.cue_points] == [0.0, 16.0, 24.0]


def test_create_cue_where_one_exists_does_not_delete_it(cues, run):
    result = run('transport', 'create_cue', name='Again', bars=5)
    assert result['status'] == 'error'
    assert cue_names(cues) == ['Intro', 'Chorus']


def test_create_cue_at_a_bar_while_playing_is_refused(cues, run):
    cues.start_playing()
    assert run('transport', 'create_cue', bars=3)['status'] == 'error'
    assert cue_names(cues) == ['Intro', 'Chorus']


def test_rename_cue(cues, ok):
    result = ok('transport', 'rename_cue', cue_name='chorus', new_name='Hook')
    assert cue_names(cues) == ['Intro', 'Hook']
    assert result['details'] == {'cue': 'Hook', 'previous': 'Chorus'}


def test_rename_cue_to_an_existing_name_is_refused(cues, run):
    assert run('transport', 'rename_cue', cue_name='Chorus', new_name='intro')['status'] == 'error'
    assert cue_names(cues) == ['Intro', 'Chorus']


def test_delete_cue_keeps_the_playhead(cues, ok):
    cues.current_song_time = 4.0
    ok('transport', 'delete_cue', cue_name='Chorus')
    assert cue_names(cues) == ['Intro']
    assert cues.current_song_time == 4.0


def test_delete_unknown_cue_is_an_error(cues, run):
    assert run('transport', 'delete_cue', cue_name='Outro')['status'] == 'error'
    assert cue_names(cues) == ['Intro', 'Chorus']
