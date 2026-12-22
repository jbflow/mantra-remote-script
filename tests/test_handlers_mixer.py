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


@pytest.fixture
def routed_pad(pad):
    pad._update('output_routings', ['Master', 'Sends Only'])
    pad._update('output_sub_routings', ['All Channels', 'Ch 1'])
    pad._update('input_routings', ['Ext. In', 'No Input'])
    pad._update('input_sub_routings', ['All Ins', '1'])
    return pad


def test_set_output_routing_by_name(routed_pad, ok):
    result = ok('mixer', 'set_routing', target=target(), direction='output', routing_name='sends only')
    assert routed_pad.current_output_routing == 'Sends Only'
    assert result['details'] == {'direction': 'output', 'routing': 'Sends Only'}


def test_set_input_routing_with_sub_routing(routed_pad, ok):
    result = ok('mixer', 'set_routing', target=target(), direction='input',
                routing_name='Ext. In', sub_routing_name='1')
    assert routed_pad.current_input_routing == 'Ext. In'
    assert routed_pad.current_input_sub_routing == '1'
    assert result['details'] == {'direction': 'input', 'routing': 'Ext. In', 'sub_routing': '1'}


def test_unknown_routing_lists_what_live_reports(routed_pad, run):
    result = run('mixer', 'set_routing', target=target(), direction='output', routing_name='Nowhere')
    assert result['status'] == 'error'
    assert "'Master', 'Sends Only'" in result['details']['message']


def test_unknown_sub_routing_lists_what_live_reports(routed_pad, run):
    routed_pad.current_output_routing = 'Master'
    result = run('mixer', 'set_routing', target=target(), direction='output',
                 routing_name='Sends Only', sub_routing_name='Ch 9')
    assert result['status'] == 'error'
    assert "'All Channels', 'Ch 1'" in result['details']['message']
    assert routed_pad.current_output_routing == 'Master'


def test_track_without_routings_says_none(pad, run):
    result = run('mixer', 'set_routing', target=target(), direction='input', routing_name='Ext. In')
    assert result['status'] == 'error'
    assert 'Live reports: none' in result['details']['message']


def test_routing_direction_must_be_input_or_output(routed_pad, run):
    result = run('mixer', 'set_routing', target=target(), direction='both', routing_name='Master')
    assert result['status'] == 'error'
    assert 'direction' in result['details']['message']
