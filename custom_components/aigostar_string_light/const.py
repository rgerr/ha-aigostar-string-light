"""Constants for the Aigostar string light integration."""

from __future__ import annotations

DOMAIN = "aigostar_string_light"

MANUFACTURER_ID = 21326  # 0x534E, "SN"
SERVICE_DATA_UUID = "0000faaf-0000-1000-8000-00805f9b34fb"

GATT_SERVICE_UUID = "49535343-fe7d-4be5-8fa9-9fafd205e455"
WRITE_CHAR_UUID = "0000fff3-0000-1000-8000-00805f9b34fb"
NOTIFY_CHAR_UUID = "0000fff4-0000-1000-8000-00805f9b34fb"

# Drop the connection this many seconds after the last command, so the
# AigoSmart app and the remote keep working and no proxy slot stays taken.
IDLE_DISCONNECT_SECONDS = 20.0

# Pause between two writes in one command (the app waits 50 ms as well).
INTER_FRAME_DELAY = 0.05

# How long to wait for the status answer after asking for it.
INFO_TIMEOUT_SECONDS = 5.0

# The string answers within about 0.3 s; after this it is taken to be off.
STATUS_WAIT_SECONDS = 1.5

# Colours used for effects when no colour is given in the same call.
EFFECT_PALETTE: tuple[tuple[int, int, int], ...] = (
    (255, 0, 0),
    (255, 128, 0),
    (255, 255, 0),
    (0, 255, 0),
    (0, 255, 255),
    (0, 0, 255),
    (255, 0, 255),
)
