"""Security and protocol invariants for the local WebSocket boundary."""
import base64
import hashlib
import json
import os
import socket
import struct
import threading
import time

import pytest

pytest.importorskip("Live")

import Socket as script_socket  # noqa: E402
import Security as security  # noqa: E402
import version as script_version  # noqa: E402

PAIRING_CODE = '042713'
ORIGIN = 'https://musicmantra.app'


def make_server(**kwargs):
    return script_socket.Socket(
        None, kwargs.pop('on_message', lambda *_: None),
        pairing_code=kwargs.pop('pairing_code', PAIRING_CODE), **kwargs
    )


def masked_frame(payload, opcode=0x1, fin=True, rsv=0, masked=True, length=None):
    first = (0x80 if fin else 0) | rsv | opcode
    marker = 0x80 if masked else 0
    actual_length = len(payload)
    encoded_length = actual_length if length is None else length
    if encoded_length <= 125:
        header = bytes([first, marker | encoded_length])
        extension = b''
    elif encoded_length <= 65535:
        header = bytes([first, marker | 126])
        extension = struct.pack('!H', encoded_length)
    else:
        header = bytes([first, marker | 127])
        extension = struct.pack('!Q', encoded_length)
    if not masked:
        return header + extension + payload
    key = b'\x01\x02\x03\x04'
    body = bytes(byte ^ key[index % 4] for index, byte in enumerate(payload))
    return header + extension + key + body


def recv_server_frame(sock, initial=b''):
    buffer = bytearray(initial)

    def take(count):
        while len(buffer) < count:
            chunk = sock.recv(count - len(buffer))
            if not chunk:
                raise ConnectionError('socket closed')
            buffer.extend(chunk)
        result = bytes(buffer[:count])
        del buffer[:count]
        return result

    first, second = struct.unpack('!BB', take(2))
    length = second & 0x7f
    if length == 126:
        length = struct.unpack('!H', take(2))[0]
    elif length == 127:
        length = struct.unpack('!Q', take(8))[0]
    return first & 0x0f, take(length)


def recv_exact(sock, count):
    data = b''
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise ConnectionError('socket closed')
        data += chunk
    return data


def auth_response(challenge, code=PAIRING_CODE):
    return {
        'type': 'pair_request',
        'version': 2,
        'code': code,
        'remember': False,
    }


def authenticate_socket(server, client, code=PAIRING_CODE, initial=b''):
    opcode, payload = recv_server_frame(client, initial)
    assert opcode == 0x1
    challenge = json.loads(payload.decode())
    response = auth_response(challenge, code)
    client.sendall(masked_frame(json.dumps(response).encode()))
    opcode, payload = recv_server_frame(client)
    assert opcode == 0x1
    confirmation = json.loads(payload.decode())
    assert confirmation == {'type': 'auth_ok', 'version': 2}


def handshake_request(method='GET', origin=ORIGIN, key=None, version='13'):
    key = key or base64.b64encode(os.urandom(16)).decode('ascii')
    lines = [
        '%s / HTTP/1.1' % method,
        'Host: 127.0.0.1',
        'Upgrade: websocket',
        'Connection: keep-alive, Upgrade',
        'Sec-WebSocket-Key: %s' % key,
        'Sec-WebSocket-Version: %s' % version,
    ]
    if origin is not None:
        lines.append('Origin: %s' % origin)
    return ('\r\n'.join(lines) + '\r\n\r\n').encode('ascii')


def open_handshake(port):
    sock = socket.create_connection(('127.0.0.1', port), timeout=2)
    sock.sendall(handshake_request())
    response = b''
    while b'\r\n\r\n' not in response:
        response += sock.recv(1024)
    assert b' 101 ' in response.split(b'\r\n', 1)[0]
    unused_header, initial = response.split(b'\r\n\r\n', 1)
    return sock, initial


def handshake_client(port, pairing_code=PAIRING_CODE):
    sock, initial = open_handshake(port)
    authenticate_socket(None, sock, pairing_code, initial)
    return sock


