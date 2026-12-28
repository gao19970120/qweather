"""Test real current-hour bridge methods with no Home Assistant instance."""
import ast
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "new_weather"


class BridgeTest(unittest.TestCase):
    def setUp(self):
        tz = timezone(timedelta(hours=8))
        self.now = datetime(2026,12,28,12,35,tzinfo=tz)
        module=ast.parse((ROOT/"weather.py").read_text(encoding="utf8"))
        node=next(n for n in module.body if isinstance(n,ast.ClassDef) and n.name=="NewWeatherBridgeEntity")
        methods={"_with_current_hour","_build_current_hour_snapshot","_forecast_hour_key"}
        base = ast.ClassDef(name="Fixture", bases=[], keywords=[], body=[n for n in node.body if getattr(n,"name",None) in methods], decorator_list=[])
        namespace={"datetime":datetime,"dt_util":SimpleNamespace(now=lambda:self.now,as_local=lambda d:d.astimezone(tz))}
        for name, key in {
            "ATTR_FORECAST_TIME":"datetime","ATTR_FORECAST_NATIVE_TEMP":"native_temperature",
            "ATTR_FORECAST_CONDITION":"condition","ATTR_FORECAST_NATIVE_PRECIPITATION":"native_precipitation",
            "ATTR_FORECAST_NATIVE_WIND_SPEED":"native_wind_speed","ATTR_FORECAST_WIND_BEARING":"wind_bearing",
            "ATTR_FORECAST_PRECIPITATION_PROBABILITY":"precipitation_probability",
            "ATTR_FORECAST_NATIVE_PRESSURE":"native_pressure"
        }.items():namespace[name]=key
        exec(compile(ast.fix_missing_locations(ast.Module(body=[base],type_ignores=[])),str(ROOT/"weather.py"),"exec"),namespace)
        self.entity=namespace["Fixture"](); self.entity.native_temperature=5.23; self.entity.native_apparent_temperature=0
        self.entity.condition="sunny";self.entity.native_wind_speed=10;self.entity.wind_bearing=0
        self.entity.native_pressure=1014;self.entity.humidity=45
        self.entity._previous_hourly_forecast=[]
        self.attrs={"weather_observation_time":"2026-12-28T12:30:00+08:00","apparent_temperature":0,
            "wind_gust":18,"precipitation_intensity":0,"uv_index":0,"visibility":12,"windscale":None}
        self.entity._attr=lambda k,default=None:self.attrs.get(k,default)

    def test_fresh_observation_new_fields_and_no_fabrication(self):
        s=self.entity._build_current_hour_snapshot()
        self.assertEqual(s["source"],"current_observation")
        self.assertEqual(s["observation_time"],self.attrs["weather_observation_time"])
        self.assertEqual(s["wind_gust"],18)
        self.assertEqual(s["apparent_temperature"],0)
        self.assertEqual(s["native_temperature"],5.23)
        self.assertEqual(s["precipitation_intensity"],0)
        self.assertEqual(s["uv_index"],0)
        self.assertIsNone(s["windscaleday"])
        self.assertIsNone(s["native_precipitation"])
        self.assertIsNone(s["precipitation_probability"])

    def test_missing_and_stale_values_not_fabricated(self):
        self.attrs.pop("wind_gust")
        self.assertIsNone(self.entity._build_current_hour_snapshot()["wind_gust"])
        self.attrs["weather_observation_time"]="2026-12-28T11:59:00+08:00"
        self.assertIsNone(self.entity._build_current_hour_snapshot())

    def test_existing_forecast_preserved_not_relabelled(self):
        row={"datetime":"2026-12-28 12:00","wind_gust":19}
        future={"datetime":"2026-12-28 13:00","wind_gust":20}
        self.assertEqual(self.entity._with_current_hour([row,future]),[row,future])
        self.entity._previous_hourly_forecast=[row]
        self.assertEqual(self.entity._with_current_hour([future]),[row,future])
        self.assertNotIn("source",row)
