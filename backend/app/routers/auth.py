import secrets as pysecrets
from datetime import timedelta
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from ..config import settings
from ..db import get_db
from ..models import Invitation, User, now
from ..security import (COOKIE, audit, check_password_rules, digest, end_sessions, hash_password, rate_limit, session_user, start_session, verify_password)

r = APIRouter(prefix="/api/auth")


def need_header(request: Request):
    if request.headers.get("x-app") != "medexam": raise HTTPException(403, "Request blocked.")


def client_ip(request: Request):
    return (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip()


def me(u: User):
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "must_change_password": u.must_change_password}


class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


@r.get("/status")
def status(db: Session = Depends(get_db)):
    return {"needs_setup": not db.scalar(select(User.id).where(User.role == "admin").limit(1))}


class Setup(Login):
    code: str = Field(max_length=200)
    name: str = Field(min_length=1, max_length=120)


@r.post("/setup", dependencies=[Depends(need_header)])
def setup(b: Setup, request: Request, response: Response, db: Session = Depends(get_db)):
    """Creates the first administrator. Works once, and only with the code from the server settings."""
    rate_limit("setup", 10, 900)
    db.execute(text("select pg_advisory_xact_lock(4201)"))
    if db.scalar(select(User.id).where(User.role == "admin").limit(1)): raise HTTPException(409, "Setup is already done. Please sign in.")
    if not settings().setup_code or not pysecrets.compare_digest(b.code.strip().encode(), settings().setup_code.encode()):
        raise HTTPException(403, "That setup code isn't right.")
    check_password_rules(b.password)
    email = b.email.strip().lower()
    if "@" not in email: raise HTTPException(422, "Enter a valid email address.")
    u = User(email=email, name=b.name.strip(), password_hash=hash_password(b.password), role="admin")
    db.add(u); db.flush(); audit(db, u, "admin.setup", "user", u.id)
    start_session(db, u, response); db.commit()
    return me(u)


@r.post("/login", dependencies=[Depends(need_header)])
def login(b: Login, request: Request, response: Response, db: Session = Depends(get_db)):
    email = b.email.strip().lower()
    rate_limit(f"login:{email}", 8, 600); rate_limit(f"ip:{client_ip(request)}", 40, 600)
    u = db.scalar(select(User).where(func.lower(User.email) == email))
    ok = verify_password(u.password_hash if u else None, b.password)
    if not ok or u.disabled:
        audit(db, u, "login.failed"); db.commit()
        raise HTTPException(401, "That email and password don't match an active account.")
    audit(db, u, "login"); start_session(db, u, response); db.commit()
    return me(u)


@r.post("/logout", dependencies=[Depends(need_header)])
def logout(response: Response, db: Session = Depends(get_db), mx_session: str | None = Cookie(None)):
    from ..models import LoginSession
    row = db.get(LoginSession, digest(mx_session)) if mx_session else None
    if row: db.delete(row); db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@r.get("/me")
def whoami(u: User = Depends(session_user)):
    return me(u)


class Change(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


@r.post("/password")
def change(b: Change, u: User = Depends(session_user), db: Session = Depends(get_db), mx_session: str | None = Cookie(None)):
    rate_limit(f"pw:{u.id}", 8, 600)
    if not verify_password(u.password_hash, b.current): raise HTTPException(403, "Your current password isn't right.")
    check_password_rules(b.new)
    if b.new == b.current: raise HTTPException(422, "Choose a password you haven't just used.")
    u.password_hash, u.must_change_password = hash_password(b.new), False
    end_sessions(db, u.id, keep=mx_session); audit(db, u, "password.changed"); db.commit()
    return me(u)


class Accept(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=200)


def find_invite(db, token, lock=False):
    q = select(Invitation).where(Invitation.token_hash == digest(token))
    i = db.scalar(q.with_for_update() if lock else q)
    if not i or i.state != "link created": raise HTTPException(410, "This invitation has expired or was already used. Ask for a new one.")
    return i


@r.post("/invite/check", dependencies=[Depends(need_header)])
def check(b: dict, request: Request, db: Session = Depends(get_db)):
    rate_limit(f"inv:{client_ip(request)}", 30, 600)
    u = db.get(User, find_invite(db, str(b.get("token", ""))[:200]).user_id)
    return {"name": u.name, "email": u.email}


@r.post("/invite/accept", dependencies=[Depends(need_header)])
def accept(b: Accept, request: Request, response: Response, db: Session = Depends(get_db)):
    rate_limit(f"inv:{client_ip(request)}", 30, 600)
    check_password_rules(b.password)
    i = find_invite(db, b.token, lock=True); u = db.get(User, i.user_id)
    if u.disabled: raise HTTPException(410, "This account is switched off.")
    u.password_hash, u.must_change_password, i.accepted_at = hash_password(b.password), False, now()
    end_sessions(db, u.id); audit(db, u, "invitation.accepted", "user", u.id)
    start_session(db, u, response); db.commit()
    return me(u)
