# Komfovent C5 Home Assistant Integration

[![GitHub Release](https://img.shields.io/github/release/siku2/hass-komfovent-c5.svg?style=flat-square)](https://github.com/siku2/hass-komfovent-c5/releases)
[![HACS](https://img.shields.io/badge/HACS-Custom-orange.svg?style=flat-square)](https://hacs.xyz/docs/faq/custom_repositories)

[![License](https://img.shields.io/github/license/siku2/hass-komfovent-c5.svg?style=flat-square)](LICENSE)
[![GitHub Activity](https://img.shields.io/github/commit-activity/y/siku2/hass-komfovent-c5.svg?style=flat-square)](https://github.com/siku2/hass-komfovent-c5/commits/main)

## Installation

Make sure you have [HACS](https://hacs.xyz) installed.

1. Add this repository as a custom repository to HACS: [![Add Repository](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=siku2&repository=hass-komfovent-c5&category=integration)
2. Use HACS to install the integration.
3. Restart Home Assistant.
4. Set up the integration using the UI: [![Add Integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=komfovent_c5)

## Connection options

In Home Assistant, go to **Settings > Devices & services**, find the Komfovent C5 integration, and select **Configure** to change **Release connection when idle**.

This option is off by default, keeping the TCP connection open as before. When enabled, the integration connects for each update or control operation and releases the connection afterward, including on errors. This allows other clients, such as the Komfovent mobile app, to connect between operations. Updates still run every 30 seconds.

Reconnecting adds some overhead, and clients still compete for access while an operation is in progress. If another client holds the connection, Home Assistant may temporarily be unable to update or control the unit. Changing the option reloads the integration; existing devices and entities are preserved.

After closing a connection, the integration allows a one-second handover interval before reconnecting. A failed read-only update is retried once on a fresh connection before entities become unavailable. Control commands are not replayed by this recovery mechanism, since a command may have succeeded even if its response was lost. Persistent mode also discards failed connections before retrying an update.

## Contributions are welcome

If you want to contribute to this please read the [Contribution guidelines](CONTRIBUTING.md)

### Providing translations for other languages

[![GitLocalize](https://gitlocalize.com/repo/8933/whole_project/badge.svg)](https://gitlocalize.com/repo/8933)

If you would like to use the integration in another language, you can help out by providing the necessary translations.

[Head over to **GitLocalize** to start translating.](https://gitlocalize.com/repo/8933)

If your desired language isn't available there, just open an issue to request it.

You can also just do the translations manually in [custom_components/komfovent_c5/translations/](./custom_components/komfovent_c5/translations/) and open a pull request with the changes.
