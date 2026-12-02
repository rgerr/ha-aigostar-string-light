"""Offline tests for the wire protocol (no Home Assistant needed)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

import pytest

_PATH = Path(__file__).parents[1] / "custom_components" / "aigostar_string_light" / "protocol.py"
_SPEC = importlib.util.spec_from_file_location("aigostar_protocol", _PATH)
proto = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = proto
_SPEC.loader.exec_module(proto)


def h(text: str) -> bytes:
    return bytes.fromhex(text)


# Expected frames worked out from the app code (see docs/protocol.md).
@pytest.mark.parametrize(
    ("frame", "expected"),
    [
        (lambda: proto.power(True, key=0), "37 4B 00 3E 65 D9"),
        (lambda: proto.power(False, key=0), "37 4B 00 3E 65 D8"),
        (lambda: proto.get_info(key=0), "37 4A 00 3E 64"),
        (lambda: proto.static_colors([(255, 0, 0)], key=0), "37 7A 00 3E 67 27 D4 7D"),
        (lambda: proto.static_colors([(255, 176, 96)], key=0), "37 7A 00 3E 67 27 64 1D"),
        (lambda: proto.power(True, key=7), "7D 95 07 9B 2F 5F"),
        (
            lambda: proto.effect(1, [(255, 0, 0), (0, 255, 0), (0, 0, 255)], speed=50, key=0),
            "37 1A 00 3E 74 D9 E6 7D 85 AF 9B 4A A1 92 78 02 B5 43 07 62 B0",
        ),
    ],
)
def test_known_frames(frame, expected):
    assert frame() == h(expected)


@pytest.mark.parametrize("key", range(32))
def test_roundtrip_every_key(key):
    payload = bytes(range(40))
    frame = proto.build_frame(proto.OP_EFFECT, payload, key)
    assert frame[2] == key
    decoded = proto.decode_frame(frame)
    assert decoded == proto.Frame(proto.OP_EFFECT, payload)


def test_random_key_in_range():
    for _ in range(200):
        assert 0 <= proto.power(True)[2] < 32


@pytest.mark.parametrize(
    "opcode", [0x0022, 0x0023, 0x002F, 0x0060, 0x0061, 0x0070, 0x0075, 0x0076, 0x0050]
)
def test_forbidden_opcodes_refused(opcode):
    with pytest.raises(proto.ProtocolError):
        proto.build_frame(opcode, b"\x00", 0)


def test_bad_key_refused():
    with pytest.raises(proto.ProtocolError):
        proto.build_frame(proto.OP_POWER, b"\x01", 32)


def test_decode_little_endian_reply():
    # A reply with opcode and length written little-endian: 12 00 k 0D 00.
    payload = bytes((1, 90, 1)) + h("AABBCCDDEEFF") + h("00010203")
    plain = bytearray((0x12, 0x00, 5, len(payload), 0x00)) + payload
    for i in range(len(plain)):
        plain[i] ^= proto.XOR_TABLE[(5 + i) % 32]
    plain[2] = 5
    frame = proto.decode_frame(bytes(plain))
    assert frame is not None
    assert frame.opcode == proto.OP_INFO
    assert frame.little_endian
    info = proto.parse_info(frame.payload)
    assert info == proto.LightInfo(True, 90, 1, "AA:BB:CC:DD:EE:FF", "1.2.3")


def test_decode_real_status_answer():
    # Captured from the real string (off, 90 lamps, firmware 2.1.0), zero padded. The address is replaced.
    raw = h("D660159D79BC5B91744879EAB5E13E66D9D47D85") + bytes(38)
    frame = proto.decode_frame(raw)
    assert frame is not None and frame.opcode == proto.OP_INFO
    assert frame.little_endian
    assert proto.parse_info(frame.payload) == proto.LightInfo(
        False, 90, 1, "AA:BB:CC:DD:EE:FF", "2.1.0"
    )


def test_decode_too_short():
    assert proto.decode_frame(b"\x00\x01") is None


def test_parse_info_short_payload():
    info = proto.parse_info(b"\x00")
    assert info is not None and info.is_on is False
    assert proto.parse_info(b"") is None


def test_brightness_clamped():
    assert proto.deobfuscate(proto.brightness(50, key=0))[5:] == bytes((50,))
    assert proto.deobfuscate(proto.brightness(0, key=0))[5:] == bytes((1,))
    assert proto.deobfuscate(proto.brightness(300, key=0))[5:] == bytes((100,))


def test_effect_meteor_forces_change():
    plain = proto.deobfuscate(proto.effect(proto.EFFECTS["meteor"], [(1, 2, 3)], key=0))
    assert plain[5 + 5] == 1


def test_effect_validation():
    with pytest.raises(proto.ProtocolError):
        proto.effect(0, [(1, 1, 1)])
    with pytest.raises(proto.ProtocolError):
        proto.effect(1, [])
    plain = proto.deobfuscate(proto.effect(1, [(1, 1, 1)], brightness_pct=250, key=3))
    assert plain[5 + 6] == 100


def test_effects_table():
    assert sorted(proto.EFFECTS.values()) == list(range(1, 33))


def test_max_effect_colors():
    assert proto.max_effect_colors(None) == 2
    assert proto.max_effect_colors(23) == 2
    assert proto.max_effect_colors(200) == 61
    frame = proto.effect(1, [(1, 1, 1)] * proto.max_effect_colors(23), key=0)
    assert len(frame) <= 20


def test_parse_advertisement_real_device():
    adv = proto.parse_advertisement(h("415337303430303930aabbccddeeff00"))
    assert adv == proto.Advertisement("AS7040090", "AA:BB:CC:DD:EE:FF", 0)
    assert proto.parse_advertisement(h("415337303430303930")) is None
