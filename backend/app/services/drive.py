"""Read-only Google Drive access through a service account. Credentials never leave the server."""
import json
import tempfile
import time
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


def account() -> dict | None:
    raw = settings().google_service_account_json.strip()
    if not raw: return None
    try:
        d = json.loads(raw)
        return d if d.get("client_email") and d.get("private_key") else None
    except ValueError:
        return None


class Drive:
    def __init__(self):
        info = account()
        if not info:
            raise DriveError("Google Drive isn't connected yet. Add the service account key to the server settings.")
        creds = service_account.Credentials.from_service_account_info(info, scopes=["https://www.googleapis.com/auth/drive.readonly"])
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
