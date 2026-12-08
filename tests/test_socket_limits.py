"""Frame and origin limits enforced by the WebSocket server."""
import socket
import struct
import threading

import pytest

pytest.importorskip("Live")

import Socket as script_socket  # noqa: E402


def make_server():
    return script_socket.Socket(None, lambda *_: None)


def masked_frame(payload, opcode=0x1):
    key = b'\x01\x02\x03\x04'
    body = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return bytes([0x80 | opcode, 0x80 | len(payload)]) + key + body


def test_oversized_frame_is_rejected_before_reading_payload():
    a, b = socket.socketpair()
    b.sendall(bytes([0x81, 0xFF]) + struct.pack('!Q', 2 ** 40) + b'\x00' * 4)
    assert make_server().receive_message(a) is None


def test_small_frame_is_decoded():
    a, b = socket.socketpair()
    b.sendall(masked_frame(b'hello'))
    assert make_server().receive_message(a) == 'hello'


def test_truncated_header_returns_none():
    a, b = socket.socketpair()
    b.sendall(b'\x81')
    b.close()
    assert make_server().receive_message(a) is None


def test_oversized_handshake_is_rejected():
    a, b = socket.socketpair()
    junk = b'GET / HTTP/1.1\r\n' + b'X: ' + b'a' * (script_socket.MAX_HANDSHAKE_BYTES + 100)
    threading.Thread(target=lambda: b.sendall(junk), daemon=True).start()
    assert make_server().perform_handshake(a) is False


@pytest.mark.parametrize('origin,allowed', [
    ('https://mantra.taoflowaudio.com', True),
    ('http://localhost:3000', True),
    ('https://mantra.taoflowaudio.com.evil.com', False),
    ('http://mantra.taoflowaudio.com', False),
    ('null', False),
])
def test_origin_allow_list(origin, allowed):
    assert script_socket.is_origin_allowed(origin) is allowed
