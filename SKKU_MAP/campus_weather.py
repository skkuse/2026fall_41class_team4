"""Cache modelled current rainfall at the campus, independent of user GPS."""

from http.client import HTTPException
import json
from math import isfinite
from threading import Lock
from time import monotonic
from urllib.request import urlopen


URL = ("https://api.open-meteo.com/v1/forecast?latitude=37.2940&longitude=126.9748"
       "&current=rain,showers")
_lock = Lock()
_cached = (0, "unavailable")


def campus_rain():
    global _cached
    with _lock:
        if monotonic() < _cached[0]:
            return _cached[1]
        result = "unavailable"
        try:
            with urlopen(URL, timeout=1.5) as response:
                current = json.load(response)["current"]
            rain, showers = current["rain"], current["showers"]
            if all(type(amount) in (float, int) and isfinite(amount) and amount >= 0
                   for amount in (rain, showers)):
                result = "rain" if rain + showers > 0 else "dry"
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            pass
        _cached = (monotonic() + (30 if result == "unavailable" else 180), result)
        return result
