"""Tenant-local CWA authorization state and localized composer access gates."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

LANGUAGE = re.compile(r"^[a-zA-Z]{2,8}(?:[-_][a-zA-Z0-9]{1,8}){0,5}$")
TENANT = re.compile(r"^t_[0-9a-f]{32}$")
ATTEMPT = re.compile(r"^[0-9a-f]{32}$")
TARGET = re.compile(r"^[0-9a-f]{64}$")
TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
TTL_SECONDS = 900

STRINGS = {
    "ru": {
        "auth_required": "Для инструментов композитора разрешите доступ к своей сессии ChatGPT, чатам, сообщениям и проектам. Войдите самостоятельно в выделенном браузере Neko. Пароль ChatGPT в Maestro не вводите.",
        "auth_expired": "Авторизация ChatGPT истекла. Для продолжения требуется повторный вход через Neko.",
        "auth_success": "Авторизация ChatGPT подтверждена. Инструменты композитора доступны.",
        "auth_pending": "Откройте персональную ссылку и войдите в ChatGPT обычным способом. Ссылка действительна 15 минут и доступна только для этой попытки.",
        "auth_error": "Не удалось проверить авторизацию ChatGPT. Повторите попытку позднее.",
        "auth_denied": "Авторизация не предоставлена. Инструменты композитора недоступны; остальные инструменты Maestro работают.",
        "auth_revoked": "Локальный доступ композитора к ChatGPT отозван. Остальные инструменты Maestro доступны.",
        "auth_unavailable": "Защищённый вход через Neko пока недоступен. Доступ к чатам не предоставлен.",
        "network_error": "Сеть или ChatGPT недоступны. Запись не выполнялась.",
        "no_access": "Доступ к ChatGPT не подтверждён. Никакие сообщения не отправлены.",
    },
    "en": {
        "auth_required": "To use composer tools, grant access to your ChatGPT session, chats, messages, and projects. Sign in yourself in the dedicated Neko browser. Never enter your ChatGPT password in Maestro.",
        "auth_expired": "ChatGPT authorization expired. Sign in again through Neko to continue.",
        "auth_success": "ChatGPT authorization is confirmed. Composer tools are available.",
        "auth_pending": "Open your personal link and sign in to ChatGPT normally. The link is valid for 15 minutes and only for this attempt.",
        "auth_error": "ChatGPT authorization could not be verified. Try again later.",
        "auth_denied": "Authorization was declined. Composer tools remain unavailable; other Maestro tools still work.",
        "auth_revoked": "Local composer access to ChatGPT has been revoked. Other Maestro tools remain available.",
        "auth_unavailable": "Protected Neko sign-in is not available yet. No chat access was granted.",
        "network_error": "Network or ChatGPT is unavailable. No write was attempted.",
        "no_access": "ChatGPT access has not been verified. No messages were sent.",
    },
}


def resolve_language(*, selected: str | None = None, locale: str | None = None) -> str:
    """Explicit preference wins; absent or invalid locale defaults to Russian."""
    for candidate in (selected, locale):
        if isinstance(candidate, str) and len(candidate) <= 64 and LANGUAGE.fullmatch(candidate):
            return "ru" if candidate.replace("_", "-").split("-", 1)[0].lower() == "ru" else "en"
    return "ru"


def context_locale(ctx) -> str | None:
    try:
        meta = ctx.request_context.meta if ctx and ctx.request_context else None
        value = meta.get("openai/locale") if isinstance(meta, dict) else None
        return value if isinstance(value, str) else None
    except (AttributeError, TypeError):
        return None


def tenant_auth_file(root: Path, tenant: str) -> Path:
    if not TENANT.fullmatch(tenant):
        raise ValueError("Invalid verified tenant")
    return root / tenant / "auth.json"


def sdk_auth_state(auth_file: Path) -> str:
    """CWA SDK is the only authority for parsing and classifying its saved auth."""
    from chatgpt_web_adapter import get_auth_status
    try:
        status = get_auth_status(auth_file=auth_file, profile_dir=auth_file.parent / "profile")
    except (OSError, ValueError, KeyError, TypeError):
        return "AUTH_ERROR"
    if not status.file_exists:
        return "AUTH_REQUIRED"
    if not status.session_cookie_present or not status.access_token_present:
        return "AUTH_REQUIRED"
    if status.access_token_needs_refresh:
        return "AUTH_EXPIRED"
    return "AUTHORIZED_LOCAL"


class AttemptStore:
    """Durable, one-use link claims, independent of existing Maestro project tables."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.db() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS attempts (
                    id TEXT PRIMARY KEY, tenant TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE, browser_hash TEXT,
                    language TEXT NOT NULL, state TEXT NOT NULL,
                    port INTEGER, udp_port INTEGER, created REAL NOT NULL,
                    expires REAL NOT NULL, completed REAL
                );
                CREATE INDEX IF NOT EXISTS idx_attempt_tenant ON attempts(tenant,state);
                CREATE TABLE IF NOT EXISTS link_bindings (
                    attempt_id TEXT PRIMARY KEY REFERENCES attempts(id),
                    target_id TEXT NOT NULL,
                    confirmation_hash TEXT UNIQUE
                );
            """)
        os.chmod(self.path, 0o600)

    @contextmanager
    def db(self):
        c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            yield c
            if c.in_transaction:
                c.commit()
        except BaseException:
            if c.in_transaction:
                c.rollback()
            raise
        finally:
            c.close()

    @staticmethod
    def digest(value: str) -> str:
        return hashlib.sha256(value.encode("ascii")).hexdigest()

    def create(self, tenant: str, language: str, *, now: float | None = None, target_id: str | None = None) -> dict:
        if not TENANT.fullmatch(tenant) or language not in STRINGS:
            raise ValueError("Invalid attempt identity")
        if target_id is not None and not TARGET.fullmatch(target_id):
            raise ValueError("Invalid target identity")
        now = time.time() if now is None else now
        attempt_id = secrets.token_hex(16)
        token = secrets.token_urlsafe(32)
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE attempts SET state='SUPERSEDED' WHERE tenant=? AND state IN ('ISSUED','PREPARED','ACTIVE')", (tenant,))
            c.execute("INSERT INTO attempts(id,tenant,token_hash,language,state,created,expires) VALUES(?,?,?,?,?,?,?)",
                      (attempt_id,tenant,self.digest(token),language,"ISSUED",now,now+TTL_SECONDS))
            if target_id is not None:
                c.execute("INSERT INTO link_bindings(attempt_id,target_id) VALUES(?,?)", (attempt_id,target_id))
            c.commit()
        return {"id":attempt_id,"token":token,"expires_at":now+TTL_SECONDS,"language":language}

    def get(self, attempt_id: str) -> dict | None:
        if not ATTEMPT.fullmatch(attempt_id):
            return None
        with self.db() as c:
            c.row_factory = sqlite3.Row
            row=c.execute("SELECT * FROM attempts WHERE id=?",(attempt_id,)).fetchone()
            return dict(row) if row else None

    def claim(self, attempt_id: str, token: str, *, now: float | None = None) -> str | None:
        now = time.time() if now is None else now
        if not ATTEMPT.fullmatch(attempt_id) or not isinstance(token,str) or not TOKEN.fullmatch(token):
            return None
        browser_session = secrets.token_urlsafe(32)
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT token_hash,state,expires FROM attempts WHERE id=? AND NOT EXISTS (SELECT 1 FROM link_bindings WHERE attempt_id=attempts.id)",(attempt_id,)).fetchone()
            if not row or row[1] != "ISSUED" or row[2] <= now or not secrets.compare_digest(row[0],self.digest(token)):
                return None
            c.execute("UPDATE attempts SET state='ACTIVE',browser_hash=? WHERE id=?",(self.digest(browser_session),attempt_id))
            c.commit()
        return browser_session

    def validate(self, attempt_id: str, browser_session: str, *, now: float | None = None) -> dict | None:
        now = time.time() if now is None else now
        row=self.get(attempt_id)
        if (not row or row['state'] != 'ACTIVE' or row['expires'] <= now or
            not isinstance(browser_session,str) or not TOKEN.fullmatch(browser_session) or
            not secrets.compare_digest(row['browser_hash'] or '', self.digest(browser_session))):
            return None
        return row

    def set_port(self, attempt_id: str, port: int, udp_port: int) -> None:
        with self.db() as c:
            c.execute("UPDATE attempts SET port=?,udp_port=? WHERE id=? AND state='ISSUED'",(port,udp_port,attempt_id))

    def finish(self, attempt_id: str, state: str, *, now: float | None = None) -> None:
        if state not in ('AUTHORIZED','EXPIRED','FAILED','REVOKED','DECLINED'):
            raise ValueError("Invalid final state")
        with self.db() as c:
            c.execute("UPDATE attempts SET state=?,browser_hash=NULL,completed=? WHERE id=? AND state IN ('ISSUED','PREPARED','ACTIVE')",
                      (state,time.time() if now is None else now,attempt_id))

    def active_for_tenant(self, tenant: str) -> list[dict]:
        if not TENANT.fullmatch(tenant):
            return []
        with self.db() as c:
            c.row_factory=sqlite3.Row
            return [dict(x) for x in c.execute("SELECT * FROM attempts WHERE tenant=? AND state IN ('ISSUED','PREPARED','ACTIVE') ORDER BY created DESC",(tenant,))]

    def prepare_link(self, attempt_id: str, token: str, *, now: float | None = None) -> dict | None:
        """Consume the URL once; no Neko access until verified owner confirmation."""
        now = time.time() if now is None else now
        if not isinstance(attempt_id, str) or not ATTEMPT.fullmatch(attempt_id) or not isinstance(token,str) or not TOKEN.fullmatch(token):
            return None
        browser_session = secrets.token_urlsafe(32)
        confirmation = secrets.token_hex(16)
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT a.token_hash,a.state,a.expires FROM attempts a JOIN link_bindings b ON b.attempt_id=a.id WHERE a.id=?", (attempt_id,)).fetchone()
            if not row or row[1] != "ISSUED" or row[2] <= now or not secrets.compare_digest(row[0],self.digest(token)):
                return None
            c.execute("UPDATE attempts SET state='PREPARED',browser_hash=? WHERE id=?", (self.digest(browser_session),attempt_id))
            c.execute("UPDATE link_bindings SET confirmation_hash=? WHERE attempt_id=?", (self.digest(confirmation),attempt_id))
            c.commit()
        return {"browser_session":browser_session,"confirmation_code":confirmation,"expires_at":row[2]}

    def confirm_link(self, tenant: str, confirmation: str, target_id: str, *, now: float | None = None) -> bool:
        """Only the existing verified MCP principal may activate its prepared browser."""
        now = time.time() if now is None else now
        if not TENANT.fullmatch(tenant) or not isinstance(confirmation,str) or not ATTEMPT.fullmatch(confirmation) or not TARGET.fullmatch(target_id):
            return False
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT a.id FROM attempts a JOIN link_bindings b ON b.attempt_id=a.id WHERE a.tenant=? AND a.state='PREPARED' AND a.expires>? AND b.confirmation_hash=? AND b.target_id=?", (tenant,now,self.digest(confirmation),target_id)).fetchone()
            if not row:
                return False
            c.execute("UPDATE attempts SET state='ACTIVE' WHERE id=?",(row[0],))
            c.execute("UPDATE link_bindings SET confirmation_hash=NULL WHERE attempt_id=?",(row[0],))
            c.commit()
        return True

    def validate_link(self, attempt_id: str, browser_session: str, *, now: float | None = None) -> dict | None:
        now = time.time() if now is None else now
        if not isinstance(attempt_id,str) or not ATTEMPT.fullmatch(attempt_id) or not isinstance(browser_session,str) or not TOKEN.fullmatch(browser_session):
            return None
        with self.db() as c:
            row = c.execute("SELECT a.tenant,b.target_id,a.expires,a.browser_hash FROM attempts a JOIN link_bindings b ON b.attempt_id=a.id WHERE a.id=? AND a.state='ACTIVE' AND a.expires>?", (attempt_id,now)).fetchone()
        if not row or not secrets.compare_digest(row[3] or "", self.digest(browser_session)):
            return None
        return {"tenant":row[0],"target_id":row[1],"expires_at":row[2]}
