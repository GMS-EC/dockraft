import asyncio
import logging
import os
import secrets
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.core.instance_context import get_current_instance_id, instance_scope
from app.core.security import get_current_user
from app.core.file_manager import file_manager

router = APIRouter(tags=["files"])
logger = logging.getLogger("dockraft.files")

_FILE_JOBS_LOCK = threading.Lock()
_FILE_ARCHIVE_JOBS: Dict[str, Dict[str, Any]] = {}


def _set_file_job(instance_id: str, **updates: Any) -> Dict[str, Any]:
    with _FILE_JOBS_LOCK:
        cur = dict(_FILE_ARCHIVE_JOBS.get(instance_id) or {})
        cur.update(updates)
        cur["updated_at"] = time.time()
        _FILE_ARCHIVE_JOBS[instance_id] = cur
        return dict(cur)


def _get_file_job(instance_id: str) -> Dict[str, Any]:
    with _FILE_JOBS_LOCK:
        st = _FILE_ARCHIVE_JOBS.get(instance_id)
        if not st:
            return {
                "is_running": False,
                "job_id": None,
                "op": None,
                "stage": "idle",
                "percent": 0,
                "files_done": 0,
                "total_files": 0,
                "bytes_done": 0,
                "total_bytes": 0,
                "archive_name": "",
                "message": "",
                "error": None,
            }
        return dict(st)


def _start_file_archive_job(op: str, target_label: str, worker_fn: Callable[[Callable[..., None]], Dict[str, Any]]) -> Dict[str, Any]:
    inst_id = get_current_instance_id()
    cur = _get_file_job(inst_id)
    if cur.get("is_running"):
        raise HTTPException(status_code=409, detail="Ya hay una operación de compresión/extracción en curso.")

    job_id = f"fjob_{secrets.token_hex(6)}"
    _set_file_job(
        inst_id,
        is_running=True,
        job_id=job_id,
        op=op,
        stage="running",
        percent=2,
        files_done=0,
        total_files=0,
        bytes_done=0,
        total_bytes=0,
        archive_name=target_label,
        message="",
        error=None,
    )

    def _on_progress(files_done: int, total_files: int, bytes_done: int, total_bytes: int) -> None:
        ratio = (bytes_done / total_bytes) if total_bytes > 0 else (files_done / max(1, total_files))
        pct = min(98, max(3, int(3 + ratio * 95)))
        _set_file_job(
            inst_id,
            job_id=job_id,
            stage="running",
            percent=pct,
            files_done=files_done,
            total_files=total_files,
            bytes_done=bytes_done,
            total_bytes=total_bytes,
        )

    def _scoped() -> None:
        with instance_scope(inst_id):
            try:
                res = worker_fn(_on_progress)
                _set_file_job(
                    inst_id,
                    is_running=False,
                    job_id=job_id,
                    stage="completed",
                    percent=100,
                    archive_name=str(res.get("archive_name") or target_label),
                    message="ok",
                    error=None,
                )
            except HTTPException as he:
                logger.warning("[FileJob:%s] %s failed: %s", inst_id, op, he.detail)
                _set_file_job(
                    inst_id,
                    is_running=False,
                    job_id=job_id,
                    stage="error",
                    error=str(he.detail),
                    message=str(he.detail),
                )
            except Exception as exc:
                logger.exception("[FileJob:%s] %s crashed unexpectedly", inst_id, op)
                _set_file_job(
                    inst_id,
                    is_running=False,
                    job_id=job_id,
                    stage="error",
                    error=str(exc),
                    message=str(exc),
                )

    threading.Thread(target=_scoped, name=f"dockraft-filejob-{inst_id}", daemon=True).start()
    return {"status": "started", "job_id": job_id, "op": op}


class FileSaveRequest(BaseModel):
    path: str
    content: str


class FolderCreateRequest(BaseModel):
    path: str


class UnzipRequest(BaseModel):
    path: str
    target_dir: str = ""
    background: bool = False


class FileRenameRequest(BaseModel):
    path: str
    new_name: str


class FileDuplicateRequest(BaseModel):
    path: str


class FileCompressRequest(BaseModel):
    path: str
    background: bool = False


class FileCreateRequest(BaseModel):
    path: str


class BulkDeleteRequest(BaseModel):
    paths: List[str]


class BulkCompressRequest(BaseModel):
    paths: List[str]
    target_dir: Optional[str] = ""
    archive_name: Optional[str] = ""
    background: bool = False


@router.get("/api/files/list", dependencies=[Depends(get_current_user)])
async def file_list(path: str = Query("")):
    return await asyncio.to_thread(file_manager.list_directory, path)


@router.get("/api/files/content", dependencies=[Depends(get_current_user)])
async def file_content(path: str = Query(...)):
    return await asyncio.to_thread(file_manager.read_file, path)


@router.post("/api/files/save", dependencies=[Depends(get_current_user)])
async def file_save(req: FileSaveRequest):
    return await asyncio.to_thread(file_manager.write_file, req.path, req.content)


@router.post("/api/files/folder", dependencies=[Depends(get_current_user)])
async def file_folder(req: FolderCreateRequest):
    return await asyncio.to_thread(file_manager.create_folder, req.path)


@router.delete("/api/files/delete", dependencies=[Depends(get_current_user)])
async def file_delete(path: str = Query(...)):
    return await asyncio.to_thread(file_manager.delete_item, path)


