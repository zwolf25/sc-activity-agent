"""B-81: one-time re-save of the photo library JPEGs at a lower quality (same pixel size). Dev tool only: needs Pillow
(`pip install pillow`), which the agent itself does not use. Run once, review a few photos, commit. Safe to re-run: a file
that would not get smaller is left alone."""
import io
import sys
from pathlib import Path

from PIL import Image

QUALITY = int(sys.argv[1]) if len(sys.argv) > 1 else 72
before = after = 0
for f in sorted(Path(__file__).resolve().parent.parent.joinpath("sc_activity_agent", "photos").glob("*.jpg")):
    raw = f.read_bytes()
    buf = io.BytesIO()
    Image.open(f).convert("RGB").save(buf, "JPEG", quality=QUALITY, optimize=True, progressive=True)
    new = buf.getvalue()
    before += len(raw)
    if len(new) < len(raw):
        f.write_bytes(new)
    after += min(len(new), len(raw))
print(f"{before / 1e6:.1f} MB -> {after / 1e6:.1f} MB at quality {QUALITY}")
