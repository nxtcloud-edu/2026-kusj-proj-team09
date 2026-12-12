"""Write a deterministic synthetic 8–10 MiB JPEG to the test's temp folder."""
import random
import sys
from pathlib import Path

from PIL import Image

width, height = 3600, 2400
pixels = random.Random(41).randbytes(width * height * 3)
image = Image.frombytes("RGB", (width, height), pixels)
exif = Image.Exif()
exif[271] = "QA Camera"
exif[34853] = {1: "N", 2: (0, 0, 0), 3: "E", 4: (0, 0, 0)}
for quality in range(98, 88, -1):
    image.save(sys.argv[1], quality=quality, exif=exif)
    if 8 * 1024**2 < Path(sys.argv[1]).stat().st_size <= 10 * 1024**2:
        break
else:
    raise RuntimeError("Fixture size outside test range")
