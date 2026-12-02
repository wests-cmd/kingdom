#!/usr/bin/env python3
"""Private GitHub issue mailbox -> enrolled Kingdom tasks. Linux, stdlib only.
Never execute GitHub-supplied commands, change approvals or return arbitrary logs.
"""
import argparse
from contextlib import contextmanager
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import ssl
import sqlite3
import stat
import subprocess
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

PREFIX = '[KINGDOM-JOB/v1]'
MAX_BODY = 8192
MAX_RESPONSE = 4 * 1024 * 1024
ID = re.compile(r'[A-Za-z0-9_-]{1,100}')
REV = re.compile(r'[0-9a-f]{40}')
REPO = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+')
NONCE = re.compile(r'[0-9a-f]{32}')
OPS = {'probe', 'dispatch', 'status', 'refresh'}


def require_posix_runtime():
    """Fail closed before touching POSIX-only credential and lock primitives."""
    if (os.name != 'posix' or not hasattr(os, 'getuid') or not hasattr(os, 'O_NOFOLLOW')
            or not hasattr(os, 'O_NONBLOCK') or not hasattr(os, 'O_CLOEXEC')):
        raise RuntimeError('The private mailbox relay requires Linux/POSIX ownership and nonblocking no-follow file checks')


def open_private_regular(path, flags, mode=0o600):
    """Open a worker-owned regular file without following links or blocking on FIFOs."""
    require_posix_runtime()
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, mode)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise ValueError('private state and credential files must be single-link regular files owned by worker with mode 0600')
        return fd
    except Exception:
        os.close(fd)
        raise