@router.post("/api/files/upload", dependencies=[Depends(get_current_user)])
async def file_upload(path: str = Form(""), file: UploadFile = File(...)):
    return await file_manager.save_upload(path, file)


@router.post("/api/files/upload/chunk", dependencies=[Depends(get_current_user)])
async def file_upload_chunk(
    path: str = Form(""),
    upload_id: str = Form(...),
    filename: str = Form(...),
    chunk_index: int = Form(...),
    total_chunks: int = Form(...),
    total_size: int = Form(0),
    chunk_offset: Optional[int] = Form(None),
    file: UploadFile = File(...),
):
    return await file_manager.save_upload_chunk(
        path, upload_id, filename, chunk_index, total_chunks, total_size, file, chunk_offset=chunk_offset
    )


@router.delete("/api/files/upload/chunk", dependencies=[Depends(get_current_user)])
async def file_upload_chunk_cancel(path: str = Query(""), upload_id: str = Query(...)):
    return await asyncio.to_thread(file_manager.cancel_upload_chunk, path, upload_id)


@router.get("/api/files/jobs/status", dependencies=[Depends(get_current_user)])
async def file_jobs_status():
    return _get_file_job(get_current_instance_id())


@router.post("/api/files/unzip", dependencies=[Depends(get_current_user)])
async def file_unzip(req: UnzipRequest):
    if req.background:
        return _start_file_archive_job(
            "unzip",
            Path(req.path).name,
            lambda cb: file_manager.extract_zip(req.path, req.target_dir, progress_callback=cb),
        )
    return await asyncio.to_thread(file_manager.extract_zip, req.path, req.target_dir)


def _cleanup_temp_zip(tmp_path: str) -> None:
    try:
        os.unlink(tmp_path)
    except OSError:
        pass


def _build_folder_zip(folder_path: Path) -> str:
    root_resolved = folder_path.resolve()
    fd, tmp_path = tempfile.mkstemp(prefix="dockraft_dl_", suffix=".zip")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
                cur_dir = Path(dirpath)
                # Skip symlinked subdirectories that escape root_resolved
                dirnames[:] = [
                    d for d in dirnames
                    if not (cur_dir / d).is_symlink()
                    and (cur_dir / d).resolve().is_relative_to(root_resolved)
                ]
                rel_dir = cur_dir.relative_to(root_resolved)
                if not filenames and not dirnames and rel_dir != Path("."):
                    zf.writestr(f"{rel_dir.as_posix().rstrip('/')}/", b"")
                for fname in filenames:
                    fpath = cur_dir / fname
                    if fpath.is_symlink():
                        continue
                    try:
                        resolved_file = fpath.resolve()
                    except OSError:
                        continue
                    if not resolved_file.is_relative_to(root_resolved) or not resolved_file.is_file():
                        continue
                    arcname = (rel_dir / fname).as_posix()
                    zf.write(str(resolved_file), arcname=arcname)
        return tmp_path
    except Exception:
        _cleanup_temp_zip(tmp_path)
        raise


@router.get("/api/files/download", dependencies=[Depends(get_current_user)])
async def file_download(path: str = Query(...)):
    safe_path = file_manager._resolve_safe_path(path)
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    if safe_path.is_dir():
        tmp_zip = await asyncio.to_thread(_build_folder_zip, safe_path)
        return FileResponse(
            tmp_zip,
            filename=f"{safe_path.name}.zip",
            media_type="application/zip",
            background=BackgroundTask(_cleanup_temp_zip, tmp_zip),
        )
    if not safe_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        str(safe_path),
        filename=safe_path.name,
        media_type="application/octet-stream"
    )


@router.post("/api/files/rename", dependencies=[Depends(get_current_user)])
async def file_rename(req: FileRenameRequest):
    return await asyncio.to_thread(file_manager.rename_item, req.path, req.new_name)


@router.post("/api/files/duplicate", dependencies=[Depends(get_current_user)])
async def file_duplicate(req: FileDuplicateRequest):
    return await asyncio.to_thread(file_manager.duplicate_item, req.path)


@router.post("/api/files/compress", dependencies=[Depends(get_current_user)])
async def file_compress(req: FileCompressRequest):
    if req.background:
        return _start_file_archive_job(
            "compress",
            Path(req.path).name,
            lambda cb: file_manager.compress_item(req.path, progress_callback=cb),
        )
    return await asyncio.to_thread(file_manager.compress_item, req.path)


@router.post("/api/files/create", dependencies=[Depends(get_current_user)])
async def file_create(req: FileCreateRequest):
    return await asyncio.to_thread(file_manager.create_file, req.path)


@router.post("/api/files/bulk-delete", dependencies=[Depends(get_current_user)])
async def file_bulk_delete(req: BulkDeleteRequest):
    return await asyncio.to_thread(file_manager.bulk_delete, req.paths)


@router.post("/api/files/bulk-compress", dependencies=[Depends(get_current_user)])
async def file_bulk_compress(req: BulkCompressRequest):
    if req.background:
        return _start_file_archive_job(
            "bulk-compress",
            (req.archive_name or "archive.zip").strip() or "archive.zip",
            lambda cb: file_manager.bulk_compress(
                req.paths, req.target_dir or "", req.archive_name or "", progress_callback=cb
            ),
        )
    return await asyncio.to_thread(file_manager.bulk_compress, req.paths, req.target_dir or "", req.archive_name or "")

