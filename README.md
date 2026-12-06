<table>
  <tr>
    <td width="140" align="center" valign="middle">
      <img src="web/static/img/dockraft_logo.svg" alt="Dockraft Logo" width="120" />
    </td>
    <td valign="middle">
      <h2>🎮 Dockraft — Dedicated Minecraft Server (Docker, Windows & Linux)</h2>
      <p><strong>Panel web ultra-ligero y automatizado para administrar servidores dedicados de Minecraft (Java & Bedrock) en Docker, Windows y Linux AppImage.</strong></p>
      <p>
        <a href="https://hub.docker.com/r/marcusm99/dockraft"><img src="https://img.shields.io/badge/docker%20hub-marcusm99%2Fdockraft-0db7ed?style=flat-square&logo=docker" alt="Docker Hub" /></a>
        <a href="https://github.com/GMS-EC/dockraft/releases/latest"><img src="https://img.shields.io/badge/releases-Windows%20%7C%20AppImage-3ca374?style=flat-square&logo=github" alt="GitHub Releases" /></a>
        <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL%20v3-007ec6?style=flat-square" alt="License" /></a>
        <a href="https://fastapi.tiangolo.com"><img src="https://img.shields.io/badge/framework-fastapi-009688?style=flat-square&logo=fastapi" alt="FastAPI" /></a>
        <a href="https://gmsec.cc"><img src="https://img.shields.io/badge/author-gmsec.cc-8a2be2?style=flat-square" alt="gmsec.cc" /></a>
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

### 💡 ¿Por qué Dockraft? (Panel Todo-en-Uno Ultra-Ligero con SQLite)

Los paneles tradicionales para Minecraft como **Crafty Controller** o **Pterodactyl** suelen requerir bases de datos pesadas (MySQL/PostgreSQL), colas de procesos (Redis/Celery), demonios en segundo plano y múltiples servicios que consumen entre **350 MB y más de 1 GB de memoria RAM en reposo**, incluso antes de encender el juego.

**Dockraft mantiene una filosofía ultra-ligera: 1 o múltiples servidores en un solo contenedor sin servicios externos pesados.**

- **SQLite embebido (modo WAL)**: Toda la configuración, usuarios, instancias, tareas, registros y webhooks se guardan en un único archivo local (`.dockraft_state/dockraft.db`) con migración automática desde v1.x.
- **Multi-Instancia por defecto + Multi-Usuario opcional (`MULTI_USER=true`)**: Gestiona varios servidores desde el Hub principal bajo tu cuenta `admin` o habilita cuentas de clientes con cuotas de RAM, CPU, disco, backups e IP personalizada.
- **Playit.gg automático opcional (`PLAYIT_ENABLED` / `PLAYIT_SECRET_KEY`)**: Agente integrado con *Claim URL* en 1 clic, detección de túneles y telemetría de red RX/TX + latencia en vivo.
- **Aprovechamiento máximo del hardware**: El panel corre en un único proceso asíncrono en Python con FastAPI/Uvicorn consumiendo **~50–80 MB de RAM** y **~0 % de CPU en reposo**.

---

### 📊 Comparativa de Consumo Real de Memoria RAM

| Panel de Control  | Consumo en Reposo (Idle) | Tiempo de Arranque  | Enfoque de Servidores                                           |
| :---------------- | :----------------------: | :-----------------: | :-------------------------------------------------------------- |
| **Dockraft**      | **~50–80 MB** (~0 % CPU) |   **~1 segundo**    | **1 o múltiples servidores en 1 contenedor (FastAPI + SQLite)** |
| Crafty Controller |     ~350 MB a 700 MB     |  ~20 a 30 segundos  | Multi-servidor pesado (Tornado, Flask, SQLite/Postgres)    |
| Pterodactyl Panel |     ~800 MB a 1.2 GB     | Múltiples servicios | Infraestructura distribuida (PHP, Nginx, DB, Redis, Wings) |

---

### ✨ Características Principales

- 🕹️ **Instalador en 1 Clic**: Elige el tipo de servidor y la versión; Dockraft descarga los binarios oficiales, acepta el EULA automáticamente y configura los puertos y archivos iniciales:
  - **PaperMC**: Rápido y optimizado. El más recomendado para jugar con amigos y usar plugins.
  - **Purpur**: Variante de Paper con máxima personalización y gran rendimiento.
  - **Mojang Vanilla**: El Minecraft clásico original, sin añadidos ni plugins.
  - **Fabric**: Ligero y rápido para jugar con mods modernos.
  - **Minecraft Forge**: El sistema tradicional y con mayor catálogo de mods.
  - **Bedrock Dedicated**: Para jugar desde celulares, consolas (Xbox, PlayStation, Switch) y Windows.
  - **Importar Servidor (.zip)**: Migra cualquier servidor previo subiendo un archivo comprimido.
