# Dockraft — TODO & Project Roadmap (`v2.2.0`)

Documento vivo con el estado del desarrollo, pendientes de validación/lanzamiento y reglas clave del repositorio.

---

## Reglas del Repositorio

- **Rama de trabajo**: `dev`.
- **NUNCA** hacer commit directo, merge ni push a `main`. Todo se trabaja en `dev` y se integra a `main` únicamente mediante Pull Request cuando el mantenedor lo confirme.
- **Verificación antes de commitear**:
  - Sintaxis JS: `for f in web/static/js/*.js web/static/js/i18n-ext/*.js; do node --check "$f" || exit 1; done`
  - Compilación Python: `.venv/bin/python -m compileall -q app/` (Windows: `.\.venv\Scripts\python.exe -m compileall -q app/`)
  - Pruebas completas: `.venv/bin/python -m pytest -q` (Windows: `.\.venv\Scripts\python.exe -m pytest -q`)
  - Mantener paridad estricta **ES/EN** en `web/static/js/i18n.js` y `web/static/js/i18n-ext/*.js`.

---

## Completado en `v2.2.0`

### Funcionalidades Principales
- [x] **Espera configurable (`pre_command_delay_seconds`) y pre/post comandos** en Tareas Programadas y Políticas de Respaldo (`0–3600` s, SQLite + ejecución asíncrona no bloqueante).
- [x] **Auto-reinicio inteligente y protección Crash-Loop** configurable (`crash_max_retries`, `crash_window_seconds`, `crash_restart_delay_seconds`), alerta `crash_loop_stopped` y notificación Telegram.
- [x] **Soporte nativo de Velocity Proxy + Asistente de Enlace y Editor Guiado**:
  - Instalación/actualización desde PaperMC, Java 21, `velocity.toml`, enlace en 1 clic con servidores Paper/Purpur/Spigot (`POST /api/server/velocity/link`) y editor guiado (`GET/PUT /api/server/guided-config`).
- [x] **Sub-usuarios con permisos granulares por servidor (RBAC)**:
  - Tabla `instance_members` con 8 permisos (`console`, `power`, `players`, `files`, `backups`, `tasks`, `settings`, `installer`) y enforcement central en middleware HTTP + WebSocket `/ws/console`.
- [x] **Seguridad avanzada: 2FA (TOTP), Passkeys (WebAuthn), Sesiones Activas y Recuperación por Correo**:
  - TOTP RFC 6238 con QR SVG offline (`segno`) y 8 códigos de recuperación; Passkeys (`webauthn`) con botón estilo GitHub en `/login`; edición de perfil propio (`PUT /api/auth/me`); historial y cierre individual de sesiones (`user_sessions`); plantillas HTML dedicadas (`security_alert.html`, `password_reset_code.html`) y recuperación de contraseña por código de 6 dígitos en `MULTI_USER=true`.
- [x] **Presupuesto dedicado de recursos, KPI de disco y Monitor enfocado en Dockraft**:
  - Variables `DOCKRAFT_MAX_RAM_GB`, `DOCKRAFT_MAX_CPU_CORES` y `DOCKRAFT_MAX_DISK_GB` con bloqueo de sobre-asignación (`400`), tarjeta KPI **Disco Asignado / Límite** en el Dashboard del Hub y medición app-scoped de CPU, RAM y tráfico de red con etiquetas actualizadas a **Dockraft**.
- [x] **Ediciones de servidor (`Java` / `Bedrock` / `Geyser`), doble dirección Playit y selector interactivo de puertos**:
  - Soporte en Planes e Instancias (`server_edition`, `bedrock_port` y `bedrock_display_address` en SQLite) para `MULTI_USER=false` y `true`: asignación automática de puerto TCP (`Java`), UDP (`Bedrock`) o ambos (`Geyser / Crossplay`) desde `MC_JAVA_PORTS` / `MC_BEDROCK_PORTS`, doble dirección IP/Dominio para Geyser, formularios reorganizados en 3 bloques limpios, chips compactos libres/ocupados y filtrado automático en el Instalador.
- [x] **Gestión rápida de Whitelist en la pestaña Jugadores**:
  - Barra rápida de Whitelist (`Activar / Desactivar`, contador y `Añadir existentes`), botón instantáneo `+ WL` / `✓ WL` por jugador y casilla opcional al registrar jugadores, compatible con Java (`whitelist.json` / `white-list`) y Bedrock (`allowlist.json` / `allow-list`) en línea y fuera de línea.
- [x] **Aislamiento mono-usuario (`MULTI_USER=false`), arranque limpio y limpieza general**:
  - Ocultamiento y bloqueo `403` de Facturación, Planes y recuperación por correo en modo mono-usuario; instalaciones nuevas inician con **0 servidores** en el Hub; `.env.example`, `docker-compose.yml` y `README.md` simplificados y comentados; pulido móvil (`≤ 640px`); caché PWA `dockraft-v20`; limpieza de código muerto.
- [x] **Empaquetado Desktop (PyInstaller)** actualizado en `packaging/windows/*.spec` y `packaging/linux/dockraft.spec` (`webauthn`, `cbor2`, `segno`, `yaml`).
- [x] **Documentación y pruebas**: `CHANGELOG.md`, `README.md` (ES/EN) y suite completa pasando (**266 passed** en entorno limpio CI).

---

## Pendiente antes del Release `v2.2.0` (PR `dev` → `main`)

- [ ] **Pruebas manuales en navegador**:
  - **Tareas y Respaldos**: crear tarea con `pre_command` + `pre_command_delay_seconds` y validar persistencia al recargar.
  - **Velocity Proxy**: probar instalación, Asistente de Enlace Velocity ↔ Paper/Purpur y Editor Guiado en Ajustes.
  - **Sub-usuarios (RBAC)**: invitar colaborador con permisos restringidos y verificar bloqueo visual, HTTP y WebSocket `/ws/console`.
  - **Cuenta y Seguridad**: probar 2FA + 8 códigos de recuperación, Passkeys (en `localhost` o HTTPS), cierre de sesiones activas, vista previa de correos de seguridad y cambio de idioma `ES`/`EN`.
  - **Dashboard y Monitor**: comprobar KPI de disco, límites `DOCKRAFT_MAX_*` y gráficas de CPU/RAM/Red de Dockraft.
  - **Jugadores (Whitelist)**: probar activar/desactivar Whitelist, botón `+ WL`/`✓ WL` por jugador y `Añadir existentes` con servidor encendido y apagado.
- [ ] **Validación de imagen Docker**:
  - Construir la imagen (`docker build -t dockraft:dev .`) verificando `.dockerignore`, `requirements.txt` (`webauthn`, `segno`, `pyyaml`) y arranque limpio con `PUID`/`PGID`.
- [ ] **Validación de empaquetado Desktop (opcional / CI)**:
  - Confirmar compilación de artefactos Windows/Linux en `.github/workflows/release.yml` con PyInstaller.
- [ ] **Pull Request `dev` → `main` y tag `v2.2.0`** (solo tras confirmación explícita).
