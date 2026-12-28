"""Normalize official weather v1 responses into the legacy entity contract."""
from __future__ import annotations
from datetime import datetime
import math


def _number(value, unit=None, factor=1):
    if isinstance(value, dict):
        if unit is not None and value.get("unit") != unit:
            raise ValueError("Unexpected weather unit")
        value = value.get("value")
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Invalid weather value")
    value = float(value) * factor
    if not math.isfinite(value):
        raise ValueError("Non-finite weather value")
    return value


def _percent(value):
    v = _number(value)
    if v is None:
        return None
    if not 0 <= v <= 1:
        raise ValueError("Invalid fractional weather value")
    return round(v * 100)


def _integer(value):
    v = _number(value)
    return None if v is None else round(v)


_COMPASS = dict(zip(
    ("n","nne","ne","ene","e","ese","se","sse","s","ssw","sw","wsw","w","wnw","nw","nnw"),
    ("北","东北偏北","东北","东北偏东","东","东南偏东","东南","东南偏南","南","西南偏南","西南","西南偏西","西","西北偏西","西北","西北偏北"),
))


def _wind(row):
    wind = row.get("wind") or {}
    direction = wind.get("direction") or {}
    compass = str(direction.get("compass") or "").lower()
    return (_number(direction.get("degree")), _COMPASS.get(compass, compass),
            _integer(wind.get("scale")), _number(wind.get("speed"), "m/s", 3.6))


def _ts(value):
    if not isinstance(value, str):
        raise ValueError("Missing weather timestamp")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Weather timestamp requires a timezone")
    return result


def _condition(row):
    condition = row.get("condition")
    if not isinstance(condition, dict) or not condition.get("code"):
        raise ValueError("Missing weather condition")
    return str(condition["code"]), str(condition.get("text") or "")


def _snapshot(row):
    code, text = _condition(row)
    degree, direction, scale, speed = _wind(row)
    rain = row.get("precipitation") or {}
    temp = _number(row.get("temperature"), "°C")
    if temp is None:
        raise ValueError("Missing weather temperature")
    return {
        "temp": temp, "feelsLike": _number(row.get("feelsLike"), "°C"),
        "icon": code, "text": text, "humidity": _percent(row.get("humidity")),
        "wind360": degree, "windDir": direction, "windScale": scale, "windSpeed": speed,
        "pressure": _number(row.get("pressure"), "hPa"),
        "precip": _number(rain.get("amount"), "mm"),
        "pop": _percent(rain.get("probability")),
        "vis": _number(row.get("visibility"), "m", 0.001),
        "dew": _number(row.get("dewPoint"), "°C"),
        "cloud": _percent(row.get("cloudCover")),
        "uvIndex": _integer(row.get("uvIndex")),
        "windGust": _number(row.get("windGust"), "m/s", 3.6),
        "precipIntensity": _number(rain.get("intensity"), "mm/h"),
        "precipType": rain.get("type"),
    }


def current(payload):
    row = _snapshot(payload)
    row["obsTime"] = _ts(payload.get("validTime")).isoformat()
    return row


def hourly(payload):
    hours = payload.get("hours")
    if not isinstance(hours, list) or not hours:
        raise ValueError("Missing hourly forecast")
    out = []
    for item in hours:
        row = _snapshot(item)
        row["fxTime"] = _ts(item.get("forecastTime")).isoformat()
        out.append(row)
    return out


def _mean(a, b):
    return None if a is None or b is None else (a+b)/2


def _sum(a, b):
    return None if a is None or b is None else a+b


def _local_stamp(value, default_tz=None):
    stamp = _ts(value)
    if default_tz is not None and stamp.utcoffset().total_seconds() == 0:
        stamp = stamp.astimezone(default_tz)
    return stamp


def _astro_time(astro, key, default_tz=None):
    value = astro.get(key)
    return _local_stamp(value, default_tz).strftime("%H:%M") if value else ""


