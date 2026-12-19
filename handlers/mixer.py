from .common import ActionError, Domain, find_track, number, pick

CONTROLS = ('volume', 'pan', 'send')


def _mixer(song, target):
    if not isinstance(target, dict):
        raise ActionError('missing or invalid field: target')
    return find_track(song, target).mixer_device


def _control(payload, mixer):
    control = payload.get('control')
    if control not in CONTROLS:
        raise ActionError('missing or invalid field: control')
    if control == 'volume':
        return mixer.volume
    if control == 'pan':
        return mixer.panning
    sends = list(mixer.sends)
    return pick(sends, payload, 'send_index', 'send_name', 'send')


class MixerHandler(Domain):
    """Track mixer values as display values, in the units the mixer shows.

    control picks what to change: volume (dB), pan, or send. A send is picked with send_index (0-based)
    or send_name. increase/decrease move the display value by amount. set takes display_value.
    """
    actions = ('increase', 'decrease', 'set')

    def increase(self, payload, target, song, application):
        return self._nudge(payload, target, song, 1)

    def decrease(self, payload, target, song, application):
        return self._nudge(payload, target, song, -1)

    def set(self, payload, target, song, application):
        param = _control(payload, _mixer(song, target))
        param.display_value = number(payload, 'display_value')
        return {'display_value': param.display_value}

    def _nudge(self, payload, target, song, direction):
        param = _control(payload, _mixer(song, target))
        param.display_value = param.display_value + direction * number(payload, 'amount')
        return {'display_value': param.display_value}
