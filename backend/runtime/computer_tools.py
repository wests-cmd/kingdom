"""Real workspace and host-process tools. Capability and approval gates stay external."""
import atexit
import hashlib
import json
import os
import struct
import threading
import zlib
from pathlib import Path
import subprocess
import tempfile
import time
import zipfile


class ProcessCancelledError(RuntimeError):
    """Raised when an owner cancellation stops an approved host process."""


class _ActiveProcessControl:
    def __init__(self, task_id):
        self.task_id = task_id
        self.cancelled = threading.Event()
        self.process = None


_ACTIVE_PROCESS_LOCK = threading.RLock()
_ACTIVE_PROCESSES = {}


def _register_active_process(task_id):
    if not isinstance(task_id, str) or not task_id:
        return None
    control = _ActiveProcessControl(task_id)
    with _ACTIVE_PROCESS_LOCK:
        _ACTIVE_PROCESSES.setdefault(task_id, set()).add(control)
    return control


def _attach_active_process(control, process):
    if control is None:
        return
    with _ACTIVE_PROCESS_LOCK:
        control.process = process
        cancelled = control.cancelled.is_set()
    # Cancellation may arrive while Popen is creating the child. The event is
    # checked both here and by the polling loop, so that race cannot orphan it.
    if cancelled:
        _terminate_process_tree(process)


def _unregister_active_process(control):
    if control is None:
        return False
    with _ACTIVE_PROCESS_LOCK:
        cancelled = control.cancelled.is_set()
        controls = _ACTIVE_PROCESSES.get(control.task_id)
        if controls is not None:
            controls.discard(control)
            if not controls:
                _ACTIVE_PROCESSES.pop(control.task_id, None)
    return cancelled


