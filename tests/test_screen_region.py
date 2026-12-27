import base64
import struct
import zlib

import pytest

from backend.runtime.computer_tools import _encode_png_rgb
from backend.runtime.screen_region import MAX_IMAGE_CHARS, validate_region, visual_messages


def _data_url(rgb, width, height):
    return 'data:image/png;base64,' + base64.b64encode(_encode_png_rgb(rgb, width, height)).decode()


def test_valid_region_is_metadata_free_bounded_png():
    crop = _data_url(bytes([255, 0, 0]) * (80 * 60), 80, 60)
    assert validate_region(crop) == crop
    message = visual_messages('Describe this reviewed crop', crop)
    assert message[0]['content'][1]['image_url']['url'] == crop


@pytest.mark.parametrize('value', [
    None,
    'https://example.com/a.png',
    'data:image/jpeg;base64,not-a-png',
    'data:image/png;base64,not-base64!',
    'data:image/png;base64,',
    'data:image/png;base64,' + base64.b64encode(b'not a png').decode(),
])
def test_invalid_region_data_is_rejected(value):
    with pytest.raises(ValueError):
        validate_region(value)


def test_region_size_is_bounded():
    with pytest.raises(ValueError, match='100,000'):
        validate_region('data:image/png;base64,' + ('A' * (MAX_IMAGE_CHARS + 1)))


def test_metadata_chunks_are_rejected():
    raw = _encode_png_rgb(bytes([1, 2, 3]) * 4, 2, 2)
    # Insert a valid tEXt chunk between IHDR and IDAT.
    kind, payload = b'tEXt', b'Comment\x00private metadata'
    chunk = struct.pack('>I', len(payload)) + kind + payload
    chunk += struct.pack('>I', zlib.crc32(kind + payload) & 0xFFFFFFFF)
    malformed = raw[:33] + chunk + raw[33:]
    crop = 'data:image/png;base64,' + base64.b64encode(malformed).decode()
    with pytest.raises(ValueError, match='metadata'):
        validate_region(crop)


def test_corrupt_chunk_crc_is_rejected():
    raw = bytearray(_encode_png_rgb(bytes([1, 2, 3]) * 4, 2, 2))
    raw[29] ^= 0x01
    crop = 'data:image/png;base64,' + base64.b64encode(raw).decode()
    with pytest.raises(ValueError, match='checksum'):
        validate_region(crop)


def test_oversized_image_dimensions_are_rejected():
    raw = bytearray(_encode_png_rgb(bytes([1, 2, 3]), 1, 1))
    raw[16:24] = struct.pack('>II', 641, 1)
    # Repair IHDR CRC so the dimension check is reached.
    payload = raw[16:29]
    raw[29:33] = struct.pack('>I', zlib.crc32(b'IHDR' + payload) & 0xFFFFFFFF)
    crop = 'data:image/png;base64,' + base64.b64encode(raw).decode()
    with pytest.raises(ValueError, match='640'):
        validate_region(crop)


def test_decompression_beyond_declared_dimensions_is_rejected():
    raw = bytearray(_encode_png_rgb(bytes([1, 2, 3]) * 4, 2, 2))
    # Replace the 2x2 compressed scanlines with a highly-compressible oversized stream.
    payload = zlib.compress(b'\x00' + b'\x00' * (2 * 3) + b'\x00' + b'\x00' * (2 * 3) + b'\x00' * 100000)
    kind = b'IDAT'
    chunk = struct.pack('>I', len(payload)) + kind + payload
    chunk += struct.pack('>I', zlib.crc32(kind + payload) & 0xFFFFFFFF)
    ihdr = bytes(raw[:33])
    iend = bytes(raw[-12:])
    malformed = ihdr + chunk + iend
    crop = 'data:image/png;base64,' + base64.b64encode(malformed).decode()
    with pytest.raises(ValueError):
        validate_region(crop)
