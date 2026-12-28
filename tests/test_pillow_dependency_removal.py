import re
import struct
import zlib
from pathlib import Path

import pytest

from backend.runtime.computer_tools import _encode_png_rgb


ROOT = Path(__file__).resolve().parents[1]


def _read_chunks(png):
    assert png[:8] == b'\x89PNG\r\n\x1a\n'
    offset = 8
    chunks = []
    while offset < len(png):
        size = struct.unpack('>I', png[offset:offset + 4])[0]
        kind = png[offset + 4:offset + 8]
        payload = png[offset + 8:offset + 8 + size]
        crc = struct.unpack('>I', png[offset + 8 + size:offset + 12 + size])[0]
        assert crc == zlib.crc32(kind + payload) & 0xFFFFFFFF
        chunks.append((kind, payload))
        offset += 12 + size
    assert offset == len(png)
    return chunks


def test_png_encoder_writes_valid_rgb_png_without_pillow():
    png = _encode_png_rgb(bytes([255, 0, 0, 0, 255, 0]), 2, 1)
    chunks = _read_chunks(png)
    assert [kind for kind, _ in chunks] == [b'IHDR', b'IDAT', b'IEND']
    assert struct.unpack('>IIBBBBB', chunks[0][1]) == (2, 1, 8, 2, 0, 0, 0)
    assert zlib.decompress(chunks[1][1]) == b'\x00\xff\x00\x00\x00\xff\x00'


@pytest.mark.parametrize(('rgb', 'width', 'height'), [
    (b'', 0, 1),
    (b'', 1, 0),
    (b'\x00' * 3, 2, 1),
    (b'\x00' * 3, 32769, 1),
    (b'\x00' * 3, 10000, 10000),
])
def test_png_encoder_rejects_invalid_dimensions_or_buffer(rgb, width, height):
    with pytest.raises(ValueError):
        _encode_png_rgb(rgb, width, height)


def test_project_has_no_direct_pillow_imports_or_dependency_pins():
    for folder in ('backend', 'scripts', 'sdk', 'tests'):
        for path in (ROOT / folder).rglob('*.py'):
            source = path.read_text(encoding='utf-8')
            assert not re.search(r'(?m)^\s*(?:from\s+PIL\b|import\s+PIL\b)', source), str(path)

    for manifest in ('requirements.txt', 'requirements-release.txt'):
        lines = (ROOT / manifest).read_text(encoding='utf-8').splitlines()
        active = [line.split('#', 1)[0].strip() for line in lines]
        assert not any(re.match(r'(?i)^pillow(?:[<>=!~;\[]|$)', line) for line in active), manifest
        assert any(re.match(r'(?i)^mss==10\.2\.0$', line) for line in active), manifest