@contextmanager
def worker_lock(path):
    """Acquire the single-worker POSIX lock without following or blocking on unsafe paths."""
    import fcntl
    fd = open_private_regular(path, os.O_RDWR | os.O_CREAT)
    with os.fdopen(fd, 'r+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield lock


def strict_object(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError('duplicate JSON field')
        result[k] = v
    return result


def parse(raw):
    return json.loads(raw, object_pairs_hook=strict_object,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid constant')))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    ensure_ascii=True).encode()).hexdigest()


def private_file(path):
    fd = open_private_regular(Path(path), os.O_RDONLY)
    with os.fdopen(fd, 'rb') as f:
        raw = f.read(131073)
        if len(raw) > 131072:
            raise ValueError('local file exceeds limit')
    return raw.decode()


def validate_policy(p):
    if not isinstance(p, dict) or set(p) != {'owner_id','queue_repo','worker_id','hostname','kingdom_port','github_token_file','kingdom_token_file','projects'}:
        raise ValueError('invalid local policy fields')
    if type(p['owner_id']) is not int or p['owner_id'] <= 0:
        raise ValueError('invalid owner identity')
    if not isinstance(p['queue_repo'],str) or not REPO.fullmatch(p['queue_repo']):
        raise ValueError('invalid private queue repository')
    if not isinstance(p['worker_id'],str) or not ID.fullmatch(p['worker_id']):
        raise ValueError('invalid worker alias')
    if not isinstance(p['hostname'], str) or not p['hostname'] or len(p['hostname']) > 253:
        raise ValueError('invalid enrolled host')
    if type(p['kingdom_port']) is not int or not 1 <= p['kingdom_port'] <= 65535:
        raise ValueError('invalid local Kingdom port')
    if not isinstance(p['projects'], dict) or not 1 <= len(p['projects']) <= 64:
        raise ValueError('enroll at least one private project locally')
    for repo, project in p['projects'].items():
        if not REPO.fullmatch(repo) or not isinstance(project, dict) or set(project) != {'revision','checkout','recipes'} or not REV.fullmatch(project['revision']):
            raise ValueError('invalid project or pinned revision')
        checkout = project['checkout']
        if checkout is not None and (not isinstance(checkout,str) or not Path(checkout).is_absolute()):
            raise ValueError('checkout must be an absolute local path or null')
        recipes = project['recipes']
        if recipes and checkout is None:
            raise ValueError('dispatch recipes require a pinned local checkout')
        if not isinstance(recipes, dict) or len(recipes) > 32:
            raise ValueError('invalid recipes')
        for name, r in recipes.items():
            if not ID.fullmatch(name) or not isinstance(r, dict):
                raise ValueError('invalid recipe')
            if r.get('kind') == 'model_lab':
                if set(r) != {'kind','job_id','request_sha256'} or not ID.fullmatch(r['job_id']) or not re.fullmatch(r'[0-9a-f]{64}', r['request_sha256']):
                    raise ValueError('pin the locally created Model Lab job and its request hash')
            elif r.get('kind') == 'harness':
                if set(r) != {'kind','task'}:
                    raise ValueError('invalid harness recipe')
                t = r['task']
                if not isinstance(t, dict) or set(t) != {'prompt','metadata'} or not isinstance(t['prompt'], str) or not 0 < len(t['prompt']) <= 1000:
                    raise ValueError('invalid fixed task')
                m = t['metadata']
                if not isinstance(m, dict) or set(m) != {'tool','max_attempts','tool_parameters'} or m['tool'] != 'harness.run@1.0.0' or type(m['max_attempts']) is not int or m['max_attempts'] != 1:
                    raise ValueError('only exact one-attempt governed harness recipes')
                a = m['tool_parameters']
                if not isinstance(a, dict) or set(a) != {'argv','cwd','timeout_seconds','environment'} or a['environment'] != {}:
                    raise ValueError('invalid fixed harness parameters')
                if not isinstance(a['argv'], list) or not 1 <= len(a['argv']) <= 40 or any(not isinstance(x,str) or not x or len(x)>4000 or '\0' in x for x in a['argv']) or not Path(a['argv'][0]).is_absolute():
                    raise ValueError('fixed absolute executable and bounded argument list required')
                cwd = a['cwd']
                if not isinstance(cwd,str) or Path(cwd).is_absolute() or '..' in Path(cwd).parts or ':' in cwd:
                    raise ValueError('workspace-relative cwd required')
                if type(a['timeout_seconds']) is not int or not 1 <= a['timeout_seconds'] <= 1800:
                    raise ValueError('invalid timeout')
            else:
                raise ValueError('unknown recipe kind')
    return p


def request(issue, policy, now):
    if 'pull_request' in issue or issue.get('state') != 'open' or not issue.get('title','').startswith(PREFIX):
        return None
    if issue.get('user',{}).get('id') != policy['owner_id']:
        return None
    # Fail closed on edited issue bodies (including pre-admission comments/labels).
    if issue.get('updated_at') != issue.get('created_at'):
        return None
    body = issue.get('body')
    if not isinstance(body,str) or len(body.encode()) > MAX_BODY:
        raise ValueError('invalid body')
    created = dt.datetime.fromisoformat(issue['created_at'].replace('Z','+00:00'))
    age = (now-created).total_seconds()
    if not 0 <= age <= 86400:
        raise ValueError('request expired or timestamp invalid')
    q = parse(body)
    if not isinstance(q,dict) or set(q) != {'v','worker','repo','revision','op','recipe','nonce'} or type(q['v']) is not int or q['v'] != 1:
        raise ValueError('invalid request schema')
    if q['worker'] != policy['worker_id']:
        return None
    if not isinstance(q['op'],str) or q['op'] not in OPS or not isinstance(q['repo'],str) or not isinstance(q['nonce'],str) or not NONCE.fullmatch(q['nonce']):
        raise ValueError('invalid request fields')
    project = policy['projects'].get(q['repo'])
    if not project or q['revision'] != project['revision']:
        raise ValueError('project or revision not enrolled')
    if q['op'] == 'probe':
        if q['recipe'] is not None:
            raise ValueError('probe does not accept a recipe')
    elif not isinstance(q['recipe'],str) or q['recipe'] not in project['recipes']:
        raise ValueError('recipe not enrolled')
    return q


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


class NoHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req):
        raise urllib.error.URLError('HTTPS is not permitted for the local Kingdom API')


def github_tls_context():
    """Use compiled OS CA paths only; ignore ambient CA and key-log environment."""
    paths = ssl.get_default_verify_paths()
    cafile = paths.openssl_cafile if paths.openssl_cafile and os.path.isfile(paths.openssl_cafile) else None
    capath = paths.openssl_capath if paths.openssl_capath and os.path.isdir(paths.openssl_capath) else None
    if not cafile and not capath:
        raise RuntimeError('system TLS trust bundle unavailable')
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    context.keylog_filename = None
    try:
        context.load_verify_locations(cafile=cafile, capath=capath)
    except OSError:
        raise RuntimeError('system TLS trust bundle unavailable') from None
    return context


class API:
    def __init__(self, origin, token):
        if not isinstance(origin, str) or not origin or any(c.isspace() for c in origin) or '\\' in origin:
            raise ValueError('API origin not in connector contract')
        try:
            parsed = urlsplit(origin)
            port = parsed.port
        except (TypeError, ValueError):
            raise ValueError('API origin not in connector contract') from None
        if (parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path not in {'', '/'}):
            raise ValueError('API origin not in connector contract')
        handlers = [urllib.request.ProxyHandler({}), NoRedirect()]
        if parsed.scheme == 'https' and parsed.hostname == 'api.github.com' and port in {None, 443}:
            handlers.append(urllib.request.HTTPSHandler(context=github_tls_context()))
        elif parsed.scheme == 'http' and parsed.hostname == '127.0.0.1' and port is not None:
            handlers.append(NoHTTPS())
        else:
            raise ValueError('API origin not in connector contract')
        self.origin, self.token = origin.rstrip('/'), token
        self.opener = urllib.request.build_opener(*handlers)

    def call(self, method, path, data=None):
        if (not isinstance(method, str) or method not in {'GET', 'POST'}
                or not isinstance(path, str) or not path.startswith('/') or path.startswith('//')
                or any(c in path for c in '\r\n\\') or '#' in path):
            raise ValueError('invalid API path')
        body = None if data is None else json.dumps(data).encode()
        req = urllib.request.Request(self.origin+path, data=body, method=method,
            headers={'Authorization':'Bearer '+self.token,'Accept':'application/json',
                     'Content-Type':'application/json','User-Agent':'kingdom-chat-worker/1'})
        with self.opener.open(req, timeout=15) as res:
            raw = res.read(MAX_RESPONSE+1)
            if len(raw)>MAX_RESPONSE:
                raise ValueError('API response exceeds limit')
            return parse(raw)


def safe_status(value):
    # Never return arbitrary server errors, argv, prompts, paths, tokens or logs.
    s = value.get('status')
    return s if isinstance(s,str) and re.fullmatch(r'[A-Za-z_ -]{1,40}', s) else 'unknown'


def hardware(lab):
    h = lab.get('hardware',{})
    return {k:v for k,v in h.items() if k in {'ram_gb','disk_gb','vram_gb'} and type(v) in (int,float) and 0 <= v <= 1e7}


class Journal:
    def __init__(self,path):
        # Reject symlinks, FIFOs, hard links and public files before SQLite opens
        # the path. The containing state directory is separately owner-checked.
        fd = open_private_regular(path, os.O_RDWR | os.O_CREAT)
        os.close(fd)
        self.db=sqlite3.connect(path)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('CREATE TABLE IF NOT EXISTS jobs(issue INTEGER PRIMARY KEY, nonce TEXT UNIQUE, digest TEXT NOT NULL, repo TEXT NOT NULL, recipe TEXT, state TEXT NOT NULL, receipt TEXT); CREATE TABLE IF NOT EXISTS active(repo TEXT NOT NULL, recipe TEXT NOT NULL, revision TEXT NOT NULL, target TEXT NOT NULL, PRIMARY KEY(repo,recipe));')
        # An interrupted dispatch is ambiguous. Never replay it automatically.
        self.db.execute("UPDATE jobs SET state='uncertain' WHERE state='claimed'")
        self.db.commit()
    def claim(self, n, q):
        try:
            self.db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,NULL)',(n,q['nonce'],digest(q),q['repo'],q['recipe'],'claimed'))
            self.db.commit()
            return True
        except sqlite3.IntegrityError:
            self.db.rollback()
            return False
    def seen(self,n):
        return self.db.execute('SELECT state FROM jobs WHERE issue=?',(n,)).fetchone() is not None
    def target(self,q):
        r=self.db.execute('SELECT revision,target FROM active WHERE repo=? AND recipe=?',(q['repo'],q['recipe'])).fetchone()
        return r[1] if r and r[0]==q['revision'] else None
    def active_recipes(self):
        return self.db.execute('SELECT repo,recipe,revision,target FROM active').fetchall()
    def reserve_recipe(self,q):
        # Reserve BEFORE the network write. If its outcome is ambiguous, do
        # not send another task, even when a fresh issue nonce arrives.
        with self.db:
            self.db.execute('INSERT INTO active VALUES(?,?,?,?)',(q['repo'],q['recipe'],q['revision'],'!uncertain'))
    def bind(self,q,target):
        with self.db:
            self.db.execute("UPDATE active SET target=? WHERE repo=? AND recipe=? AND revision=? AND target='!uncertain'",(target,q['repo'],q['recipe'],q['revision']))
    def finish(self,n,receipt):
        with self.db:
            self.db.execute("UPDATE jobs SET state='ready',receipt=? WHERE issue=?",(json.dumps(receipt,sort_keys=True),n))
    def pending(self):
        return self.db.execute("SELECT issue,nonce,digest,repo,state,receipt FROM jobs WHERE state IN ('ready','uncertain') ORDER BY issue").fetchall()
    def published(self,n):
        with self.db:
            self.db.execute("UPDATE jobs SET state='published' WHERE issue=?",(n,))


def verify_checkout(project):
    root=Path(project['checkout']).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('enrolled checkout missing')
    env={'PATH':os.environ.get('PATH','/usr/bin:/bin'),'LANG':'C',
         'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null',
         'GIT_TERMINAL_PROMPT':'0','GIT_OPTIONAL_LOCKS':'0'}
    cmd=['git','-c','core.fsmonitor=false','-C',str(root)]
    head=subprocess.check_output(cmd+['rev-parse','HEAD'],env=env,text=True,timeout=10).strip()
    if head!=project['revision']:
        raise ValueError('local checkout revision differs from enrollment')
    status=subprocess.check_output(cmd+['status','--porcelain','--untracked-files=all'],
                                   env=env,text=True,timeout=10)
    if status:
        raise ValueError('local checkout is not clean')


def idle_for_dispatch(lab,journal):
    # The mailbox never admits a second heavy recipe while a prior dispatch
    # remains active or ambiguous. Existing Kingdom governance is still authoritative
    # for jobs submitted independently of this mailbox.
    for repo,recipe,rev,target in journal.active_recipes():
        if target=='!uncertain':
            return False
        if target.startswith('lab:'):
            s=safe_status(lab.call('GET','/model-lab/'+target[4:])).lower()
            if s not in {'awaiting_evaluation','evaluated','promoted','withdrawn','hardware_blocked'}:
                return False
        else:
            s=safe_status(lab.call('GET','/tasks/'+target)).lower()
            if s not in {'completed','succeeded','failed','cancelled','denied'}:
                return False
    # Other Model Lab jobs may have been created outside this bridge.
    labs=lab.call('GET','/model-lab').get('jobs',[])
    if not isinstance(labs,list) or any(safe_status(j).lower() in {'preparing','evaluating'} for j in labs):
        return False
    return True


def process_evidence(task, target, recipe):
    """Summarize existing Kingdom evidence; never expose stdout or arbitrary metadata.

    This checks the API's recorded verifier result, not an independent execution.
    A completed task or a zero exit code alone is not a verified test suite.
    """
    answer = {'status': safe_status(task), 'task_id': target,
              'process_evidence': 'not_terminal'}
    state = answer['status'].lower()
    if state in {'failed', 'cancelled', 'canceled', 'denied'}:
        answer['process_evidence'] = 'terminal_without_success'
        return answer
    if state == 'waiting_approval':
        answer['process_evidence'] = 'approval_required'
        return answer
    if state != 'completed':
        answer['process_evidence'] = ('not_terminal' if state in
            {'queued', 'pending', 'running', 'assigned', 'planning', 'executing'}
            else 'unknown_state')
        return answer
    answer['process_evidence'] = 'missing_or_mismatched'
    expected = recipe['task']
    metadata = task.get('metadata')
    if (task.get('id') != target or task.get('prompt') != expected['prompt']
            or not isinstance(metadata, dict)
            or any(metadata.get(key) != value for key, value in expected['metadata'].items())):
        return answer
    result = task.get('result')
    if not isinstance(result, dict):
        return answer
    items = result.get('results')
    plan = result.get('plan')
    if not isinstance(items, list) or len(items) != 1 or not isinstance(plan, dict):
        return answer
    subtasks = plan.get('subtasks')
    item = items[0]
    if (plan.get('task_id') != target or not isinstance(subtasks, list)
            or len(subtasks) != 1 or not isinstance(subtasks[0], dict)
            or not isinstance(item, dict)):
        return answer
    subtask = subtasks[0]
    knight = item.get('knight')
    if (not isinstance(knight, str) or not knight
            or subtask.get('knight') != knight or subtask.get('prompt') != expected['prompt']
            or item.get('status') != 'completed'):
        return answer
    verification = item.get('verification')
    outcome = item.get('outcome')
    if (not isinstance(verification, dict) or verification.get('state') != 'VERIFIED'
            or not isinstance(outcome, dict) or outcome.get('kind') != 'native_tool'
            or outcome.get('tool') != 'harness.run@1.0.0'):
        return answer
    sha = outcome.get('sha256')
    output = outcome.get('output')
    if (not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha)
            or not isinstance(output, dict) or type(output.get('exit_code')) is not int
            or output.get('output_truncated') is not False
            or not isinstance(output.get('output'), str)
            or len(output['output'].encode()) > 262144
            or output.get('cwd') != expected['metadata']['tool_parameters']['cwd']):
        return answer
    answer.update(process_evidence='recorded_verified_exit' if output['exit_code'] == 0
                  else 'recorded_nonzero_exit', exit_code=output['exit_code'],
                  receipt_sha256=sha,
                  stdout_sha256=hashlib.sha256(output['output'].encode()).hexdigest())
    return answer