def listen(monkeypatch, **kwargs):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    monkeypatch.setattr(script_socket, 'start_port', port)
    monkeypatch.setattr(script_socket, 'end_port', port)
    server = make_server(**kwargs)
    server.start()
    deadline = time.time() + 2
    while server.socket is None or server.socket.getsockname() != ('127.0.0.1', port):
        if time.time() > deadline:
            raise AssertionError('server did not bind')
        time.sleep(0.01)
    return server, port


@pytest.mark.parametrize('origin,allowed', [
    ('https://musicmantra.app', True),
    ('https://dev.musicmantra.app', True),
    ('http://localhost:3000', False),
    ('http://localhost:3001', False),
    ('http://localhost:3002', False),
    ('http://localhost', False),
    ('http://127.0.0.1:3000', False),
    ('http://[::1]:3000', False),
    ('https://localhost:3000', False),
    ('http://localhost:3000.evil.com', False),
    ('http://192.168.1.20:3000', False),
    ('https://musicmantra.app.evil.com', False),
    ('https://dev.musicmantra.app.evil.com', False),
    ('https://evilmusicmantra.app', False),
    ('https://sub.musicmantra.app', False),
    ('https://dev.dev.musicmantra.app', False),
    ('http://musicmantra.app', False),
    ('http://dev.musicmantra.app', False),
    ('https://musicmantra.app:8443', False),
    ('https://musicmantra.app/', False),
    ('https://mantra.taoflowaudio.com', False),
    ('https://mantra-dev.taoflowaudio.com', False),
    ('null', False),
    (None, False),
    ('', False),
    (' https://musicmantra.app', False),
    ('https://musicmantra.app\r\nX-Evil: yes', False),
])
def test_origin_allow_list(monkeypatch, origin, allowed):
    monkeypatch.setattr(script_socket, 'ALLOWED_WEB_ORIGINS', script_socket.allowed_web_origins({}))
    assert script_socket.is_origin_allowed(origin) is allowed


@pytest.mark.parametrize('environ,local_allowed', [
    ({}, False),
    ({'MANTRA_LOCAL_DEV_ORIGINS': '1'}, True),
    ({'MANTRA_LOCAL_DEV_ORIGINS': '0'}, False),
    ({'MANTRA_LOCAL_DEV_ORIGINS': 'true'}, False),
    ({'MANTRA_LOCAL_DEV_ORIGINS': 'yes'}, False),
    ({'MANTRA_LOCAL_DEV_ORIGINS': ''}, False),
])
def test_local_dev_origins_need_explicit_opt_in(monkeypatch, environ, local_allowed):
    monkeypatch.setattr(script_socket, 'ALLOWED_WEB_ORIGINS', script_socket.allowed_web_origins(environ))
    assert script_socket.is_origin_allowed('http://localhost:3000') is local_allowed
    assert script_socket.is_origin_allowed('http://localhost:3001') is local_allowed
    assert script_socket.is_origin_allowed(ORIGIN) is True


def test_listening_status_message_is_one_line():
    assert script_socket.listening_status_message('192.168.1.20', 39031) == 'websocket opened at 192.168.1.20:39031'


def test_lan_ip_address_falls_back_to_loopback_without_route(monkeypatch):
    class NoRoute:
        def __init__(self, *args):
            raise OSError('network unreachable')
    monkeypatch.setattr(script_socket.socket, 'socket', NoRoute)
    assert script_socket.lan_ip_address() == '127.0.0.1'


def test_pairing_notice_repeats_until_code_expires():
    now = [0.0]
    messages = []
    server = make_server(security_clock=lambda: now[0], pairing_notification_callback=messages.append)
    server.bound_port = 39031

    assert not server.refresh_pairing_notification()
    assert messages == []
    server._pairing_notice_active = True
    assert server.refresh_pairing_notification()
    now[0] = 0.5
    assert not server.refresh_pairing_notification()
    now[0] = 1.0
    assert not server.refresh_pairing_notification()
    now[0] = 3.0
    assert server.refresh_pairing_notification()
    now[0] = 299.0
    assert server.refresh_pairing_notification()
    now[0] = 300.0
    assert not server.refresh_pairing_notification()
    assert messages == ['Mantra pairing code: 042713'] * 3


