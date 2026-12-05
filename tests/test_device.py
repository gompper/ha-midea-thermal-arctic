"""Tests for the device library, against the mock with no Home Assistant."""

from __future__ import annotations

from modbus_connection import (
    IllegalDataAddressError,
    ModbusConnectionError,
    ModbusTimeoutError,
)
from modbus_connection.mock import MockModbusUnit
import pytest

from custom_components.midea_m_thermal.m_thermal_modbus import (
    REQUEST_TIMEOUT,
    MideaHeatPump,
    ModeSetting,
    OperatingState,
    OperationMode,
    SilentLevel,
    SubModel,
)

from .conftest import SNAPSHOT_4KW, ReusableMockConnection, as_raw


@pytest.fixture
def device(mock_unit: MockModbusUnit) -> MideaHeatPump:
    """The heat pump on the mock unit."""
    return MideaHeatPump(mock_unit)


def test_asks_the_link_for_a_short_timeout(mock_unit: MockModbusUnit) -> None:
    """The controller answers fast, so the link need not wait its 10 s default."""
    MideaHeatPump(mock_unit)
    assert mock_unit.required_timeout == REQUEST_TIMEOUT


async def test_decodes_the_register_dump(device: MideaHeatPump) -> None:
    """Every field decodes the real dump to what the Midea table documents."""
    report = await device.async_update()

    assert report.updated == {"control", "readings"}
    assert not report.failed
    control, readings = device.control, device.readings
    assert control.zone1_water_power is True
    assert control.mode is ModeSetting.HEATING
    assert control.zone1_target == 28  # 7708 = 0x1E1C: Zone 2 30, Zone 1 28
    assert readings.compressor_frequency == 29
    assert readings.operating_state is OperatingState.HEATING
    assert readings.operation_mode is OperationMode.HEATING
    assert readings.water_inlet_temperature == 28
    assert readings.water_outlet_temperature == 32
    assert readings.outdoor_temperature == 4
    assert readings.outdoor_unit_current == 3
    assert readings.outdoor_unit_voltage == 223
    assert readings.outdoor_unit_power == 669
    assert readings.water_temperature_delta == 4
    assert readings.water_flow == pytest.approx(1.07)
    assert readings.energy_consumption == pytest.approx(317.18)
    assert readings.power_consumption == pytest.approx(0.87)
    assert readings.heating_capacity == pytest.approx(3.49)
    assert readings.cop == pytest.approx(4.01)
    assert readings.energy_produced == pytest.approx(1150.07)
    assert readings.heating_energy == pytest.approx(1149.92)
    assert readings.heating_energy_consumption == pytest.approx(317.14)
    assert readings.lifetime_cop == pytest.approx(3.62)
    assert readings.cooling_capacity == 0
    assert readings.cooling_power_consumption == 0
    assert readings.eer is None
    assert readings.cooling_energy is None  # never cooled
    assert readings.cooling_energy_consumption is None
    assert readings.lifetime_eer is None
    assert readings.condenser_temperature == -1  # 65535, the coil while heating
    assert readings.capacity == 10


