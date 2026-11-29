"""Immutable per-tenant mock queue and detached sequential coordinator.

The mock adapter is never a ChatGPT transport. No automatic replay is permitted.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from .store import PilotError, Store

ACTIONS={"send_chat","send_project","archive","rename","delete"}
TERMINAL={"DONE","FAILED_NO_SIDE_EFFECT","CANCELLED_BY_OWNER"}
COOLDOWNS=(300,900,1800,3600,7200)

def canonical(value: dict) -> str:
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False)

def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()

class UnknownOutcome(Exception):
    pass

class RateLimited(Exception):
    pass

class MockTransport:
    """Synthetic effects only; deliberately has no HTTP or ChatGPT client."""
    def __init__(self, store: Store):
        self.store=store

    def execute(self, tenant: str, task: dict) -> dict:
        payload=json.loads(task["payload"])
        mode=payload.get("_mock_result","success")
        if mode=="rate_limit":
            raise RateLimited()
        if mode not in {"success","unknown"}:
            raise PilotError("MOCK_INVALID","Unsupported mock outcome.")
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("INSERT OR IGNORE INTO mock_effects VALUES(?,?,?,?)",
                      (tenant,task["task_id"],canonical({"action":task["action"],"target":task["target"]}),time.time()))
            c.commit()
        if mode=="unknown":
            raise UnknownOutcome()
        return {"proof":"MOCK_ONLY","task_id":task["task_id"],"tenant":tenant}

class Queue:
    def __init__(self, store: Store, pace_seconds: float=60.0, cooldown_seconds: float | None=None):
        self.store=store
        self.pace_seconds=pace_seconds
        self.cooldown_seconds=cooldown_seconds

    def enqueue_mock(self, tenant: str, task_id: str, action: str, target: str, payload: dict, approval_ref: str) -> dict:
        if (not task_id or len(task_id)>100 or action not in ACTIONS or not target or len(target)>1000
            or not approval_ref.strip() or len(approval_ref)>500 or not isinstance(payload,dict)
            or len(canonical(payload))>12000):
            raise PilotError("INVALID_INPUT","Invalid immutable mock intent or missing owner approval.")
        intent=canonical({"action":action,"target":target,"payload":payload,"approval_ref":approval_ref})
        sha=digest(intent)
        now=time.time()
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            existing=c.execute("SELECT intent_sha,state FROM voice_tasks WHERE tenant=? AND task_id=?",
                               (tenant,task_id)).fetchone()
            if existing:
                if existing["intent_sha"]!=sha:
                    raise PilotError("TASK_ID_CONFLICT","Task ID has different immutable intent.")
                return {"status":"ALREADY_QUEUED_OR_TERMINAL","task_id":task_id,"state":existing["state"],"intent_sha":sha}
            try:
                c.execute("INSERT INTO voice_tasks(tenant,task_id,action,target,payload,intent_sha,state,created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
                          (tenant,task_id,action,target,canonical(payload),sha,"QUEUED",now,now))
            except sqlite3.IntegrityError:
                raise PilotError("DUPLICATE_INTENT","An identical intent already exists for this tenant.")
            self._receipt(c,tenant,task_id,"QUEUED_DURABLE",{"intent_sha":sha,"mock":True})
            c.commit()
        return {"status":"QUEUED_DURABLE","task_id":task_id,"intent_sha":sha}

    def stage(self, tenant: str, group_id: str, task_ids: list[str]) -> dict:
        if not group_id or len(group_id)>100 or not 1<=len(task_ids)<=20 or len(set(task_ids))!=len(task_ids):
            raise PilotError("INVALID_INPUT","Group requires 1–20 unique task IDs.")
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT 1 FROM voice_groups WHERE tenant=? AND group_id=?", (tenant,group_id)).fetchone():
                raise PilotError("GROUP_EXISTS","Group ID is immutable and already exists.")
            rows=[]
            for task_id in task_ids:
                row=c.execute("SELECT * FROM voice_tasks WHERE tenant=? AND task_id=?", (tenant,task_id)).fetchone()
                if not row or row["state"]!="QUEUED" or row["group_id"]:
                    raise PilotError("TASK_UNAVAILABLE","Task absent, already staged, or not QUEUED.")
                rows.append(dict(row))
            manifest=canonical({"group_id":group_id,"tasks":[
                {"task_id":r["task_id"],"intent_sha":r["intent_sha"]} for r in rows]})
            sha=digest(manifest)
            now=time.time()
            c.execute("INSERT INTO voice_groups VALUES(?,?,?,?,?,?,?)",
                      (tenant,group_id,manifest,sha,"STAGED",now,now))
            for task_id in task_ids:
                c.execute("UPDATE voice_tasks SET group_id=?,updated=? WHERE tenant=? AND task_id=?",
                          (group_id,now,tenant,task_id))
            c.commit()
        return {"status":"STAGED","group_id":group_id,"manifest_sha256":sha}

    def launch_mock_detached(self, tenant: str, group_id: str) -> dict:
        if os.environ.get("PILOT_MOCK_MODE")!="1":
            raise PilotError("AUTH_UNSUPPORTED","No supported ChatGPT chat transport. Mock dispatch disabled in production.")
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT state,manifest_sha FROM voice_groups WHERE tenant=? AND group_id=?",
                          (tenant,group_id)).fetchone()
            if not row or row["state"]!="STAGED":
                raise PilotError("GROUP_UNAVAILABLE","Group missing or already launched.")
            c.execute("UPDATE voice_groups SET state='START_ARMED',updated=? WHERE tenant=? AND group_id=?",
                      (time.time(),tenant,group_id))
            c.commit()
        # Detached subprocess has no access to user ChatGPT credentials.
        env=dict(os.environ)
        cmd=[sys.executable,"-m","pilot_mcp.worker","--db",str(self.store.path),
             "--tenant",tenant,"--group",group_id,
             "--pace",str(self.pace_seconds)]
        if self.cooldown_seconds is not None:
            cmd+=["--cooldown",str(self.cooldown_seconds)]
        try:
            subprocess.Popen(cmd,cwd=str(Path(__file__).resolve().parents[1]),
                             env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,start_new_session=True,close_fds=True)
        except OSError:
            # START_ARMED is deliberately not retried without read-only reconciliation.
            raise PilotError("LAUNCH_UNKNOWN","Worker start unverified; inspect group before any action.")
        return {"status":"DISPATCH_ACCEPTED","group_id":group_id,"manifest_sha256":row["manifest_sha"],
                "delivered":False,"transport":"MOCK_ONLY"}

    def group_status(self, tenant: str, group_id: str) -> dict:
        with self.store.db() as c:
            group=c.execute("SELECT group_id,manifest_sha,state,created,updated FROM voice_groups WHERE tenant=? AND group_id=?",
                            (tenant,group_id)).fetchone()
            if not group:
                raise PilotError("NOT_FOUND","Group not found.")
            tasks=[dict(r) for r in c.execute(
                "SELECT task_id,state,attempt_count,intent_sha FROM voice_tasks WHERE tenant=? AND group_id=? ORDER BY rowid",
                (tenant,group_id))]
            return {"group":dict(group),"tasks":tasks}

    def list_tasks(self, tenant: str) -> list[dict]:
        with self.store.db() as c:
            return [dict(r) for r in c.execute(
                "SELECT task_id,action,target,state,group_id,attempt_count,created FROM voice_tasks WHERE tenant=? ORDER BY created",
                (tenant,))]

    def recover_unverified(self, tenant: str, group_id: str) -> dict:
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT state FROM voice_groups WHERE tenant=? AND group_id=?",
                          (tenant,group_id)).fetchone()
            if not row:
                raise PilotError("NOT_FOUND","Group not found.")
            if row["state"] in {"START_ARMED","RUNNING"}:
                active=c.execute("SELECT task_id FROM voice_tasks WHERE tenant=? AND group_id=? AND state IN ('HANDED_OFF','RUNNING')",
                                 (tenant,group_id)).fetchall()
                for t in active:
                    c.execute("UPDATE voice_tasks SET state='NEEDS_RECONCILIATION',updated=? WHERE tenant=? AND task_id=?",
                              (time.time(),tenant,t["task_id"]))
                    self._receipt(c,tenant,t["task_id"],"WORKER_EXIT_UNVERIFIED",{})
                c.execute("UPDATE voice_groups SET state='STOPPED_NEEDS_REVIEW',updated=? WHERE tenant=? AND group_id=?",
                          (time.time(),tenant,group_id))
                c.commit()
                return {"status":"STOPPED_NEEDS_REVIEW","unverified":len(active)}
            return {"status":row["state"],"unverified":0}

    def run_group_mock(self, tenant: str, group_id: str) -> None:
        if os.environ.get("PILOT_MOCK_MODE")!="1":
            raise PilotError("AUTH_UNSUPPORTED","Mock mode disabled.")
        lock=self.store.path.with_suffix(".coordinator.lock")
        lock.parent.mkdir(parents=True,exist_ok=True)
        with open(lock,"a+") as handle:
            fcntl.flock(handle,fcntl.LOCK_EX)
            self._run_locked(tenant,group_id)

    def _run_locked(self, tenant: str, group_id: str) -> None:
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT state,manifest,manifest_sha FROM voice_groups WHERE tenant=? AND group_id=?",
                          (tenant,group_id)).fetchone()
            if not row or row["state"]!="START_ARMED":
                raise PilotError("GROUP_UNAVAILABLE","Group not armed; never restart.")
            if digest(row["manifest"])!=row["manifest_sha"]:
                raise PilotError("MANIFEST_MISMATCH","Immutable manifest hash differs.")
            manifest=json.loads(row["manifest"])
            c.execute("UPDATE voice_groups SET state='RUNNING',updated=? WHERE tenant=? AND group_id=?",
                      (time.time(),tenant,group_id))
            c.commit()
        transport=MockTransport(self.store)
        for item in manifest["tasks"]:
            with self.store.db() as c:
                c.execute("BEGIN IMMEDIATE")
                row=c.execute("SELECT * FROM voice_tasks WHERE tenant=? AND task_id=? AND group_id=?",
                              (tenant,item["task_id"],group_id)).fetchone()
                if not row or row["state"]!="QUEUED" or row["intent_sha"]!=item["intent_sha"]:
                    self._stop(c,tenant,group_id)
                    return
                task=dict(row)
                # Check global provider cooldown before any effect.
                limit=c.execute("SELECT next_allowed,cooldown_until FROM provider_limits WHERE provider='chatgpt'").fetchone()
                if limit and limit["cooldown_until"]>time.time():
                    self._set_state(c,tenant,task["task_id"],"FAILED_NO_SIDE_EFFECT")
                    self._receipt(c,tenant,task["task_id"],"RATE_LIMIT_PAUSE",{})
                    self._stop(c,tenant,group_id)
                    return
                c.commit()
            if limit:
                delay=max(0,limit["next_allowed"]-time.time())
                if delay:
                    time.sleep(delay)
            with self.store.db() as c:
                c.execute("BEGIN IMMEDIATE")
                self._set_state(c,tenant,task["task_id"],"RUNNING",attempt=1)
                self._receipt(c,tenant,task["task_id"],"WRITE_ARMED",{"intent_sha":task["intent_sha"]})
                c.commit()
            try:
                proof=transport.execute(tenant,task)
            except UnknownOutcome:
                with self.store.db() as c:
                    c.execute("BEGIN IMMEDIATE")
                    self._set_state(c,tenant,task["task_id"],"NEEDS_RECONCILIATION")
                    self._receipt(c,tenant,task["task_id"],"DELIVERY_UNKNOWN",{"mock":True})
                    self._pace(c)
                    self._stop(c,tenant,group_id)
                return
            except RateLimited:
                with self.store.db() as c:
                    c.execute("BEGIN IMMEDIATE")
                    self._set_state(c,tenant,task["task_id"],"FAILED_NO_SIDE_EFFECT")
                    self._receipt(c,tenant,task["task_id"],"HTTP_429_MOCK",{})
                    self._cooldown(c)
                    self._stop(c,tenant,group_id)
                return
            with self.store.db() as c:
                c.execute("BEGIN IMMEDIATE")
                self._set_state(c,tenant,task["task_id"],"DONE")
                self._receipt(c,tenant,task["task_id"],"MOCK_READBACK",proof)
                self._pace(c)
                c.commit()
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE voice_groups SET state='COMPLETED',updated=? WHERE tenant=? AND group_id=?",
                      (time.time(),tenant,group_id))
            c.commit()

    def _pace(self,c):
        now=time.time()
        c.execute("INSERT INTO provider_limits(provider,next_allowed,cooldown_until,strikes) VALUES('chatgpt',?,?,0) ON CONFLICT(provider) DO UPDATE SET next_allowed=excluded.next_allowed",
                  (now+self.pace_seconds,0))

    def _cooldown(self,c):
        row=c.execute("SELECT strikes FROM provider_limits WHERE provider='chatgpt'").fetchone()
        strikes=min((row["strikes"] if row else 0)+1,5)
        delay=self.cooldown_seconds if self.cooldown_seconds is not None else COOLDOWNS[strikes-1]
        now=time.time()
        c.execute("INSERT INTO provider_limits VALUES('chatgpt',?,?,?) ON CONFLICT(provider) DO UPDATE SET next_allowed=excluded.next_allowed,cooldown_until=excluded.cooldown_until,strikes=excluded.strikes",
                  (now+delay,now+delay,strikes))

    @staticmethod
    def _set_state(c,tenant,task_id,state,attempt=0):
        c.execute("UPDATE voice_tasks SET state=?,attempt_count=attempt_count+?,updated=? WHERE tenant=? AND task_id=?",
                  (state,attempt,time.time(),tenant,task_id))

    @staticmethod
    def _receipt(c,tenant,task_id,phase,detail):
        c.execute("INSERT INTO voice_receipts(tenant,task_id,phase,detail,created) VALUES(?,?,?,?,?)",
                  (tenant,task_id,phase,canonical(detail),time.time()))

    @staticmethod
    def _stop(c,tenant,group_id):
        c.execute("UPDATE voice_groups SET state='STOPPED_NEEDS_REVIEW',updated=? WHERE tenant=? AND group_id=?",
                  (time.time(),tenant,group_id))
        c.commit()
