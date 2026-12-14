try:
    from ..Targets import (ActionError, BROWSER_ALL, find_browser_item, find_clip, find_clip_slot,
                           find_scene, find_track, locate_track)
except (ImportError, ValueError):
    from Targets import (ActionError, BROWSER_ALL, find_browser_item, find_clip, find_clip_slot,
                         find_scene, find_track, locate_track)


class Domain(object):
    """One MIP domain. Subclasses list their actions and implement a method for each."""
    actions = ()

    def supports(self, action):
        return action in self.actions

    def handle(self, action, payload, target, song, application):
        """Runs one action against Live and returns (status, details). Raises ActionError on bad input."""
        if not self.supports(action):
            raise ActionError('unsupported action: %s' % action)
        return 'ok', getattr(self, action)(payload, target, song, application)


# ---------------------------------------------------------------- argument checks

def number(payload, key, low=None, high=None):
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ActionError('missing or invalid field: %s' % key)
    if (low is not None and value < low) or (high is not None and value > high):
        raise ActionError('%s out of range: %s' % (key, value))
    return value


def text(payload, key):
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ActionError('missing or invalid field: %s' % key)
    return value.strip()


def boolean(payload, key):
    value = payload.get(key)
    if not isinstance(value, bool):
        raise ActionError('missing or invalid field: %s' % key)
    return value


def pick(items, payload, index_key, name_key, label):
    """Picks an item by 0-based index_key, or by case-insensitive name under name_key."""
    if index_key in payload:
        index = number(payload, index_key, low=0)
        if int(index) != index or index >= len(items):
            raise ActionError('%s index out of range: %s' % (label, index))
        return items[int(index)]
    name = text(payload, name_key).lower()
    for item in items:
        if item.name.lower() == name:
            return item
    raise ActionError('%s not found: %s' % (label, name))


# ---------------------------------------------------------------- target helpers

def find_device(track, payload):
    return pick(track.devices, payload, 'device_index', 'device_name', 'device')


def focus_track(song, track):
    if song.view.selected_track != track:
        song.view.selected_track = track


def resolve_device(track, payload):
    device = find_device(track, payload)
    if device is None:
        raise ActionError('device not found')
    return device


def insertion_index(items, destination, label='destination'):
    """Resolve Live's 0-based insertion positions and before/after destinations."""
    if destination is None:
        return len(items)
    if isinstance(destination, (int, float)) and not isinstance(destination, bool):
        if int(destination) != destination or not 0 <= destination <= len(items):
            raise ActionError('%s index out of range: %s' % (label, destination))
        return int(destination)
    if not isinstance(destination, dict):
        raise ActionError('invalid %s' % label)
    relative = destination.get('position') or destination.get('placement') \
        or destination.get('relation')
    relative_to = destination.get('relative_to', destination.get('anchor'))
    if isinstance(relative_to, dict):
        destination = dict(destination)
        for key, value in relative_to.items():
            destination.setdefault(key, value)
    if relative in ('start', 'beginning'):
        return 0
    if relative in ('end', 'append'):
        return len(items)
    reference = destination.get('index')
    if reference is None:
        reference = destination.get('%s_index' % label)
    if isinstance(reference, (int, float)) and not isinstance(reference, bool):
        index = int(reference)
        if index != reference or not 0 <= index < len(items):
            raise ActionError('%s index out of range: %s' % (label, reference))
        return index + (relative == 'after')
    names = ('scene_name', 'track_name', 'name')
    reference = next((destination.get(key) for key in names
                      if destination.get(key) is not None), None)
    if reference is not None:
        matches = [i for i, item in enumerate(items)
                   if str(getattr(item, 'name', '')).strip().lower() ==
                   str(reference).strip().lower()]
        if len(matches) == 1:
            return matches[0] + (relative == 'after')
    raise ActionError('invalid %s' % label)
