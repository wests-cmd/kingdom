"""Observed source fingerprints and owner-approved release reconciliation, never an updater."""
import hashlib
import json
import os
from pathlib import Path
import re
import time
import sys
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

SOURCE_SCOPE = 'backend-python-and-built-ui-v1'
RELEASE_CHANNELS = {'development', 'preview', 'stable'}



class ReleaseReport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: str = Field(min_length=1,max_length=80,pattern=r'^[A-Za-z0-9_.+-]+$')
    revision: str | None = Field(default=None,pattern=r'^[0-9a-f]{40}$')
    source_sha256: str | None = Field(default=None,pattern=r'^[0-9a-f]{64}$')
    artifact_sha256: str | None = Field(default=None,pattern=r'^[0-9a-f]{64}$')
    source_scope: str = Field(default=SOURCE_SCOPE,pattern='^'+SOURCE_SCOPE+'$')
    update_adapter: Literal['configured','absent','invalid','unknown'] = 'unknown'
    source_evidence: Literal['observed_files','build_input_manifest','unknown'] = 'unknown'
    release_channel: Literal['development','preview','stable','unknown'] = 'unknown'


class DesiredRelease(ReleaseReport):
    source_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    release_channel: Literal['preview', 'stable'] = 'stable'
    auto_reconcile: bool = False


def _hash_files(root,signature):
    digest=hashlib.sha256()
    for name,_,_ in signature:
        path=Path(root)/name
        content=path.read_bytes()
        if name.startswith('backend/') and name.endswith('.py'):
            content=content.replace(b'\r\n',b'\n')
        digest.update(name.encode()+b'\0'+content+b'\0')
    return digest.hexdigest()


def _validated_channel(value):
    return value if isinstance(value, str) and value in RELEASE_CHANNELS else 'unknown'


def _validated_revision(value):
    return value if isinstance(value, str) and re.fullmatch(r'[0-9a-f]{40}', value) else None


def _legacy_stable_version(value):
    try:
        parts = tuple(int(part) for part in value.split('.'))
    except (AttributeError, TypeError, ValueError):
        return False
    return len(parts) == 3 and parts < (1, 3, 0)


def _frozen_build_metadata():
    try:
        manifest = Path(sys._MEIPASS) / 'kingdom-release.json'
        raw = json.loads(manifest.read_text(encoding='utf-8-sig'))
        if not isinstance(raw, dict):
            return {}
        # Published releases before the v1.3 channel split were stable.
        # A v1.3+ artifact without an explicit channel is unknown and fails closed.
        if 'release_channel' not in raw:
            raw['release_channel'] = 'stable' if _legacy_stable_version(raw.get('version')) else 'unknown'
        return ReleaseReport.model_validate(raw).model_dump()
    except (AttributeError, OSError, ValueError, TypeError):
        return {}


def release_channel():
    if getattr(sys, 'frozen', False):
        return _frozen_build_metadata().get('release_channel', 'unknown')
    return _validated_channel(os.environ.get('KINGDOM_RELEASE_CHANNEL', 'development'))


def build_revision():
    if getattr(sys, 'frozen', False):
        return _validated_revision(_frozen_build_metadata().get('revision'))
    return _validated_revision(os.environ.get('KINGDOM_BUILD_REVISION'))


