import socket
import hashlib
import base64
from threading import Thread, Lock
import struct
import json
import queue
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
HANDSHAKE_TIMEOUT_SECONDS = 5
LOCAL_HOSTS = ('localhost', '127.0.0.1')
ALLOWED_WEB_ORIGINS = ('https://mantra.taoflowaudio.com',)


def is_origin_allowed(origin):
    """Allow no Origin (non-browser clients), local pages on any port, and exact deployed origins."""
    if not origin:
        return True
    origin = origin.strip().lower()
    if origin in ALLOWED_WEB_ORIGINS:
        return True
    try:
        parsed = urlparse(origin)
        return parsed.scheme in ('http', 'https') and parsed.hostname in LOCAL_HOSTS
    except ValueError:
        return False


class Socket(Thread):
    def __init__(self, c_instance, on_message_callback, on_connect_callback=None):
        Thread.__init__(self)
        self._c_instance = c_instance
        self._on_message_callback = on_message_callback
        self._on_connect_callback = on_connect_callback
        self.socket = None
        self.connection = None
        self._send_lock = Lock()
        self._outgoing = queue.Queue(maxsize=32)
        self._stopping = False
        self.daemon = True

    def run(self):
        try:
            Thread(target=self._send_loop, daemon=True).start()
            self.create_socket(start_port, end_port)
        except Exception as e:
            logger.error(f'Error creating socket: {e}')

    def create_socket(self, start_port, end_port):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        
        for port in range(start_port, end_port + 1):
            try:
                self.socket.bind(('127.0.0.1', port))
                logger.info(f"Server started on port {port}, waiting for connections...")
                break
            except socket.error as e:
                logger.warning(f"Port {port} is unavailable: {e}")
                if port == end_port:
                    logger.error("No available ports in the specified range.")
                    return

        self.socket.listen(1)
        listener = self.socket
        while not self._stopping:
            try:
                connection, _ = listener.accept()
                if connection:
                    logger.info("Client connected")
                    Thread(target=self.handle_connection, args=[connection], daemon=True).start()
            except Exception as e:
                if self._stopping:
                    break
                logger.error(f'Error accepting connection: {e}')

    def handle_connection(self, connection):
        try:
            if self.perform_handshake(connection):
                with self._send_lock:
                    if self._stopping:
                        return
                    previous = self.connection
                    self.connection = connection
                if previous is not None and previous is not connection:
                    self._close_connection(previous)
                if self._on_connect_callback:
                    try:
                        self._on_connect_callback(connection)
                    except Exception as e:
                        logger.error(f'Error in on-connect callback: {e}')
                while True:
                    msg = self.receive_message(connection)
                    if msg is None or self.connection is not connection:
                        break
                    if msg == 'ping':
                        self.send_message(json.dumps({'type': 'pong'}))
                    else:
                        logger.info(f'Received message: {msg}')
                        self._on_message_callback(msg, connection)
        except Exception as e:
            logger.error(f'Connection error: {e}')
        finally:
            with self._send_lock:
                if self.connection is connection:
                    self.connection = None
                connection.close()

    def perform_handshake(self, connection):
        try:
            logger.info("Performing handshake...")
            connection.settimeout(HANDSHAKE_TIMEOUT_SECONDS)
            request = self._read_handshake(connection)
            if request is None:
                logger.warning('Handshake request too large or incomplete')
                return False
            logger.info(f"Handshake request: {request}")

            headers = self.parse_headers(request)
            origin = headers.get('Origin')
            if not is_origin_allowed(origin):
                logger.warning(f"Origin not allowed: {origin}")
                return False

            websocket_key = headers.get('Sec-WebSocket-Key')
            if not websocket_key:
                logger.error('Missing Sec-WebSocket-Key')
                return False

            websocket_accept = self.generate_accept_key(websocket_key)

            response = (
                'HTTP/1.1 101 Switching Protocols\r\n'
                'Upgrade: websocket\r\n'
                'Connection: Upgrade\r\n'
                f'Sec-WebSocket-Accept: {websocket_accept}\r\n\r\n'
            )

            connection.sendall(response.encode('utf-8'))
            connection.settimeout(None)
            logger.info("Handshake response sent")
            return True
        except Exception as e:
            logger.error(f'Handshake error: {e}')
            return False

    @staticmethod
    def _read_handshake(connection):
        data = b''
        while b'\r\n\r\n' not in data:
            chunk = connection.recv(1024)
            if not chunk:
                return None
            data += chunk
            if len(data) > MAX_HANDSHAKE_BYTES:
                return None
        return data.decode('utf-8')

    @staticmethod
    def _recv_exact(connection, size):
        data = bytearray()
        while len(data) < size:
            chunk = connection.recv(size - len(data))
            if not chunk:
                return None
            data.extend(chunk)
        return bytes(data)

    def parse_headers(self, request):
        headers = {}
        lines = request.split('\r\n')
        for line in lines[1:]:
            if line:
                try:
                    key, value = line.split(': ', 1)
                    headers[key] = value
                except ValueError:
                    pass
        return headers

    def generate_accept_key(self, websocket_key):
        magic_string = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
        return base64.b64encode(
            hashlib.sha1((websocket_key + magic_string).encode()).digest()
        ).decode('utf-8')

    def receive_message(self, connection):
        try:
            complete_message = bytearray()
            while True:
                frame_header = self._recv_exact(connection, 2)
                if frame_header is None:
                    return None

                byte1, byte2 = struct.unpack('BB', frame_header)
                fin = byte1 & 0b10000000
                opcode = byte1 & 0b00001111
                masked = byte2 & 0b10000000
                payload_length = byte2 & 0b01111111

                if masked != 0b10000000:
                    logger.info('Client data must be masked')
                    return None

                if payload_length == 126:
                    extended_payload_length = self._recv_exact(connection, 2)
                    if extended_payload_length is None:
                        return None
                    payload_length = int.from_bytes(extended_payload_length, byteorder='big')
                elif payload_length == 127:
                    extended_payload_length = self._recv_exact(connection, 8)
                    if extended_payload_length is None:
                        return None
                    payload_length = int.from_bytes(extended_payload_length, byteorder='big')

                if len(complete_message) + payload_length > MAX_MESSAGE_BYTES:
                    logger.warning(f'Message too large ({payload_length} bytes); closing connection')
                    return None

                masking_key = self._recv_exact(connection, 4)
                if masking_key is None:
                    return None
                payload_data = self._recv_exact(connection, payload_length) if payload_length else b''
                if payload_data is None:
                    return None

                complete_message.extend(b ^ masking_key[i % 4] for i, b in enumerate(payload_data))

                if fin:
                    break

            if opcode == 0x1:
                return complete_message.decode('utf-8')
            elif opcode == 0x8:
                logger.info('Connection closed by client')
                return None
            elif opcode == 0x9:
                self.send_message(json.dumps({'type': 'pong'}))
                return self.receive_message(connection)
            else:
                logger.info(f'Unsupported frame type: {opcode}')
                return None
        except Exception as e:
            logger.error(f'Error receiving message: {e}')
            return None

    def send_message(self, message):
        if not isinstance(message, str):
            logger.error("Cannot send a non-string WebSocket message")
            return False
        with self._send_lock:
            connection = self.connection
            if connection is None or self._stopping:
                logger.info("Connection closed")
                return False
            try:
                self._outgoing.put_nowait((connection, message))
                return True
            except queue.Full:
                logger.error("WebSocket send queue full; disconnecting slow client")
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
            with self._send_lock:
                current = self.connection is connection
            if not current:
                continue
            try:
                msg_bytes = message.encode('utf-8')
                length = len(msg_bytes)
                frame = bytearray([0x81])
                if length <= 125:
                    frame.append(length)
                elif length <= 65535:
                    frame.append(126)
                    frame.extend(struct.pack('!H', length))
                else:
                    frame.append(127)
                    frame.extend(struct.pack('!Q', length))
                frame.extend(msg_bytes)
                connection.sendall(bytes(frame))
            except Exception as e:
                logger.error(f'Error sending message: {e}')
                with self._send_lock:
                    if self.connection is connection:
                        self.connection = None
                self._close_connection(connection)

    @staticmethod
    def _close_connection(connection):
        try:
            connection.shutdown(socket.SHUT_RDWR)
        except OSError as e:
            logger.debug(f'Connection shutdown: {e}')
        connection.close()

    def disconnect(self):
        self._stopping = True
        with self._send_lock:
            connection = self.connection
            self.connection = None
        if connection:
            self._close_connection(connection)
        try:
            if self.socket:
                self.socket.close()
                self.socket = None
        except Exception as e:
            logger.error(f'Error closing socket: {e}')
