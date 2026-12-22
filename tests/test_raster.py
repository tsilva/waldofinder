"""Known image structures exercise the codec boundary independently of the web UI."""

from io import BytesIO

import pytest

from waldofinder.raster import Raster


def test_orient_once_and_strip_metadata():
    data = BytesIO()
    Raster.blank((8, 4), "red").save(data, format="JPEG")
    # EXIF IFD0 contains only orientation 6 (90 degrees clockwise).
    exif = bytes.fromhex("45786966000049492a0008000000010012010300010000000600000000000000")
    raw = data.getvalue()
    tagged = raw[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + raw[2:]
    oriented = Raster.open(BytesIO(tagged))
    assert oriented.size == (4, 8)
    clean = BytesIO()
    oriented.save(clean, format="PNG")
    assert b"Exif" not in clean.getvalue()
    assert Raster.open(clean).size == oriented.size


def test_bounds_and_format_rejection():
    data = BytesIO()
    Raster.blank((8, 4)).save(data, format="PNG")
    with pytest.raises(ValueError, match="pixel limit"):
        Raster.open(data, max_pixels=31)
    for raw in (b"<svg/>", data.getvalue()[:24], b"RIFF0000WEBP"):
        with pytest.raises(ValueError):
            Raster.open(BytesIO(raw))


def test_annotation_leaves_original_pixels_alone():
    image = Raster.blank((100, 50), "blue")
    result = image.copy()
    result.rectangle((2, 2, 24, 24), outline="red", width=2)
    result.text((4, 4), "grid", fill="white")
    assert image.getpixel((2, 2)) == (0, 0, 255)
    assert result.getpixel((2, 2)) == (255, 0, 0)
    assert result.crop((4, 4, 24, 24)).tobytes() != image.crop((4, 4, 24, 24)).tobytes()
