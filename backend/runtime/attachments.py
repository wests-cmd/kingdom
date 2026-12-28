"""Content-addressed, compressed task inputs; uploaded code is never executed."""
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import struct
import time
import tempfile
from threading import RLock
import zipfile
import zlib

MAX_FILE = 20 * 1024 * 1024
MAX_TEXT = 2_000_000
TEXT_EXT = {'.txt', '.md', '.py', '.js', '.jsx', '.ts', '.tsx', '.json', '.yaml', '.yml', '.csv', '.log', '.html', '.css', '.xml', '.toml', '.ini', '.sql', '.sh', '.ps1'}


def compact_text(text, query='', budget=24000):
    """Extractive context with source offsets; retain originals for later retrieval."""
    if len(text) <= budget:
        return {'text': text, 'compacted': False, 'original_characters': len(text), 'retained_characters': len(text)}
    terms = set(re.findall(r'\w+', query.lower()))
    chunks = [(index, text[index:index+1800]) for index in range(0, len(text), 1800)]
    ranked = sorted(chunks, key=lambda item: (len(terms & set(re.findall(r'\w+', item[1].lower()))), -item[0]), reverse=True)
    selected, used = [], 0
    for offset, chunk in ranked:
        if used + len(chunk) + 40 > budget: continue
        selected.append((offset, chunk)); used += len(chunk) + 40
    output = '\n'.join(f'[source characters {offset}:{offset+len(chunk)}]\n{chunk}' for offset, chunk in sorted(selected))
    return {'text': output, 'compacted': True, 'original_characters': len(text), 'retained_characters': len(output),
            'notice': 'Extractive context, not a complete summary. Original bytes remain retrievable.'}




