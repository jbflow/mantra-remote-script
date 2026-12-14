from .common import ActionError, Domain, find_browser_item, text
from .common import BROWSER_ALL


class BrowserHandler(Domain):
    actions = ('navigate', 'back', 'search', 'select', 'load')

    def __init__(self):
        self._current = None
        self._history = []
        self._browser = None

    def navigate(self, payload, target, song, application):
        self._ensure(application.browser)
        path = payload.get('path', payload.get('name'))
        if path is None:
            raise ActionError('missing browser path')
        if not isinstance(path, str) or not path.strip():
            raise ActionError('missing browser path')
        item = self._item_at_path(application.browser, path)
        if self._current is not None and self._current is not item:
            self._history.append(self._current)
        self._current = item
        return self._details(item)

    def back(self, payload, target, song, application):
        self._ensure(application.browser)
        if not self._history:
            raise ActionError('there is no previous browser location')
        self._current = self._history.pop()
        return self._details(self._current)

    def search(self, payload, target, song, application):
        self._ensure(application.browser)
        query = payload.get('query', payload.get('search'))
        if not isinstance(query, str):
            raise ActionError('missing or invalid field: query')
        query = query.strip()
        if not query:
            raise ActionError('missing or invalid field: query')
        item = find_browser_item(application.browser, query, payload.get('kind'))
        self._history.append(self._current) if self._current is not None else None
        self._current = item
        return self._details(item)

    def select(self, payload, target, song, application):
        self._ensure(application.browser)
        ref = payload.get('item', payload.get('name', payload.get('uri')))
        if ref is None and isinstance(target, dict):
            ref = target.get('browser_item', target.get('name', target.get('uri')))
        if ref is None:
            raise ActionError('missing browser item')
        item = self._find_reference(application.browser, ref)
        if self._current is not None and self._current is not item:
            self._history.append(self._current)
        self._current = item
        return self._details(item)

    def load(self, payload, target, song, application):
        self._ensure(application.browser)
        item = self._current
        ref = payload.get('item', payload.get('name', payload.get('uri', payload.get('path'))))
        if ref is not None:
            item = self._find_reference(application.browser, ref)
        if item is None:
            raise ActionError('no browser item selected')
        if not item.is_loadable:
            raise ActionError('browser item is not loadable: %s' % item.name)
        application.browser.load_item(item)
        return self._details(item)

    @staticmethod
    def _roots(browser):
        roots = []
        for name in BROWSER_ALL:
            value = getattr(browser, name, None)
            if value is not None:
                roots.extend(value if name == 'user_folders' else [value])
        return roots

    @classmethod
    def _find_reference(cls, browser, ref):
        if isinstance(ref, dict):
            ref = ref.get('uri') or ref.get('name') or ref.get('path')
        if not isinstance(ref, str) or not ref.strip():
            raise ActionError('missing browser item')
        ref = ref.strip()
        pending = list(cls._roots(browser))
        while pending:
            item = pending.pop(0)
            if ref in (getattr(item, 'uri', None), item.name):
                return item
            pending.extend(list(getattr(item, 'children', ()) or ()))
        return find_browser_item(browser, ref)

    @classmethod
    def _item_at_path(cls, browser, path):
        parts = [part.strip() for part in path.replace('>', '/').split('/') if part.strip()]
        if not parts:
            raise ActionError('missing browser path')
        roots = cls._roots(browser)
        root = next((item for item in roots
                     if item.name.strip().lower() == parts[0].lower()), None)
        if root is None:
            return find_browser_item(browser, path)
        current = root
        for part in parts[1:]:
            current = next((child for child in getattr(current, 'children', ())
                            if child.name.strip().lower() == part.lower()), None)
            if current is None:
                raise ActionError('browser path not found: %s' % path)
        return current

    @staticmethod
    def _details(item):
        return {'name': item.name, 'uri': getattr(item, 'uri', None),
                'is_folder': bool(getattr(item, 'is_folder', False)),
                'is_loadable': bool(getattr(item, 'is_loadable', False))}

    def _ensure(self, browser):
        if browser is not self._browser:
            self._browser = browser
            self._current = None
            self._history = []
