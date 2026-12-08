<table>
  <tr>
    <td width="140" align="center" valign="middle">
      <img src="web/static/img/dockraft_logo.svg" alt="Dockraft Logo" width="120" />
    </td>
    <td valign="middle">
      <h2>🎮 Dockraft — Dedicated Minecraft Server Hub (Docker, Windows & Linux)</h2>
      <p><strong>Panel web ultra-ligero multi-instancia para administrar uno o múltiples servidores de Minecraft (Java & Bedrock) en un solo contenedor Docker, Windows o Linux AppImage.</strong></p>
      <p>
        <a href="https://hub.docker.com/r/marcusm99/dockraft"><img src="https://img.shields.io/badge/docker%20hub-marcusm99%2Fdockraft-0db7ed?style=flat-square&logo=docker" alt="Docker Hub" /></a>
        <a href="https://github.com/GMS-EC/dockraft/releases/latest"><img src="https://img.shields.io/badge/releases-Windows%20%7C%20AppImage-3ca374?style=flat-square&logo=github" alt="GitHub Releases" /></a>
        <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL%20v3-007ec6?style=flat-square&logo=gnu" alt="License" /></a>
        <a href="https://fastapi.tiangolo.com"><img src="https://img.shields.io/badge/framework-fastapi-009688?style=flat-square&logo=fastapi" alt="FastAPI" /></a>
        <a href="https://gmsec.cc"><img src="https://img.shields.io/badge/author-gmsec.cc-8a2be2?style=flat-square&logo=globe" alt="gmsec.cc" /></a>
        <br />
        <img src="https://img.shields.io/badge/platform-Docker%20%7C%20Windows%20x64%20%7C%20Linux%20AppImage-black?style=flat-square&logo=linux" alt="Platform" />
      </p>
    </td>
  </tr>
</table>

<p>
  🌐 <strong>Select Language / Selecciona Idioma:</strong> <a href="#-versión-en-español"><strong>ES Español</strong></a> | <a href="#-english-version"><strong>GB English</strong></a>
</p>

<table width="100%">
  <tr>
    <td align="center" width="50%">
      <img src="web/static/img/dockraft_console.png" alt="Consola interactiva en tiempo real" width="100%" />
      <sub><b>Consola interactiva y control en tiempo real</b></sub>
    </td>
    <td align="center" width="50%">
      <img src="web/static/img/dockraft_metrics.png" alt="Telemetría y rendimiento" width="100%" />
      <sub><b>Telemetría de hardware y gráficos de rendimiento (TPS)</b></sub>
    </td>
  </tr>
</table>

---

## 🇪🇸 Versión en Español

### 💡 ¿Por qué Dockraft? (Hub Multi-Instancia Ultra-Ligero con SQLite)

Los paneles tradicionales para Minecraft como **Crafty Controller** o **Pterodactyl** suelen requerir bases de datos pesadas (MySQL/PostgreSQL), colas de procesos (Redis/Celery), demonios separados y múltiples contenedores que consumen entre **350 MB y más de 1 GB de memoria RAM en reposo** antes de encender el primer servidor.

**Dockraft sigue una arquitectura Hub Multi-Instancia (1 contenedor → múltiples servidores):** administras uno o varios servidores Java y Bedrock aislados desde un único contenedor ligero sin servicios externos pesados.

- **SQLite embebido (modo WAL)**: Toda la configuración, usuarios, instancias, planes, pagos, tareas, logs de actividad, webhooks y registros de envío viven en un único archivo local (`.dockraft_state/dockraft.db`) con respaldo descargable en 1 clic desde el Hub.
- **Multi-Instancia por defecto + Multi-Usuario opcional (`MULTI_USER=true`)**: Administra tus propios servidores desde el Hub o habilita cuentas de clientes (`client`) con cuotas de RAM, CPU, disco, backups, planes, ciclo de facturación y URL única por servidor.
- **Monitor General y Telemetría de Red en Vivo**: Supervisa CPU, RAM, jugadores activos y tráfico de red (**bajada/subida en tiempo real `KB/s`, `MB/s`, `Mbps`**) de todo el host y de cada instancia en una gráfica unificada, además de asignar manualmente la IP de Playit.gg (en el host) o dominio por servidor.
- **Consumo mínimo**: El panel corre en un único proceso asíncrono FastAPI/Uvicorn consumiendo **~50–80 MB de RAM** y **~0 % de CPU en reposo**.

---

### 📊 Comparativa de Consumo Real de Memoria RAM

