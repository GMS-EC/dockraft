"""Automated billing lifecycle manager: reminders, auto-suspension, pre-deletion warning, and auto-deletion."""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

from app.config import settings
from app.core import admin_notifications, mailer
from app.core.database import db
from app.core.instance_context import instance_scope
from app.core.instance_registry import instance_registry

logger = logging.getLogger("dockraft.billing_lifecycle")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class BillingLifecycleManager:
    """Runs periodic checks over recurring instances to notify, suspend, warn, and clean up expired servers."""

    CHECK_INTERVAL_SECONDS = 900  # 15 minutes
    INITIAL_DELAY_SECONDS = 10

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._lock = asyncio.Lock()

    def start(self) -> None:
        if self._running:
            return
        try:
            loop = asyncio.get_running_loop()
            self._running = True
            self._task = loop.create_task(self._loop(), name="dockraft-billing-lifecycle")
        except RuntimeError:
            pass

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def _loop(self) -> None:
        try:
            await asyncio.sleep(self.INITIAL_DELAY_SECONDS)
            while self._running:
                try:
                    await self.run_check()
                except Exception as exc:
                    logger.warning("[BillingLifecycle] Periodic check failed: %s", exc)
                await asyncio.sleep(self.CHECK_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            return

    def clear_instance_state(self, instance_id: str) -> None:
        state = db.get_billing_lifecycle_state()
        if instance_id in state:
            state.pop(instance_id, None)
            db.save_billing_lifecycle_state(state)

    async def _notify_both(
        self,
        *,
        stage: str,
        smtp_cfg: Dict[str, Any],
        owner: Optional[Dict[str, Any]],
        inst: Dict[str, Any],
        due_str: str,
        delete_str: str,
        days_remaining: int,
        tg_title: str,
        tg_message: str,
    ) -> None:
        owner_email = (owner.get("email") or "").strip() if owner else ""
        if owner and owner_email and smtp_cfg.get("enabled") and smtp_cfg.get("host"):
            try:
                await mailer.send_billing_lifecycle_email(
                    smtp_cfg,
                    stage=stage,
                    to_addr=owner_email,
                    username=owner.get("username") or "",
                    full_name=owner.get("full_name") or "",
                    server_name=inst.get("name") or inst["id"],
                    plan_name=inst.get("plan_name") or "",
                    billing_cycle=inst.get("billing_cycle") or "monthly",
                    billing_amount=float(inst.get("billing_amount") or 0.0),
                    billing_currency=inst.get("billing_currency") or "USD",
                    due_date=due_str,
                    delete_date=delete_str,
                    days_remaining=days_remaining,
                )
            except Exception as exc:
                logger.warning("[BillingLifecycle] Client email failed (%s, %s): %s", inst["id"], stage, exc)

        fields = [
            {"name": "Servidor", "value": inst.get("name") or inst["id"]},
            {"name": "Cliente", "value": (owner.get("full_name") or owner.get("username")) if owner else str(inst.get("owner_id", ""))},
            {"name": "Plan", "value": inst.get("plan_name") or "Personalizado"},
            {"name": "Monto", "value": f"{float(inst.get('billing_amount') or 0.0):.2f} {inst.get('billing_currency') or 'USD'}"},
            {"name": "Vencimiento", "value": due_str},
        ]
        if delete_str:
            fields.append({"name": "Eliminación programada", "value": delete_str})
        await admin_notifications.notify_admin_telegram("expirations", tg_title, tg_message, fields=fields)

    async def _delete_expired_instance(self, inst: Dict[str, Any]) -> None:
        inst_id = inst["id"]
        rt = instance_registry.get(inst_id)
        try:
            with instance_scope(inst_id):
                if rt.process_manager.get_status() != "OFFLINE":
                    await rt.process_manager.stop_server()
        except Exception:
            pass

        instance_registry.remove(inst_id)
        db.delete_instance(inst_id)
        if inst_id == "default":
            db.set_meta("default_instance_deleted", "1")

        instances_root = settings.instances_dir.resolve()
        backups_root = settings._default_backups_dir.resolve()
        for path_str in (inst.get("data_dir"), inst.get("backups_dir")):
            if path_str:
                p = Path(path_str).resolve()
                if p.exists() and (
                    (p != instances_root and instances_root in p.parents)
                    or (p != backups_root and backups_root in p.parents)
                ):
                    shutil.rmtree(p, ignore_errors=True)
        inst_parent = (settings.instances_dir / inst_id).resolve()
        if inst_parent.exists() and inst_parent.parent == instances_root:
            shutil.rmtree(inst_parent, ignore_errors=True)

    async def run_check(self, today: Optional[date] = None) -> Dict[str, int]:
        """Evaluates all recurring client instances and executes reminders, suspension, warning, and deletion."""
        summary = {"reminded_3d": 0, "reminded_due": 0, "suspended": 0, "warned_delete": 0, "deleted": 0}
        async with self._lock:
            cfg = db.get_billing_automation_config()
            if not cfg.get("enabled", True):
                return summary

            ref_today = today or date.today()
            remind_days = int(cfg.get("remind_days_before", 3) or 3)
            suspend_after = int(cfg.get("suspend_after_days", 1) or 1)
            grace_days = int(cfg.get("grace_days_before_delete", 7) or 7)
            auto_suspend = bool(cfg.get("auto_suspend", True))
            auto_delete = bool(cfg.get("auto_delete", True))

            smtp_cfg = db.get_smtp_config()
            users_by_id = {int(u["id"]): u for u in db.list_users()}
            state = db.get_billing_lifecycle_state()
            state_dirty = False

            for inst in db.list_instances():
                inst_id = inst["id"]
                owner = users_by_id.get(int(inst["owner_id"])) if inst.get("owner_id") is not None else None
                if owner and owner.get("role") == "admin":
                    continue
                if (inst.get("billing_type") or "recurring") != "recurring":
                    continue
                if (inst.get("billing_status") or "active") == "free":
                    continue
                raw_due = (inst.get("next_billing_date") or "").strip()
                if not raw_due or not _DATE_RE.match(raw_due):
                    continue
                try:
                    due_date = date.fromisoformat(raw_due)
                except ValueError:
                    continue

                days_remaining = (due_date - ref_today).days
                suspend_day = due_date + timedelta(days=suspend_after)
                delete_date = suspend_day + timedelta(days=grace_days)
                warn_delete_date = delete_date - timedelta(days=1)
                delete_str = delete_date.isoformat()

                entry = state.get(inst_id)
                if not isinstance(entry, dict) or entry.get("due_date") != raw_due:
                    entry = {"due_date": raw_due, "stages": [], "warn_1d_sent_on": ""}
                    state[inst_id] = entry
                    state_dirty = True
                stages = list(entry.get("stages") or [])

                # 1. Reminder N days before expiration (default 3 days)
                if 1 <= days_remaining <= remind_days and "remind_3d" not in stages:
                    await self._notify_both(
                        stage="remind_3d",
                        smtp_cfg=smtp_cfg,
                        owner=owner,
                        inst=inst,
                        due_str=raw_due,
                        delete_str="",
                        days_remaining=days_remaining,
                        tg_title="⏳ Servicio próximo a vencer",
                        tg_message=f"El servidor '{inst['name']}' vence en {days_remaining} día(s) ({raw_due}).",
                    )
                    stages.append("remind_3d")
                    entry["stages"] = stages
                    state_dirty = True
                    summary["reminded_3d"] += 1

                # 2. Due today
                elif days_remaining == 0 and "due_today" not in stages:
                    await self._notify_both(
                        stage="due_today",
                        smtp_cfg=smtp_cfg,
                        owner=owner,
                        inst=inst,
                        due_str=raw_due,
                        delete_str="",
                        days_remaining=0,
                        tg_title="📅 Servicio vence HOY",
                        tg_message=f"El servidor '{inst['name']}' vence hoy ({raw_due}). Si no se renueva, se suspenderá mañana.",
                    )
                    stages.append("due_today")
                    entry["stages"] = stages
                    state_dirty = True
                    summary["reminded_due"] += 1

                # 3. Auto-suspend the day after due date (default D+1)
                if ref_today >= suspend_day:
                    if auto_suspend and (not inst.get("suspended") or inst.get("billing_status") != "overdue"):
                        rt = instance_registry.get(inst_id)
                        try:
                            with instance_scope(inst_id):
                                if rt.process_manager.get_status() != "OFFLINE":
                                    await rt.process_manager.stop_server()
                        except Exception:
                            pass
                        db.update_instance(inst_id, suspended=True, billing_status="overdue")
                        summary["suspended"] += 1
                    if "suspended" not in stages:
                        await self._notify_both(
                            stage="suspended",
                            smtp_cfg=smtp_cfg,
                            owner=owner,
                            inst=inst,
                            due_str=raw_due,
                            delete_str=delete_str,
                            days_remaining=days_remaining,
                            tg_title="⛔ Servicio suspendido automáticamente",
                            tg_message=f"El servidor '{inst['name']}' fue suspendido por falta de renovación. Se eliminará el {delete_str} si no se renueva.",
                        )
                        stages.append("suspended")
                        entry["stages"] = stages
                        state_dirty = True

                # 4. 1-day pre-deletion warning (client can download backups/files)
                if auto_delete and ref_today >= warn_delete_date and "delete_warn_1d" not in stages:
                    await self._notify_both(
                        stage="delete_warn_1d",
                        smtp_cfg=smtp_cfg,
                        owner=owner,
                        inst=inst,
                        due_str=raw_due,
                        delete_str=delete_str,
                        days_remaining=days_remaining,
                        tg_title="⚠️ Eliminación programada para mañana",
                        tg_message=f"El servidor '{inst['name']}' será eliminado mañana ({delete_str}). Se notificó al cliente para descargar sus datos.",
                    )
                    stages.append("delete_warn_1d")
                    entry["stages"] = stages
                    entry["warn_1d_sent_on"] = ref_today.isoformat()
                    state_dirty = True
                    summary["warned_delete"] += 1
                    continue

                # 5. Auto-delete after grace period (only if 1d warning was sent on an earlier day)
                if (
                    auto_delete
                    and ref_today >= delete_date
                    and "delete_warn_1d" in stages
                    and entry.get("warn_1d_sent_on") != ref_today.isoformat()
                ):
                    await self._delete_expired_instance(inst)
                    await self._notify_both(
                        stage="deleted",
                        smtp_cfg=smtp_cfg,
                        owner=owner,
                        inst=inst,
                        due_str=raw_due,
                        delete_str=delete_str,
                        days_remaining=days_remaining,
                        tg_title="🗑️ Servidor eliminado automáticamente",
                        tg_message=f"El servidor '{inst['name']}' fue eliminado tras {grace_days} días sin renovación.",
                    )
                    state.pop(inst_id, None)
                    state_dirty = True
                    summary["deleted"] += 1

            if state_dirty:
                db.save_billing_lifecycle_state(state)
            return summary


billing_lifecycle = BillingLifecycleManager()
