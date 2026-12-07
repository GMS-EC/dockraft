"""Global SMTP mailer utilities for Dockraft (test emails and server welcome emails)."""
from __future__ import annotations

import asyncio
import html
import logging
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

SECRET_MASK = "••••••••"


def sanitize_smtp_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Returns SMTP configuration safe for API responses (masks password)."""
    pwd = str(cfg.get("password") or "")
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "host": str(cfg.get("host") or ""),
        "port": int(cfg.get("port") or 587),
        "username": str(cfg.get("username") or ""),
        "password": SECRET_MASK if pwd else "",
        "has_password": bool(pwd),
        "from_addr": str(cfg.get("from_addr") or ""),
        "from_name": str(cfg.get("from_name") or "Dockraft"),
        "use_tls": bool(cfg.get("use_tls", True)),
        "panel_url": str(cfg.get("panel_url") or ""),
    }


def send_email_sync(
    smtp_cfg: Dict[str, Any],
    to_addr: str,
    subject: str,
    text_body: str,
    html_body: str = "",
) -> None:
    """Sends an email synchronously via stdlib smtplib."""
    host = str(smtp_cfg.get("host") or "").strip()
    port = int(smtp_cfg.get("port") or 587)
    username = str(smtp_cfg.get("username") or "").strip()
    password = str(smtp_cfg.get("password") or "")
    from_addr = str(smtp_cfg.get("from_addr") or username or "").strip()
    from_name = str(smtp_cfg.get("from_name") or "Dockraft").strip() or "Dockraft"
    use_tls = bool(smtp_cfg.get("use_tls", True))

    if not host:
        raise ValueError("El host SMTP no está configurado.")
    if not to_addr or "@" not in to_addr:
        raise ValueError("La dirección de correo destino no es válida.")
    if not from_addr:
        raise ValueError("El correo remitente (From) no está configurado.")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = formataddr((from_name, from_addr)) if from_name else from_addr
    msg["To"] = to_addr.strip()
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    if html_body:
        msg.attach(MIMEText(html_body, "html", "utf-8"))

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15) as server:
            if username:
                server.login(username, password)
            server.sendmail(from_addr, [to_addr.strip()], msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.ehlo()
            if use_tls:
                server.starttls()
                server.ehlo()
            if username:
                server.login(username, password)
            server.sendmail(from_addr, [to_addr.strip()], msg.as_string())


async def send_test_email(smtp_cfg: Dict[str, Any], to_addr: str) -> None:
    """Sends a verification test email using the given SMTP configuration."""
    subject = "[Dockraft] Correo de prueba SMTP"
    text_body = (
        "Hola,\n\n"
        "Este es un correo de prueba enviado desde la configuración global SMTP de Dockraft.\n"
        "Si recibiste este mensaje, el envío de correos funciona correctamente.\n"
    )
    html_body = (
        "<div style='font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:20px;"
        "background:#0f172a;color:#e2e8f0;border-radius:10px;border:1px solid #334155;'>"
        "<h2 style='margin-top:0;color:#22c55e;'>Dockraft — Prueba SMTP exitosa</h2>"
        "<p>Este es un correo de prueba enviado desde la configuración global SMTP de tu panel.</p>"
        "<p style='color:#94a3b8;font-size:13px;'>Los correos de bienvenida y credenciales se enviarán usando este servidor.</p>"
        "</div>"
    )
    await asyncio.to_thread(send_email_sync, smtp_cfg, to_addr, subject, text_body, html_body)


async def send_billing_lifecycle_email(
    smtp_cfg: Dict[str, Any],
    *,
    stage: str,
    to_addr: str,
    username: str,
    full_name: str = "",
    server_name: str = "",
    plan_name: str = "",
    billing_cycle: str = "monthly",
    billing_amount: float = 0.0,
    billing_currency: str = "USD",
    due_date: str = "",
    delete_date: str = "",
    days_remaining: int = 0,
    panel_url: str = "",
) -> None:
    """Sends automated client billing lifecycle emails (3d reminder, due today, suspended, 1d pre-delete, deleted)."""
    effective_panel_url = (panel_url or smtp_cfg.get("panel_url") or "").strip()
    display_name = (full_name or username).strip()
    billing_summary = _format_billing_summary(
        "recurring", billing_cycle, billing_amount, billing_currency, due_date
    )

    stage_specs = {
        "remind_3d": (
            f"[Dockraft] Tu servidor '{server_name}' vence en {days_remaining} día(s)",
            "#f59e0b",
            f"Recordatorio: tu servidor '{server_name}' vence el {due_date} (en {days_remaining} día(s)).",
            "Por favor realiza tu renovación a tiempo para evitar la suspensión automática del servicio.",
        ),
        "due_today": (
            f"[Dockraft] Tu servidor '{server_name}' vence HOY ({due_date})",
            "#f97316",
            f"Tu servidor '{server_name}' vence hoy ({due_date}).",
            "Si no se registra la renovación hoy, el servicio se suspenderá automáticamente mañana.",
        ),
        "suspended": (
            f"[Dockraft] Servidor '{server_name}' suspendido por falta de pago",
            "#ef4444",
            f"Tu servidor '{server_name}' ha sido suspendido automáticamente porque venció el {due_date}.",
            f"Aún puedes iniciar sesión para descargar tus respaldos y archivos, o contactar al administrador para renovar. "
            f"Si no se renueva, se eliminará el {delete_date}.",
        ),
        "delete_warn_1d": (
            f"[Dockraft] AVISO FINAL: '{server_name}' se eliminará mañana ({delete_date})",
            "#dc2626",
            f"Tu servidor '{server_name}' lleva varios días suspendido y será eliminado permanentemente mañana ({delete_date}).",
            "Si deseas conservar tu mundo, plugins o respaldos, inicia sesión en el panel HOY y descarga tus datos antes de que sean borrados definitivamente.",
        ),
        "deleted": (
            f"[Dockraft] Servidor '{server_name}' eliminado tras finalizar el plazo de gracia",
            "#64748b",
            f"El plazo de gracia para '{server_name}' finalizó el {delete_date} y el servidor junto con sus archivos ha sido eliminado.",
            "Si deseas contratar un nuevo servidor en el futuro, contáctanos.",
        ),
    }

    subject, accent, lead, detail = stage_specs.get(
        stage,
        (
            f"[Dockraft] Aviso de facturación para '{server_name}'",
            "#38bdf8",
            f"Actualización de facturación para tu servidor '{server_name}'.",
            "",
        ),
    )

    plan_line = f"Plan: {plan_name}\n" if plan_name else ""
    url_line = f"Panel web: {effective_panel_url}\n" if effective_panel_url else ""
    del_line = f"Fecha límite / eliminación: {delete_date}\n" if delete_date else ""

    text_body = (
        f"Hola {display_name},\n\n"
        f"{lead}\n"
        f"{detail}\n\n"
        f"--- Resumen del Servicio ---\n"
        f"Servidor: {server_name}\n"
        f"Usuario: {username}\n"
        f"{plan_line}"
        f"Facturación: {billing_summary}\n"
        f"{del_line}"
        f"{url_line}\n"
        f"Dockraft\n"
    )

    e = html.escape
    plan_html = (
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Plan</td>"
        f"<td style='padding:6px 0;color:#f8fafc;'>{e(plan_name)}</td></tr>"
        if plan_name
        else ""
    )
    del_html = (
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Eliminación programada</td>"
        f"<td style='padding:6px 0;color:#fca5a5;'><strong>{e(delete_date)}</strong></td></tr>"
        if delete_date
        else ""
    )
    url_html = (
        f"<p style='margin-top:16px;'><a href='{e(effective_panel_url)}' "
        f"style='display:inline-block;padding:10px 16px;background:{accent};color:#ffffff;"
        f"text-decoration:none;border-radius:6px;font-weight:bold;'>Ir al Panel</a></p>"
        if effective_panel_url
        else ""
    )

    html_body = (
        f"<div style='font-family:Arial,sans-serif;max-width:600px;margin:0 auto;padding:24px;"
        f"background:#0f172a;color:#e2e8f0;border-radius:12px;border:1px solid #334155;border-top:4px solid {accent};'>"
        f"<h2 style='margin-top:0;color:{accent};'>{e(subject.replace('[Dockraft] ', ''))}</h2>"
        f"<p>Hola <strong>{e(display_name)}</strong>,</p>"
        f"<p>{e(lead)}</p>"
        f"<p style='color:#cbd5e1;'>{e(detail)}</p>"
        "<table style='width:100%;border-collapse:collapse;font-size:14px;margin-top:14px;'>"
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Servidor</td><td style='padding:6px 0;color:#f8fafc;'><strong>{e(server_name)}</strong></td></tr>"
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Usuario</td><td style='padding:6px 0;font-family:monospace;color:#f8fafc;'>{e(username)}</td></tr>"
        f"{plan_html}"
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Facturación</td><td style='padding:6px 0;color:#f8fafc;'>{e(billing_summary)}</td></tr>"
        f"{del_html}"
        "</table>"
        f"{url_html}"
        "</div>"
    )
    await asyncio.to_thread(send_email_sync, smtp_cfg, to_addr, subject, text_body, html_body)


def _format_billing_summary(
    billing_type: str,
    billing_cycle: str,
    billing_amount: float,
    billing_currency: str,
    next_billing_date: str,
) -> str:
    if billing_type == "free" or billing_amount <= 0:
        return "Gratuito / Cortesía"
    if billing_type == "one_time":
        return f"Pago único: {billing_amount:.2f} {billing_currency}"
    cycle_labels = {
        "monthly": "Mensual",
        "quarterly": "Trimestral",
        "semiannual": "Semestral",
        "annual": "Anual",
        "yearly": "Anual",
        "custom": "Personalizado",
        "none": "Sin ciclo",
    }
    cycle_txt = cycle_labels.get(billing_cycle, billing_cycle)
    base = f"{billing_amount:.2f} {billing_currency} ({cycle_txt})"
    if next_billing_date:
        base += f" — Próximo cobro: {next_billing_date}"
    return base


async def send_server_welcome_email(
    smtp_cfg: Dict[str, Any],
    *,
    to_addr: str,
    username: str,
    full_name: str = "",
    password_plain: Optional[str] = None,
    server_name: str = "",
    connect_address: str = "",
    mc_port: int = 25565,
    plan_name: str = "",
    max_ram_mb: int = 2048,
    max_cpu_cores: int = 2,
    max_disk_gb: float = 10.0,
    billing_type: str = "recurring",
    billing_cycle: str = "monthly",
    billing_amount: float = 0.0,
    billing_currency: str = "USD",
    next_billing_date: str = "",
    panel_url: str = "",
) -> None:
    """Sends a welcome email to the client with server resources and login credentials."""
    effective_panel_url = (panel_url or smtp_cfg.get("panel_url") or "").strip()
    display_name = (full_name or username).strip()
    connect_line = connect_address.strip() if connect_address.strip() else f"Puerto :{mc_port}"
    billing_summary = _format_billing_summary(
        billing_type, billing_cycle, billing_amount, billing_currency, next_billing_date
    )
    ram_gb = max_ram_mb / 1024.0
    ram_label = f"{ram_gb:.1f} GB ({max_ram_mb} MB)" if ram_gb >= 1 else f"{max_ram_mb} MB"

    subject = f"[Dockraft] Tu servidor '{server_name}' está listo"

    pwd_text = (
        f"Contraseña temporal: {password_plain}\n"
        "(Te recomendamos cambiarla desde 'Mi Cuenta' al iniciar sesión.)\n"
        if password_plain
        else "Contraseña: Usa tu contraseña actual de Dockraft.\n"
    )
    url_text = f"Panel web: {effective_panel_url}\n" if effective_panel_url else ""
    plan_text = f"Plan: {plan_name}\n" if plan_name else ""

    text_body = (
        f"Hola {display_name},\n\n"
        f"Se ha creado tu servidor Minecraft en Dockraft.\n\n"
        f"--- Acceso al Panel ---\n"
        f"{url_text}"
        f"Usuario: {username}\n"
        f"{pwd_text}\n"
        f"--- Datos del Servidor ---\n"
        f"Servidor: {server_name}\n"
        f"{plan_text}"
        f"Dirección de conexión: {connect_line}\n"
        f"Recursos: {ram_label} RAM | {max_cpu_cores} vCPU | {max_disk_gb:g} GB Disco\n"
        f"Facturación: {billing_summary}\n\n"
        f"¡Disfruta tu servidor!\n"
    )

    e = html.escape
    pwd_html = (
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Contraseña temporal</td>"
        f"<td style='padding:6px 0;font-family:monospace;color:#fde047;'><strong>{e(password_plain)}</strong></td></tr>"
        if password_plain
        else "<tr><td style='padding:6px 0;color:#94a3b8;'>Contraseña</td>"
        "<td style='padding:6px 0;color:#cbd5e1;'>Tu contraseña actual de Dockraft</td></tr>"
    )
    url_html = (
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Panel web</td>"
        f"<td style='padding:6px 0;'><a href='{e(effective_panel_url)}' style='color:#38bdf8;'>{e(effective_panel_url)}</a></td></tr>"
        if effective_panel_url
        else ""
    )
    plan_html = (
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Plan</td>"
        f"<td style='padding:6px 0;color:#f8fafc;'>{e(plan_name)}</td></tr>"
        if plan_name
        else ""
    )

    html_body = (
        "<div style='font-family:Arial,sans-serif;max-width:600px;margin:0 auto;padding:24px;"
        "background:#0f172a;color:#e2e8f0;border-radius:12px;border:1px solid #334155;'>"
        f"<h2 style='margin-top:0;color:#22c55e;'>¡Tu servidor {e(server_name)} está listo!</h2>"
        f"<p>Hola <strong>{e(display_name)}</strong>, estos son tus datos de acceso y recursos asignados:</p>"
        "<h3 style='color:#cbd5e1;border-bottom:1px solid #1e293b;padding-bottom:6px;'>Acceso al Panel</h3>"
        "<table style='width:100%;border-collapse:collapse;font-size:14px;'>"
        f"{url_html}"
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Usuario</td>"
        f"<td style='padding:6px 0;font-family:monospace;color:#f8fafc;'><strong>{e(username)}</strong></td></tr>"
        f"{pwd_html}"
        "</table>"
        "<h3 style='color:#cbd5e1;border-bottom:1px solid #1e293b;padding-bottom:6px;margin-top:18px;'>Datos del Servidor</h3>"
        "<table style='width:100%;border-collapse:collapse;font-size:14px;'>"
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Servidor</td><td style='padding:6px 0;color:#f8fafc;'>{e(server_name)}</td></tr>"
        f"{plan_html}"
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Conexión</td><td style='padding:6px 0;font-family:monospace;color:#38bdf8;'>{e(connect_line)}</td></tr>"
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Recursos</td><td style='padding:6px 0;color:#f8fafc;'>{e(ram_label)} RAM · {max_cpu_cores} vCPU · {max_disk_gb:g} GB Disco</td></tr>"
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Facturación</td><td style='padding:6px 0;color:#f8fafc;'>{e(billing_summary)}</td></tr>"
        "</table>"
        "<p style='margin-top:20px;color:#94a3b8;font-size:12px;'>"
        "Si recibiste una contraseña temporal, te recomendamos cambiarla desde <strong>Mi Cuenta</strong> al iniciar sesión."
        "</p></div>"
    )
    await asyncio.to_thread(send_email_sync, smtp_cfg, to_addr, subject, text_body, html_body)


async def send_billing_lifecycle_email(
    smtp_cfg: Dict[str, Any],
    *,
    stage: str,
    to_addr: str,
    username: str,
    full_name: str = "",
    server_name: str = "",
    plan_name: str = "",
    billing_cycle: str = "monthly",
    billing_amount: float = 0.0,
    billing_currency: str = "USD",
    due_date: str = "",
    delete_date: str = "",
    days_remaining: int = 0,
    panel_url: str = "",
) -> None:
    """Sends automated client billing lifecycle emails (3d reminder, due today, suspended, 1d pre-delete, deleted)."""
    effective_panel_url = (panel_url or smtp_cfg.get("panel_url") or "").strip()
    display_name = (full_name or username).strip()
    billing_summary = _format_billing_summary(
        "recurring", billing_cycle, billing_amount, billing_currency, due_date
    )

    stage_specs = {
        "remind_3d": (
            f"[Dockraft] Tu servidor '{server_name}' vence en {days_remaining} día(s)",
            "#f59e0b",
            f"Recordatorio: tu servidor '{server_name}' vence el {due_date} (en {days_remaining} día(s)).",
            "Por favor realiza tu renovación a tiempo para evitar la suspensión automática del servicio.",
        ),
        "due_today": (
            f"[Dockraft] Tu servidor '{server_name}' vence HOY ({due_date})",
            "#f97316",
            f"Tu servidor '{server_name}' vence hoy ({due_date}).",
            "Si no se registra la renovación hoy, el servicio se suspenderá automáticamente mañana.",
        ),
        "suspended": (
            f"[Dockraft] Servidor '{server_name}' suspendido por falta de pago",
            "#ef4444",
            f"Tu servidor '{server_name}' ha sido suspendido automáticamente porque venció el {due_date}.",
            f"Aún puedes iniciar sesión para descargar tus respaldos y archivos, o contactar al administrador para renovar. "
            f"Si no se renueva, se eliminará el {delete_date}.",
        ),
        "delete_warn_1d": (
            f"[Dockraft] AVISO FINAL: '{server_name}' se eliminará mañana ({delete_date})",
            "#dc2626",
            f"Tu servidor '{server_name}' lleva varios días suspendido y será eliminado permanentemente mañana ({delete_date}).",
            "Si deseas conservar tu mundo, plugins o respaldos, inicia sesión en el panel HOY y descarga tus datos antes de que sean borrados definitivamente.",
        ),
        "deleted": (
            f"[Dockraft] Servidor '{server_name}' eliminado tras finalizar el plazo de gracia",
            "#64748b",
            f"El plazo de gracia para '{server_name}' finalizó el {delete_date} y el servidor junto con sus archivos ha sido eliminado.",
            "Si deseas contratar un nuevo servidor en el futuro, contáctanos.",
        ),
    }

    subject, accent, lead, detail = stage_specs.get(
        stage,
        (
            f"[Dockraft] Aviso de facturación para '{server_name}'",
            "#38bdf8",
            f"Actualización de facturación para tu servidor '{server_name}'.",
            "",
        ),
    )

    plan_line = f"Plan: {plan_name}\n" if plan_name else ""
    url_line = f"Panel web: {effective_panel_url}\n" if effective_panel_url else ""
    del_line = f"Fecha límite / eliminación: {delete_date}\n" if delete_date else ""

    text_body = (
        f"Hola {display_name},\n\n"
        f"{lead}\n"
        f"{detail}\n\n"
        f"--- Resumen del Servicio ---\n"
        f"Servidor: {server_name}\n"
        f"Usuario: {username}\n"
        f"{plan_line}"
        f"Facturación: {billing_summary}\n"
        f"{del_line}"
        f"{url_line}\n"
        f"Dockraft\n"
    )

    e = html.escape
    plan_html = (
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Plan</td>"
        f"<td style='padding:6px 0;color:#f8fafc;'>{e(plan_name)}</td></tr>"
        if plan_name
        else ""
    )
    del_html = (
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Eliminación programada</td>"
        f"<td style='padding:6px 0;color:#fca5a5;'><strong>{e(delete_date)}</strong></td></tr>"
        if delete_date
        else ""
    )
    url_html = (
        f"<p style='margin-top:16px;'><a href='{e(effective_panel_url)}' "
        f"style='display:inline-block;padding:10px 16px;background:{accent};color:#ffffff;"
        f"text-decoration:none;border-radius:6px;font-weight:bold;'>Ir al Panel</a></p>"
        if effective_panel_url
        else ""
    )

    html_body = (
        f"<div style='font-family:Arial,sans-serif;max-width:600px;margin:0 auto;padding:24px;"
        f"background:#0f172a;color:#e2e8f0;border-radius:12px;border:1px solid #334155;border-top:4px solid {accent};'>"
        f"<h2 style='margin-top:0;color:{accent};'>{e(subject.replace('[Dockraft] ', ''))}</h2>"
        f"<p>Hola <strong>{e(display_name)}</strong>,</p>"
        f"<p>{e(lead)}</p>"
        f"<p style='color:#cbd5e1;'>{e(detail)}</p>"
        "<table style='width:100%;border-collapse:collapse;font-size:14px;margin-top:14px;'>"
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Servidor</td><td style='padding:6px 0;color:#f8fafc;'><strong>{e(server_name)}</strong></td></tr>"
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Usuario</td><td style='padding:6px 0;font-family:monospace;color:#f8fafc;'>{e(username)}</td></tr>"
        f"{plan_html}"
        f"<tr><td style='padding:6px 0;color:#94a3b8;'>Facturación</td><td style='padding:6px 0;color:#f8fafc;'>{e(billing_summary)}</td></tr>"
        f"{del_html}"
        "</table>"
        f"{url_html}"
        "</div>"
    )
    await asyncio.to_thread(send_email_sync, smtp_cfg, to_addr, subject, text_body, html_body)
