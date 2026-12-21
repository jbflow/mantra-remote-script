"""State push over the WebSocket: a snapshot arrives on connect, and again after every executed
batch. This matches what Mantra actually sends (Socket's on_connect_callback queues a sentinel for
the main-thread timer, which then calls send_state(); _handle_message's 'intent' branch calls it
directly, already running on that timer) -- down to the wire contract, not the threading plumbing.

Mantra itself needs Ableton's ControlSurface (unavailable outside Live), so _Script replicates the
relevant parts of Mantra._handle_message/send_state, exactly like test_mip_contract.py does.
"""
import base64
import hashlib
import json
import os
import socket
import struct
import time
import threading
import tempfile

import pytest

Live = pytest.importorskip("Live")

import Socket as script_socket  # noqa: E402
import Security as security  # noqa: E402
from Protocol import Protocol  # noqa: E402
from State import StatePublisher  # noqa: E402
from handlers import execute_batch  # noqa: E402

PAIRING_CODE = '042713'
DEVICE_ID = 'device-state-report-001'
DEVICE_PRIVATE = 7


def _encode_coordinate(value):
    return base64.urlsafe_b64encode(value.to_bytes(32, 'big')).rstrip(b'=').decode('ascii')


def _public_jwk():
    point = security._point_multiply(
        DEVICE_PRIVATE, (security.P256_GX, security.P256_GY)
    )
    return {
        'kty': 'EC',
        'crv': 'P-256',
        'x': _encode_coordinate(point[0]),
        'y': _encode_coordinate(point[1]),
        'ext': True,
    }


def _device_signature(nonce):
    message = ('mantra-auth-v2:' + nonce).encode('ascii')
    digest = int.from_bytes(hashlib.sha256(message).digest(), 'big')
    signing_nonce = 17
    point = security._point_multiply(
        signing_nonce, (security.P256_GX, security.P256_GY)
    )
    r = point[0] % security.P256_N
    s = (
        pow(signing_nonce, security.P256_N - 2, security.P256_N)
        * (digest + r * DEVICE_PRIVATE)
    ) % security.P256_N
    raw = r.to_bytes(32, 'big') + s.to_bytes(32, 'big')
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


class _Script:
    def __init__(self, song, application):
        self.protocol = Protocol(self)
        self.song = song
        self.application = application
        self.socket = None
        self.publisher = StatePublisher(lambda: self.song, lambda: self.application,
                                        lambda message: self.socket.send_message(message))

    def execute_batch(self, envelopes):
        return execute_batch(envelopes, self.song, self.application)

    def send_state(self):
        self.publisher.publish(force=True)

    def on_connect(self, connection):
        self.send_state()

    def on_message(self, text, connection):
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

    def __init__(self, port, pairing_code=PAIRING_CODE):
        self.sock = self._connect(port)
        self.buffer = b''
        key = base64.b64encode(os.urandom(16)).decode('ascii')
        self.sock.sendall(('GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nOrigin: https://mantra.taoflowaudio.com\r\nUpgrade: websocket\r\n'
                           'Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n'
                           % key).encode('ascii'))
        response = b''
        while b'\r\n\r\n' not in response:
            response += self.sock.recv(1024)
        assert b' 101 ' in response.split(b'\r\n')[0]
        self.buffer = response.split(b'\r\n\r\n', 1)[1]
        challenge = self.recv_json()
        self.send_json({
            'type': 'device_auth',
            'version': 2,
            'device_id': DEVICE_ID,
            'signature': _device_signature(challenge['nonce']),
        })
        confirmation = self.recv_json()
        assert confirmation == {
            'type': 'auth_ok',
            'version': 2,
        }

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
        elif length == 127:
            length = struct.unpack('!Q', self._recv_exact(8))[0]
        return json.loads(self._recv_exact(length).decode('utf-8'))

    def _recv_exact(self, count):
        while len(self.buffer) < count:
            chunk = self.sock.recv(count - len(self.buffer))
            if not chunk:
                raise ConnectionError('script closed the connection')
            self.buffer += chunk
        data, self.buffer = self.buffer[:count], self.buffer[count:]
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
    store_directory = tempfile.TemporaryDirectory()
    server = script_socket.Socket(
        None,
        on_message,
        on_connect_callback=on_connect,
        pairing_code=PAIRING_CODE,
        device_store_path=store_directory.name + '/devices.json',
    )
    server._test_store_directory = store_directory
    server._devices.remember(DEVICE_ID, _public_jwk())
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

    client.send_json({'type': 'intent', 'payload': [{
        'version': '0.3', 'id': 'workflow-step-1', 'timestamp': 1, 'source': 'ui',
        'domain': 'structure', 'intent': {'action': 'create_track', 'role': 'bass', 'type': 'midi'},
    }]})
    ack = client.recv_json()
    result = client.recv_json()
    state_message = client.recv_json()

    assert ack == {'type': 'ack', 'ids': ['workflow-step-1'], 'status': 'accepted'}
    assert result['type'] == 'result' and result['id'] == 'workflow-step-1' and result['status'] == 'ok'
    assert state_message['type'] == 'state'
    assert state_message['state']['tracks'][0]['name'] == 'Bass'