def test_valid_websocket_handshake_and_accept_value():
    server = make_server()
    connection, client = socket.socketpair()
    key = 'dGhlIHNhbXBsZSBub25jZQ=='
    client.sendall(handshake_request(key=key))
    assert server.perform_handshake(connection) is True
    response = client.recv(4096)
    assert b' 101 ' in response
    assert b'Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=' in response


@pytest.mark.parametrize('request_bytes,status', [
    (handshake_request(method='POST'), b' 405 '),
    (handshake_request(version='12'), b' 400 '),
    (handshake_request(origin=None), b' 403 '),
    (handshake_request(origin='https://evil.example'), b' 403 '),
    (handshake_request(key='not-base64'), b' 400 '),
    (b'GET / HTTP/1.1\r\nBad Header\r\n\r\n', b' 400 '),
])
def test_invalid_handshakes_are_rejected(request_bytes, status):
    connection, client = socket.socketpair()
    client.sendall(request_bytes)
    assert make_server().perform_handshake(connection) is False
    response = client.recv(4096)
    assert status in response


def test_incomplete_handshake_times_out(monkeypatch):
    monkeypatch.setattr(script_socket, 'HANDSHAKE_TIMEOUT_SECONDS', 0.05)
    connection, client = socket.socketpair()
    started = time.monotonic()
    assert make_server().perform_handshake(connection) is False
    assert time.monotonic() - started < 0.5


def test_oversized_handshake_is_rejected():
    connection, client = socket.socketpair()
    request = (
        b'GET / HTTP/1.1\r\nX-Large: '
        + b'a' * script_socket.MAX_HANDSHAKE_BYTES
        + b'\r\n\r\n'
    )
    sender = threading.Thread(target=client.sendall, args=(request,), daemon=True)
    sender.start()
    assert make_server().perform_handshake(connection) is False
    sender.join(timeout=0.5)


def test_valid_pairing_authentication():
    server = make_server()
    connection, client = socket.socketpair()
    worker = threading.Thread(
        target=server._authenticate_connection, args=(connection,)
    )
    worker.start()
    authenticate_socket(server, client)
    worker.join(timeout=1)
    assert not worker.is_alive()


def test_pairing_start_generates_and_displays_code_then_authenticates(tmp_path):
    messages = []
    server = make_server(
        pairing_code=None,
        device_store_path=str(tmp_path / 'devices.json'),
        pairing_notification_callback=messages.append,
    )
    server.bound_port = 39031
    connection, client = socket.socketpair()
    worker = threading.Thread(
        target=server._authenticate_connection, args=(connection,)
    )
    worker.start()

    opcode, payload = recv_server_frame(client)
    assert opcode == 0x1
    assert json.loads(payload.decode())['pairing_available'] is False
    assert server.refresh_pairing_notification() is False
    assert messages == []

    client.sendall(masked_frame(json.dumps({
        'type': 'pairing_start', 'version': 2,
    }).encode()))
    opcode, payload = recv_server_frame(client)
    assert opcode == 0x1
    assert json.loads(payload.decode()) == {
        'type': 'pairing_required',
        'version': 2,
        'expires_in': security.PAIRING_LIFETIME_SECONDS,
    }
    assert len(server.pairing_code) == 6
    assert server.refresh_pairing_notification() is True
    assert messages == ['Mantra pairing code: %s' % server.pairing_code]

    client.sendall(masked_frame(json.dumps({
        'type': 'pair_request',
        'version': 2,
        'code': server.pairing_code,
        'remember': True,
        'device_id': 'device-new-00000001',
        'public_key': _public_jwk(7),
    }).encode()))
    assert json.loads(recv_server_frame(client)[1]) == {
        'type': 'auth_ok', 'version': 2,
    }
    worker.join(timeout=1)
    assert not worker.is_alive()
    assert server.refresh_pairing_notification() is False


