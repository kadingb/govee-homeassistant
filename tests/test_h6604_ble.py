"""H6604 direct encrypted BLE routing; no radio or cloud I/O."""

from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from bleak.backends.device import BLEDevice

from custom_components.govee.api.ble import BLE_COMMAND_SUPPORTED_MODELS, GoveeBLEDevice
from custom_components.govee.api.ble_crypto_v1 import GoveeBLEV1Session
from custom_components.govee.api.ble_packet import build_dreamview_packet


async def test_h6604_routes_v1_and_reuses_link() -> None:
    """Only the verified SKU opts into v1; writes share its negotiated session."""
    assert "H6604" in BLE_COMMAND_SUPPORTED_MODELS
    device = GoveeBLEDevice(BLEDevice("test", "Govee_H6604_7CB9", {}), sku="H6604")
    client = MagicMock()
    client.is_connected = True
    client.disconnect = AsyncMock()
    session = GoveeBLEV1Session(bytes(range(16)))
    send = AsyncMock()
    with (
        patch.object(session, "async_write", send),
        patch("custom_components.govee.api.ble.close_stale_connections_by_address", AsyncMock()),
        patch("custom_components.govee.api.ble.establish_connection", AsyncMock(return_value=client)) as connect,
        patch("custom_components.govee.api.ble.async_establish_v1_session", AsyncMock(return_value=session)) as setup,
        patch("custom_components.govee.api.ble.async_supports_encryption", AsyncMock()) as v2,
    ):
        try:
            await device.set_rgb(255, 0, 0)
            assert send.await_args is not None
            assert send.await_args.args[2].hex() == "33051501ff00000000000000ff3f00000000001d"
            await device.set_video_mode()
            connect.assert_awaited_once()
            setup.assert_awaited_once()
            v2.assert_not_awaited()
            assert send.await_args.args[2] == bytes.fromhex("3305000164000000000000000000000000000053")
            assert device._disconnect_timer is not None
        finally:
            await device.stop()
    assert device._session is None
    client.disconnect.assert_awaited_once()


def test_h6604_video_frame() -> None:
    """The confirmed H6604 frame has no extra style byte before saturation."""
    assert build_dreamview_packet("H6604").hex() == "3305000164000000000000000000000000000053"


async def test_dreamview_on_and_clear_scene_use_direct_ble() -> None:
    """The existing switch and scene reset share acked video mode, not HDMI select."""
    from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device
    from custom_components.govee.models import GoveeCapability
    from custom_components.govee.models.device import INSTANCE_HDMI_SOURCE

    coord = _coordinator()
    state = _add(
        coord,
        _device(
            sku="H6604",
            caps=(GoveeCapability(type="devices.capabilities.mode", instance=INSTANCE_HDMI_SOURCE, parameters={}),),
        ),
    )
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.set_video_mode = AsyncMock()
    coord._ble_devices[DEV] = ble
    coord._record_transport_success(DEV, "ble")
    assert await coord.async_send_dreamview(DEV, True)
    ble.set_video_mode.assert_awaited_once()
    assert state.dreamview_enabled is True
    state.active_scene = "7"
    state.active_diy_scene = "9"
    assert await coord.async_clear_scene(DEV)
    assert ble.set_video_mode.await_count == 2
    assert getattr(state, "active_scene") is None
    assert getattr(state, "active_diy_scene") is None
    cast(AsyncMock, coord._api_client.control_device).assert_not_awaited()


async def test_failed_video_does_not_clear_scene_or_claim_rest_success() -> None:
    """No-op REST cannot mask a missing BLE ack; backoff avoids a reconnect storm."""
    from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device
    from custom_components.govee.models import GoveeCapability
    from bleak.exc import BleakError

    coord = _coordinator()
    state = _add(
        coord,
        _device(
            sku="H6604",
            caps=(GoveeCapability(type="devices.capabilities.mode", instance="hdmiSource", parameters={}),),
        ),
    )
    state.active_diy_scene = "9"
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.set_video_mode = AsyncMock(side_effect=BleakError("no ack"))
    coord._ble_devices[DEV] = ble
    coord._record_transport_success(DEV, "ble")
    assert not await coord.async_clear_scene(DEV)
    assert state.active_diy_scene == "9"
    assert not await coord.async_send_dreamview(DEV, True)  # Backoff, no second write.
    ble.set_video_mode.assert_awaited_once()
    cast(AsyncMock, coord._api_client.control_device).assert_not_awaited()


