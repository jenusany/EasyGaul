import os
import stat
import uuid
import asyncio
from io import BytesIO
from typing import Optional
from datetime import datetime, timedelta

import paramiko
from fastapi import FastAPI, HTTPException, UploadFile, File, Query, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

app = FastAPI(title="SFTP Web Client API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # In production, replace with your frontend domain
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory session store: session_id -> {sftp, transport, expires_at}
sessions: dict = {}

SESSION_TTL_MINUTES = 30


# ── Models ──────────────────────────────────────────────────────────────────

class ConnectRequest(BaseModel):
    hostname: str
    port: int = 22
    username: str
    password: str


class ConnectResponse(BaseModel):
    session_id: str
    message: str


class FileEntry(BaseModel):
    name: str
    path: str
    is_dir: bool
    size: int
    modified: str
    permissions: str


class RenameRequest(BaseModel):
    old_path: str
    new_path: str


class MkdirRequest(BaseModel):
    path: str


# ── Session helpers ──────────────────────────────────────────────────────────

def get_sftp(session_id: str = Query(..., alias="session_id")) -> paramiko.SFTPClient:
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=401, detail="Session not found. Please reconnect.")
    if datetime.utcnow() > session["expires_at"]:
        _close_session(session_id)
        raise HTTPException(status_code=401, detail="Session expired. Please reconnect.")
    # Refresh TTL on use
    session["expires_at"] = datetime.utcnow() + timedelta(minutes=SESSION_TTL_MINUTES)
    return session["sftp"]


def _close_session(session_id: str):
    session = sessions.pop(session_id, None)
    if session:
        try:
            session["sftp"].close()
        except Exception:
            pass
        try:
            session["transport"].close()
        except Exception:
            pass


# ── Endpoints ────────────────────────────────────────────────────────────────

@app.post("/connect", response_model=ConnectResponse)
def connect(req: ConnectRequest):
    """Open an SFTP connection and return a session token."""
    try:
        transport = paramiko.Transport((req.hostname, req.port))
        transport.connect(username=req.username, password=req.password)
        sftp = paramiko.SFTPClient.from_transport(transport)
    except paramiko.AuthenticationException:
        raise HTTPException(status_code=401, detail="Authentication failed. Check your credentials.")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Connection failed: {str(e)}")

    session_id = str(uuid.uuid4())
    sessions[session_id] = {
        "sftp": sftp,
        "transport": transport,
        "expires_at": datetime.utcnow() + timedelta(minutes=SESSION_TTL_MINUTES),
    }
    return ConnectResponse(session_id=session_id, message="Connected successfully.")


@app.delete("/disconnect")
def disconnect(sftp: paramiko.SFTPClient = Depends(get_sftp), session_id: str = Query(...)):
    _close_session(session_id)
    return {"message": "Disconnected."}


@app.get("/files", response_model=list[FileEntry])
def list_files(path: str = "/", sftp: paramiko.SFTPClient = Depends(get_sftp)):
    """List files and directories at the given remote path."""
    try:
        entries = sftp.listdir_attr(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Path not found: {path}")
    except PermissionError:
        raise HTTPException(status_code=403, detail=f"Permission denied: {path}")
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    result = []
    for entry in sorted(entries, key=lambda e: (not stat.S_ISDIR(e.st_mode), e.filename)):
        full_path = f"{path.rstrip('/')}/{entry.filename}"
        is_dir = stat.S_ISDIR(entry.st_mode)
        modified = datetime.fromtimestamp(entry.st_mtime).strftime("%Y-%m-%d %H:%M") if entry.st_mtime else "—"
        permissions = oct(entry.st_mode)[-4:] if entry.st_mode else "—"
        result.append(FileEntry(
            name=entry.filename,
            path=full_path,
            is_dir=is_dir,
            size=entry.st_size or 0,
            modified=modified,
            permissions=permissions,
        ))
    return result


@app.get("/download")
def download_file(path: str, sftp: paramiko.SFTPClient = Depends(get_sftp)):
    """Stream a remote file to the browser."""
    try:
        buf = BytesIO()
        sftp.getfo(path, buf)
        buf.seek(0)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found.")
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    filename = os.path.basename(path)
    return StreamingResponse(
        buf,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/upload")
async def upload_file(
    path: str = Query(...),
    file: UploadFile = File(...),
    sftp: paramiko.SFTPClient = Depends(get_sftp),
):
    """Upload a file to the given remote directory path."""
    remote_path = f"{path.rstrip('/')}/{file.filename}"
    try:
        contents = await file.read()
        buf = BytesIO(contents)
        sftp.putfo(buf, remote_path)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"message": f"Uploaded {file.filename} to {path}", "path": remote_path}


@app.delete("/file")
def delete_file(path: str, sftp: paramiko.SFTPClient = Depends(get_sftp)):
    """Delete a remote file or empty directory."""
    try:
        attr = sftp.stat(path)
        if stat.S_ISDIR(attr.st_mode):
            sftp.rmdir(path)
        else:
            sftp.remove(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found.")
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"message": f"Deleted {path}"}


@app.post("/rename")
def rename(req: RenameRequest, sftp: paramiko.SFTPClient = Depends(get_sftp)):
    """Rename or move a remote file or directory."""
    try:
        sftp.rename(req.old_path, req.new_path)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"message": f"Renamed to {req.new_path}"}


@app.post("/mkdir")
def make_directory(req: MkdirRequest, sftp: paramiko.SFTPClient = Depends(get_sftp)):
    """Create a remote directory."""
    try:
        sftp.mkdir(req.path)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"message": f"Created directory {req.path}"}


@app.get("/health")
def health():
    return {"status": "ok", "active_sessions": len(sessions)}
