import base64
import hashlib
import hmac
import json
import os
import queue
import secrets
import select
import socket
import struct
import threading
import time
import string
from threading import Thread, Lock
from urllib.parse import urlparse

try:
    from .Logging import logger
except ImportError:
    import logging
    logger = logging.getLogger("mantra")

try:
    from .port_range import start_port, end_port
except ImportError:
    start_port = 39031
    end_port = 39038

MAX_MESSAGE_BYTES = 1024 * 1024
MAX_HANDSHAKE_BYTES = 8192
MAX_CONTROL_BYTES = 125
HANDSHAKE_TIMEOUT_SECONDS = 5
AUTH_TIMEOUT_SECONDS = 5
FRAME_TIMEOUT_SECONDS = 15
IDLE_TIMEOUT_SECONDS = 300
SEND_TIMEOUT_SECONDS = 5
MAX_CONNECTION_THREADS = 4
OUTGOING_QUEUE_SIZE = 32
AUTH_PROTOCOL_VERSION = 1
ALLOWED_WEB_ORIGINS = (
    'https://mantra.taoflowaudio.com',
    'http://localhost:3000',
)
DEFAULT_PAIRING_TOKEN_PATH = os.path.join(
    os.path.expanduser('~'), '.mantra', 'pairing-token'
)
HEADER_NAME_CHARACTERS = set(string.ascii_letters + string.digits + "!#$%&'*+-.^_`|~")


class WebSocketProtocolError(Exception):
    def __init__(self, message, close_code=1002):
        super().__init__(message)
        self.close_code = close_code