| Panel de Control  | Consumo en Reposo (Idle) | Tiempo de Arranque  | Modelo Multi-Servidor                                           |
| :---------------- | :----------------------: | :-----------------: | :-------------------------------------------------------------- |
| **Dockraft**      | **~50–80 MB** (~0 % CPU) |   **~1 segundo**    | **Múltiples servidores aislados en 1 contenedor (FastAPI + SQLite)** |
| Crafty Controller |     ~350 MB a 700 MB     |  ~20 a 30 segundos  | Multi-servidor pesado (Tornado, Flask, SQLite/Postgres)         |
| Pterodactyl Panel |     ~800 MB a 1.2 GB     | Múltiples servicios | Infraestructura distribuida (PHP, Nginx, DB, Redis, Wings)      |

---

### ✨ Características Principales

- 🕹️ **Instalador en 1 Clic + Modpacks Modrinth**: Descarga oficial, aceptación automática de EULA, detección de Java compatible (17, 21 y 25) y configuración inicial para:
  - **PaperMC** / **Purpur**: Rendimiento optimizado y soporte completo de plugins.
  - **Mojang Vanilla**: Servidor oficial clásico sin modificaciones.
  - **Fabric**, **Minecraft Forge**, **NeoForge** y **Quilt**: Soporte completo de mods modernos e instalador de modpacks **`.mrpack`** / **Modrinth**.
  - **Bedrock Dedicated**: Para móviles, consolas (Xbox, PlayStation, Switch) y Windows.
  - **Velocity Proxy**: Proxy oficial de PaperMC con Java 21 recomendado, configuración automática de `velocity.toml`, flags G1GC para proxy, apagado limpio con `shutdown`, **asistente en 1 clic para enlazar Velocity con servidores Paper/Purpur/Spigot del Hub** (`forwarding.secret`, `online-mode=false`, `paper-global.yml` / `spigot.yml`) y **editor guiado** de `velocity.toml`, `paper-global.yml` y `spigot.yml`.
  - **Importar Servidor (`.zip`)**: Migra servidores existentes subiendo un archivo comprimido.
- 🏢 **Hub de Administración Centralizado**:
  - **Servidores & Monitor**: Control rápido (*Iniciar / Detener / Suspender / Reactivar*), buscador y gráfica global de CPU, RAM, jugadores y red (`RX/TX`).
  - **Planes y Facturación**: Plantillas reutilizables de recursos/precios, control de vencimientos, renovación en 1 clic, historial de pagos (`billing_payments`) y automatización de ciclo de vida (aviso 3 días antes, aviso el día del vencimiento, suspensión al día siguiente, aviso final 1 día antes de borrar y eliminación automática tras los días de gracia).
  - **Usuarios (`MULTI_USER=true`) y Sub-usuarios (RBAC)**: Cuentas con cuotas, restablecimiento de contraseña, `Reset MFA`, reenvío de bienvenida por correo y **colaboradores por servidor** con 8 permisos granulares (`console`, `power`, `players`, `files`, `backups`, `tasks`, `settings`, `installer`), presets (*Moderador*, *Co-Admin*) y aislamiento total de facturación.
  - **Respaldo de BD**: Descarga consistente de `dockraft.db` desde el Hub Admin.
- 🔔 **Notificaciones Separadas por Rol**:
  - **Por servidor**: **Discord** en 1 clic (con validación HTTPS y protección SSRF).
  - **Clientes (SMTP HTML)**: Correos estilizados con plantillas Jinja2 (bienvenida, renovación, recordatorios, suspensión, aviso final y restablecimiento de clave) con **vista previa en vivo** desde el panel.
  - **Administrador (Telegram)**: Alertas operativas con severidad (`🔴`, `🟡`, `🟢`, `ℹ️`) para caídas, bucles de crasheo, fallas de respaldos/tareas, creación de servidores, suspensiones, renovaciones y vencimientos, más registro visible de envíos recientes.
- 📟 **Consola en Vivo, Tareas Cron, Respaldos Selectivos y Gestor de Archivos**:
  - Transmisión en tiempo real por WebSocket, comandos previos/posteriores con **espera configurable en segundos (`0–3600 s`)** en tareas y políticas de respaldo, editor de archivos integrado, descompresión `.zip` y **descarga de carpetas completas en `.zip`** (disponible incluso si un servidor está suspendido para que el cliente rescate sus mundos).
