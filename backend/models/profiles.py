"""Owner-configured model endpoints with encrypted, write-only credentials."""
import json
import math
import os
from pathlib import Path
import re
import time
import ssl
from urllib.parse import urlsplit, urlunsplit
from cryptography.fernet import Fernet


def validate_model_endpoint(endpoint):
    """Apply the owner-configured transport boundary before any model network I/O."""
    if not isinstance(endpoint, str) or any(ord(c) <= 32 or ord(c) == 127 or c == '\\' for c in endpoint):
        raise ValueError('Use a valid model server URL without embedded credentials')
    try:
        parts = urlsplit(endpoint)
        port = parts.port
    except ValueError:
        raise ValueError('Use a valid model server URL without embedded credentials') from None
    if (parts.scheme not in {'http', 'https'} or not parts.hostname
            or parts.username is not None or parts.password is not None
            or '?' in endpoint or '#' in endpoint or port == 0):
        raise ValueError('Use a model server URL without embedded credentials')
    if parts.scheme == 'http' and parts.hostname not in {'localhost', '127.0.0.1', '::1'}:
        raise ValueError('Remote model servers require HTTPS')
    return parts


def model_tls_context(config):
    certificate = config.get('ca_certificate', '')
    return ssl.create_default_context(cadata=certificate) if certificate else True

def normalize_model_endpoint(endpoint):
    """Validate an endpoint and remove HTTP localhost DNS from the trust boundary."""
    parts = validate_model_endpoint(endpoint)
    if parts.scheme == 'http' and parts.hostname == 'localhost':
        authority = '127.0.0.1' + (f':{parts.port}' if parts.port is not None else '')
        return urlunsplit((parts.scheme, authority, parts.path.rstrip('/'), '', ''))
    return endpoint.rstrip('/')


def validate_model_profile_transport(config):
    """Recheck URL policy and private-CA material immediately before network use."""
    if not isinstance(config, dict):
        raise ValueError('Invalid model server configuration')
    endpoint = normalize_model_endpoint(config.get('endpoint'))
    certificate = config.get('ca_certificate', '')
    if not isinstance(certificate, str) or len(certificate) > 32000:
        raise ValueError('Invalid model server CA certificate')
    if certificate:
        if urlsplit(endpoint).scheme != 'https':
            raise ValueError('A CA certificate requires an HTTPS endpoint')
        try:
            model_tls_context({**config, 'ca_certificate': certificate})
        except (ssl.SSLError, ValueError) as error:
            raise ValueError('Invalid model server CA certificate') from error
    return endpoint


class ModelProfiles:
    def __init__(self, database, root='data/secrets'):
        self.db, self.root = database, Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        key = self.root / 'vault.key'
        if not key.exists():
            try:
                fd = os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, 'wb') as handle: handle.write(Fernet.generate_key())
            except FileExistsError: pass
        self.cipher = Fernet(key.read_bytes())
        with self.db.get_connection() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS model_profiles(id TEXT PRIMARY KEY, config_json TEXT NOT NULL, secret BLOB)')
            conn.commit()

    def save(self, ident, config, api_key=None):
        if type(config.get('auto_select', True)) is not bool:
            raise ValueError('Automatic selection must be an explicit boolean')
        if config.get('tool_choice_mode', 'auto') not in {'auto', 'required_pending'}:
            raise ValueError('Choose a supported tool selection mode')
        if config.get('tool_choice_mode') == 'required_pending' and config.get('provider') != 'openai_compatible':
            raise ValueError('Required pending tools need a compatible OpenAI tool-choice endpoint')
        if config.get('hosting', 'auto') not in {'auto', 'local', 'cloud'}:
            raise ValueError('Choose local or cloud model hosting')
        if not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', ident): raise ValueError('Invalid model profile name')
        endpoint = validate_model_profile_transport(config)
        if len(config['model']) > 200 or not config['model'].strip(): raise ValueError('Supply the installed model identifier')
        if config['provider'] not in {'ollama', 'openai_compatible'}: raise ValueError('Unsupported model protocol')
        if config.get('ollama_think') is not None and type(config['ollama_think']) is not bool:
            raise ValueError('ollama_think must be an explicit boolean or unset')
        if config.get('ollama_think') is not None and config['provider'] != 'ollama':
            raise ValueError('ollama_think is only supported by native Ollama profiles')
        if config.get('variant') not in {'standard', 'fine_tuned', 'abliterated', 'custom'}: raise ValueError('Unsupported model label')
        pool = config.get('pool_group', '')
        if pool and not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', pool):
            raise ValueError('Use a short pool name such as chat')
        computer = config.get('computer_id', '')
        if computer and not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', computer):
            raise ValueError('Use a short computer name such as laptop3')
        for field, default, minimum, maximum in [('max_parallel', 1, 1, 4), ('timeout_seconds', 120, 30, 600),
                                                 ('max_output_tokens', 512, 16, 8192), ('num_ctx', 8192, 512, 131072)]:
            value = config.get(field, default)
            if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
                raise ValueError('Invalid ' + field)
        secret = self.cipher.encrypt(api_key.encode()) if api_key else None
        with self.db.get_connection() as conn:
            previous = conn.execute('SELECT config_json,secret FROM model_profiles WHERE id=?', (ident,)).fetchone()
            previous_updated_at = 0.0
            if previous:
                try:
                    stored_revision = json.loads(previous[0]).get('updated_at', 0.0)
                    if (isinstance(stored_revision, bool)
                            or not isinstance(stored_revision, (int, float))
                            or not math.isfinite(stored_revision)):
                        stored_revision = 0.0
                    previous_updated_at = float(stored_revision)
                except (TypeError, ValueError, json.JSONDecodeError):
                    previous_updated_at = 0.0
                if api_key is None:
                    secret = previous[1]
            # The revision is also the fence for credential-only changes. Wall-clock
            # resolution can collide, so every owner save advances it monotonically.
            updated_at = max(time.time(), previous_updated_at + 1e-6)
            config = {**config, 'id': ident, 'endpoint': endpoint, 'updated_at': updated_at}
            conn.execute('INSERT INTO model_profiles VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET config_json=excluded.config_json,secret=excluded.secret', (ident, json.dumps(config), secret))
            conn.commit()
        return self.get(ident)

    def get(self, ident, credential=False):
        with self.db.get_connection() as conn:
            row = conn.execute('SELECT config_json,secret FROM model_profiles WHERE id=?', (ident,)).fetchone()
        if not row: raise KeyError('Model profile not found')
        item = json.loads(row[0]); item['has_credentials'] = bool(row[1])
        if credential: item['api_key'] = self.cipher.decrypt(row[1]).decode() if row[1] else ''
        return item

    def list(self):
        with self.db.get_connection() as conn:
            identifiers = [row[0] for row in conn.execute('SELECT id FROM model_profiles ORDER BY id')]
        return [self.get(ident) for ident in identifiers]
