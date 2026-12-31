"""Private snapshots of the most recent images displayed in a chat."""

import base64
import json
from hashlib import sha256

import storage
from image_worker import MAX_OUTPUT

IMAGE_COUNT = 4
MAX_SNAPSHOT_BYTES = IMAGE_COUNT * (4 * ((MAX_OUTPUT + 2) // 3) + 16384)


def image_anchor(text):
    return sha256(text.encode("utf-8", errors="replace")).hexdigest()


def snapshot_path(chat_file):
    return chat_file.with_suffix(".images")


def load_images(chat_file, *, root):
    try:
        with storage.open_reader(snapshot_path(chat_file), root=root) as handle:
            raw = handle.read(MAX_SNAPSHOT_BYTES + 1)
        if len(raw) > MAX_SNAPSHOT_BYTES:
            return []
        rows = json.loads(raw)
        if not isinstance(rows, list) or len(rows) > IMAGE_COUNT:
            return []
        images = []
        for row in rows:
            if not isinstance(row, list) or len(row) not in (3, 4):
                continue
            label, encoded, width = row[:3]
            anchor = row[3] if len(row) == 4 else None
            if (
                not isinstance(label, str)
                or not isinstance(encoded, str)
                or (width is not None and type(width) is not int)
                or (anchor is not None and not isinstance(anchor, str))
            ):
                continue
            try:
                png = base64.b64decode(encoded, validate=True)
            except ValueError:
                continue
            if len(png) <= MAX_OUTPUT:
                images.append((label, png, width, anchor))
        return images
    except (OSError, ValueError, TypeError, RecursionError):
        return []


def save_image(chat_file, image, *, root):
    images = [
        item
        for item in load_images(chat_file, root=root)
        if (item[1], item[3]) != (image[1], image[3])
    ]
    images.append(image)
    storage.atomic_write_json(
        snapshot_path(chat_file),
        [
            [label, base64.b64encode(png).decode("ascii"), width, anchor]
            for label, png, width, anchor in images[-IMAGE_COUNT:]
        ],
        root=root,
    )
