"""Bounded image decoding in a disposable subprocess, never in the agent process."""

import io
import os
import resource
import sys
import warnings

MAX_INPUT = 10 * 1024 * 1024
MAX_OUTPUT = 80 * 1024 * 1024
MAX_PIXELS = 20_000_000
MAX_DIMENSION = 8192


def check_size(width: int, height: int) -> None:
    if not (
        0 < width <= MAX_DIMENSION
        and 0 < height <= MAX_DIMENSION
        and width * height <= MAX_PIXELS
    ):
        raise ValueError("Изображение превышает лимит размеров или 20 мегапикселей.")


def convert(data: bytes) -> bytes:
    if len(data) > MAX_INPUT:
        raise ValueError("Файл изображения больше 10 МиБ.")
    normalized = data.replace(b"\x00", b"").lower()
    if any(
        value in normalized
        for value in (b"<!doctype", b"<!entity", b"<?xml-stylesheet")
    ):
        raise ValueError("DOCTYPE и XML-сущности в изображениях запрещены.")
    if b"<svg" in normalized[:65536]:
        from xml.etree import ElementTree

        svg = ElementTree.fromstring(data)
        for element in svg.iter():
            if element.tag.rsplit("}", 1)[-1].lower() in {"script", "foreignobject"}:
                raise ValueError("Активное содержимое SVG запрещено.")
            for name, value in element.attrib.items():
                if name.rsplit("}", 1)[-1].lower() == "href" and not value.startswith(
                    "#"
                ):
                    raise ValueError("Внешние ссылки SVG запрещены.")
        if b"url(" in normalized or b"@import" in normalized:
            raise ValueError("CSS-ссылки SVG запрещены.")
        from wand.image import Image as WandImage

        with WandImage.ping(blob=data) as ping:
            check_size(ping.width, ping.height)
        with WandImage(blob=data) as image:
            check_size(image.width, image.height)
            image.strip()
            png = image.make_blob("png")
    else:
        from PIL import Image

        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(
            io.BytesIO(data),
            formats=["PNG", "JPEG", "WEBP", "GIF", "BMP", "TIFF", "ICO"],
        ) as image:
            check_size(*image.size)
            image.seek(0)
            converted = image.convert("RGBA")
            converted.info.clear()
            with converted, io.BytesIO() as output:
                converted.save(output, format="PNG")
                png = output.getvalue()
    if len(png) > MAX_OUTPUT:
        raise ValueError("Результат декодирования превышает лимит.")
    return png


def main() -> int:
    for kind, (soft, hard) in (
        (resource.RLIMIT_AS, (512 * 1024 * 1024,) * 2),
        (resource.RLIMIT_CPU, (5, 6)),
        (resource.RLIMIT_FSIZE, (16 * 1024 * 1024,) * 2),
    ):
        try:
            current_soft, current_hard = resource.getrlimit(kind)
            if current_hard != resource.RLIM_INFINITY:
                hard = min(hard, current_hard)
            if current_soft != resource.RLIM_INFINITY:
                soft = min(soft, current_soft)
            resource.setrlimit(kind, (min(soft, hard), hard))
        except (OSError, ValueError):
            # Some kernels reject individual limits. The caller still
            # enforces a timeout and decoding retains its own size limits.
            pass
    for key, value in {
        "MEMORY": "128MiB",
        "MAP": "128MiB",
        "DISK": "0",
        "THREAD": "1",
        "TIME": "5",
        "WIDTH": "8192",
        "HEIGHT": "8192",
    }.items():
        os.environ[f"MAGICK_{key}_LIMIT"] = value
    try:
        png = convert(sys.stdin.buffer.read(MAX_INPUT + 1))
        sys.stdout.buffer.write(png)
        return 0
    except Exception as exc:  # noqa: BLE001 — граница сторонних декодеров
        print(f"Декодирование отклонено: {type(exc).__name__}.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