def execute(q, policy, lab, journal):
    if q['op']=='probe':
        result=lab.call('GET','/model-lab')
        return {'status':'reachable','hardware':hardware(result),'local_host_check':True}
    project=policy['projects'][q['repo']]
    r=project['recipes'][q['recipe']]
    target=journal.target(q)
    if q['op']=='dispatch':
        if target=='!uncertain':
            return {'status':'HOLD_SUBMISSION_UNCERTAIN'}
        if target:
            if target.startswith('lab:'):
                return {'status':'already_submitted','job_id':target[4:]}
            return {'status':'already_submitted','task_id':target}
        verify_checkout(project)
        if not idle_for_dispatch(lab,journal):
            return {'status':'HOLD_WORKER_BUSY_OR_UNCERTAIN'}
    if r['kind']=='model_lab':
        path='/model-lab/'+r['job_id']
        state=lab.call('GET',path)
        if digest(state.get('request'))!=r['request_sha256']:
            raise ValueError('local Model Lab request changed')
        if q['op']=='dispatch':
            journal.reserve_recipe(q)
            state=lab.call('POST',path+'/start',{})
            journal.bind(q,'lab:'+r['job_id'])
        elif q['op']=='refresh':
            state=lab.call('POST',path+'/refresh',{})
        return {'status':safe_status(state),'job_id':r['job_id'],
                'hardware':hardware({'hardware':state.get('hardware_snapshot',{})})}
    if q['op']=='refresh':
        raise ValueError('refresh only applies to model lab')
    if target=='!uncertain':
        return {'status':'HOLD_SUBMISSION_UNCERTAIN'}
    if q['op']=='dispatch':
        journal.reserve_recipe(q)
        state=lab.call('POST','/tasks',r['task'])
        target=state.get('id') or state.get('task_id')
        if not isinstance(target,str) or not ID.fullmatch(target):
            raise RuntimeError('task submission outcome uncertain')
        journal.bind(q,target)
    elif not target:
        return {'status':'not_submitted'}
    state=lab.call('GET','/tasks/'+target)
    return process_evidence(state, target, r)


