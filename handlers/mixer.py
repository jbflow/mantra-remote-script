import re

from .common import ActionError, Domain, find_track, number, pick

CONTROLS = ('volume', 'pan', 'send')
_LIVE_SEND_NAME = re.compile(r'^([a-z])\s*[- ]\s*(.+)$')


def _send_matches(name, wanted):
    """Live names a send after its return track ('A-Reverb'), so the letter or the return name both match."""
    name = name.strip().lower()
    if name == wanted:
        return True
    found = _LIVE_SEND_NAME.match(name)
    return found is not None and wanted in (found.group(1), found.group(2).strip())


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
    if 'send_index' not in payload and 'send_name' in payload:
        wanted = str(payload['send_name']).strip().lower()
        for send in sends:
            if _send_matches(send.name, wanted):
                return send
        available = ', '.join(repr(send.name) for send in sends) or 'none'
        raise ActionError('send not found: %s (Live reports: %s)' % (payload['send_name'], available))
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
