import base64, json
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from app.services import drive


@pytest.fixture(scope="module")
def key():
    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    return {"type": "service_account", "client_email": "x@y.iam.gserviceaccount.com", "private_key": pem, "token_uri": "https://oauth2.googleapis.com/token"}


@pytest.fixture
def named(monkeypatch, tmp_path):
    monkeypatch.setattr(drive, "SECRET_DIR", tmp_path)
    def use(v): monkeypatch.setattr(drive.settings(), "google_service_account_json", v)
    use(""); return use


def test_accepts_common_ways_of_pasting(key, named):
    raw = json.dumps(key, indent=2)
    for v in (raw, "\ufeff" + raw, f"'{raw}'", base64.b64encode(raw.encode()).decode(), raw.replace("\\n", "\n"), raw.replace("\\n", "\\\\n")):
        named(v); assert drive.load_key()[0]["client_email"] == key["client_email"]


def test_says_what_is_wrong_without_showing_the_key(key, named):
    raw = json.dumps(key)
    for v, part in ((raw[:-40], "incomplete"), ("x@y.iam.gserviceaccount.com", "must start with {"), ('{"installed": {}}', "OAuth"), (json.dumps({**key, "private_key": "abc"}), "damaged")):
        named(v); d, why = drive.load_key()
        assert d is None and part in why and "BEGIN" not in why and "x@y" not in why


def test_finds_secret_file_or_other_name(key, named, tmp_path, monkeypatch):
    assert "can't see any key" in drive.load_key()[1]
    (tmp_path / "project-123.json").write_text(json.dumps(key)); assert drive.account()
    (tmp_path / "project-123.json").unlink(); assert not drive.account()
    monkeypatch.setenv("GOOGLE_KEY", json.dumps(key)); assert drive.account()
