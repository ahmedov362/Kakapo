"""Private snapshots of the most recent images displayed in a chat."""

import base64
import json
from hashlib import sha256

import storage
from image_worker import MAX_OUTPUT

IMAGE_COUNT = 4
MAX_SNAPSHOT_BYTES = IMAGE_COUNT * (4 * ((MAX_OUTPUT + 2) // 3) + 16384)


def image_anchor(text):
    return sha256(text.encode("utf-8")).hexdigest()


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
                return []
            label, encoded, width, *anchor = row
            if not isinstance(label, str) or (
                width is not None and type(width) is not int
            ):
                return []
            png = base64.b64decode(encoded, validate=True)
            if len(png) > MAX_OUTPUT:
                return []
            images.append((label, png, width, anchor[0] if anchor else None))
        return images
    except OSError, ValueError, TypeError, RecursionError:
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