def test_interrupted_pairing_can_resume_with_same_live_code():
    pairing = security.PairingManager()
    first, unused_expires_in = pairing.start()
    again, unused_expires_in = pairing.start()
    assert again == first
    assert pairing.available()


@pytest.mark.parametrize('response_factory', [
    lambda challenge: {'type': 'state', 'state': None},
    lambda challenge: {'type': 'pair_request', 'version': 2},
    lambda challenge: auth_response(challenge, code='9999'),
])
def test_missing_or_invalid_authentication_is_rejected(response_factory):
    connection, client = socket.socketpair()
    server = make_server()
    worker = threading.Thread(
        target=server._authenticate_connection, args=(connection,)
    )
    worker.start()
    opcode, payload = recv_server_frame(client)
    challenge = json.loads(payload.decode())
    client.sendall(masked_frame(json.dumps(response_factory(challenge)).encode()))
    worker.join(timeout=1)
    assert not worker.is_alive()
    first_opcode, unused_payload = recv_server_frame(client)
    if first_opcode == 0x1:
        assert recv_server_frame(client)[0] == 0x8
    else:
        assert first_opcode == 0x8


def test_repeated_failed_authentication_has_one_attempt_per_connection():
    for unused_index in range(3):
        connection, client = socket.socketpair()
        worker = threading.Thread(
            target=make_server()._authenticate_connection, args=(connection,)
        )
        worker.start()
        opcode, payload = recv_server_frame(client)
        client.sendall(masked_frame(json.dumps(auth_response(
            json.loads(payload.decode()), code='9999'
        )).encode()))
        worker.join(timeout=1)
        assert not worker.is_alive()
        assert recv_server_frame(client)[0] == 0x1
        assert recv_server_frame(client)[0] == 0x8


def test_pairing_code_is_generated_on_demand_and_replaced_after_use(tmp_path):
    first = make_server(device_store_path=str(tmp_path / 'devices.json'))
    assert first.pairing_code == PAIRING_CODE
    assert first._pairing.consume(PAIRING_CODE) == 'ok'
    next_code, unused_expires_in = first._pairing.start()
    assert len(next_code) == 6
    assert first._pairing.available()


def test_production_pairing_starts_only_when_requested():
    server = script_socket.Socket(None, lambda *_: None)
    assert server.pairing_code is None
    code, expires_in = server._pairing.start()
    assert len(code) == 6
    assert expires_in == security.PAIRING_LIFETIME_SECONDS


def test_expired_pairing_can_be_started_again():
    now = [0]
    pairing = security.PairingManager('042713', lambda: now[0])
    now[0] = security.PAIRING_LIFETIME_SECONDS + 1
    code, expires_in = pairing.start()
    assert len(code) == 6
    assert expires_in == security.PAIRING_LIFETIME_SECONDS


def _public_jwk(private_value):
    point = security._point_multiply(
        private_value, (security.P256_GX, security.P256_GY)
    )
    encode = lambda value: base64.urlsafe_b64encode(
        value.to_bytes(32, 'big')
    ).rstrip(b'=').decode('ascii')
    return {
        'kty': 'EC',
        'crv': 'P-256',
        'x': encode(point[0]),
        'y': encode(point[1]),
        'ext': True,
    }


