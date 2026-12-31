import Live
import queue
import json
from _Framework.ControlSurface import ControlSurface
from .Socket import Socket, lan_ip_address, listening_status_message
from .Protocol import Protocol
from . import handlers
from .State import StatePublisher
from .Announcer import Announcer
from .Logging import logger

class Mantra(ControlSurface):
    # Sentinel put on the queue for a new client connection, so send_state() runs on the main
    # thread's Timer callback, like every other Live API access here -- never on the socket's
    # own connection thread, which is where Socket invokes on_connect_callback.
    _CONNECTED = object()

    def __init__(self, c_instance, *a, **k):
        super(Mantra, self).__init__(c_instance, *a, **k)
        self._c_instance = c_instance
        with self.component_guard():
            self.protocol = Protocol(self)
            self.message_queue = queue.Queue()
            self.notice_queue = queue.Queue()
            self.socket = Socket(
                c_instance,
                self.socket_callback,
                on_connect_callback=self.queue_state,
                pairing_notification_callback=self.show_message,
            )
            self.state_publisher = StatePublisher(self.song, self.application, self.socket.send_message)
            self._state_connection = None
            self._listening_notice_pending = True
            self.socket.start()
            self.announcer = Announcer(lambda: self.socket.bound_port, self.notice_queue.put)
            self.announcer.start()
            self.check_queue = Live.Base.Timer(callback=self.process_queue, interval=20, repeat=True)
            self.check_queue.start()
            self.check_state = Live.Base.Timer(callback=self.refresh_state, interval=250, repeat=True)
            self.check_state.start()

    def disconnect(self):
        logger.info("Disconnecting")
        self.check_queue.stop()
        self.check_state.stop()
        self.announcer.stop()
        self.state_publisher.close()
        self.socket.disconnect()
        super(Mantra, self).disconnect()

    def execute_batch(self, envelopes):
        return handlers.execute_batch(envelopes, self.song(), self.application())

    def queue_state(self, connection):
        """Called from the socket's connection thread when a client connects; queues a state
        push for the main-thread timer rather than touching the Live API here."""
        self.message_queue.put((connection, self._CONNECTED))

    def send_state(self):
        return self.state_publisher.publish(force=True)

    def refresh_state(self):
        connection = self.socket.connection
        if connection is not None and self._state_connection is not connection:
            self.state_publisher.invalidate_browser()
            self.send_state()
            self._state_connection = connection
        elif connection is not None:
            self.state_publisher.publish()

    def socket_callback(self, msg_text, connection):
        logger.debug('Socket callback invoked')
        self.message_queue.put((connection, msg_text))

    def process_queue(self):
        self.socket.refresh_pairing_notification()
        self._show_listening_address()
        while not self.notice_queue.empty():
            self.show_message(self.notice_queue.get())
        while not self.message_queue.empty():
            connection, msg_text = self.message_queue.get()
            if self.socket.connection is not connection:
                continue
            if msg_text is self._CONNECTED:
                if self._state_connection is not connection:
                    self.state_publisher.invalidate_browser()
                    self.send_state()
                    self._state_connection = connection
            else:
                self._handle_message(msg_text)

    def _show_listening_address(self):
        port = self.socket.bound_port
        if not self._listening_notice_pending or port is None:
            return
        self._listening_notice_pending = False
        self.show_message(listening_status_message(lan_ip_address(), port))

    def _handle_message(self, msg_text):
        try:
            msg_type, response = self.protocol.parse_message(msg_text)
            
            if msg_type == 'ping':
                self.socket.send_message(json.dumps(response))
            elif msg_type == 'intent':
                ack = response['ack']
                results = response['results']
                self.socket.send_message(json.dumps(ack))
                for result in results:
                    self.socket.send_message(json.dumps({'type': 'result', **result}))
                self.send_state()
            else:
                self.socket.send_message(json.dumps(response))
        except Exception:
            logger.error('Error processing authenticated message')
            self.socket.send_message(json.dumps({
                'type': 'error',
                'code': 'INTERNAL_ERROR',
                'message': 'Unable to process request',
            }))