def is_origin_allowed(origin):
    """Return whether Origin is one of the exact browser origins Mantra supports."""
    if not isinstance(origin, str) or not origin or origin != origin.strip():
        return False
    if '\r' in origin or '\n' in origin or origin.endswith('/'):
        return False
    try:
        parsed = urlparse(origin.lower())
        if (
            parsed.scheme not in ('http', 'https')
            or parsed.username is not None
            or parsed.password is not None
            or parsed.hostname is None
            or parsed.path
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            return False
        parsed.port
    except (ValueError, UnicodeError):
        return False
    return origin.lower() in ALLOWED_WEB_ORIGINS


def create_pairing_token():
    return secrets.token_urlsafe(32)


def read_pairing_token(path):
    try:
        with open(path, 'r') as token_file:
            token = token_file.read(4096).strip()
        if (
            32 <= len(token) <= 256
            and all(
                character in string.ascii_letters + string.digits + '_-'
                for character in token
            )
        ):
            return token
    except OSError:
        return None
    logger.warning('Existing Mantra pairing token was invalid; regenerating it')
    return None


def write_pairing_token(path, token):
    directory = os.path.dirname(path)
    if directory:
        if not os.path.isdir(directory):
            os.makedirs(directory, mode=0o700)
        os.chmod(directory, 0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(descriptor, token.encode('ascii') + b'\n')
    finally:
        os.close(descriptor)
    os.chmod(path, 0o600)


class Socket(Thread):
    def __init__(
        self,
        c_instance,
        on_message_callback,
        on_connect_callback=None,
        pairing_token=None,
        pairing_token_path=None,
        pairing_notification_callback=None,
    ):
        Thread.__init__(self)
        self._c_instance = c_instance
        self._on_message_callback = on_message_callback
        self._on_connect_callback = on_connect_callback
        self._pairing_notification_callback = pairing_notification_callback
        self._pairing_token_path = pairing_token_path or DEFAULT_PAIRING_TOKEN_PATH
        persisted_token = None
        if pairing_token is None and (pairing_token_path is not None or c_instance is not None):
            persisted_token = read_pairing_token(self._pairing_token_path)
        self._pairing_token = pairing_token or persisted_token or create_pairing_token()
        self.socket = None
        self.connection = None
        self._connection_lock = Lock()
        self._wire_lock = Lock()
        self._threads_lock = Lock()
        self._auth_lock = Lock()
        self._outgoing = queue.Queue(maxsize=OUTGOING_QUEUE_SIZE)
        self._stopping = False
        self._connections = set()
        self._handler_threads = set()
        self._sender_thread = None
        self.daemon = True

        if pairing_token_path is not None or c_instance is not None:
            self._store_pairing_token()

    def _store_pairing_token(self):
        try:
            write_pairing_token(self._pairing_token_path, self._pairing_token)
        except OSError as error:
            logger.error('Unable to store Mantra pairing token: %s', error)
            return
        message = 'Mantra pairing token saved to %s' % self._pairing_token_path
        try:
            if self._pairing_notification_callback is not None:
                self._pairing_notification_callback(message)
            elif self._c_instance is not None and hasattr(self._c_instance, 'log_message'):
                self._c_instance.log_message(message)
            else:
                logger.info(message)
        except (AttributeError, OSError, RuntimeError) as error:
            logger.warning('Unable to display Mantra pairing token location: %s', error)

    def regenerate_pairing_token(self):
        with self._auth_lock:
            self._pairing_token = create_pairing_token()
        self._store_pairing_token()
        self._close_authenticated_connection()

    def run(self):
        self._sender_thread = Thread(target=self._send_loop, daemon=True)
        self._sender_thread.start()
        try:
            self.create_socket(start_port, end_port)
        except Exception as error:
            logger.error('Error creating socket: %s', error)
        finally:
            self.disconnect()

    def create_socket(self, start_port, end_port):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket = listener

        for port in range(start_port, end_port + 1):
            try:
                listener.bind(('127.0.0.1', port))
                logger.info('Server started on port %s', port)
                break
            except socket.error as error:
                logger.warning('Port %s is unavailable: %s', port, error)
                if port == end_port:
                    logger.error('No available ports in the specified range')
                    return

        listener.listen(MAX_CONNECTION_THREADS)
        while not self._stopping:
            try:
                connection, _ = listener.accept()
                if connection and not self._admit_connection(connection):
                    self._close_connection(connection)
            except OSError:
                if not self._stopping:
                    logger.warning('Socket accept loop failed')
                break
            except Exception as error:
                if not self._stopping:
                    logger.error('Error accepting connection: %s', error)

    def _admit_connection(self, connection):
        with self._threads_lock:
            self._handler_threads = {
                thread for thread in self._handler_threads if thread.is_alive()
            }
            if len(self._handler_threads) >= MAX_CONNECTION_THREADS:
                logger.warning('Connection limit reached')
                return False
            self._connections.add(connection)
            handler = Thread(
                target=self.handle_connection,
                args=(connection,),
                daemon=True,
            )
            self._handler_threads.add(handler)
        handler.start()
        return True

    def handle_connection(self, connection):
        try:
            if not self.perform_handshake(connection):
                return
            if not self._authenticate_connection(connection):
                return

            with self._connection_lock:
                if self._stopping:
                    return
                previous = self.connection
                self.connection = connection
            self._discard_outgoing(previous)
            if previous is not None and previous is not connection:
                self._close_connection(previous)

            logger.info('Authenticated client connected')
            if self._on_connect_callback:
                try:
                    self._on_connect_callback(connection)
                except Exception:
                    logger.exception('Error in on-connect callback')

            while not self._stopping:
                message = self.receive_message(connection)
                if message is None:
                    break
                with self._connection_lock:
                    if self.connection is not connection:
                        break
                self._on_message_callback(message, connection)
        except WebSocketProtocolError as error:
            self._close_with_code(connection, error.close_code)
            logger.warning('Invalid WebSocket frame: %s', error)
        except (OSError, socket.timeout):
            logger.info('Client connection closed')
        except Exception:
            logger.exception('Unexpected connection error')
        finally:
            with self._connection_lock:
                if self.connection is connection:
                    self.connection = None
                    logger.info('Authenticated client disconnected')
            with self._threads_lock:
                self._connections.discard(connection)
            self._close_connection(connection)

    def _authenticate_connection(self, connection):
        server_nonce = secrets.token_hex(32)
        challenge = json.dumps({
            'type': 'auth_challenge',
            'version': AUTH_PROTOCOL_VERSION,
            'nonce': server_nonce,
        }, separators=(',', ':'))
        self._send_frame(connection, 0x1, challenge.encode('utf-8'))

        deadline = time.monotonic() + AUTH_TIMEOUT_SECONDS
        response_text = self.receive_message(
            connection, deadline=deadline, max_message_bytes=2048
        )
        if response_text is not None and len(response_text.encode('utf-8')) > 2048:
            self._close_with_code(connection, 1008)
            logger.warning('Authentication response was too large')
            return False
        if response_text is None:
            logger.warning('Authentication timed out')
            return False
        try:
            response = json.loads(response_text)
        except (TypeError, ValueError):
            self._close_with_code(connection, 1008)
            logger.warning('Authentication response was malformed')
            return False
        if (
            not isinstance(response, dict)
            or response.get('type') != 'auth_response'
            or response.get('version') != AUTH_PROTOCOL_VERSION
            or not self._valid_nonce(response.get('nonce'))
            or not self._valid_proof(response.get('proof'))
        ):
            self._close_with_code(connection, 1008)
            logger.warning('Authentication response was invalid')
            return False

        client_nonce = response['nonce']
        expected = self._proof('client', server_nonce, client_nonce)
        if not hmac.compare_digest(expected, response['proof'].lower()):
            self._close_with_code(connection, 1008)
            logger.warning('Client authentication failed')
            return False

        confirmation = json.dumps({
            'type': 'auth_ok',
            'version': AUTH_PROTOCOL_VERSION,
            'proof': self._proof('server', server_nonce, client_nonce),
        }, separators=(',', ':'))
        self._send_frame(connection, 0x1, confirmation.encode('utf-8'))
        return True

    @staticmethod
    def _valid_nonce(value):
        if not isinstance(value, str) or len(value) != 64:
            return False
        try:
            return bytes.fromhex(value).hex() == value.lower()
        except ValueError:
            return False

    _valid_proof = _valid_nonce

    def _proof(self, role, server_nonce, client_nonce):
        message = '%s:%s:%s' % (role, server_nonce, client_nonce)
        with self._auth_lock:
            token = self._pairing_token.encode('utf-8')
        return hmac.new(token, message.encode('ascii'), hashlib.sha256).hexdigest()

    def perform_handshake(self, connection):
        try:
            connection.settimeout(HANDSHAKE_TIMEOUT_SECONDS)
            request = self._read_handshake(connection)
            if request is None:
                return False
            try:
                method, headers = self._parse_handshake(request)
            except (ValueError, UnicodeError):
                self._reject_handshake(connection, '400 Bad Request')
                return False
            if method != 'GET':
                self._reject_handshake(connection, '405 Method Not Allowed')
                return False
            if (
                not headers.get('host')
                or headers.get('upgrade', '').lower() != 'websocket'
                or 'upgrade' not in [
                    item.strip().lower()
                    for item in headers.get('connection', '').split(',')
                ]
                or headers.get('sec-websocket-version') != '13'
            ):
                self._reject_handshake(connection, '400 Bad Request')
                return False
            if not is_origin_allowed(headers.get('origin')):
                self._reject_handshake(connection, '403 Forbidden')
                logger.warning('WebSocket origin rejected')
                return False

            websocket_key = headers.get('sec-websocket-key')
            if not self._valid_websocket_key(websocket_key):
                self._reject_handshake(connection, '400 Bad Request')
                return False

            response = (
                'HTTP/1.1 101 Switching Protocols\r\n'
                'Upgrade: websocket\r\n'
                'Connection: Upgrade\r\n'
                'Sec-WebSocket-Accept: %s\r\n\r\n'
                % self.generate_accept_key(websocket_key)
            )
            connection.sendall(response.encode('ascii'))
            connection.settimeout(None)
            return True
        except (OSError, ValueError, UnicodeError, socket.timeout):
            logger.info('WebSocket handshake failed')
            return False

    @staticmethod
    def _read_handshake(connection):
        data = bytearray()
        deadline = time.monotonic() + HANDSHAKE_TIMEOUT_SECONDS
        while b'\r\n\r\n' not in data:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            connection.settimeout(remaining)
            chunk = connection.recv(1024)
            if not chunk:
                return None
            data.extend(chunk)
            if len(data) > MAX_HANDSHAKE_BYTES:
                return None
        head, remainder = bytes(data).split(b'\r\n\r\n', 1)
        if len(remainder) > 0:
            return None
        return head.decode('latin-1')

    @staticmethod
    def _parse_handshake(request):
        lines = request.split('\r\n')
        if not lines or len(lines[0].split(' ')) != 3:
            raise ValueError('invalid request line')
        method, target, version = lines[0].split(' ')
        if version != 'HTTP/1.1' or not target.startswith('/'):
            raise ValueError('invalid HTTP request')
        headers = {}
        for line in lines[1:]:
            if not line or ':' not in line or line[0].isspace():
                raise ValueError('invalid header')
            name, value = line.split(':', 1)
            name = name.strip().lower()
            value = value.strip()
            if (
                not name
                or name in headers
                or any(character not in HEADER_NAME_CHARACTERS for character in name)
                or any(
                    (ord(character) < 32 and character != '\t')
                    or ord(character) == 127
                    for character in value
                )
            ):
                raise ValueError('invalid or duplicate header')
            headers[name] = value
        return method, headers

    def parse_headers(self, request):
        unused_method, headers = self._parse_handshake(request.split('\r\n\r\n', 1)[0])
        return {name.title(): value for name, value in headers.items()}

    @staticmethod
    def _valid_websocket_key(websocket_key):
        if not isinstance(websocket_key, str):
            return False
        try:
            decoded = base64.b64decode(
                websocket_key.encode('ascii'), validate=True
            )
        except (ValueError, UnicodeError):
            return False
        return len(decoded) == 16

    @staticmethod
    def generate_accept_key(websocket_key):
        magic_string = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
        return base64.b64encode(
            hashlib.sha1((websocket_key + magic_string).encode('ascii')).digest()
        ).decode('ascii')

    @staticmethod
    def _recv_exact(connection, size, deadline):
        data = bytearray()
        while len(data) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            readable, unused_writable, unused_exceptional = select.select(
                [connection], [], [], remaining
            )
            if not readable:
                return None
            chunk = connection.recv(size - len(data))
            if not chunk:
                return None
            data.extend(chunk)
        return bytes(data)

    def receive_message(
        self, connection, deadline=None, max_message_bytes=MAX_MESSAGE_BYTES
    ):
        if deadline is None:
            deadline = time.monotonic() + IDLE_TIMEOUT_SECONDS
        while True:
            frame_header = self._recv_exact(connection, 2, deadline)
            if frame_header is None:
                return None
            frame_deadline = min(
                deadline, time.monotonic() + FRAME_TIMEOUT_SECONDS
            )

            byte1, byte2 = struct.unpack('!BB', frame_header)
            fin = bool(byte1 & 0x80)
            opcode = byte1 & 0x0f
            masked = bool(byte2 & 0x80)
            payload_length = byte2 & 0x7f

            if byte1 & 0x70:
                raise WebSocketProtocolError('reserved bits are set')
            if not masked:
                raise WebSocketProtocolError('client frame is not masked')
            if opcode not in (0x1, 0x8, 0x9, 0xa):
                raise WebSocketProtocolError('unsupported opcode')
            if opcode >= 0x8 and not fin:
                raise WebSocketProtocolError('fragmented control frame')
            if opcode == 0x1 and not fin:
                raise WebSocketProtocolError('fragmented data frame', 1003)

            if payload_length == 126:
                encoded = self._recv_exact(connection, 2, frame_deadline)
                if encoded is None:
                    return None
                payload_length = struct.unpack('!H', encoded)[0]
                if payload_length < 126:
                    raise WebSocketProtocolError('non-canonical payload length')
            elif payload_length == 127:
                encoded = self._recv_exact(connection, 8, frame_deadline)
                if encoded is None:
                    return None
                payload_length = struct.unpack('!Q', encoded)[0]
                if payload_length < 65536 or payload_length & (1 << 63):
                    raise WebSocketProtocolError('invalid 64-bit payload length')

            if opcode >= 0x8 and payload_length > MAX_CONTROL_BYTES:
                raise WebSocketProtocolError('control frame is too large')
            if payload_length > max_message_bytes:
                raise WebSocketProtocolError('message is too large', 1009)

            masking_key = self._recv_exact(connection, 4, frame_deadline)
            if masking_key is None:
                return None
            payload_data = self._recv_exact(
                connection, payload_length, frame_deadline
            )
            if payload_data is None:
                return None
            payload = bytes(
                byte ^ masking_key[index % 4]
                for index, byte in enumerate(payload_data)
            )

            if opcode == 0x8:
                self._validate_close_payload(payload)
                self._send_frame(connection, 0x8, payload)
                return None
            if opcode == 0x9:
                self._send_frame(connection, 0xa, payload)
                deadline = time.monotonic() + IDLE_TIMEOUT_SECONDS
                continue
            if opcode == 0xa:
                deadline = time.monotonic() + IDLE_TIMEOUT_SECONDS
                continue
            try:
                return payload.decode('utf-8')
            except UnicodeDecodeError as error:
                raise WebSocketProtocolError(
                    'text frame is not valid UTF-8', 1007
                ) from error

    @staticmethod
    def _validate_close_payload(payload):
        if len(payload) == 1:
            raise WebSocketProtocolError('invalid close payload')
        if len(payload) >= 2:
            code = struct.unpack('!H', payload[:2])[0]
            if (
                code < 1000
                or code in (1004, 1005, 1006, 1015)
                or 1016 <= code < 3000
                or code >= 5000
            ):
                raise WebSocketProtocolError('invalid close code')
            try:
                payload[2:].decode('utf-8')
            except UnicodeDecodeError as error:
                raise WebSocketProtocolError('invalid close reason', 1007) from error

    def send_message(self, message):
        if not isinstance(message, str):
            logger.error('Cannot send a non-string WebSocket message')
            return False
        with self._connection_lock:
            connection = self.connection
            if connection is None or self._stopping:
                return False
        try:
            self._outgoing.put_nowait((connection, message))
            return True
        except queue.Full:
            logger.warning('WebSocket send queue full; disconnecting slow client')
            with self._connection_lock:
                if self.connection is connection:
                    self.connection = None
        self._close_connection(connection)
        return False

    def _send_loop(self):
        while not self._stopping:
            try:
                connection, message = self._outgoing.get(timeout=0.25)
            except queue.Empty:
                continue
            with self._connection_lock:
                current = self.connection is connection
            if not current:
                continue
            try:
                self._send_frame(connection, 0x1, message.encode('utf-8'))
            except (OSError, socket.timeout):
                logger.warning('WebSocket send failed')
                with self._connection_lock:
                    if self.connection is connection:
                        self.connection = None
                self._close_connection(connection)

    @staticmethod
    def _encode_frame(opcode, payload):
        length = len(payload)
        frame = bytearray([0x80 | opcode])
        if length <= 125:
            frame.append(length)
        elif length <= 65535:
            frame.append(126)
            frame.extend(struct.pack('!H', length))
        else:
            frame.append(127)
            frame.extend(struct.pack('!Q', length))
        frame.extend(payload)
        return bytes(frame)

    def _send_frame(self, connection, opcode, payload):
        frame = self._encode_frame(opcode, payload)
        with self._wire_lock:
            connection.settimeout(SEND_TIMEOUT_SECONDS)
            try:
                connection.sendall(frame)
            finally:
                connection.settimeout(None)

    def _close_with_code(self, connection, close_code):
        try:
            self._send_frame(connection, 0x8, struct.pack('!H', close_code))
        except (OSError, socket.timeout):
            pass

    @staticmethod
    def _reject_handshake(connection, status):
        response = (
            'HTTP/1.1 %s\r\nConnection: close\r\nContent-Length: 0\r\n\r\n'
            % status
        )
        try:
            connection.sendall(response.encode('ascii'))
        except OSError:
            pass

    def _discard_outgoing(self, connection):
        if connection is None:
            return
        kept = []
        while True:
            try:
                queued_connection, message = self._outgoing.get_nowait()
            except queue.Empty:
                break
            if queued_connection is not connection:
                kept.append((queued_connection, message))
        for item in kept:
            try:
                self._outgoing.put_nowait(item)
            except queue.Full:
                break

    def _close_connection(self, connection):
        try:
            connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            connection.close()
        except OSError:
            pass

    def _close_authenticated_connection(self):
        with self._connection_lock:
            connection = self.connection
            self.connection = None
        self._discard_outgoing(connection)
        if connection is not None:
            self._close_connection(connection)

    def disconnect(self):
        self._stopping = True
        self._close_authenticated_connection()
        listener = self.socket
        if listener is not None:
            self.socket = None
            self._close_connection(listener)
        with self._threads_lock:
            pending = list(self._connections)
            workers = list(self._handler_threads)
            self._connections.clear()
        for connection in pending:
            self._close_connection(connection)
        for worker in workers:
            if worker is not threading.current_thread():
                worker.join(timeout=1)
        if self._sender_thread is not None and self._sender_thread.is_alive():
            self._sender_thread.join(timeout=SEND_TIMEOUT_SECONDS + 1)
