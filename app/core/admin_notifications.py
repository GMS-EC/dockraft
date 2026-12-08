"""Global Admin Telegram notifications for crashes, failures, renewals, and expirations."""
from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

import httpx

from app.core.database import db
from app.core.instance_context import run_in_thread_with_context

logger = logging.getLogger(__name__)

SECRET_MASK = "••••••••"

_EVENT_FLAG_MAP = {
    "crashes": "notify_crashes",
    "failures": "notify_failures",
    "renewals": "notify_renewals",
    "expirations": "notify_expirations",
}

_SEVERITY_PREFIX = {
    "critical": "🔴 CRÍTICO",
    "warning": "🟡 AVISO",
    "success": "🟢 OK",
    "info": "ℹ️ INFO",
}


def sanitize_telegram_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Returns Admin Telegram configuration safe for API responses (masks bot_token)."""
    token = str(cfg.get("bot_token") or "")
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "bot_token": SECRET_MASK if token else "",
        "has_token": bool(token),
        "chat_id": str(cfg.get("chat_id") or ""),
        "notify_crashes": bool(cfg.get("notify_crashes", True)),
        "notify_failures": bool(cfg.get("notify_failures", True)),
        "notify_renewals": bool(cfg.get("notify_renewals", True)),
        "notify_expirations": bool(cfg.get("notify_expirations", True)),
    }


async def send_telegram_message(
    bot_token: str,
    chat_id: str,
    title: str,
    message: str,
    fields: Optional[List[Dict[str, Any]]] = None,
    *,
    severity: str = "info",
    action_hint: str = "",
) -> None:
    """Sends an HTML-formatted message via Telegram Bot API."""
    token = (bot_token or "").strip()
    cid = (chat_id or "").strip()
    if not token or not cid:
        raise ValueError("Bot Token o Chat ID de Telegram no configurados.")

    sev_label = _SEVERITY_PREFIX.get((severity or "info").lower(), "ℹ️ INFO")
    lines = [
        f"<b>[{html.escape(sev_label)}] {html.escape(str(title))}</b>",
        "",
        html.escape(str(message)).replace("**", ""),
        "",
    ]
    if fields:
        for f in fields:
            fname = html.escape(str(f.get("name", "")))
            fval = html.escape(str(f.get("value", "")).replace("`", ""))
            lines.append(f"• <b>{fname}:</b> <code>{fval}</code>")
        lines.append("")

    if action_hint:
        lines.append(f"👉 <b>Acción sugerida:</b> {html.escape(action_hint)}")
        lines.append("")

    now_str = datetime.now().strftime("%d/%m/%Y %H:%M")
    lines.append(f"<i>⏰ {now_str} • Dockraft Admin</i>")

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": cid,
        "text": "\n".join(lines),
        "parse_mode": "HTML",
    }
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"Telegram API devolvió estado {resp.status_code}: {resp.text}")
        try:
            db.record_notification_log("telegram", cid, title, "ok", "Telegram OK")
        except Exception:
            pass
    except Exception as exc:
        try:
            db.record_notification_log("telegram", cid, title, "error", str(exc)[:300])
        except Exception:
            pass
        raise


async def send_test_telegram(cfg: Dict[str, Any]) -> None:
    """Sends a verification test message to Admin Telegram."""
    await send_telegram_message(
        str(cfg.get("bot_token") or ""),
        str(cfg.get("chat_id") or ""),
        "Prueba de Notificaciones Admin",
        "La integración global de Telegram para alertas de caídas, fallas, renovaciones y vencimientos está funcionando correctamente.",
        fields=[
            {"name": "Panel", "value": "Dockraft Admin"},
            {"name": "Estado", "value": "✅ Conectado OK"},
        ],
        severity="success",
    )


async def notify_admin_telegram(
    event_kind: str,
    title: str,
    message: str,
    fields: Optional[List[Dict[str, Any]]] = None,
    *,
    severity: str = "info",
    action_hint: str = "",
) -> bool:
    """Sends an Admin Telegram alert if enabled and subscribed to event_kind. Never raises."""
    try:
        cfg = db.get_telegram_config()
        if not cfg.get("enabled"):
            return False
        flag_key = _EVENT_FLAG_MAP.get(event_kind)
        if flag_key and not cfg.get(flag_key, True):
            return False
        token = str(cfg.get("bot_token") or "").strip()
        chat_id = str(cfg.get("chat_id") or "").strip()
        if not token or not chat_id:
            return False
        await send_telegram_message(
            token,
            chat_id,
            title,
            message,
            fields=fields,
            severity=severity,
            action_hint=action_hint,
        )
        return True
    except Exception as exc:
        logger.warning("[Dockraft Admin Telegram] Failed to send '%s' alert: %s", event_kind, exc)
        return False


def dispatch_admin_telegram_bg(
    event_kind: str,
    title: str,
    message: str,
    fields: Optional[List[Dict[str, Any]]] = None,
    *,
    severity: str = "info",
    action_hint: str = "",
) -> None:
    """Non-blocking dispatcher for Admin Telegram alerts from sync or async callers."""
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(
            notify_admin_telegram(
                event_kind,
                title,
                message,
                fields,
                severity=severity,
                action_hint=action_hint,
            )
        )
    except RuntimeError:
        def _runner() -> None:
            try:
                asyncio.run(
                    notify_admin_telegram(
                        event_kind,
                        title,
                        message,
                        fields,
                        severity=severity,
                        action_hint=action_hint,
                    )
                )
            except Exception as exc:
                logger.warning("[Dockraft Admin Telegram] Background dispatch error: %s", exc)

        run_in_thread_with_context(
            _runner,
            name=f"dockraft-admin-tg-{event_kind}",
            daemon=True,
        )
