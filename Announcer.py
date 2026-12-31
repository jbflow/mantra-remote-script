# Adapted from LiveOSCQuery (https://github.com/gluon/LiveOSCQuery), app/announcing.py and app/paths.py.
# SPDX-FileCopyrightText: 2026 Julien Bayle
# SPDX-License-Identifier: MIT
#
# MIT License
#
# Copyright (c) 2026 Julien Bayle
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
"""Announce the Mantra WebSocket server as musicmantra.local on the LAN, over mDNS.

Browsers on other devices then reach it at ws://musicmantra.local:<port>. The announcer runs on its
own thread: importing zeroconf and waiting for the socket to bind take time, and Live's main thread
must not wait for either. Nothing here raises into the script; failures are logged and retried.
"""
import importlib.util
import os
import sys
import threading

try:
    from .Logging import logger
except ImportError:
    import logging
    logger = logging.getLogger("mantra")

VENDOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
SERVICE_TYPE = "_musicmantra._tcp.local."
SERVICE_NAME = "musicmantra." + SERVICE_TYPE
HOST_NAME = "musicmantra.local."
NAME_TAKEN_MESSAGE = "musicmantra.local is already taken on this network, so Mantra is not announced"
POLL_SECONDS = 0.5      # until the socket is bound
WATCH_SECONDS = 2.0     # how often the port and addresses are checked once announced
RETRY_SECONDS = 10.0    # after a failure or a taken name


class NameTaken(Exception):
    pass


def _add_vendor_packages():
    for name in ("ifaddr", "zeroconf"):
        path = os.path.join(VENDOR, name)
        if path not in sys.path:
            sys.path.insert(0, path)


def _import_ifaddr():
    # ifaddr needs CPython's ctypes package. Live's Python has only the C module _ctypes, under the
    # name ctypes, so the package in vendor/cpython-ctypes is loaded over it for the import of ifaddr
    # and then removed again, leaving sys.modules as Live had it.
    _add_vendor_packages()
    if "ifaddr" in sys.modules:
        return sys.modules["ifaddr"]
    import ctypes
    if hasattr(ctypes, "c_uint8"):
        import ifaddr
        return ifaddr
    saved = {name: sys.modules.get(name) for name in ("ctypes", "_ctypes")}
    folder = os.path.join(VENDOR, "cpython-ctypes", "ctypes")
    sys.modules["_ctypes"] = ctypes
    try:
        spec = importlib.util.spec_from_file_location(
            "ctypes", os.path.join(folder, "__init__.py"), submodule_search_locations=[folder])
        package = importlib.util.module_from_spec(spec)
        sys.modules["ctypes"] = package
        spec.loader.exec_module(package)
        import ifaddr
    finally:
        for name in [n for n in sys.modules if n == "ctypes" or n.startswith("ctypes.")]:
            del sys.modules[name]
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
    return ifaddr


def load_zeroconf():
    _add_vendor_packages()
    _import_ifaddr()
    import zeroconf
    return zeroconf


def lan_ipv4_addresses():
    ifaddr = _import_ifaddr()
    addresses = set()
    for adapter in ifaddr.get_adapters():
        for ip in adapter.ips:
            if ip.is_IPv4 and not ip.ip.startswith(("127.", "169.254.")):
                addresses.add(ip.ip)
    return sorted(addresses)


def _withdraw(announced):
    if announced is not None:
        try:
            announced[0].close()    # also sends the goodbye packets
        except Exception as error:
            logger.warning("Error withdrawing %s: %s", HOST_NAME, error)
    return None


class Announcer(object):
    def __init__(self, port_source, notify):
        """port_source() returns the bound port, or None until the socket is listening; notify(text)
        is called from the announcer's thread when the name is taken on the network."""
        self._port_source = port_source
        self._notify = notify
        self._stopping = threading.Event()
        self._thread = None
        self._taken = False
        self._last_error = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name="mantra-announcer", daemon=True)
        self._thread.start()

    def stop(self, timeout=0.5):
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self):
        try:
            zeroconf = load_zeroconf()
        except Exception as error:
            logger.warning("Not announcing %s: %s: %s", HOST_NAME, type(error).__name__, error)
            return
        announced = None    # (Zeroconf instance, port, addresses) while the name is ours
        while not self._stopping.is_set():
            delay = POLL_SECONDS
            try:
                port = self._port_source()
                if port is None:
                    announced = _withdraw(announced)
                else:
                    addresses = lan_ipv4_addresses()
                    if announced is None or announced[1:] != (port, addresses):
                        announced = _withdraw(announced)
                        announced = self._announce(zeroconf, port, addresses)
                    delay = WATCH_SECONDS
            except NameTaken:
                if not self._taken:
                    self._taken = True
                    logger.warning(NAME_TAKEN_MESSAGE)
                    self._notify(NAME_TAKEN_MESSAGE)
                delay = RETRY_SECONDS
            except Exception as error:
                message = "Not announcing %s: %s: %s" % (HOST_NAME, type(error).__name__, error)
                if message != self._last_error:
                    self._last_error = message
                    logger.warning(message)
                delay = RETRY_SECONDS
            self._stopping.wait(delay)
        _withdraw(announced)

    def _announce(self, zeroconf, port, addresses):
        if not addresses:
            raise OSError("no IPv4 address on this computer")
        zc = zeroconf.Zeroconf(interfaces=addresses)
        try:
            info = zeroconf.ServiceInfo(
                SERVICE_TYPE, SERVICE_NAME, port=port, server=HOST_NAME, parsed_addresses=addresses)
            zc.register_service(info, allow_name_change=False)
        except zeroconf.NonUniqueNameException:
            zc.close()
            raise NameTaken()
        except Exception:
            zc.close()
            raise
        self._taken = False
        self._last_error = None
        logger.info("Announcing %s on port %s at %s", HOST_NAME, port, ", ".join(addresses))
        return zc, port, addresses
