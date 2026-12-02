import datetime as dt
import importlib.util
import os
import json
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/chat-worker-mailbox.py'
spec = importlib.util.spec_from_file_location('mailbox', SCRIPT)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
REV = 'a' * 40
PROJECT = 'example/project'


def policy():
    return dict(owner_id=7, queue_repo='example/private-queue', worker_id='DT1', hostname='dt1', kingdom_port=8000,
                github_token_file='/private/gh', kingdom_token_file='/private/lab',
                projects={PROJECT:dict(revision=REV,checkout=str(Path(sys.executable).resolve().parent/'local-repo'),recipes={
                    'smoke':dict(kind='harness',task=dict(prompt='Reviewed test',
                        metadata=dict(tool='harness.run@1.0.0',max_attempts=1,
                            tool_parameters=dict(argv=[sys.executable,'tests.py'],
                                cwd='r3cur',timeout_seconds=60,environment={}))))})})


def query(op='probe', recipe=None, nonce='1'*32):
    return dict(v=1,worker='DT1',repo=PROJECT,revision=REV,op=op,recipe=recipe,nonce=nonce)


def issue(q=None, owner=7, number=1):
    created=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(seconds=1)).isoformat()
    return dict(number=number,title=m.PREFIX+' test',state='open',user={'id':owner},
                created_at=created,updated_at=created,body=json.dumps(q or query()))


class FakeLab:
    def __init__(self,fail=False):
        self.calls=[]
        self.fail=fail
        self.status='running'
    def call(self,method,path,data=None):
        self.calls.append((method,path))
        if path=='/model-lab':
            return dict(hardware={'ram_gb':4,'vram_gb':0,'disk_gb':25,'secret':'never'},jobs=[])
        if path=='/tasks' and method=='POST':
            if self.fail:
                raise OSError('simulated lost response')
            return {'id':'task-1'}
        if path=='/tasks/task-1':
            return dict(status=self.status,secret='not published')
        raise AssertionError(path)


class FakeGitHub:
    def __init__(self,items):
        self.items=items
        self.comments={}
    def call(self,method,path,data=None):
        if path=='/repos/example/private-queue':
            return dict(private=True,owner={'id':7},full_name='example/private-queue')
        if '/issues?' in path:
            page=int(path.split('&page=')[-1]) if '&page=' in path else 1
            ordered=sorted(self.items,key=lambda x:x['number'])
            return ordered[(page-1)*100:page*100]
        n=int(path.split('/')[-2])
        if method=='GET':
            return self.comments.get(n,[])
        self.comments.setdefault(n,[]).append(dict(user={'id':7},body=data['body']))
        return {}


