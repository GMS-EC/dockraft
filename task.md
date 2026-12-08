# Tareas Pendientes y Mejoras — Dockraft

Lista de correcciones, mejoras de correos/Telegram, funcionalidades de facturación y limpieza técnica detectadas tras la reorganización del Hub Admin.

---

## 1. Fallas detectadas (Prioridad Alta)

- [x] **Eliminar bloque duplicado en `web/static/js/admin.js`**
  - Los métodos del monitor (`initNetworkMonitor`, `fetchNetworkHistory`, `renderNetworkTable`, `redrawResourceChart`, etc.) están duplicados (~890 líneas a partir de la línea ~603 y repetidos desde la ~1494). Conservar una sola implementación limpia.
- [x] **Eliminar función duplicada en `app/core/mailer.py`**
  - `send_billing_lifecycle_email` aparece definida dos veces (líneas ~101 y ~361). Dejar una única definición.
- [x] **Arreglar botón `Editar` en la pestaña Facturación**
  - Actualmente `Admin.openInstanceModal(id)` abre `#admin-instance-form-card`, que está dentro de `#tab-hub-servers` (oculto mientras está activa `#tab-hub-billing`). Hacer que al pulsar **Editar** desde **Facturación** se cambie de pestaña o se abra un modal de edición visible en cualquier pestaña.
- [x] **Completar las 7 claves `data-i18n` faltantes (ES/EN)**
  - Agregar al diccionario las claves usadas en `web/templates/tabs/admin.html` y `web/templates/tabs/webhooks.html`:
    - `admin_field_cpu`
    - `admin_field_disk`
    - `admin_field_display_address`
    - `admin_field_owner`
    - `admin_field_port`
    - `admin_field_ram`
    - `t_webhook_subtitle_discord`
- [x] **Corregir caso borde de suspensión en `app/core/billing_lifecycle.py`**
  - En la etapa `suspended`, quitar `and ref_today < delete_date` (dejar `if ref_today >= suspend_day:`) para que, si el panel estuvo apagado varios días y arranca justo en `delete_date`, el servidor también quede suspendido mientras se envía el aviso de 1 día.

---

## 2. Mejoras a Correos (SMTP) y Notificaciones de Telegram (Prioridad Media-Alta)

### Correos para Clientes (SMTP)
- [x] **Correo de confirmación al renovar un servidor (`POST /api/admin/billing/{instance_id}/renew`)**
  - Enviar correo automático al cliente confirmando que su pago/renovación fue aplicada, mostrando plan, ciclo, monto y nueva fecha de próximo cobro.
- [x] **Mejorar diseño y claridad de las plantillas SMTP (`app/core/mailer.py`)**
  - Unificar cabecera, tipografía, espaciado y botón de acceso directo al panel (`panel_url`) en todos los correos: bienvenida, recordatorio 3 días antes, vence hoy, suspensión, aviso final de descarga 1 día antes, eliminación y renovación.
  - Incluir en los correos de suspensión y aviso final instrucciones claras para entrar al panel y descargar mundos/respaldos antes del borrado definitivo.
  - Agregar soporte opcional de nombre de marca/soporte o firma configurable en la configuración SMTP.

### Notificaciones de Telegram para el Administrador
- [x] **Mejorar formato y contexto de las alertas Telegram (`app/core/admin_notifications.py`)**
  - Incluir severidad visual (`🔴`, `🟡`, `🟢`, `ℹ️`), nombre del servidor, cliente propietario, plan, puerto/IP de conexión y acción recomendada.
- [x] **Ampliar eventos operativos hacia Telegram del Admin**
  - Notificar creación de nuevos servidores (cliente + plan + vencimiento).
  - Notificar suspensión y reactivación manual realizada desde el Hub.
  - Notificar fallos en respaldos automáticos o errores en tareas programadas (`task_scheduler` / `backup_manager`).
- [x] **Mejorar estado y diagnóstico en la pestaña `Notificaciones`**
  - Indicar exactamente qué campo falta cuando SMTP o Telegram están incompletos (ej. "Falta Bot Token", "Falta Chat ID", "Falta Host SMTP"), y permitir abrir las tarjetas relevantes sin confusión.

---

## 3. Funcionalidades de Facturación y UX del Panel (Prioridad Media)

- [x] **Edición de facturación desde la pestaña `Facturación`**
  - Permitir editar `plan_name`, `billing_cycle`, `billing_amount`, `next_billing_date` y `billing_status` directamente desde **Facturación** (ya soportado por `PUT /api/admin/instances/{id}`).
- [x] **Botón rápido `Suspender / Reactivar` por fila en `Facturación`**
  - Permitir suspender o reactivar manualmente un servidor desde la misma tabla de vencimientos.
- [x] **Aviso visible para el cliente en su servidor cuando esté suspendido o próximo a vencer**
  - Mostrar en el banner de servidor suspendido la fecha programada de eliminación (`delete_scheduled_date`) y recordar que puede descargar sus archivos/respaldos antes de esa fecha.
- [x] **Recálculo o confirmación de monto al cambiar ciclo sobre un plan en `Crear servidor`**
  - Al seleccionar un plan mensual y cambiar el ciclo a Trimestral/Semestral/Anual, mostrar o ajustar el monto proporcional (o permitir confirmarlo) en lugar de mantener el precio mensual base sin aviso.

---

## 4. Limpieza y Simplificación (Prioridad Baja)

- [x] **Simplificar `Webhooks` de cada servidor (`web/templates/tabs/webhooks.html`)**
  - Al quedar únicamente Discord por servidor, eliminar el modal intermedio `#webhooks-channels-modal` y mostrar la tarjeta/configuración de Discord directamente en 1 clic encima de los eventos.