async def test_v1_write_failure_drops_link_and_session() -> None:
    """A late ack must not be able to settle a later command on the old link."""
    import pytest

    device = GoveeBLEDevice(BLEDevice("test", "Govee_H6604_7CB9", {}), sku="H6604")
    client = MagicMock()
    client.is_connected = True
    client.disconnect = AsyncMock()
    device._client = client
    session = GoveeBLEV1Session(bytes(16))
    device._session = session
    try:
        with patch.object(session, "async_write", AsyncMock(side_effect=TimeoutError)):
            with pytest.raises(TimeoutError):
                await device.set_rgb(255, 0, 0)
        assert getattr(device, "_client") is None
        assert getattr(device, "_session") is None
        assert device.state.rgb is None
        client.disconnect.assert_awaited_once()
    finally:
        await device.stop()


async def test_video_mode_is_sku_gated() -> None:
    """Unknown devices never get a speculative H6604 mode write."""
    import pytest
    from bleak.exc import BleakError

    device = GoveeBLEDevice(BLEDevice("test", "Govee_unknown", {}))
    with pytest.raises(BleakError, match="only verified"):
        await device.set_video_mode()


def test_h6604_advertisement_enrolls_with_v1_sku() -> None:
    """Enrollment passes the verified SKU, without inferring a cipher from a flag."""
    from tests.test_cov_coordinator_control import _add, _coordinator, _device
    from custom_components.govee.ble_advertisement import BleAdvertisementHandler

    coord = _coordinator()
    device_id = "53:D5:DF:81:A0:5F:7C:B9"
    _add(coord, _device(device_id, sku="H6604"))
    info = MagicMock()
    info.name = "Govee_H6604_7CB9"
    info.address = "DF:81:A0:5F:7C:B9"
    bt = MagicMock()
    bt.async_scanner_count.return_value = 1
    with (
        patch("custom_components.govee.ble_advertisement.bt_component", bt, create=True),
        patch(
            "custom_components.govee.ble_advertisement.BLE_COMMAND_SUPPORTED_MODELS",
            BLE_COMMAND_SUPPORTED_MODELS,
            create=True,
        ),
        patch("custom_components.govee.ble_advertisement.SEGMENTED_MODELS", frozenset(), create=True),
        patch("custom_components.govee.ble_advertisement.GoveeBLEDevice", create=True) as factory,
    ):
        BleAdvertisementHandler(coord).handle_advertisement(info)
    factory.assert_called_once_with(info.device, segmented=False, legacy_uart=False, sku="H6604")
    assert device_id in coord._ble_devices


async def test_video_uses_ble_when_unchanged_adverts_aged_out_but_address_present() -> None:
    """H6604 adverts never change, so HA stops calling back; presence keeps BLE writable."""
    from datetime import datetime, timedelta, timezone

    from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device

    coord = _coordinator()
    state = _add(coord, _device(sku="H6604"))
    state.online = False  # Matter-paired: the cloud reports the box offline
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.address = "DF:81:A0:5F:7C:B9"
    ble.supports_readback = False
    ble.is_connected = False
    ble.set_video_mode = AsyncMock()
    coord._ble_devices[DEV] = ble
    coord._record_transport_success(DEV, "ble")
    health = coord._transport._health[DEV]["ble"]
    health.last_success_ts = datetime.now(timezone.utc) - timedelta(hours=2)

    with patch("custom_components.govee.coordinator._ble_address_present", return_value=False):
        coord._refresh_ble_staleness()
        assert health.last_failure_reason == "stale_advertisement"
        assert coord._ble_write_eligible(DEV) is False

    with patch("custom_components.govee.coordinator._ble_address_present", return_value=True) as present:
        assert coord._ble_write_eligible(DEV) is True
        coord._refresh_ble_staleness()
        assert health.is_available is True
        assert health.last_failure_reason is None
        assert await coord.async_send_dreamview(DEV, True)
        present.assert_called_with(coord.hass, "DF:81:A0:5F:7C:B9")
    ble.set_video_mode.assert_awaited_once()
    cast(AsyncMock, coord._api_client.control_device).assert_not_awaited()


def test_ble_address_present_asks_ha_bluetooth_manager() -> None:
    """The helper delegates to HA's connectable presence check."""
    from custom_components.govee import ble_advertisement

    bt = MagicMock()
    bt.async_address_present.return_value = True
    with (
        patch.object(ble_advertisement, "bt_component", bt, create=True),
        patch.object(ble_advertisement, "HAS_BLUETOOTH", True),
    ):
        assert ble_advertisement.ble_address_present("hass", "AA:BB") is True
    bt.async_address_present.assert_called_once_with("hass", "AA:BB", connectable=True)


def test_presence_override_is_h6604_only() -> None:
    """Other SKUs keep callback-age staleness even if the scanner still hears them."""
    from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device

    coord = _coordinator()
    _add(coord, _device(sku="H6199"))
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.address = "AA:BB:CC:DD:EE:FF"
    coord._ble_devices[DEV] = ble
    with patch("custom_components.govee.coordinator._ble_address_present", return_value=True) as present:
        assert coord._ble_address_present(DEV) is False
    present.assert_not_called()
