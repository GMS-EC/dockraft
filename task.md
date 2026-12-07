# Tareas Pendientes y Mejoras — Dockraft

Lista de correcciones, mejoras de correos/Telegram, funcionalidades de facturación y limpieza técnica detectadas tras la reorganización del Hub Admin.

---

## 1. Fallas detectadas (Prioridad Alta)

- [ ] **Eliminar bloque duplicado en `web/static/js/admin.js`**
  - Los métodos del monitor (`initNetworkMonitor`, `fetchNetworkHistory`, `renderNetworkTable`, `redrawResourceChart`, etc.) están duplicados (~890 líneas a partir de la línea ~603 y repetidos desde la ~1494). Conservar una sola implementación limpia.
- [ ] **Eliminar función duplicada en `app/core/mailer.py`**
  - `send_billing_lifecycle_email` aparece definida dos veces (líneas ~101 y ~361). Dejar una única definición.
- [ ] **Arreglar botón `Editar` en la pestaña Facturación**
  - Actualmente `Admin.openInstanceModal(id)` abre `#admin-instance-form-card`, que está dentro de `#tab-hub-servers` (oculto mientras está activa `#tab-hub-billing`). Hacer que al pulsar **Editar** desde **Facturación** se cambie de pestaña o se abra un modal de edición visible en cualquier pestaña.
- [ ] **Completar las 7 claves `data-i18n` faltantes (ES/EN)**
  - Agregar al diccionario las claves usadas en `web/templates/tabs/admin.html` y `web/templates/tabs/webhooks.html`:
    - `admin_field_cpu`
    - `admin_field_disk`
    - `admin_field_display_address`
    - `admin_field_owner`
    - `admin_field_port`
    - `admin_field_ram`
    - `t_webhook_subtitle_discord`
- [ ] **Corregir caso borde de suspensión en `app/core/billing_lifecycle.py`**
  - En la etapa `suspended`, quitar `and ref_today < delete_date` (dejar `if ref_today >= suspend_day:`) para que, si el panel estuvo apagado varios días y arranca justo en `delete_date`, el servidor también quede suspendido mientras se envía el aviso de 1 día.

---

## 2. Mejoras a Correos (SMTP) y Notificaciones de Telegram (Prioridad Media-Alta)

### Correos para Clientes (SMTP)
- [ ] **Correo de confirmación al renovar un servidor (`POST /api/admin/billing/{instance_id}/renew`)**
  - Enviar correo automático al cliente confirmando que su pago/renovación fue aplicada, mostrando plan, ciclo, monto y nueva fecha de próximo cobro.
- [ ] **Mejorar diseño y claridad de las plantillas SMTP (`app/core/mailer.py`)**
  - Unificar cabecera, tipografía, espaciado y botón de acceso directo al panel (`panel_url`) en todos los correos: bienvenida, recordatorio 3 días antes, vence hoy, suspensión, aviso final de descarga 1 día antes, eliminación y renovación.
  - Incluir en los correos de suspensión y aviso final instrucciones claras para entrar al panel y descargar mundos/respaldos antes del borrado definitivo.
  - Agregar soporte opcional de nombre de marca/soporte o firma configurable en la configuración SMTP.

### Notificaciones de Telegram para el Administrador
- [ ] **Mejorar formato y contexto de las alertas Telegram (`app/core/admin_notifications.py`)**
  - Incluir severidad visual (`🔴`, `🟡`, `🟢`, `ℹ️`), nombre del servidor, cliente propietario, plan, puerto/IP de conexión y acción recomendada.
- [ ] **Ampliar eventos operativos hacia Telegram del Admin**
  - Notificar creación de nuevos servidores (cliente + plan + vencimiento).
  - Notificar suspensión y reactivación manual realizada desde el Hub.
  - Notificar fallos en respaldos automáticos o errores en tareas programadas (`task_scheduler` / `backup_manager`).
- [ ] **Mejorar estado y diagnóstico en la pestaña `Notificaciones`**
  - Indicar exactamente qué campo falta cuando SMTP o Telegram están incompletos (ej. "Falta Bot Token", "Falta Chat ID", "Falta Host SMTP"), y permitir abrir las tarjetas relevantes sin confusión.

---

## 3. Funcionalidades de Facturación y UX del Panel (Prioridad Media)

- [ ] **Edición de facturación desde la pestaña `Facturación`**
  - Permitir editar `plan_name`, `billing_cycle`, `billing_amount`, `next_billing_date` y `billing_status` directamente desde **Facturación** (ya soportado por `PUT /api/admin/instances/{id}`).
- [ ] **Botón rápido `Suspender / Reactivar` por fila en `Facturación`**
  - Permitir suspender o reactivar manualmente un servidor desde la misma tabla de vencimientos.
- [ ] **Aviso visible para el cliente en su servidor cuando esté suspendido o próximo a vencer**
  - Mostrar en el banner de servidor suspendido la fecha programada de eliminación (`delete_scheduled_date`) y recordar que puede descargar sus archivos/respaldos antes de esa fecha.
- [ ] **Recálculo o confirmación de monto al cambiar ciclo sobre un plan en `Crear servidor`**
  - Al seleccionar un plan mensual y cambiar el ciclo a Trimestral/Semestral/Anual, mostrar o ajustar el monto proporcional (o permitir confirmarlo) en lugar de mantener el precio mensual base sin aviso.

---

## 4. Limpieza y Simplificación (Prioridad Baja)

- [ ] **Simplificar `Webhooks` de cada servidor (`web/templates/tabs/webhooks.html`)**
  - Al quedar únicamente Discord por servidor, eliminar el modal intermedio `#webhooks-channels-modal` y mostrar la tarjeta/configuración de Discord directamente en 1 clic encima de los eventos.
- [ ] **Limpiar claves i18n huérfanas en `web/static/js/i18n-ext/i18n-admin.js`**
  - Retirar claves que ya no existen en el HTML (`create_srv_id_label`, `create_srv_send_email`) manteniendo paridad 100% ES/EN.