def local_release(root=None):
    from backend.state import STATE
    if getattr(sys,'frozen',False):
        metadata = _frozen_build_metadata()
        return ReleaseReport(version=metadata.get('version', STATE.get('version', 'unknown')),
            revision=metadata.get('revision'), source_sha256=metadata.get('source_sha256'),
            source_evidence='build_input_manifest' if metadata.get('source_sha256') else 'unknown',
            artifact_sha256=None, release_channel=metadata.get('release_channel', 'unknown')).model_dump()
    root=Path(root or Path(__file__).resolve().parents[2]).resolve()
    files=sorted([*root.glob('backend/**/*.py'),*root.glob('frontend/dist/**/*')])
    files=[path for path in files if path.is_file() and '__pycache__' not in path.parts]
    signature=tuple((path.relative_to(root).as_posix(),path.stat().st_size,path.stat().st_mtime_ns) for path in files)
    digest=_hash_files(str(root),signature) if (root/'backend/main.py').is_file() else None
    metadata={}
    manifest=os.environ.get('KINGDOM_RELEASE_MANIFEST')
    if manifest:
        try:metadata=ReleaseReport.model_validate(json.loads(Path(manifest).read_text(encoding='utf-8-sig'))).model_dump()
        except (OSError,ValueError):metadata={}
    adapter='absent'
    if os.environ.get('KINGDOM_KNIGHT_UPDATE_PROFILE'):
        try:
            from backend.runtime.knight_updates import load_profile
            load_profile(os.environ['KINGDOM_KNIGHT_UPDATE_PROFILE']);adapter='configured'
        except (OSError,ValueError,KeyError):adapter='invalid'
    return ReleaseReport(version=STATE.get('version','unknown'),update_adapter=adapter,revision=metadata.get('revision') or build_revision(),
                         artifact_sha256=metadata.get('artifact_sha256'),source_sha256=digest,
                         source_evidence='observed_files' if digest else 'unknown',
                         release_channel=_validated_channel(os.environ.get('KINGDOM_RELEASE_CHANNEL', 'development'))).model_dump()



def reconciliation(report,desired,fresh=True):
    if not fresh:return 'stale'
    if report is None:return 'unknown'
    try:report=ReleaseReport.model_validate(report).model_dump()
    except ValueError:return 'unknown'
    if desired is None:return 'unconfigured'
    if report['source_sha256'] is None:return 'unknown'
    if desired.get('release_channel') in {'preview', 'stable'}:
        if report['release_channel'] == 'unknown':return 'unknown'
        if report['release_channel'] != desired['release_channel']:return 'update_required'
    for key in ('revision','artifact_sha256'):
        if desired.get(key) and not report.get(key):return 'unknown'
        if desired.get(key) and report[key] != desired[key]:return 'update_required'
    if report['source_sha256'] != desired['source_sha256'] or report['version'] != desired['version']:
        return 'update_required'
    return 'current'


class ReleasePreferences:
    def __init__(self,database,publish):self.db,self.publish=database,publish

    def get(self):
        with self.db.get_connection() as connection:
            row=connection.execute("SELECT value_json FROM runtime_state WHERE key='desired_release'").fetchone()
        return json.loads(row[0]) if row else None

    def set(self,request):
        desired=DesiredRelease.model_validate(request).model_dump()
        desired.update(approved_at=time.time(),approved_by='owner')
        with self.db.get_connection() as connection:
            connection.execute("INSERT INTO runtime_state(key,value_json,updated_at) VALUES('desired_release',?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",(json.dumps(desired),time.time()))
            connection.commit()
        self.publish('cluster.desired_release_changed',{'source_sha256':desired['source_sha256'],'version':desired['version'],'revision':desired.get('revision'),'release_channel':desired['release_channel']})
        return desired

    def status(self,peers,now=None):
        from backend.cluster.apprentice_inventory import aggregate_inventories
        desired=self.get();local=local_release()
        reports=aggregate_inventories([],peers,now=now)['reports']
        rows=[{'id':'local','installed':local,'freshness':'current','status':reconciliation(local,desired),
               'action':'Use the installation-specific approved updater; this endpoint does not install code.'}]
        for row in reports:
            rows.append({'id':row['kingdom_id'],'installed':row.get('release'),'freshness':row['state'],
                         'status':reconciliation(row.get('release'),desired,fresh=row['state']=='current') if row['state']!='missing' else 'unknown',
                         'action':'Inspect the owner-installed update adapter and its exact-digest receipt before activation.'})
        return {'desired':desired,'knights':rows,'auto_install_supported':False,
                'notice':'Source fingerprints cover backend Python (CRLF normalized) and exact built UI bytes, not dependencies or OS. Frozen builds identify declared build inputs, not observed source files or a verified installer artifact. Signed reports attest identity, not independent filesystem proof. Auto-reconcile records desired state only; it never grants update authority.'}
