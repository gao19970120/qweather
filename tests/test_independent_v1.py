"""Offline regression tests: no network, no real account credentials, no HA instance required."""
import base64
import copy
import importlib.util
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "qweather"

def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + ".py"))
    result = importlib.util.module_from_spec(spec)
    sys.modules[name] = result
    spec.loader.exec_module(result)
    return result

auth = load("auth")
v1 = load("weather_v1")
api_errors = load("api_errors")
warning_v1 = load("warning_v1")

def decode(data):
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))

def quantity(value, unit):
    return {"value": value, "unit": unit}

def snapshot():
    return {
        "validTime": "2027-01-01T08:30:00+08:00",
        "condition": {"code": "102", "text": "少云"},
        "temperature": quantity(5.5, "°C"), "feelsLike": quantity(1.5, "°C"),
        "humidity": 0.69, "cloudCover": 0.15,
        "wind": {"direction": {"degree": 45, "compass": "ne"}, "speed": quantity(4, "m/s"), "scale": 3},
        "windGust": quantity(7, "m/s"),
        "precipitation": {"amount": quantity(0.2, "mm"), "intensity": quantity(0.4, "mm/h"), "probability": .35, "type": "rain"},
        "pressure": quantity(1013, "hPa"),
        "visibility": quantity(12000, "m"), "dewPoint": quantity(0, "°C"), "uvIndex": 2,
    }

def day():
    base = snapshot()
    return {
        "forecastStartTime": "2026-12-31T16:00:00Z",
        "temperatureMax": quantity(10,"°C"), "temperatureMin": quantity(0,"°C"), "temperatureAvg": quantity(5,"°C"),
        "uvIndexMax": 4,
        "astro": {"sunrise":"2026-12-31T23:01:00Z", "sunset":"2027-01-01T09:30:00Z"},
        "daytime": {**base, "forecastStartTime":"2026-12-31T23:00:00Z", "windGustMax":quantity(7, "m/s")},
        "nighttime": {**base, "forecastStartTime":"2027-01-01T11:00:00Z", "condition":{"code":"150","text":"晴"}},
    }