def _signature(message, private_value, nonce):
    digest = int.from_bytes(hashlib.sha256(message).digest(), 'big')
    point = security._point_multiply(
        nonce, (security.P256_GX, security.P256_GY)
    )
    r = point[0] % security.P256_N
    s = (pow(nonce, security.P256_N - 2, security.P256_N)
         * (digest + r * private_value)) % security.P256_N
    raw = r.to_bytes(32, 'big') + s.to_bytes(32, 'big')
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def test_remembered_device_public_key_persists_and_authenticates(tmp_path):
    path = str(tmp_path / 'devices.json')
    server = make_server(device_store_path=path)
    connection, client = socket.socketpair()
    worker = threading.Thread(
        target=server._authenticate_connection, args=(connection,)
    )
    worker.start()
    opcode, payload = recv_server_frame(client)
    assert opcode == 0x1
    public_key = _public_jwk(7)
    client.sendall(masked_frame(json.dumps({
        'type': 'pair_request',
        'version': 2,
        'code': PAIRING_CODE,
        'remember': True,
        'device_id': 'device-remembered-0001',
        'public_key': public_key,
    }).encode()))
    assert json.loads(recv_server_frame(client)[1]) == {
        'type': 'auth_ok', 'version': 2
    }
    worker.join(timeout=1)
    assert os.stat(path).st_mode & 0o777 == 0o600
    with open(path) as store:
        persisted = json.load(store)
    assert persisted['devices']['device-remembered-0001']['public_key'] == public_key

    restarted = make_server(pairing_code='999999', device_store_path=path)
    connection, client = socket.socketpair()
    worker = threading.Thread(
        target=restarted._authenticate_connection, args=(connection,)
    )
    worker.start()
    unused_opcode, payload = recv_server_frame(client)
    challenge = json.loads(payload.decode())
    client.sendall(masked_frame(json.dumps({
        'type': 'device_auth',
        'version': 2,
        'device_id': 'device-remembered-0001',
        'signature': _signature(
            ('mantra-auth-v2:' + challenge['nonce']).encode('ascii'), 7, 11
        ),
    }).encode()))
    assert json.loads(recv_server_frame(client)[1])['type'] == 'auth_ok'
    worker.join(timeout=1)
    assert not worker.is_alive()


def test_device_signature_must_match_challenge(tmp_path):
    server = make_server(device_store_path=str(tmp_path / 'devices.json'))
    server._devices.remember('device-remembered-0001', _public_jwk(7))
    connection, client = socket.socketpair()
    worker = threading.Thread(
        target=server._authenticate_connection, args=(connection,)
    )
    worker.start()
    unused_opcode, payload = recv_server_frame(client)
    challenge = json.loads(payload.decode())
    client.sendall(masked_frame(json.dumps({
        'type': 'device_auth',
        'version': 2,
        'device_id': 'device-remembered-0001',
        'signature': _signature(b'mantra-auth-v2:wrong-challenge', 7, 13),
    }).encode()))
    worker.join(timeout=1)
    assert recv_server_frame(client)[0] == 0x1
    assert recv_server_frame(client)[0] == 0x8


def test_pairing_expires_and_locks_after_five_attempts():
    now = [0]
    pairing = security.PairingManager('042713', lambda: now[0])
    assert [pairing.consume('999999') for unused in range(5)] == [
        'invalid', 'invalid', 'invalid', 'invalid', 'locked'
    ]
    assert pairing.consume('042713') == 'locked'

    expiring = security.PairingManager('042713', lambda: now[0])
    now[0] = security.PAIRING_LIFETIME_SECONDS + 1
    assert expiring.consume('042713') == 'expired'


def test_lockout_clears_code_until_back_off_ends():
    now = [0]
    pairing = security.PairingManager('042713', lambda: now[0])
    for unused in range(5):
        pairing.consume('999999')
    assert pairing.code is None
    assert pairing.start() == (None, security.PAIRING_LOCKOUT_BASE_SECONDS)
    now[0] = security.PAIRING_LOCKOUT_BASE_SECONDS
    code, unused_expires_in = pairing.start()
    assert len(code) == 6


def _wrong_code(code):
    return '000000' if code != '000000' else '111111'


def _fail_current_code_until_locked(pairing):
    results = [pairing.consume(_wrong_code(pairing.code)) for unused in range(security.MAX_PAIRING_ATTEMPTS)]
    assert results[-1] == 'locked'
    return results


