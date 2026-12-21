import re

from .common import ActionError, Domain, find_track, number, pick, text

CONTROLS = ('volume', 'pan', 'send')
DIRECTIONS = ('input', 'output')
_LIVE_SEND_NAME = re.compile(r'^([a-z])\s*[- ]\s*(.+)$')


def _send_matches(name, wanted):
    """Live names a send after its return track ('A-Reverb'), so the letter or the return name both match."""
    name = name.strip().lower()
    if name == wanted:
        return True
    found = _LIVE_SEND_NAME.match(name)
    return found is not None and wanted in (found.group(1), found.group(2).strip())


def _match_routing(options, wanted, label):
    """Exact, case-insensitive match against the names Live reports. Live's setter does not accept unknown names."""
    wanted = wanted.lower()
    for option in options:
        if option.lower() == wanted:
            return option
    available = ', '.join(repr(option) for option in options) or 'none'
    raise ActionError('%s not found: %s (Live reports: %s)' % (label, wanted, available))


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
    set_routing picks a track's input or output routing by name, and optionally its sub-routing (channel).
    """
    actions = ('increase', 'decrease', 'set', 'set_routing')

    def increase(self, payload, target, song, application):
        return self._nudge(payload, target, song, 1)

    def decrease(self, payload, target, song, application):
        return self._nudge(payload, target, song, -1)

    def set(self, payload, target, song, application):
        param = _control(payload, _mixer(song, target))
        param.display_value = number(payload, 'display_value')
        return {'display_value': param.display_value}

    def set_routing(self, payload, target, song, application):
        direction = payload.get('direction')
        if direction not in DIRECTIONS:
            raise ActionError('missing or invalid field: direction')
        track = find_track(song, target)
        routing_name = text(payload, 'routing_name')
        previous = getattr(track, 'current_%s_routing' % direction)
        routing = _match_routing(getattr(track, '%s_routings' % direction), routing_name, 'routing')
        setattr(track, 'current_%s_routing' % direction, routing)
        result = {'direction': direction, 'routing': routing}
        if 'sub_routing_name' in payload:
            sub_name = text(payload, 'sub_routing_name')
            # Live refreshes the sub-routing list when the main routing changes, so read it after setting it.
            # If the channel is not found, put the main routing back so a failed call changes nothing.
            try:
                sub = _match_routing(getattr(track, '%s_sub_routings' % direction), sub_name, 'sub routing')
            except ActionError:
                setattr(track, 'current_%s_routing' % direction, previous)
                raise
            setattr(track, 'current_%s_sub_routing' % direction, sub)
            result['sub_routing'] = sub
        return result

    def _nudge(self, payload, target, song, direction):
        param = _control(payload, _mixer(song, target))
        param.display_value = param.display_value + direction * number(payload, 'amount')
        return {'display_value': param.display_value}