class AuthTests(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        pem = self.private.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
        self.config = {"auth_type":"jwt","host":"example.re.qweatherapi.com","jwt_developer_id":"Q_TEST","jwt_project_id":"P_TEST","jwt_key_id":"K_TEST","jwt_private_key":pem}

    def test_legacy_header(self):
        self.assertEqual(auth.AuthProvider({"api_key":"synthetic"}).headers(), {"X-QW-Api-Key":"synthetic"})

    def test_signature_and_claims(self):
        provider = auth.AuthProvider(self.config, clock=lambda: 1000000)
        hdr = provider.headers()
        self.assertEqual(list(hdr), ["Authorization"])
        token = hdr["Authorization"].removeprefix("Bearer ")
        a,b,c = token.split(".")
        self.private.public_key().verify(decode(c), (a+"."+b).encode())
        self.assertEqual(json.loads(decode(a)), {"alg":"EdDSA","kid":"K_TEST"})
        self.assertEqual(json.loads(decode(b)), {"iss":"Q_TEST","sub":"P_TEST","iat":999970,"exp":1000870})

    def test_caches_and_refreshes(self):
        now = [1000000]
        provider = auth.AuthProvider(self.config, clock=lambda:now[0])
        first = provider.headers()
        now[0] += 100
        self.assertEqual(first, provider.headers())
        now[0] += 800
        self.assertNotEqual(first, provider.headers())

    def test_blank_secret_preserved_only_in_selected_mode(self):
        config = auth.merge_auth(self.config, {"auth_type":"jwt","jwt_private_key":""})
        self.assertEqual(config["jwt_private_key"], self.config["jwt_private_key"])
        config = auth.merge_auth(config, {"auth_type":"api_key","api_key":"synthetic"})
        self.assertNotIn("jwt_private_key",config)
        self.assertEqual(config["api_key"],"synthetic")

    def test_no_silent_fallback(self):
        bad = {**self.config, "jwt_private_key":"invalid", "api_key":"synthetic"}
        with self.assertRaises(ValueError):
            auth.AuthProvider(bad)

    def test_host_validation(self):
        self.assertEqual(auth.normalize_host("example.re.qweatherapi.com"), "example.re.qweatherapi.com")
        for host in ("example.com", "example.re.qweatherapi.com/path", "evil.com@foo.qweatherapi.com", "example.qweatherapi.com?secret=1"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                auth.normalize_host(host)

class ForecastTests(unittest.TestCase):
    def test_endpoints_lat_lon_and_ranges(self):
        urls=v1.forecast_urls("example.re.qweatherapi.com", "116.41,39.92")
        self.assertIn("/current/39.92/116.41?",urls[0])
        self.assertIn("days=10",urls[1]); self.assertIn("hours=24",urls[2])
        self.assertTrue(all("localTime=true" in url for url in urls))

    def test_current_units(self):
        row=v1.current(snapshot())
        self.assertAlmostEqual(row["windSpeed"],14.4)
        self.assertEqual(row["humidity"],69); self.assertEqual(row["cloud"],15)
        self.assertEqual(row["vis"],12); self.assertEqual(row["temp"],5.5)
        self.assertEqual(row["dew"],0); self.assertEqual(row["pop"],35)
        self.assertEqual(row["windDir"],"东北")
        self.assertAlmostEqual(row["windGust"],25.2)
        self.assertEqual(row["precipIntensity"],.4)

    def test_missing_is_not_zero_and_invalid_is_rejected(self):
        data=snapshot(); data.pop("humidity"); data.pop("pressure")
        row=v1.current(data)
        self.assertIsNone(row["humidity"]); self.assertIsNone(row["pressure"])
        data["temperature"]["unit"]="F"
        with self.assertRaises(ValueError): v1.current(data)
        data=snapshot(); data["humidity"]=1.1
        with self.assertRaises(ValueError): v1.current(data)

    def test_hourly_and_offset(self):
        data=snapshot(); data["forecastTime"]="2027-01-01T00:00:00+08:00"
        rows=v1.hourly({"hours":[data]})
        self.assertEqual(rows[0]["fxTime"],"2027-01-01T00:00:00+08:00")
        self.assertEqual(rows[0]["feelsLike"],1.5)
        with self.assertRaises(ValueError): v1.hourly({"hours":[]})
        with self.assertRaises(ValueError): v1.hourly({"hours":[{"forecastTime":"2027-01-01"}]})

    def test_daily_cross_midnight_day_night(self):
        tz=timezone(timedelta(hours=8))
        row=v1.daily({"days":[day()]},default_tz=tz)[0]
        self.assertEqual(row["fxDate"],"2027-01-01")
        self.assertEqual(row["sunrise"],"07:01")
        self.assertEqual(row["sunset"],"17:30")
        self.assertEqual(row["iconNight"],"150")
        self.assertEqual(row["tempMin"],0)
        self.assertEqual(row["tempAvg"],5)
        self.assertAlmostEqual(row["precip"],.4)
        self.assertIsNone(row["pressure"])
        self.assertIsNone(row["vis"])

    def test_recent_observations_no_fabrication(self):
        ring=v1.RecentObservations()
        tz=timezone(timedelta(hours=8))
        now=datetime(2027,1,1,8,35,tzinfo=tz)
        ring.record("home",v1.current(snapshot()),now)
        self.assertIsNone(ring.previous_hour("home",now))
        later=now+timedelta(hours=1)
        self.assertEqual(ring.previous_hour("home",later)["temp"],5.5)
        self.assertIsNone(ring.previous_hour("other",later))
        self.assertIsNone(ring.previous_hour("home",later+timedelta(hours=1)))
        ring.record("other",v1.current(snapshot()),later)
        self.assertIsNone(ring.previous_hour("home",later))

class ConfigurationProbeTests(unittest.TestCase):
    def test_probe_status_and_no_redirect(self):
        import ast
        from types import SimpleNamespace
        import requests
        calls=[]
        status=[200]
        class FakeResponse:
            @property
            def status_code(self): return status[0]
            def json(self): return snapshot()
        def get(url, **kwargs):
            calls.append((url,kwargs))
            return FakeResponse()
        tree=ast.parse((ROOT/"config_flow.py").read_text(encoding="utf8"))
        node=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=="_validate_credentials")
        ns={"requests":SimpleNamespace(get=get,exceptions=requests.exceptions),"AuthProvider":auth.AuthProvider,"normalize_host":auth.normalize_host,"InvalidHostError":auth.InvalidHostError,"classify_response":api_errors.classify_response,"CONF_HOST":"host"}
        exec(compile(ast.Module(body=[node],type_ignores=[]),str(ROOT/"config_flow.py"),"exec"),ns)
        cfg={"host":"example.re.qweatherapi.com","api_key":"synthetic"}
        v=ns["_validate_credentials"]
        for code,expected in ((200,None),(401,"invalid_auth"),(403,"forbidden"),(429,"rate_limit"),(402,"no_credit"),(500,"server_error")):
            status[0]=code
            with self.subTest(code=code): self.assertEqual(v(cfg),expected)
        self.assertTrue(all("/weather/v1/current/" in url and "synthetic" not in url and not kw["allow_redirects"] for url,kw in calls))
        self.assertEqual(v({**cfg,"host":"wrong.example"}),"invalid_host")


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    """Exercise the actual WeatherData class with an in-memory HTTP transport.

    Extracting the classes avoids importing Home Assistant on Windows.
    This does not test HA entity registration or the real UI.
    """
    async def test_actual_fetch_pipeline_and_history_dedup(self):
        import ast
        import asyncio
        import logging
        from dataclasses import dataclass
        from types import SimpleNamespace
        from urllib.parse import urlsplit
        tz = timezone(timedelta(hours=8))
        fixed = datetime(2027,1,1,8,35,tzinfo=tz)
        current = snapshot()
        hour = {**current, "forecastTime":"2027-01-01T09:00:00+08:00"}
        old = {"code":"200", "weatherDaily":{"tempMax":9,"tempMin":1,"sunrise":"07:00","sunset":"17:00","humidity":57,"precip":1,"pressure":1012},
               "weatherHourly":[{"icon":"100","text":"晴","wind360":45,"windDir":"东北","windScale":2,"windSpeed":4}]}
        calls=[]
        alert_body=[{"metadata":{"zeroResult":True}}]
        events=[]
        failures=set()
        http_failures={}
        clock=[fixed]
        class TestDateTime(datetime):
            @classmethod
            def now(cls, tz=None): return clock[0] if tz is None else clock[0].astimezone(tz)

        class Response:
            def __init__(self, data, status=200, headers=None):
                self.data=data; self.status=status; self.headers=headers or {}
            async def __aenter__(self): return self
            async def __aexit__(self,*args): pass
            def raise_for_status(self): pass
            async def json(self): return copy.deepcopy(self.data)

        class Session:
            def __init__(self, *args, **kwargs):
                self.headers=kwargs.get("headers",{})
            async def __aenter__(self): return self
            async def __aexit__(self,*args): pass
            def get(self,url,**kwargs):
                path=urlsplit(url).path
                calls.append((path,self.headers,kwargs))
                if path in http_failures:
                    return Response(*http_failures[path])
                if path in failures: return Response({"bad":True})
                if "/weatheralert/" in path: return Response(alert_body[0])
                if "/current/" in path: return Response(current)
                if "/daily/" in path: return Response({"days":[day()]})
                if "/hourly/" in path: return Response({"hours":[hour]})
                if "/geo/" in path: return Response({"code":"200","location":[{"id":"test","adm2":"城市","name":"区域","country":"中国"}]})
                if "/historical/" in path: return Response(old)
                if "/minutely/" in path: return Response({"code":"200","minutely":[],"summary":"测试"})
                raise AssertionError(path)

        fake=SimpleNamespace(ClientTimeout=lambda **k:None,TCPConnector=lambda **k:None,ClientSession=Session,ClientError=OSError)
        const=load("const")
        condition=load("condition")
        ns={**vars(const),**vars(condition),"__name__":__name__,"asyncio":asyncio,"aiohttp":fake,"datetime":TestDateTime,"timedelta":timedelta,"dataclass":dataclass,
            "dt_util":SimpleNamespace(now=lambda:clock[0],as_local=lambda dt:dt.astimezone(tz)),
            "weather_v1":v1,"warning_v1":warning_v1,"api_errors":api_errors,"optional_float":v1.optional_float,"optional_int":v1.optional_int,"_LOGGER":logging.getLogger("test-qw")}
        tree=ast.parse((ROOT/"weather.py").read_text(encoding="utf8"))
        names={"Forecast","HourlyForecast","WarningData","MinutelyForecast","WeatherData"}
        module=ast.Module(body=[node for node in tree.body if isinstance(node,ast.ClassDef) and node.name in names],type_ignores=[])
        exec(compile(module,str(ROOT/"weather.py"),"exec"),ns)
        config={"request_auth":auth.AuthProvider({"api_key":"synthetic"}),"enable_hourly":True,"enable_yesterday":True,"enable_minutely":True,"minutely_update_interval_minutes":15,"enable_warning":True,"warning_refresh_interval_minutes":10}
        obj=ns["WeatherData"](SimpleNamespace(bus=SimpleNamespace(async_fire=lambda event,data: events.append((event,data)))),"fixture","test","example.re.qweatherapi.com",config,None,"116.41,39.92",0,update_interval_minutes=30)
        await obj.async_update(fixed,force_update=True)
        self.assertEqual(obj._native_temperature,5.5)
        self.assertEqual(obj._daily_forecast[-1].datetime,"2027-01-01")
        self.assertEqual(obj._daily_forecast[0].datetime,"2026-12-31")
        self.assertEqual(obj._hourly_forecast[0].apparent_temperature,1.5)
        self.assertEqual(obj._minutely_interval,15)
        self.assertEqual(obj._warning_interval,10)
        self.assertEqual(obj.warning_attributes()["warning_status"],"clear")
        self.assertEqual(sum("/historical/" in path for path,_,_ in calls),1)
        self.assertTrue(all(headers.get("X-QW-Api-Key")=="synthetic" and kwargs.get("allow_redirects") is False for _,headers,kwargs in calls))
        failures.add(urlsplit(obj.now_url).path)
        await obj.async_update(fixed,force_update=True)
        self.assertEqual(obj._native_temperature,5.5)
        self.assertEqual(sum("/historical/" in path for path,_,_ in calls),1)
        self.assertEqual(obj._retry_state.snapshot()["_current"]["category"], "invalid_response")
        count=sum(path.startswith("/weather/v1/current/") for path,_,_ in calls)
        await obj.async_update(fixed,force_update=True)
        self.assertEqual(sum(path.startswith("/weather/v1/current/") for path,_,_ in calls),count)
        # After backoff, a 403 Invalid Host locks all routes. Even force
        # overrides must not retry until the backoff expires.
        failures.clear()
        clock[0] += timedelta(minutes=2)
        http_failures[urlsplit(obj.now_url).path]=({"error":{"status":403,"type":"https://dev.qweather.com/docs/resource/error-code/#invalid-host","title":"Invalid Host"}},403,{})
        await obj.async_update(clock[0],force_update=True)
        self.assertEqual(obj._retry_state.snapshot()["global"]["category"],"invalid_host")
        count=len(calls)
        await obj.async_update(clock[0],force_update=True)
        self.assertEqual(len(calls),count)
        self.assertEqual(obj._native_temperature,5.5)
        # Recovery clears diagnostic errors and allows normal updates.
        clock[0] += timedelta(hours=3)
        http_failures.clear()
        await obj.async_update(clock[0],force_update=True)
        self.assertEqual(obj._retry_state.snapshot(),{})
        self.assertEqual(obj._native_temperature,5.5)
        self.assertEqual(sum("/historical/" in path for path,_,_ in calls),1)
        from test_warning_v1 import warning, payload
        # At +10 minutes only the independently configured warning is due.
        alert=warning("a",expiry=(clock[0]+timedelta(hours=3)).isoformat())
        alert_body[0]=payload(alert)
        clock[0]+=timedelta(minutes=10)
        calls.clear()
        await obj.async_update(clock[0])
        self.assertEqual([p for p,_,_ in calls],[urlsplit(obj.warning_url).path])
        self.assertEqual(obj.warning_attributes()["warning_count"],1)
        self.assertEqual(events[-1][0],"qweather_warning")
        self.assertEqual(events[-1][1]["action"],"alert")
        # Failure retains last known state but does not present it as current.
        alert_body[0]={"alerts":[{}]}
        clock[0]+=timedelta(minutes=10)
        await obj.async_update(clock[0])
        self.assertEqual(obj.warning_attributes()["warning_status"],"stale")
        self.assertIsNone(obj.warning_attributes()["warning_count"])
        self.assertEqual(obj.warning_attributes()["warning"][0]["id"],"a")
        alert_body[0]=payload(warning("c","cancel",["a"],expiry=alert["expireTime"]))
        clock[0]+=timedelta(minutes=2)
        await obj.async_update(clock[0])
        self.assertEqual(obj.warning_attributes()["warning_status"],"clear")
        self.assertEqual(events[-1][1]["action"],"cancel")
        count=len(events)
        await obj.async_update(clock[0],force_update=True)
        self.assertEqual(len(events),count)


if __name__ == "__main__":
    unittest.main()
