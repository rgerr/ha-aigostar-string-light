"""Wire protocol of the Aigostar "1314" Bluetooth string light.

Pure Python without Home Assistant imports, so it can be tested on its own.

Frame layout before obfuscation::

    opcode (2 bytes, big-endian) | key (1 byte, 0..31) | length (2 bytes, big-endian) | payload

The whole frame is then XOR-ed with a fixed 32-byte table, starting at
position ``key``. Byte 2 is put back to ``key`` afterwards so the receiver
knows where to start. There is no checksum.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import secrets

XOR_TABLE = bytes(
    (
        0x37, 0x5B, 0x1E, 0x3E, 0x64, 0xD8, 0xD4, 0x7D,
        0x85, 0xAF, 0x9B, 0x2E, 0x5E, 0x92, 0x78, 0x02,
        0x4A, 0x43, 0x07, 0x62, 0x4F, 0xC4, 0x60, 0x21,
        0x90, 0x79, 0xBC, 0x01, 0x90, 0xDE, 0xF3, 0xB5,
    )
)  # fmt: skip

HEADER_LEN = 5

OP_POWER = 0x0010
OP_GET_INFO = 0x0011
OP_INFO = 0x0012
OP_STATIC_COLORS = 0x0021
OP_EFFECT = 0x0041
OP_BRIGHTNESS = 0x0051

# Only these opcodes may ever be sent. Firmware update (0x0022-0x002F),
# remote pairing (0x0070-0x0075), factory reset (0x0076) and lamp count or
# colour order settings (0x0060/0x0061) are deliberately left out.
ALLOWED_OPCODES = frozenset({OP_POWER, OP_GET_INFO, OP_STATIC_COLORS, OP_EFFECT, OP_BRIGHTNESS})

# Effect numbers as sent on the wire (the app uses 501..532 and subtracts 500).
EFFECTS: dict[str, int] = {
    "sync_breathe": 1,
    "async_breathe": 2,
    "sync_jump": 3,
    "async_jump": 4,
    "sync_fade": 5,
    "async_fade": 6,
    "sync_strobe": 7,
    "async_strobe": 8,
    "flicker": 9,
    "flowers_back_and_forth": 10,
    "chase": 11,
    "meteor": 12,
    "flowing_water": 13,
    "cover": 14,
    "blocks": 15,
    "fill_fade": 16,
    "fill_jump": 17,
    "fill_breathe": 18,
    "colorful_static": 19,
    "colorful_flash": 20,
    "colorful_breathe": 21,
    "collision": 22,
    "interval": 23,
    "gorgeous": 24,
    "segments_async_breathe": 25,
    "segments_async_jump": 26,
    "segments_async_strobe": 27,
    "blocks_accelerate": 28,
    "colorful_race": 29,
    "blink_transition": 30,
    "squirm": 31,
    "colors_async_strobe": 32,
}

DEFAULT_EFFECT_SPEED = 50

RGB = tuple[int, int, int]


class ProtocolError(ValueError):
    """Raised for a command that must not or cannot be built."""


def _xor(data: bytearray, key: int) -> None:
    for i in range(len(data)):
        data[i] ^= XOR_TABLE[(key + i) % len(XOR_TABLE)]


def build_frame(opcode: int, payload: bytes = b"", key: int | None = None) -> bytes:
    """Build an obfuscated frame ready to write to the device."""
    if opcode not in ALLOWED_OPCODES:
        raise ProtocolError(f"opcode 0x{opcode:04X} is not allowed")
    if key is None:
        key = secrets.randbelow(len(XOR_TABLE))
    if not 0 <= key < len(XOR_TABLE):
        raise ProtocolError(f"key {key} out of range")
    if len(payload) > 0xFFFF:
        raise ProtocolError("payload too long")
    frame = bytearray((opcode >> 8, opcode & 0xFF, key, len(payload) >> 8, len(payload) & 0xFF))
    frame += payload
    _xor(frame, key)
    frame[2] = key
    return bytes(frame)


@dataclass(frozen=True)
class Frame:
    """A decoded frame."""

    opcode: int
    payload: bytes
    little_endian: bool = False


def deobfuscate(data: bytes) -> bytes:
    """Undo the XOR layer; byte 2 holds the key and is kept as is."""
    if len(data) < 3:
        return bytes(data)
    key = data[2]
    plain = bytearray(data)
    _xor(plain, key)
    plain[2] = key
    return bytes(plain)


def decode_frame(data: bytes) -> Frame | None:
    """Decode a notification from the device.

    Commands are big-endian, but the string answers little-endian and pads the
    notification with zero bytes (seen on firmware 2.1.0). An exact length match
    is tried first, then a padded little-endian frame, then a padded big-endian
    one.
    """
    if len(data) < HEADER_LEN:
        return None
    plain = deobfuscate(data)
    body = plain[HEADER_LEN:]
    be_len = (plain[3] << 8) | plain[4]
    le_len = (plain[4] << 8) | plain[3]
    if be_len == len(body):
        return Frame((plain[0] << 8) | plain[1], body[:be_len])
    if le_len == len(body):
        return Frame((plain[1] << 8) | plain[0], body[:le_len], little_endian=True)
    if le_len <= len(body):
        return Frame((plain[1] << 8) | plain[0], body[:le_len], little_endian=True)
    if be_len <= len(body):
        return Frame((plain[0] << 8) | plain[1], body[:be_len])
    return None


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def _rgb_bytes(colors: Iterable[RGB]) -> bytes:
    out = bytearray()
    for r, g, b in colors:
        out += bytes((_clamp(r, 0, 255), _clamp(g, 0, 255), _clamp(b, 0, 255)))
    return bytes(out)


def power(on: bool, key: int | None = None) -> bytes:
    """Frame to switch the string on or off."""
    return build_frame(OP_POWER, bytes((1 if on else 0,)), key)


def get_info(key: int | None = None) -> bytes:
    """Frame asking for the status; the answer comes as OP_INFO."""
    return build_frame(OP_GET_INFO, b"", key)


def brightness(percent: int, key: int | None = None) -> bytes:
    """Frame for the brightness of the whole string (1..100 percent).

    Darker RGB values and the brightness byte of an effect made no visible
    difference on the real string, so this separate command is used.
    """
    return build_frame(OP_BRIGHTNESS, bytes((_clamp(percent, 1, 100),)), key)


def static_colors(colors: Sequence[RGB], key: int | None = None) -> bytes:
    """Frame for static colour blocks; a single colour fills the whole string."""
    if not colors:
        raise ProtocolError("at least one colour is needed")
    return build_frame(OP_STATIC_COLORS, _rgb_bytes(colors), key)


def effect(
    number: int,
    colors: Sequence[RGB],
    *,
    speed: int = DEFAULT_EFFECT_SPEED,
    brightness_pct: int = 100,
    direction: int = 0,
    fragment: int = 0,
    density: int = 0,
    change: int = 0,
    key: int | None = None,
) -> bytes:
    """Frame for a built-in effect (number 1..32 as in EFFECTS)."""
    if number not in EFFECTS.values():
        raise ProtocolError(f"unknown effect {number}")
    if not colors:
        raise ProtocolError("at least one colour is needed")
    # The app forces "change" to 1 for wire mode 12 when it is 0.
    if number == EFFECTS["meteor"] and change == 0:
        change = 1
    head = bytes(
        (
            number,
            _clamp(speed, 0, 255),
            _clamp(direction, 0, 255),
            _clamp(fragment, 0, 255),
            _clamp(density, 0, 255),
            _clamp(change, 0, 255),
            _clamp(brightness_pct, 0, 100),
        )
    )
    return build_frame(OP_EFFECT, head + _rgb_bytes(colors), key)


def max_effect_colors(mtu: int | None) -> int:
    """How many colours fit in one effect write for a given ATT MTU."""
    if not mtu or mtu < 23:
        mtu = 23
    room = mtu - 3 - HEADER_LEN - 7
    return max(1, room // 3)


@dataclass(frozen=True)
class LightInfo:
    """Status answer (OP_INFO)."""

    is_on: bool
    lamp_count: int
    section_count: int
    mac: str
    version: str


def parse_info(payload: bytes) -> LightInfo | None:
    """Parse the payload of an OP_INFO frame."""
    if len(payload) < 1:
        return None
    lamp_count = payload[1] if len(payload) > 1 else 0
    section_count = payload[2] if len(payload) > 2 else 0
    mac = ":".join(f"{b:02X}" for b in payload[3:9]) if len(payload) >= 9 else ""
    version = ""
    if len(payload) >= 13:
        code = int.from_bytes(payload[9:13], "big")
        version = f"{(code >> 16) & 0xFF}.{(code >> 8) & 0xFF}.{code & 0xFF}"
    return LightInfo(bool(payload[0]), lamp_count, section_count, mac, version)


@dataclass(frozen=True)
class Advertisement:
    """Manufacturer data of a "1314" string light (company ID 21326)."""

    serial: str
    mac: str
    status: int


def parse_advertisement(data: bytes) -> Advertisement | None:
    """Parse the 16-byte manufacturer data; other formats return None."""
    if len(data) != 16 or data[0:2] != b"AS":
        return None
    serial = data[0:9].decode("ascii", errors="replace")
    mac = ":".join(f"{b:02X}" for b in data[9:15])
    return Advertisement(serial, mac, data[15])
