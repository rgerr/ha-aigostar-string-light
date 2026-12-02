# Aigostar Bluetooth String Light for Home Assistant

Local control of the Aigostar Smart Magic String Light (AG-STM5V-IP44-B, product code AS7040090) over Bluetooth, through a local adapter or ESPHome Bluetooth proxies. No cloud and no account.

This is an unofficial integration, not affiliated with Aigostar.

## Features

- On/off, RGB colour, brightness and 32 built-in effects
- Found automatically under Discovered, added only after confirmation
- Connects when a command is sent and disconnects after 20 seconds idle, so the string is free for the AigoSmart app
- No polling. The state is assumed and corrected when the string answers a status request

Firmware update, remote pairing and factory reset commands are not implemented, and the protocol layer refuses them.

## Tested

On one AG-STM5V-IP44-B (firmware 2.1.0) through an ESPHome proxy with Home Assistant 2026.11.2:

| Function | Result |
|---|---|
| On/off, RGB colour | Works |
| Brightness with a static colour | Works |
| Effects | A few tried, they work. The others are untested |
| Brightness during an effect | Not tested with the current version |
| HomeKit | Exposed through the HomeKit Bridge, not tested from the Home app |

Only strings that send 16 bytes of manufacturer data (called "1314" in the app) are supported. Other Aigostar lights are refused during setup.

## Installation

With HACS: add `https://github.com/rgerr/ha-aigostar-string-light` as a custom repository of type Integration, install it and restart Home Assistant.

By hand: copy `custom_components/aigostar_string_light` to the `custom_components` folder of your configuration and restart Home Assistant.

An ESPHome proxy needs active connections (`bluetooth_proxy: active: true`). Close the AigoSmart app if the string cannot be reached; it may accept only one connection.

## Known limits

- Home Assistant does not see changes made with the remote until it connects again.
- The speed of effects is fixed, because the scale of the speed value is not known yet.
- With a weak signal the first command after a pause can take more than 10 seconds. A proxy in the same room helps.

## Development

`pip install -r requirements_test.txt` and `pytest`. On Windows, add `tests/winshim` and the project root to `PYTHONPATH`.

The protocol is described in [docs/protocol.md](docs/protocol.md).

## License

MIT
