"""Read-only Google Drive access through a service account. Credentials never leave the server."""
import base64
import json
import os
import tempfile
import time
from pathlib import Path
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account
from ..config import settings

API = "https://www.googleapis.com/drive/v3"
FOLDER = "application/vnd.google-apps.folder"
FIELDS = "id,name,mimeType,size,md5Checksum,modifiedTime,webViewLink,parents,trashed"
EXPORT = {
    "application/vnd.google-apps.document": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.google-apps.presentation": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.google-apps.spreadsheet": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


class DriveError(Exception):
    pass


SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
SECRET_DIR = Path("/etc/secrets")  # where Render puts secret files
NAME = "GOOGLE_SERVICE_ACCOUNT_JSON"


def _parse(raw: str) -> tuple[dict | None, str]:
    """Returns (key, "") or (None, what is wrong). Messages never include any of the value."""
    raw = raw.strip().lstrip("\ufeff").strip()
    if len(raw) > 1 and raw[0] == raw[-1] and raw[0] in "'\"" and raw[1:-1].strip().startswith("{"): raw = raw[1:-1].strip()
    if raw and not raw.startswith("{"):
        try: raw = base64.b64decode("".join(raw.split()), validate=True).decode().strip()
        except ValueError: pass
    if not raw: return None, "it is empty"
    if not raw.startswith("{"): return None, "it isn't the contents of the key file. The value must start with { and end with }"
    try:
        d = json.loads(raw, strict=False)
    except ValueError:
        return None, "it is incomplete or was changed while copying. Copy the whole file again, from { to }"
    if not isinstance(d, dict): return None, "it isn't a service account key"
    if "installed" in d or "web" in d: return None, "it is an OAuth client file, not a service account key. Create the key under Service Accounts, Keys"
    if d.get("type") != "service_account" or not d.get("client_email") or not d.get("private_key"):
        return None, "it isn't a service account key, or parts of it are missing"
    d["private_key"] = d["private_key"].replace("\\n", "\n")
    try:
        service_account.Credentials.from_service_account_info(d, scopes=SCOPES)
    except (ValueError, GoogleAuthError):
        return None, "its private key is damaged. Create a new JSON key and copy the whole file"
    return d, ""


def load_key() -> tuple[dict | None, str]:
    """Finds the key in the named setting, a secret file, or a setting saved under another name."""
    named = settings().google_service_account_json
    if named.strip():
        d, why = _parse(named)
        return (d, "") if d else (None, f"{NAME} is set, but {why}.")
    problem = ""
    try:
        files = sorted(f for f in SECRET_DIR.iterdir() if f.is_file()) if SECRET_DIR.is_dir() else []
    except OSError:
        files = []
    for f in files:
        try: text = f.read_text()
        except (OSError, UnicodeDecodeError): problem = f"The server can't read the secret file {f.name}."; continue
        d, why = _parse(text)
        if d: return d, ""
        if f.suffix == ".json" or "private_key" in text or f.name.startswith(NAME): problem = f"The secret file {f.name} was found, but {why}."
    for k, v in os.environ.items():
        if "service_account" in v and "private_key" in v:
            d, why = _parse(v)
            if d: return d, ""
            problem = f"A key was found in {k}, but {why}."
    return None, problem or f"The server can't see any key. Check that {NAME} is in the environment group, and that the group is linked to this server."


def account() -> dict | None:
    return load_key()[0]


class Drive:
    def __init__(self):
        info, problem = load_key()
        if not info:
            raise DriveError(f"Google Drive isn't connected yet. {problem}")
        creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
        self.s = AuthorizedSession(creds)

    def _get(self, url, params=None, stream=False):
        for n in range(5):
            try:
                r = self.s.get(url, params=params, timeout=90, stream=stream)
            except (GoogleAuthError, OSError) as e:
                if n == 4: raise DriveError(f"Google Drive could not be reached ({type(e).__name__}).")
                time.sleep(2 ** n); continue
            if r.status_code in (429, 500, 502, 503, 504) or (r.status_code == 403 and "rateLimit" in r.text[:2000]):
                time.sleep(2 ** n); continue
            if r.status_code == 404:
                raise DriveError("Google Drive can't find that item. Check that it's shared with the app's service account.")
            if not r.ok:
                raise DriveError(f"Google Drive returned an error ({r.status_code}).")
            return r
        raise DriveError("Google Drive is busy. Try again in a few minutes.")

    def meta(self, file_id):
        return self._get(f"{API}/files/{file_id}", {"fields": FIELDS, "supportsAllDrives": "true"}).json()

    def walk(self, root_id, beat=lambda: None):
        """Every file under the folder, with its path. Follows all result pages and nested folders."""
        todo, seen = [(root_id, "")], set()
        while todo:
            fid, path = todo.pop()
            if fid in seen: continue
            seen.add(fid); token = None
            while True:
                beat()
                p = {"q": f"'{fid}' in parents and trashed=false", "fields": f"nextPageToken,files({FIELDS})", "pageSize": 1000,
                     "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
                if token: p["pageToken"] = token
                d = self._get(f"{API}/files", p).json()
                for f in d.get("files", []):
                    if f["mimeType"] == FOLDER: todo.append((f["id"], f"{path}/{f['name'].strip()}"))
                    else: yield f, path or "/"
                token = d.get("nextPageToken")
                if not token: break

    def download(self, file_id, mime, beat=lambda: None):
        url, params = f"{API}/files/{file_id}", {"alt": "media", "supportsAllDrives": "true"}
        if mime in EXPORT: url, params = url + "/export", {"mimeType": EXPORT[mime]}
        r = self._get(url, params, stream=True)
        out = tempfile.NamedTemporaryFile(prefix="mx_", delete=False)
        with out:
            for chunk in r.iter_content(1 << 20):
                out.write(chunk); beat()
        return out.name