def poll(github,lab,policy,journal):
    if socket.gethostname()!=policy['hostname']:
        raise RuntimeError('local enrolled host mismatch')
    root='/repos/'+policy['queue_repo']
    meta=github.call('GET',root)
    if meta.get('private') is not True or meta.get('owner',{}).get('id')!=policy['owner_id'] or meta.get('full_name','').lower()!=policy['queue_repo'].lower():
        raise PermissionError('queue must be the enrolled owner-controlled private repository')
    issues=github.call('GET',root+'/issues?state=open&sort=created&direction=desc&per_page=100')
    if not isinstance(issues,list):
        raise ValueError('invalid queue response')
    for issue in reversed(issues):
        try:
            n=issue['number']
            if type(n) is not int or n<1 or journal.seen(n):
                continue
            q=request(issue,policy,dt.datetime.now(dt.timezone.utc))
            if q is None or not journal.claim(n,q):
                continue
        except (ValueError,TypeError,KeyError):
            continue
        try:
            result=execute(q,policy,lab,journal)
        except Exception:
            # A transport failure may have followed a side effect; no automatic replay.
            result={'status':'HOLD_REVIEW_REQUIRED'}
        journal.finish(n,dict(v=1,worker=policy['worker_id'],repo=q['repo'],revision=q['revision'],
                              nonce=q['nonce'],request_sha256=digest(q),policy_recipe_sha256=(digest(policy['projects'][q['repo']]['recipes'][q['recipe']]) if q['recipe'] is not None else None),result=result))
        break  # at most one newly admitted request per poll
    for n,nonce,dig,repo,state,receipt in journal.pending():
        if state=='uncertain':
            receipt=json.dumps(dict(v=1,worker=policy['worker_id'],repo=repo,nonce=nonce,
                                    request_sha256=dig,result={'status':'HOLD_INTERRUPTED_NO_REPLAY'}))
        marker='KINGDOM-RECEIPT/v1 '+dig
        # A duplicate comment is possible if GitHub accepted a write but lost the
        # response and the comment is outside this first page. Never repeats a job.
        comments=github.call('GET',root+'/issues/'+str(n)+'/comments?per_page=100')
        if not any(c.get('user',{}).get('id')==policy['owner_id'] and c.get('body','')==marker+'\n'+receipt for c in comments):
            github.call('POST',root+'/issues/'+str(n)+'/comments',
                        {'body':marker+'\n'+receipt})
        journal.published(n)


def main():
    require_posix_runtime()
    p=argparse.ArgumentParser()
    p.add_argument('--policy',required=True)
    p.add_argument('--state-dir',required=True)
    p.add_argument('--once',action='store_true')
    a=p.parse_args()
    os.umask(0o077)
    policy=validate_policy(parse(private_file(a.policy)))
    if socket.gethostname()!=policy['hostname']:
        raise SystemExit('HOLD: wrong host')
    root=Path(a.state_dir)
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    st=root.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:
        raise SystemExit('HOLD: state directory must be private and owned by worker')
    with worker_lock(root/'worker.lock'):
        journal=Journal(root/'jobs.sqlite')
        github=API('https://api.github.com',private_file(policy['github_token_file']).strip())
        lab=API('http://127.0.0.1:'+str(policy['kingdom_port']),private_file(policy['kingdom_token_file']).strip())
        while True:
            try:
                poll(github,lab,policy,journal)
            except Exception:
                print('HOLD: mailbox transport or receipt publication unavailable',flush=True)
                if a.once:
                    raise SystemExit(2)
            if a.once:
                break
            time.sleep(60)


if __name__=='__main__':
    main()
