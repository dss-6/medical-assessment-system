import hashlib
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Cookie, Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from .config import settings
from .db import get_db
from .models import AuditLog, LoginSession, User, now

COOKIE = "mx_session"
# 19 MiB keeps hashing within a 512 MB free instance while following OWASP's argon2id minimum.
_ph = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
_DUMMY = _ph.hash("not-a-real-password")


def hash_password(p: str) -> str:
    return _ph.hash(p)


def verify_password(h: str | None, p: str) -> bool:
    try:
        return _ph.verify(h or _DUMMY, p) and h is not None
    except (VerificationError, InvalidHashError):
        return False


def check_password_rules(p: str):
    if len(p) < 10:
        raise HTTPException(422, "Use at least 10 characters for the password.")
    if len(p) > 200:
        raise HTTPException(422, "That password is too long.")


def digest(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def start_session(db: Session, user: User, response):
    t, hours = new_token(), settings().session_hours
    db.execute(delete(LoginSession).where(LoginSession.expires_at < now()))
    db.add(LoginSession(token_hash=digest(t), user_id=user.id, expires_at=now() + timedelta(hours=hours)))
    response.set_cookie(COOKIE, t, max_age=hours * 3600, httponly=True, secure=settings().cookie_secure, samesite="lax", path="/")


def end_sessions(db: Session, user_id: int, keep: str | None = None):
    q = delete(LoginSession).where(LoginSession.user_id == user_id)
    if keep: q = q.where(LoginSession.token_hash != digest(keep))
    db.execute(q)


_hits: dict[str, deque] = defaultdict(deque)


def rate_limit(key: str, limit: int, seconds: int):
    t, d = time.monotonic(), _hits[key]
    while d and d[0] < t - seconds: d.popleft()
    if len(d) >= limit:
        raise HTTPException(429, "Too many tries. Wait a few minutes and try again.")
    d.append(t)
    if len(_hits) > 5000:
        for k in [k for k, v in _hits.items() if not v or v[-1] < t - 3600]: _hits.pop(k, None)


def session_user(request: Request, db: Session = Depends(get_db), mx_session: str | None = Cookie(None)) -> User:
    if request.method not in ("GET", "HEAD") and request.headers.get("x-app") != "medexam":
        raise HTTPException(403, "Request blocked.")
    row = db.get(LoginSession, digest(mx_session)) if mx_session else None
    u = db.get(User, row.user_id) if row and row.expires_at > now() else None
    if not u or u.disabled:
        raise HTTPException(401, "Please sign in.")
    return u


def current_user(u: User = Depends(session_user)) -> User:
    if u.must_change_password:
        raise HTTPException(403, "Change your temporary password first.")
    return u


def admin(u: User = Depends(current_user)) -> User:
    if u.role != "admin":
        raise HTTPException(403, "Only administrators can do this.")
    return u


def candidate(u: User = Depends(current_user)) -> User:
    return u


def audit(db: Session, user: User | None, action: str, entity: str | None = None, entity_id: int | None = None, **detail):
    db.add(AuditLog(user_id=user.id if user else None, action=action, entity=entity, entity_id=entity_id, detail=detail))