- 📟 **Consola en Vivo**: Transmisión de registros en tiempo real, envío de comandos con respuesta instantánea, historial con flechas del teclado y botones de comandos frecuentes.
- 💾 **Respaldos Selectivos**: Elige si respaldar todo el servidor o únicamente carpetas clave (como los mundos o los plugins) para ahorrar espacio en disco.
- ⏰ **Tareas Programadas**: Automatiza reinicios periódicos, encendido/apagado o copias de seguridad usando intervalos de tiempo o expresiones Cron.
- 🔔 **Notificaciones Webhooks**: Recibe avisos automáticos en tu canal de **Discord**, grupo de **Telegram** o **Correo Electrónico** cuando el servidor inicie, se detenga o concluya una tarea.
- 📁 **Gestor de Archivos Integrado**: Modifica archivos de texto (`server.properties`, `bukkit.yml`), sube archivos o descomprime paquetes `.zip` directamente desde el navegador.
- 🔒 **Seguridad y Control de Acceso**:
  - Autenticación por contraseña de administrador y sesiones seguras firmadas con HMAC.
  - **Protección contra ataques de fuerza bruta**: Bloqueo temporal automático de 10 minutos tras 5 intentos fallidos de inicio de sesión.

---

### ⚡ Rendimiento y TPS (Ticks Per Second)

El servidor corre en ciclos de **20 TPS** (ticks por segundo). Cada tick procesa IA de mobs, redstone, cultivos e interacciones de jugadores. Si los TPS caen, el juego se siente con lag.

|       TPS       |     Estado      | Experiencia                              |
| :-------------: | :-------------: | :--------------------------------------- |
|    **20.0**     |    🟢 Óptimo    | Sin retrasos.                            |
| **18.0 – 19.9** | 🟡 Carga Ligera | Prácticamente imperceptible.             |
| **15.0 – 17.9** | 🟠 Lag Moderado | Retraso leve en cofres, redstone y mobs. |
|   **< 15.0**    |  🔴 Sobrecarga  | Rubberbanding y bloques que reaparecen.  |

---

### 🖥️ Versiones de Escritorio (Windows y Linux AppImage — Sin Docker)

Además de la versión clásica en contenedor Docker, **Dockraft** cuenta con versiones nativas de escritorio para **Windows (`.exe`)** y **Linux (`.AppImage`)** con soporte bilingüe (**Español `ES` / Inglés `EN`**). En escritorio, la interfaz nativa en segundo plano actúa como el gestor de contenedores (creación, encendido, detención, mapeo de puertos y eliminación de instancias), mientras toda la administración de Minecraft se realiza desde el mismo panel web.

#### 📥 Descarga Directa (GitHub Releases)

