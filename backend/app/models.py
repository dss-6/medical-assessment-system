from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from sqlalchemy import (Boolean, DateTime, ForeignKey, Index, Integer, BigInteger, LargeBinary, Numeric, String,
                        Text, UniqueConstraint)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .db import Base


def now() -> datetime:
    return datetime.now(timezone.utc)


TS = DateTime(timezone=True)


def fk(t, **k):
    return ForeignKey(t, **k)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[Optional[str]] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(20), default="candidate")
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(fk("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class Invitation(Base):
    __tablename__ = "invitations"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(fk("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(TS)
    accepted_at: Mapped[Optional[datetime]] = mapped_column(TS)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)

    @property
    def state(self):
        if self.accepted_at: return "accepted"
        if self.revoked_at: return "revoked"
        return "expired" if self.expires_at < now() else "link created"


class DriveRoot(Base):
    __tablename__ = "drive_roots"
    id: Mapped[int] = mapped_column(primary_key=True)
    folder_id: Mapped[str] = mapped_column(String(200), unique=True)
    name: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class SyncRun(Base):
    __tablename__ = "sync_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    root_id: Mapped[int] = mapped_column(fk("drive_roots.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(20), default="running")
    counts: Mapped[dict] = mapped_column(JSONB, default=dict)
    error: Mapped[Optional[str]] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(TS, default=now)
    finished_at: Mapped[Optional[datetime]] = mapped_column(TS)


class SourceFile(Base):
    __tablename__ = "source_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    root_id: Mapped[int] = mapped_column(fk("drive_roots.id", ondelete="RESTRICT"), index=True)
    drive_id: Mapped[str] = mapped_column(String(200), unique=True)
    name: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(Text, default="")
    parent_id: Mapped[Optional[str]] = mapped_column(String(200))
    mime: Mapped[str] = mapped_column(String(200))
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    modified_time: Mapped[Optional[str]] = mapped_column(String(40))
    version_hash: Mapped[str] = mapped_column(String(100), default="")
    web_url: Mapped[Optional[str]] = mapped_column(Text)
    # question_source: extracted for questions. reference: listed only, never turned into questions.
    role: Mapped[str] = mapped_column(String(20), default="reference")
    source_type: Mapped[str] = mapped_column(String(40), default="other")
    rights_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    error: Mapped[Optional[str]] = mapped_column(Text)
    extracted_hash: Mapped[Optional[str]] = mapped_column(String(100))
    pages_total: Mapped[int] = mapped_column(Integer, default=0)
    pages_done: Mapped[int] = mapped_column(Integer, default=0)
    exam_hint: Mapped[Optional[str]] = mapped_column(String(20))
    subject_hint: Mapped[Optional[str]] = mapped_column(String(60))
    synced_at: Mapped[datetime] = mapped_column(TS, default=now)


class SourceFileVersion(Base):
    __tablename__ = "source_file_versions"
    __table_args__ = (UniqueConstraint("file_id", "version_hash"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(fk("source_files.id", ondelete="CASCADE"))
    version_hash: Mapped[str] = mapped_column(String(100))
    modified_time: Mapped[Optional[str]] = mapped_column(String(40))
    seen_at: Mapped[datetime] = mapped_column(TS, default=now)


class ExtractionIssue(Base):
    __tablename__ = "extraction_issues"
    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(fk("source_files.id", ondelete="CASCADE"), index=True)
    page: Mapped[Optional[int]] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))
    key: Mapped[str] = mapped_column(String(120), index=True)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    error: Mapped[Optional[str]] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(TS)
    finished_at: Mapped[Optional[datetime]] = mapped_column(TS)


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (Index("ix_q_pool", "exam", "status", "subject"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(fk("source_files.id", ondelete="RESTRICT"), index=True)
    file_version: Mapped[str] = mapped_column(String(100), default="")
    source_number: Mapped[Optional[int]] = mapped_column(Integer)
    page_start: Mapped[int] = mapped_column(Integer, default=1)
    page_end: Mapped[int] = mapped_column(Integer, default=1)
    locator: Mapped[dict] = mapped_column(JSONB, default=dict)
    stem: Mapped[str] = mapped_column(Text)
    explanation: Mapped[Optional[str]] = mapped_column(Text)
    source_answer: Mapped[Optional[str]] = mapped_column(Text)          # exactly as printed
    answer: Mapped[Optional[str]] = mapped_column(String(1))            # approved key, by option label
    answer_origin: Mapped[str] = mapped_column(String(20), default="missing")  # source | source_text | admin | missing
    exam: Mapped[Optional[str]] = mapped_column(String(20))
    exam_session: Mapped[Optional[str]] = mapped_column(String(40))
    exam_year: Mapped[Optional[int]] = mapped_column(Integer)
    subject: Mapped[Optional[str]] = mapped_column(String(60))
    subject_origin: Mapped[Optional[str]] = mapped_column(String(20))   # source | suggested | admin
    system: Mapped[Optional[str]] = mapped_column(String(80))
    topic: Mapped[Optional[str]] = mapped_column(String(160))
    difficulty: Mapped[Optional[str]] = mapped_column(String(10))
    is_case: Mapped[bool] = mapped_column(Boolean, default=False)
    needs_image: Mapped[bool] = mapped_column(Boolean, default=False)
    flags: Mapped[list] = mapped_column(JSONB, default=list)
    confidence: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    excluded: Mapped[bool] = mapped_column(Boolean, default=False)
    fingerprint: Mapped[str] = mapped_column(String(64), default="", index=True)
    dup_group: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    options: Mapped[list["QuestionOption"]] = relationship(order_by="QuestionOption.position", cascade="all, delete-orphan")
    media: Mapped[list["QuestionMedia"]] = relationship(order_by="QuestionMedia.position", cascade="all, delete-orphan")
    file: Mapped[SourceFile] = relationship()


class QuestionOption(Base):
    __tablename__ = "question_options"
    __table_args__ = (UniqueConstraint("question_id", "label"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    question_id: Mapped[int] = mapped_column(fk("questions.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(String(1))
    source_label: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(Text)


class MediaBlob(Base):
    __tablename__ = "media_blobs"
    sha: Mapped[str] = mapped_column(String(64), primary_key=True)
    mime: Mapped[str] = mapped_column(String(40))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class QuestionMedia(Base):
    __tablename__ = "question_media"
    id: Mapped[int] = mapped_column(primary_key=True)
    question_id: Mapped[int] = mapped_column(fk("questions.id", ondelete="CASCADE"), index=True)
    sha: Mapped[str] = mapped_column(fk("media_blobs.sha"))
    position: Mapped[int] = mapped_column(Integer, default=0)
    role: Mapped[str] = mapped_column(String(12), default="stem")  # stem | explanation
    page: Mapped[int] = mapped_column(Integer, default=1)


class QuestionChange(Base):
    __tablename__ = "question_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    question_id: Mapped[int] = mapped_column(fk("questions.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(fk("users.id"))
    field: Mapped[str] = mapped_column(String(40))
    old: Mapped[Optional[str]] = mapped_column(Text)
    new: Mapped[Optional[str]] = mapped_column(Text)
    reason: Mapped[Optional[str]] = mapped_column(Text)
    evidence: Mapped[Optional[str]] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(TS, default=now)


class ExamPattern(Base):
    __tablename__ = "exam_patterns"
    __table_args__ = (UniqueConstraint("exam", "session", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    exam: Mapped[str] = mapped_column(String(20))
    session: Mapped[str] = mapped_column(String(60))
    version: Mapped[int] = mapped_column(Integer, default=1)
    parts: Mapped[list] = mapped_column(JSONB)      # [{name, break_after, sections:[{name, questions, minutes}]}]
    option_count: Mapped[int] = mapped_column(Integer, default=4)
    mark_correct: Mapped[Decimal] = mapped_column(Numeric(8, 4))
    mark_wrong: Mapped[Decimal] = mapped_column(Numeric(8, 4))
    pass_marks: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 2))
    blueprint: Mapped[dict] = mapped_column(JSONB, default=dict)
    reference_url: Mapped[Optional[str]] = mapped_column(Text)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)

    @property
    def total(self):
        return sum(s["questions"] for p in self.parts for s in p["sections"])


class Paper(Base):
    __tablename__ = "papers"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    exam: Mapped[str] = mapped_column(String(20))
    pattern_id: Mapped[int] = mapped_column(fk("exam_patterns.id"))
    paper_number: Mapped[Optional[int]] = mapped_column(Integer)
    full_length: Mapped[bool] = mapped_column(Boolean, default=True)
    parts: Mapped[list] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    version: Mapped[int] = mapped_column(Integer, default=1)
    manifest: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[int] = mapped_column(fk("users.id"))
    approved_by: Mapped[Optional[int]] = mapped_column(fk("users.id"))
    approved_at: Mapped[Optional[datetime]] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    pattern: Mapped[ExamPattern] = relationship()


class PaperQuestion(Base):
    __tablename__ = "paper_questions"
    __table_args__ = (UniqueConstraint("paper_id", "question_id"), UniqueConstraint("paper_id", "position"))
    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(fk("papers.id", ondelete="CASCADE"), index=True)
    question_id: Mapped[int] = mapped_column(fk("questions.id", ondelete="RESTRICT"), index=True)
    section: Mapped[int] = mapped_column(Integer)   # running index across all parts
    position: Mapped[int] = mapped_column(Integer)  # 1..N across the paper
    snapshot: Mapped[Optional[dict]] = mapped_column(JSONB)  # frozen at approval
    question: Mapped[Question] = relationship()


class GenerationRun(Base):
    __tablename__ = "generation_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(fk("users.id"))
    request: Mapped[dict] = mapped_column(JSONB)
    outcome: Mapped[str] = mapped_column(String(20))
    report: Mapped[dict] = mapped_column(JSONB)
    paper_id: Mapped[Optional[int]] = mapped_column(fk("papers.id", ondelete="SET NULL"))
    at: Mapped[datetime] = mapped_column(TS, default=now)


class MockTest(Base):
    __tablename__ = "mock_tests"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    paper_id: Mapped[int] = mapped_column(fk("papers.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(20), default="published")  # published | paused | closed | archived
    opens_at: Mapped[datetime] = mapped_column(TS)
    closes_at: Mapped[datetime] = mapped_column(TS)
    max_attempts: Mapped[int] = mapped_column(Integer, default=1)
    strict_timing: Mapped[bool] = mapped_column(Boolean, default=True)
    release_policy: Mapped[str] = mapped_column(String(20), default="immediate")  # immediate | after_close | manual
    review_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    released_at: Mapped[Optional[datetime]] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    paper: Mapped[Paper] = relationship()


class Assignment(Base):
    __tablename__ = "assignments"
    __table_args__ = (UniqueConstraint("test_id", "user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    test_id: Mapped[int] = mapped_column(fk("mock_tests.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(fk("users.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(TS, default=now)


class Attempt(Base):
    __tablename__ = "attempts"
    __table_args__ = (UniqueConstraint("test_id", "user_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    test_id: Mapped[int] = mapped_column(fk("mock_tests.id", ondelete="RESTRICT"), index=True)
    user_id: Mapped[int] = mapped_column(fk("users.id", ondelete="RESTRICT"), index=True)
    paper_id: Mapped[int] = mapped_column(fk("papers.id", ondelete="RESTRICT"))
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="in_progress", index=True)
    started_at: Mapped[datetime] = mapped_column(TS, default=now)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(TS)
    submit_reason: Mapped[Optional[str]] = mapped_column(String(20))
    score: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 4))
    max_score: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 4))
    correct: Mapped[Optional[int]] = mapped_column(Integer)
    wrong: Mapped[Optional[int]] = mapped_column(Integer)
    blank: Mapped[Optional[int]] = mapped_column(Integer)
    scoring: Mapped[Optional[dict]] = mapped_column(JSONB)
    test: Mapped[MockTest] = relationship()
    user: Mapped[User] = relationship()


class AttemptSection(Base):
    __tablename__ = "attempt_sections"
    __table_args__ = (UniqueConstraint("attempt_id", "section"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    attempt_id: Mapped[int] = mapped_column(fk("attempts.id", ondelete="CASCADE"), index=True)
    section: Mapped[int] = mapped_column(Integer)
    part: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)
    opens_at: Mapped[datetime] = mapped_column(TS)
    closes_at: Mapped[datetime] = mapped_column(TS)


class Response(Base):
    __tablename__ = "responses"
    __table_args__ = (UniqueConstraint("attempt_id", "pq_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    attempt_id: Mapped[int] = mapped_column(fk("attempts.id", ondelete="CASCADE"), index=True)
    pq_id: Mapped[int] = mapped_column(fk("paper_questions.id", ondelete="RESTRICT"))
    selected: Mapped[Optional[str]] = mapped_column(String(1))
    first_selected: Mapped[Optional[str]] = mapped_column(String(1))
    review: Mapped[bool] = mapped_column(Boolean, default=False)
    guess: Mapped[bool] = mapped_column(Boolean, default=False)
    visited: Mapped[bool] = mapped_column(Boolean, default=False)
    seconds: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)


class ResponseEvent(Base):
    __tablename__ = "response_events"
    __table_args__ = (UniqueConstraint("attempt_id", "client_id"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attempt_id: Mapped[int] = mapped_column(fk("attempts.id", ondelete="CASCADE"), index=True)
    pq_id: Mapped[Optional[int]] = mapped_column(fk("paper_questions.id", ondelete="RESTRICT"))
    client_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(20))
    value: Mapped[Optional[str]] = mapped_column(String(40))
    at: Mapped[datetime] = mapped_column(TS, default=now)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(fk("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(60), index=True)
    entity: Mapped[Optional[str]] = mapped_column(String(40))
    entity_id: Mapped[Optional[int]] = mapped_column(Integer)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    at: Mapped[datetime] = mapped_column(TS, default=now, index=True)
