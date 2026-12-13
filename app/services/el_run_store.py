"""Durable EL checkpoints shared by API processes and the server worker.

Uses the same persistent storage volume as project uploads. No browser tokens
are stored. SQLite transactions serialize control requests and worker claims.
"""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException
from app.core.config import settings

TERMINAL = {'COMPLETED'}
LEASE_RECOVERY_GRACE_SECONDS = 180


class RunStore:
    def __init__(self, path=None):
        self.path = Path(path) if path else Path(settings.UPLOAD_DIR).resolve().parent / 'el_runs.sqlite3'

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('''CREATE TABLE IF NOT EXISTS el_runs (
            id TEXT PRIMARY KEY, owner INTEGER NOT NULL, project INTEGER NOT NULL,
            request_id TEXT NOT NULL, status TEXT NOT NULL, pause INTEGER NOT NULL DEFAULT 0,
            payload TEXT NOT NULL, checkpoint TEXT NOT NULL, result TEXT, error TEXT,
            lease TEXT, lease_until REAL NOT NULL DEFAULT 0, created REAL NOT NULL, updated REAL NOT NULL,
            UNIQUE(owner, project, request_id))''')
        db.execute('CREATE INDEX IF NOT EXISTS idx_el_runs_owner_proj_created ON el_runs(owner, project, created DESC)')
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def decode(row):
        if row is None:
            return None
        row = dict(row)
        for key in ('payload', 'checkpoint', 'result'):
            if key in row:
                row[key] = json.loads(row[key]) if row[key] else None
        return row

    @staticmethod
    def expire_stalled(db, owner, project, run_id=None):
        now = time.time()
        # Match the current state and time in the same statement as the update.
        # A worker that claimed or renewed the run first keeps ownership.
        db.execute("""
            UPDATE el_runs SET status='FAILED', lease=NULL, lease_until=0, updated=?,
                error=CASE WHEN status='QUEUED' THEN ? ELSE ? END
            WHERE owner=? AND project=? AND (? IS NULL OR id=?)
                AND ((status='QUEUED' AND updated<=?)
                    OR (status IN ('RUNNING', 'PAUSING') AND lease_until<=?))
            """, (now,
                  'EL chưa bắt đầu xử lý trong thời gian chờ cho phép. Bạn có thể tiếp tục để thử lại.',
                  'Mất kết nối với worker EL. Bạn có thể tiếp tục từ tiến độ đã lưu.',
                  owner, project, run_id, run_id, now - settings.EL_QUEUE_TIMEOUT_SECONDS,
                  now - LEASE_RECOVERY_GRACE_SECONDS))

    def refresh_stalled(self, db, row):
        now = time.time()
        if ((row['status'] == 'QUEUED' and row['updated'] <= now - settings.EL_QUEUE_TIMEOUT_SECONDS)
                or (row['status'] in ('RUNNING', 'PAUSING')
                    and row['lease_until'] <= now - LEASE_RECOVERY_GRACE_SECONDS)):
            self.expire_stalled(db, row['owner'], row['project'], row['id'])
            return db.execute('SELECT * FROM el_runs WHERE id=?', (row['id'],)).fetchone()
        return row

    def get(self, run_id, owner=None, project=None):
        with self.connect() as db:
            row = db.execute('SELECT * FROM el_runs WHERE id=?', (run_id,)).fetchone()
            if not row or (owner is not None and row['owner'] != owner) or (project is not None and row['project'] != project):
                raise HTTPException(404, 'Không tìm thấy tác vụ EL của bạn.')
            return self.decode(self.refresh_stalled(db, row))

    def latest(self, owner, project):
        with self.connect() as db:
            row = db.execute('SELECT * FROM el_runs WHERE owner=? AND project=? ORDER BY created DESC LIMIT 1',
                             (owner, project)).fetchone()
            return self.decode(self.refresh_stalled(db, row)) if row else None

    def active_runs_for_projects(self, project_ids, owner=None):
        if not project_ids:
            return {}
        with self.connect() as db:
            placeholders = ','.join('?' for _ in project_ids)
            sql = f"""SELECT id, owner, project, request_id, status, pause, payload, checkpoint, lease_until, updated
                      FROM el_runs WHERE project IN ({placeholders}) AND status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')
                      ORDER BY updated DESC"""
            params = list(project_ids)
            if owner is not None:
                sql = f"""SELECT id, owner, project, request_id, status, pause, payload, checkpoint, lease_until, updated
                          FROM el_runs WHERE project IN ({placeholders}) AND owner = ? AND status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')
                          ORDER BY updated DESC"""
                params.append(owner)
            rows = db.execute(sql, tuple(params)).fetchall()
            result = {}
            now = time.time()
            for row in rows:
                r = self.decode(row)
                pid = r['project']
                if pid not in result:
                    if r['status'] == 'QUEUED' and r['updated'] <= now - settings.EL_QUEUE_TIMEOUT_SECONDS:
                        continue
                    if r['status'] in ('RUNNING', 'PAUSING') and r['lease_until'] <= now - LEASE_RECOVERY_GRACE_SECONDS:
                        continue
                    result[pid] = r
            return result

    def create(self, owner, project, request_id, payload):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self.expire_stalled(db, owner, project)
            prior = db.execute('SELECT * FROM el_runs WHERE owner=? AND project=? AND request_id=?', (owner, project, request_id)).fetchone()
            if prior:
                return self.decode(prior), False
            now = time.time()
            # A previously paused run should not block a user from starting a new request.
            db.execute(
                "UPDATE el_runs SET pause=1,status='CANCELLED',lease=NULL,lease_until=0,updated=? "
                "WHERE owner=? AND project=? AND status='PAUSED'",
                (now, owner, project),
            )
            active = db.execute("SELECT id FROM el_runs WHERE owner=? AND project=? AND status NOT IN ('COMPLETED','FAILED','CANCELLED')", (owner, project)).fetchone()
            if active:
                raise HTTPException(409, 'Dự án còn lượt EL đang chạy. Hãy dừng lượt đó trước khi gửi yêu cầu mới.')
            run_id = uuid.uuid4().hex
            db.execute('INSERT INTO el_runs (id,owner,project,request_id,status,payload,checkpoint,created,updated) VALUES (?,?,?,?,?,?,?,?,?)',
                       (run_id, owner, project, request_id, 'QUEUED', json.dumps(payload, ensure_ascii=False), '{}', now, now))
        return self.get(run_id), True

    def control(self, run_id, owner, project, action):
        self.get(run_id, owner, project)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self.decode(db.execute('SELECT * FROM el_runs WHERE id=?', (run_id,)).fetchone())
            dispatch = False
            if row['status'] != 'COMPLETED':
                if action == 'cancel':
                    db.execute(
                        "UPDATE el_runs SET pause=1,status='CANCELLED',lease=NULL,lease_until=0,error=?,updated=? WHERE id=?",
                        ('Đã dừng xử lý theo yêu cầu.', time.time(), run_id),
                    )
                elif action == 'pause':
                    status = 'PAUSING' if row['lease_until'] > time.time() else 'PAUSED'
                    db.execute('UPDATE el_runs SET pause=1,status=?,updated=? WHERE id=?', (status, time.time(), run_id))
                elif row['status'] == 'QUEUED':
                    return row, False
                elif row['lease_until'] > time.time():
                    db.execute("UPDATE el_runs SET pause=0,status='RUNNING',updated=? WHERE id=?", (time.time(), run_id))
                else:
                    self.expire_stalled(db, owner, project)
                    active = db.execute("SELECT id FROM el_runs WHERE owner=? AND project=? AND id<>? AND status NOT IN ('COMPLETED','FAILED','CANCELLED')", (owner, project, run_id)).fetchone()
                    if active:
                        raise HTTPException(409, 'Dự án đang xử lý lượt EL khác. Hãy chờ lượt đó hoàn tất.')
                    dispatch = True
                    checkpoint = row['checkpoint'] or {}
                    if checkpoint.get('phase') == 'planning':
                        checkpoint['phase'] = 'ready'
                    db.execute('UPDATE el_runs SET checkpoint=? WHERE id=?', (json.dumps(checkpoint, ensure_ascii=False), run_id))
                    db.execute("UPDATE el_runs SET pause=0,status='QUEUED',error=NULL,updated=? WHERE id=?", (time.time(), run_id))
        return self.get(run_id), dispatch

    def claim(self, run_id, lease, queued_at=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM el_runs WHERE id=?', (run_id,)).fetchone()
            if row:
                row = self.decode(self.refresh_stalled(db, row))
            if not row or row['status'] in ('COMPLETED', 'FAILED', 'PAUSED', 'CANCELLED'):
                return None
            checkpoint = row['checkpoint'] or {}
            current_dispatch = row['updated'] if row['status'] == 'QUEUED' else checkpoint.get('_dispatch_queued_at')
            if queued_at is not None and queued_at != current_dispatch:
                return None
            if row['lease_until'] > time.time():
                return 'BUSY'
            if row['pause']:
                db.execute("UPDATE el_runs SET status='PAUSED',lease=NULL,lease_until=0 WHERE id=?", (run_id,))
                return None
            now = time.time()
            checkpoint['_dispatch_queued_at'] = current_dispatch
            checkpoint.setdefault('_first_started_at', now)
            checkpoint['_segment_started_at'] = now
            db.execute("UPDATE el_runs SET status='RUNNING',lease=?,lease_until=?,updated=?,checkpoint=? WHERE id=?",
                       (lease, now + 120, now, json.dumps(checkpoint, ensure_ascii=False), run_id))
        return self.get(run_id)

    def save(self, run_id, lease, checkpoint=None, status=None, result=None, error=None):
        assignments, values = ['updated=?'], [time.time()]
        for key, value in (('checkpoint', checkpoint), ('status', status), ('result', result), ('error', error)):
            if value is not None:
                assignments.append(key+'=?')
                values.append(json.dumps(value, ensure_ascii=False, default=str) if key in ('checkpoint', 'result') else value)
        if status in ('PAUSED', 'FAILED', 'COMPLETED', 'CANCELLED'):
            assignments.extend(['lease=NULL', 'lease_until=0'])
        else:
            assignments.append('lease_until=?')
            values.append(time.time()+120)
        with self.connect() as db:
            changed = db.execute('UPDATE el_runs SET '+','.join(assignments)+' WHERE id=? AND lease=?', (*values, run_id, lease)).rowcount
        if not changed:
            raise RuntimeError('EL worker no longer owns this run')

    def dispatch_failed(self, run_id, queued_at):
        with self.connect() as db:
            db.execute("UPDATE el_runs SET status='FAILED',error=?,updated=? WHERE id=? AND status='QUEUED' AND updated=?",
                       ('Chưa kết nối được worker EL để gửi yêu cầu. Bạn có thể tiếp tục để thử lại.',
                        time.time(), run_id, queued_at))
        return self.get(run_id)


def public_run(row):
    if not row:
        return None
    state = row['checkpoint'] or {}
    return {k: row[k] for k in ('id', 'project', 'status', 'error', 'created', 'updated')} | {
        'message': row['payload']['message'], 'activities': state.get('activities', []),
        'queued_at': row['updated'] if row['status'] == 'QUEUED' else None,
        'started_at': state.get('_first_started_at'),
        'segment_started_at': state.get('_segment_started_at'),
        'result': row['result'], 'pause_requested': bool(row['pause'])}