def test_new_code_window_does_not_reset_failed_attempts():
    now = [0]
    pairing = security.PairingManager(None, lambda: now[0])
    pairing.start()
    assert [pairing.consume(_wrong_code(pairing.code)) for unused in range(3)] == ['invalid'] * 3
    now[0] = security.PAIRING_LIFETIME_SECONDS
    pairing.start()
    assert pairing.consume(_wrong_code(pairing.code)) == 'invalid'
    assert pairing.consume(_wrong_code(pairing.code)) == 'locked'


def test_lockout_persists_after_code_window_would_have_expired():
    now = [0]
    pairing = security.PairingManager(None, lambda: now[0])
    code, unused_expires_in = pairing.start()
    for unused in range(4):
        assert pairing.consume(_wrong_code(code)) == 'invalid'
    now[0] = 290
    assert pairing.consume(_wrong_code(code)) == 'locked'
    now[0] = security.PAIRING_LIFETIME_SECONDS
    assert pairing.start() == (None, 290)
    assert pairing.consume(code) == 'locked'
    assert not pairing.available()
    now[0] = 290 + security.PAIRING_LOCKOUT_BASE_SECONDS
    code, unused_expires_in = pairing.start()
    assert len(code) == 6


def test_back_off_doubles_for_each_consecutive_lockout_up_to_cap():
    now = [0]
    pairing = security.PairingManager(None, lambda: now[0])
    expected_waits = [300, 600, 1200, 2400, 3600, 3600]
    for wait in expected_waits:
        assert pairing.start()[0] is not None
        _fail_current_code_until_locked(pairing)
        assert pairing.start() == (None, wait)
        now[0] += wait


def test_successful_pairing_resets_failures_and_back_off():
    now = [0]
    pairing = security.PairingManager(None, lambda: now[0])
    pairing.start()
    _fail_current_code_until_locked(pairing)
    now[0] += security.PAIRING_LOCKOUT_BASE_SECONDS
    code, unused_expires_in = pairing.start()
    assert pairing.consume(code) == 'ok'

    code, unused_expires_in = pairing.start()
    assert [pairing.consume(_wrong_code(code)) for unused in range(4)] == ['invalid'] * 4
    assert pairing.consume(_wrong_code(code)) == 'locked'
    assert pairing.start() == (None, security.PAIRING_LOCKOUT_BASE_SECONDS)


def test_revoking_device_removes_credential_and_active_session(tmp_path):
    path = str(tmp_path / 'devices.json')
    server = make_server(device_store_path=path)
    server._devices.remember('device-remembered-0001', _public_jwk(7))
    active, peer = socket.socketpair()
    server.connection = active
    server._connection_devices[active] = 'device-remembered-0001'
    server.revoke_device('device-remembered-0001')
    assert server.connection is None
    assert server._devices.get('device-remembered-0001') is None
    assert peer.recv(1) == b''


def test_authenticated_revocation_removes_device_without_invoking_application(tmp_path):
    invoked = []
    server = make_server(
        device_store_path=str(tmp_path / 'devices.json'),
        on_message=lambda message, connection: invoked.append(message),
    )
    server._devices.remember('device-remembered-0001', _public_jwk(7))
    connection, client = socket.socketpair()
    server.connection = connection
    server._connection_devices[connection] = 'device-remembered-0001'
    client.sendall(masked_frame(json.dumps({
        'type': 'revoke_device',
        'version': 2,
        'device_id': 'device-remembered-0001',
    }).encode()))
    message = server.receive_message(connection)
    assert server._revoke_requested_device(connection, message) is True
    assert server._devices.get('device-remembered-0001') is None
    assert invoked == []
    assert json.loads(recv_server_frame(client)[1]) == {
        'type': 'device_revoked', 'version': 2, 'device_id': 'device-remembered-0001'
    }
    assert security.DeviceStore(str(tmp_path / 'devices.json')).get('device-remembered-0001') is None