- 🔒 **Seguridad Avanzada, 2FA/Passkeys y Resource Guard por Instancia**:
  - Contraseñas con `PBKDF2-HMAC-SHA256`, tokens HMAC `v2` revocables, bloqueo temporal tras 5 intentos fallidos de login, **cifrado en reposo (`enc1$`)** para secretos en SQLite, **2FA (TOTP RFC 6238)** con QR SVG offline + 8 códigos de recuperación, **Passkeys (WebAuthn / FIDO2)** sin contraseña, **historial de sesiones con cierre individual**, edición de perfil propio en **Mi Cuenta**, alertas de seguridad por correo SMTP y recuperación por código de 6 dígitos (`MULTI_USER=true`).
  - **Presupuesto global de recursos (`DOCKRAFT_MAX_RAM_GB`, `DOCKRAFT_MAX_CPU_CORES`, `DOCKRAFT_MAX_DISK_GB`)**: Monitor enfocado únicamente en el consumo de Dockraft + bloqueo automático ante sobre-asignación de RAM, CPU o disco.
  - **Límites activos y protección Crash-Loop**: afinidad real de CPU (`cpu_affinity` repartida por instancia), límite de memoria off-heap Java (`-XX:MaxDirectMemorySize`), watchdog RSS en vivo para Bedrock/Java, vigilante de cuota de disco (pre-arranque y en vivo) y **auto-reinicio inteligente anti-Crash-Loop** configurable con pausa automática, alerta persistente y aviso crítico por Telegram.

---

### 🧭 Guía Rápida de Uso (Hub y Multi-Usuario)

#### Modo Personal / Amigos (`MULTI_USER=false`, por defecto)
1. Inicia sesión con tu usuario `admin` y entra al **Hub de Servidores**.
2. Usa la instancia `default` o pulsa **+ Nueva Instancia** para crear servidores adicionales (cada uno recibe un puerto libre del rango expuesto y su propia carpeta en `/server_instances/<id>`).
3. Si usas **Playit.gg** o un dominio propio, ejecútalo en el servidor host y pega la IP/dominio público en el campo de dirección de cada instancia para que aparezca con botón de copia rápida.

#### Modo Hosting / Clientes (`MULTI_USER=true`)
1. Activa `MULTI_USER=true` en tu `.env` o `docker-compose.yml` y reinicia el contenedor.
2. En **Hub → Notificaciones**, configura **SMTP** (usa **Vista previa** y **Enviar prueba**), **Telegram Admin** y las reglas de **Automatización de Facturación**.
3. En **Hub → Planes**, define tus planes de RAM/CPU/disco/precio.
4. En **Hub → Usuarios**, crea las cuentas de tus clientes (con su correo para recibir credenciales y avisos).
5. En **Hub → + Nueva Instancia**, selecciona al cliente y plan: Dockraft crea el servidor, envía el correo de bienvenida y comienza a vigilar vencimientos en **Facturación**.

---

### ⚡ Rendimiento y TPS (Ticks Per Second)

|       TPS       |     Estado      | Experiencia                              |
| :-------------: | :-------------: | :--------------------------------------- |
|    **20.0**     |    🟢 Óptimo    | Sin retrasos.                            |
| **18.0 – 19.9** | 🟡 Carga Ligera | Prácticamente imperceptible.             |
| **15.0 – 17.9** | 🟠 Lag Moderado | Retraso leve en cofres, redstone y mobs. |
|   **< 15.0**    |  🔴 Sobrecarga  | Rubberbanding y bloques que reaparecen.  |

---

### 🖥️ Versiones de Escritorio (Windows y Linux AppImage — Sin Docker)

