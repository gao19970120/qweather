"""Regenerate the optional HA precompressed static card after changing the JS."""
from pathlib import Path
import gzip

source = Path(__file__).resolve().parents[1] / "custom_components/new_weather/www/new-weather-card.js"
target = source.with_suffix(".js.gz")
target.write_bytes(gzip.compress(source.read_bytes(), compresslevel=9, mtime=0))
assert gzip.decompress(target.read_bytes()) == source.read_bytes()
print("Updated", target.name)
