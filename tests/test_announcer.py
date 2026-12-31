"""mDNS announcement of musicmantra.local, with zeroconf replaced by a fake."""
import time
import types

import pytest

import Announcer as announcer  # noqa: E402


def fake_zeroconf_module(taken=False):
    created = []

    class NonUniqueNameException(Exception):
        pass

    class Zeroconf(object):
        def __init__(self, interfaces):
            self.interfaces = list(interfaces)
            self.registered = []
            self.closed = False
            created.append(self)

        def register_service(self, info, allow_name_change=False):
            assert allow_name_change is False
            if taken:
                raise NonUniqueNameException()
            self.registered.append(info)

        def close(self):
            self.closed = True

    class ServiceInfo(object):
        def __init__(self, type_, name, port=None, server=None, parsed_addresses=None):
            self.type = type_
            self.name = name
            self.port = port
            self.server = server
            self.parsed_addresses = parsed_addresses

    module = types.SimpleNamespace(
        Zeroconf=Zeroconf, ServiceInfo=ServiceInfo, NonUniqueNameException=NonUniqueNameException)
    return module, created


def wait_until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    return condition()


@pytest.fixture
def lan(monkeypatch):
    monkeypatch.setattr(announcer, 'lan_ipv4_addresses', lambda: ['192.168.1.20'])


def test_announces_musicmantra_host_on_the_bound_port(monkeypatch, lan):
    module, created = fake_zeroconf_module()
    monkeypatch.setattr(announcer, 'load_zeroconf', lambda: module)
    notices = []
    mdns = announcer.Announcer(lambda: 39032, notices.append)

    mdns.start()
    assert wait_until(lambda: created and created[0].registered)
    info = created[0].registered[0]
    assert (info.type, info.server, info.port) == ('_musicmantra._tcp.local.', 'musicmantra.local.', 39032)
    assert info.parsed_addresses == ['192.168.1.20']
    assert created[0].interfaces == ['192.168.1.20']

    mdns.stop()
    assert created[0].closed
    assert notices == []


def test_taken_name_is_reported_once_and_not_renamed(monkeypatch, lan):
    module, created = fake_zeroconf_module(taken=True)
    monkeypatch.setattr(announcer, 'load_zeroconf', lambda: module)
    notices = []
    mdns = announcer.Announcer(lambda: 39031, notices.append)

    mdns.start()
    assert wait_until(lambda: notices)
    mdns.stop()

    assert notices == [announcer.NAME_TAKEN_MESSAGE]
    assert created and all(zc.closed and not zc.registered for zc in created)


def test_missing_zeroconf_is_logged_without_raising(monkeypatch):
    def unavailable():
        raise ImportError('No module named zeroconf')

    monkeypatch.setattr(announcer, 'load_zeroconf', unavailable)
    notices = []
    mdns = announcer.Announcer(lambda: 39031, notices.append)

    mdns.start()
    mdns.stop()

    assert not mdns._thread.is_alive()
    assert notices == []
