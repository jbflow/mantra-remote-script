import base64
import hashlib
import json
import os
import queue
import select
import socket
import struct
import threading
import time
import string
from threading import Thread, Lock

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

try:
    from .version import __version__ as SCRIPT_VERSION, PROTOCOL_VERSION
except ImportError:
    from version import __version__ as SCRIPT_VERSION, PROTOCOL_VERSION

try:
    from .Security import (
        DeviceStore,
        PairingManager,
        DEFAULT_DEVICE_STORE_PATH,
        verify_signature,
    )
except ImportError:
    from Security import (
        DeviceStore,
        PairingManager,
        DEFAULT_DEVICE_STORE_PATH,
        verify_signature,
    )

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
AUTH_PROTOCOL_VERSION = PROTOCOL_VERSION
PAIRING_NOTICE_INTERVAL_SECONDS = 3
PRODUCTION_WEB_ORIGINS = (
    'https://musicmantra.app',
    'https://dev.musicmantra.app',
)
# Next.js serves the local frontend on 3000 and moves to 3001 when 3000 is busy.
LOCAL_DEV_WEB_ORIGINS = (
    'http://localhost:3000',
    'http://localhost:3001',
)


def allowed_web_origins(environ):
    if environ.get('MANTRA_LOCAL_DEV_ORIGINS') == '1':
        return PRODUCTION_WEB_ORIGINS + LOCAL_DEV_WEB_ORIGINS
    return PRODUCTION_WEB_ORIGINS


ALLOWED_WEB_ORIGINS = allowed_web_origins(os.environ)
HEADER_NAME_CHARACTERS = set(string.ascii_letters + string.digits + "!#$%&'*+-.^_`|~")


class WebSocketProtocolError(Exception):
    def __init__(self, message, close_code=1002):
        super().__init__(message)
        self.close_code = close_code


def is_origin_allowed(origin):
    """Return whether Origin exactly matches an entry in ALLOWED_WEB_ORIGINS.

    Scheme, host and port must all match. Subdomains, suffix-attack hosts, other
    ports or localhost addresses, and a missing Origin are rejected.
    """
    return isinstance(origin, str) and origin in ALLOWED_WEB_ORIGINS


