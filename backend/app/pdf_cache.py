"""Read archived extraction JSON with bounded page and metadata decoding."""
import gzip
import json

from .pdf_text import ExtractionError

VALUE_LIMIT = 8 * 1024 * 1024
DOCUMENT_LIMIT = 128 * 1024 * 1024


class CacheReader:
    def __init__(self, stream):
        self.stream, self.buffer, self.total, self.eof = stream, '', 0, False
        self.decoder = json.JSONDecoder()

    def fill(self):
        chunk = self.stream.read(65536)
        self.total += len(chunk)
        if self.total > DOCUMENT_LIMIT or len(self.buffer) + len(chunk) > VALUE_LIMIT:
            raise ExtractionError('PDF cache page or metadata exceeded its size limit')
        self.buffer += chunk
        self.eof = not chunk

    def peek(self):
        self.buffer = self.buffer.lstrip()
        while not self.buffer and not self.eof:
            self.fill()
            self.buffer = self.buffer.lstrip()
        return self.buffer[:1]

    def expect(self, token):
        if self.peek() != token:
            raise ExtractionError('Invalid PDF cache structure')
        self.buffer = self.buffer[1:]

    def value(self):
        self.peek()
        while True:
            try:
                value, end = self.decoder.raw_decode(self.buffer)
            except json.JSONDecodeError as exc:
                if self.eof:
                    raise ExtractionError('Invalid PDF cache JSON') from exc
                self.fill()
                continue
            # A number at a read boundary may still have unread digits.
            if end == len(self.buffer) and not self.eof:
                self.fill()
                continue
            self.buffer = self.buffer[end:]
            return value

    def pages(self):
        self.expect('[')
        pages = []
        if self.peek() != ']':
            while True:
                pages.append(self.value())
                if len(pages) > 20000:
                    raise ExtractionError('PDF cache exceeded its page limit')
                if self.peek() == ']':
                    break
                self.expect(',')
        self.expect(']')
        return pages


def read_cache(path):
    """Decode each page separately while retaining all evidence and rejecting malformed caches."""
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        reader = CacheReader(stream)
        reader.expect('{')
        result = {}
        if reader.peek() != '}':
            while True:
                key = reader.value()
                if not isinstance(key, str) or key in result:
                    raise ExtractionError('Invalid PDF cache key')
                reader.expect(':')
                result[key] = reader.pages() if key == 'pages' else reader.value()
                if reader.peek() == '}':
                    break
                reader.expect(',')
        reader.expect('}')
        if reader.peek():
            raise ExtractionError('Trailing PDF cache content')
        return result