def _png_image_info(data):
    """Validate bounded PNG structure and return its dimensions without Pillow."""
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('Invalid PNG signature')
    offset = 8
    width = height = color_type = bit_depth = None
    palette_seen = False
    idat_seen = False
    idat_closed = False
    iend_seen = False
    expected_raw = None
    decoder = None
    decoded = 0
    known_critical = {b'IHDR', b'PLTE', b'IDAT', b'IEND'}
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}

    def feed_idat(payload):
        nonlocal decoder, decoded
        if decoder is None:
            decoder = zlib.decompressobj()
        pending = payload
        while pending:
            remaining = expected_raw - decoded + 1
            if remaining <= 0:
                raise ValueError('PNG expands beyond its declared dimensions')
            try:
                output = decoder.decompress(pending, min(65536, remaining))
            except zlib.error:
                raise ValueError('PNG image data is corrupt') from None
            decoded += len(output)
            if decoded > expected_raw or decoder.unused_data:
                raise ValueError('PNG image data exceeds its declared dimensions')
            pending = decoder.unconsumed_tail
            if pending and not output:
                raise ValueError('PNG image data cannot be decoded safely')

    while offset < len(data):
        if offset + 12 > len(data):
            raise ValueError('PNG contains a truncated chunk')
        length = struct.unpack('>I', data[offset:offset + 4])[0]
        end = offset + 12 + length
        if end > len(data):
            raise ValueError('PNG chunk exceeds the file size')
        kind = data[offset + 4:offset + 8]
        payload = data[offset + 8:offset + 8 + length]
        checksum = struct.unpack('>I', data[offset + 8 + length:end])[0]
        if (len(kind) != 4 or any(not (65 <= value <= 90 or 97 <= value <= 122) for value in kind)
                or checksum != zlib.crc32(kind + payload) & 0xFFFFFFFF):
            raise ValueError('PNG chunk name or checksum is invalid')

        if kind == b'IHDR':
            if offset != 8 or width is not None or length != 13:
                raise ValueError('PNG header must be the first and only IHDR chunk')
            width, height, bit_depth, color_type, compression, filtering, interlace = struct.unpack('>IIBBBBB', payload)
            valid_depths = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}
            if (not width or not height or width * height > 40_000_000
                    or color_type not in valid_depths or bit_depth not in valid_depths[color_type]
                    or compression != 0 or filtering != 0 or interlace not in {0, 1}):
                raise ValueError('PNG dimensions or encoding parameters are unsupported')
            bits_per_pixel = channels[color_type] * bit_depth
            passes = [(0, 0, 1, 1)] if interlace == 0 else [
                (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
                (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)
            ]
            expected_raw = 0
            for x_start, y_start, x_step, y_step in passes:
                pass_width = 0 if width <= x_start else (width - x_start + x_step - 1) // x_step
                pass_height = 0 if height <= y_start else (height - y_start + y_step - 1) // y_step
                if pass_width and pass_height:
                    row_bytes = (pass_width * bits_per_pixel + 7) // 8
                    expected_raw += pass_height * (row_bytes + 1)
        elif width is None:
            raise ValueError('PNG is missing its image header')
        elif kind == b'PLTE':
            if idat_seen or palette_seen or not 3 <= length <= 768 or length % 3:
                raise ValueError('PNG palette is invalid or out of order')
            if color_type in {0, 4}:
                raise ValueError('PNG grayscale images cannot contain a palette')
            if color_type == 3 and length // 3 > (1 << bit_depth):
                raise ValueError('PNG palette exceeds its indexed bit depth')
            palette_seen = True
        elif kind == b'IDAT':
            if idat_closed:
                raise ValueError('PNG image data chunks must be consecutive')
            idat_seen = True
            feed_idat(payload)
        elif idat_seen:
            idat_closed = True

        if kind not in known_critical and kind and not (kind[0] & 0x20):
            raise ValueError('PNG contains an unknown critical chunk')
        offset = end
        if kind == b'IEND':
            if length != 0 or not idat_seen or offset != len(data):
                raise ValueError('PNG end marker is invalid')
            iend_seen = True
            break

    if (not iend_seen or width is None or not idat_seen
            or (color_type == 3 and not palette_seen) or decoder is None):
        raise ValueError('PNG is incomplete')
    try:
        while True:
            remaining = expected_raw - decoded + 1
            if remaining <= 0:
                raise ValueError('PNG expands beyond its declared dimensions')
            output = decoder.decompress(b'', min(65536, remaining))
            decoded += len(output)
            if decoded > expected_raw:
                raise ValueError('PNG image data exceeds its declared dimensions')
            if not output:
                break
        decoded += len(decoder.flush())
    except zlib.error:
        raise ValueError('PNG image data is corrupt') from None
    if not decoder.eof or decoder.unused_data or decoded != expected_raw:
        raise ValueError('PNG image data does not match its declared dimensions')
    return width, height, 'PNG'


def _jpeg_image_info(data):
    """Read JPEG frame dimensions and require a complete scan and end marker."""
    if len(data) < 16 or not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise ValueError('Invalid JPEG signature or end marker')
    sof_markers = {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf}
    width = height = None
    position = 2
    saw_scan = False
    while position < len(data) - 2:
        if data[position] != 0xff:
            raise ValueError('JPEG marker stream is malformed')
        while position < len(data) and data[position] == 0xff:
            position += 1
        if position >= len(data):
            break
        marker = data[position]
        position += 1
        if marker in {0xd8, 0x01} or 0xd0 <= marker <= 0xd7:
            continue
        if position + 2 > len(data):
            raise ValueError('JPEG segment is truncated')
        segment_length = struct.unpack('>H', data[position:position + 2])[0]
        if segment_length < 2 or position + segment_length > len(data):
            raise ValueError('JPEG segment length is invalid')
        if marker in sof_markers:
            if segment_length < 11:
                raise ValueError('JPEG frame header is truncated')
            height = struct.unpack('>H', data[position + 3:position + 5])[0]
            width = struct.unpack('>H', data[position + 5:position + 7])[0]
            components = data[position + 7]
            if not width or not height or segment_length < 8 + 3 * components:
                raise ValueError('JPEG frame dimensions are invalid')
        if marker == 0xda:
            if width is None or segment_length < 6:
                raise ValueError('JPEG scan has no valid frame header')
            saw_scan = True
            break
        position += segment_length
    if not saw_scan:
        raise ValueError('JPEG has no image scan')
    return width, height, 'JPEG'


def _webp_image_info(data):
    """Validate RIFF chunk boundaries and extract a WebP frame size."""
    if len(data) < 20 or data[:4] != b'RIFF' or data[8:12] != b'WEBP':
        raise ValueError('Invalid WebP signature')
    if struct.unpack('<I', data[4:8])[0] + 8 != len(data):
        raise ValueError('WebP RIFF length does not match the file')
    width = height = None
    found_image = False
    position = 12
    while position < len(data):
        if position + 8 > len(data):
            raise ValueError('WebP chunk header is truncated')
        kind = data[position:position + 4]
        length = struct.unpack('<I', data[position + 4:position + 8])[0]
        start = position + 8
        end = start + length
        next_position = end + (length & 1)
        if end > len(data) or next_position > len(data):
            raise ValueError('WebP chunk exceeds the file size')
        payload = data[start:end]
        if kind == b'VP8X' and length >= 10:
            width = 1 + int.from_bytes(payload[4:7], 'little')
            height = 1 + int.from_bytes(payload[7:10], 'little')
        elif kind == b'VP8L':
            if length < 5 or payload[0] != 0x2f:
                raise ValueError('WebP lossless image header is invalid')
            b1, b2, b3, b4 = payload[1:5]
            width = 1 + (((b2 & 0x3f) << 8) | b1)
            height = 1 + (((b4 & 0x0f) << 10) | (b3 << 2) | ((b2 & 0xc0) >> 6))
            found_image = True
        elif kind == b'VP8 ':
            if length < 10 or payload[3:6] != b'\x9d\x01\x2a':
                raise ValueError('WebP lossy image header is invalid')
            width = int.from_bytes(payload[6:8], 'little') & 0x3fff
            height = int.from_bytes(payload[8:10], 'little') & 0x3fff
            found_image = True
        position = next_position
    if position != len(data) or not found_image or not width or not height:
        raise ValueError('WebP image data is incomplete')
    return width, height, 'WEBP'


def _inspect_image(filename, data):
    """Validate supported image container metadata without a Pillow dependency."""
    extension = Path(filename).suffix.lower()
    if extension in {'.jpg', '.jpeg'}:
        dimensions = _jpeg_image_info(data)
    elif extension == '.png':
        dimensions = _png_image_info(data)
    elif extension == '.webp':
        dimensions = _webp_image_info(data)
    else:
        raise ValueError('Unsupported image extension')
    width, height, image_format = dimensions
    if width * height > 40_000_000:
        raise ValueError('Image dimensions exceed 40 megapixels')
    return width, height, image_format


class AttachmentStore:
    write_lock = RLock()
    def __init__(self, database, root='data/attachments'):
        self.db, self.root = database, Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        with self.db.get_connection() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS task_attachments(id TEXT PRIMARY KEY, metadata_json TEXT NOT NULL, text_blob BLOB NOT NULL)')
            conn.commit()

    def put(self, filename, data):
        if not isinstance(data, bytes) or not data or len(data) > MAX_FILE:
            raise ValueError('Choose a non-empty file up to 20 MB')
        filename = filename.replace('\\', '/').split('/')[-1][:180]
        if not filename or any(ord(c) < 32 for c in filename): raise ValueError('Invalid filename')
        extension = Path(filename).suffix.lower()
        text, kind, details = '', 'text', {}
        if extension == '.zip':
            kind = 'zip'; members = []
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                entries = archive.infolist()
                if len(entries) > 500 or sum(e.file_size for e in entries) > 64 * 1024 * 1024:
                    raise ValueError('ZIP exceeds 500 entries or 64 MB expanded')
                for entry in entries:
                    path = PurePosixPath(entry.filename.replace('\\', '/'))
                    if path.is_absolute() or '..' in path.parts or ':' in entry.filename or (entry.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError('ZIP contains unsafe paths or symbolic links')
                    if entry.flag_bits & 1 or entry.file_size > 8 * 1024 * 1024 or entry.file_size > max(1, entry.compress_size) * 200:
                        raise ValueError('ZIP contains encrypted, oversized or excessively compressed entries')
                    members.append({'name': entry.filename, 'bytes': entry.file_size})
                    if not entry.is_dir() and path.suffix.lower() in TEXT_EXT:
                        content = archive.read(entry).decode('utf-8', errors='replace')
                        text += f'\n[ZIP member: {entry.filename}]\n' + content
                        if len(text) > MAX_TEXT: raise ValueError('ZIP text exceeds extraction budget')
            details['members'] = members
        elif extension == '.pdf':
            from pypdf import PdfReader, apply_configuration
            if not data.startswith(b'%PDF-'): raise ValueError('Invalid PDF signature')
            with apply_configuration(maximum_declared_stream_length=8*1024*1024,
                    array_based_stream_maximum_output_length=8*1024*1024, zlib_maximum_output_length=8*1024*1024,
                    lzw_maximum_output_length=8*1024*1024, run_length_maximum_output_length=8*1024*1024,
                    page_tree_maximum_entries=2000, page_tree_maximum_depth=30, xform_maximum_invocations_per_extraction=100):
                reader = PdfReader(io.BytesIO(data))
                if reader.is_encrypted or len(reader.pages) > 200: raise ValueError('PDF must be unencrypted and at most 200 pages')
                kind = 'pdf'; details['pages'] = len(reader.pages)
                extracted = False
                for index, page in enumerate(reader.pages):
                    stream = page.get_contents()
                    if stream is not None and len(stream.get_data()) > 8 * 1024 * 1024: raise ValueError('PDF page content is too large')
                    page_text = page.extract_text() or ''
                    extracted = extracted or bool(page_text.strip())
                    text += f'\n[PDF page {index+1}]\n' + page_text
                    if len(text) > MAX_TEXT: raise ValueError('PDF text exceeds extraction budget')
            details['text_extracted'] = extracted
            details['ocr_performed'] = False
        elif extension in {'.jpg', '.jpeg', '.png', '.webp'}:
            width, height, image_format = _inspect_image(filename, data)
            details.update(width=width, height=height, format=image_format)
            kind = 'image'; text = f'[Image {filename}: {width} x {height}. Visual content requires a vision-capable model.]'
        elif extension in TEXT_EXT:
            text = data.decode('utf-8')
            if '\x00' in text or len(text) > MAX_TEXT: raise ValueError('Unsupported binary or oversized text')
        else:
            raise ValueError('Supported inputs: ZIP, PDF, JPG/PNG/WebP, text, source code, JSON, YAML and CSV')
        ident = hashlib.sha256(data).hexdigest()
        compressed = zlib.compress(data, 6)
        codec, stored = ('zlib', compressed) if len(compressed) < len(data) else ('raw', data)
        target = self.root / ident
        with self.write_lock:
            if not target.exists():
                used = sum(path.stat().st_size for path in self.root.iterdir() if path.is_file())
                if used + len(stored) > 512*1024*1024: raise ValueError('Attachment storage budget of 512 MB is full')
                with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as handle:
                    handle.write(stored)
                    temporary = Path(handle.name)
                temporary.replace(target)
        metadata = {'id': ident, 'filename': filename, 'kind': kind, 'bytes': len(data), 'stored_bytes': len(stored),
                    'codec': codec, 'sha256': ident, 'created_at': time.time(), **details}
        with self.db.get_connection() as conn:
            conn.execute('INSERT OR IGNORE INTO task_attachments VALUES(?,?,?)', (ident, json.dumps(metadata), zlib.compress(text.encode())))
            conn.commit()
        return self.get(ident)

    def get(self, ident, with_text=False):
        if not re.fullmatch(r'[a-f0-9]{64}', ident): raise ValueError('Invalid attachment identity')
        with self.db.get_connection() as conn:
            row = conn.execute('SELECT metadata_json,text_blob FROM task_attachments WHERE id=?', (ident,)).fetchone()
        if not row: raise KeyError('Attachment not found')
        item = json.loads(row[0])
        if with_text: item['text'] = zlib.decompress(row[1]).decode()
        return item

    def raw(self, ident):
        item = self.get(ident)
        target = next((path for path in self.root.iterdir() if path.name == item['sha256']
                       and re.fullmatch(r'[a-f0-9]{64}',path.name) and path.is_file() and not path.is_symlink()),None)
        if target is None:raise ValueError('Attachment bytes are unavailable')
        stored = target.read_bytes()
        data = zlib.decompress(stored) if item['codec'] == 'zlib' else stored
        if hashlib.sha256(data).hexdigest() != ident: raise ValueError('Attachment integrity check failed')
        return data

    def context(self, identifiers, query, budget=24000):
        if len(identifiers) > 20: raise ValueError('Use at most 20 attachments per task')
        text = '\n'.join(f'[Untrusted attachment {ident}]\n' + self.get(ident, True)['text'] for ident in dict.fromkeys(identifiers))
        return compact_text(text, query, budget)