def lan_ip_address():
    """Return the local address of the default route, or 127.0.0.1 when there is no route.

    Connecting a UDP socket only selects a route; no packet is sent.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(('8.8.8.8', 80))
            return probe.getsockname()[0]
    except OSError:
        return '127.0.0.1'


def listening_status_message(ip, port):
    return 'websocket opened at %s:%s' % (ip, port)


class Socket(Thread):
    def __init__(
        self,
        c_instance,
        on_message_callback,
        on_connect_callback=None,
        pairing_notification_callback=None,
        pairing_code=None,
        device_store_path=None,
        security_clock=None,
    ):
        Thread.__init__(self)
        self._c_instance = c_instance
        self._on_message_callback = on_message_callback
        self._on_connect_callback = on_connect_callback
        self._pairing_notification_callback = pairing_notification_callback
        self._pairing = PairingManager(pairing_code, security_clock)
        self._devices = DeviceStore(device_store_path)
        self.socket = None
        self.bound_port = None
        self.connection = None
        self._connection_lock = Lock()
        self._wire_lock = Lock()
        self._threads_lock = Lock()
        self._auth_lock = Lock()
        self._outgoing = queue.Queue(maxsize=OUTGOING_QUEUE_SIZE)
        self._stopping = False
        self._connections = set()
        self._connection_devices = {}
        self._handler_threads = set()
        self._sender_thread = None
        self._last_pairing_notice = None
        self._pairing_notice_active = False
        self._security_clock = security_clock or time.monotonic
        self.daemon = True

    @property
    def pairing_code(self):
        return self._pairing.code

    def refresh_pairing_notification(self):
        """Refresh Live's short message-bar timeout until the pairing code expires."""
        if (
            self.bound_port is None
            or not self._pairing_notice_active
            or not self._pairing.available()
        ):
            return False
        now = self._security_clock()
        if (
            self._last_pairing_notice is not None
            and now - self._last_pairing_notice < PAIRING_NOTICE_INTERVAL_SECONDS
        ):
            return False
        self._last_pairing_notice = now
        message = 'Mantra pairing code: %s' % self._pairing.code
        try:
            if self._pairing_notification_callback is not None:
                self._pairing_notification_callback(message)
            elif self._c_instance is not None and hasattr(self._c_instance, 'log_message'):
                self._c_instance.log_message(message)
            else:
                logger.info(message)
        except (AttributeError, OSError, RuntimeError) as error:
            logger.warning('Unable to display Mantra pairing details: %s', error)
        return True

    def invalidate(self):
        self._pairing.invalidate()
        self._close_authenticated_connection()

    def revoke_device(self, device_id):
        self._devices.forget(device_id)
        with self._connection_lock:
            connection = self.connection
            active_device = self._connection_devices.get(connection)
            if active_device != device_id:
                connection = None
        if connection is not None:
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
                listener.bind(('0.0.0.0', port))
                self.bound_port = port
                logger.info('Server started on ws://%s:%s', lan_ip_address(), port)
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
                if self._revoke_requested_device(connection, message):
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
                self._connection_devices.pop(connection, None)
            with self._threads_lock:
                self._connections.discard(connection)
            self._close_connection(connection)

    def _revoke_requested_device(self, connection, message):
        try:
            request = json.loads(message)
        except (TypeError, ValueError):
            return False
        if (
            not isinstance(request, dict)
            or request.get('type') != 'revoke_device'
            or request.get('version') != AUTH_PROTOCOL_VERSION
        ):
            return False
        with self._threads_lock:
            device_id = self._connection_devices.get(connection)
        if device_id is None:
            return False
        if request.get('device_id') != device_id:
            self._send_frame(connection, 0x1, json.dumps({
                'type': 'error',
                'code': 'BAD_REQUEST',
                'message': 'Cannot revoke a different device identity',
            }, separators=(',', ':')).encode('utf-8'))
            return True
        self._devices.forget(device_id)
        self._send_frame(connection, 0x1, json.dumps({
            'type': 'device_revoked',
            'version': AUTH_PROTOCOL_VERSION,
            'device_id': device_id,
        }, separators=(',', ':')).encode('utf-8'))
        self._close_authenticated_connection()
        return True

    def _authenticate_connection(self, connection):
        server_nonce = os.urandom(32).hex()
        challenge = json.dumps({
            'type': 'auth_challenge',
            'version': AUTH_PROTOCOL_VERSION,
            'script_version': SCRIPT_VERSION,
            'protocol_version': PROTOCOL_VERSION,
            'nonce': server_nonce,
            'pairing_available': self._pairing.available(),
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
            or response.get('version') != AUTH_PROTOCOL_VERSION
        ):
            self._close_with_code(connection, 1008)
            logger.warning('Authentication response was invalid')
            return False

        if response.get('type') == 'pairing_start':
            code, expires_in = self._pairing.start()
            if code is None:
                self._send_auth_error(connection, 'locked', expires_in)
                return False
            self._pairing_notice_active = True
            self._last_pairing_notice = None
            self._send_frame(connection, 0x1, json.dumps({
                'type': 'pairing_required',
                'version': AUTH_PROTOCOL_VERSION,
                'expires_in': expires_in,
            }, separators=(',', ':')).encode('utf-8'))
            response_text = self.receive_message(
                connection,
                deadline=time.monotonic() + expires_in,
                max_message_bytes=2048,
            )
            if response_text is None:
                logger.warning('Pairing response timed out')
                return False
            try:
                response = json.loads(response_text)
            except (TypeError, ValueError):
                self._close_with_code(connection, 1008)
                logger.warning('Pairing response was malformed')
                return False
            if (
                not isinstance(response, dict)
                or response.get('version') != AUTH_PROTOCOL_VERSION
            ):
                self._close_with_code(connection, 1008)
                logger.warning('Pairing response was invalid')
                return False
            if response.get('type') != 'pair_request':
                result = 'invalid'
            else:
                result = self._pair_response(response)
        elif response.get('type') == 'pair_request':
            result = self._pair_response(response)
        elif response.get('type') == 'device_auth':
            result = self._authenticate_device(response, server_nonce)
        else:
            result = 'invalid'
        if result != 'ok':
            self._send_auth_error(connection, result)
            return False

        if response.get('type') == 'pair_request':
            self._pairing_notice_active = False

        confirmation = json.dumps({
            'type': 'auth_ok',
            'version': AUTH_PROTOCOL_VERSION,
        }, separators=(',', ':'))
        if response.get('type') == 'device_auth' or response.get('remember') is True:
            with self._threads_lock:
                self._connection_devices[connection] = response.get('device_id')
        self._send_frame(connection, 0x1, confirmation.encode('utf-8'))
        return True

    def _send_auth_error(self, connection, code, retry_after=None):
        error = {
            'type': 'auth_error',
            'version': AUTH_PROTOCOL_VERSION,
            'code': code,
        }
        if retry_after is not None:
            error['retry_after'] = retry_after
        self._send_frame(connection, 0x1, json.dumps(
            error, separators=(',', ':')
        ).encode('utf-8'))
        self._close_with_code(connection, 1008)
        logger.warning('Client authentication failed: %s', code)

    @staticmethod
    def _valid_nonce(value):
        if not isinstance(value, str) or len(value) != 64:
            return False
        try:
            return bytes.fromhex(value).hex() == value.lower()
        except ValueError:
            return False

    def _pair_response(self, response):
        result = self._pairing.consume(response.get('code'))
        if result != 'ok':
            return result
        remember = response.get('remember') is True
        if not remember:
            return 'ok'
        try:
            self._devices.remember(
                response.get('device_id'), response.get('public_key')
            )
        except (OSError, TypeError, ValueError) as error:
            logger.error('Unable to remember Mantra device: %s', error)
            return 'invalid_device'
        return 'ok'

    def _authenticate_device(self, response, server_nonce):
        device_id = response.get('device_id')
        public_key = self._devices.get(device_id)
        if public_key is None:
            return 'unknown_device'
        signature = response.get('signature')
        if not isinstance(signature, str):
            return 'invalid_signature'
        message = ('mantra-auth-v2:' + server_nonce).encode('ascii')
        return 'ok' if verify_signature(public_key, message, signature) else 'invalid_signature'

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
        self._pairing.invalidate()
        self.bound_port = None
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
