"""State push over the WebSocket: a snapshot arrives on connect, and again after every executed
batch. This matches what Mantra actually sends (Socket's on_connect_callback queues a sentinel for
the main-thread timer, which then calls send_state(); _handle_message's 'intent' branch calls it
directly, already running on that timer) -- down to the wire contract, not the threading plumbing.

Mantra itself needs Ableton's ControlSurface (unavailable outside Live), so _Script replicates the
relevant parts of Mantra._handle_message/send_state, exactly like test_mip_contract.py does.
"""
import base64
import json
import os
import socket
import struct
import time

import pytest

Live = pytest.importorskip("Live")

import Socket as script_socket  # noqa: E402
from Protocol import Protocol  # noqa: E402
from State import build_state  # noqa: E402
from handlers import execute_batch  # noqa: E402


class _Script:
    def __init__(self, song, application):
        self.protocol = Protocol(self)
        self.song = song
        self.application = application
        self.socket = None

    def execute_batch(self, envelopes):
        return execute_batch(envelopes, self.song, self.application)

    def send_state(self):
        state = build_state(self.song, self.application)
        self.socket.send_message(json.dumps({'type': 'state', 'state': state}))

    def on_connect(self):
        self.send_state()

    def on_message(self, text):
        kind, response = self.protocol.parse_message(text)
        if kind == 'intent':
            self.socket.send_message(json.dumps(response['ack']))
            for result in response['results']:
                self.socket.send_message(json.dumps({'type': 'result', **result}))
            self.send_state()
        else:
            self.socket.send_message(json.dumps(response))


class _Client:
    """A minimal WebSocket client: masked text frames out, unmasked frames back."""

    def __init__(self, port):
        self.sock = self._connect(port)
        key = base64.b64encode(os.urandom(16)).decode('ascii')
        self.sock.sendall(('GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\n'
                           'Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n'
                           % key).encode('ascii'))
        response = b''
        while b'\r\n\r\n' not in response:
            response += self.sock.recv(1024)
        assert b' 101 ' in response.split(b'\r\n')[0]

    @staticmethod
    def _connect(port):
        deadline = time.time() + 5
        while True:
            try:
                return socket.create_connection(('127.0.0.1', port), timeout=5)
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.05)

    def send_json(self, message):
        payload = json.dumps(message).encode('utf-8')
        mask = os.urandom(4)
        header = bytes([0x81, 0x80 | len(payload)]) if len(payload) <= 125 else (
            bytes([0x81, 0x80 | 126]) + struct.pack('!H', len(payload)))
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def recv_json(self):
        length = self._recv_exact(2)[1] & 0x7F
        if length == 126:
            length = struct.unpack('!H', self._recv_exact(2))[0]
        return json.loads(self._recv_exact(length).decode('utf-8'))

    def _recv_exact(self, count):
        data = b''
        while len(data) < count:
            chunk = self.sock.recv(count - len(data))
            if not chunk:
                raise ConnectionError('script closed the connection')
            data += chunk
        return data

    def close(self):
        self.sock.close()


def _listen_on_free_port(monkeypatch, on_message, on_connect):
    """Binds a free port and starts a Socket listening on it.

    monkeypatch (not a short-lived `with` block) keeps start_port/end_port patched until the
    calling test ends, giving the Socket's accept thread time to read them before they're
    reverted -- otherwise the thread races the patch and may bind the wrong port.
    """
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    monkeypatch.setattr(script_socket, 'start_port', port)
    monkeypatch.setattr(script_socket, 'end_port', port)
    server = script_socket.Socket(None, on_message, on_connect_callback=on_connect)
    server.start()
    return server, port


# Socket.disconnect() also closes the listening socket, and its accept loop then spins logging
# errors (see test_mip_contract.py). Connections are kept open until the process exits instead.
_KEEP_OPEN = []


def test_state_is_sent_on_connect(song, named_track, monkeypatch):
    named_track('Drums')
    script = _Script(song, Live.Application.get_application())
    script.socket, port = _listen_on_free_port(monkeypatch, script.on_message, script.on_connect)
    client = _Client(port)
    _KEEP_OPEN.append((script, client))

    message = client.recv_json()
    assert message['type'] == 'state'
    assert message['state']['tracks'][0]['name'] == 'Drums'


def test_state_is_sent_after_an_executed_batch(song, monkeypatch):
    script = _Script(song, Live.Application.get_application())
    script.socket, port = _listen_on_free_port(monkeypatch, script.on_message, script.on_connect)
    client = _Client(port)
    _KEEP_OPEN.append((script, client))

    client.recv_json()  # the state pushed on connect

    client.send_json({'type': 'intent', 'payload': {'domain': 'structure', 'intent': {
        'action': 'create_track', 'role': 'bass', 'type': 'midi'}}})
    client.recv_json()  # ack
    client.recv_json()  # result
    state_message = client.recv_json()

    assert state_message['type'] == 'state'
    assert state_message['state']['tracks'][0]['name'] == 'Bass'
