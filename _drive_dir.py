import json
import subprocess
import urllib.request
from pathlib import Path

ROOT = Path(r"c:\Users\zacka\Downloads\Bitcoin_Bot\assets\cities")
STILL = ROOT / "page-day.jpg"
RAW = ROOT / "page-drive.mp4"
prompt = (
    "One-way traffic only. Every car drives away from the camera, straight down the boulevard into the distance. "
    "The viewer sees the rear of every car. No car faces the camera. No car reverses, slides sideways, or crosses the yellow line. "
    "The pink car starts close on the right and drives away until it is small. The other cars follow in the same direction, in their lanes. "
    "Buildings, palms, and the bay stay fixed. Locked camera. Smooth realistic motion, no morphing, no flicker, no text, no logos."
)
proc = subprocess.run(
    ["cmd", "/c", "higgsfield", "generate", "create", "seedance_2_0",
     "--mode", "std", "--start-image", str(STILL), "--prompt", prompt,
     "--duration", "12", "--resolution", "1080p", "--bitrate_mode", "high",
     "--aspect_ratio", "16:9", "--generate_audio", "false",
     "--wait", "--wait-timeout", "20m", "--json"],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
blob = proc.stdout or ""
start = blob.find("[")
if start < 0:
    start = blob.find("{")
if proc.returncode != 0 or start < 0:
    raise SystemExit((proc.stderr or blob)[-900:])
data, _ = json.JSONDecoder().raw_decode(blob[start:])
job = data[0] if isinstance(data, list) else data
url = job["result_url"]
urllib.request.urlretrieve(url, RAW)
print("raw", RAW.stat().st_size, url, flush=True)
