from typing import Optional, Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.activity_manager import activity_manager
from app.core.instance_context import get_current_user_ctx
from app.core.security import get_current_user
from app.core.task_scheduler import task_scheduler

router = APIRouter(tags=["tasks"])


class TaskCreateRequest(BaseModel):
    name: str
    action: Literal["start", "stop", "restart", "command", "backup", "check_updates"]
    command: Optional[str] = ""
    pre_command: Optional[str] = ""
    pre_command_delay_seconds: Optional[int] = 0
    post_command: Optional[str] = ""
    backup_policy_id: Optional[str] = None
    schedule_type: Literal["interval", "cron", "once"] = "interval"
    interval_value: Optional[int] = 1
    interval_unit: Optional[Literal["minutes", "hours", "days"]] = "days"
    cron_expression: Optional[str] = "0 4 * * *"
    enabled: Optional[bool] = True


class TaskUpdateRequest(BaseModel):
    name: Optional[str] = None
    action: Optional[Literal["start", "stop", "restart", "command", "backup", "check_updates"]] = None
    command: Optional[str] = None
    pre_command: Optional[str] = None
    pre_command_delay_seconds: Optional[int] = None
    post_command: Optional[str] = None
    backup_policy_id: Optional[str] = None
    schedule_type: Optional[Literal["interval", "cron", "once"]] = None
    interval_value: Optional[int] = None
    interval_unit: Optional[Literal["minutes", "hours", "days"]] = None
    cron_expression: Optional[str] = None
    enabled: Optional[bool] = None


class TaskToggleRequest(BaseModel):
    enabled: Optional[bool] = None


@router.get("/api/tasks", dependencies=[Depends(get_current_user)])
async def list_tasks():
    return task_scheduler.list_tasks()


@router.post("/api/tasks", dependencies=[Depends(get_current_user)])
async def create_task(req: TaskCreateRequest):
    t = task_scheduler.create_task(req.model_dump())
    try:
        u = get_current_user_ctx() or {}
        activity_manager.log("tasks", "Tarea creada", f"{req.name} ({req.action})", user=str(u.get("username") or "admin"), status="success")
    except Exception:
        pass
    return t


@router.get("/api/tasks/{task_id}", dependencies=[Depends(get_current_user)])
async def get_task(task_id: str):
    t = task_scheduler.get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail="Tarea no encontrada")
    return t


@router.put("/api/tasks/{task_id}", dependencies=[Depends(get_current_user)])
async def update_task(task_id: str, req: TaskUpdateRequest):
    t = task_scheduler.update_task(task_id, req.model_dump(exclude_unset=True))
    if not t:
        raise HTTPException(status_code=404, detail="Tarea no encontrada")
    return t


@router.delete("/api/tasks/{task_id}", dependencies=[Depends(get_current_user)])
async def delete_task(task_id: str):
    existing = task_scheduler.get_task(task_id)
    success = task_scheduler.delete_task(task_id)
    if not success:
        raise HTTPException(status_code=404, detail="Tarea no encontrada")
    try:
        u = get_current_user_ctx() or {}
        tname = (existing or {}).get("name") or task_id
        activity_manager.log("tasks", "Tarea eliminada", f"{tname}", user=str(u.get("username") or "admin"), status="info")
    except Exception:
        pass
    return {"status": "deleted", "id": task_id}


@router.post("/api/tasks/{task_id}/toggle", dependencies=[Depends(get_current_user)])
async def toggle_task(task_id: str, req: Optional[TaskToggleRequest] = None):
    enabled = req.enabled if req else None
    t = task_scheduler.toggle_task(task_id, enabled)
    if not t:
        raise HTTPException(status_code=404, detail="Tarea no encontrada")
    return t


@router.post("/api/tasks/{task_id}/run", dependencies=[Depends(get_current_user)])
async def run_task(task_id: str):
    try:
        t = task_scheduler.get_task(task_id)
        res = await task_scheduler.run_task_now(task_id)
        try:
            u = get_current_user_ctx() or {}
            activity_manager.log("tasks", "Tarea ejecutada manualmente", str((t or {}).get("name") or task_id), user=str(u.get("username") or "admin"), status="success")
        except Exception:
            pass
        return res
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error ejecutando tarea: {str(e)}")

