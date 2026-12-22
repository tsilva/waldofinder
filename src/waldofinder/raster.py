"""Bounded RGB input, region transforms and report annotation."""

from pathlib import Path
from struct import iter_unpack
from threading import Lock

import pymupdf
import pyvips

_FONT_LOCK = Lock()
_COLORS = {
    "white": "ffffff",
    "red": "ff0000",
    "green": "008000",
    "blue": "0000ff",
    "orange": "ffa500",
    "black": "000000",
}


def _rgb(value):
    if isinstance(value, str):
        return list(bytes.fromhex(_COLORS.get(value, value.removeprefix("#"))))
    return list(value)


class Raster:
    def __init__(self, image, encoding=None):
        self._image = image
        self.format = encoding

    @classmethod
    def open(cls, source, *, max_pixels=40_000_000):
        raw = source.getvalue() if hasattr(source, "getvalue") else Path(source).read_bytes()
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            encoding, read = "PNG", pyvips.Image.pngload_buffer
        elif raw.startswith(b"\xff\xd8\xff"):
            encoding, read = "JPEG", pyvips.Image.jpegload_buffer
        elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            encoding, read = "WEBP", pyvips.Image.webpload_buffer
        else:
            raise ValueError("Expected PNG, JPEG or WebP")
        try:
            image = read(raw, fail_on="warning")
            if image.width * image.height > max_pixels:
                raise ValueError("Image exceeds the pixel limit")
            rgb = image.autorot().colourspace("srgb").extract_band(0, n=3)
            return cls(rgb.copy_memory(), encoding)
        except pyvips.Error as exc:
            raise ValueError("Invalid image") from exc

    @classmethod
    def blank(cls, size, color="black"):
        return cls(
            pyvips.Image.black(*size).new_from_image(_rgb(color)).copy(interpretation="srgb")
        )

    @classmethod
    def from_rgb(cls, size, data):
        if len(data) != size[0] * size[1] * 3:
            raise ValueError("RGB dimensions disagree")
        return cls(
            pyvips.Image.new_from_memory(data, *size, 3, "uchar").copy(interpretation="srgb")
        )

    @property
    def width(self):
        return self._image.width

    @property
    def height(self):
        return self._image.height

    @property
    def size(self):
        return self.width, self.height

    def copy(self):
        return Raster(self._image)

    def tobytes(self):
        return bytes(self._image.write_to_memory())

    def pixels(self):
        return iter_unpack("BBB", self.tobytes())

    def getpixel(self, point):
        return tuple(map(int, self._image(*point)))

    def crop(self, box):
        x, y, right, bottom = box
        return Raster(self._image.crop(x, y, right - x, bottom - y))

    def resize(self, size, kernel="cubic"):
        width, height = size
        return Raster(
            self._image.resize(width / self.width, vscale=height / self.height, kernel=kernel)
        )

    def thumbnail(self, size, kernel="cubic"):
        ratio = min(size[0] / self.width, size[1] / self.height)
        if ratio < 1:
            self._image = self.resize(
                tuple(max(1, round(n * ratio)) for n in self.size), kernel
            )._image

    def paste(self, other, position):
        self._image = self._image.insert(other._image, *position)

    def rectangle(self, box, *, fill=None, outline=None, width=1):
        left, top, right, bottom = map(int, box)
        for offset in range(width):
            w, h = right - left + 1 - 2 * offset, bottom - top + 1 - 2 * offset
            if min(w, h) < 1:
                break
            self._image = self._image.draw_rect(
                _rgb(fill or outline), left + offset, top + offset, w, h, fill=fill is not None
            )

    def text(self, position, text, *, fill, stroke_width=0, stroke_fill="white"):
        # The PDF renderer bundles Helvetica, even on hosts without system fonts.
        if not text:
            return
        with _FONT_LOCK, pymupdf.open() as pdf:
            page = pdf.new_page(
                width=max(1, pymupdf.get_text_length(text, fontsize=10) + 4), height=16
            )
            page.insert_text((1, 12), text, fontsize=10)
            mask = page.get_pixmap(colorspace=pymupdf.csGRAY, alpha=False)
            ink = 255 - pyvips.Image.new_from_memory(
                mask.samples, mask.width, mask.height, 1, "uchar"
            )
        x, y = position
        if x >= self.width or y >= self.height:
            return
        ink = ink.crop(0, 0, min(ink.width, self.width - x), min(ink.height, self.height - y))
        region = self._image.crop(x, y, ink.width, ink.height)
        if stroke_width:
            size = 2 * stroke_width + 1
            region = ink.rank(size, size, size * size - 1).ifthenelse(
                _rgb(stroke_fill), region, blend=True
            )
        self._image = self._image.insert(ink.ifthenelse(_rgb(fill), region, blend=True), x, y)

    def save(self, target, *, format=None, quality=75, method=4, subsampling=None, optimize=False):
        encoding = (format or Path(target).suffix[1:]).upper()
        if encoding == "PNG":
            raw = self._image.pngsave_buffer(strip=True)
        elif encoding in ("JPEG", "JPG"):
            raw = self._image.jpegsave_buffer(
                Q=quality,
                strip=True,
                optimize_coding=optimize,
                subsample_mode="off" if subsampling == 0 else "auto",
            )
        elif encoding == "WEBP":
            raw = self._image.webpsave_buffer(Q=quality, effort=method, strip=True)
        else:
            raise ValueError("Expected PNG, JPEG or WebP")
        if hasattr(target, "write"):
            target.write(raw)
        else:
            Path(target).write_bytes(raw)
