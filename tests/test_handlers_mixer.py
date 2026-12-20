"""Mixer actions against the Live mock. Values are display values, as the mixer shows them."""
import pytest

Live = pytest.importorskip("Live")


@pytest.fixture
def pad(named_track, shown_in_units):
    return named_track('Pad')


@pytest.fixture
def with_sends(pad):
    """Gives the pad track two sends, named the way Live names them."""
    def send(name):
        param = Live.DeviceParameter.DeviceParameter(
            name=name, original_name=name, min=0.0, max=1.0, value=0.0,
            default_value=0.0, is_quantized=False, is_enabled=True)
        param.display_value = 0.0
        return param
    sends = [send('A'), send('B')]
    pad.mixer_device._update('sends', Live.Device.ATimeableValueVector(sends))
    return sends


def target(**extra):
    return dict({'track_name': 'Pad'}, **extra)


def test_set_volume_sets_the_track_volume(pad, ok):
    result = ok('mixer', 'set', target=target(), control='volume', display_value=-6)
    assert pad.mixer_device.volume.display_value == -6.0
    assert result['details'] == {'display_value': -6.0}


def test_increase_volume(pad, ok):
    pad.mixer_device.volume.display_value = -6.0
    result = ok('mixer', 'increase', target=target(), control='volume', amount=3)
    assert pad.mixer_device.volume.display_value == -3.0
    assert result['details'] == {'display_value': -3.0}


def test_decrease_volume(pad, ok):
    pad.mixer_device.volume.display_value = -6.0
    ok('mixer', 'decrease', target=target(), control='volume', amount=3)
    assert pad.mixer_device.volume.display_value == -9.0


def test_set_pan(pad, ok):
    ok('mixer', 'set', target=target(), control='pan', display_value=-0.25)
    assert pad.mixer_device.panning.display_value == -0.25


def test_increase_pan(pad, ok):
    pad.mixer_device.panning.display_value = 0.0
    ok('mixer', 'increase', target=target(), control='pan', amount=0.5)
    assert pad.mixer_device.panning.display_value == 0.5


def test_set_send_by_index(with_sends, ok):
    ok('mixer', 'set', target=target(), control='send', send_index=1, display_value=-12)
    assert with_sends[1].display_value == -12.0
    assert with_sends[0].display_value == 0.0


def test_decrease_send_by_name(with_sends, ok):
    with_sends[0].display_value = -3.0
    ok('mixer', 'decrease', target=target(), control='send', send_name='a', amount=2)
    assert with_sends[0].display_value == -5.0


def test_send_out_of_range_is_an_error(with_sends, run):
    result = run('mixer', 'set', target=target(), control='send', send_index=5, display_value=0)
    assert result['status'] == 'error'


def test_send_name_matches_live_return_track_names(pad, ok):
    param = Live.DeviceParameter.DeviceParameter(
        name='A-Reverb', original_name='A-Reverb', min=0.0, max=1.0, value=0.0,
        default_value=0.0, is_quantized=False, is_enabled=True)
    param.display_value = 0.0
    pad.mixer_device._update('sends', Live.Device.ATimeableValueVector([param]))
    ok('mixer', 'set', target=target(), control='send', send_name='A', display_value=-6)
    assert param.display_value == -6.0
    ok('mixer', 'set', target=target(), control='send', send_name='reverb', display_value=-3)
    assert param.display_value == -3.0


def test_unknown_send_name_lists_what_live_reports(with_sends, run):
    result = run('mixer', 'set', target=target(), control='send', send_name='Z', display_value=0)
    assert result['status'] == 'error'
    assert "'A', 'B'" in result['details']['message']


def test_unknown_control_is_an_error(pad, run):
    result = run('mixer', 'set', target=target(), control='crossfade', display_value=0)
    assert result['status'] == 'error'
    assert 'control' in result['details']['message']


def test_missing_amount_is_an_error(pad, run):
    result = run('mixer', 'increase', target=target(), control='volume')
    assert result['status'] == 'error'


def test_unknown_track_is_an_error(pad, run):
    result = run('mixer', 'set', target={'track_name': 'Nope'}, control='volume', display_value=0)
    assert result['status'] == 'error'