async def test_decodes_the_4kw_dump(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """The full read of a 4 kW unit decodes status, outputs and functions."""
    mock_unit.load_raw(as_raw(SNAPSHOT_4KW))
    await device.async_update()

    readings = device.readings
    assert readings.sub_model is SubModel.R290_A
    assert readings.sub_model.label == "R290-A"
    assert readings.capacity == 4
    assert readings.software_version == 24
    assert readings.protocol_version == 41
    assert readings.three_phase is False
    assert readings.fan_speed == 490
    assert readings.compressor_hours == 373
    assert readings.refrigerant_liquid_temperature == 28
    assert readings.refrigerant_gas_temperature == 46
    assert readings.refrigerant_pipe_temperature == -14
    assert readings.module_temperature == 15
    assert readings.curve_target_temperature == 32
    assert readings.dc_bus_current == pytest.approx(2.8)
    assert readings.dc_bus_voltage == pytest.approx(370)
    assert readings.renewable_heating_power == pytest.approx(1.58)
    assert readings.renewable_heating_energy == pytest.approx(925.51)
    assert readings.pump_duty_cycle == pytest.approx(14.4)
    assert readings.error == "none"
    # 129 = 104: Pump_i, SV2 and Pump_o on.
    assert readings.internal_pump is True
    assert readings.valve_sv2 is True
    assert readings.external_pump is True
    assert readings.backup_heater_1 is False
    assert readings.defrosting is False
    # 198 = 1808: backup heater enabled, no tank heater or other heat source.
    assert readings.backup_heater_enabled is True
    assert readings.tank_heater_enabled is False
    assert readings.auxiliary_heat_source_enabled is False

    functions = device.functions
    assert functions is not None
    assert functions.heating is True
    assert functions.cooling is False
    assert functions.domestic_hot_water is False
    assert functions.room_temperature_control is False
    assert functions.double_zone is False
    assert device.cooling_enabled is False
    assert device.has_function("heating") is True


async def test_refused_functions_count_as_unknown(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """A controller without the function registers keeps every mode."""
    mock_unit.fail_read(210, IllegalDataAddressError())
    report = await device.async_update()
    assert report.updated == {"control", "readings"}
    assert device.functions is None
    assert device.cooling_enabled is True
    assert device.has_function("domestic_hot_water") is False


async def test_reads_only_what_the_controller_serves(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """Two bulk reads per poll; the configuration block one register at a time."""
    await device.async_update()
    # The limits and functions come first, from the device's one-time setup.
    assert [(e.address, e.count) for e in mock_unit.read_events] == [
        (201, 1),
        (202, 1),
        (203, 1),
        (204, 1),
        (210, 1),
        (211, 1),
        (0, 19),
        (100, 100),
    ]

    mock_unit.read_events.clear()
    await device.async_update()
    # The limits and functions are read once.
    assert [(e.address, e.count) for e in mock_unit.read_events] == [
        (0, 19),
        (100, 100),
    ]


async def test_decodes_negative_temperatures(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """Temperatures are 16-bit two's complement."""
    mock_unit.holding[107] = 65531
    await device.async_update()
    assert device.readings.outdoor_temperature == -5


async def test_minus_one_degree_is_a_temperature(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """0xFFFF is -1 °C, not an absent sensor."""
    mock_unit.holding[107] = 0xFFFF
    await device.async_update()
    assert device.readings.outdoor_temperature == -1


@pytest.mark.parametrize("raw", [0x7F, 0xFF, 0x7FFF])
async def test_absent_temperature_sensor_is_no_value(
    device: MideaHeatPump, mock_unit: MockModbusUnit, raw: int
) -> None:
    """An absent or broken sensor's marker is no value, not a temperature."""
    mock_unit.holding[107] = raw
    await device.async_update()
    assert device.readings.outdoor_temperature is None


async def test_heating_capacity_is_negative_while_defrosting(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """Defrosting takes heat from the water, which register 148 reports as a
    16-bit two's complement value, not as hundreds of kW."""
    mock_unit.holding[148] = 65258
    await device.async_update()
    assert device.readings.heating_capacity == pytest.approx(-2.78)


@pytest.mark.parametrize(("raw", "expected"), [(0, None), (1100, None), (401, 4.01)])
async def test_cop_filters_idle_and_spikes(
    device: MideaHeatPump, mock_unit: MockModbusUnit, raw: int, expected: float | None
) -> None:
    """COP is None while idle and when it spikes past 10."""
    mock_unit.holding[151] = raw
    await device.async_update()
    assert device.readings.cop == expected


async def test_energy_counter_at_zero_is_no_value(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """A counter that reads 0 has not been reported yet; it is not a reset."""
    mock_unit.holding[143] = 1
    await device.async_update()
    assert device.readings.energy_consumption == pytest.approx(972.54)

    mock_unit.holding[143] = mock_unit.holding[144] = 0
    await device.async_update()
    assert device.readings.energy_consumption is None


async def test_setpoint_limits_come_from_the_device(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """The ranges follow registers 201-204, and Auto uses the heating range."""
    mock_unit.holding[201] = 0x1916  # cooling max 22
    mock_unit.holding[203] = 0x3732  # heating max 50
    await device.async_update()
    assert device.target_range(ModeSetting.COOLING) == (5, 22)
    assert device.target_range(ModeSetting.HEATING) == (25, 50)
    assert device.target_range(ModeSetting.AUTO) == (25, 50)
    assert device.target_range() == (25, 50)


async def test_refused_setpoint_limits_fall_back_to_defaults(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """A controller that refuses the limits keeps the documented ranges."""
    mock_unit.fail_read(201, IllegalDataAddressError())
    report = await device.async_update()
    assert report.updated == {"control", "readings"}
    assert device.target_range(ModeSetting.COOLING) == (5, 25)
    assert device.target_range(ModeSetting.HEATING) == (25, 55)

    # A refusal is final: the limits are not asked for again.
    mock_unit.read_events.clear()
    await device.async_update()
    assert all(e.address < 200 for e in mock_unit.read_events)


async def test_setpoint_limits_retry_after_a_timeout(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """A timeout reading the limits fails that poll; the next poll reads them."""
    mock_unit.fail_read(203, ModbusTimeoutError("no answer"))
    with pytest.raises(ModbusTimeoutError):
        await device.async_update()
    assert device.limits.heating_max is None

    mock_unit.fail_read(203, None)
    report = await device.async_update()
    assert report.updated == {"control", "readings"}
    assert device.limits.heating_max == 55


async def test_insane_setpoint_limits_fall_back_to_defaults(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """A range that is empty or holds the 0xFF sentinel is not trusted."""
    mock_unit.holding[203] = 0x19  # heating max 25, not above the minimum
    mock_unit.holding[202] = 0xFF
    await device.async_update()
    assert device.target_range(ModeSetting.HEATING) == (25, 55)
    assert device.target_range(ModeSetting.COOLING) == (5, 25)


async def test_set_target_keeps_zone_2(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """The Zone 1 setpoint shares its register with Zone 2, which is kept."""
    await device.async_update()
    assert await device.async_set_zone1_target(35) == 35
    assert mock_unit.holding[2] == 0x1E23


@pytest.mark.parametrize(
    ("mode", "requested", "written"),
    [
        (ModeSetting.HEATING, 70, 55),
        (ModeSetting.HEATING, 10, 25),
        (ModeSetting.COOLING, 35, 25),
        (ModeSetting.COOLING, 3, 5),
        (ModeSetting.AUTO, 20, 25),
    ],
)
async def test_set_target_clamps_to_the_live_mode(
    device: MideaHeatPump,
    mock_unit: MockModbusUnit,
    mode: ModeSetting,
    requested: int,
    written: int,
) -> None:
    """A setpoint outside the mode's range is clamped, with the mode read fresh."""
    await device.async_update()
    # Changed on the wired controller after the last poll.
    mock_unit.holding[1] = mode
    assert await device.async_set_zone1_target(requested) == written
    assert mock_unit.holding[2] & 0xFF == written


async def test_set_mode_pulls_the_setpoint_into_range(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """Switching to cooling with a heating setpoint moves the setpoint to 25."""
    await device.async_update()
    await device.async_set_zone1_target(40)

    await device.async_set_mode(ModeSetting.COOLING)

    assert mock_unit.holding[1] == ModeSetting.COOLING
    assert mock_unit.holding[2] == 0x1E19


async def test_set_mode_keeps_a_setpoint_in_range(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """A setpoint valid for the new mode is not written."""
    await device.async_update()
    writes = []
    mock_unit.on_write(writes.append)

    await device.async_set_mode(ModeSetting.AUTO)

    assert [event.address for event in writes] == [1]


async def test_set_power_touches_only_zone_1(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """Power flips bit 1 of register 0 and keeps the other zones' bits."""
    mock_unit.holding[0] = 0b1010  # Zone 2 water and Zone 1 water on
    await device.async_set_power(False)
    assert mock_unit.holding[0] == 0b1000
    await device.async_set_power(True)
    assert mock_unit.holding[0] == 0b1010


async def test_decodes_the_function_settings(device: MideaHeatPump) -> None:
    """Register 5 of the 10 kW unit: silent mode at level 2, the rest off."""
    await device.async_update()
    control = device.control
    assert control.silent_mode is True
    assert control.silent_level is SilentLevel.LEVEL_2
    assert control.eco_mode is False
    assert control.zone1_climate_curve is False
    assert control.zone1_curve == 3


async def test_zone1_curve_rejects_numbers_outside_1_to_9(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """Nothing is written for a curve the controller does not have."""
    await device.async_update()
    for curve in (0, 10):
        with pytest.raises(ValueError, match="not 1-9"):
            await device.async_set_zone1_curve(curve)
    assert mock_unit.holding[18] == 3


async def test_a_refused_component_does_not_fail_the_rest(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """A block the controller refuses lands in the report; the rest refresh."""
    mock_unit.fail_read(150, IllegalDataAddressError())
    report = await device.async_update()
    assert report.updated == {"control"}
    assert isinstance(report.failed["readings"], IllegalDataAddressError)


async def test_a_dropped_link_raises(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """A dead link is not a per-component failure."""
    mock_unit.fail_requests(ModbusConnectionError("gone"))
    with pytest.raises(ModbusConnectionError):
        await device.async_update()


async def test_a_timeout_before_any_answer_raises(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """Nothing answering at all is a timeout, not a report."""
    mock_unit.fail_requests(ModbusTimeoutError("silent"))
    with pytest.raises(ModbusTimeoutError):
        await device.async_update()


async def test_a_timeout_after_an_answer_is_reported(
    device: MideaHeatPump, mock_unit: MockModbusUnit
) -> None:
    """Once the controller has answered, a later timeout is per-component."""
    mock_unit.fail_read(100, ModbusTimeoutError("slow"))
    report = await device.async_update()
    assert report.updated == {"control"}
    assert isinstance(report.failed["readings"], ModbusTimeoutError)


async def test_raw_register_map(
    device: MideaHeatPump, mock_connection: ReusableMockConnection
) -> None:
    """Diagnostics get every register the device reads, undecoded."""
    raw = await device.async_read_raw()
    assert raw["holding"][2] == 7708
    assert raw["holding"][144] == 31718
    assert raw["holding"][203] == 14135