def test_authenticated_client_cannot_revoke_another_device(tmp_path):
    server = make_server(device_store_path=str(tmp_path / 'devices.json'))
    server._devices.remember('device-remembered-0001', _public_jwk(7))
    server._devices.remember('device-remembered-0002', _public_jwk(9))
    connection, client = socket.socketpair()
    server.connection = connection
    server._connection_devices[connection] = 'device-remembered-0001'
    client.sendall(masked_frame(json.dumps({
        'type': 'revoke_device',
        'version': 2,
        'device_id': 'device-remembered-0002',
    }).encode()))

    assert server._revoke_requested_device(
        connection, server.receive_message(connection)
    ) is True
    assert json.loads(recv_server_frame(client)[1]) == {
        'type': 'error',
        'code': 'BAD_REQUEST',
        'message': 'Cannot revoke a different device identity',
    }
    assert server._devices.get('device-remembered-0001') is not None
    assert server._devices.get('device-remembered-0002') is not None


def test_unauthenticated_client_cannot_invoke_application_callback(monkeypatch):
    invoked = []
    server, port = listen(monkeypatch, on_message=lambda message, connection: invoked.append(message))
    client = socket.create_connection(('127.0.0.1', port), timeout=2)
    try:
        client.sendall(handshake_request())
        response = b''
        while b'\r\n\r\n' not in response:
            response += client.recv(1024)
        unused_header, initial = response.split(b'\r\n\r\n', 1)
        opcode, payload = recv_server_frame(client, initial)
        challenge = json.loads(payload.decode())
        client.sendall(masked_frame(json.dumps(
            auth_response(challenge, code='9999')
        ).encode()))
        recv_server_frame(client)
        time.sleep(0.05)
        assert invoked == []
    finally:
        client.close()
        server.disconnect()


def test_auth_challenge_reports_script_and_protocol_versions(monkeypatch):
    server, port = listen(monkeypatch)
    client, initial = open_handshake(port)
    try:
        unused_opcode, payload = recv_server_frame(client, initial)
        challenge = json.loads(payload.decode())
        assert challenge['script_version'] == script_version.__version__
        assert challenge['protocol_version'] == script_version.PROTOCOL_VERSION
    finally:
        client.close()
        server.disconnect()


def test_oversized_and_noncanonical_lengths_are_rejected_before_payload_read():
    for frame in (
        b'\x81\xff' + struct.pack('!Q', script_socket.MAX_MESSAGE_BYTES + 1),
        b'\x81\xfe' + struct.pack('!H', 125),
        b'\x81\xff' + struct.pack('!Q', 1 << 63),
    ):
        connection, client = socket.socketpair()
        client.sendall(frame)
        with pytest.raises(script_socket.WebSocketProtocolError):
            make_server().receive_message(connection)


@pytest.mark.parametrize('frame', [
    masked_frame(b'hello', masked=False),
    masked_frame(b'hello', opcode=0x2),
    masked_frame(b'hello', opcode=0x0),
    masked_frame(b'hello', fin=False),
    masked_frame(b'hello', rsv=0x40),
    masked_frame(b'', opcode=0x9, fin=False),
    masked_frame(b'x' * 126, opcode=0x9),
])
def test_malformed_frames_are_rejected(frame):
    connection, client = socket.socketpair()
    client.sendall(frame)
    with pytest.raises(script_socket.WebSocketProtocolError):
        make_server().receive_message(connection)


def test_text_frame_decoding_and_invalid_utf8():
    server = make_server()
    connection, client = socket.socketpair()
    client.sendall(masked_frame(b'hello'))
    assert server.receive_message(connection) == 'hello'

    invalid_connection, invalid_client = socket.socketpair()
    invalid_client.sendall(masked_frame(b'\xff'))
    with pytest.raises(script_socket.WebSocketProtocolError) as error:
        server.receive_message(invalid_connection)
    assert error.value.close_code == 1007