- [x] **Limpiar claves i18n huérfanas en `web/static/js/i18n-ext/i18n-admin.js`**
  - Retirar claves que ya no existen en el HTML (`create_srv_id_label`, `create_srv_send_email`) manteniendo paridad 100% ES/EN.

---

## 5. Correcciones Críticas y Seguridad (v2.1.0)

- [x] **Corregir persistencia de `INSTANCES_DIR` en `docker-compose.yml` y aclarar `.env.example`**
  - Fijar `INSTANCES_DIR=/server_instances` dentro del contenedor para que no se pierdan instancias al recrear el contenedor si `.env` define `INSTANCES_DIR=./instances`.
- [x] **Permitir descarga de carpetas en `.zip` desde `GET /api/files/download` para clientes suspendidos**
  - Habilitar descarga `.zip` al vuelo de carpetas (ej. `world`), habilitar el botón/menú en `files.js` para directorios y añadir accesos rápidos a Archivos/Respaldos en el banner de suspensión.
- [x] **Validar dominio/HTTPS contra SSRF en Webhooks de Discord y limpiar legado**
  - Validar `https://discord.com/api/webhooks/...` (y dominios oficiales de Discord), restringir la API per-servidor a solo Discord y limpiar código muerto en `web/static/js/webhooks.js`.
- [x] **Cifrar en reposo contraseña SMTP y Bot Token de Telegram en SQLite (`kv_meta`)**
  - Cifrado autenticado (`enc1$`) derivado de `SECRET_KEY` con migración transparente de valores existentes en texto plano.

---

## 6. Operación, Facturación y UX (v2.1.0)

- [x] **Respaldo descargable de la base de datos SQLite (`GET /api/admin/db/backup`)**
  - Copia consistente vía `sqlite3.backup` descargable desde el Hub Admin.
- [x] **Envío por correo al restablecer contraseña, reenvío de bienvenida y login multi-usuario**
  - Opción `send_email` en `POST /api/admin/users/{id}/reset-password`, endpoint/botón `POST /api/admin/instances/{id}/resend-welcome` y pie de página adaptado a `MULTI_USER` en `login.html`.
- [x] **Historial de pagos/renovaciones (`billing_payments`), filtro `Suspendidos` y buscador en Facturación**
  - Registrar cada renovación en SQLite y mostrar la tabla histórica + filtros en la pestaña Facturación.
- [x] **Registro de últimos envíos SMTP/Telegram (`notification_logs`) visible en Notificaciones**
  - Persistir estado de envíos recientes y mostrarlos en una sección colapsable en la pestaña Notificaciones.

---

## 7. CI/CD, PWA, Changelog y Verificación de Actualización (v2.0.0 → v2.1.0)

- [x] **Reforzar `.github/workflows/ci-cd.yml` y `.github/workflows/release.yml`**
  - Ejecutar CI (`pytest` + `node --check`) en `dev`, restringir Docker Hub a `main`/tags y exigir que `test` pase antes de etiquetar/publicar releases.
- [x] **Actualizar caché PWA en `web/static/sw.js` (`dockraft-v18`)**
- [x] **Actualizar `CHANGELOG.md` a versión `2.1.0` con notas claras de actualización**
- [x] **Agregar pruebas de regresión y prueba de migración real desde esquema SQLite v2.0.0 + `.env` heredado**

---

## 8. Plantillas HTML Jinja2, Vista Previa SMTP y Documentación (`README.md`)

- [x] **Plantilla HTML Jinja2 (`web/templates/emails/base_email.html`) y migración de `app/core/mailer.py`**
  - Maquetación en `<table>` compatible con Gmail/Outlook, autoescape Jinja2 y soporte de las 9 plantillas.
- [x] **Vista previa en vivo en Administración → Notificaciones (`GET /api/admin/smtp/preview` + modal iframe `sandbox=""`)**
- [x] **Actualizar `README.md` (ES/EN) con arquitectura Multi-Instancia Hub, guía rápida y variables actuales**

---

## 9. Protección y Limitación Activa de Recursos (CPU, RAM y Disco)

- [x] **Afinidad de CPU y prioridad por instancia (`app/core/process_manager.py`)**
  - Distribución determinista de núcleos (`cpu_affinity`) entre el proceso y sus hijos + `nice(5)` en POSIX para clientes.
- [x] **Límite off-heap Java (`-XX:MaxDirectMemorySize`) y watchdog RSS en vivo para Bedrock/Java**
  - Detención limpia tras 3 muestras sostenidas por encima del límite (`_intentional_stop=True` + alerta Telegram crítica).
- [x] **Vigilante de cuota de disco pre-arranque y en vivo (`app/core/process_manager.py`, `app/core/metrics_manager.py`, `app/routers/server.py`)**
  - Bloqueo al iniciar si supera el 105%, aviso al 95% (con enfriamiento de 30 min) y detención automática al 105%.
- [x] **Pruebas unitarias en `tests/test_resource_guard.py` y documentación en `CHANGELOG.md` / `README.md`**
- [x] **Notificaciones persistentes en panel por instancia (`instance_alerts` + botón manual `Entendido`)**
  - Avisos de RAM/Disco visibles cada vez que el administrador del servidor entra al panel hasta que los cierre manualmente (sin molestar a los jugadores en el juego).
- [x] **Aislamiento y exactitud de métricas internas por servidor (`process_manager.py`, `network_monitor.py`, `file_manager.py`)**
  - Cálculo de disco por instancia en hilo separado sin perder `instance_scope` (omitiendo symlinks), detección exacta de PIDs sin colisión de prefijo (`DOCKRAFT_INSTANCE_ID` + límite de ruta), caché persistente de procesos hijos (Forge/NeoForge) con normalización de CPU % por núcleos asignados y ocultamiento de métricas globales del host a clientes.