def daily(payload, default_tz=None):
    days = payload.get("days")
    if not isinstance(days, list) or not days:
        raise ValueError("Missing daily forecast")
    output = []
    for item in days:
        day = item.get("daytime") or {}
        night = item.get("nighttime") or {}
        # localTime=true is requested. Use the provider's timezone-bearing
        # daytime timestamp, not slicing UTC dates or assuming midnight.
        date = _local_stamp(day.get("forecastStartTime"), default_tz).date().isoformat()
        dcode, dtext = _condition(day)
        ncode, ntext = _condition(night)
        ddegree, ddir, dscale, dspeed = _wind(day)
        ndegree, ndir, nscale, nspeed = _wind(night)
        maximum = _number(item.get("temperatureMax"), "°C")
        minimum = _number(item.get("temperatureMin"), "°C")
        if maximum is None or minimum is None:
            raise ValueError("Missing daily temperature")
        dp = day.get("precipitation") or {}
        np = night.get("precipitation") or {}
        astro = item.get("astro") or {}
        # Official example has no daily pressure or visibility. Never substitute 0.
        row = {
            "fxDate": date, "tempMax": maximum, "tempMin": minimum,
            "tempAvg": _number(item.get("temperatureAvg"), "°C"),
            "iconDay": dcode, "textDay": dtext, "iconNight": ncode, "textNight": ntext,
            "wind360Day": ddegree, "windDirDay": ddir, "windScaleDay": dscale, "windSpeedDay": dspeed,
            "wind360Night": ndegree, "windDirNight": ndir, "windScaleNight": nscale, "windSpeedNight": nspeed,
            "humidity": _mean(_percent(day.get("humidity")), _percent(night.get("humidity"))),
            "humidityDay": _percent(day.get("humidity")), "humidityNight": _percent(night.get("humidity")),
            "cloud": _mean(_percent(day.get("cloudCover")), _percent(night.get("cloudCover"))),
            "precip": _sum(_number(dp.get("amount"), "mm"), _number(np.get("amount"), "mm")),
            "popDay": _percent(dp.get("probability")), "popNight": _percent(np.get("probability")),
            "precipDay": _number(dp.get("amount"), "mm"), "precipNight": _number(np.get("amount"), "mm"),
            "gustDay": _number(day.get("windGustMax"), "m/s", 3.6),
            "gustNight": _number(night.get("windGustMax"), "m/s", 3.6),
            "pressure": _number(item.get("pressure"), "hPa"), "vis": _number(item.get("visibility"), "m", 0.001),
            "uvIndex": _integer(item.get("uvIndexMax")),
            "moonPhase": astro.get("moonPhase"),
        }
        for key in ("sunrise", "sunset", "moonrise", "moonset", "civilDawn", "civilDusk", "solarNoon"):
            row[key] = _astro_time(astro, key, default_tz)
        output.append(row)
    return output


def forecast_urls(host, location, days=10, hours=24):
    lon, lat = (float(v.strip()) for v in location.split(","))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid weather coordinates")
    path = f"{lat:.2f}/{lon:.2f}"
    common = "lang=zh&localTime=true"
    return (
        f"https://{host}/weather/v1/current/{path}?{common}",
        f"https://{host}/weather/v1/daily/{path}?days={days}&{common}",
        f"https://{host}/weather/v1/hourly/{path}?hours={hours}&{common}",
    )


def optional_float(value):
    return None if value in (None, "") else float(value)


def optional_int(value):
    return None if value in (None, "") else round(float(value))


class RecentObservations:
    """One observation per recent local hour; no historical forecast masquerading as observation."""
    def __init__(self):
        self._location = None
        self._samples = {}

    def record(self, location, row, now):
        stamp = _ts(row.get("obsTime"))
        now = now.astimezone(stamp.tzinfo)
        if self._location != location:
            self._location = location
            self._samples.clear()
        elapsed = (now - stamp).total_seconds()
        if elapsed < -60 or elapsed > 7200:
            return
        hour = stamp.replace(minute=0, second=0, microsecond=0)
        previous = self._samples.get(hour)
        if previous is None or stamp > _ts(previous["obsTime"]):
            self._samples[hour] = dict(row)
        self._samples = {key: value for key, value in self._samples.items()
                         if 0 <= (now - key).total_seconds() < 10800}

    def previous_hour(self, location, now):
        from datetime import timedelta
        if self._location != location:
            return None
        previous = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
        # timezone-aware datetime equality compares instants, even with a different UTC offset.
        row = self._samples.get(previous)
        if row is None:
            return None
        return {**row, "source": "recent_qweather_current", "hour": previous.isoformat()}
