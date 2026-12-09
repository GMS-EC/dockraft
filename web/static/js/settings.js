// Dockraft Server Settings Script
const Settings = {
  properties: {},
  runtimeConfig: {},
  serverStatus: {},
  javaRuntimes: [],

  eventsSetup: false,

  _t(key, fallback) {
    if (typeof I18n !== 'undefined' && I18n.t) return I18n.t(key, fallback);
    return (fallback !== undefined ? fallback : key);
  },

  _tf(key, args, fallback) {
    if (typeof I18n !== 'undefined' && I18n.fmt) return I18n.fmt(key, args || [], fallback);
    let text = (fallback !== undefined ? fallback : key);
    (args || []).forEach((value, i) => {
      text = String(text).split(`{${i}}`).join(value);
    });
    return text;
  },

  async loadSettings() {
    this.setupEvents();
    if (window.__INITIAL_STATS__) {
      this.serverStatus = window.__INITIAL_STATS__;
    }
    if (window.__INITIAL_CONFIG__) {
      this.runtimeConfig = window.__INITIAL_CONFIG__;
    }
    this.renderViewByServerType();
    await Promise.all([
      this.fetchServerStatus(),
      this.fetchRuntimeConfig(),
      this.fetchJavaRuntimes(),
      this.fetchProperties(),
      this.loadRawProperties()
    ]);
    this.renderViewByServerType();
    this.applyClientQuotaLocks();
    this.loadMembers();
    this.loadGuidedConfig();
  },

  isClientMultiUser() {
    const ctx = window.__DOCKRAFT_CTX__;
    return Boolean(ctx && ctx.multi_user && ctx.user && ctx.user.role !== 'admin');
  },

  applyClientQuotaLocks() {
    if (!this.isClientMultiUser()) return;
    const lockedIds = [
      'setting-max-ram',
      'setting-min-ram',
      'setting-cpu-cores',
      'setting-disk-limit',
      'bedrock-setting-disk-limit',
      'prop-server-port',
      'bedrock-prop-port',
      'bedrock-prop-portv6',
      'setting-session-timeout',
      'bedrock-setting-session-timeout'
    ];
    const hint = (typeof I18n !== 'undefined' && I18n.t)
      ? I18n.t('settings_quota_locked_hint', 'Asignado por el administrador')
      : 'Asignado por el administrador';
    lockedIds.forEach(id => {
      const el = document.getElementById(id);
      if (el) {
        el.disabled = true;
        el.title = hint;
      }
    });
    const customFlagsGroup = document.getElementById('setting-custom-flags-group');
    if (customFlagsGroup) customFlagsGroup.style.display = 'none';
    const customJavaGroup = document.getElementById('setting-java-custom-group');
    if (customJavaGroup) customJavaGroup.style.display = 'none';
  },

  setupEvents() {
    if (this.eventsSetup) return;
    this.eventsSetup = true;

    const btnVisual = document.getElementById('btn-mode-props-visual');
    const btnRaw = document.getElementById('btn-mode-props-raw');
    if (btnVisual) {
      btnVisual.onclick = (e) => {
        if (e) e.preventDefault();
        this.setPropertiesMode('visual');
      };
    }
    if (btnRaw) {
      btnRaw.onclick = (e) => {
        if (e) e.preventDefault();
        this.setPropertiesMode('raw');
      };
    }

    const searchInput = document.getElementById('props-search-input');
    if (searchInput) {
      searchInput.oninput = (e) => this.filterProperties(e.target.value);
    }

    document.querySelectorAll('.prop-cat-btn').forEach(btn => {
      btn.onclick = (e) => {
        if (e) e.preventDefault();
        const cat = btn.getAttribute('data-cat') || 'all';
        this.setPropertiesCategory(cat);
      };
    });

    window.addEventListener('dockraft:language_changed', () => {
      if (typeof App === 'undefined' || App.activeTab === 'settings') {
        this.refreshLanguageUI();
      }
    });
  },

  javaServerName(serverType, fallbackName) {
    const keys = {
      paper: 't_setting_name_paper',
      purpur: 't_setting_name_purpur',
      fabric: 't_setting_name_fabric',
      forge: 't_setting_name_forge',
      neoforge: 't_setting_name_neoforge',
      quilt: 't_setting_name_quilt',
      vanilla: 't_setting_name_vanilla',
      velocity: 't_setting_name_velocity'
    };
    const key = keys[serverType];
    if (key) return this._t(key, fallbackName);
    return this._tf('t_setting_name_generic', [serverType.toUpperCase()], fallbackName);
  },

  javaServerTip(serverType, fallbackTip) {
    if (serverType === 'paper') return this._tf('t_setting_tip_paper', ['paper-global.yml', 'paper-world-defaults.yml'], fallbackTip);
    if (serverType === 'purpur') return this._tf('t_setting_tip_purpur', ['purpur.yml'], fallbackTip);
    if (serverType === 'fabric') return this._tf('t_setting_tip_fabric', ['mods/'], fallbackTip);
    if (serverType === 'forge') return this._tf('t_setting_tip_forge', ['mods/'], fallbackTip);
    if (serverType === 'neoforge') return this._tf('t_setting_tip_neoforge', ['mods/'], fallbackTip);
    if (serverType === 'quilt') return this._tf('t_setting_tip_quilt', ['mods/'], fallbackTip);
    if (serverType === 'vanilla') return this._t('t_setting_tip_vanilla', fallbackTip);
    if (serverType === 'velocity') return this._tf('t_setting_tip_velocity', ['velocity.toml', 'forwarding.secret'], fallbackTip);
    return this._t('t_setting_tip_generic', fallbackTip);
  },

  refreshJavaRuntimeSelect() {
    const select = document.getElementById('setting-java-select');
    if (!select) return;
    const previous = select.value;
    const customGroup = document.getElementById('setting-java-custom-group');
    const inputPath = document.getElementById('setting-java-path');
    const wasCustomVisible = customGroup ? (customGroup.style.display !== 'none') : false;
    const previousPath = inputPath ? inputPath.value : '';

    this.populateJavaRuntimesUI();

    const hasOption = Array.prototype.some.call(select.options, o => o.value === previous);
    select.value = hasOption ? previous : 'custom';

    const isCustom = select.value === 'custom';
    if (customGroup) customGroup.style.display = isCustom ? 'block' : 'none';
    if (inputPath) {
      if (isCustom && wasCustomVisible && previousPath) {
        inputPath.value = previousPath;
      } else if (!isCustom) {
        inputPath.value = select.value;
      }
    }
  },

  refreshLanguageUI() {
    const isInstalled = this.serverStatus.is_installed;
    const serverType = (this.serverStatus.server_type || this.runtimeConfig.server_type || 'vanilla').toLowerCase();
    const status = this.serverStatus.status || 'OFFLINE';
    const titleEl = document.getElementById('settings-badge-title');
    const editionEl = document.getElementById('settings-badge-edition');
    const statusEl = document.getElementById('settings-badge-status');

    if (statusEl) {
      const isRunning = status === 'RUNNING';
      const isStarting = status === 'STARTING';
      const color = isRunning ? '#3fb950' : (isStarting ? '#d29922' : '#8b949e');
      const text = isRunning
        ? this._t('t_setting_status_online', 'En Línea')
        : (isStarting ? this._t('t_setting_status_starting', 'Iniciando') : this._t('t_setting_status_stopped', 'Detenido'));
      statusEl.innerHTML = `<span class="badge" style="display:inline-flex; align-items:center; background-color: rgba(255,255,255,0.06); border: 1px solid ${color}; color: ${color};"><span style="display:inline-block; width:7px; height:7px; border-radius:50%; background-color:${color}; margin-right:6px;"></span>${text}</span>`;
    }

    if (!isInstalled) {
      if (titleEl) titleEl.textContent = this._t('t_setting_no_server', 'Sin Servidor Instalado');
      if (editionEl) editionEl.textContent = this._t('t_setting_not_detected', 'No Detectado');
      return;
    }

    if (serverType === 'bedrock') {
      if (titleEl) titleEl.textContent = this._t('t_setting_name_bedrock', 'Bedrock Dedicated Server');
      if (editionEl) editionEl.textContent = this._t('t_setting_edition_bedrock', 'Bedrock C++ Nativo');
      return;
    }

    if (titleEl) titleEl.textContent = this.javaServerName(serverType, 'Servidor Minecraft Java Edition');
    if (editionEl) editionEl.textContent = (serverType === 'velocity') ? 'Velocity Proxy' : 'Java Edition';

    const tipText = document.getElementById('settings-software-tip-text');
    if (tipText) tipText.innerHTML = this.javaServerTip(serverType, 'Servidor Minecraft Java Edition.');

    const aikarDesc = document.getElementById('setting-aikar-desc');
    if (aikarDesc) {
      aikarDesc.textContent = (serverType === 'paper' || serverType === 'purpur')
        ? this._t('t_setting_aikar_paper', 'Optimización avanzada del recolector G1GC (Altamente recomendado para Paper y Purpur).')
        : this._t('t_setting_aikar_other', 'Flags de optimización de memoria G1GC desarrollados por la comunidad de Minecraft.');
    }

    this.refreshJavaRuntimeSelect();
  },

  async fetchServerStatus() {
    try {
      const res = await fetch('/api/server/status');
      if (res.ok) {
        this.serverStatus = await res.json();
      }
    } catch (e) {
      console.warn("Could not load server status:", e);
    }
  },

  async fetchRuntimeConfig() {
    try {
      const res = await fetch('/api/config');
      if (res.ok) {
        this.runtimeConfig = await res.json();
      }
    } catch (e) {
      console.warn("Could not load runtime config:", e);
    }
  },

  async fetchJavaRuntimes() {
    try {
      const res = await fetch('/api/java/runtimes');
      if (res.ok) {
        this.javaRuntimes = await res.json();
      }
    } catch (e) {
      console.warn("Could not load Java runtimes:", e);
    }
  },

  async fetchProperties() {
    try {
      const res = await fetch('/api/server/properties');
      if (res.ok) {
        const data = await res.json();
        this.properties = data.properties || {};
      }
    } catch (e) {
      console.warn("Could not load server.properties:", e);
    }
  },

  renderViewByServerType() {
    const isInstalled = this.serverStatus.is_installed;
    const serverType = (this.serverStatus.server_type || this.runtimeConfig.server_type || 'vanilla').toLowerCase();
    const serverVersion = this.serverStatus.server_version || this.runtimeConfig.server_version || '';
    const status = this.serverStatus.status || 'OFFLINE';

    // Header badge elements
    const iconEl = document.getElementById('settings-badge-icon');
    const titleEl = document.getElementById('settings-badge-title');
    const verEl = document.getElementById('settings-badge-version');
    const editionEl = document.getElementById('settings-badge-edition');
    const statusEl = document.getElementById('settings-badge-status');

    // Containers
    const emptyState = document.getElementById('settings-empty-state');
    const bedrockContainer = document.getElementById('settings-bedrock-container');
    const javaContainer = document.getElementById('settings-java');

    // Status pill
    if (statusEl) {
      const isRunning = status === 'RUNNING';
      const isStarting = status === 'STARTING';
      const color = isRunning ? '#3fb950' : (isStarting ? '#d29922' : '#8b949e');
      const text = isRunning
        ? this._t('t_setting_status_online', 'En Línea')
        : (isStarting ? this._t('t_setting_status_starting', 'Iniciando') : this._t('t_setting_status_stopped', 'Detenido'));
      statusEl.innerHTML = `<span class="badge" style="display:inline-flex; align-items:center; background-color: rgba(255,255,255,0.06); border: 1px solid ${color}; color: ${color};"><span style="display:inline-block; width:7px; height:7px; border-radius:50%; background-color:${color}; margin-right:6px;"></span>${text}</span>`;
    }

    if (!isInstalled) {
      if (iconEl) iconEl.innerHTML = `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#d29922" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>`;
      if (titleEl) titleEl.textContent = this._t('t_setting_no_server', 'Sin Servidor Instalado');
      if (verEl) verEl.style.display = 'none';
      if (editionEl) {
        editionEl.textContent = this._t('t_setting_not_detected', 'No Detectado');
        editionEl.style.color = 'var(--text-muted)';
        editionEl.style.backgroundColor = 'var(--bg-subtle)';
      }
      if (emptyState) emptyState.style.display = 'block';
      if (bedrockContainer) bedrockContainer.style.display = 'none';
      if (javaContainer) javaContainer.style.display = 'none';
      const wizCardEmpty = document.getElementById('card-velocity-wizard');
      const cfgCardEmpty = document.getElementById('card-guided-config');
      if (wizCardEmpty) wizCardEmpty.classList.add('d-none');
      if (cfgCardEmpty) cfgCardEmpty.classList.add('d-none');
      return;
    }

    if (emptyState) emptyState.style.display = 'none';
    if (verEl) {
      verEl.style.display = 'inline-block';
      verEl.textContent = serverVersion ? `v${serverVersion}` : '';
    }

    // Configure according to server type
    if (serverType === 'bedrock') {
      if (iconEl) iconEl.innerHTML = `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="6" width="20" height="12" rx="2"/><line x1="6" y1="12" x2="10" y2="12"/><line x1="8" y1="10" x2="8" y2="14"/><circle cx="16" cy="10" r="1"/><circle cx="18" cy="13" r="1"/></svg>`;
      if (titleEl) titleEl.textContent = this._t('t_setting_name_bedrock', 'Bedrock Dedicated Server');
      if (editionEl) {
        editionEl.textContent = this._t('t_setting_edition_bedrock', 'Bedrock C++ Nativo');
        editionEl.style.color = '#79c0ff';
        editionEl.style.backgroundColor = 'rgba(56, 139, 253, 0.15)';
      }

      if (bedrockContainer) bedrockContainer.style.display = 'block';
      if (javaContainer) javaContainer.style.display = 'none';

      this.populateBedrockUI();
    } else {
      // Java Edition servers
      const titles = {
        paper: { 
          icon: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>`, 
          name: 'Servidor PaperMC', 
          tip: 'Sugerencia PaperMC: Puedes personalizar opciones de optimización en <strong>paper-global.yml</strong> y <strong>paper-world-defaults.yml</strong> en la pestaña Archivos.' 
        },
        purpur: { 
          icon: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>`, 
          name: 'Servidor PurpurMC', 
          tip: 'Sugerencia PurpurMC: Cientos de opciones de juego y rendimiento avanzadas en <strong>purpur.yml</strong> accesibles en la pestaña Archivos.' 
        },
        fabric: { 
          icon: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#34d399" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/><line x1="3" y1="9" x2="21" y2="9"/><line x1="9" y1="21" x2="9" y2="9"/></svg>`, 
          name: 'Servidor Fabric Loader', 
          tip: 'Sugerencia Fabric: Puedes instalar mods (.jar) subiéndolos directamente a la carpeta <strong>mods/</strong> desde la pestaña Archivos.' 
        },
        forge: {
          icon: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#f87171" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/></svg>`,
          name: 'Servidor Minecraft Forge',
          tip: 'Sugerencia Forge: Puedes gestionar mods (.jar) desde <strong>mods/</strong> en la pestaña Archivos.'
        },
        neoforge: {
          icon: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#fb923c" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5"/><path d="M2 12l10 5 10-5"/></svg>`,
          name: 'Servidor NeoForge',
          tip: 'Sugerencia NeoForge: Los mods van en <strong>mods/</strong> y configuraciones en <strong>config/</strong>.'
        },
        quilt: {
          icon: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#c084fc" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="4"/><path d="M9 9h6v6H9z"/></svg>`,
          name: 'Servidor Quilt Loader',
          tip: 'Sugerencia Quilt: Los mods compatibles van en la carpeta <strong>mods/</strong>.'
        },
        vanilla: { 
          icon: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="2" width="20" height="8" rx="1"/><rect x="2" y="14" width="20" height="8" rx="1"/><line x1="6" y1="6" x2="6" y2="6"/><line x1="18" y1="18" x2="18" y2="18"/></svg>`, 
          name: 'Servidor Minecraft Vanilla', 
          tip: 'Servidor Vanilla Oficial: Sin modificaciones ni plugins externos.' 
        },
        velocity: {
          icon: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/></svg>`,
          name: 'Velocity Proxy',
          tip: 'Sugerencia Velocity: Configura tus servidores backend y reenvío en <strong>velocity.toml</strong> y <strong>forwarding.secret</strong> desde Archivos.'
        }
      };

      const defaultIcon = `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#ec4899" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M9 9h6v6H9z"/></svg>`;
      const info = titles[serverType] || { icon: defaultIcon, name: `Servidor ${serverType.toUpperCase()}`, tip: 'Servidor Minecraft Java Edition.' };

      if (iconEl) iconEl.innerHTML = info.icon;
      if (titleEl) titleEl.textContent = this.javaServerName(serverType, info.name);
      if (editionEl) {
        editionEl.textContent = (serverType === 'velocity') ? 'Velocity Proxy' : 'Java Edition';
        editionEl.style.color = '#58a6ff';
        editionEl.style.backgroundColor = 'rgba(56, 139, 253, 0.15)';
      }

      const tipText = document.getElementById('settings-software-tip-text');
      if (tipText) tipText.innerHTML = this.javaServerTip(serverType, info.tip);

      const aikarDesc = document.getElementById('setting-aikar-desc');
      if (aikarDesc) {
        if (serverType === 'paper' || serverType === 'purpur') {
          aikarDesc.textContent = this._t('t_setting_aikar_paper', 'Optimización avanzada del recolector G1GC (Altamente recomendado para Paper y Purpur).');
        } else {
          aikarDesc.textContent = this._t('t_setting_aikar_other', 'Flags de optimización de memoria G1GC desarrollados por la comunidad de Minecraft.');
        }
      }

      if (bedrockContainer) bedrockContainer.style.display = 'none';
      if (javaContainer) javaContainer.style.display = 'block';
      const propsCard = document.getElementById('card-server-properties');
      if (propsCard) propsCard.style.display = (serverType === 'velocity') ? 'none' : '';

      this.populateJavaRuntimesUI();
      this.populateJavaPropertiesUI();
      this.populateRuntimeConfigUI();
    }
  },

  populateBedrockUI() {
    const p = this.properties;

    const setVal = (id, key, def = '') => {
      const el = document.getElementById(id);
      if (el) el.value = p[key] !== undefined ? p[key] : def;
    };

    const setCheck = (id, key, def = true) => {
      const el = document.getElementById(id);
      if (el) el.checked = p[key] !== undefined ? (String(p[key]).toLowerCase() === 'true') : def;
    };

    setVal('bedrock-prop-server-name', 'server-name', p['motd'] || 'Dedicated Server');
    setVal('bedrock-prop-port', 'server-port', '19132');
    setVal('bedrock-prop-portv6', 'server-portv6', '19133');
    setVal('bedrock-prop-gamemode', 'gamemode', 'survival');
    setVal('bedrock-prop-difficulty', 'difficulty', 'easy');
    setVal('bedrock-prop-permission-level', 'default-player-permission-level', 'member');
    setVal('bedrock-prop-max-players', 'max-players', '10');
    setVal('bedrock-prop-view-distance', 'view-distance', '32');
    setVal('bedrock-prop-tick-distance', 'tick-distance', '4');

    setCheck('bedrock-prop-online-mode', 'online-mode', true);
    setCheck('bedrock-prop-allow-cheats', 'allow-cheats', false);
    setCheck('bedrock-prop-white-list', 'white-list', p['allow-list'] !== undefined ? (String(p['allow-list']).toLowerCase() === 'true') : false);
    setCheck('bedrock-prop-texturepack-required', 'texturepack-required', false);

    // Bedrock Native Performance & Disk limit
    setVal('bedrock-prop-max-threads', 'max-threads', '8');
    setVal('bedrock-prop-idle-timeout', 'player-idle-timeout', '30');
    setVal('bedrock-prop-compression', 'compression-threshold', '1');
    setCheck('bedrock-prop-content-log', 'content-log-file-enabled', false);

    const bedrockDisk = document.getElementById('bedrock-setting-disk-limit');
    if (bedrockDisk) bedrockDisk.value = this.runtimeConfig.disk_limit_gb !== undefined ? this.runtimeConfig.disk_limit_gb : 10;
  },

  async saveBedrockProperties() {
    const getVal = (id) => {
      const el = document.getElementById(id);
      return el ? el.value.trim() : '';
    };

    const getCheck = (id, fallback = 'false') => {
      const el = document.getElementById(id);
      return el ? (el.checked ? 'true' : 'false') : fallback;
    };

    const serverName = getVal('bedrock-prop-server-name') || 'Dedicated Server';
    const isWhitelist = getCheck('bedrock-prop-white-list', 'false');
    const bedrockPort = getVal('bedrock-prop-port') || '19132';
    const prevUdpPorts = (this.properties['server-udp-ports'] || '').trim();
    const shouldSyncUdp = Object.prototype.hasOwnProperty.call(this.properties, 'server-udp-ports')
      && (!prevUdpPorts || /^\d+$/.test(prevUdpPorts));

    const newProps = {
      ...this.properties,
      'server-name': serverName,
      'motd': serverName,
      'server-port': bedrockPort,
      'server-portv6': getVal('bedrock-prop-portv6') || '19133',
      ...(shouldSyncUdp ? { 'server-udp-ports': bedrockPort } : {}),
      'gamemode': getVal('bedrock-prop-gamemode') || 'survival',
      'difficulty': getVal('bedrock-prop-difficulty') || 'easy',
      'default-player-permission-level': getVal('bedrock-prop-permission-level') || 'member',
      'max-players': getVal('bedrock-prop-max-players') || '10',
      'view-distance': getVal('bedrock-prop-view-distance') || '32',
      'tick-distance': getVal('bedrock-prop-tick-distance') || '4',
      'online-mode': getCheck('bedrock-prop-online-mode', 'true'),
      'allow-cheats': getCheck('bedrock-prop-allow-cheats', 'false'),
      'white-list': isWhitelist,
      'allow-list': isWhitelist,
      'texturepack-required': getCheck('bedrock-prop-texturepack-required', 'false'),
      'max-threads': getVal('bedrock-prop-max-threads') || '8',
      'player-idle-timeout': getVal('bedrock-prop-idle-timeout') || '30',
      'compression-threshold': getVal('bedrock-prop-compression') || '1',
      'content-log-file-enabled': getCheck('bedrock-prop-content-log', 'false')
    };

    try {
      const res = await fetch('/api/server/properties', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(newProps)
      });
      if (res.ok) {
        // Also save disk limit and server name in runtime config if present
        const diskEl = document.getElementById('bedrock-setting-disk-limit');
        const bServerName = document.getElementById('bedrock-setting-server-name')?.value.trim();
        const bAutostart = document.getElementById('bedrock-setting-autostart-server')?.checked ?? (this.runtimeConfig.autostart_server || false);
        const bCrashEl = document.getElementById('bedrock-setting-crash-detection');
        const bCrash = bCrashEl ? bCrashEl.checked : (this.runtimeConfig.crash_detection !== false);
        const bCrashRetries = Math.max(1, Math.min(10, parseInt(document.getElementById('bedrock-setting-crash-max-retries')?.value || '3', 10) || 3));
        const bCrashWinMin = Math.max(1, Math.min(60, parseInt(document.getElementById('bedrock-setting-crash-window-min')?.value || '15', 10) || 15));
        const bCrashDelay = Math.max(1, Math.min(60, parseInt(document.getElementById('bedrock-setting-crash-restart-delay')?.value || '5', 10) || 5));
        const bTimeoutEl = document.getElementById('bedrock-setting-session-timeout');
        const bParsed = bTimeoutEl ? parseInt(bTimeoutEl.value, 10) : NaN;
        const bSessionTimeout = !isNaN(bParsed) && bParsed >= 0 ? bParsed : (this.runtimeConfig.session_timeout_minutes ?? 60);

        const diskVal = diskEl ? (parseFloat(diskEl.value) || 0) : 10;
        const updatePayload = {
          ...this.runtimeConfig,
          disk_limit_gb: diskVal,
          autostart_server: bAutostart,
          crash_detection: bCrash,
          crash_max_retries: bCrashRetries,
          crash_window_seconds: bCrashWinMin * 60,
          crash_restart_delay_seconds: bCrashDelay,
          session_timeout_minutes: bSessionTimeout
        };
        if (bServerName) updatePayload.server_name = bServerName;
        await fetch('/api/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(updatePayload)
        });
        this.runtimeConfig = updatePayload;
        if (typeof App !== 'undefined' && App.setupSessionMonitoring) {
          App.setupSessionMonitoring(bSessionTimeout);
        }

        App.showToast(this._t('t_setting_toast_bedrock_saved', 'Configuración de Bedrock guardada exitosamente'), 'success');
        this.properties = newProps;
      } else {
        App.showToast(this._t('t_setting_toast_bedrock_error', 'Error al guardar la configuración de Bedrock'), 'danger');
      }
    } catch (e) {
      App.showToast(e.message, 'danger');
    }
  },

  populateJavaRuntimesUI() {
    const select = document.getElementById('setting-java-select');
    const customGroup = document.getElementById('setting-java-custom-group');
    const inputPath = document.getElementById('setting-java-path');
    if (!select) return;

    const currentPath = (this.runtimeConfig.java_path || 'java').trim();
    select.innerHTML = '';

    // Default system java option
    const optDefault = document.createElement('option');
    optDefault.value = 'java';
    optDefault.textContent = this._t('t_setting_opt_java_default', 'Java Predeterminado del Sistema (PATH)');
    select.appendChild(optDefault);

    let matched = (currentPath === 'java' || currentPath === '');

    const isClient = this.isClientMultiUser();

    // Add detected runtimes
    if (Array.isArray(this.javaRuntimes)) {
      this.javaRuntimes.forEach(rt => {
        if (!rt.path || rt.path === 'java') return;
        const opt = document.createElement('option');
        opt.value = rt.path;
        const isRec = rt.version === 21 ? this._t('t_setting_rec_suffix', ' (Recomendado)') : '';
        opt.textContent = isClient
          ? `${rt.name || ('Java ' + rt.version)}${isRec}`
          : `${rt.name || ('Java ' + rt.version)} (${rt.path})${isRec}`;
        if (rt.path === currentPath) {
          opt.selected = true;
          matched = true;
        }
        select.appendChild(opt);
      });
    }

    if (!isClient) {
      // Custom path option (admin only in multi-user mode)
      const optCustom = document.createElement('option');
      optCustom.value = 'custom';
      optCustom.textContent = this._t('t_setting_opt_custom_path', 'Otra ruta personalizada...');
      select.appendChild(optCustom);
    }

    if (matched) {
      select.value = currentPath || 'java';
      if (customGroup) customGroup.style.display = 'none';
    } else if (isClient) {
      select.value = 'java';
      if (customGroup) customGroup.style.display = 'none';
    } else {
      select.value = 'custom';
      if (customGroup) customGroup.style.display = 'block';
    }

    if (inputPath) inputPath.value = currentPath;
  },

  onJavaSelectChange() {
    const select = document.getElementById('setting-java-select');
    const customGroup = document.getElementById('setting-java-custom-group');
    const inputPath = document.getElementById('setting-java-path');
    if (!select) return;

    if (select.value === 'custom') {
      if (customGroup) customGroup.style.display = 'block';
      if (inputPath) inputPath.focus();
    } else {
      if (customGroup) customGroup.style.display = 'none';
      if (inputPath) inputPath.value = select.value;
    }
  },

  activePropsMode: 'visual',
  activePropsCategory: 'all',

  setPropertiesMode(mode) {
    this.activePropsMode = mode;
    const btnVisual = document.getElementById('btn-mode-props-visual');
    const btnRaw = document.getElementById('btn-mode-props-raw');
    const viewVisual = document.getElementById('props-view-visual');
    const viewRaw = document.getElementById('props-view-raw');

    if (mode === 'raw') {
      if (btnRaw) {
        btnRaw.classList.add('active');
        btnRaw.style.background = '#238636';
        btnRaw.style.color = '#fff';
      }
      if (btnVisual) {
        btnVisual.classList.remove('active');
        btnVisual.style.background = 'transparent';
        btnVisual.style.color = '#8b949e';
      }
      if (viewVisual) viewVisual.style.display = 'none';
      if (viewRaw) viewRaw.style.display = 'block';
      this.loadRawProperties();
    } else {
      if (btnVisual) {
        btnVisual.classList.add('active');
        btnVisual.style.background = '#238636';
        btnVisual.style.color = '#fff';
      }
      if (btnRaw) {
        btnRaw.classList.remove('active');
        btnRaw.style.background = 'transparent';
        btnRaw.style.color = '#8b949e';
      }
      if (viewVisual) viewVisual.style.display = 'block';
      if (viewRaw) viewRaw.style.display = 'none';
    }
  },

  async loadRawProperties() {
    const textarea = document.getElementById('props-raw-textarea');
    if (!textarea) return;
    try {
      const res = await fetch('/api/server/properties/raw');
      if (res.ok) {
        const data = await res.json();
        textarea.value = data.content || '';
      }
    } catch (e) {
      console.warn("Could not load raw properties:", e);
      App.showToast(this._t('t_setting_toast_raw_load_error', 'Error al cargar server.properties en modo texto'), 'danger');
    }
  },

  async saveRawProperties() {
    const textarea = document.getElementById('props-raw-textarea');
    if (!textarea) return;
    try {
      const res = await fetch('/api/server/properties/raw', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: textarea.value })
      });
      if (res.ok) {
        App.showToast(this._t('t_setting_toast_props_saved', 'server.properties guardado exitosamente'), 'success');
        await this.fetchProperties();
        this.populateJavaPropertiesUI();
      } else {
        App.showToast(this._t('t_setting_toast_props_error', 'Error al guardar server.properties'), 'danger');
      }
    } catch (e) {
      App.showToast(e.message, 'danger');
    }
  },

  setPropertiesCategory(cat) {
    this.activePropsCategory = cat;
    document.querySelectorAll('.prop-cat-btn').forEach(btn => {
      btn.classList.toggle('active', btn.getAttribute('data-cat') === cat);
    });
    const searchVal = document.getElementById('props-search-input')?.value || '';
    this.filterProperties(searchVal);
  },

  filterProperties(query) {
    const q = (query || '').toLowerCase().trim();
    const activeCat = this.activePropsCategory || 'all';

    document.querySelectorAll('.prop-item').forEach(item => {
      const cat = item.getAttribute('data-cat') || 'game';
      const key = (item.getAttribute('data-key') || '').toLowerCase();
      const text = (item.textContent || '').toLowerCase();

      const matchesCat = (activeCat === 'all' || cat === activeCat);
      const matchesSearch = (!q || key.includes(q) || text.includes(q));

      if (matchesCat && matchesSearch) {
        item.style.display = '';
      } else {
        item.style.display = 'none';
      }
    });
  },

  populateJavaPropertiesUI() {
    const p = this.properties;

    const setVal = (id, key, def = '') => {
      const el = document.getElementById(id);
      if (el) el.value = p[key] !== undefined ? p[key] : def;
    };

    const setCheck = (id, key, def = true) => {
      const el = document.getElementById(id);
      if (el) el.checked = p[key] !== undefined ? (String(p[key]).toLowerCase() === 'true') : def;
    };

    setVal('prop-motd', 'motd', p['server-name'] || 'A Dockraft Minecraft Server');
    setVal('prop-gamemode', 'gamemode', 'survival');
    setVal('prop-difficulty', 'difficulty', 'easy');
    setVal('prop-max-players', 'max-players', '20');
    setVal('prop-server-port', 'server-port', '25565');
    setVal('prop-view-distance', 'view-distance', '10');
    setVal('prop-simulation-distance', 'simulation-distance', '8');

    // Extended properties
    setVal('prop-level-name', 'level-name', 'world');
    setVal('prop-level-seed', 'level-seed', '');
    setVal('prop-level-type', 'level-type', 'minecraft:normal');
    setVal('prop-spawn-protection', 'spawn-protection', '16');
    setVal('prop-compression-threshold', 'network-compression-threshold', '256');
    setVal('prop-rate-limit', 'rate-limit', '0');

    setCheck('prop-online-mode', 'online-mode', true);
    setCheck('prop-pvp', 'pvp', true);
    setCheck('prop-white-list', 'white-list', false);
    setCheck('prop-enforce-whitelist', 'enforce-whitelist', false);
    setCheck('prop-allow-flight', 'allow-flight', false);
    setCheck('prop-allow-nether', 'allow-nether', true);
    setCheck('prop-generate-structures', 'generate-structures', true);
    setCheck('prop-spawn-monsters', 'spawn-monsters', true);
    setCheck('prop-spawn-animals', 'spawn-animals', true);
    setCheck('prop-enable-command-block', 'enable-command-block', false);
    setCheck('prop-hardcore', 'hardcore', false);
  },

  async saveJavaProperties() {
    const getVal = (id) => {
      const el = document.getElementById(id);
      return el ? el.value.trim() : '';
    };

    const getCheck = (id, fallback = 'false') => {
      const el = document.getElementById(id);
      return el ? (el.checked ? 'true' : 'false') : fallback;
    };

    const motd = getVal('prop-motd') || 'A Dockraft Minecraft Server';
    const isWhitelist = getCheck('prop-white-list', 'false');

    const newProps = {
      ...this.properties,
      'motd': motd,
      'server-name': motd,
      'gamemode': getVal('prop-gamemode') || 'survival',
      'difficulty': getVal('prop-difficulty') || 'easy',
      'level-name': getVal('prop-level-name') || 'world',
      'level-seed': getVal('prop-level-seed') || '',
      'level-type': getVal('prop-level-type') || 'minecraft:normal',
      'spawn-protection': getVal('prop-spawn-protection') || '16',
      'max-players': getVal('prop-max-players') || '20',
      'server-port': getVal('prop-server-port') || '25565',
      'view-distance': getVal('prop-view-distance') || '10',
      'simulation-distance': getVal('prop-simulation-distance') || '8',
      'network-compression-threshold': getVal('prop-compression-threshold') || '256',
      'rate-limit': getVal('prop-rate-limit') || '0',
      'online-mode': getCheck('prop-online-mode', 'true'),
      'pvp': getCheck('prop-pvp', 'true'),
      'white-list': isWhitelist,
      'allow-list': isWhitelist,
      'enforce-whitelist': getCheck('prop-enforce-whitelist', 'false'),
      'allow-flight': getCheck('prop-allow-flight', 'false'),
      'allow-nether': getCheck('prop-allow-nether', 'true'),
      'generate-structures': getCheck('prop-generate-structures', 'true'),
      'spawn-monsters': getCheck('prop-spawn-monsters', 'true'),
      'spawn-animals': getCheck('prop-spawn-animals', 'true'),
      'enable-command-block': getCheck('prop-enable-command-block', 'false'),
      'hardcore': getCheck('prop-hardcore', 'false')
    };

    try {
      const res = await fetch('/api/server/properties', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(newProps)
      });
      if (res.ok) {
        App.showToast(this._t('t_setting_toast_props_saved', 'server.properties guardado exitosamente'), 'success');
        this.properties = newProps;
      } else {
        App.showToast(this._t('t_setting_toast_props_error', 'Error al guardar server.properties'), 'danger');
      }
    } catch (e) {
      App.showToast(e.message, 'danger');
    }
  },

  // Alias for backward compatibility
  async saveProperties() {
    return this.saveJavaProperties();
  },

  populateRuntimeConfigUI() {
    const cfg = this.runtimeConfig;
    const nameEl = document.getElementById('setting-server-name');
    const bNameEl = document.getElementById('bedrock-setting-server-name');
    if (nameEl) nameEl.value = cfg.server_name || 'Mi Servidor Dockraft';
    if (bNameEl) bNameEl.value = cfg.server_name || 'Mi Servidor Dockraft';

    const minRam = document.getElementById('setting-min-ram');
    const maxRam = document.getElementById('setting-max-ram');
    const aikar = document.getElementById('setting-aikar-flags');
    const customFlags = document.getElementById('setting-custom-flags');

    const diskEl = document.getElementById('setting-disk-limit');
    const cpuEl = document.getElementById('setting-cpu-cores');
    if (minRam) minRam.value = cfg.min_ram || '1G';
    if (maxRam) maxRam.value = cfg.max_ram || '2G';
    if (aikar) aikar.checked = cfg.aikar_flags !== false;
    if (customFlags) customFlags.value = cfg.custom_jvm_flags || '';
    if (diskEl) diskEl.value = cfg.disk_limit_gb !== undefined ? cfg.disk_limit_gb : 10;
    if (cpuEl) cpuEl.value = cfg.cpu_cores !== undefined ? cfg.cpu_cores : 2;

    const autostartEl = document.getElementById('setting-autostart-server');
    const bAutostartEl = document.getElementById('bedrock-setting-autostart-server');
    if (autostartEl) autostartEl.checked = !!cfg.autostart_server;
    if (bAutostartEl) bAutostartEl.checked = !!cfg.autostart_server;

    const crashEl = document.getElementById('setting-crash-detection');
    const bCrashEl = document.getElementById('bedrock-setting-crash-detection');
    if (crashEl) crashEl.checked = cfg.crash_detection !== false;
    if (bCrashEl) bCrashEl.checked = cfg.crash_detection !== false;

    const crashRetries = cfg.crash_max_retries !== undefined ? cfg.crash_max_retries : 3;
    const crashWinMin = Math.max(1, Math.round((cfg.crash_window_seconds !== undefined ? cfg.crash_window_seconds : 900) / 60));
    const crashDelay = cfg.crash_restart_delay_seconds !== undefined ? cfg.crash_restart_delay_seconds : 5;
    ['', 'bedrock-'].forEach(pfx => {
      const rEl = document.getElementById(pfx + 'setting-crash-max-retries');
      const wEl = document.getElementById(pfx + 'setting-crash-window-min');
      const dEl = document.getElementById(pfx + 'setting-crash-restart-delay');
      if (rEl) rEl.value = crashRetries;
      if (wEl) wEl.value = crashWinMin;
      if (dEl) dEl.value = crashDelay;
    });

    const timeoutEl = document.getElementById('setting-session-timeout');
    const bTimeoutEl = document.getElementById('bedrock-setting-session-timeout');
    const sessionTimeout = cfg.session_timeout_minutes !== undefined ? cfg.session_timeout_minutes : 60;
    if (timeoutEl) timeoutEl.value = sessionTimeout;
    if (bTimeoutEl) bTimeoutEl.value = sessionTimeout;
  },

  async saveRuntimeConfig() {
    const serverName = document.getElementById('setting-server-name')?.value.trim() || this.runtimeConfig.server_name || 'Mi Servidor Dockraft';
    const minRam = document.getElementById('setting-min-ram')?.value.trim() || this.runtimeConfig.min_ram || '1G';
    const maxRam = document.getElementById('setting-max-ram')?.value.trim() || this.runtimeConfig.max_ram || '2G';
    const select = document.getElementById('setting-java-select');
    let javaPath = 'java';

    if (select && select.value !== 'custom') {
      javaPath = select.value;
    } else {
      const pathEl = document.getElementById('setting-java-path');
      javaPath = pathEl ? pathEl.value.trim() : 'java';
    }

    const aikar = document.getElementById('setting-aikar-flags')?.checked ?? this.runtimeConfig.aikar_flags ?? true;
    const diskEl = document.getElementById('setting-disk-limit');
    const diskLimit = diskEl ? (parseFloat(diskEl.value) || 0) : (this.runtimeConfig.disk_limit_gb || 10);
    const cpuEl = document.getElementById('setting-cpu-cores');
    const cpuCores = cpuEl ? (parseInt(cpuEl.value, 10) || 2) : (this.runtimeConfig.cpu_cores || 2);
    const customFlags = document.getElementById('setting-custom-flags');

    const autostartEl = document.getElementById('setting-autostart-server');
    const crashEl = document.getElementById('setting-crash-detection');
    const autostart = autostartEl ? autostartEl.checked : (this.runtimeConfig.autostart_server || false);
    const crashDetection = crashEl ? crashEl.checked : (this.runtimeConfig.crash_detection !== false);
    const crashRetries = Math.max(1, Math.min(10, parseInt(document.getElementById('setting-crash-max-retries')?.value || '3', 10) || 3));
    const crashWinMin = Math.max(1, Math.min(60, parseInt(document.getElementById('setting-crash-window-min')?.value || '15', 10) || 15));
    const crashDelay = Math.max(1, Math.min(60, parseInt(document.getElementById('setting-crash-restart-delay')?.value || '5', 10) || 5));

    const timeoutEl = document.getElementById('setting-session-timeout');
    const parsedTimeout = timeoutEl ? parseInt(timeoutEl.value, 10) : NaN;
    const sessionTimeout = !isNaN(parsedTimeout) && parsedTimeout >= 0 ? parsedTimeout : (this.runtimeConfig.session_timeout_minutes ?? 60);

    const isClient = this.isClientMultiUser();
    const payload = {
      ...this.runtimeConfig,
      server_name: serverName,
      min_ram: minRam,
      max_ram: maxRam,
      java_path: javaPath,
      aikar_flags: aikar,
      cpu_cores: cpuCores,
      disk_limit_gb: diskLimit,
      autostart_server: autostart,
      crash_detection: crashDetection,
      crash_max_retries: crashRetries,
      crash_window_seconds: crashWinMin * 60,
      crash_restart_delay_seconds: crashDelay,
      session_timeout_minutes: sessionTimeout
    };
    if (!isClient) {
      payload.custom_jvm_flags = customFlags ? customFlags.value.trim() : (this.runtimeConfig.custom_jvm_flags || '');
    } else {
      delete payload.custom_jvm_flags;
    }

    try {
      const res = await fetch('/api/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (res.ok) {
        App.showToast(this._t('t_setting_toast_runtime_saved', 'Ajustes de memoria y runtime guardados correctamente'), 'success');
        this.runtimeConfig = payload;
        const badgeEl = document.getElementById('sidebar-instance-name');
        if (badgeEl && badgeEl.dataset.locked !== 'true' && typeof App !== 'undefined' && App.updateInstanceBadge) {
          App.updateInstanceBadge(serverName);
        }
        if (typeof App !== 'undefined' && App.setupSessionMonitoring) {
          App.setupSessionMonitoring(sessionTimeout);
        }
      } else {
        App.showToast(this._t('t_setting_toast_runtime_error', 'Error al guardar los ajustes de memoria'), 'danger');
      }
    } catch (e) {
      App.showToast(e.message, 'danger');
    }
  },

  escapeHtml(str) {
    return window.escapeHtml ? window.escapeHtml(str) : String(str || '');
  },

  _canManageMembers() {
    const ctx = window.__DOCKRAFT_CTX__;
    if (!ctx || !ctx.multi_user) return false;
    if (ctx.user && ctx.user.role === 'admin') return true;
    const role = ctx.active_instance && ctx.active_instance.access_role;
    return role === 'owner' || role === 'admin';
  },

  onToggleCreateMember() {
    const cb = document.getElementById('member-create-missing-cb');
    const box = document.getElementById('member-new-account-fields');
    if (box) box.style.display = (cb && cb.checked) ? 'block' : 'none';
  },

  applyMemberPreset(preset) {
    const modPerms = new Set(['console', 'power', 'players']);
    document.querySelectorAll('.member-perm-cb').forEach(cb => {
      cb.checked = preset === 'coadmin' ? true : modPerms.has(cb.value);
    });
  },

  resetMemberForm() {
    const idEl = document.getElementById('member-edit-user-id');
    const userEl = document.getElementById('member-username-input');
    const cb = document.getElementById('member-create-missing-cb');
    const pwdEl = document.getElementById('member-password-input');
    const fnEl = document.getElementById('member-fullname-input');
    const cancelBtn = document.getElementById('member-cancel-edit-btn');
    if (idEl) idEl.value = '';
    if (userEl) { userEl.value = ''; userEl.disabled = false; }
    if (cb) { cb.checked = false; cb.disabled = false; }
    if (pwdEl) pwdEl.value = '';
    if (fnEl) fnEl.value = '';
    if (cancelBtn) cancelBtn.style.display = 'none';
    this.onToggleCreateMember();
    this.applyMemberPreset('mod');
  },

  async loadMembers() {
    const card = document.getElementById('settings-members-card');
    if (!this._canManageMembers()) {
      if (card) card.classList.add('d-none');
      return;
    }
    if (card) card.classList.remove('d-none');
    const listEl = document.getElementById('settings-members-list');
    if (!listEl) return;
    try {
      const res = await fetch('/api/server/members');
      if (!res.ok) return;
      const data = await res.json();
      const members = Array.isArray(data.members) ? data.members : [];
      this._membersList = members;
      if (!members.length) {
        listEl.innerHTML = `<div style="font-size:0.82rem; color:var(--text-dim);">${this.escapeHtml(this._t('settings_members_empty', 'No hay sub-usuarios asignados a este servidor.'))}</div>`;
        return;
      }
      listEl.innerHTML = members.map(m => {
        const badges = (m.permissions || []).map(p => `<span class="badge" style="background:rgba(60,163,116,0.14); border:1px solid rgba(60,163,116,0.35); color:#7ee787; font-size:0.72rem;">${this.escapeHtml(this._t('perm_' + p, p))}</span>`).join(' ');
        return `<div style="padding:10px 12px; background:rgba(22,27,34,0.65); border:1px solid var(--border-color); border-radius:8px; display:flex; justify-content:space-between; align-items:flex-start; gap:10px;">
          <div style="min-width:0;">
            <div style="font-weight:600; font-size:0.88rem; color:#f0f6fc;">@${this.escapeHtml(m.username)}</div>
            <div style="display:flex; flex-wrap:wrap; gap:4px; margin-top:6px;">${badges}</div>
          </div>
          <div style="display:flex; gap:6px; flex-shrink:0;">
            <button type="button" class="btn btn-outline btn-xs" onclick="Settings.editMember(${Number(m.user_id)})">${this.escapeHtml(this._t('admin_btn_edit', 'Editar'))}</button>
            <button type="button" class="btn btn-danger btn-xs" onclick="Settings.removeMember(${Number(m.user_id)}, '${this.escapeHtml(m.username)}')">${this.escapeHtml(this._t('admin_btn_delete', 'Quitar'))}</button>
          </div>
        </div>`;
      }).join('');
    } catch (e) {
      console.warn('Error loading members:', e);
    }
  },

  editMember(userId) {
    const m = (this._membersList || []).find(x => Number(x.user_id) === Number(userId));
    if (!m) return;
    const idEl = document.getElementById('member-edit-user-id');
    const userEl = document.getElementById('member-username-input');
    const cb = document.getElementById('member-create-missing-cb');
    const cancelBtn = document.getElementById('member-cancel-edit-btn');
    if (idEl) idEl.value = String(m.user_id);
    if (userEl) { userEl.value = m.username; userEl.disabled = true; }
    if (cb) { cb.checked = false; cb.disabled = true; }
    this.onToggleCreateMember();
    const granted = new Set(m.permissions || []);
    document.querySelectorAll('.member-perm-cb').forEach(el => { el.checked = granted.has(el.value); });
    if (cancelBtn) cancelBtn.style.display = 'inline-flex';
  },

  async saveMember() {
    const editId = document.getElementById('member-edit-user-id')?.value.trim();
    const username = document.getElementById('member-username-input')?.value.trim() || '';
    const createMissing = Boolean(document.getElementById('member-create-missing-cb')?.checked);
    const password = document.getElementById('member-password-input')?.value || '';
    const fullName = document.getElementById('member-fullname-input')?.value.trim() || '';
    const perms = Array.from(document.querySelectorAll('.member-perm-cb:checked')).map(cb => cb.value);

    if (!perms.length) {
      App.showToast(this._t('settings_members_need_perm', 'Selecciona al menos un permiso.'), 'warning');
      return;
    }
    try {
      let res;
      if (editId) {
        res = await fetch(`/api/server/members/${encodeURIComponent(editId)}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ permissions: perms })
        });
      } else {
        if (!username) {
          App.showToast(this._t('settings_members_need_user', 'Ingresa el nombre de usuario.'), 'warning');
          return;
        }
        res = await fetch('/api/server/members', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            username,
            permissions: perms,
            create_if_missing: createMissing,
            password: createMissing ? password : null,
            full_name: createMissing ? fullName : ''
          })
        });
      }
      await window.readApiJson(res, this._t('settings_members_save_err', 'Error al guardar sub-usuario'));
      App.showToast(this._t('settings_members_saved', 'Sub-usuario guardado correctamente.'), 'success');
      this.resetMemberForm();
      await this.loadMembers();
    } catch (e) {
      App.showToast(e.message, 'danger');
    }
  },

  async removeMember(userId, username) {
    try {
      const res = await fetch(`/api/server/members/${encodeURIComponent(userId)}`, { method: 'DELETE' });
      await window.readApiJson(res, this._t('settings_members_del_err', 'Error al quitar sub-usuario'));
      App.showToast(this._tf('settings_members_deleted', [username], `Acceso revocado para @${username}.`), 'success');
      await this.loadMembers();
    } catch (e) {
      App.showToast(e.message, 'danger');
    }
  },

  async loadGuidedConfig() {
    const wizCard = document.getElementById('card-velocity-wizard');
    const cfgCard = document.getElementById('card-guided-config');
    const velPane = document.getElementById('guided-velocity-pane');
    const javaPane = document.getElementById('guided-java-pane');
    const subtitleEl = document.getElementById('guided-cfg-subtitle');
    if (!cfgCard) return;

    if (!this.serverStatus || !this.serverStatus.is_installed) {
      if (wizCard) wizCard.classList.add('d-none');
      cfgCard.classList.add('d-none');
      return;
    }

    try {
      const res = await fetch('/api/server/guided-config', { cache: 'no-store' });
      if (!res.ok) return;
      const data = await res.json();
      this._guidedConfigState = data;

      const isVel = Boolean(data.is_velocity);
      const isPaperFamily = Boolean(data.is_paper_family);

      if (!isVel && !isPaperFamily) {
        if (wizCard) wizCard.classList.add('d-none');
        cfgCard.classList.add('d-none');
        return;
      }

      cfgCard.classList.remove('d-none');
      const setVal = (id, val) => { const el = document.getElementById(id); if (el) el.value = val; };
      const setChk = (id, val) => { const el = document.getElementById(id); if (el) el.checked = Boolean(val); };

      if (isVel) {
        if (subtitleEl) {
          subtitleEl.textContent = this._t(
            'guided_cfg_desc_velocity',
            'Ajusta opciones clave de velocity.toml sin editar archivos manualmente.'
          );
        }
        if (velPane) velPane.style.display = 'block';
        if (javaPane) javaPane.style.display = 'none';
        const v = data.velocity || {};
        setVal('g-vel-motd', v.motd || '');
        setVal('g-vel-max-players', v.show_max_players != null ? v.show_max_players : 500);
        setVal('g-vel-forwarding', v.forwarding_mode || 'modern');
        setVal('g-vel-compression', v.compression_threshold != null ? v.compression_threshold : 256);
        setChk('g-vel-online-mode', v.online_mode !== false);
        const sumEl = document.getElementById('g-vel-servers-summary');
        if (sumEl) {
          const entries = Object.entries(v.servers || {});
          sumEl.textContent = entries.length
            ? `${this._t('guided_vel_linked_lbl', 'Servidores en velocity.toml')}: ${entries.map(([k, addr]) => `${k} (${addr})`).join(' · ')}`
            : this._t('guided_vel_no_linked', 'Aún no hay servidores enlazados en [servers]. Usa el asistente superior para enlazarlos.');
        }

        if (wizCard) {
          wizCard.classList.remove('d-none');
          const listEl = document.getElementById('vel-link-backends-list');
          const linkable = Array.isArray(data.linkable_instances) ? data.linkable_instances : [];
          if (listEl) {
            if (!linkable.length) {
              listEl.innerHTML = `<div class="field-hint">${this.escapeHtml(this._t('vel_wizard_empty', 'No hay otros servidores Java en el Hub disponibles para enlazar.'))}</div>`;
            } else {
              const linkedAddrs = new Set(Object.values(v.servers || {}));
              listEl.innerHTML = linkable.map((inst) => {
                const isLinked = linkedAddrs.has(`127.0.0.1:${inst.mc_port}`);
                return `<div style="display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:8px; padding:8px 10px; background:rgba(255,255,255,0.03); border:1px solid var(--border-color); border-radius:6px;">
                  <label style="display:flex; align-items:center; gap:8px; cursor:pointer; font-size:0.84rem; flex:1 1 180px;">
                    <input type="checkbox" class="vel-link-cb" value="${this.escapeHtml(inst.id)}" ${isLinked ? 'checked' : ''}>
                    <span><strong>${this.escapeHtml(inst.name)}</strong> <span style="color:var(--text-muted); font-family:var(--font-mono);">:${Number(inst.mc_port)}</span></span>
                  </label>
                  <input type="text" class="form-input vel-link-alias" data-inst-id="${this.escapeHtml(inst.id)}" value="${this.escapeHtml(inst.alias)}" placeholder="alias" style="width:140px; padding:4px 8px; font-size:0.8rem;">
                </div>`;
              }).join('');
            }
          }
        }
      } else {
        if (subtitleEl) {
          subtitleEl.textContent = this._t(
            'guided_cfg_desc_paper',
            'Ajusta opciones clave de config/paper-global.yml y spigot.yml sin editar archivos manualmente.'
          );
        }
        if (wizCard) wizCard.classList.add('d-none');
        if (velPane) velPane.style.display = 'none';
        if (javaPane) javaPane.style.display = 'block';
        const pg = data.paper_global || {};
        setChk('g-paper-vel-enabled', pg.velocity_enabled);
        setChk('g-paper-vel-online', pg.velocity_online_mode !== false);
        setChk('g-paper-piston-dup', pg.allow_piston_duplication);
        setChk('g-paper-bedrock-break', pg.allow_permanent_block_break);
        setVal('g-paper-vel-secret', pg.velocity_secret || '');

        const sp = data.spigot || {};
        setChk('g-spigot-bungee', sp.bungeecord);
        setChk('g-spigot-restart', sp.restart_on_crash);
        setVal('g-spigot-timeout', sp.timeout_time != null ? sp.timeout_time : 60);
        setVal('g-spigot-mob-range', sp.mob_spawn_range != null ? sp.mob_spawn_range : 8);
        setVal('g-spigot-merge-item', sp.merge_radius_item != null ? sp.merge_radius_item : 2.5);
        setVal('g-spigot-merge-exp', sp.merge_radius_exp != null ? sp.merge_radius_exp : 3.0);
        setVal('g-spigot-act-animals', sp.activation_animals != null ? sp.activation_animals : 32);
        setVal('g-spigot-act-monsters', sp.activation_monsters != null ? sp.activation_monsters : 32);
      }
    } catch (e) {
      console.warn('Error loading guided config:', e);
    }
  },

  async saveGuidedConfig() {
    const st = this._guidedConfigState || {};
    const btn = document.getElementById('btn-guided-cfg-save');
    if (btn) btn.disabled = true;
    try {
      let payload = {};
      if (st.is_velocity) {
        payload = {
          velocity: {
            motd: document.getElementById('g-vel-motd')?.value || '',
            show_max_players: Number(document.getElementById('g-vel-max-players')?.value || 500),
            forwarding_mode: document.getElementById('g-vel-forwarding')?.value || 'modern',
            compression_threshold: Number(document.getElementById('g-vel-compression')?.value || 256),
            online_mode: Boolean(document.getElementById('g-vel-online-mode')?.checked)
          }
        };
      } else {
        payload = {
          paper_global: {
            velocity_enabled: Boolean(document.getElementById('g-paper-vel-enabled')?.checked),
            velocity_online_mode: Boolean(document.getElementById('g-paper-vel-online')?.checked),
            allow_piston_duplication: Boolean(document.getElementById('g-paper-piston-dup')?.checked),
            allow_permanent_block_break: Boolean(document.getElementById('g-paper-bedrock-break')?.checked),
            velocity_secret: document.getElementById('g-paper-vel-secret')?.value || ''
          },
          spigot: {
            bungeecord: Boolean(document.getElementById('g-spigot-bungee')?.checked),
            restart_on_crash: Boolean(document.getElementById('g-spigot-restart')?.checked),
            timeout_time: Number(document.getElementById('g-spigot-timeout')?.value || 60),
            mob_spawn_range: Number(document.getElementById('g-spigot-mob-range')?.value || 8),
            merge_radius_item: Number(document.getElementById('g-spigot-merge-item')?.value || 2.5),
            merge_radius_exp: Number(document.getElementById('g-spigot-merge-exp')?.value || 3.0),
            activation_animals: Number(document.getElementById('g-spigot-act-animals')?.value || 32),
            activation_monsters: Number(document.getElementById('g-spigot-act-monsters')?.value || 32)
          }
        };
      }
      const res = await fetch('/api/server/guided-config', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      await window.readApiJson(res, 'Error guardando configuración guiada');
      App.showToast(this._t('guided_cfg_saved_ok', 'Configuración guiada guardada. Reinicia el servidor para aplicar.'), 'success');
      await this.loadGuidedConfig();
    } catch (e) {
      App.showToast(e.message || 'Error', 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  async linkVelocityServers() {
    const checked = Array.from(document.querySelectorAll('.vel-link-cb:checked'));
    if (!checked.length) {
      App.showToast(this._t('vel_wizard_select_one', 'Selecciona al menos un servidor para enlazar.'), 'warning');
      return;
    }
    const backends = checked.map((cb) => {
      const aliasEl = document.querySelector(`.vel-link-alias[data-inst-id="${CSS.escape(cb.value)}"]`);
      return { instance_id: cb.value, alias: aliasEl ? aliasEl.value.trim() : '' };
    });
    const forwarding_mode = document.getElementById('vel-link-mode')?.value || 'modern';
    const regenerate_secret = Boolean(document.getElementById('vel-link-regen-secret')?.checked);
    const btn = document.getElementById('btn-vel-link-submit');
    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/server/velocity/link', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ backends, forwarding_mode, regenerate_secret })
      });
      const data = await window.readApiJson(res, 'Error enlazando Velocity');
      const count = Array.isArray(data.linked) ? data.linked.length : backends.length;
      App.showToast(
        this._tf('vel_wizard_linked_ok', [count], `Velocity enlazado con ${count} servidor(es). Reinicia Velocity y los backends.`),
        'success'
      );
      const regenEl = document.getElementById('vel-link-regen-secret');
      if (regenEl) regenEl.checked = false;
      await this.loadGuidedConfig();
    } catch (e) {
      App.showToast(e.message || 'Error', 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  }
};

window.Settings = Settings;
