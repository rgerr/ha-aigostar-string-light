# Protocol

Worked out from the Android app AigoSmart 2.15.6 and checked against one string with firmware 2.1.0.

## Advertisement

- Service data UUID `0000faaf-0000-1000-8000-00805f9b34fb`
- Manufacturer data under company ID 21326 (0x534E), 16 bytes: product code (9, ASCII), MAC address (6), status byte (1, meaning unknown)

## GATT

| Role | UUID |
|---|---|
| Service | `49535343-fe7d-4be5-8fa9-9fafd205e455` |
| Write (with response) | `0000fff3-0000-1000-8000-00805f9b34fb` |
| Notify | `0000fff4-0000-1000-8000-00805f9b34fb` |

## Frame

```
byte 0-1  opcode, big-endian
byte 2    key, 0..31, any value
byte 3-4  payload length, big-endian
byte 5..  payload
```

Every byte is XOR-ed with a fixed table: `byte[i] ^= TABLE[(key + i) % 32]`. Byte 2 is then set back to the key. There is no checksum and no pairing step.

```
37 5B 1E 3E 64 D8 D4 7D 85 AF 9B 2E 5E 92 78 02
4A 43 07 62 4F C4 60 21 90 79 BC 01 90 DE F3 B5
```

Answers use the same scheme, but opcode and length are little-endian and the notification is padded with zero bytes.

## Commands

| Function | Opcode | Payload |
|---|---|---|
| Power | `0x0010` | `01` on, `00` off |
| Ask status | `0x0011` | empty; the answer is `0x0012` |
| Static colour | `0x0021` | RGB, 3 bytes per colour block |
| Effect | `0x0041` | number (1-32), speed, direction, fragment, density, change, brightness, then 3 bytes RGB per colour |
| Brightness | `0x0051` | 1 byte, 1-100 |

Status answer `0x0012`: on/off (1), lamps (1), sections (1), MAC (6), firmware version (4).

Example, power on with key 0: `00 10 00 00 01 01` is sent as `37 4B 00 3E 65 D9`.

## Brightness

Darker RGB values do not dim the string; command `0x0051` does. It had no visible effect when a power-on command followed it, so power-on is only sent when the string is off.

## Never sent

`0x0022`-`0x002F` and characteristic `fff5` (firmware update), `0x0060`/`0x0061` (lamp count and colour order), `0x0070`-`0x0075` (remote pairing) and `0x0076` (factory reset).