def test_ping_is_answered_with_pong_and_reading_continues():
    connection, client = socket.socketpair()
    client.sendall(
        masked_frame(b'probe', opcode=0x9) + masked_frame(b'next')
    )
    assert make_server().receive_message(connection) == 'next'
    opcode, payload = recv_server_frame(client)
    assert (opcode, payload) == (0xa, b'probe')


def test_close_frame_is_echoed():
    connection, client = socket.socketpair()
    client.sendall(masked_frame(struct.pack('!H', 1000), opcode=0x8))
    assert make_server().receive_message(connection) is None
    assert recv_server_frame(client) == (0x8, struct.pack('!H', 1000))


def test_unsolicited_pong_is_ignored_and_reading_continues():
    connection, client = socket.socketpair()
    client.sendall(masked_frame(b'ignored', opcode=0xa) + masked_frame(b'next'))
    assert make_server().receive_message(connection) == 'next'
    client.settimeout(0.05)
    with pytest.raises(socket.timeout):
        client.recv(1)


def test_slow_incomplete_frame_is_bounded(monkeypatch):
    connection, client = socket.socketpair()
    server = make_server()
    client.sendall(masked_frame(b'hello')[:2])
    started = time.monotonic()
    assert server.receive_message(
        connection, deadline=time.monotonic() + 0.05
    ) is None
    assert time.monotonic() - started < 0.5


def test_idle_connection_is_bounded(monkeypatch):
    monkeypatch.setattr(script_socket, 'IDLE_TIMEOUT_SECONDS', 0.05)
    connection, unused_client = socket.socketpair()
    started = time.monotonic()
    assert make_server().receive_message(connection) is None
    assert time.monotonic() - started < 0.5


def test_authenticated_connection_replacement_closes_old_only(monkeypatch):
    connections = []
    server, port = listen(
        monkeypatch, on_connect_callback=lambda connection: connections.append(connection)
    )
    server._devices.remember('device-remembered-0001', _public_jwk(7))
    first = handshake_client(port)
    second, initial = open_handshake(port)
    opcode, payload = recv_server_frame(second, initial)
    assert opcode == 0x1
    nonce = json.loads(payload.decode())['nonce']
    second.sendall(masked_frame(json.dumps({
        'type': 'device_auth',
        'version': 2,
        'device_id': 'device-remembered-0001',
        'signature': _signature(
            ('mantra-auth-v2:' + nonce).encode('ascii'), 7, 17
        ),
    }).encode()))
    assert recv_server_frame(second)[0] == 0x1
    try:
        deadline = time.time() + 1
        while len(connections) < 2 and time.time() < deadline:
            time.sleep(0.01)
        assert len(connections) == 2
        assert server.connection is not first
        with pytest.raises(ConnectionError):
            recv_exact(first, 1)
    finally:
        first.close()
        second.close()
        server.disconnect()


def test_shutdown_closes_listener_active_and_pending_connections(monkeypatch):
    server, port = listen(monkeypatch)
    authenticated = handshake_client(port)
    pending = socket.create_connection(('127.0.0.1', port), timeout=1)
    try:
        server.disconnect()
        authenticated.settimeout(1)
        pending.settimeout(1)
        assert authenticated.recv(1) == b''
        assert pending.recv(1) == b''
    finally:
        authenticated.close()
        pending.close()


def test_connection_worker_limit_rejects_excess_pending_clients(monkeypatch):
    monkeypatch.setattr(script_socket, 'MAX_CONNECTION_THREADS', 2)
    server, port = listen(monkeypatch)
    clients = [
        socket.create_connection(('127.0.0.1', port), timeout=2),
        socket.create_connection(('127.0.0.1', port), timeout=2),
    ]
    rejected = socket.create_connection(('127.0.0.1', port), timeout=2)
    try:
        rejected.settimeout(1)
        assert rejected.recv(1) == b''
    finally:
        for client in clients:
            client.close()
        rejected.close()
        server.disconnect()
