# Hikvision Access Control

A native Home Assistant integration for Hikvision access controllers and door stations using ISAPI. It has been tested with the DS-K2604T and selected DS-KD8003 devices.

> **Status:** This integration is experimental. Device capabilities and event payloads vary by model and firmware. Verify the events produced by your device before using them in security-critical automations.

## Installation

1. Install the repository through HACS as a custom **Integration** repository.
2. Download the integration and restart Home Assistant.
3. Open **Settings → Devices & services → Add integration** and select **Hikvision Access Control**.
4. Enter the device host, HTTP port, username, and password.

The integration requires Home Assistant Core 2026.11.2 or newer for the child-device API used by multi-door controllers. Earlier versions have not been verified.

## Entities

Depending on the capabilities reported by the device, the integration creates:

- event sensors for the latest event, latest access result, user, input/card, door, and event time;
- registered-card and user-count sensors;
- door status sensors and an **Open [door name]** button for compatible doors;
- reader-online and tamper binary sensors;
- one child device per door when the controller exposes multiple doors.

Entity IDs use the `hikaccess_` prefix, for example `sensor.hikaccess_controller_door_1_status` and `button.hikaccess_controller_door_1_open`. Existing entity IDs may change when the entity layout is upgraded; check automations and dashboards after upgrading. Reload the integration when the controller's door configuration changes.

The open-door button is momentary and does not confirm the physical lock state. It is only created when the device advertises the ISAPI `open` capability.

## Events and event sources

By default, events are received from the ISAPI `alertStream`. In **Settings → Devices & services → Hikvision Access Control → Configure**, you can select the Hikvision SDK and its port (8000 by default) for each device. User, card, door, and status management continues to use ISAPI.

The SDK event worker:

- is available only on Linux x86_64;
- requires HCNetSDK 6.1.11.40 and glibc;
- is isolated per device;
- requires the proprietary SDK libraries and glibc runtime to be supplied separately.

HACS does not include the SDK or runtime. Place them under `custom_components/hikvision_access_control/` using the directory names expected by the integration. ARM64 is not supported. SDK credentials are passed through standard input rather than command-line arguments. A credential failure does not cause an automatic retry.

The integration fires `hikvision_access_control_event` with fields including `user`, `employee_no`, `card`, `door`, `door_name`, `major`, `minor`, `description`, and `time`. The event name remains the catalog name; `display_name` may include a valid door name. Offline controller log entries are not replayed: ISAPI logs are discarded when the connection starts, while the SDK requires real-time events.

## Authentication automations

For every authentication attempt, use `hikvision_access_control_authentication`. It fires even when consecutive attempts have the same result or card, unlike a state-change trigger.

```yaml
triggers:
  - trigger: event
    event_type: hikvision_access_control_authentication
    event_data:
      device: "192.0.2.10"
      result: rejected
      card: "43443"
actions:
  - action: scene.turn_on
    target:
      entity_id: scene.example
```

The event can contain `config_entry_id`, `device`, `result` (`accepted` or `rejected`), `user`, `employee_no`, `card`, `door`, `door_name`, `reader`, `time`, `code`, `major`, and `minor`. Not every device sends every field. Card values are strings so leading zeroes are preserved when the device provides them.

`accepted` means that authentication succeeded; it does not prove that the physical door opened. A rejected attempt does not by itself prove an intrusion. Test the actual payload in **Developer tools → Events** before creating security automations.

For rejected attempts, the latest-user sensor displays **Unknown**, even if the device reports a user; the original event attributes remain unchanged. In **Configure → Sensor settings**, choose whether the latest-input sensor displays the saved description alongside an authorized card code. This per-device setting also applies to its door sensors and defaults to enabled. Rejected codes are displayed without descriptions.

> Card fields may contain PINs. They can be stored in sensor states, attributes, event logs, recorder history, and backups. Restrict access to Home Assistant and review recorder settings accordingly.

## Event catalog

Every received event is added to a catalog with a readable name derived from the ISAPI event table. In the integration options you can:

- choose which event types are forwarded as `hikvision_access_control_event` events and update the **Latest event** sensor;
- rename event types;
- inspect the last 200 events through the `get_event_log` service.

Periodic inactive `videoloss` messages with no active posts are treated as heartbeats and are not added to the catalog or log.

## Access-control panel

Administrators can open the **Hikvision Access** panel from the Home Assistant sidebar. It supports:

- managing users across devices and doors;
- adding and removing cards;
- copying or importing/exporting users as JSON;
- editing users, PINs, and room/door settings where supported;
- filtering users by device;
- storing card descriptions and device notes in Home Assistant.

Changes remain pending until **Save changes**. Removing the last door association can remove the user and cards from that device; removing a user from the last device requires confirmation. PINs cannot be read from a device and are not copied during export or device-to-device copying. Card descriptions and device notes are stored in Home Assistant, included in backups, and may contain sensitive data.

## Services

The integration provides services for `set_user`, `delete_user`, `add_card`, `delete_card`, `open_door`, `get_event_log`, `export_users`, `import_users`, and `copy_users`.

Invalid destination doors are skipped during imports and copies, with per-user errors returned. Device limits are checked before writes and the result is read back where possible.

## Supported devices and limitations

Supported devices expose the relevant `UserInfo` and/or `CardInfo` ISAPI resources, including access controllers and compatible door stations. Device capabilities determine the number of doors, cards per user, PIN support, and room-number support. Unsupported terminals such as the DS-K1T801M series do not use the required ISAPI interface.

On the DS-K2604T, readers are mapped as two readers per door. Reader and tamper data can be device-specific; some sensors may be disabled until their raw values are confirmed in the field.

SDK door-station events may include authorized unlocks, illegal-card alarms, repeated-invalid-code alarms, and intercom alarms. Remote unlocks are not necessarily treated as authentications. The SDK does not document the entered code reliably; diagnostic raw fields must not be treated as an audit record.

## Security and troubleshooting

- If `alertStream` returns `deployExceedMax`, check for other connected clients. The integration retries with backoff and creates a persistent notification until the first event is received.
- After an HTTP 401, the integration does not blindly retry authentication to avoid locking the account. Investigate the device and credentials.
- Each ISAPI request performs a fresh HTTP Digest negotiation. Passwords, authentication headers, nonces, and complete response bodies are not written to the log.
- Event and authentication sensor values can be restored by Home Assistant after a restart; restoration does not generate a new access event.
- Door names are refreshed periodically. If a read fails, the last known name is retained; otherwise the door number is shown.
