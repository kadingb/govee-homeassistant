"""A scene or DIY scene sent to a light marks it on.

A Govee light that gets a scene switches itself on. Before this, the light
stayed off in Home Assistant until the next poll, so an automation that started
an effect and then restored "off" was skipped as a no-op and left the light on
(seen on an H6076 with a DIY scene).
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.models import DIYSceneCommand, GoveeDevice, GoveeDeviceState, SceneCommand
from custom_components.govee.transport_health import TransportHealthTracker

LAMP_ID = "AA:BB:CC:DD:EE:FF:60:76"


def _coordinator() -> GoveeCoordinator:
    lamp = GoveeDevice.from_api_response(
        {
            "sku": "H6076",
            "device": LAMP_ID,
            "deviceName": "Lamp",
            "type": "devices.types.light",
            "capabilities": [
                {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {}},
                {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene", "parameters": {}},
                {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene", "parameters": {}},
            ],
        }
    )
    coordinator = GoveeCoordinator.__new__(GoveeCoordinator)
    coordinator._devices = {LAMP_ID: lamp}
    state = GoveeDeviceState.create_empty(LAMP_ID)
    state.power_state = False
    coordinator._states = {LAMP_ID: state}
    coordinator._transport = TransportHealthTracker()
    coordinator.async_set_updated_data = MagicMock()
    return coordinator


@pytest.mark.parametrize(
    "command",
    [
        SceneCommand(scene_id=1234, scene_name="Tension"),
        DIYSceneCommand(scene_id=5678, scene_name="F1 Yellow DIY"),
    ],
)
def test_scene_marks_an_off_light_on(command):
    coordinator = _coordinator()
    coordinator._apply_optimistic_update(LAMP_ID, command)
    state = coordinator._states[LAMP_ID]
    assert state.power_state is True
    if isinstance(command, DIYSceneCommand):
        assert state.active_diy_scene == "5678"
    else:
        assert state.active_scene == "1234"