En la sección de [**Releases**](https://github.com/GMS-EC/dockraft/releases/latest) encontrarás junto al código fuente (`Source code`):

- **`Dockraft-Windows-Setup-<version>.exe`**: Instalador para Windows (64 bits, inicio ultra-rápido y accesos directos).
- **`Dockraft-Windows-Portable-<version>.exe`**: Ejecutable portable de un solo archivo para Windows (64 bits, sin instalación).
- **`Dockraft-Linux-<version>-x86_64.AppImage`**: Ejecutable autocontenido para cualquier distribución Linux (`chmod +x Dockraft-Linux-*.AppImage && ./Dockraft-Linux-*.AppImage`).

#### 🧰 Qué incluye la edición de Escritorio

- **Icono en la Bandeja del Sistema (`Dockraft`)** con 5 opciones rápidas:
  1. **Instancias**: Abre el Gestor de Instancias con estado en vivo (`● En línea` / `○ Detenida`), botones para **Iniciar y Abrir** (con inicio de sesión e idioma sincronizados automáticamente en el navegador), **Detener** (guardando el mundo limpiamente), **Puertos** (editor en vivo con validación de conflictos), **Archivos** y **Borrar**.
  2. **Nueva instancia**: Asistente para crear servidores adicionales eligiendo nombre, carpeta principal y puertos libres sugeridos automáticamente.
  3. **Editar configuraciones**: Se abre automáticamente en el **primer inicio** para configurar todo desde cero: selector de idioma (`🌐 ES` / `🌐 EN`), carpeta principal, usuario y contraseña global, tiempo de sesión, acceso en red local (`0.0.0.0`), creación en 1 clic de **Acceso directo en Escritorio / Menú Inicio** y apertura asistida de **puertos en el Firewall**.
  4. **Acerca de**: Ventana con los créditos del proyecto, información de la licencia libre **GPLv3** y buscador integrado de actualizaciones contra GitHub Releases y `CHANGELOG.md`.
  5. **Salir**: Cierra el panel ofreciendo guardar y apagar limpiamente todos los servidores de Minecraft activos.
- **Descarga Automática de Java (17, 21 y 25)**: Si tu PC no tiene Java instalado, Dockraft descarga y configura automáticamente el runtime oficial de Eclipse Temurin requerido por la versión de Minecraft que elijas.
- **Todo en una Sola Ubicación (Configuración, Instancias y Backups Protegidos)**:
  ```text
  Carpeta-principal/
  ├── launcher_config.json
  ├── instancias/
  │   └── <nombre-instancia>/
  │       ├── .env
  │       └── data/
  └── backups/
      └── backup-<nombre-instancia>/
  ```
  Toda la configuración global (`launcher_config.json`), las instancias y los respaldos viven dentro de la carpeta principal que designes en la configuración inicial (por defecto `~/Dockraft`). Los respaldos se almacenan fuera de `instancias/` para conservar tus `.zip` si borras una instancia, y si deseas restablecer la aplicación por completo basta con borrar la carpeta principal.

#### 🛠️ Compilar desde el Código Fuente (Windows y Linux)

- **En Windows (PowerShell)**:
  ```powershell
  pip install -r requirements.txt -r packaging/windows/requirements-windows.txt
  powershell -ExecutionPolicy Bypass -File .\packaging\windows\build_windows.ps1
  ```
  _(Genera `dist\Dockraft-Windows-Portable-<version>.exe` y `dist\Dockraft-Windows-Setup-<version>.exe`)._
- **En Linux (Bash)**:
  ```bash
  pip install -r requirements.txt -r packaging/linux/requirements-linux.txt
  chmod +x packaging/linux/build_appimage.sh packaging/linux/AppRun
  ./packaging/linux/build_appimage.sh
  ```
  _(Genera `dist/Dockraft-Linux-<version>-x86_64.AppImage`)._

---

### 🚀 Despliegue con Docker Compose (Recomendado para Servidores/VPS)

#### Opción 1: Copiar y Pegar (Más rápido, sin clonar repositorio)

Crea una carpeta en tu servidor y un archivo `docker-compose.yml` con el siguiente contenido:

```yaml
services:
  dockraft:
    image: marcusm99/dockraft:latest
    restart: unless-stopped
    ports:
      - "8000:8000" # Panel Web
      - "25565:25565" # Minecraft Java (TCP)
      - "19132:19132/udp" # Minecraft Bedrock (UDP)
    environment:
      - PUID=1000 # UID del usuario en el host para permisos de carpetas/volúmenes
      - PGID=1000 # GID del grupo en el host para permisos de carpetas/volúmenes
      - INSTANCE_NAME= # Identificador visible en Login y barra lateral (vacío = nombre del servidor)
      - TZ=America/Guayaquil # Zona horaria para respaldos y tareas programadas
      - ADMIN_USER=admin # Usuario del panel web
      - ADMIN_PASSWORD=MiContraseñaSegura # Contraseña obligatoria (si está vacía, genera una aleatoria en logs)
      - SECRET_KEY=genera_una_clave_secreta_con_openssl # Clave HMAC para firmar sesiones (genera con: openssl rand -hex 32)
      - ALLOWED_ORIGINS= # Orígenes CORS permitidos separados por coma (vacío = sin restricción LAN)
      - HTTPS_ENABLED=false # true si usas proxy HTTPS (Nginx/Caddy) para activar cookie Secure
      - TRUST_PROXY_HEADERS=false # true solo detrás de un proxy inverso de confianza
      - TRUSTED_PROXIES=127.0.0.1,::1 # IPs o subredes CIDR del proxy inverso de confianza
      - LOGIN_MAX_ATTEMPTS=5 # Intentos fallidos antes de bloquear la IP
      - LOGIN_COOLDOWN_SECONDS=600 # Segundos de bloqueo tras superar el límite (600 = 10 min)
      - SESSION_TIMEOUT_MINUTES=60 # Minutos de inactividad antes de cerrar sesión
    volumes:
      - ./data:/server_data
      - ./backups:/server_backups
```

Luego inicia el contenedor:

```bash
docker compose up -d
```

#### Opción 2: Clonando el repositorio oficial

1. Clona el repositorio:

   ```bash
   git clone https://github.com/GMS-EC/dockraft.git
   cd dockraft
   ```

2. Configura tus credenciales en un archivo `.env` (recomendado definir `ADMIN_PASSWORD` y `SECRET_KEY`):

   ```bash
   cp .env.example .env
   ```

3. Inicia el servidor:
   ```bash
   docker compose up -d
   ```

El panel estará disponible de inmediato en **`http://localhost:8000`** (o en la IP pública de tu servidor).

#### Opción 3: Múltiples servidores (1 contenedor = 1 servidor)

Como `docker-compose.yml` no fija un `container_name` único, ajusta automáticamente los permisos de carpetas usando `PUID`/`PGID` al iniciar (sin ejecutar la app ni Minecraft como `root`) y parametriza puertos, identificador visible (`INSTANCE_NAME`) y rutas mediante `.env`, puedes levantar tantos contenedores independientes como necesites:

- **Desde carpetas separadas:** copia `docker-compose.yml` y `.env` en otra carpeta (`instancia-1/`, `instancia-2/`, etc.) y cambia `INSTANCE_NAME`, `PANEL_PORT`, `MC_JAVA_PORT` y `MC_BEDROCK_PORT` en el nuevo `.env` antes de ejecutar `docker compose up -d`.
- **Desde la misma carpeta con proyectos aislados (`-p` y `--env-file`):**
  ```bash
  cp .env.example .env.cobblemon
  # Edita .env.cobblemon con identificador, puertos y carpetas propias, por ejemplo:
  # INSTANCE_NAME=Cobblemon, PUID=1000, PGID=1000
  # PANEL_PORT=8001, MC_JAVA_PORT=25566, MC_BEDROCK_PORT=19133
  # DATA_DIR=./instancias/cobblemon/data, BACKUPS_DIR=./instancias/cobblemon/backups
  docker compose -p dockraft-cobblemon --env-file .env.cobblemon up -d
  ```

---

### 🐳 Despliegue con Docker Run Directo

```bash
docker run -d \
  --name dockraft \
  -p 8000:8000 \
  -p 25565:25565 \
  -p 19132:19132/udp \
  -v ./data:/server_data \
  -v ./backups:/server_backups \
  -e ADMIN_USER=admin \
  -e ADMIN_PASSWORD=MiContraseñaSegura \
  -e TZ=America/Guayaquil \
  --restart unless-stopped \
  marcusm99/dockraft:latest
```

---

### ⚙️ Variables de Entorno

| Variable                 |  Valor por Defecto  | Descripción                                                                                                                                                                                                                |
| :----------------------- | :-----------------: | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `PORT`                   |       `8000`        | Puerto web de acceso al panel.                                                                                                                                                                                             |
| `PUID` / `PGID`          |       `1000`        | UID/GID del propietario en el host para `/server_data` y `/server_backups`; el entrypoint ajusta permisos al iniciar y ejecuta la app sin `root`.                                                                           |
| `INSTANCE_NAME`          |     _(automático)_  | Identificador visible en Login, barra lateral y título de pestaña. Si queda vacío, usa el `server_name` configurado (o `"Mi Servidor Dockraft"` por defecto).                                                              |
| `ADMIN_USER`             |       `admin`       | Nombre de usuario de inicio de sesión.                                                                                                                                                                                     |
| `ADMIN_PASSWORD`         |     _(efímera)_     | Contraseña del panel (obligatoria). Si se deja vacía, se genera una aleatoria efímera al arrancar y se imprime en los logs.                                                                                                |
| `SECRET_KEY`             |     _(efímera)_     | Clave para firmar sesiones criptográficas HMAC. Si no se define, se guarda en `DOCKRAFT_STATE_DIR` (`/app/.dockraft_state`, fuera de `/server_data`); defínela en `.env` para conservar sesiones al recrear el contenedor. |
| `TZ`                     | `America/Guayaquil` | Zona horaria del servidor para tareas programadas y respaldos.                                                                                                                                                             |
| `LOGIN_MAX_ATTEMPTS`     |         `5`         | Intentos fallidos permitidos antes de aplicar rate limiting.                                                                                                                                                               |
| `LOGIN_COOLDOWN_SECONDS` |        `600`        | Segundos de enfriamiento y bloqueo tras superar el límite de intentos (10 min).                                                                                                                                            |
| `TRUST_PROXY_HEADERS`    |       `false`       | Actívalo (`true`) únicamente cuando Dockraft esté detrás de un proxy inverso de confianza (Nginx, Caddy, Traefik) para leer `X-Forwarded-For` / `X-Forwarded-Proto`.                                                       |
| `TRUSTED_PROXIES`        |   `127.0.0.1,::1`   | Lista separada por comas de IPs o rangos CIDR del proxy inverso de confianza (por ejemplo, la subred bridge de Docker).                                                                                                    |
| `MULTI_USER`             |       `false`       | Habilita cuentas de usuarios clientes (`client`) con cuotas de RAM/CPU/Disco/Backups, bloqueo de puertos e IP personalizada por servidor.                                                                                  |
| `INSTANCES_DIR`          | `/server_instances` | Directorio base donde se almacenan los datos y respaldos de las instancias adicionales creadas desde el Hub.                                                                                                               |
| `PLAYIT_ENABLED`         |       `false`       | Inicia automáticamente el agente integrado de Playit.gg al arrancar Dockraft.                                                                                                                                              |
| `PLAYIT_SECRET_KEY`      |      _(vacía)_      | Clave secreta del agente Playit.gg (si se define, activa `PLAYIT_ENABLED` automáticamente).                                                                                                                                |

---

### 📂 Volúmenes Persistentes

- **`/server_data`**: Aloja el servidor principal (`default`: mundos, plugins, mods, configuraciones y logs).
- **`/server_backups`**: Carpeta aislada donde se guardan las copias de seguridad `.zip` del servidor principal.
- **`/server_instances`**: Aloja los datos y respaldos de las instancias adicionales creadas desde el Hub de servidores.
- **`/app/.dockraft_state`**: Estado interno del panel (incluye `dockraft.db` en SQLite WAL, `.secret_key` y `playit.toml`).

> **Permisos en Linux (`PUID`/`PGID`)**: El contenedor nunca ejecuta Dockraft ni Minecraft como `root`. Desde `v1.8.0`, el script de entrada alinea automáticamente la propiedad de `./data` y `./backups` con `PUID`/`PGID` (por defecto `1000:1000`) al arrancar y baja privilegios inmediatamente mediante `setpriv` antes de iniciar el servicio.

---

### 🧪 Pruebas Automatizadas

```bash
pytest tests/ -v
```

---

### 📄 Licencia y Autoría

Distribuido bajo la licencia **GNU General Public License v3.0 (GPLv3)**. Consulta el archivo [`LICENSE`](LICENSE) para más detalles.

Desarrollado por **Marcus Mayorga** ([**@GMS-EC**](https://github.com/GMS-EC) • [**gmsec.cc**](https://gmsec.cc)).

---

## 🇬🇧 English Version

### 💡 Why Dockraft? (Ultra-Lightweight All-in-One Panel with SQLite)

Traditional Minecraft control panels like **Crafty Controller** or **Pterodactyl** often bundle heavy relational databases (MySQL/PostgreSQL), background worker queues (Redis/Celery), and multiple background daemons that consume between **350 MB and over 1 GB of idle RAM** before any game is even started.

**Dockraft keeps an ultra-lightweight philosophy: 1 or multiple servers in a single container with zero heavy external services.**

- **Embedded SQLite (WAL mode)**: Configuration, users, server instances, scheduled tasks, logs, and webhooks live in a single local file (`.dockraft_state/dockraft.db`) with automatic migration from v1.x.
- **Multi-Instance by default + Optional Multi-User (`MULTI_USER=true`)**: Manage multiple servers from the Hub directory under your `admin` account, or enable client accounts with RAM/CPU/disk/backup quotas and custom addresses.
- **Built-in Playit.gg (`PLAYIT_ENABLED` / `PLAYIT_SECRET_KEY`)**: Optional integrated agent with 1-click claim URL, tunnel auto-sync, and live RX/TX network & tunnel latency telemetry.
- **Maximum hardware efficiency**: Runs as a single async FastAPI/Uvicorn process consuming **~50–80 MB of RAM** and **~0% CPU at idle**.

---

### 📊 Real RAM Consumption Benchmark

| Panel             |     Idle RAM Usage      |   Startup Time    | Multi-server Model                                           |
| :---------------- | :---------------------: | :---------------: | :----------------------------------------------------------- |
| **Dockraft**      | **~50–80 MB** (~0% CPU) |   **~1 second**   | **1 or multiple servers in 1 container (FastAPI + SQLite)**  |
| Crafty Controller |    ~350 MB to 700 MB    | ~20 to 30 seconds | Heavy multi-instance stack (Tornado, Flask, SQLite/Postgres) |
| Pterodactyl Panel |    ~800 MB to 1.2 GB    | Multiple services | Distributed infrastructure (PHP, Nginx, DB, Redis, Wings)    |

---

### ✨ Key Features

- 🕹️ **1-Click Server Installer**: Select your desired engine and Minecraft version; Dockraft downloads official builds, automatically accepts the Mojang EULA, and generates initial configuration files:
  - **PaperMC**: Fast and optimized. The top choice for playing with friends and plugins.
  - **Purpur**: Enhanced Paper fork with high performance and deep gameplay customization.
  - **Mojang Vanilla**: Pure, unmodified official Minecraft server.
  - **Fabric**: Lightweight and fast for modern modpacks.
  - **Minecraft Forge**: The classic, battle-tested modding ecosystem.
  - **Bedrock Dedicated**: For mobile devices, consoles (Xbox, PlayStation, Switch), and Windows.
  - **Import Server (.zip)**: Easily migrate any existing server by uploading a `.zip` archive.
- 📟 **Live Web Console**: Real-time log streaming, instant command input, keyboard arrow command history, and quick-action buttons.
- 💾 **Selective Backups**: Choose whether to back up the entire server or just crucial directories (such as worlds or plugins) to save storage space.
- ⏰ **Automated Scheduled Tasks**: Schedule automated restarts, power on/off times, or recurring backups using custom intervals or Cron expressions.
- 🔔 **Webhook Alerts**: Receive automatic notifications in your **Discord** channel, **Telegram** group, or **Email** when the server starts, stops, or finishes a scheduled task.
- 📁 **Built-in Web File Manager**: Browse server directories, edit configuration files (`server.properties`, `bukkit.yml`) right in your browser, upload files, or extract `.zip` archives safely.
- 🔒 **Security & Access Control**:
  - Password authentication with tamper-proof HMAC session cookies.
  - **Brute-force protection**: Automatic 10-minute cooldown lockout after 5 consecutive failed login attempts.

---

### ⚡ Performance & TPS (Ticks Per Second)

The server runs at **20 TPS** (ticks per second). Each tick processes mob AI, redstone, crop growth, and player interactions. Dropping below 20 TPS causes in-game lag.

|       TPS       |     Status      | Experience                                   |
| :-------------: | :-------------: | :------------------------------------------- |
|    **20.0**     |   🟢 Optimal    | No delays.                                   |
| **18.0 – 19.9** |  🟡 Light Load  | Virtually imperceptible.                     |
| **15.0 – 17.9** | 🟠 Moderate Lag | Slight delays on chests, redstone, and mobs. |
|   **< 15.0**    |  🔴 Overloaded  | Rubberbanding and blocks reappearing.        |

---

### 🖥️ Native Desktop Editions (Windows & Linux AppImage — No Docker Required)

Alongside the classic Docker container, **Dockraft** provides native desktop builds for **Windows (`.exe`)** and **Linux (`.AppImage`)** with full bilingual support (**Spanish `ES` / English `EN`**). On desktop, the lightweight system-tray app and Tkinter windows act as your local container manager (creating, starting, stopping, port-mapping, and deleting instances), while all Minecraft administration happens inside the same web panel.

#### 📥 Direct Downloads (GitHub Releases)

Available on the [**Releases**](https://github.com/GMS-EC/dockraft/releases/latest) page alongside the source code archives:

- **`Dockraft-Windows-Setup-<version>.exe`**: Windows x64 installer (instant startup & shortcuts).
- **`Dockraft-Windows-Portable-<version>.exe`**: Portable single-file executable for Windows x64 (no installation required).
- **`Dockraft-Linux-<version>-x86_64.AppImage`**: Self-contained Linux x86_64 AppImage (`chmod +x Dockraft-Linux-*.AppImage && ./Dockraft-Linux-*.AppImage`).

#### 🧰 Desktop Features

- **System Tray Icon (`Dockraft`)** with 5 actions (dynamically localized in `ES` / `EN`):
  1. **Instances (`Instancias`)**: View all instances with live status (`● Online` / `○ Stopped`), 1-click **Open Web** with automatic login & language auto-fill, **Stop** (gracefully saves the Minecraft world and stops the instance), **Ports** (live-validated port editor), **Files**, and **Delete** (with confirmation).
  2. **New instance (`Nueva instancia`)**: Wizard to create additional server instances with automatic free-port suggestions.
  3. **Edit settings (`Editar configuraciones`)**: Automatically opens on **first launch** so you can configure everything upfront: language switcher (`🌐 ES` / `🌐 EN`), main folder, global credentials, session timeout, LAN toggle (`0.0.0.0`), 1-click **Desktop / Start Menu shortcut creator**, and **Firewall port helper**.
  4. **About (`Acerca de`)**: Project credits, **GPLv3** license details, and integrated update checker against GitHub Releases and `CHANGELOG.md`.
  5. **Quit (`Salir`)**: Gracefully saves and stops active Minecraft servers before exiting.
- **Automatic Java Provisioning (Java 17, 21 & 25)**: Automatically downloads the required Eclipse Temurin JRE on demand if Java is not installed on the host.
- **Unified Single-Folder Hierarchy (Config, Instances & Protected Backups)**:
  ```text
  Main-Folder/
  ├── launcher_config.json
  ├── instancias/
  │   └── <instance-name>/
  │       ├── .env
  │       └── data/
  └── backups/
      └── backup-<instance-name>/
  ```
  Global settings (`launcher_config.json`), server instances, and backups all live inside the single main folder you choose during initial configuration (`~/Dockraft` by default). Backups live outside `instancias/` so deleting an instance never deletes its backups, and deleting the main folder cleanly resets the entire app.

#### 🛠️ Building from Source (Windows & Linux)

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

### 🚀 Quick Start with Docker Compose (Recommended for VPS/Servers)

#### Option 1: Copy & Paste (Fastest, no git clone needed)

Create a new directory and save the following as `docker-compose.yml`:

```yaml
services:
  dockraft:
    image: marcusm99/dockraft:latest
    restart: unless-stopped
    ports:
      - "8000:8000" # Web Panel
      - "25565:25565" # Minecraft Java (TCP)
      - "19132:19132/udp" # Minecraft Bedrock (UDP)
    environment:
      - PUID=1000 # Host user UID for folder/volume permissions
      - PGID=1000 # Host group GID for folder/volume permissions
      - INSTANCE_NAME= # Visible label in Login & left sidebar (empty = server name fallback)
      - TZ=America/Guayaquil # Timezone for backups and scheduled tasks
      - ADMIN_USER=admin # Web panel administrator username
      - ADMIN_PASSWORD=MySecurePassword # Mandatory password (if empty, a random one is printed in startup logs)
      - SECRET_KEY=generate_a_secret_key_with_openssl # HMAC key for session signing (generate with: openssl rand -hex 32)
      - ALLOWED_ORIGINS= # Comma-separated allowed CORS origins (empty = unrestricted for LAN)
      - HTTPS_ENABLED=false # Set to true behind an HTTPS reverse proxy (Nginx/Caddy) for Secure cookies
      - TRUST_PROXY_HEADERS=false # Set to true only behind a trusted reverse proxy
      - TRUSTED_PROXIES=127.0.0.1,::1 # Trusted reverse proxy IPs or CIDR subnets
      - LOGIN_MAX_ATTEMPTS=5 # Failed login attempts allowed before IP cooldown
      - LOGIN_COOLDOWN_SECONDS=600 # Lockout duration in seconds after max attempts (600 = 10 min)
      - SESSION_TIMEOUT_MINUTES=60 # Minutes of inactivity before session expires
    volumes:
      - ./data:/server_data
      - ./backups:/server_backups
```

Then launch the container:

```bash
docker compose up -d
```

#### Option 2: Clone the Repository

1. Clone the repository:

   ```bash
   git clone https://github.com/GMS-EC/dockraft.git
   cd dockraft
   ```

2. Configure your environment variables (recommended to set `ADMIN_PASSWORD` and `SECRET_KEY`):

   ```bash
   cp .env.example .env
   ```

3. Launch Dockraft:
   ```bash
   docker compose up -d
   ```

Open your browser at **`http://localhost:8000`** (or your server's public IP).

#### Option 3: Multiple Servers (1 Container = 1 Server)

Because `docker-compose.yml` leaves container naming to Compose, aligns host bind-mount ownership automatically on startup via `PUID`/`PGID` (while always dropping privileges via `setpriv` before running Dockraft/Minecraft), and parameterizes ports, visible `INSTANCE_NAME`, and volume paths via `.env`, you can run multiple isolated containers smoothly:

- **Separate directories:** copy `docker-compose.yml` and `.env` into a new folder (`instance-1/`, `instance-2/`, etc.), change `INSTANCE_NAME`, `PANEL_PORT`, `MC_JAVA_PORT`, and `MC_BEDROCK_PORT` in `.env`, and run `docker compose up -d`.
- **Same repository directory using `-p` and `--env-file`:**
  ```bash
  cp .env.example .env.cobblemon
  # Edit .env.cobblemon with unique identifier, ports, and folders, e.g.:
  # INSTANCE_NAME=Cobblemon, PUID=1000, PGID=1000
  # PANEL_PORT=8001, MC_JAVA_PORT=25566, MC_BEDROCK_PORT=19133
  # DATA_DIR=./instancias/cobblemon/data, BACKUPS_DIR=./instancias/cobblemon/backups
  docker compose -p dockraft-cobblemon --env-file .env.cobblemon up -d
  ```

---

### 🐳 Run Directly with Docker

```bash
docker run -d \
  --name dockraft \
  -p 8000:8000 \
  -p 25565:25565 \
  -p 19132:19132/udp \
  -v ./data:/server_data \
  -v ./backups:/server_backups \
  -e ADMIN_USER=admin \
  -e ADMIN_PASSWORD=MySecurePassword \
  -e TZ=America/Guayaquil \
  --restart unless-stopped \
  marcusm99/dockraft:latest
```

---

### ⚙️ Environment Variables

| Variable                 |    Default Value    | Description                                                                                                                                                                                                    |
| :----------------------- | :-----------------: | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `PORT`                   |       `8000`        | Web panel port.                                                                                                                                                                                                |
| `PUID` / `PGID`          |       `1000`        | Host UID/GID used for `/server_data` and `/server_backups`; the entrypoint aligns ownership on startup and drops privileges via `setpriv` before starting the app.                                             |
| `INSTANCE_NAME`          |      _(auto)_       | Visible label on Login, left sidebar, and browser tab title. If omitted/empty, falls back to the configured `server_name` (or `"Mi Servidor Dockraft"` by default).                                            |
| `ADMIN_USER`             |       `admin`       | Administrator username for login.                                                                                                                                                                              |
| `ADMIN_PASSWORD`         |    _(ephemeral)_    | Web panel password (mandatory). If left empty, a random ephemeral password is generated on startup and printed to the container logs.                                                                          |
| `SECRET_KEY`             |    _(ephemeral)_    | Cryptographic key used to sign HMAC session tokens. Stored in `DOCKRAFT_STATE_DIR` (`/app/.dockraft_state`, outside `/server_data`) when unset; define it in `.env` so sessions survive container recreations. |
| `TZ`                     | `America/Guayaquil` | Server timezone for scheduled tasks and backup timestamps.                                                                                                                                                     |
| `LOGIN_MAX_ATTEMPTS`     |         `5`         | Maximum failed login attempts allowed before IP cooldown.                                                                                                                                                      |
| `LOGIN_COOLDOWN_SECONDS` |        `600`        | Duration of lockout in seconds (10 minutes).                                                                                                                                                                   |
| `TRUST_PROXY_HEADERS`    |       `false`       | Set to `true` only when Dockraft sits behind a trusted reverse proxy (Nginx, Caddy, Traefik) to honor `X-Forwarded-For` / `X-Forwarded-Proto`.                                                                 |
| `TRUSTED_PROXIES`        |   `127.0.0.1,::1`   | Comma-separated list of trusted reverse proxy IPs or CIDR ranges (e.g., your Docker bridge subnet).                                                                                                            |
| `MULTI_USER`             |       `false`       | Enables client user accounts (`client`) with RAM/CPU/Disk/Backup quotas, locked ports, and custom per-server addresses.                                                                                        |
| `INSTANCES_DIR`          | `/server_instances` | Base directory storing data and backups for additional server instances created from the Hub.                                                                                                                  |
| `PLAYIT_ENABLED`         |       `false`       | Automatically starts the built-in Playit.gg agent on Dockraft startup.                                                                                                                                         |
| `PLAYIT_SECRET_KEY`      |      _(empty)_      | Playit.gg agent secret key (when set, `PLAYIT_ENABLED` is enabled automatically).                                                                                                                              |

---

### 📂 Storage Volumes

- **`/server_data`**: Holds the primary (`default`) Minecraft server (worlds, plugins, mods, configs, and logs).
- **`/server_backups`**: Isolated directory storing compressed `.zip` backup archives for the primary server.
- **`/server_instances`**: Holds data and backups for additional server instances created from the Hub.
- **`/app/.dockraft_state`**: Internal panel state (SQLite WAL `dockraft.db`, `.secret_key`, and `playit.toml`).

> **Linux Volume Permissions (`PUID`/`PGID`)**: Dockraft and Minecraft never run as `root`. Since `v1.8.0`, the entrypoint automatically aligns ownership of `./data` and `./backups` with `PUID`/`PGID` (default `1000:1000`) on startup and drops privileges via `setpriv` before launching the service.

---

### 🧪 Automated Testing

```bash
pytest tests/ -v
```

---

## 📄 License & Authorship

Distributed under the **GNU General Public License v3.0 (GPLv3)**. See [`LICENSE`](LICENSE) for details.

Developed by **Marcus Mayorga** ([**@GMS-EC**](https://github.com/GMS-EC) • [**gmsec.cc**](https://gmsec.cc)).