def _terminate_process_tree(process, grace_seconds=0.5):
    """Terminate the process tree, not just the immediate Popen child."""
    if process is None:
        return
    if os.name == 'nt':
        try:
            subprocess.run(
                ['taskkill', '/PID', str(process.pid), '/T', '/F'],
                capture_output=True, timeout=10,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            if process.poll() is None:
                process.kill()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        return

    import signal

    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        if process.poll() is None:
            process.terminate()

    deadline = time.monotonic() + max(0.0, grace_seconds)
    while time.monotonic() < deadline:
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            break
        except PermissionError:
            break
        time.sleep(0.025)

    # Send SIGKILL even if the direct child has exited: grandchildren may
    # still be alive in the process group after their parent exits.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        if process.poll() is None:
            process.kill()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def cancel_process(task_id):
    """Cancel every host process registered to one durable Kingdom task."""
    with _ACTIVE_PROCESS_LOCK:
        controls = list(_ACTIVE_PROCESSES.get(task_id, ()))
        for control in controls:
            control.cancelled.set()
        processes = [control.process for control in controls if control.process is not None]
    for process in processes:
        _terminate_process_tree(process)
    return bool(controls)


def cancel_all_processes():
    """Cancel all active host processes; used by owner stop and shutdown."""
    with _ACTIVE_PROCESS_LOCK:
        controls = [control for group in _ACTIVE_PROCESSES.values() for control in group]
        for control in controls:
            control.cancelled.set()
        processes = [control.process for control in controls if control.process is not None]
    for process in processes:
        _terminate_process_tree(process)
    return len(controls)


TOOL_CAPABILITIES = {'workspace.read@1.0.0': 'filesystem.read', 'workspace.write@1.0.0': 'filesystem.write',
                     'workspace.list@1.0.0': 'filesystem.read', 'process.run@1.0.0': 'process.execute',
                     'workspace.package@1.0.0': 'filesystem.write',
                     'computer.screenshot@1.0.0': 'computer.observe'}
TOOL_CAPABILITIES['computer.input@1.0.0'] = 'computer.control'


def workspace_path(name='.', *, create_root=True):
    if not isinstance(name, str) or len(name) > 4096 or '\x00' in name:
        raise ValueError('Use a bounded relative path within the Kingdom workspace')
    normalized = name.replace('\\', '/')
    if normalized in {'', '.'}:
        parts = []
    else:
        parts = normalized.split('/')
        if any(not part or part in {'.', '..'} for part in parts):
            raise ValueError('Use normalized relative path segments')
        if any(any(ord(char) < 32 or char in '<>:"|?*' for char in part)
               or part.endswith((' ', '.')) for part in parts):
            raise ValueError('Workspace path contains an unsupported segment')
    configured_root = os.environ.get('KINGDOM_WORKSPACE', 'data/workspace')
    if not configured_root or '\x00' in configured_root:
        raise ValueError('Kingdom workspace root is invalid')
    root = Path(configured_root).expanduser().resolve()
    if create_root:
        root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    relative = Path(*parts) if parts else Path('.')
    target = (root / relative).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise ValueError('Workspace path escapes its root') from None
    return target


def read_file(params):
    target = workspace_path(params['path'])
    if target.stat().st_size > 2_000_000: raise ValueError('File is too large for a text tool')
    data = target.read_bytes()
    return {'path': params['path'], 'text': data.decode('utf-8'), 'sha256': hashlib.sha256(data).hexdigest()}


def write_file(params):
    content = params['content']
    if not isinstance(content, str) or len(content.encode()) > 2_000_000: raise ValueError('File exceeds 2 MB')
    target = workspace_path(params['path']); target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        handle.write(content.encode()); temporary = Path(handle.name)
    temporary.replace(target)
    return {'path': params['path'], 'bytes': target.stat().st_size, 'sha256': hashlib.sha256(target.read_bytes()).hexdigest()}


def list_files(params):
    target = workspace_path(params.get('path', '.'))
    return {'path': params.get('path', '.'), 'entries': [{'name': entry.name, 'directory': entry.is_dir()}
            for entry in sorted(target.iterdir())[:1000] if not entry.is_symlink()]}


def run_process(params, *, max_timeout=120, environment=None, progress=None, create_cwd=False):
    argv = params.get('argv')
    if not isinstance(argv, list) or not 1 <= len(argv) <= 40 or not all(isinstance(x, str) and 0 < len(x) <= 4000 and '\x00' not in x for x in argv):
        raise ValueError('Supply an argument list, never a shell command string')
    timeout = params.get('timeout_seconds', 60)
    if type(timeout) is not int or not 1 <= timeout <= max_timeout: raise ValueError(f'Process timeout must be 1–{max_timeout} seconds')
    cwd = workspace_path(params.get('cwd', '.'), create_root=not create_cwd)
    if create_cwd:
        # Only the admitted harness executor requests directory creation. The
        # submitted task is a side-effect-free description, not an approval.
        cwd.mkdir(parents=True, exist_ok=True)
        if workspace_path(params.get('cwd', '.'), create_root=False) != cwd:
            raise ValueError('Harness working directory changed during preparation')
    env = {key: os.environ[key] for key in ('PATH', 'SystemRoot', 'WINDIR', 'TEMP', 'TMP', 'LANG') if key in os.environ}
    env['PYTHONIOENCODING'] = 'utf-8'
    if environment: env.update(environment)
    # _receipt_id is injected by trusted runtime wiring, never task input.
    task_id = params.get('_receipt_id')
    control = _register_active_process(task_id)
    process = None
    try:
        if control and control.cancelled.is_set():
            raise ProcessCancelledError('Approved process was cancelled by owner')
        with tempfile.TemporaryFile() as output:
            process = subprocess.Popen(
                argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT, shell=False,
                start_new_session=os.name != 'nt',
                creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
                    if os.name == 'nt' else 0,
            )
            _attach_active_process(control, process)
            try:
                if control and control.cancelled.is_set():
                    raise ProcessCancelledError('Approved process was cancelled by owner')
                started = time.monotonic()
                deadline = started + timeout
                next_report = started
                while True:
                    if control and control.cancelled.is_set():
                        raise ProcessCancelledError('Approved process was cancelled by owner')
                    code = process.poll()
                    if code is not None:
                        break
                    now = time.monotonic()
                    size = os.fstat(output.fileno()).st_size
                    if progress and now >= next_report:
                        try: progress(size, now - started)
                        except Exception: pass  # Diagnostics cannot abandon a running child.
                        next_report = now + 5
                    if now >= deadline or size > 2_000_000:
                        raise subprocess.TimeoutExpired(argv, timeout)
                    time.sleep(0.05)
            except ProcessCancelledError:
                _terminate_process_tree(process)
                raise
            except subprocess.TimeoutExpired:
                _terminate_process_tree(process)
                if control and control.cancelled.is_set():
                    raise ProcessCancelledError('Approved process was cancelled by owner')
                raise TimeoutError('Approved process exceeded its time or output budget')
            if progress:
                try: progress(os.fstat(output.fileno()).st_size, time.monotonic() - started)
                except Exception: pass
            if _unregister_active_process(control):
                raise ProcessCancelledError('Approved process was cancelled by owner')
            output.seek(0)
            text = output.read(65537)
        return {'exit_code': code, 'output': text[:65536].decode('utf-8', errors='replace'),
                'output_truncated': len(text) > 65536, 'cwd': params.get('cwd', '.'),
                'scope': 'Host process with an approved command. Workspace working directory is not an OS sandbox.'}
    finally:
        _unregister_active_process(control)

def _png_chunk(kind, payload):
    return (struct.pack('>I', len(payload)) + kind + payload
            + struct.pack('>I', zlib.crc32(kind + payload) & 0xFFFFFFFF))


def _encode_png_rgb(rgb, width, height):
    if (not isinstance(width, int) or isinstance(width, bool) or not 1 <= width <= 32768
            or not isinstance(height, int) or isinstance(height, bool) or not 1 <= height <= 32768
            or width * height > 50_000_000):
        raise ValueError('Screenshot dimensions exceed the PNG encoding budget')
    rgb = bytes(rgb)
    row_bytes = width * 3
    if len(rgb) != row_bytes * height:
        raise ValueError('Screenshot RGB buffer does not match its dimensions')
    scanlines = bytearray()
    for row in range(height):
        scanlines.append(0)  # PNG filter: None
        offset = row * row_bytes
        scanlines.extend(rgb[offset:offset + row_bytes])
    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + _png_chunk(b'IHDR', header)
            + _png_chunk(b'IDAT', zlib.compress(scanlines, level=6))
            + _png_chunk(b'IEND', b''))


