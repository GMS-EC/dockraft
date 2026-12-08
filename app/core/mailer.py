"""Global SMTP mailer utilities for Dockraft (test, welcome, renewal, and billing lifecycle emails)."""
from __future__ import annotations

import asyncio
import base64
import logging
import smtplib
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from jinja2 import Environment, FileSystemLoader, select_autoescape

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
        "support_contact": str(cfg.get("support_contact") or ""),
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

    alt_part = MIMEMultipart("alternative")
    alt_part.attach(MIMEText(text_body, "plain", "utf-8"))
    if html_body:
        alt_part.attach(MIMEText(html_body, "html", "utf-8"))

    logo_bytes = _get_logo_png_bytes() if (html_body and "cid:dockraft-logo" in html_body) else b""
    if logo_bytes:
        msg = MIMEMultipart("related")
        msg.attach(alt_part)
        img_part = MIMEImage(logo_bytes, _subtype="png")
        img_part.add_header("Content-ID", "<dockraft-logo>")
        img_part.add_header("Content-Disposition", "inline", filename="dockraft_logo.png")
        msg.attach(img_part)
    else:
        msg = alt_part

    msg["Subject"] = subject
    msg["From"] = formataddr((from_name, from_addr)) if from_name else from_addr
    msg["To"] = to_addr.strip()

    try:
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
        try:
            from app.core.database import db
            db.record_notification_log("email", to_addr.strip(), subject, "ok", "SMTP OK")
        except Exception:
            pass
    except Exception as exc:
        try:
            from app.core.database import db
            db.record_notification_log("email", to_addr.strip(), subject, "error", str(exc)[:300])
        except Exception:
            pass
        raise


_EMAIL_ENV: Optional[Environment] = None
_LOGO_BYTES_CACHE: Optional[bytes] = None


def _get_logo_png_bytes() -> bytes:
    global _LOGO_BYTES_CACHE
    if _LOGO_BYTES_CACHE is not None:
        return _LOGO_BYTES_CACHE
    candidates = []
    try:
        from app.config import BASE_DIR
        candidates.append(BASE_DIR / "web" / "static" / "img" / "dockraft_logo.png")
    except Exception:
        pass
    candidates.append(Path(__file__).resolve().parent.parent.parent / "web" / "static" / "img" / "dockraft_logo.png")
    for path in candidates:
        try:
            if path.is_file():
                _LOGO_BYTES_CACHE = path.read_bytes()
                return _LOGO_BYTES_CACHE
        except Exception:
            pass
    _LOGO_BYTES_CACHE = b""
    return b""