def test_reconnect_receives_fresh_state_and_keeps_server_listening(song, named_track, monkeypatch):
    track = named_track('Before')
    script = _Script(song, Live.Application.get_application())
    script.socket, port = _listen_on_free_port(monkeypatch, script.on_message, script.on_connect)
    first = _Client(port)
    original = first.recv_json()['state']
    first.close()
    track.name = 'After'
    second = _Client(port)
    try:
        refreshed = second.recv_json()['state']
        assert refreshed['tracks'][0]['name'] == 'After'
        assert refreshed['session_id'] == original['session_id']
        assert next(e['id'] for e in refreshed['entities'] if e['name'] == 'After') == next(
            e['id'] for e in original['entities'] if e['name'] == 'Before')
        track.name = 'Edited outside Mantra'
        script.publisher.publish()
        assert second.recv_json()['state']['tracks'][0]['name'] == 'Edited outside Mantra'
    finally:
        second.close()
        script.socket.disconnect()


def test_large_session_snapshot_over_websocket(song, named_track, monkeypatch):
    for index in range(120):
        track = named_track('Track %d' % index)
        track.insert_device('Compressor')
    script = _Script(song, Live.Application.get_application())
    script.socket, port = _listen_on_free_port(monkeypatch, script.on_message, script.on_connect)
    client = _Client(port)
    try:
        state = client.recv_json()['state']
        assert len(json.dumps(state).encode('utf-8')) > 65535
        assert len(state['tracks']) == 120
        assert len([e for e in state['entities'] if e['type'] == 'device' and e['name'] == 'Compressor']) == 120
    finally:
        client.close()
        script.socket.disconnect()


def test_slow_client_does_not_block_publisher_and_is_disconnected():
    class SlowConnection:
        def __init__(self):
            self.started = threading.Event()
            self.released = threading.Event()
            self.closed = threading.Event()

        def sendall(self, frame):
            self.started.set()
            self.released.wait(timeout=5)

        def shutdown(self, how):
            self.closed.set()
            self.released.set()

        def close(self):
            self.closed.set()

        def settimeout(self, timeout):
            pass

    server = script_socket.Socket(None, lambda message, connection: None)
    connection = SlowConnection()
    server.connection = connection
    sender = threading.Thread(target=server._send_loop)
    sender.start()
    try:
        assert server.send_message('first')
        assert connection.started.wait(timeout=1)
        for _ in range(server._outgoing.maxsize):
            assert server.send_message('pending')
        assert server.send_message('overflow') is False
        assert connection.closed.is_set()
        assert server.connection is None
    finally:
        server.disconnect()
        connection.released.set()
        sender.join(timeout=2)
    assert not sender.is_alive()