class MailboxTests(unittest.TestCase):
    def test_non_posix_runtime_fails_closed_with_clear_diagnostic(self):
        with patch.object(m.os, 'name', 'nt'):
            with self.assertRaisesRegex(RuntimeError, 'requires Linux/POSIX'):
                m.require_posix_runtime()


    @unittest.skipUnless(os.name == 'posix', 'POSIX no-follow file checks')
    def test_credentials_lock_and_journal_reject_symlink_fifo_hardlink_and_public_files(self):
        import os
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            token = root / 'token'
            token.write_text('x' * 48)
            token.chmod(0o644)
            with self.assertRaises(ValueError):
                m.private_file(token)
            token.chmod(0o600)
            link = root / 'token-link'
            link.symlink_to(token)
            with self.assertRaises(OSError):
                m.private_file(link)
            fifo = root / 'token-fifo'
            os.mkfifo(fifo, 0o600)
            with self.assertRaises(ValueError):
                m.private_file(fifo)
            hard = root / 'token-hardlink'
            os.link(token, hard)
            with self.assertRaises(ValueError):
                m.private_file(token)
            hard.unlink()

            lock_fifo = root / 'worker.lock'
            os.mkfifo(lock_fifo, 0o600)
            with self.assertRaises(ValueError):
                with m.worker_lock(lock_fifo):
                    self.fail('FIFO lock must never be acquired')
            lock_fifo.unlink()

            journal_link = root / 'journal.sqlite'
            target = root / 'target.sqlite'
            target.write_bytes(b'not a database')
            journal_link.symlink_to(target)
            with self.assertRaises(OSError):
                m.Journal(journal_link)
            journal_link.unlink()
            journal = m.Journal(root / 'journal.sqlite')
            journal.db.close()
            info = (root / 'journal.sqlite').stat()
            self.assertEqual(info.st_mode & 0o077, 0)
            self.assertEqual(info.st_nlink, 1)

    def test_request_identity_revision_and_schema(self):
        p=m.validate_policy(policy())
        now=dt.datetime.now(dt.timezone.utc)
        self.assertEqual(m.request(issue(),p,now),query())
        self.assertIsNone(m.request(issue(owner=8),p,now))
        wrong=issue(); wrong['pull_request']={}
        self.assertIsNone(m.request(wrong,p,now))
        for changes in ({'repo':'other/repo'},{'revision':'b'*40},{'argv':['sh']},
                        {'op':'dispatch','recipe':'unknown'},{'op':[]},{'v':True}):
            q=query(); q.update(changes)
            with self.assertRaises(ValueError):
                m.request(issue(q),p,now)
        old=issue(); old['created_at']=(now-dt.timedelta(days=2)).isoformat(); old['updated_at']=old['created_at']
        with self.assertRaises(ValueError):
            m.request(old,p,now)

    def test_duplicate_fields_and_unsafe_policy(self):
        with self.assertRaises(ValueError):
            m.parse('{"a":1,"a":2}')
        p=policy(); p['projects'][PROJECT]['recipes']['smoke']['task']['metadata']['tool_parameters']['environment']={'TOKEN':'x'}
        with self.assertRaises(ValueError):
            m.validate_policy(p)

    @unittest.skipUnless(os.name == 'posix', 'private mailbox journal requires POSIX file ownership and locking')
    def test_nonce_and_interrupted_claim(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'journal.sqlite'
            j=m.Journal(path); q=query()
            self.assertTrue(j.claim(1,q)); self.assertFalse(j.claim(2,q))
            j.db.close()
            j=m.Journal(path)
            self.assertEqual(j.pending()[0][4],'uncertain')
            self.assertFalse(j.claim(1,query(nonce='2'*32)))
            j.db.close()

    @unittest.skipUnless(os.name == 'posix', 'private mailbox journal requires POSIX file ownership and locking')
    @patch.object(m,'verify_checkout')
    def test_ambiguous_dispatch_not_repeated_with_new_nonce(self,check):
        with tempfile.TemporaryDirectory() as d:
            j=m.Journal(Path(d)/'journal.sqlite'); lab=FakeLab(fail=True)
            q=query('dispatch','smoke')
            with self.assertRaises(OSError):
                m.execute(q,policy(),lab,j)
            q['nonce']='2'*32
            self.assertEqual(m.execute(q,policy(),lab,j)['status'],'HOLD_SUBMISSION_UNCERTAIN')
            self.assertEqual(lab.calls.count(('POST','/tasks')),1)
            j.db.close()

    @unittest.skipUnless(os.name == 'posix', 'private mailbox journal requires POSIX file ownership and locking')
    @patch.object(m,'verify_checkout')
    def test_serializes_two_recipes_and_does_not_duplicate(self,check):
        with tempfile.TemporaryDirectory() as d:
            j=m.Journal(Path(d)/'journal.sqlite'); lab=FakeLab()
            p=policy(); p['projects'][PROJECT]['recipes']['other']=p['projects'][PROJECT]['recipes']['smoke']
            q=query('dispatch','smoke')
            self.assertEqual(m.execute(q,p,lab,j)['task_id'],'task-1')
            self.assertEqual(m.execute(q,p,lab,j)['status'],'already_submitted')
            self.assertEqual(m.execute(query('dispatch','other','2'*32),p,lab,j)['status'],'HOLD_WORKER_BUSY_OR_UNCERTAIN')
            self.assertEqual(lab.calls.count(('POST','/tasks')),1)
            j.db.close()

    @unittest.skipUnless(os.name == 'posix', 'private mailbox journal requires POSIX file ownership and locking')
    @patch.object(m.socket,'gethostname',return_value='dt1')
    @patch.object(m,'verify_checkout')
    def test_fifo_waits_without_consuming_then_resumes_after_restart(self,check,host):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'journal.sqlite'
            j=m.Journal(path); lab=FakeLab(); p=policy()
            for name in ('second','third'):
                p['projects'][PROJECT]['recipes'][name]=p['projects'][PROJECT]['recipes']['smoke']
            items=[issue(query('dispatch','third','3'*32),number=3),
                   issue(query('dispatch','smoke','1'*32),number=1),
                   issue(query('dispatch','second','2'*32),number=2),
                   issue(query('probe',None,'4'*32),number=4)]
            gh=FakeGitHub(items)
            m.poll(gh,lab,p,j)
            self.assertTrue(j.seen(1))
            m.poll(gh,lab,p,j)
            self.assertTrue(j.seen(4))  # probe may pass a blocked dispatch
            self.assertFalse(j.seen(2))
            self.assertFalse(j.seen(3))
            self.assertEqual(lab.calls.count(('POST','/tasks')),1)
            j.db.close()
            j=m.Journal(path)
            lab.status='completed'
            m.poll(gh,lab,p,j)
            self.assertTrue(j.seen(2))
            self.assertFalse(j.seen(3))
            self.assertEqual(lab.calls.count(('POST','/tasks')),2)
            j.db.close()

    @unittest.skipUnless(os.name == 'posix', 'private mailbox journal requires POSIX file ownership and locking')
    @patch.object(m.socket,'gethostname',return_value='dt1')
    @patch.object(m,'verify_checkout')
    def test_cancelled_waiting_issue_never_dispatches(self,check,host):
        with tempfile.TemporaryDirectory() as d:
            j=m.Journal(Path(d)/'journal.sqlite'); lab=FakeLab(); p=policy()
            p['projects'][PROJECT]['recipes']['second']=p['projects'][PROJECT]['recipes']['smoke']
            first=issue(query('dispatch','smoke'),number=1)
            second=issue(query('dispatch','second','2'*32),number=2)
            gh=FakeGitHub([first,second])
            m.poll(gh,lab,p,j)
            m.poll(gh,lab,p,j)
            self.assertFalse(j.seen(2))
            second['state']='closed'
            lab.status='completed'
            m.poll(gh,lab,p,j)
            self.assertEqual(lab.calls.count(('POST','/tasks')),1)
            self.assertFalse(j.seen(2))
            j.db.close()

    def test_queue_pages_keep_oldest_first_and_fail_closed_at_limit(self):
        gh=FakeGitHub([issue(number=n) for n in range(1,102)])
        self.assertEqual([i['number'] for i in m.queue_issues(gh,'/repos/example/private-queue')],list(range(1,102)))
        with patch.object(m,'QUEUE_MAX_PAGES',1):
            with self.assertRaisesRegex(RuntimeError,'HOLD_QUEUE_SCAN_LIMIT'):
                m.queue_issues(gh,'/repos/example/private-queue')

    @unittest.skipUnless(os.name == 'posix', 'private mailbox journal requires POSIX file ownership and locking')
    @patch.object(m.socket,'gethostname',return_value='dt1')
    def test_probe_roundtrip_and_no_secrets(self,host):
        with tempfile.TemporaryDirectory() as d:
            j=m.Journal(Path(d)/'journal.sqlite'); lab=FakeLab()
            gh=FakeGitHub([issue(),issue(owner=8,number=2)])
            m.poll(gh,lab,policy(),j)
            m.poll(gh,lab,policy(),j)
            self.assertEqual(len(gh.comments[1]),1)
            self.assertNotIn(2,gh.comments)
            body=gh.comments[1][0]['body']
            self.assertNotIn('secret',body)
            data=json.loads(body.split('\n',1)[1])
            self.assertEqual(data['result']['hardware'],{'ram_gb':4,'vram_gb':0,'disk_gb':25})
            self.assertEqual(data['request_sha256'],m.digest(query()))
            self.assertEqual(data['worker'],'DT1')
            j.db.close()

    @unittest.skipUnless(os.name == 'posix', 'private mailbox journal requires POSIX file ownership and locking')
    @patch.object(m.socket,'gethostname',return_value='dt1')
    def test_public_queue_rejected_before_poll(self,host):
        with tempfile.TemporaryDirectory() as d:
            j=m.Journal(Path(d)/'journal.sqlite')
            gh=FakeGitHub([issue()])
            with patch.object(gh,'call',return_value={'private':False,'owner':{'id':7},'full_name':'example/private-queue'}):
                with self.assertRaises(PermissionError):
                    m.poll(gh,FakeLab(),policy(),j)
            self.assertFalse(gh.comments)
            j.db.close()

    def test_completed_process_evidence_is_bound_and_bounded(self):
        r=policy()['projects'][PROJECT]['recipes']['smoke']
        task=dict(id='task-1',prompt=r['task']['prompt'],metadata=r['task']['metadata'],
                  status='completed',result=dict(plan=dict(task_id='task-1',
                      subtasks=[dict(knight='local',prompt=r['task']['prompt'])]),
                      results=[dict(knight='local',status='completed',
                          verification={'state':'VERIFIED'},
                          outcome=dict(kind='native_tool',tool='harness.run@1.0.0',
                                       sha256='c'*64,output=dict(exit_code=0,
                                       output_truncated=False,output='secret stdout',
                                       cwd='r3cur')))]))
        actual=m.process_evidence(task,'task-1',r)
        self.assertEqual(actual['process_evidence'],'recorded_verified_exit')
        self.assertEqual(actual['stdout_sha256'],m.hashlib.sha256(b'secret stdout').hexdigest())
        self.assertNotIn('secret stdout',json.dumps(actual))
        self.assertEqual(actual['receipt_sha256'],'c'*64)
        out=task['result']['results'][0]['outcome']['output']
        out['exit_code']=1
        self.assertEqual(m.process_evidence(task,'task-1',r)['process_evidence'],'recorded_nonzero_exit')
        out['exit_code']=True
        self.assertEqual(m.process_evidence(task,'task-1',r)['process_evidence'],'missing_or_mismatched')
        out['exit_code']=0
        out['output_truncated']=True
        self.assertEqual(m.process_evidence(task,'task-1',r)['process_evidence'],'missing_or_mismatched')
        out['output_truncated']=False
        task['result']['results'][0]['verification']['state']='UNVERIFIED'
        self.assertEqual(m.process_evidence(task,'task-1',r)['process_evidence'],'missing_or_mismatched')
        task['result']['results'][0]['verification']['state']='VERIFIED'
        task['prompt']='different task'
        self.assertEqual(m.process_evidence(task,'task-1',r)['process_evidence'],'missing_or_mismatched')

    def test_completed_status_alone_is_not_evidence(self):
        r=policy()['projects'][PROJECT]['recipes']['smoke']
        result=m.process_evidence({'status':'completed','result':None},'task-1',r)
        self.assertEqual(result['process_evidence'],'missing_or_mismatched')
        self.assertNotIn('exit_code',result)
        self.assertEqual(m.process_evidence({'status':'running'},'task-1',r)['process_evidence'],'not_terminal')

    def test_process_evidence_terminal_and_approval_states(self):
        r=policy()['projects'][PROJECT]['recipes']['smoke']
        for state, expected in [('FAILED','terminal_without_success'),
                                ('cancelled','terminal_without_success'),
                                ('denied','terminal_without_success'),
                                ('WAITING_APPROVAL','approval_required'),
                                ('running','not_terminal'),
                                ('unexpected','unknown_state')]:
            with self.subTest(state=state):
                actual=m.process_evidence({'status':state},'task-1',r)
                self.assertEqual(actual['process_evidence'],expected)
                self.assertNotIn('exit_code',actual)

    @unittest.skipUnless(os.name == 'posix', 'private mailbox journal requires POSIX file ownership and locking')
    def test_wrong_host_cannot_poll(self):
        with tempfile.TemporaryDirectory() as d:
            j=m.Journal(Path(d)/'journal.sqlite')
            with patch.object(m.socket,'gethostname',return_value='wrong'):
                with self.assertRaises(RuntimeError):
                    m.poll(FakeGitHub([]),FakeLab(),policy(),j)
            j.db.close()


if __name__=='__main__':
    unittest.main()
