"""Local pairing and remembered-device authentication for the WebSocket boundary."""
from __future__ import absolute_import, print_function, unicode_literals

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

try:
    from .Logging import logger
except ImportError:
    import logging
    logger = logging.getLogger("mantra")


DEFAULT_DEVICE_STORE_PATH = os.path.join(
    os.path.expanduser("~"), ".mantra", "remembered-devices.json"
)
PAIRING_CODE_DIGITS = 6
PAIRING_LIFETIME_SECONDS = 300
MAX_PAIRING_ATTEMPTS = 5
PAIRING_LOCKOUT_BASE_SECONDS = PAIRING_LIFETIME_SECONDS
PAIRING_LOCKOUT_MAX_SECONDS = 3600
MAX_DEVICE_ID_LENGTH = 128
DEVICE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,128}$")

P256_P = int("FFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF", 16)
P256_A = P256_P - 3
P256_B = int("5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B", 16)
P256_GX = int("6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296", 16)
P256_GY = int("4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5", 16)
P256_N = int("FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551", 16)


def create_pairing_code():
    return "%0*d" % (PAIRING_CODE_DIGITS, secrets.randbelow(10 ** PAIRING_CODE_DIGITS))


def pairing_lockout_seconds(lockouts):
    """Back-off after the Nth consecutive lockout: doubles each time, then caps."""
    exponent = min(max(lockouts - 1, 0), 16)
    return min(PAIRING_LOCKOUT_BASE_SECONDS * (2 ** exponent), PAIRING_LOCKOUT_MAX_SECONDS)


def _decode_base64url(value):
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError("invalid base64url value")
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode((value + padding).encode("ascii"))


def _point_add(left, right):
    if left is None:
        return right
    if right is None:
        return left
    x1, y1 = left
    x2, y2 = right
    if x1 == x2 and (y1 + y2) % P256_P == 0:
        return None
    if left == right:
        slope = ((3 * x1 * x1 + P256_A) * pow(2 * y1, P256_P - 2, P256_P)) % P256_P
    else:
        slope = ((y2 - y1) * pow(x2 - x1, P256_P - 2, P256_P)) % P256_P
    x3 = (slope * slope - x1 - x2) % P256_P
    return x3, (slope * (x1 - x3) - y1) % P256_P


def _point_multiply(scalar, point):
    result = None
    addend = point
    while scalar:
        if scalar & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        scalar >>= 1
    return result


def normalize_public_key(value):
    """Validate and normalize an ECDSA P-256 public JWK."""
    if (
        not isinstance(value, dict)
        or value.get("kty") != "EC"
        or value.get("crv") != "P-256"
        or value.get("ext") not in (True, None)
    ):
        raise ValueError("public key must be an ECDSA P-256 JWK")
    try:
        x_bytes = _decode_base64url(value.get("x"))
        y_bytes = _decode_base64url(value.get("y"))
    except (TypeError, ValueError, UnicodeError):
        raise ValueError("invalid P-256 coordinates")
    if len(x_bytes) != 32 or len(y_bytes) != 32:
        raise ValueError("invalid P-256 coordinates")
    x = int.from_bytes(x_bytes, "big")
    y = int.from_bytes(y_bytes, "big")
    point = (x, y)
    if (
        not (0 <= x < P256_P and 0 <= y < P256_P)
        or (y * y - (x * x * x + P256_A * x + P256_B)) % P256_P != 0
        or _point_multiply(P256_N, point) is not None
    ):
        raise ValueError("invalid P-256 public key")
    return {
        "kty": "EC",
        "crv": "P-256",
        "x": base64.urlsafe_b64encode(x_bytes).rstrip(b"=").decode("ascii"),
        "y": base64.urlsafe_b64encode(y_bytes).rstrip(b"=").decode("ascii"),
        "ext": True,
    }


def verify_signature(public_key, message, signature):
    """Verify a Web Crypto ECDSA P-256 signature in raw r||s format."""
    key = normalize_public_key(public_key)
    try:
        encoded = _decode_base64url(signature)
        point = (
            int.from_bytes(_decode_base64url(key["x"]), "big"),
            int.from_bytes(_decode_base64url(key["y"]), "big"),
        )
    except (TypeError, ValueError, UnicodeError):
        return False
    if len(encoded) != 64:
        return False
    r = int.from_bytes(encoded[:32], "big")
    s = int.from_bytes(encoded[32:], "big")
    if not (1 <= r < P256_N and 1 <= s < P256_N):
        return False
    digest = hashlib.sha256(message).digest()
    z = int.from_bytes(digest, "big")
    inverse = pow(s, P256_N - 2, P256_N)
    first = _point_multiply((z * inverse) % P256_N, (P256_GX, P256_GY))
    second = _point_multiply((r * inverse) % P256_N, point)
    result = _point_add(first, second)
    return result is not None and result[0] % P256_N == r