Además de la versión en contenedor Docker, **Dockraft** cuenta con ediciones nativas de escritorio para **Windows (`.exe`)** y **Linux (`.AppImage`)** en [**Releases**](https://github.com/GMS-EC/dockraft/releases/latest) (`Dockraft-Windows-Setup-<version>.exe`, `Dockraft-Windows-Portable-<version>.exe` y `Dockraft-Linux-<version>-x86_64.AppImage`).

- **Icono en Bandeja del Sistema**: Gestor de instancias locales, puertos, creación rápida, configuración inicial (`ES` / `EN`), buscador de actualizaciones y apagado limpio.
- **Descarga automática de Java (17, 21 y 25)** y almacenamiento unificado en `~/Dockraft` (o modo portable).

#### 🛠️ Compilar desde el Código Fuente (Windows y Linux)
- **Windows (PowerShell)**:
  ```powershell
  pip install -r requirements.txt -r packaging/windows/requirements-windows.txt
  powershell -ExecutionPolicy Bypass -File .\packaging\windows\build_windows.ps1
  ```
- **Linux (Bash)**:
  ```bash
  pip install -r requirements.txt -r packaging/linux/requirements-linux.txt
  chmod +x packaging/linux/build_appimage.sh packaging/linux/AppRun
  ./packaging/linux/build_appimage.sh
  ```

---

### 🚀 Despliegue con Docker Compose (Recomendado para Servidores/VPS)

#### Opción 1: Copiar y Pegar (Recomendado)

Crea una carpeta en tu servidor y guarda este `docker-compose.yml`:

```yaml
services:
  dockraft:
    image: marcusm99/dockraft:latest
    container_name: dockraft
    restart: unless-stopped
    ports:
      - "8000:8000" # Panel Web
      - "25565-25569:25565-25569" # 5 servidores Minecraft Java (TCP)
      - "19132-19141:19132-19141/udp" # 5 servidores Minecraft Bedrock (UDP pares IPv4+IPv6)
    environment:
      - TZ=America/Guayaquil
      - MULTI_USER=false # true para habilitar cuentas de clientes, planes y facturación
      - INSTANCES_DIR=/server_instances
      - ADMIN_USER=admin
      - ADMIN_PASSWORD=MiContraseñaSegura
      - SECRET_KEY=genera_una_clave_secreta_con_openssl # openssl rand -hex 32
      - HTTPS_ENABLED=false       # true solo con dominio https:// (en http:// bloquea la cookie de login)
      - TRUST_PROXY_HEADERS=false # true detrás de Nginx/Caddy/Cloudflare para registrar la IP real
      - SESSION_TIMEOUT_MINUTES=60
      - DOCKRAFT_MAX_RAM_GB=0       # Opcional: RAM máxima dedicada a Dockraft (0 = host)
      - DOCKRAFT_MAX_CPU_CORES=0    # Opcional: núcleos CPU dedicados a Dockraft (0 = host)
      - DOCKRAFT_MAX_DISK_GB=0      # Opcional: disco máximo dedicado a Dockraft (0 = host)
    volumes:
      - ./data:/server_data
      - ./backups:/server_backups
      - ./instances:/server_instances
      - ./.dockraft_state:/app/.dockraft_state
```

Inicia el contenedor:

```bash
docker compose up -d
```

#### Opción 2: Clonando el repositorio oficial

```bash
git clone https://github.com/GMS-EC/dockraft.git
cd dockraft
cp .env.example .env
# Edita ADMIN_PASSWORD y SECRET_KEY en .env
docker compose up -d
```

El panel estará disponible en **`http://localhost:8000`**. Si necesitas más de 5 servidores simultáneos, amplía `MC_JAVA_PORTS` o `MC_BEDROCK_PORTS` en `.env` (para Bedrock usa pares de puertos consecutivos IPv4 + IPv6: `19132/19133`, `19134/19135`, etc.).

---

### 🐳 Despliegue con Docker Run Directo

```bash
docker run -d \
  --name dockraft \
  -p 8000:8000 \
  -p 25565-25569:25565-25569 \
  -p 19132-19141:19132-19141/udp \
  -v ./data:/server_data \
  -v ./backups:/server_backups \
  -v ./instances:/server_instances \
  -v ./.dockraft_state:/app/.dockraft_state \
  -e PUID=1000 \
  -e PGID=1000 \
  -e MULTI_USER=false \
  -e INSTANCES_DIR=/server_instances \
  -e ADMIN_USER=admin \
  -e ADMIN_PASSWORD=MiContraseñaSegura \
  -e SECRET_KEY=cambia_esta_clave_secreta \
  -e TZ=America/Guayaquil \
  --restart unless-stopped \
  marcusm99/dockraft:latest
```

---

### ⚙️ Variables de Entorno

| Variable                  |  Valor por Defecto  | Descripción                                                                                                                       |
| :------------------------ | :-----------------: | :-------------------------------------------------------------------------------------------------------------------------------- |
| `ADMIN_USER`              |       `admin`       | Usuario administrador principal.                                                                                                  |
| `ADMIN_PASSWORD`          |     _(efímera)_     | Contraseña del panel (si queda vacía se genera una aleatoria en logs).                                                            |
| `SECRET_KEY`              |     _(efímera)_     | Clave para firmar sesiones HMAC y cifrar secretos en SQLite; fíjala en `.env` para conservar sesiones, 2FA y SMTP/Telegram.       |
| `MULTI_USER`              |       `false`       | Activa cuentas `client`, planes, cuotas y facturación automatizada.                                                               |
| `TZ`                      | `America/Guayaquil` | Zona horaria para respaldos, tareas y fechas de cobro.                                                                            |
| `PANEL_PORT`              |       `8000`        | Puerto web expuesto en el host.                                                                                                   |
| `MC_JAVA_PORTS`           |    `25565-25569`    | Rango TCP expuesto en Docker Compose para múltiples servidores Java.                                                              |
| `MC_BEDROCK_PORTS`        |    `19132-19141`    | Rango UDP expuesto en Docker Compose para servidores Bedrock (pares IPv4 + IPv6).                                                 |
| `DOCKRAFT_MAX_RAM_GB`     |         `0`         | Presupuesto máximo de RAM (GB) dedicado a Dockraft (`0` = capacidad detectada del host). Evita sobre-asignar memoria.             |
| `DOCKRAFT_MAX_CPU_CORES`  |         `0`         | Presupuesto máximo de núcleos CPU dedicado a Dockraft (`0` = todos los núcleos del host).                                         |
| `DOCKRAFT_MAX_DISK_GB`    |         `0`         | Presupuesto máximo de disco (GB) dedicado a Dockraft (`0` = disco detectado del host). Evita sobre-asignar almacenamiento.        |
| `HTTPS_ENABLED`           |       `false`       | Activa cookies `Secure` bajo `https://`. Déjalo en `false` en local/LAN por HTTP (si lo activas sin HTTPS no podrás iniciar sesión); ponlo en `true` detrás de Nginx/Caddy/Traefik/Cloudflare. |
| `TRUST_PROXY_HEADERS`     |       `false`       | Déjalo en `false` si accedes directo. Ponlo en `true` detrás de proxy inverso para leer la IP real del usuario (historial de sesiones, correos de seguridad y rate limit). |
| `SESSION_TIMEOUT_MINUTES` |        `60`         | Minutos de inactividad antes de cerrar sesión (`0` desactiva expiración por inactividad).                                         |

> *Variables avanzadas opcionales (con valores por defecto seguros):* `PUID`/`PGID` (`1000`), `ALLOWED_ORIGINS`, `TRUSTED_PROXIES` (`127.0.0.1,::1`), `LOGIN_MAX_ATTEMPTS` (`5`) y `LOGIN_COOLDOWN_SECONDS` (`600`).

---

### 📂 Volúmenes Persistentes y Actualización (`v1.8.x – v2.1.0 → v2.2.0`)

- **`/server_data`**: Servidor principal (`default`).
- **`/server_backups`**: Respaldos `.zip` del servidor principal.
- **`/server_instances`**: Datos y respaldos de las instancias adicionales creadas desde el Hub.
- **`/app/.dockraft_state`**: Base de datos SQLite WAL (`dockraft.db`) y `.secret_key`.

> **Notas de actualización**: Al actualizar desde `v1.8.x`, `v2.0.0` o `v2.1.0` a `v2.2.0`, `dockraft.db` aplica las migraciones de esquema automáticamente sin perder datos (añadiendo soporte para tareas con espera previa, `instance_members` RBAC, `user_passkeys` / 2FA y `user_sessions`), conserva configuraciones y secretos existentes, e ignora variables antiguas de Playit en `.env`. En instalaciones completamente nuevas el Hub inicia limpio con 0 servidores. Antes de recrear tu contenedor, verifica que tu `docker-compose.yml` monte los 4 volúmenes (especialmente `./instances:/server_instances` y `./.dockraft_state:/app/.dockraft_state`) y tenga `INSTANCES_DIR=/server_instances`.

---

### 🧪 Pruebas Automatizadas

```bash
pytest tests/ -v
```

### 📄 Licencia y Autoría

Distribuido bajo la licencia **GNU General Public License v3.0 (GPLv3)**. Consulta [`LICENSE`](LICENSE).  
Desarrollado por **Marcus Mayorga** ([**@GMS-EC**](https://github.com/GMS-EC) • [**gmsec.cc**](https://gmsec.cc)).

---

## 🇬🇧 English Version

### 💡 Why Dockraft? (Ultra-Lightweight Multi-Instance Hub with SQLite)

Traditional Minecraft control panels like **Crafty Controller** or **Pterodactyl** often require heavy databases (MySQL/PostgreSQL), worker queues (Redis/Celery), and separate daemons that consume **350 MB to over 1 GB of idle RAM** before a single server starts.

**Dockraft uses a Multi-Instance Hub architecture (1 container → multiple servers):** run one or many isolated Java and Bedrock servers inside a single lightweight container with zero external services.

- **Embedded SQLite (WAL mode)**: Settings, users, server instances, plans, payments, scheduled tasks, logs, webhooks, and notification history live in `.dockraft_state/dockraft.db` with 1-click downloadable DB backups from the Hub.
- **Multi-Instance by default + Optional Multi-User (`MULTI_USER=true`)**: Manage all servers from the Hub under `admin`, or enable `client` accounts with RAM/CPU/disk/backup quotas, plans, billing lifecycle automation, and unique per-server URLs.
- **Unified Hub Monitor & Live Network Telemetry**: Track host & per-server CPU, RAM, active players, and live **RX/TX throughput (`KB/s`, `MB/s`, `Mbps`)** on one chart, and assign Playit.gg host addresses or custom domains per instance.
- **Minimal footprint**: Runs in a single async FastAPI/Uvicorn process using **~50–80 MB RAM** and **~0% CPU at idle**.

---

### 📊 Real RAM Consumption Benchmark

| Panel             |     Idle RAM Usage      |   Startup Time    | Multi-server Model                                                     |
| :---------------- | :---------------------: | :---------------: | :--------------------------------------------------------------------- |
| **Dockraft**      | **~50–80 MB** (~0% CPU) |   **~1 second**   | **Multiple isolated servers in 1 container (FastAPI + SQLite)**        |
| Crafty Controller |    ~350 MB to 700 MB    | ~20 to 30 seconds | Heavy multi-instance stack (Tornado, Flask, SQLite/Postgres)           |
| Pterodactyl Panel |    ~800 MB to 1.2 GB    | Multiple services | Distributed infrastructure (PHP, Nginx, DB, Redis, Wings)              |

---

### ✨ Key Features

- 🕹️ **1-Click Installer + Modrinth Modpacks & Velocity Proxy**: Official downloads, automatic EULA, automatic Java runtime selection (17, 21 & 25) for **PaperMC, Purpur, Mojang Vanilla, Fabric, Forge, NeoForge, Quilt, Bedrock Dedicated, Velocity Proxy** (with automatic `velocity.toml` setup, proxy G1GC flags, clean `shutdown`, **1-click Velocity ↔ Hub server link wizard**, and a **guided editor** for `velocity.toml`, `paper-global.yml`, and `spigot.yml`), `.mrpack` modpacks, and `.zip` server imports.
- 🏢 **Centralized Admin Hub**:
  - **Servers & Monitor**: Quick power/suspend actions, search, and unified CPU/RAM/player/network charts.
  - **Plans & Billing**: Reusable resource/price templates, due-date tracking, 1-click renewals, payment history (`billing_payments`), and automated lifecycle (3-day warning, due-today notice, next-day auto-suspend, 1-day pre-deletion warning, and auto-cleanup).
  - **Users (`MULTI_USER=true`) & Per-Server Sub-Users (RBAC)**: Client accounts with quotas, email password reset, `Reset MFA`, welcome-email resend, and **per-server collaborators** with 8 granular permissions (`console`, `power`, `players`, `files`, `backups`, `tasks`, `settings`, `installer`), *Moderator* / *Co-Admin* presets, and full billing isolation.
  - **SQLite DB Backup**: Consistent 1-click download of `dockraft.db` from the Hub.
- 🔔 **Role-Separated Notifications**:
  - **Per-server**: **Discord-only** 1-click webhooks with HTTPS & SSRF validation.
  - **Clients (SMTP HTML)**: Jinja2 HTML emails (welcome, renewal, billing reminders, suspension, final download warning, password reset) with **live in-panel preview**.
  - **Admin (Telegram)**: Severity-tagged operational alerts (`🔴`, `🟡`, `🟢`, `ℹ️`) for crashes, crash-loops, task/backup failures, server creation, manual suspend/resume, renewals, and expirations, plus a recent delivery log.
- 📟 **Live Console, Cron Tasks, Selective Backups & File Manager**:
  - WebSocket console, pre/post commands with **configurable pre-command delay (`0–3600s`)** in scheduled tasks and backup policies, built-in file editor, `.zip` extraction, and **on-the-fly folder `.zip` downloads** (accessible even when a server is suspended so clients can rescue worlds).
- 🔒 **Advanced Security, 2FA/Passkeys & Per-Instance Resource Guard**:
  - `PBKDF2-HMAC-SHA256` password hashing, revocable `v2` HMAC tokens, login rate-limiting, **at-rest encryption (`enc1$`)** for secrets in SQLite, **2FA (TOTP RFC 6238)** with offline SVG QR + 8 one-time recovery codes, passwordless **Passkeys (WebAuthn / FIDO2)**, **active session history with per-session sign-out**, self-service profile editing in **My Account**, SMTP security alert emails, and 6-digit email password reset (`MULTI_USER=true`).
  - **Panel Resource Budget (`DOCKRAFT_MAX_RAM_GB`, `DOCKRAFT_MAX_CPU_CORES`, `DOCKRAFT_MAX_DISK_GB`)**: App-scoped Monitor usage (excluding unrelated host processes) plus automatic over-allocation guards when creating or editing servers.
  - **Active runtime limits & Crash-Loop Guard**: real OS-level CPU affinity (`cpu_affinity` distributed per instance), Java off-heap cap (`-XX:MaxDirectMemorySize`), live RSS memory watchdog for Bedrock/Java, pre-start + live disk quota enforcement, and **configurable auto-restart with Crash-Loop protection** (automatic pause, persistent panel alert, and critical Telegram notification).

---

### 🧭 Quick Usage Guide (Hub & Multi-User)

#### Personal / Friends Mode (`MULTI_USER=false`, default)
1. Sign in as `admin` to open the **Servers Hub**.
2. Use the `default` instance or click **+ New Instance** to add more servers (each gets an available port from the exposed range and its own directory under `/server_instances/<id>`).
3. If using **Playit.gg** on the host or a custom domain, set each server's public address in the Hub for 1-click copying.

#### Hosting / Client Mode (`MULTI_USER=true`)
1. Set `MULTI_USER=true` in `.env` or `docker-compose.yml` and restart the container.
2. In **Hub → Notifications**, configure **SMTP** (use **Preview** and **Send test**), **Admin Telegram**, and **Billing Automation**.
3. In **Hub → Plans**, create your resource/pricing plans.
4. In **Hub → Users**, create client accounts with their email addresses.
5. In **Hub → + New Instance**, pick the client and plan: Dockraft provisions the server, emails credentials, and tracks renewals in **Billing**.

---

### ⚡ Performance & TPS (Ticks Per Second)

|       TPS       |     Status      | Experience                                   |
| :-------------: | :-------------: | :------------------------------------------- |
|    **20.0**     |   🟢 Optimal    | No delays.                                   |
| **18.0 – 19.9** |  🟡 Light Load  | Virtually imperceptible.                     |
| **15.0 – 17.9** | 🟠 Moderate Lag | Slight delays on chests, redstone, and mobs. |
|   **< 15.0**    |  🔴 Overloaded  | Rubberbanding and blocks reappearing.        |

---

### 🖥️ Native Desktop Editions (Windows & Linux AppImage — No Docker)

Download ready-to-run builds from [**Releases**](https://github.com/GMS-EC/dockraft/releases/latest) (`Dockraft-Windows-Setup-<version>.exe`, `Dockraft-Windows-Portable-<version>.exe`, `Dockraft-Linux-<version>-x86_64.AppImage`) with system-tray instance management, bilingual `ES`/`EN` UI, automatic Java (17/21/25) provisioning, and unified `~/Dockraft` storage.

---

### 🚀 Quick Start with Docker Compose

```yaml
services:
  dockraft:
    image: marcusm99/dockraft:latest
    container_name: dockraft
    restart: unless-stopped
    ports:
      - "8000:8000" # Web Panel
      - "25565-25569:25565-25569" # 5 Minecraft Java servers (TCP)
      - "19132-19141:19132-19141/udp" # 5 Minecraft Bedrock server pairs (UDP IPv4+IPv6)
    environment:
      - TZ=America/Guayaquil
      - MULTI_USER=false
      - INSTANCES_DIR=/server_instances
      - ADMIN_USER=admin
      - ADMIN_PASSWORD=MySecurePassword
      - SECRET_KEY=generate_a_secret_key_with_openssl # openssl rand -hex 32
      - HTTPS_ENABLED=false       # true only under https:// (setting true over plain http:// blocks login cookies)
      - TRUST_PROXY_HEADERS=false # true behind Nginx/Caddy/Cloudflare to read real client IPs
      - SESSION_TIMEOUT_MINUTES=60
      - DOCKRAFT_MAX_RAM_GB=0       # Optional: max RAM dedicated to Dockraft (0 = host)
      - DOCKRAFT_MAX_CPU_CORES=0    # Optional: max CPU cores dedicated to Dockraft (0 = host)
      - DOCKRAFT_MAX_DISK_GB=0      # Optional: max Disk dedicated to Dockraft (0 = host)
    volumes:
      - ./data:/server_data
      - ./backups:/server_backups
      - ./instances:/server_instances
      - ./.dockraft_state:/app/.dockraft_state
```

```bash
docker compose up -d
```

---

### 🐳 Run Directly with Docker

```bash
docker run -d \
  --name dockraft \
  -p 8000:8000 \
  -p 25565-25569:25565-25569 \
  -p 19132-19141:19132-19141/udp \
  -v ./data:/server_data \
  -v ./backups:/server_backups \
  -v ./instances:/server_instances \
  -v ./.dockraft_state:/app/.dockraft_state \
  -e PUID=1000 \
  -e PGID=1000 \
  -e MULTI_USER=false \
  -e INSTANCES_DIR=/server_instances \
  -e ADMIN_USER=admin \
  -e ADMIN_PASSWORD=MySecurePassword \
  -e SECRET_KEY=change_this_secret_key \
  -e TZ=America/Guayaquil \
  --restart unless-stopped \
  marcusm99/dockraft:latest
```

---

### ⚙️ Environment Variables

| Variable                  |    Default Value    | Description                                                                                                                   |
| :------------------------ | :-----------------: | :---------------------------------------------------------------------------------------------------------------------------- |
| `ADMIN_USER`              |       `admin`       | Primary administrator username.                                                                                               |
| `ADMIN_PASSWORD`          |    _(ephemeral)_    | Web panel password (a random password is printed to startup logs if left empty).                                              |
| `SECRET_KEY`              |    _(ephemeral)_    | Key for HMAC session signing and encrypting secrets in SQLite; set it in `.env` to keep sessions, 2FA, and SMTP/Telegram.     |
| `MULTI_USER`              |       `false`       | Enables `client` accounts, plans, resource quotas, and automated billing.                                                     |
| `TZ`                      | `America/Guayaquil` | Server timezone for backups, tasks, and billing dates.                                                                        |
| `PANEL_PORT`              |       `8000`        | Exposed web panel port on the host.                                                                                           |
| `MC_JAVA_PORTS`           |    `25565-25569`    | Exposed TCP port range in Docker Compose for multiple Java servers.                                                           |
| `MC_BEDROCK_PORTS`        |    `19132-19141`    | Exposed UDP port range in Docker Compose for Bedrock servers (IPv4 + IPv6 pairs).                                             |
| `DOCKRAFT_MAX_RAM_GB`     |         `0`         | Optional max RAM (GB) budget dedicated to Dockraft (`0` = auto-detect host). Prevents memory over-allocation.                 |
| `DOCKRAFT_MAX_CPU_CORES`  |         `0`         | Optional max CPU cores budget dedicated to Dockraft (`0` = all host cores).                                                   |
| `DOCKRAFT_MAX_DISK_GB`    |         `0`         | Optional max Disk (GB) budget dedicated to Dockraft (`0` = auto-detect host disk). Prevents storage over-allocation.          |
| `HTTPS_ENABLED`           |       `false`       | Sets `Secure` cookie flag under `https://`. Keep `false` on local/LAN HTTP (enabling without HTTPS blocks login); set `true` behind Nginx/Caddy/Traefik/Cloudflare. |
| `TRUST_PROXY_HEADERS`     |       `false`       | Keep `false` for direct access. Set `true` behind a reverse proxy to record real client IPs (session history, security emails, and per-IP rate limiting). |
| `SESSION_TIMEOUT_MINUTES` |        `60`         | Idle session timeout in minutes (`0` disables idle expiration).                                                               |

> *Optional advanced overrides (safe defaults built in):* `PUID`/`PGID` (`1000`), `ALLOWED_ORIGINS`, `TRUSTED_PROXIES` (`127.0.0.1,::1`), `LOGIN_MAX_ATTEMPTS` (`5`), and `LOGIN_COOLDOWN_SECONDS` (`600`).

---

### 📂 Storage Volumes & Upgrading (`v1.8.x – v2.1.0 → v2.2.0`)

- **`/server_data`**: Primary (`default`) Minecraft server.
- **`/server_backups`**: Isolated `.zip` backups for the primary server.
- **`/server_instances`**: Data and backups for additional server instances created from the Hub.
- **`/app/.dockraft_state`**: Internal panel state (SQLite WAL `dockraft.db` and `.secret_key`).

> **Upgrade Notes**: Upgrading from `v1.8.x`, `v2.0.0`, or `v2.1.0` to `v2.2.0` automatically migrates `dockraft.db` in place without losing users, servers, or existing credentials (adding pre-command delay fields, `instance_members` RBAC, `user_passkeys` / 2FA, and `user_sessions`), and safely ignores legacy Playit env vars. Fresh installations start cleanly with 0 auto-created servers. Before recreating your container, ensure all 4 volumes are mounted (including `./instances:/server_instances` and `./.dockraft_state:/app/.dockraft_state`) and `INSTANCES_DIR=/server_instances` is set inside the container.

---

### 🧪 Automated Testing

```bash
pytest tests/ -v
```

### 📄 License & Authorship

Distributed under the **GNU General Public License v3.0 (GPLv3)**. See [`LICENSE`](LICENSE).  
Developed by **Marcus Mayorga** ([**@GMS-EC**](https://github.com/GMS-EC) • [**gmsec.cc**](https://gmsec.cc)).
