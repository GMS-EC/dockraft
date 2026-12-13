# Registro de Cambios (Changelog)

Todos los cambios notables en **Dockraft** se documentan en este archivo.
El formato se basa en [Keep a Changelog](https://keepachangelog.com/es-ES/1.0.0/) y este proyecto se adhiere a [Semantic Versioning](https://semver.org/lang/es/).

---

## [2.2.2] - 2026-12-13

### Corregido (Fixed)
- **Interfaz Móvil Completa y Lectura de Consola (`web/static/css/redesign.css`, `web/static/css/style.css`, `web/templates/tabs/console.html`):**
  - Corregida la cascada en `redesign.css` que sobrescribía las reglas responsive de `style.css` en pantallas `≤ 768px` y `≤ 480px`, restaurando padding compacto en `.main-container`, `.card`, `.stat-box` y `.app-footer`, así como rejillas seguras (`minmax(min(100%, ...), 1fr)`) en `.grid-2` y `.grid-4` para eliminar recortes horizontales.
  - Ajustado el tamaño de texto de la consola en móviles (`.terminal-body` a `0.72rem` en `≤ 768px` y `0.67rem` en `≤ 480px` con `word-break: break-word; overflow-wrap: anywhere`), añadida envoltura en `.terminal-actions` y `#console-crash-alert`, `min-width: 0` en `.terminal-input` para no desplazar el botón **Enviar**, y optimización del autocompletado (`.terminal-autocomplete-box`, ocultando la insignia `Tab` en `≤ 640px`).
  - Ajustada la cabecera móvil (`≤ 1140px`, `≤ 640px`, `≤ 480px`) para truncar nombres de instancia/usuario largos sin cortar el botón de cierre de sesión, y compactado el card de `/login` (`.dockraft-login-card`) en pantallas pequeñas.
- **Responsividad en Pestañas y Modales (`web/templates/tabs/{metrics,files,logs,backups,webhooks,settings,installer}.html`, `web/templates/components/{banner,modals}.html`):**
  - Eliminado `white-space: nowrap` en `#metric-kpi-uptime-val` usando `clamp(...)` y `overflow-wrap: anywhere` para evitar desbordes de uptime; centrado de `#metrics-empty-overlay`.
  - Añadido `flex-wrap: wrap` y anchos seguros (`min-width: min(100%, ...)`) en buscadores y barras de **Archivos**, **Registros**, **Tareas**, **Respaldos**, **Webhooks**, **Instalador** (`.channel-pills`, `.modpack-mode-pills`, chips de RAM y botón `#btn-install-server` al 100% en móviles), **Ajustes** (`.crash-loop-inputs-grid` apilada en `≤ 480px`), banner de suspensión y todos los `.modal-footer` y modales (`.build-compare-grid`, Passkeys/2FA y diagnóstico).
- **Caché PWA actualizada** a `dockraft-v22` en `web/static/sw.js` (y aserción en `tests/test_tasks_and_cache.py`).

---

## [2.2.1] - 2026-12-08

### Añadido (Added)
- **Autocompletado de Comandos con `Tab` en Consola (`app/routers/server.py`, `app/core/process_manager.py`, `web/templates/tabs/console.html`, `web/static/js/console.js`, `web/static/css/style.css`):**
  - Nuevo endpoint `GET /api/server/commands` y lista en vivo de jugadores conectados (`online_player_names`) en los stats de WebSocket para sugerencias contextuales en tiempo real.
  - Desplegable flotante sobre la barra de consola estilo Minecraft: `Tab` / `Shift+Tab` para completar y ciclar comandos y argumentos (con o sin `/`), soporte para Java, Bedrock y Velocity, detección automática de comandos de `plugins/*.jar` (`plugin.yml`), mods populares (`Cobblemon`, `Spark`, `LuckPerms`, `FTB`, `WorldEdit`, `Chunky`, etc.) e historial reciente, además de autocompletado de jugadores online/conocidos, selectores (`@a`, `@p`, `@r`, `@s`, `@e`), modos de juego, `gamerule`, `effect`, `time`, `weather`, `whitelist`/`allowlist` y objetos en `give`.
- **Registros de Auditoría Ampliados (`app/core/process_manager.py`, `app/routers/players.py`, `app/routers/server.py`, `app/routers/tasks.py`, `web/templates/tabs/logs.html`, `web/static/js/logs.js`, `web/static/js/i18n.js`):**
  - Registro automático de conexiones y desconexiones de jugadores (`players`), comandos ejecutados in-game (`issued server command`), acciones de moderación (`kick`, `ban`, `pardon`, `op`, `deop`, `whitelist`), cambios de configuración (`config`, `server.properties`, eliminación de servidor), tareas creadas/eliminadas/ejecutadas y errores/caídas en consola (`errors`, con deduplicación y rate-limit).
  - Nuevos filtros rápidos **Jugadores** y **Errores** en la pestaña **Registros**.
- **Subida Fragmentada (4 MB) y Operaciones de Archivo en Segundo Plano (`app/routers/server.py`, `app/routers/files.py`, `app/core/file_manager.py`, `app/core/fs_utils.py`, `web/static/js/installer.js`, `web/static/js/files.js`, `web/templates/tabs/files.html`, `web/templates/components/modals.html`):**
  - Subida por fragmentos idempotentes de **4 MB** (`chunk_offset`, timeout 90s y hasta 4 reintentos) compatible con Cloudflare/Nginx para archivos `.zip` de varios GB tanto en **Importar Servidor** como en **Archivos**.
  - Extracción y compresión (`unzip`, `compress`, `bulk-compress` e importación de servidor) ejecutadas en hilos dedicados con barra de progreso en vivo (`GET /api/server/import/status` y `GET /api/files/jobs/status`), reconexión automática al volver a la pestaña, aplanado automático de subcarpeta contenedora, límite de `500,000` entradas y `max_ratio=500.0` compatible con archivos de región `.mca`.
  - Modal de **Importar Servidor** adaptado dinámicamente a la edición de la instancia (`Java`, `Bedrock`, `Geyser`) con barra de progreso, velocidad y ETA.
- **Detección Automática de Motor, Versión de Minecraft y Java al Importar/Arrancar (`app/routers/server.py`, `app/core/downloader.py`, `app/core/process_manager.py`):**
  - Reconoce automáticamente servidores **Fabric**, **Quilt**, **Velocity**, **Paper** y **Purpur** incluso cuando el lanzador se llama `server.jar` (inspeccionando `.fabric/`, `install.properties`, `versions/` y metadatos internos del `.jar`) y selecciona el runtime de **Java compatible** (Java 17 / 21 / 25 según versión de Minecraft y requisitos de mods en `mods/`), incluyendo auto-corrección al arrancar instancias previamente importadas.

### Cambiado (Changed)
- **Arquitectura Simplificada de 2 Volúmenes Docker (`docker-compose.yml`, `Dockerfile`, `docker-entrypoint.sh`, `app/config.py`, `app/core/database.py`, `app/routers/admin.py`, `app/core/billing_lifecycle.py`, `.env.example`, `README.md`):**
  - Dockraft ahora requiere únicamente **2 volúmenes**: principal (`./data:/server_data`, donde gestiona internamente `.dockraft_state/` e `instances/<id>/data/`) y respaldos (`./backups:/server_backups`, organizados por `<id>/`), eliminando los volúmenes extra y la creación automática de la instancia heredada `default`.
  - Protección reforzada en `FileManager` bloqueando (`403`) y ocultando `.dockraft_state/`.
- **Restricciones JVM para Clientes en Multi-Usuario y Ajustes Contextuales (`app/routers/server.py`, `web/templates/tabs/settings.html`, `web/static/js/settings.js`, `web/templates/tabs/installer.html`):**
  - En `MULTI_USER=true`, las cuentas `client` solo pueden elegir entre los runtimes Java instalados (ocultando y bloqueando `403` la ruta personalizada de Java y `custom_jvm_flags`).
  - Los editores guiados de **Velocity** y **Paper/Spigot** en **Ajustes** se muestran únicamente cuando el motor de la instancia corresponde (`velocity` o familia `paper`/`purpur`/`folia`/`spigot`).
  - El Instalador muestra los recursos asignados de la instancia en formato limpio de solo lectura (sin campos duplicados editables).

### Corregido (Fixed)
- **Encabezado `X-Dockraft-Instance` en `XMLHttpRequest` (`web/static/js/app.js`):** Interceptor global de `XMLHttpRequest` para que las subidas fragmentadas de importación y archivos siempre apunten a la instancia activa en entornos multi-servidor.
- **Flag `-XX:MaxDirectMemorySize` con entero (`app/core/process_manager.py`):** Corregido el valor flotante (`1536.0M` → `1536M`) que impedía iniciar la JVM.
- **Caché PWA actualizada** a `dockraft-v21` en `web/static/sw.js`.

---

## [2.2.0] - 2026-12-07

### Añadido (Added)
- **Espera Configurable en Tareas y Políticas de Respaldo (`app/core/task_scheduler.py`, `app/core/backup_manager.py`, `app/routers/tasks.py`, `app/routers/backups.py`, `web/templates/components/modals.html`):**
  - Nuevo campo `pre_command_delay_seconds` (`0–3600s`) junto al comando previo y comando posterior opcional (`post_command`) en Tareas Programadas y Políticas de Respaldo, con persistencia SQLite completa (`tasks`) y ejecución asíncrona no bloqueante en `scheduler_loop()`.
- **Auto-Reinicio Inteligente y Protección Crash-Loop (`app/core/process_manager.py`, `app/config.py`, `app/routers/server.py`, `web/templates/tabs/settings.html`, `web/static/js/settings.js`):**
  - Parámetros configurables en Ajustes (`crash_max_retries`, `crash_window_seconds`, `crash_restart_delay_seconds`), omisión de reinicio si la instancia está suspendida o excede disco (`105%`), y pausa automática al detectar bucle de caídas creando una alerta persistente (`crash_loop_stopped`) y notificación Telegram crítica.
- **Soporte Nativo de Velocity Proxy (`app/core/server_properties.py`, `app/core/java_manager.py`, `app/core/process_manager.py`, `app/core/downloader.py`, `web/templates/tabs/installer.html`, `web/static/css/redesign.css`):**
  - Tarjeta **Velocity Proxy** en cuadrícula `3 × 3`, recomendación automática de Java 21, generación/sincronización de puerto en `velocity.toml` (sin `server.properties` ni `eula.txt`), arranque sin `nogui` con flags G1GC para proxy, apagado limpio con `shutdown` y exclusión de `/tps` y `save-all`.
- **Sub-usuarios con Permisos Granulares por Servidor (`app/core/database.py`, `app/main.py`, `app/routers/server.py`, `app/routers/admin.py`, `web/templates/tabs/settings.html`, `web/static/js/app.js`, `web/static/js/settings.js`):**
  - Tabla `instance_members` en SQLite con 8 permisos granulares (`console`, `power`, `players`, `files`, `backups`, `tasks`, `settings`, `installer`), enforcement central en middleware HTTP y WebSocket `/ws/console`, creación inline de cuentas `client`, presets (*Moderador*, *Co-Admin*) y ocultamiento completo de facturación para colaboradores.
- **Seguridad Avanzada: 2FA (TOTP), Passkeys (WebAuthn), Sesiones Activas y Recuperación por Correo (`app/core/mfa.py`, `app/core/mailer.py`, `app/routers/auth.py`, `app/routers/admin.py`, `web/templates/emails/security_alert.html`, `web/templates/emails/password_reset_code.html`, `web/templates/login.html`, `web/static/js/login.js`, `web/templates/components/modals.html`, `web/static/js/app.js`):**
  - Verificación en dos pasos **TOTP (RFC 6238)** con QR SVG offline (`segno`), protección anti-replay de pasos y 8 códigos de recuperación de un solo uso.
  - Autenticación sin contraseña con **Passkeys (WebAuthn / FIDO2)** (`webauthn` importado de forma diferida), separador estilo GitHub y `autocomplete="username webauthn"` en `/login`, protección `login_limiter`, bloqueo de cuentas no-admin en modo `MULTI_USER=false`, ocultamiento de `public_key_b64`/secretos MFA y recuperación administrativa (`POST /api/admin/users/{id}/reset-mfa`).
  - **Edición de perfil propio (`PUT /api/auth/me`)** para admin y clientes (nombre, correo, teléfono; usuario inmutable) accesible siempre desde **Mi Cuenta y Seguridad** incluso con `MULTI_USER=false`.
  - **Historial de inicios de sesión y cierre individual por sesión** (`user_sessions`, `GET /api/auth/sessions`, `DELETE /api/auth/sessions/{id}`, `POST /api/auth/sessions/revoke-others`).
  - **Plantillas HTML dedicadas de seguridad** (`security_alert.html` y `password_reset_code.html`) heredadas de `base_email.html` con alertas automáticas SMTP al activar/desactivar 2FA, registrar/eliminar Passkeys o cambiar contraseña, vista previa completa en Notificaciones y flujo **"¿Olvidaste tu contraseña?"** por código de 6 dígitos en `MULTI_USER=true`.
- **Asistente de Enlace Velocity ↔ Servidores del Hub y Editor Guiado (`app/core/proxy_config.py`, `app/routers/server.py`, `web/templates/tabs/settings.html`, `web/static/js/settings.js`):**
  - Enlace en 1 clic entre un proxy **Velocity** y servidores Paper/Purpur/Spigot del Hub (`POST /api/server/velocity/link`): sincroniza `forwarding.secret`, `[servers]`/`try` en `velocity.toml`, `online-mode=false` en `server.properties` y `config/paper-global.yml` o `spigot.yml`.
  - Editor guiado de `velocity.toml`, `config/paper-global.yml` y `spigot.yml` (`GET/PUT /api/server/guided-config`).
- **Presupuesto Dedicado de Recursos, KPI de Disco y Monitor Enfocado en la App (`app/config.py`, `app/core/network_monitor.py`, `app/routers/admin.py`, `web/templates/tabs/admin.html`, `web/static/js/admin.js`, `.env.example`, `docker-compose.yml`):**
  - Nuevas variables opcionales `DOCKRAFT_MAX_RAM_GB`, `DOCKRAFT_MAX_CPU_CORES` y `DOCKRAFT_MAX_DISK_GB` (`0` = capacidad del host) para reservar recursos del servidor físico y bloquear sobre-asignaciones al crear o editar instancias, junto con la tarjeta KPI **Disco Asignado / Límite** en el Dashboard del Hub.
  - El **Monitor** y `/api/admin/overview` miden ahora CPU, RAM y tráfico de red reales de Dockraft (panel + instancias de Minecraft) contra su presupuesto asignado en lugar de procesos ajenos del host, con etiquetas actualizadas a **Dockraft**.
- **Ediciones de Servidor (Java / Bedrock / Geyser) y Selector Interactivo de Puertos (`app/config.py`, `app/core/database.py`, `app/routers/admin.py`, `app/main.py`, `docker-compose.yml`, `web/templates/tabs/admin.html`, `web/templates/components/header.html`, `web/templates/tabs/installer.html`, `web/static/css/redesign.css`, `web/static/js/admin.js`, `web/static/js/app.js`, `web/static/js/installer.js`):**
  - Nuevo selector de edición (`java`, `bedrock`, `geyser`) en **Planes** y al crear/editar servidores (en modo `MULTI_USER=false` y `true`): **Java** asigna automáticamente un puerto TCP libre (`MC_JAVA_PORTS`), **Bedrock** un par UDP libre (`MC_BEDROCK_PORTS`), y **Geyser / Crossplay** asigna automáticamente ambos puertos (`mc_port` TCP + `bedrock_port` UDP) protegiendo conflictos en todo el pool.
  - Doble campo de **IP / Dominio (Playit.gg / túnel)** exclusivo para instancias **Geyser** (`display_address` TCP + `bedrock_display_address` UDP) con botón de copia individual en el Hub y en la barra lateral del servidor.
  - Formularios de **Crear** y **Editar servidor** rediseñados en 3 bloques limpios (*Identidad y Edición*, *Red / Puertos / Conexión* con tarjetas simétricas lado a lado en modo Geyser, y *Recursos Asignados* en 4 columnas), chips compactos de puertos disponibles/ocupados (`port_pool`) con aviso si un puerto manual queda fuera de `.env`/Compose, y filtrado automático del Instalador según la edición de la instancia.
- **Gestión Rápida de Whitelist en Jugadores (`app/core/player_manager.py`, `app/routers/players.py`, `web/templates/tabs/players.html`, `web/static/js/players.js`):**
  - Barra rápida de **Whitelist** para activar/desactivar la lista blanca en 1 clic (`POST /api/players/whitelist/toggle`), añadir a todos los jugadores existentes no baneados (`POST /api/players/whitelist/add-all`), botón instantáneo `+ WL` / `✓ WL` en cada fila (`POST /api/players/whitelist/add` y `/remove`) y casilla opcional al registrar un jugador manualmente, compatible con Java (`whitelist.json` / `white-list`) y Bedrock (`allowlist.json` / `allow-list`) tanto en línea como fuera de línea.
- **Arranque Limpio sin Servidor Automático (`app/core/database.py`, `app/core/activity_manager.py`):**
  - En instalaciones nuevas con `data/` vacío, el Hub inicia con **0 servidores** para crear el primero manualmente desde **Crear servidor** (conservando la migración automática de `default` solo cuando se detecta un servidor legado previo).
- **Aislamiento Mono-Usuario (`MULTI_USER=false`) y Pulido Móvil (`web/templates/components/header.html`, `web/templates/tabs/admin.html`, `web/static/css/redesign.css`, `app/routers/admin.py`):**
  - Ocultamiento y bloqueo `403` de **Facturación**, **Planes**, automatización de cobros y recuperación de contraseña cuando `MULTI_USER=false`, dejando **Notificaciones** limpia para alertas de seguridad y Telegram.
  - Ajustes responsivos para pantallas móviles (`≤ 640px`), caché PWA actualizada a `dockraft-v20` y limpieza de código muerto/legado.

### Notas de actualización desde v2.1.0
- **Migración SQLite automática y no destructiva:** Al iniciar `v2.2.0`, `dockraft.db` agrega columnas nuevas en `tasks` y `users`, y crea las tablas `instance_members`, `user_passkeys` y `user_sessions` sin pérdida de datos.
- **Dependencias ligeras y caché PWA:** Se añaden `webauthn>=2.2.0` y `segno>=1.6.1` en `requirements.txt`, y se actualiza el Service Worker a `dockraft-v20`.

---

## [2.1.0] - 2026-12-07

### Añadido (Added)
- **Hub Admin Unificado, Monitor General y Catálogo de Planes (`app/core/network_monitor.py`, `app/core/database.py`, `app/routers/admin.py`, `web/templates/tabs/admin.html`, `web/static/js/admin.js`):**
  - Nueva pestaña **Monitor** con gráfica histórica global de CPU, RAM, jugadores y tráfico de red (`RX/TX`) de todas las instancias (admin y clientes), además de prueba de latencia TCP.
  - Catálogo de **Planes** reutilizables (RAM, CPU, disco, backups, ciclo y precio) con cálculo automático de monto según ciclo en **Crear servidor** y ocultamiento inteligente de campos de facturación/contraseña cuando el propietario es `admin`.
  - Nueva pestaña **Notificaciones** en el Hub con configuración global **SMTP** (para clientes, con firma/soporte configurable), alertas **Telegram** para el administrador (con severidad `🔴/🟡/🟢/ℹ️` y contexto operativo en creación, suspensión/reactivación, caídas, fallos de respaldo y tareas), automatización del ciclo de vida y registro visible de últimos envíos (`notification_logs`).
  - Nueva pestaña **Facturación** con KPIs, buscador, filtros (`Todos`, `Vencidos`, `Por vencer`, `Suspendidos`, `Al día`), edición inline, botón rápido **Suspender / Reactivar**, historial de pagos (`billing_payments`) y renovación en 1 clic con correo automático al cliente.
  - Automatización del ciclo de vencimientos (`app/core/billing_lifecycle.py`): avisos 3 días antes y el día del vencimiento, suspensión automática al día siguiente, aviso final 1 día antes de eliminar y borrado automático tras el plazo de gracia.
  - Descarga directa de respaldo consistente de `dockraft.db` (`GET /api/admin/db/backup`), reenvío de correo de bienvenida (`POST /api/admin/instances/{id}/resend-welcome`), envío de contraseña temporal por SMTP al restablecer clave y descarga de carpetas en `.zip` (`GET /api/files/download`) para que clientes suspendidos rescaten sus mundos.

### Seguridad (Security)
- **Webhooks por Servidor Solo Discord con Protección SSRF (`app/core/webhook_manager.py`, `app/routers/webhooks.py`, `web/templates/tabs/webhooks.html`, `web/static/js/webhooks.js`):**
  - Se restringieron los webhooks por servidor únicamente a Discord (1 clic, sin modal intermedio) validando esquema `https://` y dominios oficiales de Discord para prevenir SSRF.
- **Cifrado en Reposo en SQLite (`app/core/database.py`):**
  - La contraseña SMTP y el Bot Token de Telegram se almacenan cifrados (`enc1$`) con clave derivada de `SECRET_KEY`, manteniendo lectura transparente de valores previos en texto plano.
- **Resource Guard por Instancia y Alertas Persistentes (`app/core/process_manager.py`, `app/core/metrics_manager.py`, `app/core/database.py`, `app/routers/server.py`, `app/routers/admin.py`, `web/templates/components/banner.html`, `web/static/js/console.js`, `web/static/js/admin.js`):**
  - Afinidad real de CPU (`cpu_affinity` distribuida por instancia) y prioridad `nice(5)` en POSIX para procesos de clientes.
  - Límite off-heap Java (`-XX:MaxDirectMemorySize`) y watchdog RSS en vivo para Bedrock (`1.15x`) y Java (`1.35x + 256 MB`, 3 muestras sostenidas): hasta 2 reinicios limpios automáticos en 30 min y detención permanente al 3.er incidente persistente.
  - Bloqueo estricto de cuota de disco (`>= 105%`): bloquea inicio, reinicio, `autostart` y los botones de Iniciar/Reiniciar en panel y Hub, avisando al 95% (enfriamiento de 30 min) y apagando automáticamente si se detecta encendido al 105% (con alerta Telegram).
  - Alertas persistentes por instancia (`instance_alerts` en SQLite) visibles en el panel al entrar hasta cierre manual (`Entendido` / `Dismiss`), sin enviar mensajes al chat del juego.

### Cambiado / Corregido (Changed & Fixed)
- **Control Manual de IPs/Túneles por Servidor y Persistencia Docker (`docker-compose.yml`, `Dockerfile`, `.env.example`, `app/config.py`):**
  - Se retiró el agente integrado de Playit.gg dentro del contenedor (`playit_manager.py`, variables `PLAYIT_*`) para evitar cuellos de botella; ahora Playit se ejecuta en el host y la IP/dominio se asigna por servidor desde el Hub.
  - Se fijó `INSTANCES_DIR=/server_instances` en `docker-compose.yml` para garantizar la persistencia de instancias adicionales al recrear el contenedor aunque `.env` defina `INSTANCES_DIR=./instances`.
- **Aislamiento y Precisión de Métricas por Servidor (`app/core/process_manager.py`, `app/core/network_monitor.py`, `app/core/file_manager.py`, `app/main.py`):**
  - Cálculo de disco aislado por instancia en segundo plano (sin perder `instance_scope`) ignorando enlaces simbólicos, detección estricta de procesos por límites de ruta y `DOCKRAFT_INSTANCE_ID` filtrando candidatos Java/Bedrock antes de leer entorno/CWD, CPU normalizada por núcleos asignados incluyendo procesos hijos (Forge/NeoForge `run.sh`) con caché de muestreo de 1.2s, contexto aislado en `NetworkMonitor`, ocultamiento de métricas globales del host a clientes y corrección de importaciones (`JavaManager`, `Dict`) y estilos Jinja/CSS en plantillas.
- **Estabilidad, Identidad, UX y PWA (`app/core/mailer.py`, `app/main.py`, `web/templates/login.html`, `web/templates/components/banner.html`, `web/static/sw.js`):**
  - Eliminación de código duplicado en `admin.js` y `mailer.py`, corrección de caso borde de suspensión en `billing_lifecycle.py`, banners informativos de suspensión/vencimiento con accesos directos a Archivos/Respaldos, pie de login adaptado a `MULTI_USER`, paridad completa i18n `ES/EN` y actualización de caché PWA a `dockraft-v18`.

### Notas de actualización desde v2.0.0 / v1.8.x
- **Migración SQLite 100% automática y no destructiva:** Al iniciar `v2.1.0`, `dockraft.db` agrega automáticamente las columnas nuevas en `users`/`instances` y crea las tablas `plans`, `billing_payments`, `notification_logs` e `instance_alerts` sin perder usuarios, servidores ni credenciales SMTP/Telegram existentes.
- **Variables `.env` heredadas:** Las variables antiguas de Playit (`PLAYIT_ENABLED`, `PLAYIT_SECRET_KEY`) son ignoradas sin error. Si usas Docker Compose, asegúrate de mantener montado `./instances:/server_instances` y `./.dockraft_state:/app/.dockraft_state`.

---

## [2.0.0] - 2026-12-06

### Añadido (Added)
- **Persistencia SQLite embebida y Migración automática desde v1.8.x (`app/core/database.py`, `app/config.py`):**
  - Base de datos **SQLite** estándar (`sqlite3` en modo `WAL`, ubicada en `.dockraft_state/dockraft.db` fuera de `/server_data`) para usuarios, instancias, configuraciones, tareas programadas, registros de actividad, webhooks, historial de jugadores y tokens revocados.
  - Migración automática, idempotente y **no destructiva** desde `dockraft_config.json`, `litemc_config.json`, `tasks.json`, `activity_logs.json`, `webhooks.json`, `dockraft_players.json` y `.revoked_tokens.json`, preservando puerto, nombre, RAM, núcleos y límites de servidores ya existentes.
- **Multi-Instancia por defecto y Hub principal estilo Crafty Controller (`app/core/instance_context.py`, `app/core/instance_registry.py`, `app/routers/admin.py`, `web/templates/tabs/admin.html`, `web/templates/components/header.html`):**
  - Vista principal (**Hub de Servidores**) con resumen de recursos del host, buscador, tarjetas de estado en vivo, botón rápido **Iniciar / Detener**, **Abrir Panel →**, **Editar**, **Suspender / Reactivar** y botón **← Volver a Servidores** en la barra lateral de cada servidor.
  - Aislamiento completo por instancia mediante `ContextVar` (`data_dir`, `backups_dir`, consola WebSocket, métricas, tareas, logs, webhooks y jugadores) en `/server_instances/<id>`.
  - Rango de puertos preconfigurado en Docker (`MC_JAVA_PORTS=25565-25569` para 5 servidores Java y `MC_BEDROCK_PORTS=19132-19141/udp` para 5 pares IPv4/IPv6 de Bedrock con emparejamiento automático `mc_port + 1`).
- **Modo Multi-Usuario opcional (`MULTI_USER=true`, por defecto `false`) (`app/core/security.py`, `app/routers/auth.py`, `app/routers/server.py`, `app/routers/backups.py`, `app/core/file_manager.py`):**
  - Gestión de cuentas `admin` y `client` con hash `PBKDF2-HMAC-SHA256`, tokens HMAC `v2` vinculados a `token_version` (revocación inmediata al cambiar contraseña o desactivar cuenta), manteniendo compatibilidad total con tokens heredados.
  - Cuotas por instancia (RAM, núcleos CPU, cuota de disco, máximo de backups), bloqueo de puertos en `server.properties` y editor de archivos para clientes, IP/dominio personalizado con botón **Copiar IP** en el banner, y suspensión de instancias/cuentas.
- **Integración Automática de Playit.gg y Telemetría de Red en Vivo (`app/core/playit_manager.py`, `app/core/metrics_manager.py`, `Dockerfile`):**
  - Agente oficial `playit` preinstalado en Docker, controlado por `PLAYIT_ENABLED` / `PLAYIT_SECRET_KEY` o desde el panel web (con enlace *Claim URL* automático, detección y sincronización de túneles por puerto).
  - Estadísticas de red en vivo (`RX/TX KB/s`, totales transferidos, conexiones activas por puerto) y medición de latencia TCP (*ping* en ms) hacia la IP del túnel en **Métricas**.

### Notas de actualización desde v1.8.x
- Totalmente retrocompatible con volúmenes `/server_data` y `/server_backups`: tu servidor existente se registra automáticamente como la instancia `default` y sus `.json` originales se conservan sin borrarse.
- Se recomienda añadir en `docker-compose.yml` los volúmenes `./instances:/server_instances` y `./.dockraft_state:/app/.dockraft_state` para persistir SQLite y las instancias adicionales al recrear el contenedor.

---

## [1.8.1] - 2026-12-06

### Corregido (Fixed)
- **Validación de Compatibilidad, Dependencias Modrinth y Java en Actualizaciones de Mods/Modpacks (`app/core/modpack_manager.py`, `app/core/java_manager.py`, `app/core/process_manager.py`, `app/routers/installer.py`, `tests/test_modpacks.py`):**
  - Inspección de restricciones de versión (`fabricloader`, `quilt_loader`, `forge`, `neoforge`), límites de Java (`"java": "21"`, `">=25"`), conflictos (`breaks`/`conflicts`) y propagación solo de JARs anidados explícitamente requeridos (ignorando submódulos opcionales como `c2me-opts-natives-math` en Java 21).
  - Selección automática del runtime de Java compatible con todos los mods activos (`JavaManager.get_available_java_majors()` / `select_compatible_java_major()`) al instalar o actualizar modpacks/mods y antes de cada arranque en `ProcessManager.start_server()`.
  - Validación previa en `stage_mods_update()` que pre-descarga dependencias obligatorias nuevas, previene duplicados por `mod_id` y omite actualizaciones que rompan el loader, Java disponible o conflictos antes de detener o modificar el servidor (reportando los motivos omitidos).
  - Auto-reparación de dependencias en 2 pasadas (`auto_heal_missing_server_dependencies()`): consulta primero los `project_id` requeridos mediante los hashes SHA-512 en `/v2/version_files` (resolviendo casos donde el slug difiere del `mod_id`, como `asymmetricbattles` → `asymmetric-battles-api`) y amplía variantes de búsqueda para IDs restantes.

---

## [1.8.0] - 2026-11-19

### Añadido (Added)
- **Soporte Nativo de NeoForge y Quilt Loader (`app/core/downloader.py`, `app/core/process_manager.py`, `app/routers/installer.py`, `app/routers/server.py`, `web/templates/tabs/installer.html`, `web/static/js/installer.js`, `web/static/js/settings.js`):**
  - Incorporación de **NeoForge** y **Quilt** junto a Fabric y Forge, con selector de versiones, instalación desatendida (`--installServer`), detección automática al importar `.zip` y ejecución desde `run.sh`/`run.bat` + `user_jvm_args.txt` o `quilt-server-launch.jar`.
  - Reorganización del selector de tipos de servidor en cuadrícula simétrica `4 × 2` (adaptable a tablet y móvil) con soporte bilingüe completo (`ES` / `EN`) e indicador en vivo del tipo de servidor en el banner superior.
- **Instalador de Modpacks `.mrpack` y Constructor Multi-Mod (`app/core/modpack_manager.py`, `app/core/process_manager.py`, `app/routers/installer.py`, `web/templates/tabs/installer.html`, `web/static/js/installer.js`, `tests/test_modpacks.py`):**
  - Buscador integrado de Modrinth en **Instalador → Modpacks / Mods** y carga manual de `.mrpack`, con detección automática de Minecraft, cargador y Java recomendado, verificación `SHA-512`/`SHA-1`, bloqueo SSRF, protección *Zip-Slip*, omisión de mods solo-cliente y resolución de dependencias internas (`fabric.mod.json`, `quilt.mod.json`, `neoforge.mods.toml`, `mods.toml`) antes y durante el arranque.
  - **Constructor Multi-Mod Compatible (`Loader + Minecraft`)**: Selección de múltiples mods de Modrinth en un stack unificado, deduplicando dependencias compartidas, filtrando betas por defecto (opcional mediante **Incluir betas**) y validando conflictos de compatibilidad antes de instalar.
  - **Indicador Discreto de RAM Mínima Recomendada**: Estimación automática según el modpack, cargador o mods seleccionados junto a `RAM Máxima (-Xmx)`, con aplicación en 1 clic y aviso preventivo cuando la memoria asignada es insuficiente.
- **Actualizador de Modpacks y Gestor de Mods Instalados (`app/core/modpack_manager.py`, `app/core/fs_utils.py`, `app/routers/installer.py`, `web/templates/components/modals.html`, `web/static/js/installer.js`):**
  - Seguimiento mediante manifiesto protegido (`.dockraft_modpack_manifest.json`) y reconocimiento por hash `SHA-512` en Modrinth para actualizar modpacks completos o mods individuales con copias de seguridad preventivas `.zip`, pre-descarga verificada, actualización de cargador/Java y preservación de `server.properties` y mundos.
  - Panel de **Mods Instalados** para actualizar todo o por elemento, añadir mods compatibles, activar/desactivar (`.jar` ↔ `.jar.disabled`), eliminar mods y pre-validar compatibilidad al cambiar de versión de Minecraft.

### Corregido (Fixed)
- **Estabilidad de la Consola WebSocket al Cambiar de Pestaña (`web/static/js/console.js`, `app/main.py`):**
  - Incorporación de *heartbeat* `ping`/`pong` cada 25s en `/ws/console`, manejo silencioso de pestañas suspendidas (`document.hidden`) y reanudación inmediata al volver a la pestaña (`visibilitychange`, `focus`, `online`) sin mostrar falsos mensajes de desconexión ni esperar al *backoff*.
- **Protección de Mundos y Directorios Activos en Archivos (`app/core/file_manager.py`, `app/core/diagnostic_manager.py`):**
  - Bloqueo preventivo (`HTTP 409`) al intentar eliminar o renombrar el mundo activo (`level-name`, `_nether`, `_the_end`), `mods`, `plugins`, `libraries` o el ejecutable principal mientras el servidor está en ejecución, junto a un diagnóstico específico en `DiagnosticManager` para errores de guardado de mundo (`NoSuchFileException`).
- **Cierre Prematuro de Sesión y Variable `SESSION_TIMEOUT_MINUTES` (`app/config.py`, `app/core/security.py`, `app/routers/auth.py`, `app/routers/server.py`, `app/main.py`, `app/core/process_manager.py`, `web/static/js/app.js`, `web/static/js/console.js`, `web/static/js/tasks.js`, `web/static/js/settings.js`, `.env.example`, `tests/test_session_timeout.py`):**
  - Eliminación del cierre de sesión involuntario provocado al renovar cookies (`/api/auth/refresh`) frente a WebSockets activos (`/ws/console`) y peticiones HTTP concurrentes (`GET`/`HEAD` en vuelo), verificando el estado real en `/api/auth/status` antes de redirigir al login y promoviendo la sesión del WebSocket sin desconectar la consola.
  - Prioridad real de `SESSION_TIMEOUT_MINUTES` desde `.env` / `docker-compose.yml` incluso con configuraciones heredadas en `dockraft_config.json`, soporte para `SESSION_TIMEOUT_MINUTES=0` (desactivar expiración por inactividad) y sincronización de actividad entre pestañas vía `localStorage`.
- **Integridad de Bootstraps Fabric/Quilt y Caché PWA (`app/core/downloader.py`, `app/main.py`, `web/static/sw.js`):**
  - Ajuste del umbral mínimo de `verify_file_integrity()` a `64 KB` para bootstraps oficiales de Fabric, habilitación de `https://cdn.modrinth.com` en `Content-Security-Policy` e invalidación de caché del Service Worker (`dockraft-v17`).
- **Despliegue Multi-Instancia por Contenedores, Identificador Visual y Permisos `PUID`/`PGID` (`Dockerfile`, `docker-entrypoint.sh`, `docker-compose.yml`, `.env.example`, `.gitignore`, `.dockerignore`, `README.md`, `app/config.py`, `app/main.py`, `web/templates/login.html`, `web/templates/components/header.html`):**
  - Eliminación de `container_name: dockraft` fijo y parametrización de volúmenes del host (`${DATA_DIR:-./data}` y `${BACKUPS_DIR:-./backups}`) junto a puertos por instancia (`PANEL_PORT`, `MC_JAVA_PORT`, `MC_BEDROCK_PORT`) para ejecutar múltiples servidores aislados (`1 contenedor = 1 servidor`).
  - Incorporación de `docker-entrypoint.sh` con `PUID`/`PGID` y caída automática de privilegios mediante `setpriv` para corregir permisos de carpetas montadas al iniciar sin ejecutar `uvicorn` ni Minecraft como `root`.
  - Indicador visual del nombre de instancia (`INSTANCE_NAME` / nombre del servidor / carpeta de instancia) en la tarjeta de **Login**, barra lateral izquierda y título de pestaña del navegador (`<title>`).

---

## [1.7.0] - 2026-11-15

### Añadido (Added)
- **Actualizador Automático para Windows Setup (`launcher.py`, `tests/test_setup_updater.py`):**
  - Detección exclusiva en instalaciones **Windows Setup** (`_is_windows_setup_install()`) manteniendo la apertura manual en GitHub Releases para **Windows Portable** y **Linux AppImage**.
  - Descarga directa con indicador de progreso desde el último GitHub Release (`Dockraft-Windows-Setup-<version>.exe`), validando dominio HTTPS de GitHub, cabecera ejecutable Windows (`MZ`), tamaño completo y digest `SHA-256`.
  - Apagado limpio de todos los servidores de Minecraft activos e instancias antes de ejecutar el nuevo instalador encima, preservando instancias, mundos y backups.
- **Sincronización Bidireccional de Puertos y Reinicio Automático (`app/core/server_properties.py`, `app/config.py`, `app/core/process_manager.py`, `app/routers/server.py`, `launcher.py`, `tests/test_server_properties_sync.py`):**
  - Alineación automática entre el `MC_PORT` de cada instancia y `data/server.properties` (`server-port`, además de `server-udp-ports` y `server-portv6` en Bedrock) para Java, Paper, Purpur, Folia, Fabric, Forge, Vanilla y Bedrock Edition, conservando los puertos `25565`/`19132` en Docker cuando `MC_PORT` no está definido.
  - Al editar puertos desde **Instancias → Puertos**, se actualiza `.env`, `launcher_config.json` y `data/server.properties`, reiniciando automáticamente el servidor de Minecraft activo (o la instancia secundaria si cambió el puerto web) para aplicar los cambios sin cortes de conexión.
  - Sincronización inversa al guardar propiedades desde el Panel Web (`/api/server/properties` y `/api/server/properties/raw`) hacia `server-udp-ports`, `.env` y `launcher_config.json`.

### Corregido (Fixed)
- **Apertura de Enlaces en el Diálogo de Actualización (`launcher.py`):**
  - Corrección de la respuesta al clic y cierre en diálogos modales oscuros al pulsar **Sí** en el aviso de nueva versión de **Acerca de** para abrir GitHub sin quedarse bloqueado.
- **Lista Blanca Desactivada por Defecto y Arranque de Bedrock (`app/core/downloader.py`, `app/routers/installer.py`, `app/core/server_properties.py`, `web/static/js/settings.js`):**
  - Desactivación automática de `allow-list`, `white-list` y `enforce-whitelist` (`false`) y alineación de puertos/`server-name` en instalaciones nuevas (incluyendo paquetes `.zip` oficiales de Bedrock Edition), respetando la configuración del usuario en actualizaciones (`preserve_existing_configs=True`).
  - Reconciliación automática de puertos antes de cada arranque en `ProcessManager.start_server()`, guardado previo de `runtime_config` en `installer.py` y valores seguros por defecto en `getCheck()` dentro de `settings.js`.
- **Corrección de Tareas Programadas y Respaldos con `DownloadManager.progress` (`app/core/downloader.py`, `tests/test_tasks_and_cache.py`):**
  - Se añadió la propiedad `DownloadManager.progress` exponiendo `status`, `percent` e `is_downloading` para evitar el error `Error ejecutando tarea 'Backup': 'DownloadManager' object has no attribute 'progress'` al ejecutar tareas de respaldo o copias manuales.
- **Corrección de Respaldos Largos y Modal Atascado en Compresión (`app/routers/backups.py`, `app/core/backup_manager.py`, `app/core/webhook_manager.py`, `web/static/js/backups.js`, `web/static/js/i18n-ext/i18n-backups.js`, `web/templates/tabs/backups.html`, `tests/test_backups.py`):**
  - Ejecución asíncrona en segundo plano para `POST /api/backups/create` (`background: true`) acompañada de `GET /api/backups/status` (`BackupManager.progress`) para evitar cortes por *timeout* HTTP (~100s en proxies/Cloudflare) en respaldos pesados y bloquear copias concurrentes (`409`).
  - Cierre inmediato del modal al iniciar la tarea en segundo plano, barra de progreso por etapas en tiempo real (`saving` → `stopping` → `compressing` → `pruning` → `restarting`), envío no bloqueante de webhooks desde hilos secundarios (`threading.Thread` en `WebhookManager.dispatch`) y notificación/recarga automática de la tabla al finalizar.
- **Actualización Inmediata del Panel Web, Caché HTML/API y Auditoría Integral del Frontend (`app/main.py`, `app/routers/files.py`, `app/routers/backups.py`, `web/static/css/redesign.css`, `web/static/js/*.js`, `web/static/sw.js`, `tests/test_tasks_and_cache.py`):**
  - Se ampliaron las cabeceras `Cache-Control: no-store, no-cache, must-revalidate, max-age=0`, `Pragma: no-cache` y `Expires: 0` a todas las respuestas HTML y API fuera de `/static/` (`/`, `/login`, `/api/*`), se añadió `cache: 'no-store'` + detección de redirecciones `/api/*` hacia `/login` en el interceptor `window.fetch`, se registró el Service Worker con `{ updateViaCache: 'none' }` (`dockraft-v16`) y se retiraron los archivos `.css`/`.js` sin hash del precaché para evitar recursos obsoletos hasta recargar.
  - Se trasladaron las operaciones síncronas de archivos y backups a `asyncio.to_thread(...)` para no bloquear el *event loop* de FastAPI, con actualización optimista inmediata al eliminar archivos o respaldos.
  - **Estabilidad, Parseo Seguro y Layout del Frontend:**
    - Se incorporó `window.readApiJson` en `app.js` y se endurecieron `backups.js`, `logs.js`, `installer.js`, `console.js`, `files.js` y `players.js` (mediante `_postAction`) para manejar respuestas no JSON y errores HTTP sin romper el renderizado inicial con `SyntaxError`.
    - Se retiró `position: sticky` de `.server-overview-banner` en escritorio (`redesign.css`) para evitar que cubra tarjetas o tablas al desplazarse, y se oculta `<table>` cuando **Respaldos** o **Registros** están vacíos o fallan al cargar inicialmente, mostrando correctamente su estado vacío/error y cargando configuración y lista de backups en paralelo (`Promise.all`).
    - Se añadieron inicializaciones automáticas idempotentes en `DOMContentLoaded` y `App.initModules()` para `Logs`, `Installer` y `Metrics`, se corrigió `this.checkUpdateInfo()` → `await this.checkLockState()` en `Installer.applyBuildFromModal()`, `payload.backup_max_count` en `Backups.saveBackupConfig()`, la consulta innecesaria de `#installer-java-select`, y la traducción ES/EN en `logs.js`.
- **Progreso Real por Etapas y Bloqueo Correcto al Actualizar Compilaciones/Builds (`app/routers/installer.py`, `app/core/downloader.py`, `web/static/js/installer.js`, `web/static/js/i18n-ext/i18n-installer.js`, `tests/test_activity_and_updater.py`):**
  - `POST /api/installer/update` y `POST /api/installer/install` inicializan de inmediato el estado de progreso (`stopping`, `backing_up`, `preparing`), rechazan operaciones concurrentes con HTTP `409`, ejecutan las copias preventivas y verificaciones de integridad mediante `asyncio.to_thread` para no bloquear `/api/installer/progress`, y mantienen `is_active` hasta concluir la configuración final y el reinicio automático (`completed` → reinicio limpio a `idle (0%)`).
  - `DownloadManager.download_file` agrega la fase `verifying` y el parámetro `complete_on_finish` para no marcar `completed` antes de finalizar instalaciones o actualizaciones multipaso.
  - En el panel web (`installer.js`), `_setUpdateBusy` bloquea ambos botones y controles de actualización mostrando el spinner en el botón correspondiente (`Actualizando...` en builds o `Descargando...` en cambio de versión), `resumeActiveProgressIfAny` reanuda el bloqueo y polling tras recargar la página, y `_pollInstallerProgress` tolera errores HTTP/red transitorios mientras muestra cada fase traducida en lugar de `idle (0%)`.

---

## [1.6.1] - 2026-11-14

### Corregido (Fixed)
- **Diseño Responsivo del Panel Superior y Tarjetas en Móvil (`web/static/css/redesign.css`, `web/static/sw.js`):**
  - Corrección de `.overview-grid` en pantallas `<= 1140px` para que permanezca contraído por defecto hasta pulsar **Expandir** y apile las tarjetas de **Detalles del Servidor** en 1 sola columna (`grid-template-columns: 1fr`) sin cortar ni desbordar textos.
  - Apilamiento en 1 columna de las tarjetas de métricas rápidas (`CPU`, `RAM`, `Disco` y `Control`) en pantallas de teléfono (`<= 640px`) con separación entre etiquetas y valores, e invalidación de caché del Service Worker (`dockraft-v14`).

---

## [1.6.0] - 2026-11-13

### Añadido (Added)
- **Versiones Nativas de Escritorio para Windows y Linux AppImage (`launcher.py`, `packaging/windows/*`, `packaging/linux/*`, `.github/workflows/release.yml`):**
  - Aplicación de bandeja del sistema (`pystray`) bilingüe (`ES` / `EN`) con 5 acciones unificadas: **Instancias**, **Nueva instancia**, **Editar configuraciones**, **Acerca de** (créditos de autor, licencia GPLv3 y buscador de actualizaciones contra GitHub Releases y `CHANGELOG.md`) y **Salir**.
  - **Configuración Inicial en el Primer Arranque y Soporte Bilingüe (`ES` / `EN`)**: Al iniciar Dockraft por primera vez, se abre automáticamente la ventana de configuración global para definir el idioma (`🌐 ES` / `🌐 EN`), la carpeta principal y las credenciales maestras antes de crear la primera instancia, sincronizando también el idioma con el panel web (`#autofill=...` en `web/static/js/login.js`).
  - **Gestor de Instancias moderno en Tkinter**: Interfaz oscura con bordes redondeados y barra de título nativa oscura en Windows 11 (DWM), soporte para múltiples instancias simultáneas con validación de puertos Web/Minecraft en tiempo real, encendido/apertura con auto-relleno de sesión, edición rápida de puertos, detención individual con guardado limpio del mundo y eliminación de instancias con confirmación.
  - **Jerarquía Unificada en una Sola Carpeta con Backups Protegidos**: Organización automática de `launcher_config.json`, `instancias/<nombre>` y `backups/backup-<nombre>` dentro de `<Carpeta-principal>` (`app/config.py`, `launcher.py`) para mantener todos los datos de la app en una única ubicación fácil de respaldar o restablecer, conservando los backups intactos al eliminar instancias individuales.
  - **Integración nativa con el Sistema Operativo**: Creación en 1 clic de accesos directos en Escritorio y Menú Inicio (`.lnk` en Windows y `.desktop` en Linux) y configuración asistida de reglas TCP/UDP en el Firewall (Windows Defender Firewall / UFW).
  - **Gestor Automático de Runtimes Java (`app/core/java_manager.py`, `app/core/downloader.py`, `app/core/process_manager.py`)**: Descarga y provisión automática bajo demanda de Eclipse Temurin JRE 17, 21 y 25 cuando se ejecuta fuera de Docker en Windows o Linux.
  - **Pipeline CI/CD de Releases y Versionado Automático desde `CHANGELOG.md` (`.github/workflows/release.yml`, `packaging/windows/installer.iss`, `packaging/windows/build_windows.ps1`, `packaging/linux/build_appimage.sh`)**: Detección automática de la versión directamente desde `CHANGELOG.md` y publicación automatizada en GitHub Releases del instalador `Dockraft-Windows-Setup-<version>.exe`, el ejecutable portable `Dockraft-Windows-Portable-<version>.exe` y `Dockraft-Linux-<version>-x86_64.AppImage` para Linux junto al código fuente (`Source code`).

---

## [1.5.0] - 2026-11-13

### Añadido (Added)
- **Políticas de Respaldo Reutilizables y Rotación Global (`app/core/backup_manager.py`, `app/routers/backups.py`, `app/routers/tasks.py`, `app/core/task_scheduler.py`, `web/templates/tabs/backups.html`, `web/templates/components/modals.html`, `web/static/js/backups.js`, `web/static/js/tasks.js`):**
  - Gestión de hasta 4 políticas de respaldo configurables (alcance completo o personalizado, compresión ZIP, apagado seguro, `pre_command` y `post_command`), seleccionables al programar tareas de tipo `backup`.
  - Ejecución automática de `save-all` antes de copias con el servidor en línea, soporte para comando posterior (`post_command`), nombres normalizados (`<server-slug>_YYYY-MM-DD_HH-MM-SS.zip`) con metadatos en `.backups_meta.json`, filtros por origen (`Todas`, `Automáticas`, `Manuales`) y modal rápido de retención global.
- **Selector de Idioma en el Login (`web/templates/login.html`, `web/static/js/login.js`, `web/static/js/i18n.js`):**
  - Botón `ES` / `EN` en la tarjeta de inicio de sesión conectado mediante `addEventListener` (compatible con CSP) y mensaje simplificado de sesión caducada (`login_session_expired_desc`).

### Cambiado (Changed)
- **Rediseño Visual del Frontend (`web/static/css/style.css`, `web/static/css/redesign.css`, `web/templates/base.html`, `web/templates/index.html`, `web/templates/components/banner.html`, `web/templates/tabs/console.html`):**
  - Adopción de la paleta *Mineral Slate & Moss* (`#141619` Basalt, `#1b1e23` Andesite, `#23272e` Slate, `#e5e7eb` Chalk, `#3ca374` Moss) con tipografías `Outfit` y `JetBrains Mono` y consola inspirada en Nord (`#101215` / `#d8dee9`).
  - Navegación con barra lateral fija en escritorio (`244px`, `>= 1141px`), barra superior adaptable en móvil (`<= 1140px`) y tira de telemetría sticky (`.server-overview-banner`).
  - Unificación de estilos de tablas, tarjetas y badges en Jugadores, Tareas Programadas, Backups y Métricas.
  - Rediseño del modal de tareas programadas (`#task-modal`) con selector segmentado de programación.
- **Rediseño de Webhooks y Notificaciones (`web/templates/tabs/webhooks.html`, `web/templates/components/modals.html`, `web/static/js/webhooks.js`):**
  - Reorganización de los eventos desencadenantes en una grilla de 3 columnas con switches de activación/desactivación y autoguardado inmediato (`saveEvents()`).
  - Agrupación de los canales de notificación (Discord, Telegram, Correo Electrónico) dentro del modal `#webhooks-channels-modal` y ajuste de `z-index: 1050` en `#webhook-config-modal`.
- **Nuevos Logos SVG y PWA (`web/static/img/dockraft_logo.svg`, `web/static/img/dockraft_mark.svg`, `web/templates/base.html`, `web/templates/components/header.html`, `web/templates/components/footer.html`, `web/templates/login.html`, `web/static/manifest.json`, `web/static/sw.js`, `README.md`):**
  - Reemplazo integral de los logos PNG por `dockraft_logo.svg` y `dockraft_mark.svg` en toda la interfaz, metadatos PWA, `README.md` y Service Worker (`dockraft-v13`).
- **Simplificación de Ajustes (`web/templates/tabs/settings.html`, `web/static/js/i18n-ext/i18n-settings.js`):**
  - Limpieza de textos y etiquetas en la vista de configuración del servidor.

### Corregido (Fixed)
- **Integridad de Layout y Controles (`web/templates/tabs/installer.html`, `web/templates/tabs/settings.html`, `web/static/js/installer.js`):**
  - Eliminación de un cierre `</div>` huérfano en `installer.html`.
  - Corrección del ancho del input `#setting-session-timeout` en `settings.html`.
  - Persistencia del estado deshabilitado de `#btn-install-server` al cambiar de pestaña durante una instalación activa en `installer.js`.
- **Protección de Backups Durante Descargas/Instalaciones (`app/core/backup_manager.py`, `app/core/task_scheduler.py`):**
  - Bloqueo de copias manuales y omisión de copias programadas mientras `downloader.progress["is_downloading"]` está activo.
- **Exportación CSV de Logs con UTF-8 BOM (`app/core/activity_manager.py`):**
  - Escritura de BOM UTF-8 (`\ufeff`) al exportar logs a CSV para conservar correctamente tildes y `ñ`/`Ñ` en Excel.
- **Cobertura Completa de Traducciones ES/EN (`web/static/js/i18n.js`, `web/static/js/i18n-ext/*.js`, `web/static/js/console.js`, `web/static/js/logs.js`, `web/static/js/installer.js`, `web/static/js/backups.js`, `web/static/js/tasks.js`, `web/templates/tabs/logs.html`, `web/templates/components/modals.html`):**
  - Traducción de estados de servidor (`No iniciado` / `Fuera de línea`), placeholders en modales de respaldo, buscador/insignias/registros en Logs y selectores/tarjetas de versiones en el Instalador.
  - Refactorización de `refreshLanguage()` en `installer.js` (`_renderUpdateInfo()`) para actualizar el idioma al instante usando la caché en memoria sin reconsultar `/api/installer/update-info`.

### Eliminado (Removed)
- **Activos y Código Obsoleto:**
  - Eliminación de los archivos de imagen obsoletos `web/static/img/dockraft_logo.png` y `web/static/img/logo.svg`.
  - Retiro del badge de edición `#settings-badge-edition`, el banner de ejecución nativa C++ en `settings.html` (junto con sus claves `t_setting_native_*` en `i18n-settings.js`) y el botón redundante `#btn-save-webhooks` en `webhooks.html`.

---

## [1.4.3] - 2026-11-13

### Corregido (Fixed)
- **Compatibilidad CSP con Manejadores de Eventos Inline (`app/main.py`, `web/templates/login.html`, `web/static/js/login.js`):**
  - Restauración de `'unsafe-inline'` en `script-src` del encabezado `Content-Security-Policy` para que los manejadores inline de los templates (`onclick`, `onchange`, `onsubmit`) funcionen en producción, y migración de los listeners de `login.html` a `addEventListener` en `login.js` para evitar envíos HTML nativos a `/api/auth/login`.

---

## [1.4.2] - 2026-11-13

### Notas de Actualización (Upgrade Notes)

- **Usuario no privilegiado en Docker (`UID/GID 1000`):** El contenedor deja de ejecutarse como `root` (`UID 0`) y pasa al usuario `dockraft` (`1000:1000`). En despliegues existentes con volúmenes montados como `root`, ejecuta `chown -R 1000:1000 ./data ./backups` antes de iniciar la nueva imagen.
- **Autenticación obligatoria (`ADMIN_PASSWORD`):** Se elimina el modo _fail-open_; si `ADMIN_PASSWORD` está vacío, se genera una contraseña aleatoria temporal en los logs de arranque. Define `ADMIN_PASSWORD` y `SECRET_KEY` en `.env` para conservar credenciales y sesiones entre recreaciones del contenedor.
- **Re-inicio de sesión y Proxy inverso:** Los tokens de sesión existentes se invalidarán una única vez tras actualizar debido al nuevo formato vinculado a la contraseña. Si usas proxy inverso con `TRUST_PROXY_HEADERS=true`, configura `TRUSTED_PROXIES` con la IP/CIDR del proxy (por defecto `127.0.0.1,::1`).

### Seguridad (Security)

- **Eliminación de Acceso _Fail-Open_ y Aislamiento de Secretos (`app/config.py`, `app/core/security.py`, `app/routers/auth.py`, `app/main.py`, `Dockerfile`):**
  - Bloqueo estricto de `get_current_user()`, `is_authenticated()`, `verify_admin_credentials()`, `POST /api/auth/login` y `WS /ws/console` cuando `ADMIN_PASSWORD` está vacío, con generación automática de contraseña efímera en arranque fuera de pruebas.
  - Aislamiento del entorno de subprocesos Minecraft/Forge mediante _allowlist_ (`build_sanitized_subprocess_env()`) en `ProcessManager.start_server()` y `DownloadManager.install_forge_server()`, evitando exponer `ADMIN_PASSWORD` y `SECRET_KEY`.
  - Traslado y migración automática de `.secret_key` fuera de `data/` hacia `panel_state_dir` (`/app/.dockraft_state/.secret_key`) con permisos `0o600`/`0o700`, y eliminación del `chmod` permisivo (`0o644`/`0o755`) en `clean_stale_session_locks()` y `safe_extract_zip()`.
- **Sesiones, WebSocket `/ws/console` y Rate Limiting (`app/core/security.py`, `app/routers/auth.py`, `app/main.py`, `app/core/process_manager.py`):**
  - Persistencia atómica y acotada (`_MAX_REVOKED_TOKENS = 10000`) de `_revoked_tokens` en `.revoked_tokens.json`, rechazando tokens forjados o con marca temporal futura, y vinculación de tokens HMAC a la huella de `ADMIN_PASSWORD`.
  - Revocación de todos los portadores (`Bearer` y cookies) en `logout` y del token anterior en `/api/auth/refresh`.
  - Defensa contra CSWSH en `/ws/console` validando `Origin` antes de `accept()`, eliminación de `?token=` en query string, y cierre automático (`4001`) en `stats_pusher()` y `broadcast_message()` al expirar o revocarse la sesión.
  - Protección contra _bypass_ de `LoginRateLimiter` validando que el _peer_ pertenezca a `TRUSTED_PROXIES` y tomando la IP no confiable más a la derecha en `X-Forwarded-For`.
- **Protección de Backups, Archivos, Diagnósticos y Cadena de Suministro (`app/core/fs_utils.py`, `backup_manager.py`, `file_manager.py`, `diagnostic_manager.py`, `downloader.py`, `plugin_manager.py`, `app/routers/installer.py`):**
  - Exclusión de `PROTECTED_INTERNAL_FILES` (incluyendo `plugin_updates.json` y `dockraft_players.json`) de `create_backup()` y `get_available_targets()`, además de rechazo de compresión de raíz y symlinks en `FileManager` y `BackupManager`.
  - Límites anti-ZipBomb por streaming (`max_entries`, `max_total_bytes`, `max_ratio`) en `safe_extract_zip()` y validación de tamaño de `plugin.yml`.
  - Bloqueo de symlinks y redacción completa de secretos (`admin_password`, `secret_key`, variables de entorno, `webhooks.json` y `rcon.password`) en `DiagnosticManager.share_to_mclogs()`.
  - Verificación criptográfica `SHA-256` (PaperMC) / `SHA-1` (Mojang), validación de dominios HTTPS tras redirecciones y rechazo de `build_id` inexistente en `get_paper_build()`.
  - Coincidencia exacta o por ID explícito de SpigotMC en `PluginManager` (eliminando confusión por subcadena en Spiget).
- **Frontera de Consola, Webhooks, DOM XSS y Endurecimiento General (`process_manager.py`, `player_manager.py`, `webhook_manager.py`, `activity_manager.py`, `task_scheduler.py`, `web/static/js/`):**
  - Filtrado de líneas de chat (`_is_chat_line()`) antes de procesar eventos de consola/plugins/TPS y validación de nombres de jugador en `online_players` y `kick_all_players()`.
  - Escape HTML en Telegram y Email (`_send_email_sync`), `allowed_mentions={"parse": []}` y escape de enlaces Markdown en Discord.
  - Corrección de DOM XSS en `Files.buildUploadItemElement()` (`targetDir`) e `Installer.loadUpdateInfo()`, validación del formato `version.json['id']`, eliminación de `'unsafe-inline'` en `script-src` del CSP y adición de `rel="noopener noreferrer"` en enlaces externos.
  - Validación de `java_path`, comprobación _case-insensitive_ de archivos protegidos, bloqueo `RLock` y neutralización de fórmulas CSV en `ActivityManager`, validación de enums en `tasks.py`, iteración segura en `scheduler_loop()` y ocultación de detalles internos de error en `WebhookManager.test_channel()`.

---

## [1.4.1] - 2026-11-12

### Seguridad (Security)

- **Persistencia Automática de `SECRET_KEY` (`app/config.py`, `app/core/fs_utils.py`):**
  - Cuando no se configura la variable de entorno `SECRET_KEY`, la clave generada se persiste automáticamente en `data/.secret_key` (protegida en `PROTECTED_INTERNAL_FILES`) para conservar las sesiones activas tras reiniciar la aplicación o el contenedor.
- **Sanitización de Comandos de Consola (`app/core/process_manager.py`):**
  - Limpieza de saltos de línea (`\r`, `\n`) y caracteres nulos (`\x00`) en `send_command()` para prevenir inyección multilínea en el flujo `stdin` del servidor.

### Mejorado y Optimizado (Changed & Performance)

- **Modularización Completa de `app/main.py` (`app/routers/`):**
  - Extracción de los endpoints restantes hacia routers dedicados: `auth.py`, `server.py`, `installer.py` y `activity.py`, reduciendo `app/main.py` de ~1,600 a ~291 líneas.
  - Eliminación de 18 esquemas Pydantic duplicados que permanecían huérfanos en `app/main.py`, además de ramas muertas (`inspect.isawaitable`) y scripts temporales (`scratch/`).
- **Consolidación de Lógica Compartida:**
  - Unificación del manejo de cookies de sesión (`set_session_cookies()` y `clear_session_cookies()` en `app/routers/auth.py`).
  - Centralización de la sincronización de alias Java/Bedrock en `server.properties` (`_sync_property_aliases()` en `app/routers/server.py`).
  - Unificación de la resolución de descargas entre `install_server` y `update_server` mediante `resolve_server_download()` (`app/routers/installer.py`).
  - Extracción de `_handle_player_event()` en `app/core/process_manager.py` para centralizar el tracking y los webhooks de conexión/desconexión en formato Java y Bedrock.
  - Centralización de `format_size()` en `app/core/fs_utils.py`, reutilizado por `backup_manager.py` y `plugin_manager.py`.
- **Estabilidad de Tareas Asíncronas (`asyncio.create_task`):**
  - Retención explícita de referencias fuertes para tareas en segundo plano mediante `_track_task()` / `_background_tasks` en `app/routers/installer.py` y atributos dedicados en `ProcessManager` y `app/main.py`, evitando su recolección prematura por el Garbage Collector en Python 3.11/3.12+.
- **Estandarización de Logging:**
  - Reemplazo de todas las llamadas `print()` en producción por `logging` estándar con niveles adecuados (`info`, `warning`, `error`, `debug`) y añadido de trazabilidad en bloques `except Exception:` relevantes (`downloader.py`, `java_manager.py`, `backup_manager.py`, `plugin_manager.py`).

### Corregido (Fixed)

- **Registro Diferenciado de Conexión y Desconexión de Jugadores (`app/core/player_manager.py`):**
  - Unificación de `record_connection()` y `record_disconnection()` mediante `_record_activity()` para distinguir eventos `"join"` y `"leave"`, manteniendo compatibilidad con `last_connection` y registrando además `last_event` y `last_disconnection`.
- **Limpieza de Importación Duplicada (`app/core/plugin_manager.py`):**
  - Eliminación de un `import time` redundante dentro de `parse_console_update_line()`.

---

## [1.4.0] - 2026-11-04

### Seguridad (Security)

- **Protección contra SSRF en Webhooks (`app/core/webhook_manager.py`):**
  - Validación estricta del esquema (`http`/`https`) y resolución DNS con bloqueo de direcciones IP privadas, loopback (`127.0.0.1`), link-local (`169.254.169.254`) y rangos reservados antes de despachar notificaciones o pruebas de webhook.
- **Protección Anti-Zip Bomb y Cuotas en Importación/Restauración (`app/main.py`, `app/core/backup_manager.py`, `app/core/file_manager.py`):**
  - Inspección previa de metadatos (`infolist`) para verificar que el tamaño total descomprimido no supere la cuota de disco disponible ni el ratio máximo de compresión (`100:1`).
  - Extracción segura por streaming en bloques de `64 KB` con contadores en tiempo real y rechazo de enlaces simbólicos o rutas fuera del directorio destino (`Path Traversal`).
- **Endurecimiento de Autenticación y Sesiones (`app/core/security.py`, `app/config.py`):**
  - Persistido automático de `SECRET_KEY` en `data/.secret_key` con permisos restringidos (`0o600`) para conservar las sesiones activas tras reiniciar el contenedor cuando no se define por variable de entorno.
  - Protección contra enumeración de usuarios ejecutando siempre una verificación BCrypt dummy en tiempo constante cuando el usuario no existe.
  - Límite de memoria (`MAX_TRACKED_IPS = 10000`) y purga automática de registros expirados en el limitador de intentos de inicio de sesión (`LoginRateLimiter`).
  - Bandera `Secure` en cookies de sesión configurable dinámicamente según protocolo (`HTTPS` / `X-Forwarded-Proto`) o variable `COOKIE_SECURE`.
- **Sanitización de Argumentos JVM (`app/core/process_manager.py`):**
  - Bloqueo explícito de flags peligrosos de ejecución arbitraria (`-XX:OnOutOfMemoryError`, `-XX:OnError`, `-XX:AbortVMOnException`, `-javaagent`, `-agentlib`, `-agentpath`).

### Mejorado y Optimizado (Changed & Performance)

- ** Modularización del Backend con APIRouter (`app/routers/`):**
  - Desacoplamiento de endpoints de `app/main.py` en módulos dedicados: `auth.py`, `server.py`, `files.py`, `backups.py`, `players.py`, `tasks.py` y `plugins.py`.
- **Optimización Asíncrona y de I/O (`app/core/`):**
  - Descargas de motores de servidor en streaming mediante `client.stream("GET", ...)` con cálculo incremental de SHA-256 sin cargar el `.jar` completo en RAM (`downloader.py`).
  - Ejecución en hilos (`asyncio.to_thread`) de llamadas bloqueantes a `psutil` y escaneo de disco con caché TTL de 10 segundos e invalidación inmediata tras cambios en archivos o respaldos (`fs_utils.py`, `process_manager.py`).
  - Precompilación de expresiones regulares en el motor de análisis de logs y lectura eficiente de las últimas líneas de `latest.log` mediante `deque(f, maxlen=500)` (`process_manager.py`).
- **Persistencia Atómica y Precisión del Programador de Tareas:**
  - Escritura atómica mediante archivo temporal y `os.replace()` para `dockraft_config.json` y `tasks.json`.
  - Evaluación de tareas programadas basada en minuto calendario (`(now.year, now.month, now.day, now.hour, now.minute)`) para evitar omisiones o dobles ejecuciones por deriva del bucle asíncrono (`task_scheduler.py`).
- **Limpieza y Unificación del Frontend (`web/`):**
  - Centralización de `escapeHtml` y `formatBytes` en `window.App` (`console.js`), eliminando implementaciones duplicadas en `backups.js`, `files.js`, `installer.js`, `logs.js`, `players.js` y `tasks.js`.
  - Consolidación de traducciones en `i18n.js`, reglas CSS duplicadas en `style.css` y controles de certificado SSL en `settings.html`.
- **Optimización de Contenedor Docker (`Dockerfile`, `requirements.txt`):**
  - Reparación automática de permisos POSIX en archivos extraídos y directorios del mundo (`level.dat`) antes del arranque, y eliminación de dependencias innecesarias (`passlib`, `pydantic-settings`).

### Corregido (Fixed)

- **Carga del Logo de la Aplicación (`web/templates/`):**
  - Unificación del recurso gráfico en `/static/img/dockraft_logo.png` en `base.html`, `login.html`, `components/header.html`, `footer.html`, `manifest.json` y `sw.js`.
- **Títulos de la Sección de Actualizaciones del Instalador (`installer.html`, `i18n-installer.js`):**
  - Eliminación de la numeración fija (`1.` y `2.`) en las tarjetas _Parches del Motor (Compilación / Build)_ y _Versión del Juego (Minecraft)_ para mantener coherencia visual tanto en motores con builds (Paper/Purpur) como en motores de tarjeta única (Vanilla/Fabric/Forge/Bedrock).

---

## [1.3.3] - 2026-10-14

### Añadido (Added)

- **Módulo y Ventana Modal Exclusiva para Actualización y Cambio de Compilaciones (Builds):**
  - **Tarjeta Exclusiva de Compilación (`#installer-build-card`):** Bloque visual destacado en la pestaña de Instalación, independiente del selector de versiones de Minecraft, que muestra la versión base instalada (`26.3`), la compilación activa (`#186`), y notifica de inmediato cuando hay una nueva compilación oficial disponible con el botón `Cambiar / Actualizar Build`.
  - **Ventana Modal Dedicada (`#modal-change-build`):** Diseñada específicamente para clarificar al usuario la diferencia entre la versión base del juego y la compilación del motor:
    - Explica que la versión de Minecraft permanece inalterada en `26.3` mientras que se actualizan el núcleo interno y los parches de estabilidad de Paper/Purpur.
    - Comparativa visual lado a lado: Build instalada (`#186`) vs. Build de destino (`#189` recomendada).
    - Selector dinámico de compilaciones que consulta la API de builds (`/api/installer/builds`) con resúmenes de commits/cambios.
    - Lista de garantías de seguridad visibles (copia de seguridad preventiva automática, integridad de archivos verificada por SHA-256, datos y mundos 100% preservados, guardado con `save-all` y reinicio automático).
  - **Endpoint Backend `/api/installer/builds` y Parámetro `build` en `/api/installer/update`:**
    - Soporte completo para consultar el historial de builds recientes y descargar exactamente la compilación solicitada por el usuario (o la más reciente por defecto), etiquetando las copias preventivas como `pre-update-26.3-b189`.
- **Detección y Notificación de Compilaciones Continuas (Builds) para Paper, Purpur, Folia y Velocity:**
  - `downloader.detect_server_build()`: Extracción automática del número de compilación interno (`Build #`) desde `version_history.json`, registros de arranque (`logs/latest.log`), nombres de archivo jar y metadatos del manifiesto (`META-INF/MANIFEST.MF`).
  - Persistencia de `server_build` en la configuración de runtime (`dockraft_config.json`) al instalar o actualizar servidores.
  - Alerta inteligente de nueva compilación: cuando el servidor se encuentra en la última versión de Minecraft (ej. `26.3`), pero el portal oficial ha publicado una compilación posterior (ej. `#187` / `#188` / `#189` frente a `#186`), el panel notifica `Nueva build disponible` y abre directamente la ventana modal exclusiva para aplicar el cambio.

- **Rediseño y Separación Clara de Actualizadores en el Instalador:**
  - **Estructura Visual Unificada e Intuitiva:** Se unificó la sección de actualizaciones del servidor en un panel principal subdividido en 2 bloques independientes y numerados:
    - **1. Parches del Motor (Compilación / Build):** Exclusivo para optimizaciones internas, parches de estabilidad y seguridad de Paper/Purpur manteniendo la misma versión del juego (sin impacto en los clientes de los jugadores). Cuenta con su propio indicador de build activa, aviso de nueva build y acceso directo a la ventana modal de selección de build.
    - **2. Versión del Juego (Minecraft):** Exclusivo para ascensos o descensos de la versión mayor del juego (ej. de 26.3 a 26.4 o 26.2), aclarando explícitamente que requiere que los clientes de los jugadores usen esa misma versión para conectarse.
  - **Desacoplamiento Funcional Completo:** Se eliminó la inyección cruzada donde las compilaciones de build sobrescribían el selector de versiones y el botón de versión de Minecraft, así como la redirección forzada que abría la modal de builds al pulsar "Actualizar Servidor". El botón de la versión mayor ahora indica de manera precisa `Cambiar a Minecraft {versión}` o `Reinstalar Minecraft {versión}`.
  - **Depuración de Código Muerto y Redundancias:** Limpieza de importaciones no utilizadas y variables huérfanas en el backend (`process_manager.py`, `file_manager.py`, `task_scheduler.py`, etc.), eliminación de selectores de compatibilidad obsoletos en JavaScript y remoción de bloques de barra de progreso duplicados en la plantilla HTML.

---

## [1.3.2] - 2026-09-22

### Corregido (Fixed)

- **Extracción Automática de Versión de la Aplicación en Docker:**
  - `CHANGELOG.md` ahora se copia explícitamente en la imagen Docker (`Dockerfile`), permitiendo que `_read_version_from_changelog()` lea la versión real dinámicamente tanto en local como dentro de contenedores.
  - Se amplió la búsqueda a múltiples rutas posibles (`BASE_DIR`, `/app`, `cwd`) y se actualizó el valor de respaldo a `1.3.2` (eliminando la versión `1.0.0` que quedaba residual si el archivo no se encontraba).
- **Detección de Avisos sin Prefijos de Corchetes (ej. CMILib) y sin Enlace Directo:**
  - El motor de análisis de consola ahora reconoce anuncios en lenguaje natural donde el nombre del plugin está dentro del mensaje en lugar de al inicio entre corchetes (ej: `"New version of CMILib was detected. Please update it (1.5.9.9 -> 1.6.0.0)"`).
  - Extracción de versiones en transiciones numéricas (`1.5.9.9 -> 1.6.0.0`) y enriquecimiento automático mediante la API de Spiget para localizar el recurso en SpigotMC.
  - En la interfaz web, si un aviso no dispone de enlace oficial, se añade un botón de búsqueda alternativa (`Buscar ↗`) hacia Google/Spigot para evitar dejar enlaces muertos.
- **Soporte para Avisos de Actualización en Español y Multilínea (ej. EssentialsX):**
  - Reconocimiento de avisos localizados en español (`¡Estás a 1 compilación(es) de desactualización de EssentialsX!`) y en inglés (`build(s) out of date`).
  - Fusión automática de avisos complementarios de múltiples líneas: cuando un plugin emite el aviso en una línea y el enlace en la siguiente (`Descárgala aquí: https://...` / `Download here: ...`), Dockraft combina ambos en una única tarjeta unificada con la versión y el botón de descarga.
- **Filtro de Falsos Positivos de Plugins Actualizados (ej. RealScoreboard):**
  - Incorporadas frases como `"The plugin is updated to the latest version"` y `"está actualizado a la última versión"` al filtro de avisos negativos (`is_negative_notice`), evitando que confirmaciones de que un plugin ya está al día se clasifiquen como actualizaciones pendientes.
- **Avisos de Actualización de Plugins Persistentes y Cotejo en Disco:**
  - Los avisos de actualización de plugins ya no persisten tras actualizar. `_is_false_positive_entry()` ahora coteja automáticamente la versión anunciada contra la versión instalada en el directorio de plugins (`data/plugins/*.jar`). Si el plugin ya cuenta con una versión igual o superior (ej: `CMILib 1.6.0.0` instalado), el aviso se descarta de inmediato.
  - Al consultar actualizaciones (`get_detected_updates`), se depura la memoria en tiempo real purgando cualquier plugin que ya haya sido actualizado en disco.
  - Al iniciar el servidor, el cache se limpia (`clear_for_server_start()`), y el escaneo de registros (`scan_console_logs()`) respeta los límites de sesión (`session_markers`), analizando exclusivamente las líneas generadas desde el último arranque del servidor para evitar procesar logs de sesiones previas al reinicio.
  - Expandido el detector de frases negativas (`NEGATIVE_UPDATE_PATTERN` / `_NEGATIVE_EXTRA_PHRASES`) con protección contra falsos negativos cuando la frase va precedida de `NOT` (ej: `"You are NOT running the latest version"`).
  - Añadido helper `_is_false_positive_entry()`: descarta casos donde la versión "disponible" reportada en el aviso no es numéricamente mayor que la versión actual indicada en el mismo mensaje (ej: ViaVersion en `5.12.0-SNAPSHOT` recibiendo aviso de `5.12.0`).
- **Restauración Fiable del Botón de Escaneo:**
  - Se implementó `_restoreScanButton()` en `installer.js` para garantizar que el botón de escaneo retorne invariablemente a su icono y texto original en reposo, evitando que quede fijado en `"Escaneando..."`, y sincronizando la notificación toast para mostrarse una vez restaurado el botón.

---

## [1.3.1] - 2026-09-20

### Corregido (Fixed)

- **Unificación de Diálogos de Confirmación Flotantes:**
  - Sustitución del cuadro de diálogo nativo del navegador (`confirm()`) por la ventana modal flotante del panel (`App.confirm()`) al limpiar los avisos de actualización de plugins en el Instalador (`clearAllConsoleUpdates`), garantizando una estética visual coherente y con diseño oscuro unificado.
- **Depuración de Diccionarios y Traducciones:**
  - Eliminación de claves redundantes en `i18n.js` (`banner_version_label` y bloque duplicado de opciones de inicio automático y caídas).
  - Incorporación de la clave de traducción `t_file_upload_cancel_confirm` en español e inglés para la confirmación al cerrar el gestor de subidas con transferencias activas.

### Modificado (Changed)

- **Cache-Busting de Recursos del Cliente:**
  - Actualización de parámetros de versión de recursos en `base.html`, `footer.html` e `index.html` a `v1.3.1`.

---

## [1.3.0] - 2026-09-20

### Agregado (Added)

- **Administrador de Subidas Flotante (Upload Manager Widget):**
  - Panel flotante moderno y minimizable en la esquina inferior derecha (estilo Google Drive/OneDrive).
  - Visualización del progreso individual y global con contador de bytes transferidos, porcentaje en tiempo real y velocidad de transferencia en MB/s (`XMLHttpRequest.upload.onprogress`).
  - Control de cola concurrente (hasta 2 subidas simultáneas) para no saturar la red ni la I/O del servidor.
  - Opciones de cancelación individual (`xhr.abort()`), reintento tras fallo y limpieza de completados.
- **Soporte de Subida Múltiple y Drag & Drop:**
  - Atributo `multiple` habilitado en el selector de archivos del gestor de archivos.
  - Zona de arrastre y soltar (Drag & Drop) sobre la tabla de archivos con overlay visual translúcido e indicación dinámica de la carpeta destino.
  - Prevención global de eventos de arrastre en `window` para evitar que el navegador abra el archivo directamente o recargue la pestaña por error.
- **Persistencia de Navegación y Scroll:**
  - Almacenamiento y restauración automática del directorio activo en `sessionStorage` (`dockraft_files_current_path`).
  - Refresco silencioso de la tabla (`silent: true`) al terminar de subir archivos, eliminando el parpadeo y conservando la posición exacta de scroll del usuario.
  - Conservación de la subcarpeta actual al alternar entre pestañas (Consola, Métricas, Archivos, etc.).
- **Internacionalización (i18n):**
  - Nuevas cadenas de traducción en español e inglés para todos los estados de subida, badges, botones y textos de arrastre en `i18n-files.js`.

### Modificado (Changed)

- **Cache-Busting de Recursos del Cliente:**
  - Incremento de versiones de scripts y estilos en `base.html`, `footer.html`, `index.html` y módulos correspondientes a `v1.3.0`.

### Corregido (Fixed)

- **Salto al inicio al subir archivos:**
  - Solucionado el colapso del contenedor que restablecía el scroll a `0` y la pérdida de la ruta actual durante las recargas de la lista de archivos.
- **Incompatibilidad en llamada a BackupManager:**
  - Corregida llamada a `backup_manager.create_backup` en el pipeline de actualización de `app/main.py` y añadido soporte para el alias `compress` en `BackupManager.create_backup`.

---

## [1.2.0] - 2026-09-15

### Agregado (Added)

- **Monitoreo de Espacio en Disco y Alerta Inteligente en Métricas:**
  - Nueva tarjeta KPI de Espacio en Disco en la pestaña de Métricas que muestra en tiempo real los GB usados vs límite asignado, porcentaje de uso y espacio libre disponible.
  - Barra de progreso visual compacta con cambio de color automático (cian para estado normal, ámbar para advertencia y rojo para crítico).
  - Banner inteligente de alerta de espacio en disco en la parte superior del panel de telemetría:
    - **Modo Advertencia (`>= 75%`):** Aviso preventivo para recomendar limpieza de respaldos o archivos antes de agotar la capacidad.
    - **Modo Crítico (`>= 90%`):** Alerta de alta prioridad con botones de acceso directo para explorar archivos (`/data`) o ajustar el límite en Configuración antes de que se bloqueen las escrituras del servidor.
  - Telemetría histórica de almacenamiento: ahora cada muestra del búfer circular registra `disk_used_mb`, `disk_limit_mb` y `disk_percent`.
  - Nueva serie opcional `Disco %` en el lienzo interactivo de telemetría (Canvas) y detalle de almacenamiento en el tooltip flotante al pasar el cursor.
- **Mejoras Integrales en el Administrador de Archivos (Files Tab):**
  - **Subida por Arrastre (Drag & Drop):** Superposición visual con detección de destino (`/data/...`) al arrastrar archivos externos hacia el explorador.
  - **Subida múltiple de archivos:** Carga masiva secuencial con notificaciones de progreso en vivo.
  - **Buscador en Tiempo Real:** Campo de búsqueda interactivo con filtrado instantáneo en memoria sin recargar la página ni realizar peticiones adicionales.
  - **Selección Múltiple y Acciones en Lote:** Checkbox general y por fila, barra de herramientas flotante con contador dinámico, borrado masivo seguro (`/api/files/bulk-delete`) y empaquetado en archivo `.zip` simultáneo (`/api/files/bulk-compress`).
  - **Editor de Texto Mejorado:** Soporte para indentación con la tecla `Tab` (2 espacios sin desenfocar), atajo de teclado global `Ctrl+S` / `Cmd+S`, y barra de estado inferior con contador dinámico de línea, columna y caracteres.
  - **Optimización Táctil y Móvil:** Botón contextual de tres puntos `•••` por elemento para pantallas táctiles y ocultación de columnas secundarias en pantallas reducidas.
- **Redirección Oficial de Versiones y Changelogs por Motor:**
  - Botones contextuales que enlazan directamente a los portales oficiales de descarga y notas de cada software (PaperMC en `papermc.io`, Purpur en `purpurmc.org`, Fabric en `fabricmc.net`, Forge en `minecraftforge.net`, Bedrock Changelogs en `feedback.minecraft.net` y Vanilla en `minecraft.net`).
- **Pruebas Automatizadas:**
  - Suite de pruebas unitarias para operaciones de archivo por lote (`tests/test_file_operations.py`).
  - Suite de pruebas para telemetría de rendimiento y almacenamiento en disco (`tests/test_metrics_telemetry.py`).

### Modificado (Changed)

- **Estandarización Visual de Iconos (Sin Emojis):**
  - Sustitución de todos los emojis residuales (`⚠️`) por iconos vectoriales SVG limpios y consistentes en las pestañas de Instalador, Archivos y Métricas.
  - Unificación de estilos y badges de estado.
- **Telemetría Dinámica de Rendimiento TPS:**
  - Conexión dinámica de la tarjeta KPI de TPS en Métricas para reflejar los valores de 1m, 5m y 15m recopilados por el gestor de procesos en tiempo real, distinguiendo estados `Óptimo` (>=18), `Aceptable` (15-17.9), `Bajo` (<15) y `Fuera de línea`.
- **Actualización de Versiones de Recursos (Cache-Busting):**
  - Actualización de versiones de scripts `files.js?v=1.2.4`, `i18n-files.js?v=1.2.4`, `metrics.js?v=1.2.4`, `i18n-metrics.js?v=1.2.4` e `installer.js?v=1.2.4`.

### Corregido (Fixed)

- **Desplazamiento y Espacio Blanco del Teclado Virtual en Login Móvil:**
  - Corrección del espacio en blanco al desplegar el teclado en teléfonos móviles mediante la directiva `interactive-widget=resizes-content` en el viewport, altura dinámica `100dvh`, declaración de `color-scheme: dark` y fondo oscuro permanente en la etiqueta `html`.
- **Eliminación de Advertencias Duplicadas en el Instalador:**
  - Supresión de la alerta redundante de inestabilidad de versiones beta para mantener una interfaz limpia con la tarjeta oficial de versiones.

---

## [1.1.0] - 2026-09-15

### Agregado (Added)

- **Paginación en Registros de Actividad:**
  - Selector interactivo de cantidad de registros por página (15, 25, 50, 100 registros).
  - Controles de navegación dinámica con páginas numeradas, botones previo/siguiente y elipsis inteligente (`web/templates/tabs/logs.html` y `web/static/js/logs.js`).
  - Nuevas traducciones i18n para controles de paginación en español e inglés (`web/static/js/i18n.js`).
- **Soporte Completo para Gestores de Contraseñas (Bitwarden y Móvil):**
  - Formulario estructurado con `method="post"` y `action="/api/auth/login"` en la pantalla de acceso.
  - Atributos `name="username"`, `name="password"`, `autocomplete="username"`, `autocomplete="current-password"`, `autocapitalize="none"`, `autocorrect="off"`, `spellcheck="false"`.
  - Detección nativa y autorrelleno instantáneo en Android, iOS, Bitwarden y extensiones de navegador.
- **Detección Avanzada de Canales en PaperMC:**
  - Nuevo método `get_paper_classified_versions` en `app/core/downloader.py` con caché en memoria (180s) que consulta el canal real de compilaciones (`builds/latest`) en la API v3 de PaperMC.
  - Distinción automática entre versiones experimentales (`ALPHA`) y versiones estables (`STABLE`), evitando falsos positivos de actualización cuando se lanzan versiones preliminares (como Minecraft 26.3 en Paper).
- **Visualizador de Cambios y Notas de Versión (Changelog & Betas):**
  - Enlaces directos y contextuales al registro oficial de cambios (`minecraft.wiki` y portales oficiales de cada motor) para cualquier versión seleccionada (Vanilla, Bedrock, Paper, Purpur, Fabric, Forge).
  - Tarjeta informativa dinámica con consejo de actualización: orientación comparativa sobre cuándo conviene quedarse en la versión Estable (para comunidades y servidores con plugins) o cuándo probar versiones Beta/Snapshot/Experimental (en entornos de prueba o para explorar novedades).
- **Flujo de Publicación de Releases en GitHub:**
  - Flujo de GitHub Actions para generar automáticamente GitHub Releases con notas de cambios al publicar tags de versión (`v*`).
- **Pruebas Automatizadas:**
  - Nuevas suites de pruebas unitarias para clasificación de versiones PaperMC (`tests/test_paper_classification.py`) y supresión de comandos silenciosos (`tests/test_silent_commands.py`).

### Modificado (Changed)

- **Centralización i18n de Versión en Footer y Cache-Busting de Cliente:**
  - La versión del panel mostrada en el pie de página ahora se administra de forma centralizada en el diccionario de traducciones (`web/static/js/i18n.js` con clave `footer_version`), respetando la arquitectura de internacionalización del proyecto.
  - Se incrementaron los parámetros de versión de los scripts en `index.html`, `base.html` y el Service Worker PWA (`dockraft-v7`) para garantizar una actualización instantánea en el navegador sin retención de scripts antiguos en caché.
- **Consola Interactiva Silenciosa:**
  - Supresión limpia de la salida en consola para sondeos automáticos en segundo plano (`tps` cada 45s y `/list` cada 3 min), evitando inundar el terminal interactivo.
  - Las métricas de TPS y jugadores en línea se siguen actualizando en tiempo real sin interrupciones.
  - Los comandos ejecutados manualmente por el administrador en la consola continúan mostrándose con normalidad.
- **Estandarización de Plantillas Jinja2:**
  - Migración de las variables de sesión del login a atributos `data-*` en `#login-card`.
  - Reemplazo de directivas de plantilla en atributos `style=""` por condicionales HTML completos, eliminando advertencias y errores de analizadores CSS y JavaScript.

### Corregido (Fixed)

- **Índice de Versiones en Purpur:**
  - Corrección en `app/core/task_scheduler.py` para leer la versión más reciente en el índice `vers[0]` (la API de Purpur retorna versiones en orden descendente).
- **Llamada de Copia de Seguridad Preventiva:**
  - Corrección de tipado en `app/main.py` al llamar `backup_manager.create_backup(...)` sincrónicamente y con soporte para el parámetro `compression` / `compress`.
  - Soporte de compatibilidad para el alias `compress` en `app/core/backup_manager.py`.

### Seguridad (Security)

- **Mitigación contra Zip Slip por Enlaces Simbólicos:**
  - Inspección con `stat.S_ISLNK` en la restauración de respaldos (`backup_manager.py`) y en la descompresión de archivos (`file_manager.py`) para rechazar archivos zip con enlaces simbólicos que apunten fuera de la raíz de datos.
- **Sanitización Preventiva de Credenciales:**
  - Redacción automática de contraseñas (`admin_password`) y claves secretas (`secret_key`) antes de subir registros de error o caídas al servicio de diagnóstico externo `mclo.gs`.

---

## [1.0.0] - 2026-09-10

### Agregado (Added)

- **Panel de Control Web Dockraft:**
  - Interfaz web moderna, responsiva y temática oscura para la administración de servidores de Minecraft Java y Bedrock.
  - Soporte para múltiples motores de servidor: PaperMC, Purpur, Vanilla, Fabric, Bedrock y Forge.
- **Consola Interactiva en Vivo:**
  - Conexión WebSocket bidireccional para visualización de logs en tiempo real y ejecución de comandos de consola.
- **Administrador de Archivos:**
  - Explorador de archivos con soporte para subir, descargar, editar, renombrar, duplicar y descomprimir archivos del servidor.
- **Copias de Seguridad (Backups):**
  - Generación y restauración de copias de seguridad con compresión ZIP y filtros de alcance (Mundos, Plugins, Completo).
- **Gestión de Jugadores:**
  - Administración en vivo de jugadores conectados, operadores (OP), lista blanca (Whitelist), baneos y expulsiones.
- **Instalador y Actualizador:**
  - Instalación guiada de versiones oficiales con verificación de integridad y reinicios automáticos seguros.
- **Tareas Automatizadas (Cron Scheduler):**
  - Programación periódica de comandos, respaldos automáticos y reinicios del servidor.
- **Webhooks y Notificaciones:**
  - Alertas automáticas para Discord, Telegram y Correo Electrónico (SMTP).
- **Seguridad Base:**
  - Autenticación mediante tokens de sesión HMAC-SHA256, cookies seguras `HttpOnly` / `SameSite=Lax`, limitador de intentos de acceso (Rate Limiting) y bloqueo temporal tras fallos reiterados.