class DeviceStore:
    """Protected, process-safe storage for remembered device public keys."""

    def __init__(self, path=None):
        self.path = path or DEFAULT_DEVICE_STORE_PATH
        self._lock = threading.Lock()
        self._devices = self._read()

    def _read(self):
        try:
            with open(self.path, "r") as store:
                document = json.load(store)
        except (OSError, TypeError, ValueError):
            return {}
        if not isinstance(document, dict) or document.get("version") != 1:
            logger.warning("Mantra device store has an unsupported format")
            return {}
        devices = document.get("devices")
        if not isinstance(devices, dict):
            return {}
        result = {}
        for device_id, record in devices.items():
            try:
                if not DEVICE_ID_PATTERN.fullmatch(device_id):
                    continue
                result[device_id] = normalize_public_key(record["public_key"])
            except (KeyError, TypeError, ValueError):
                logger.warning("Ignoring invalid remembered Mantra device")
        return result

    def get(self, device_id):
        with self._lock:
            return self._devices.get(device_id)

    def remember(self, device_id, public_key):
        if not isinstance(device_id, str) or not DEVICE_ID_PATTERN.fullmatch(device_id):
            raise ValueError("invalid device ID")
        normalized = normalize_public_key(public_key)
        with self._lock:
            self._devices[device_id] = normalized
            self._write()

    def forget(self, device_id):
        with self._lock:
            if self._devices.pop(device_id, None) is not None:
                self._write()

    def _write(self):
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, mode=0o700, exist_ok=True)
            os.chmod(directory, 0o700)
        temporary = self.path + ".tmp-" + secrets.token_hex(8)
        descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
        )
        try:
            document = {"version": 1, "devices": {
                device_id: {"public_key": public_key}
                for device_id, public_key in self._devices.items()
            }}
            os.write(
                descriptor,
                (json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8"),
            )
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        try:
            os.replace(temporary, self.path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        os.chmod(self.path, 0o600)


class PairingManager:
    """One-use, time-bounded pairing for one Live process.

    Failed attempts are counted across code windows, so requesting a new code does
    not reset them. After MAX_PAIRING_ATTEMPTS failures the code is cleared and no
    new code is issued until a back-off ends. Each consecutive lockout doubles the
    back-off up to PAIRING_LOCKOUT_MAX_SECONDS; a successful pairing clears both the
    failure count and the back-off. This state is held in memory for the lifetime
    of the manager.
    """

    def __init__(self, code=None, clock=None):
        if code is not None and (
            not isinstance(code, str)
            or not re.fullmatch(r"\d{%d}" % PAIRING_CODE_DIGITS, code)
        ):
            raise ValueError("pairing code must contain exactly %d digits" % PAIRING_CODE_DIGITS)
        self.code = code
        self._clock = clock or time.monotonic
        self._expires_at = (
            self._clock() + PAIRING_LIFETIME_SECONDS if code is not None else None
        )
        self._failures = 0
        self._lockouts = 0
        self._blocked_until = None
        self._consumed = False
        self._lock = threading.Lock()

    @property
    def expires_at(self):
        return self._expires_at

    def _blocked(self, current):
        return self._blocked_until is not None and current < self._blocked_until

    def available(self, now=None):
        current = self._clock() if now is None else now
        with self._lock:
            return (
                self.code is not None
                and not self._consumed
                and not self._blocked(current)
                and self._expires_at is not None
                and current < self._expires_at
            )

    def start(self):
        """Start a pairing window, reusing only an active, unlocked code.

        Returns (code, seconds) or (None, seconds_until_retry) while locked out.
        """
        current = self._clock()
        with self._lock:
            if self._blocked(current):
                return None, self._blocked_until - current
            if (
                not self._consumed
                and self._expires_at is not None
                and current < self._expires_at
                and self.code is not None
            ):
                return self.code, max(0, self._expires_at - current)
            self.code = create_pairing_code()
            self._expires_at = current + PAIRING_LIFETIME_SECONDS
            self._consumed = False
            return self.code, PAIRING_LIFETIME_SECONDS

    def consume(self, candidate):
        with self._lock:
            current = self._clock()
            if self._consumed:
                return "used"
            if self._expires_at is None:
                return "unavailable"
            if self._blocked(current):
                return "locked"
            if current >= self._expires_at:
                return "expired"
            if self.code is None:
                return "unavailable"
            self._failures += 1
            if not isinstance(candidate, str) or not hmac.compare_digest(candidate, self.code):
                if self._failures >= MAX_PAIRING_ATTEMPTS:
                    self._lock_out(current)
                    return "locked"
                return "invalid"
            self._consumed = True
            self._failures = 0
            self._lockouts = 0
            self._blocked_until = None
            return "ok"

    def _lock_out(self, current):
        self._lockouts += 1
        self._failures = 0
        self.code = None
        self._blocked_until = current + pairing_lockout_seconds(self._lockouts)

    def invalidate(self):
        with self._lock:
            self._consumed = True
