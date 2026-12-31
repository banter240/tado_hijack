"""Queue-key format for zone overlay and resume commands."""

from __future__ import annotations

from custom_components.tado_hijack.helpers.zone_utils import (
    ZONE_QUEUE_PREFIX,
    zone_queue_key,
)


def test_zone_queue_key_format() -> None:
    assert zone_queue_key(36) == "zone_36"
    assert zone_queue_key("36") == "zone_36"
    assert zone_queue_key(1).startswith(ZONE_QUEUE_PREFIX)
