"""Match complete embedded glyphs at their original physical resolution."""
from math import ceil, floor

from rebuild.institutions.source import digest

_DARK = 160
_GUARD_DARK = 210
_MAX_MATCHES = 24


class EmbeddedGlyphs:
    """Map PDF points through a proven image draw and preserve original pixels."""

    def __init__(self, image, placement):
        self.image = image
        self.gray = image.convert('L')
        self.x0, self.y0, x1, y1 = placement
        self.sx, self.sy = (x1 - self.x0) / image.width, (y1 - self.y0) / image.height

    def to_pixels(self, box):
        """Map a source rectangle outward to its original image samples."""
        x0, y0, x1, y1 = box
        return (floor((x0 - self.x0) / self.sx), floor((y0 - self.y0) / self.sy),
                ceil((x1 - self.x0) / self.sx), ceil((y1 - self.y0) / self.sy))

    def to_points(self, box):
        """Map original image samples to the exact image drawing transform."""
        x0, y0, x1, y1 = box
        return (self.x0 + x0 * self.sx, self.y0 + y0 * self.sy,
                self.x0 + x1 * self.sx, self.y0 + y1 * self.sy)

    def isolated(self, box):
        """Return the original RGB core only when the complete glyph is isolated."""
        x0, y0, x1, y1 = box
        if (not 2 <= x0 < x1 <= self.image.width - 2 or not 2 <= y0 < y1 <= self.image.height - 2
                or not 3 <= x1 - x0 <= 24 or not 3 <= y1 - y0 <= 24):
            return None
        region = self.gray.crop((x0 - 2, y0 - 2, x1 + 2, y1 + 2))
        ink = region.point(lambda value: 255 if value < _DARK else 0)
        relaxed = region.point(lambda value: 255 if value < _GUARD_DARK else 0)
        core = ink.getbbox()
        if core is None or core != relaxed.getbbox() or len(_components(ink)) != 1:
            return None
        left, top, right, bottom = core
        if not (2 <= left < right <= region.width - 2 and 2 <= top < bottom <= region.height - 2):
            return None
        pixels = x0 - 2 + left, y0 - 2 + top, x0 - 2 + right, y0 - 2 + bottom
        return pixels, self.image.crop(pixels).tobytes()

    def exact_matches(self, template):
        """Find every exact original-sample match within a bounded image."""
        box, rgb = template
        width, height = box[2] - box[0], box[3] - box[1]
        pixels = self.image.tobytes()
        stride, pattern, out = self.image.width * 3, width * 3, []
        cursor = -1
        while (cursor := pixels.find(rgb[:pattern], cursor + 1)) >= 0:
            y, byte_x = divmod(cursor, stride)
            if byte_x % 3 or byte_x + pattern > stride or y + height > self.image.height:
                continue
            if all(pixels[cursor + row * stride:cursor + row * stride + pattern]
                   == rgb[row * pattern:(row + 1) * pattern] for row in range(1, height)):
                x = byte_x // 3
                out.append((x, y, x + width, y + height))
                if len(out) > _MAX_MATCHES:
                    return None
        return out

    def terminal_digit(self, word):
        """Resolve the last digit only as a separated, undamaged source component."""
        x0, y0, x1, y1 = self.to_pixels(word)
        if not (1 <= x0 < x1 < self.image.width and 1 <= y0 < y1 < self.image.height):
            return None
        image = self.gray.crop((x0 - 1, y0 - 1, x1 + 1, y1 + 1))
        boxes = []
        for threshold in (_DARK, 190):
            mask = image.point(lambda value: 255 if value < threshold else 0)
            found = sorted(_components(mask), key=lambda box: box[2])
            if len(found) < 2 or found[-2][2] > found[-1][0]:
                return None
            boxes.append(found[-1])
        if boxes[0] != boxes[1]:
            return None
        left, top, right, bottom = boxes[0]
        if not (1 <= left < right < image.width and 1 <= top < bottom < image.height):
            return None
        pixels = x0 - 1 + left, y0 - 1 + top, x0 - 1 + right, y0 - 1 + bottom
        return pixels, self.image.crop(pixels).tobytes()

    def same_shape(self, first, second):
        """Compare normalized hard-ink masks regardless of shade."""
        a, b = [self.gray.crop(glyph[0]).point(lambda value: 255 if value < _DARK else 0)
                for glyph in (first, second)]
        return a.size == b.size and a.tobytes() == b.tobytes()

    def same_original_glyph(self, original, replacement):
        """Require the two OCR boxes to isolate the same physical source component."""
        x0, y0, x1, y1 = self.to_pixels(original)
        # PDF OCR bounds can end inside one original sample after rendering
        # onto the finer page grid. Allow one restored edge and no ambiguity.
        boxes = [(x0, y0, x1, y1), (x0 - 1, y0, x1, y1), (x0, y0 - 1, x1, y1),
                 (x0, y0, x1 + 1, y1), (x0, y0, x1, y1 + 1)]
        isolated = {glyph for box in boxes if (glyph := self.isolated(box)) is not None}
        return isolated == {replacement}


def glyph_receipt(glyph):
    """Record exact source coordinates and a digest for an isolated glyph."""
    return {'core_pixels': glyph[0], 'rgb_sha256': digest(glyph[1])}


def _components(ink):
    pixels = ink.load()
    occupied = {(x, y) for y in range(ink.height) for x in range(ink.width) if pixels[x, y]}
    boxes = []
    while occupied:
        todo = [occupied.pop()]
        component = list(todo)
        while todo:
            x, y = todo.pop()
            for x_next in range(x - 1, x + 2):
                for y_next in range(y - 1, y + 2):
                    neighbor = x_next, y_next
                    if neighbor in occupied:
                        occupied.remove(neighbor)
                        todo.append(neighbor)
                        component.append(neighbor)
        xs, ys = zip(*component)
        boxes.append((min(xs), min(ys), max(xs) + 1, max(ys) + 1))
    return boxes