def screenshot(params):
    from mss import MSS
    with MSS() as capture:
        # Monitor zero is the full virtual desktop, matching ImageGrab's default
        # all-screen capture behavior on multi-monitor systems.
        image = capture.grab(capture.monitors[0])
        width, height = image.width, image.height
        png = _encode_png_rgb(image.rgb, width, height)
    target = workspace_path('captures/' + hashlib.sha256(params['_receipt_id'].encode()).hexdigest() + '.png')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(png)
    return {'path': str(target), 'sha256': hashlib.sha256(png).hexdigest(),
            'width': width, 'height': height, 'scope': 'Local desktop capture; not uploaded to a model'}


def package_workspace(params):
    source = workspace_path(params['path'])
    if not source.is_dir(): raise ValueError('Package a workspace project directory')
    target = workspace_path('packages/' + hashlib.sha256(params['_receipt_id'].encode()).hexdigest() + '.zip')
    target.parent.mkdir(parents=True, exist_ok=True)
    files, total = [], 0
    for entry in source.rglob('*'):
        if entry.is_symlink(): raise ValueError('Package cannot contain symbolic links')
        if not entry.is_file() or target.parent == entry.parent: continue
        resolved = workspace_path(str(entry.relative_to(workspace_path())))
        total += resolved.stat().st_size
        files.append(resolved)
        if len(files) > 1000 or total > 20 * 1024 * 1024: raise ValueError('Package exceeds 1000 files or 20 MB')
    if not files: raise ValueError('Project directory is empty')
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle: temporary = Path(handle.name)
    try:
        with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as archive:
            for entry in sorted(files): archive.write(entry, str(entry.relative_to(source)))
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return {'path': str(target.relative_to(workspace_path())), 'files': len(files), 'bytes': target.stat().st_size,
            'sha256': hashlib.sha256(target.read_bytes()).hexdigest()}


COMPUTER_HANDLERS = {'workspace.read@1.0.0': read_file, 'workspace.write@1.0.0': write_file,
                     'workspace.package@1.0.0': package_workspace,
                     'workspace.list@1.0.0': list_files, 'process.run@1.0.0': run_process,
                     'computer.screenshot@1.0.0': screenshot}
from backend.runtime.desktop_control import desktop_input
from backend.runtime.desktop_observation import desktop_observe
from backend.runtime.harnesses import run_harness
TOOL_CAPABILITIES['harness.run@1.0.0'] = 'process.execute'
COMPUTER_HANDLERS['harness.run@1.0.0'] = run_harness
COMPUTER_HANDLERS['computer.input@1.0.0'] = desktop_input
TOOL_CAPABILITIES['computer.observe@1.0.0'] = 'computer.observe'
COMPUTER_HANDLERS['computer.observe@1.0.0'] = desktop_observe


def receipt(task, output):
    directory = Path('data/computer-receipts'); directory.mkdir(parents=True, exist_ok=True)
    path = directory / (hashlib.sha256(task['id'].encode()).hexdigest() + '.json')
    body = json.dumps({'task_id': task['id'], 'tool': task['metadata']['tool'], 'output': output}, sort_keys=True).encode()
    path.write_bytes(body)
    return {'artifact': str(path), 'sha256': hashlib.sha256(body).hexdigest()}


def verify_receipt(task, result):
    path = Path('data/computer-receipts') / (hashlib.sha256(task['id'].encode()).hexdigest() + '.json')
    body = path.read_bytes(); record = json.loads(body)
    if result.get('artifact') != str(path) or hashlib.sha256(body).hexdigest() != result.get('sha256') or record != {'task_id': task['id'], 'tool': task['metadata']['tool'], 'output': result['output']}:
        raise ValueError('Local execution receipt mismatch')
    tool = task['metadata']['tool']
    if tool in {'workspace.write@1.0.0', 'workspace.package@1.0.0'}:
        target = workspace_path(record['output']['path'])
        if hashlib.sha256(target.read_bytes()).hexdigest() != record['output']['sha256']: raise ValueError('Written file changed after execution')
    if tool == 'computer.screenshot@1.0.0':
        if hashlib.sha256(Path(record['output']['path']).read_bytes()).hexdigest() != record['output']['sha256']: raise ValueError('Capture evidence changed')
    return {'state': 'VERIFIED', 'method': 'local_execution_receipt_and_file_evidence',
            'scope': 'Tool execution verified; application correctness requires its own tests'}

atexit.register(cancel_all_processes)
