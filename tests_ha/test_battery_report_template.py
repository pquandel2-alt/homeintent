"""Check battery reports against Home Assistant's real template engine."""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template

from custom_components.homeintent.device_health import parse_health_report, report_message
from custom_components.homeintent.entities import EntitySnapshot


async def test_battery_report_reads_valid_live_percentages(hass: HomeAssistant) -> None:
    report = parse_health_report("Sag mir sonntags um 10 Uhr, welche Batterien unter 120 Prozent liegen.")
    assert report is not None
    readings = {
        "Leer": "0",
        "Voll": "100",
        "Zu hoch": "101",
        "Negativ": "-1",
        "Nicht numerisch": "NaN",
        "Unendlich": "inf",
        "Nicht erreichbar": "unavailable",
    }
    batteries = [
        EntitySnapshot(f"sensor.batterie_{index}", name, "sensor", "unavailable", device_class="battery")
        for index, name in enumerate(readings)
    ]
    message = report_message(report, batteries)
    assert message is not None
    preview, source = message
    template = Template(source, hass)
    for battery in batteries:
        hass.states.async_set(battery.entity_id, battery.state)
    assert preview == "Keine Batterie meldet gerade einen Wert."
    assert template.async_render() == preview

    for battery in batteries:
        hass.states.async_set(battery.entity_id, readings[battery.friendly_name])

    assert template.async_render() == (
        "Batterien unter 120 %: Leer (0 %), Voll (100 %). 5 Batterien ohne gültigen Messwert."
    )


@pytest.mark.parametrize("threshold", ["20", "19,500001"])
@pytest.mark.parametrize("reading", ["19.5", "19,5"])
async def test_battery_report_preserves_fractional_readings(hass: HomeAssistant, threshold: str, reading: str) -> None:
    report = parse_health_report(f"Sag mir sonntags um 10 Uhr, welche Batterien unter {threshold} Prozent liegen.")
    assert report is not None
    battery = EntitySnapshot("sensor.tuerakku", "Türakku", "sensor", reading, device_class="battery")
    message = report_message(report, [battery])
    assert message is not None
    preview, source = message
    hass.states.async_set(battery.entity_id, battery.state)

    assert preview == f"Batterien unter {threshold} %: Türakku (19,5 %)"
    assert Template(source, hass).async_render() == preview


async def test_battery_report_sorts_by_current_reading(hass: HomeAssistant) -> None:
    report = parse_health_report("Sag mir sonntags um 10 Uhr, welche Batterien unter 20 Prozent liegen.")
    assert report is not None
    door = EntitySnapshot("sensor.tuerakku", "Türakku", "sensor", "10", device_class="battery")
    window = EntitySnapshot("sensor.fensterakku", "Fensterakku", "sensor", "9.5", device_class="battery")
    message = report_message(report, [door, window])
    assert message is not None
    preview, source = message
    template = Template(source, hass)
    hass.states.async_set(door.entity_id, door.state)
    hass.states.async_set(window.entity_id, window.state)

    assert preview == "Batterien unter 20 %: Fensterakku (9,5 %), Türakku (10 %)"
    assert template.async_render() == preview

    hass.states.async_set(door.entity_id, "8")
    assert template.async_render() == "Batterien unter 20 %: Türakku (8 %), Fensterakku (9,5 %)"


async def test_battery_report_discloses_partial_readings(hass: HomeAssistant) -> None:
    report = parse_health_report("Sag mir sonntags um 10 Uhr, welche Batterien unter 20 Prozent liegen.")
    assert report is not None
    door = EntitySnapshot("sensor.tuerakku", "Türakku", "sensor", "9", device_class="battery")
    window = EntitySnapshot("sensor.fensterakku", "Fensterakku", "sensor", "101", device_class="battery")
    message = report_message(report, [door, window])
    assert message is not None
    preview, source = message
    template = Template(source, hass)
    hass.states.async_set(door.entity_id, door.state)
    hass.states.async_set(window.entity_id, window.state)

    assert preview == "Batterien unter 20 %: Türakku (9 %). 1 Batterie ohne gültigen Messwert."
    assert template.async_render() == preview

    hass.states.async_set(door.entity_id, "20")
    assert template.async_render() == (
        "Keine Batterie mit gültigem Messwert liegt unter 20 %. 1 Batterie ohne gültigen Messwert."
    )
