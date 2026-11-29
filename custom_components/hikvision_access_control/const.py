"""Constants for Hikvision Access Control."""

DOMAIN = "hikvision_access_control"
EVENT_NAME = f"{DOMAIN}_event"
AUTH_EVENT_NAME = f"{DOMAIN}_authentication"
CARD_DESCRIPTIONS = f"{DOMAIN}_card_descriptions"

CONF_HTTPS = "https"
CONF_EVENT_SOURCE = "event_source"
CONF_SDK_PORT = "sdk_port"
CONF_SHOW_CARD_DESCRIPTION = "show_card_description"
DEFAULT_SHOW_CARD_DESCRIPTION = True
DEFAULT_SDK_PORT = 8000
DEFAULT_PORT = 80
SCAN_INTERVAL_SECONDS = 15

DOOR_STATUS = {
    0: "invalid",
    1: "sleep",
    2: "remain_open",
    3: "remain_closed",
    4: "normal",
}
