"""Exercise the integration-local precision helpers against a rounded HA-like base."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from math import isfinite

ROOT=Path(__file__).resolve().parents[1]/"custom_components"

class Converter:
    @staticmethod
    def convert(value, source, target):
        if source==target: return value
        if source=="°C" and target=="°F": return value*9/5+32
        if source=="°F" and target=="°C": return (value-32)*5/9
        raise ValueError("invalid unit")


class PrecisionTests(unittest.TestCase):
    def setUp(self):
        tree=ast.parse((ROOT/"qweather"/"temperature_precision.py").read_text(encoding="utf8"))
        namespace={"isfinite":isfinite,"UnitOfTemperature":SimpleNamespace(CELSIUS="°C"),"TemperatureConverter":Converter}
        nodes=[n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.ClassDef))]
        exec(compile(ast.Module(body=nodes,type_ignores=[]),"<precision>","exec"),namespace)
        self.exact=namespace["exact_temperature"]
        self.ns=namespace

        class RoundedWeather:
            native_temperature_unit="°C"
            capability_attributes={"temperature_unit":"°C"}
            native_temperature=9.23
            native_apparent_temperature=-3.47
            native_dew_point=0.0
            @property
            def state_attributes(self):
                return {"temperature":9.2,"apparent_temperature":-3.5,"dew_point":0,"humidity":62}
            def _convert_forecast(self, rows):
                return [{"temperature":round(row["native_temperature"],1) if row.get("native_temperature") is not None else None,
                         "untouched":"value"} for row in rows]
        self.entity=type("Fixture",(namespace["ExactTemperatureMixin"],RoundedWeather),{})()

    def test_state_retains_original_positive_negative_and_zero(self):
        s=self.entity.state_attributes
        self.assertEqual(s["temperature"],9.23)
        self.assertEqual(s["apparent_temperature"],-3.47)
        self.assertEqual(s["dew_point"],0)
        self.assertEqual(s["native_temperature"],9.23)
        self.assertEqual(s["native_apparent_temperature"],-3.47)
        self.assertEqual(s["native_temperature_unit"],"°C")
        self.assertEqual(s["humidity"],62)

    def test_raw_value_and_conversion_and_missing(self):
        self.assertEqual(self.exact(9.23,"°C","°C"),9.23)
        self.assertEqual(self.exact(9.23,"°C","°F"),48.61)
        for x in (None,True,float("nan"),float("inf"),"invalid"):
            self.assertIsNone(self.exact(x,"°C","°C"))
        self.entity.capability_attributes={"temperature_unit":"°F"}
        self.assertEqual(self.entity.state_attributes["temperature"],48.61)
        self.assertEqual(self.entity.state_attributes["native_temperature"],9.23)
        self.entity.native_temperature=None
        self.assertIsNone(self.entity.state_attributes["temperature"])

    def test_standard_forecast_keeps_native_air_feels_and_daily_low(self):
        rows=[{"native_temperature":9.23,"native_apparent_temperature":-3.47,"native_templow":0.01},
              {"native_temperature":0,"apparent_temperature":0,"native_temp_low":-12.34},
              {"native_temperature":None,"native_apparent_temperature":None}]
        converted=self.entity._convert_forecast(rows)
        self.assertEqual(converted[0]["temperature"],9.23)
        self.assertEqual(converted[0]["apparent_temperature"],-3.47)
        self.assertEqual(converted[0]["templow"],0.01)
        self.assertEqual(converted[1]["temperature"],0)
        self.assertEqual(converted[1]["apparent_temperature"],0)
        self.assertEqual(converted[1]["templow"],-12.34)
        self.assertIsNone(converted[2]["temperature"])
        self.assertNotIn("apparent_temperature",converted[2])
        self.assertEqual(converted[0]["untouched"],"value")

    def test_bridge_prefers_source_native_precision_and_keeps_legacy_fallback(self):
        tree=ast.parse((ROOT/"new_weather"/"weather.py").read_text(encoding="utf8"))
        bridge=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="NewWeatherBridgeEntity")
        methods=[n for n in bridge.body if getattr(n,"name",None) in ("_source_temperature","native_temperature","native_apparent_temperature","native_dew_point")]
        fake=ast.ClassDef(name="FixtureBridge",bases=[],keywords=[],decorator_list=[],body=methods)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fake],type_ignores=[])),"<bridge>","exec"),self.ns)
        entity=self.ns["FixtureBridge"]()
        src={"temperature":9.2,"apparent_temperature":-3.5,"native_temperature":9.23,
             "native_apparent_temperature":-3.47,"native_dew_point":0,"native_temperature_unit":"°C"}
        entity._attr=lambda k,default=None:src.get(k,default)
        self.assertEqual(entity.native_temperature,9.23)
        self.assertEqual(entity.native_apparent_temperature,-3.47)
        self.assertEqual(entity.native_dew_point,0)
        src.clear();src.update({"temperature":50.46,"temperature_unit":"°F"})
        self.assertEqual(entity.native_temperature,10.26)
        self.assertIsNone(entity.native_apparent_temperature)
