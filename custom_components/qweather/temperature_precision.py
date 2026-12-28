"""Preserve v1 temperature values at the integration boundary.

HA 2026.12 rounds weather temperatures to 0.1 °C (or whole/half steps).
Do not change HA's global rounding or set an unsupported precision=0.01.
Only these custom entities restore their native temperature fields after
HA performs its usual unit conversion.
"""
from math import isfinite
from homeassistant.const import UnitOfTemperature
from homeassistant.util.unit_conversion import TemperatureConverter


def exact_temperature(value, from_unit, to_unit):
    """Keep native values unchanged; round only a converted value to hundredths."""
    if value is None or isinstance(value, bool):
        return None
    try:
        native = float(value)
        if not isfinite(native):
            return None
        if from_unit == to_unit:
            return native
        return round(TemperatureConverter.convert(native, from_unit, to_unit), 2)
    except (TypeError, ValueError):
        return None


class ExactTemperatureMixin:
    """WeatherEntity-local precision, without changing unrelated weather entities."""

    def _exact_temperature_attributes(self, attributes):
        # The base class defines the configured display unit. Always keep
        # the native source attributes in addition to standard display fields.
        source = self.native_temperature_unit or UnitOfTemperature.CELSIUS
        destination = self.capability_attributes.get("temperature_unit") or source
        for key in ("temperature", "apparent_temperature", "dew_point"):
            raw_key = "native_" + key
            raw = exact_temperature(getattr(self, raw_key, None), source, source)
            attributes[raw_key] = raw
            attributes[key] = exact_temperature(raw, source, destination)
        attributes["native_temperature_unit"] = source
        return attributes

    @property
    def state_attributes(self):
        return self._exact_temperature_attributes(super().state_attributes)

    def _convert_forecast(self, native_forecast_list):
        """Retain HA's normal forecast conversion except its temperature rounding."""
        forecasts = super()._convert_forecast(native_forecast_list)
        source = self.native_temperature_unit or UnitOfTemperature.CELSIUS
        destination = self.capability_attributes.get("temperature_unit") or source
        for raw, converted in zip(native_forecast_list, forecasts):
            for target, candidates in (
                ("temperature", ("native_temperature", "temperature")),
                ("templow", ("native_templow", "native_temp_low", "templow")),
                ("apparent_temperature", ("native_apparent_temperature", "apparent_temperature")),
                ("dew_point", ("native_dew_point", "dew_point")),
            ):
                present = next((key for key in candidates if key in raw), None)
                if present is None:
                    continue
                value = exact_temperature(raw[present], source, destination)
                if value is not None:
                    converted[target] = value
        return forecasts