def _get_logo_data_uri() -> str:
    raw = _get_logo_png_bytes()
    if not raw:
        return ""
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _get_email_env() -> Environment:
    global _EMAIL_ENV
    if _EMAIL_ENV is not None:
        return _EMAIL_ENV
    try:
        from app.config import BASE_DIR
        tpl_dir = BASE_DIR / "web" / "templates" / "emails"
    except Exception:
        tpl_dir = Path(__file__).resolve().parent.parent.parent / "web" / "templates" / "emails"
    if not tpl_dir.is_dir():
        tpl_dir = Path(__file__).resolve().parent.parent.parent / "web" / "templates" / "emails"
    _EMAIL_ENV = Environment(
        loader=FileSystemLoader(str(tpl_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    return _EMAIL_ENV


def _render_email_shell(
    *,
    title: str,
    accent: str,
    status_label: str = "",
    cta_bg: str = "",
    cta_color: str = "#101214",
    logo_src: str = "cid:dockraft-logo",
    intro_text: str = "",
    greeting_name: str = "",
    detail_text: str = "",
    preheader: str = "",
    rows: Optional[List[Tuple[str, str, bool]]] = None,
    panel_url: str = "",
    cta_label: str = "Ir al Panel",
    support_contact: str = "",
    footer_note: str = "",
    template_name: str = "base_email.html",
    extra_context: Optional[Dict[str, Any]] = None,
) -> str:
    """Renders the unified Jinja2 HTML email template for all Dockraft SMTP messages."""
    tpl = _get_email_env().get_template(template_name)
    effective_logo = logo_src
    if logo_src == "cid:dockraft-logo" and not _get_logo_png_bytes():
        effective_logo = ""
    ctx: Dict[str, Any] = {
        "title": title,
        "accent": accent,
        "status_label": status_label,
        "cta_bg": cta_bg or accent,
        "cta_color": cta_color,
        "logo_src": effective_logo,
        "preheader": preheader or intro_text or title,
        "greeting_name": greeting_name,
        "intro_text": intro_text,
        "detail_text": detail_text,
        "rows": rows or [],
        "panel_url": panel_url,
        "cta_label": cta_label,
        "support_contact": support_contact,
        "footer_note": footer_note,
    }
    if extra_context:
        ctx.update(extra_context)
    return tpl.render(**ctx)


async def send_test_email(smtp_cfg: Dict[str, Any], to_addr: str) -> None:
    """Sends a verification test email using the given SMTP configuration."""
    subject = "[Dockraft] Correo de prueba SMTP"
    panel_url = str(smtp_cfg.get("panel_url") or "").strip()
    support_contact = str(smtp_cfg.get("support_contact") or "").strip()
    text_body = (
        "Hola,\n\n"
        "Este es un correo de prueba enviado desde la configuración global SMTP de Dockraft.\n"
        "Si recibiste este mensaje, el envío de correos funciona correctamente.\n"
    )
    html_body = _render_email_shell(
        title="Prueba SMTP exitosa",
        accent="#3ca374",
        status_label="Prueba SMTP",
        cta_bg="#3ca374",
        cta_color="#101214",
        intro_text="Este es un correo de prueba enviado desde la configuración global SMTP de tu panel.",
        detail_text="Los correos de bienvenida, renovaciones y avisos de facturación se enviarán usando este servidor.",
        panel_url=panel_url,
        support_contact=support_contact,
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
    support_contact = str(smtp_cfg.get("support_contact") or "").strip()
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

    rows: List[Tuple[str, str, bool]] = [("Usuario", username, True)]
    if password_plain:
        rows.append(("Contraseña temporal", password_plain, True))
    rows.append(("Servidor", server_name, False))
    if plan_name:
        rows.append(("Plan", plan_name, False))
    rows.append(("Conexión", connect_line, True))
    rows.append(("Recursos", f"{ram_label} RAM · {max_cpu_cores} vCPU · {max_disk_gb:g} GB Disco", False))
    rows.append(("Facturación", billing_summary, False))

    html_body = _render_email_shell(
        title=f"¡Tu servidor {server_name} está listo!",
        accent="#3ca374",
        status_label="Servidor listo",
        cta_bg="#3ca374",
        cta_color="#101214",
        greeting_name=display_name,
        intro_text="estos son tus datos de acceso y recursos asignados:",
        rows=rows,
        panel_url=effective_panel_url,
        cta_label="Abrir Panel",
        support_contact=support_contact,
        footer_note="Si recibiste una contraseña temporal, te recomendamos cambiarla desde Mi Cuenta al iniciar sesión.",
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
    """Sends automated client billing emails (3d reminder, due today, suspended, 1d pre-delete, deleted, renewed)."""
    effective_panel_url = (panel_url or smtp_cfg.get("panel_url") or "").strip()
    support_contact = str(smtp_cfg.get("support_contact") or "").strip()
    display_name = (full_name or username).strip()
    billing_summary = _format_billing_summary(
        "recurring", billing_cycle, billing_amount, billing_currency, due_date
    )

    stage_specs = {
        "remind_3d": (
            f"[Dockraft] Tu servidor '{server_name}' vence en {days_remaining} día(s)",
            "#d99b38",
            "Por vencer",
            "#d99b38",
            "#101214",
            f"Recordatorio: tu servidor '{server_name}' vence el {due_date} (en {days_remaining} día(s)).",
            "Por favor realiza tu renovación a tiempo para evitar la suspensión automática del servicio.",
            "Abrir Panel",
        ),
        "due_today": (
            f"[Dockraft] Tu servidor '{server_name}' vence HOY ({due_date})",
            "#d99b38",
            "Vence hoy",
            "#d99b38",
            "#101214",
            f"Tu servidor '{server_name}' vence hoy ({due_date}).",
            "Si no se registra la renovación hoy, el servicio se suspenderá automáticamente mañana.",
            "Abrir Panel",
        ),
        "suspended": (
            f"[Dockraft] Servidor '{server_name}' suspendido por falta de pago",
            "#d45b5b",
            "Suspendido",
            "#bd4848",
            "#ffffff",
            f"Tu servidor '{server_name}' ha sido suspendido automáticamente porque venció el {due_date}.",
            f"Aún puedes entrar al panel (pestañas Respaldos y Archivos) para descargar tus datos o contactar al administrador para renovar. "
            f"Si no se renueva, se eliminará el {delete_date}.",
            "Descargar Respaldos / Archivos",
        ),
        "delete_warn_1d": (
            f"[Dockraft] AVISO FINAL: '{server_name}' se eliminará mañana ({delete_date})",
            "#d45b5b",
            "Aviso final",
            "#bd4848",
            "#ffffff",
            f"Tu servidor '{server_name}' lleva varios días suspendido y será eliminado permanentemente mañana ({delete_date}).",
            "Si deseas conservar tu mundo, plugins o respaldos, inicia sesión en el panel HOY (Respaldos -> Descargar / Archivos) y descarga tus datos antes del borrado definitivo.",
            "Descargar mis Datos Ahora",
        ),
        "deleted": (
            f"[Dockraft] Servidor '{server_name}' eliminado tras finalizar el plazo de gracia",
            "#6b7280",
            "Eliminado",
            "#2c313a",
            "#e5e7eb",
            f"El plazo de gracia para '{server_name}' finalizó el {delete_date} y el servidor junto con sus archivos ha sido eliminado.",
            "Si deseas contratar un nuevo servidor en el futuro, contáctanos.",
            "Ir al Panel",
        ),
        "renewed": (
            f"[Dockraft] Renovación confirmada para '{server_name}'",
            "#3ca374",
            "Renovado",
            "#3ca374",
            "#101214",
            f"¡Gracias! Se ha registrado la renovación de tu servidor '{server_name}'.",
            f"Tu servicio se encuentra activo y al día hasta el {due_date}.",
            "Abrir Panel",
        ),
    }

    subject, accent, status_label, cta_bg, cta_color, lead, detail, cta_label = stage_specs.get(
        stage,
        (
            f"[Dockraft] Aviso de facturación para '{server_name}'",
            "#6ea8d8",
            "Facturación",
            "#6ea8d8",
            "#101214",
            f"Actualización de facturación para tu servidor '{server_name}'.",
            "",
            "Ir al Panel",
        ),
    )

    plan_line = f"Plan: {plan_name}\n" if plan_name else ""
    url_line = f"Panel web: {effective_panel_url}\n" if effective_panel_url else ""
    del_line = f"Fecha límite / eliminación: {delete_date}\n" if delete_date else ""
    support_line = f"Soporte: {support_contact}\n" if support_contact else ""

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
        f"{url_line}"
        f"{support_line}\n"
        f"Dockraft\n"
    )

    rows: List[Tuple[str, str, bool]] = [
        ("Servidor", server_name, False),
        ("Usuario", username, True),
    ]
    if plan_name:
        rows.append(("Plan", plan_name, False))
    rows.append(("Facturación", billing_summary, False))
    if delete_date:
        rows.append(("Eliminación programada", delete_date, True))

    html_body = _render_email_shell(
        title=subject.replace("[Dockraft] ", ""),
        accent=accent,
        status_label=status_label,
        cta_bg=cta_bg,
        cta_color=cta_color,
        greeting_name=display_name,
        intro_text=lead,
        detail_text=detail,
        rows=rows,
        panel_url=effective_panel_url,
        cta_label=cta_label,
        support_contact=support_contact,
    )
    await asyncio.to_thread(send_email_sync, smtp_cfg, to_addr, subject, text_body, html_body)


async def send_password_reset_email(
    smtp_cfg: Dict[str, Any],
    *,
    to_addr: str,
    username: str,
    full_name: str = "",
    password_plain: str,
) -> None:
    """Sends a temporary password notification when an admin resets a user's password."""
    display_name = full_name.strip() or username
    panel_url = str(smtp_cfg.get("panel_url") or "").strip()
    support_contact = str(smtp_cfg.get("support_contact") or "").strip()
    subject = "[Dockraft] Tu contraseña ha sido restablecida"

    text_body = (
        f"Hola {display_name},\n\n"
        f"Un administrador ha restablecido la contraseña de tu cuenta en Dockraft.\n\n"
        f"Usuario: {username}\n"
        f"Nueva contraseña temporal: {password_plain}\n"
        + (f"\nAcceso al panel: {panel_url}\n" if panel_url else "")
        + "\nPor seguridad, cambia esta contraseña desde tu perfil al iniciar sesión.\n"
        + (f"Soporte: {support_contact}\n" if support_contact else "")
    )

    html_body = _render_email_shell(
        title="Contraseña Restablecida",
        accent="#6ea8d8",
        status_label="Seguridad",
        cta_bg="#6ea8d8",
        cta_color="#101214",
        greeting_name=display_name,
        intro_text="se ha generado una nueva contraseña temporal para tu cuenta.",
        detail_text="Inicia sesión con las credenciales abajo y cámbiala desde tu perfil por seguridad.",
        rows=[
            ("Usuario", username, True),
            ("Contraseña temporal", password_plain, True),
        ],
        panel_url=panel_url,
        cta_label="Iniciar Sesión",
        support_contact=support_contact,
    )
    await asyncio.to_thread(send_email_sync, smtp_cfg, to_addr, subject, text_body, html_body)


_SECURITY_MFA_EVENTS: Dict[str, Tuple[str, str, str, str, str, str]] = {
    "totp_enabled": (
        "[Dockraft] Autenticación en dos pasos (2FA) activada",
        "2FA Activado",
        "#3ca374",
        "Seguridad",
        "se activó la autenticación en dos pasos (2FA / TOTP) en tu cuenta de Dockraft.",
        "Guarda tus códigos de recuperación en un lugar seguro. Si no reconoces este cambio, revisa tu cuenta de inmediato.",
    ),
    "totp_disabled": (
        "[Dockraft] Autenticación en dos pasos (2FA) desactivada",
        "2FA Desactivado",
        "#d99b38",
        "Alerta de seguridad",
        "se desactivó la autenticación en dos pasos (2FA / TOTP) en tu cuenta de Dockraft.",
        "Si no realizaste esta acción, cambia tu contraseña y vuelve a activar 2FA inmediatamente.",
    ),
    "passkey_added": (
        "[Dockraft] Nuevo Passkey registrado en tu cuenta",
        "Passkey Registrado",
        "#3ca374",
        "Seguridad",
        "se registró un nuevo Passkey (WebAuthn) para iniciar sesión sin contraseña en tu cuenta.",
        "Si no reconoces este dispositivo, elimínalo desde Mi Cuenta y Seguridad de inmediato.",
    ),
    "passkey_deleted": (
        "[Dockraft] Passkey eliminado de tu cuenta",
        "Passkey Eliminado",
        "#d99b38",
        "Alerta de seguridad",
        "se eliminó un Passkey de tu cuenta de Dockraft.",
        "Si no realizaste este cambio, revisa la seguridad de tu cuenta inmediatamente.",
    ),
    "password_changed": (
        "[Dockraft] Tu contraseña ha sido actualizada",
        "Contraseña Actualizada",
        "#3ca374",
        "Seguridad",
        "se actualizó la contraseña de tu cuenta de Dockraft y se cerraron tus sesiones anteriores.",
        "Ya puedes iniciar sesión con tu nueva contraseña.",
    ),
}


async def send_security_mfa_email(
    smtp_cfg: Dict[str, Any],
    to_addr: str,
    username: str,
    event_kind: str,
    *,
    full_name: str = "",
    detail_label: str = "",
    client_ip: str = "",
) -> None:
    """Sends a security notification email when 2FA or Passkeys are enabled, disabled, added, or removed."""
    panel_url = str(smtp_cfg.get("panel_url") or "").strip()
    support_contact = str(smtp_cfg.get("support_contact") or "").strip()
    display_name = (full_name or username or "Usuario").strip()

    subject, title, accent, status_label, intro_text, detail_text = _SECURITY_MFA_EVENTS.get(
        event_kind,
        (
            "[Dockraft] Cambio de seguridad en tu cuenta",
            "Cambio de Seguridad",
            "#6ea8d8",
            "Seguridad",
            "se realizó un cambio en la configuración de seguridad de tu cuenta.",
            "Si no reconoces esta actividad, revisa tu cuenta de inmediato.",
        ),
    )

    rows: List[Tuple[str, str, bool]] = [("Usuario", username, True)]
    if detail_label:
        rows.append(("Detalle", detail_label, False))
    if client_ip:
        rows.append(("Dirección IP", client_ip, True))

    lines = [
        f"Hola {display_name},",
        "",
        f"{intro_text[0].upper()}{intro_text[1:]}",
        f"- Usuario: {username}",
    ]
    if detail_label:
        lines.append(f"- Detalle: {detail_label}")
    if client_ip:
        lines.append(f"- IP: {client_ip}")
    if panel_url:
        lines.append(f"- Panel: {panel_url}")
    lines.extend(["", detail_text])
    if support_contact:
        lines.extend(["", f"Soporte: {support_contact}"])
    text_body = "\n".join(lines)

    html_body = _render_email_shell(
        title=title,
        accent=accent,
        status_label=status_label,
        cta_bg=accent,
        cta_color="#101214",
        greeting_name=display_name,
        intro_text=intro_text,
        detail_text=detail_text,
        rows=rows,
        panel_url=panel_url,
        cta_label="Revisar Mi Cuenta",
        support_contact=support_contact,
        template_name="security_alert.html",
    )
    await asyncio.to_thread(send_email_sync, smtp_cfg, to_addr, subject, text_body, html_body)


async def send_password_reset_code_email(
    smtp_cfg: Dict[str, Any],
    to_addr: str,
    username: str,
    code: str,
    *,
    expires_minutes: int = 15,
    full_name: str = "",
    client_ip: str = "",
) -> None:
    """Sends a 6-digit verification code email for self-service password reset."""
    panel_url = str(smtp_cfg.get("panel_url") or "").strip()
    support_contact = str(smtp_cfg.get("support_contact") or "").strip()
    display_name = (full_name or username or "Usuario").strip()
    subject = "[Dockraft] Código para restablecer tu contraseña"
    rows: List[Tuple[str, str, bool]] = [("Usuario", username, True)]
    if client_ip:
        rows.append(("IP solicitante", client_ip, True))

    lines = [
        f"Hola {display_name},",
        "",
        "Recibimos una solicitud para restablecer la contraseña de tu cuenta en Dockraft.",
        f"- Usuario: {username}",
        f"- Código de verificación: {code}",
        f"- Validez: {expires_minutes} minutos (un solo uso)",
    ]
    if client_ip:
        lines.append(f"- IP solicitante: {client_ip}")
    lines.extend(["", "Si no solicitaste este cambio, puedes ignorar este correo."])
    if support_contact:
        lines.extend(["", f"Soporte: {support_contact}"])
    text_body = "\n".join(lines)

    html_body = _render_email_shell(
        title="Restablecer Contraseña",
        accent="#3ca374",
        status_label="Verificación",
        cta_bg="#3ca374",
        cta_color="#101214",
        greeting_name=display_name,
        intro_text="usa el siguiente código en la pantalla de inicio de sesión para establecer una nueva contraseña:",
        rows=rows,
        panel_url=panel_url,
        cta_label="Ir al Panel",
        support_contact=support_contact,
        template_name="password_reset_code.html",
        extra_context={"reset_code": code, "expires_minutes": int(expires_minutes)},
    )
    await asyncio.to_thread(send_email_sync, smtp_cfg, to_addr, subject, text_body, html_body)


PREVIEW_TEMPLATES = (
    "welcome",
    "renewed",
    "remind_3d",
    "due_today",
    "suspended",
    "warn_delete",
    "deleted",
    "reset_password",
    "password_reset_code",
    "security_mfa",
    "security_totp_enabled",
    "security_totp_disabled",
    "security_passkey_added",
    "security_passkey_deleted",
    "security_password_changed",
    "test",
)


def render_email_preview(template_kind: str, smtp_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """Renders an HTML email preview with sample data without sending an email."""
    kind = (template_kind or "").strip().lower()
    if kind not in PREVIEW_TEMPLATES:
        raise ValueError(f"Plantilla de correo desconocida: '{template_kind}'")

    cfg = smtp_cfg or {}
    panel_url = str(cfg.get("panel_url") or "https://panel.dockraft.local").strip()
    support_contact = str(cfg.get("support_contact") or "Discord: @soporte").strip()
    logo_uri = _get_logo_data_uri()
    server_name = "Survival VIP"
    username = "cliente_demo"
    display_name = "Carlos Pérez"
    plan_name = "Plan Diamante 4GB"
    due_date = "2027-01-15"
    delete_date = "2027-01-23"
    billing_summary = _format_billing_summary("recurring", "monthly", 15.0, "USD", due_date)

    if kind == "test":
        subject = "[Dockraft] Correo de prueba SMTP"
        html_body = _render_email_shell(
            title="Prueba SMTP exitosa",
            accent="#3ca374",
            status_label="Prueba SMTP",
            cta_bg="#3ca374",
            cta_color="#101214",
            logo_src=logo_uri,
            intro_text="Este es un correo de prueba enviado desde la configuración global SMTP de tu panel.",
            detail_text="Los correos de bienvenida, renovaciones y avisos de facturación se enviarán usando este servidor.",
            panel_url=panel_url,
            support_contact=support_contact,
        )
        return {"template": kind, "subject": subject, "html": html_body}

    if kind == "welcome":
        subject = f"[Dockraft] Tu servidor '{server_name}' está listo"
        html_body = _render_email_shell(
            title=f"¡Tu servidor {server_name} está listo!",
            accent="#3ca374",
            status_label="Servidor listo",
            cta_bg="#3ca374",
            cta_color="#101214",
            logo_src=logo_uri,
            greeting_name=display_name,
            intro_text="estos son tus datos de acceso y recursos asignados:",
            rows=[
                ("Usuario", username, True),
                ("Contraseña temporal", "Dk-Demo9x2Q", True),
                ("Servidor", server_name, False),
                ("Plan", plan_name, False),
                ("Conexión", "play.tuservidor.com:25565", True),
                ("Recursos", "4.0 GB (4096 MB) RAM · 2 vCPU · 20 GB Disco", False),
                ("Facturación", billing_summary, False),
            ],
            panel_url=panel_url,
            cta_label="Abrir Panel",
            support_contact=support_contact,
            footer_note="Si recibiste una contraseña temporal, te recomendamos cambiarla desde Mi Cuenta al iniciar sesión.",
        )
        return {"template": kind, "subject": subject, "html": html_body}

    security_preview_map = {
        "security_mfa": ("totp_enabled", "2FA (TOTP) / Passkey"),
        "security_totp_enabled": ("totp_enabled", "TOTP (App autenticadora)"),
        "security_totp_disabled": ("totp_disabled", "TOTP desactivado"),
        "security_passkey_added": ("passkey_added", "Passkey: Windows Hello / Laptop"),
        "security_passkey_deleted": ("passkey_deleted", "Passkey: Windows Hello / Laptop"),
        "security_password_changed": ("password_changed", "Restablecimiento por correo"),
    }
    if kind in security_preview_map:
        ev_key, sample_detail = security_preview_map[kind]
        subject, title, accent, status_label, intro_text, detail_text = _SECURITY_MFA_EVENTS[ev_key]
        html_body = _render_email_shell(
            title=title,
            accent=accent,
            status_label=status_label,
            cta_bg=accent,
            cta_color="#101214",
            logo_src=logo_uri,
            greeting_name=display_name,
            intro_text=intro_text,
            detail_text=detail_text,
            rows=[
                ("Usuario", username, True),
                ("Detalle", sample_detail, False),
                ("Dirección IP", "127.0.0.1", True),
            ],
            panel_url=panel_url,
            cta_label="Revisar Mi Cuenta",
            support_contact=support_contact,
            template_name="security_alert.html",
        )
        return {"template": kind, "subject": subject, "html": html_body}

    if kind == "password_reset_code":
        subject = "[Dockraft] Código para restablecer tu contraseña"
        html_body = _render_email_shell(
            title="Restablecer Contraseña",
            accent="#3ca374",
            status_label="Verificación",
            cta_bg="#3ca374",
            cta_color="#101214",
            logo_src=logo_uri,
            greeting_name=display_name,
            intro_text="usa el siguiente código en la pantalla de inicio de sesión para establecer una nueva contraseña:",
            rows=[
                ("Usuario", username, True),
                ("IP solicitante", "127.0.0.1", True),
            ],
            panel_url=panel_url,
            cta_label="Ir al Panel",
            support_contact=support_contact,
            template_name="password_reset_code.html",
            extra_context={"reset_code": "482916", "expires_minutes": 15},
        )
        return {"template": kind, "subject": subject, "html": html_body}

    if kind == "reset_password":
        subject = "[Dockraft] Tu contraseña ha sido restablecida"
        html_body = _render_email_shell(
            title="Contraseña Restablecida",
            accent="#6ea8d8",
            status_label="Seguridad",
            cta_bg="#6ea8d8",
            cta_color="#101214",
            logo_src=logo_uri,
            greeting_name=display_name,
            intro_text="se ha generado una nueva contraseña temporal para tu cuenta.",
            detail_text="Inicia sesión con las credenciales abajo y cámbiala desde tu perfil por seguridad.",
            rows=[
                ("Usuario", username, True),
                ("Contraseña temporal", "Dk-Temp48Zr", True),
            ],
            panel_url=panel_url,
            cta_label="Iniciar Sesión",
            support_contact=support_contact,
        )
        return {"template": kind, "subject": subject, "html": html_body}

    lifecycle_map = {
        "remind_3d": (
            f"[Dockraft] Tu servidor '{server_name}' vence en 3 día(s)",
            "#d99b38",
            "Por vencer",
            "#d99b38",
            "#101214",
            f"Recordatorio: tu servidor '{server_name}' vence el {due_date} (en 3 día(s)).",
            "Por favor realiza tu renovación a tiempo para evitar la suspensión automática del servicio.",
            "Abrir Panel",
            "",
        ),
        "due_today": (
            f"[Dockraft] Tu servidor '{server_name}' vence HOY ({due_date})",
            "#d99b38",
            "Vence hoy",
            "#d99b38",
            "#101214",
            f"Tu servidor '{server_name}' vence hoy ({due_date}).",
            "Si no se registra la renovación hoy, el servicio se suspenderá automáticamente mañana.",
            "Abrir Panel",
            "",
        ),
        "suspended": (
            f"[Dockraft] Servidor '{server_name}' suspendido por falta de pago",
            "#d45b5b",
            "Suspendido",
            "#bd4848",
            "#ffffff",
            f"Tu servidor '{server_name}' ha sido suspendido automáticamente porque venció el {due_date}.",
            f"Aún puedes entrar al panel (pestañas Respaldos y Archivos) para descargar tus datos o contactar al administrador para renovar. Si no se renueva, se eliminará el {delete_date}.",
            "Descargar Respaldos / Archivos",
            delete_date,
        ),
        "warn_delete": (
            f"[Dockraft] AVISO FINAL: '{server_name}' se eliminará mañana ({delete_date})",
            "#d45b5b",
            "Aviso final",
            "#bd4848",
            "#ffffff",
            f"Tu servidor '{server_name}' lleva varios días suspendido y será eliminado permanentemente mañana ({delete_date}).",
            "Si deseas conservar tu mundo, plugins o respaldos, inicia sesión en el panel HOY (Respaldos -> Descargar / Archivos) y descarga tus datos antes del borrado definitivo.",
            "Descargar mis Datos Ahora",
            delete_date,
        ),
        "deleted": (
            f"[Dockraft] Servidor '{server_name}' eliminado tras finalizar el plazo de gracia",
            "#6b7280",
            "Eliminado",
            "#2c313a",
            "#e5e7eb",
            f"El plazo de gracia para '{server_name}' finalizó el {delete_date} y el servidor junto con sus archivos ha sido eliminado.",
            "Si deseas contratar un nuevo servidor en el futuro, contáctanos.",
            "Ir al Panel",
            delete_date,
        ),
        "renewed": (
            f"[Dockraft] Renovación confirmada para '{server_name}'",
            "#3ca374",
            "Renovado",
            "#3ca374",
            "#101214",
            f"¡Gracias! Se ha registrado la renovación de tu servidor '{server_name}'.",
            f"Tu servicio se encuentra activo y al día hasta el {due_date}.",
            "Abrir Panel",
            "",
        ),
    }

    subject, accent, status_label, cta_bg, cta_color, lead, detail, cta_label, del_date = lifecycle_map[kind]
    rows: List[Tuple[str, str, bool]] = [
        ("Servidor", server_name, False),
        ("Usuario", username, True),
        ("Plan", plan_name, False),
        ("Facturación", billing_summary, False),
    ]
    if del_date:
        rows.append(("Eliminación programada", del_date, True))

    html_body = _render_email_shell(
        title=subject.replace("[Dockraft] ", ""),
        accent=accent,
        status_label=status_label,
        cta_bg=cta_bg,
        cta_color=cta_color,
        logo_src=logo_uri,
        greeting_name=display_name,
        intro_text=lead,
        detail_text=detail,
        rows=rows,
        panel_url=panel_url,
        cta_label=cta_label,
        support_contact=support_contact,
    )
    return {"template": kind, "subject": subject, "html": html_body}
