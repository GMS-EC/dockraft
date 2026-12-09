// Dockraft Console & Controls Script
const Console = {
  socket: null,
  history: [],
  historyIndex: -1,
  maxLogs: 1500,
  reconnectDelay: 2000,
  _reconnectTimer: null,
  _wsPingInterval: null,
  _lastWsMessageAt: 0,
  _consecutiveCloseCount: 0,
  _pausedInBackground: false,
  _hasConnectedOnce: false,
  followEnabled: true,
  userScrolledAway: false,
  onlinePlayerNames: [],
  knownPlayerNames: [],
  customCommands: [],
  serverType: 'paper',
  _acMatches: [],
  _acIndex: -1,
  _acCycling: false,
  _acCycleBase: '',
  _acCyclePrefix: '',

  _t(key, fallback) {
    if (typeof I18n !== 'undefined' && I18n.t) return I18n.t(key, fallback);
    return (fallback !== undefined ? fallback : key);
  },

  _fmt(key, args, fallback) {
    if (typeof I18n !== 'undefined' && I18n.fmt) return I18n.fmt(key, args || [], fallback);
    let text = (fallback !== undefined ? fallback : key);
    (args || []).forEach((value, i) => {
      text = String(text).split(`{${i}}`).join(value);
    });
    return text;
  },

  init() {
    if (this._initialized) return;
    this._initialized = true;
    if (typeof App !== 'undefined' && App.viewMode === 'hub') {
      return;
    }
    // Consume pre-hydrated state immediately to prevent any flash or delay
    if (window.__INITIAL_STATS__) {
      this.updateStatusUI(window.__INITIAL_STATS__.status);
      this.updateStatsUI(window.__INITIAL_STATS__);
      this.checkInstalled(window.__INITIAL_STATS__);
    }

    this.setupWebSocket();
    this.setupEvents();
    this.setupAutoScroll();
    this.pollStatus();
    this.loadCommandSuggestions();

    window.addEventListener('dockraft:language_changed', () => {
      if (this.lastStats) this.updateStatsUI(this.lastStats);
      if (this.lastTps !== undefined && this.lastTps !== null) {
        this.updateTpsUI(this.lastTps);
      } else {
        this.updateTpsUI(null);
      }
      this.refreshCrashAlert();
      this.updateAutoScrollToggle();
    });

    window.addEventListener('dockraft:session_refreshed', () => {
      if (!document.hidden && (!this.socket || this.socket.readyState !== WebSocket.OPEN)) {
        this.setupWebSocket(true);
      }
    });
  },

  setupAutoScroll() {
    const body = document.getElementById('terminal-content');
    const toggle = document.getElementById('btn-auto-scroll');
    const jump = document.getElementById('terminal-jump-bottom');

    if (body) body.addEventListener('scroll', () => this.handleTerminalScroll(), { passive: true });
    if (jump) jump.addEventListener('click', () => this.jumpToBottom());

    this.followEnabled = true;
    this.userScrolledAway = false;
    this.updateAutoScrollToggle();
    if (toggle) {
      toggle.addEventListener('click', () => {
        this.followEnabled = !this.followEnabled;
        this.updateAutoScrollToggle();
        if (this.followEnabled) this.jumpToBottom();
      });
    }
  },

  updateAutoScrollToggle() {
    const toggle = document.getElementById('btn-auto-scroll');
    const dot = document.getElementById('btn-auto-scroll-dot');
    const onTitle = (typeof I18n !== 'undefined' && I18n.t)
      ? I18n.t(this.followEnabled ? 'console_autoscroll_on' : 'console_autoscroll_off')
      : (this.followEnabled ? 'Auto-scroll activado: haz clic para pausar' : 'Auto-scroll pausado: haz clic para activar');
    if (toggle) {
      toggle.style.borderColor = this.followEnabled ? '#2ea043' : '#30363d';
      toggle.style.color = this.followEnabled ? '#3fb950' : '#8b949e';
      toggle.title = onTitle;
    }
    if (dot) dot.style.background = this.followEnabled ? '#3fb950' : '#6e7681';
  },

  handleTerminalScroll() {
    const body = document.getElementById('terminal-content');
    if (!body) return;
    const nearBottom = (body.scrollHeight - body.scrollTop - body.clientHeight) < 48;
    this.userScrolledAway = !nearBottom;
    const jump = document.getElementById('terminal-jump-bottom');
    if (jump) jump.style.display = nearBottom ? 'none' : 'flex';
  },

  jumpToBottom() {
    const body = document.getElementById('terminal-content');
    if (!body) return;
    body.scrollTop = body.scrollHeight;
    this.userScrolledAway = false;
    const jump = document.getElementById('terminal-jump-bottom');
    if (jump) jump.style.display = 'none';
  },

  _clearWsTimers() {
    if (this._reconnectTimer) {
      clearTimeout(this._reconnectTimer);
      this._reconnectTimer = null;
    }
    if (this._wsPingInterval) {
      clearInterval(this._wsPingInterval);
      this._wsPingInterval = null;
    }
  },

  setupWebSocket(silentReconnect = false) {
    this._clearWsTimers();

    if (this.socket) {
      try {
        this.socket.onopen = null;
        this.socket.onmessage = null;
        this.socket.onclose = null;
        this.socket.onerror = null;
        if (this.socket.readyState === WebSocket.OPEN || this.socket.readyState === WebSocket.CONNECTING) {
          this.socket.close();
        }
      } catch (e) {}
      this.socket = null;
    }

    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const instParam = (typeof App !== 'undefined' && App.activeInstanceId && App.activeInstanceId !== 'default')
      ? `?instance=${encodeURIComponent(App.activeInstanceId)}`
      : '';
    const wsUrl = `${protocol}//${window.location.host}/ws/console${instParam}`;

    const ws = new WebSocket(wsUrl);
    this.socket = ws;

    ws.onopen = () => {
      if (this.socket !== ws) return;
      this.reconnectDelay = 2000;
      this._consecutiveCloseCount = 0;
      this._pausedInBackground = false;
      this._lastWsMessageAt = Date.now();
      const firstOpen = !this._hasConnectedOnce;
      this._hasConnectedOnce = true;

      if (firstOpen && !silentReconnect) {
        this.appendTerminalLine(this._t('t_console_ws_connected', '[Dockraft] Connected to live server console stream.'));
      }

      if (this._wsPingInterval) clearInterval(this._wsPingInterval);
      this._wsPingInterval = setInterval(() => {
        if (this.socket !== ws || ws.readyState !== WebSocket.OPEN) return;
        try {
          ws.send(JSON.stringify({ type: 'ping' }));
        } catch (e) {}
      }, 25000);
    };

    ws.onmessage = (event) => {
      if (this.socket !== ws) return;
      this._lastWsMessageAt = Date.now();
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'pong') {
          return;
        }
        if (msg.type === 'init') {
          this.updateStatusUI(msg.status);
          const body = document.getElementById('terminal-content');
          if (body) body.innerHTML = '';
          (msg.history || []).forEach(line => this.appendTerminalLine(line));
        } else if (msg.type === 'log') {
          this.appendTerminalLine(msg.data);
        } else if (msg.type === 'status') {
          this.updateStatusUI(msg.status);
          if (msg.status === 'OFFLINE') {
            this.updateTpsUI(null);
          }
        } else if (msg.type === 'eula_required') {
          App.openEulaModal();
        } else if (msg.type === 'crash_diagnostics') {
          this.showCrashAlert(msg.data);
        } else if (msg.type === 'tps') {
          this.updateTpsUI(msg.data);
        } else if (msg.type === 'stats') {
          this.updateStatsUI(msg.data);
          this.checkInstalled(msg.data);
          if (msg.data) {
            if (Array.isArray(msg.data.online_player_names)) {
              this.onlinePlayerNames = msg.data.online_player_names;
            }
            if (msg.data.server_type) {
              this.serverType = String(msg.data.server_type).toLowerCase();
            }
          }
          if (msg.data && msg.data.tps) {
            this.updateTpsUI(msg.data.tps);
          }
        }
      } catch (e) {
        console.error("Error parsing WS message:", e);
      }
    };

    ws.onclose = (event) => {
      if (this.socket !== ws) return;
      this._clearWsTimers();
      this.socket = null;

      if (event && (event.code === 4001 || event.code === 4003)) {
        // Confirm actual session validity before forcing logout (prevents self-logout on rotated/multi-tab cookies)
        fetch('/api/auth/status', { cache: 'no-store' })
          .then((res) => {
            if (res && res.ok) {
              this._reconnectTimer = setTimeout(() => this.setupWebSocket(true), 400);
              return;
            }
            if (typeof App !== 'undefined' && App.handleSessionExpired) {
              App.handleSessionExpired({ skipLogout: true });
            } else {
              window.location.href = '/login?expired=1';
            }
          })
          .catch(() => {
            this._reconnectTimer = setTimeout(() => this.setupWebSocket(true), 1500);
          });
        return;
      }

      // When browser suspends a background tab (e.g. watching YouTube), wait cleanly until tab focus returns.
      if (document.hidden) {
        this._pausedInBackground = true;
        return;
      }

      this._consecutiveCloseCount += 1;
      if (this._consecutiveCloseCount === 1) {
        this._reconnectTimer = setTimeout(() => this.setupWebSocket(true), 800);
        return;
      }

      const lostMsg = this._t('console_reconnecting', '[Dockraft] Connection to console lost. Reconnecting...');
      this.appendTerminalLine(lostMsg);
      const delay = this.reconnectDelay;
      this.reconnectDelay = Math.min(30000, this.reconnectDelay * 2);
      this._reconnectTimer = setTimeout(() => this.setupWebSocket(true), delay);
    };
  },

  setupEvents() {
    const input = document.getElementById('terminal-cmd-input');
    if (input) {
      input.addEventListener('input', () => {
        this._acCycling = false;
        this.historyIndex = -1;
        this.updateAutocompleteUI();
      });

      input.addEventListener('keydown', (e) => {
        if (e.key === 'Tab') {
          e.preventDefault();
          this.handleAutocompleteTab(e.shiftKey);
        } else if (e.key === 'Escape') {
          if (this._acMatches.length > 0) {
            e.preventDefault();
            this.hideAutocomplete();
          }
        } else if (e.key === 'Enter') {
          this.hideAutocomplete();
          this.sendCurrentCommand();
        } else if (e.key === 'ArrowUp') {
          if (this._acMatches.length > 0 && this.historyIndex === -1 && input.value.trim() !== '') {
            e.preventDefault();
            this._acIndex = (this._acIndex <= 0) ? this._acMatches.length - 1 : this._acIndex - 1;
            this._acArrowSelected = true;
            this._renderAutocompleteBox();
            return;
          }
          e.preventDefault();
          this.hideAutocomplete();
          if (this.history.length > 0) {
            if (this.historyIndex === -1) this.historyIndex = this.history.length - 1;
            else if (this.historyIndex > 0) this.historyIndex--;
            input.value = this.history[this.historyIndex] || '';
          }
        } else if (e.key === 'ArrowDown') {
          if (this._acMatches.length > 0 && this.historyIndex === -1 && input.value.trim() !== '') {
            e.preventDefault();
            this._acIndex = (this._acIndex + 1) % this._acMatches.length;
            this._acArrowSelected = true;
            this._renderAutocompleteBox();
            return;
          }
          e.preventDefault();
          this.hideAutocomplete();
          if (this.historyIndex !== -1) {
            if (this.historyIndex < this.history.length - 1) {
              this.historyIndex++;
              input.value = this.history[this.historyIndex];
            } else {
              this.historyIndex = -1;
              input.value = '';
            }
          }
        }
      });

      document.addEventListener('click', (e) => {
        if (!e.target.closest('.terminal-input-bar')) {
          this.hideAutocomplete();
        }
      });
    }

    // Button controls
    const btnStart = document.getElementById('btn-start');
    const btnStop = document.getElementById('btn-stop');
    const btnRestart = document.getElementById('btn-restart');
    const btnKill = document.getElementById('btn-kill');

    if (btnStart) btnStart.addEventListener('click', () => this.serverAction('start'));
    if (btnStop) btnStop.addEventListener('click', () => this.serverAction('stop'));
    if (btnRestart) btnRestart.addEventListener('click', () => this.serverAction('restart'));
    if (btnKill) btnKill.addEventListener('click', async () => {
      const ok = await App.confirm({
        title: this._t('t_console_kill_confirm_title', 'Forzar Apagado Inmediato (Kill)'),
        message: this._t('t_console_kill_confirm_msg', '¿Confirmas forzar el apagado inmediato (Kill) del servidor?\n\nSe terminará cualquier proceso de Minecraft activo inmediatamente y se liberarán los bloqueos de disco.'),
        confirmText: this._t('t_console_kill_confirm_btn', 'Forzar Apagado'),
        danger: true
      });
      if (ok) {
        this.serverAction('kill');
      }
    });

    // Clear console button
    const btnClear = document.getElementById('btn-clear-console');
    if (btnClear) {
      btnClear.addEventListener('click', () => {
        const body = document.getElementById('terminal-content');
        if (body) body.innerHTML = '';
      });
    }

    // Resume live WebSocket seamlessly when switching back from another browser tab or waking up
    const resumeConsoleConnection = () => {
      if (document.hidden) return;
      this.reconnectDelay = 2000;
      this._consecutiveCloseCount = 0;
      this.pollStatus();
      const ws = this.socket;
      const isStale = this._lastWsMessageAt && (Date.now() - this._lastWsMessageAt > 12000);
      if (this._pausedInBackground || !ws || ws.readyState === WebSocket.CLOSED || ws.readyState === WebSocket.CLOSING || isStale) {
        this._pausedInBackground = false;
        this.setupWebSocket(true);
      }
    };

    document.addEventListener('visibilitychange', resumeConsoleConnection);
    window.addEventListener('focus', resumeConsoleConnection);
    window.addEventListener('online', resumeConsoleConnection);
  },

  sendCurrentCommand() {
    const input = document.getElementById('terminal-cmd-input');
    if (!input) return;
    const cmd = input.value.trim();
    if (!cmd) return;

    this.hideAutocomplete();
    this.sendCommand(cmd);
    const head = cmd.split(/\s+/)[0].replace(/^\/+/, '');
    if (head && !this.customCommands.includes(head)) {
      this.customCommands.push(head);
    }
    this.history.push(cmd);
    // Bound the in-memory command history of long-lived panel sessions.
    if (this.history.length > 100) this.history.shift();
    this.historyIndex = -1;
    input.value = '';
  },

  async loadCommandSuggestions() {
    try {
      const res = await fetch('/api/server/commands', { cache: 'no-store' });
      if (!res.ok) return;
      const data = await res.json();
      if (data.server_type) this.serverType = String(data.server_type).toLowerCase();
      if (Array.isArray(data.online_players)) this.onlinePlayerNames = data.online_players;
      if (Array.isArray(data.known_players)) this.knownPlayerNames = data.known_players;
      if (Array.isArray(data.custom_commands)) this.customCommands = data.custom_commands;
    } catch (_) {}
  },

  _getCommandCatalog() {
    const st = (this.serverType || 'paper').toLowerCase();
    if (st === 'velocity') {
      return [
        { cmd: 'velocity', hint: 'velocity <info|plugins|reload|dump>', args: [['info', 'plugins', 'reload', 'dump']] },
        { cmd: 'glist', hint: 'glist [all]', args: [['all']] },
        { cmd: 'server', hint: 'server [nombre]', args: [] },
        { cmd: 'send', hint: 'send <jugador|all> <servidor>', args: [['all', '@player']] },
        { cmd: 'alert', hint: 'alert <mensaje>', args: [] },
        { cmd: 'plugins', hint: 'Lista de plugins en Velocity', args: [] },
        { cmd: 'shutdown', hint: 'Detener proxy Velocity limpiamente', args: [] },
        { cmd: 'end', hint: 'Detener proxy Velocity', args: [] }
      ];
    }

    const GAMERULES = [
      'keepInventory', 'doDaylightCycle', 'doWeatherCycle', 'mobGriefing', 'pvp',
      'doMobSpawning', 'doFireTick', 'fallDamage', 'fireDamage', 'drowningDamage',
      'naturalRegeneration', 'playersSleepingPercentage', 'showDeathMessages',
      'announceAdvancements', 'doInsomnia', 'forgiveDeadPlayers', 'universalAnger',
      'commandBlockOutput', 'sendCommandFeedback', 'randomTickSpeed', 'spawnRadius',
      'doImmediateRespawn', 'reducedDebugInfo', 'spectatorsGenerateChunks'
    ];
    const EFFECTS = [
      'minecraft:speed', 'minecraft:slowness', 'minecraft:haste', 'minecraft:strength',
      'minecraft:instant_health', 'minecraft:regeneration', 'minecraft:resistance',
      'minecraft:fire_resistance', 'minecraft:water_breathing', 'minecraft:invisibility',
      'minecraft:night_vision', 'minecraft:health_boost', 'minecraft:absorption',
      'minecraft:saturation', 'minecraft:glowing', 'minecraft:slow_falling',
      'minecraft:hero_of_the_village', 'minecraft:conduit_power'
    ];
    const ITEMS = [
      'minecraft:diamond', 'minecraft:netherite_ingot', 'minecraft:iron_ingot',
      'minecraft:gold_ingot', 'minecraft:emerald', 'minecraft:golden_apple',
      'minecraft:enchanted_golden_apple', 'minecraft:totem_of_undying', 'minecraft:elytra',
      'minecraft:firework_rocket', 'minecraft:cooked_beef', 'minecraft:torch',
      'minecraft:ender_pearl', 'minecraft:obsidian', 'minecraft:shulker_box',
      'minecraft:command_block', 'minecraft:experience_bottle'
    ];

    if (st === 'bedrock') {
      return [
        { cmd: 'allowlist', hint: 'allowlist <add|remove|list|on|off|reload> [jugador]', args: [['add', 'remove', 'list', 'on', 'off', 'reload'], ['@player']] },
        { cmd: 'gamemode', hint: 'gamemode <survival|creative|adventure|default> [jugador]', args: [['survival', 'creative', 'adventure', 'spectator'], ['@player']] },
        { cmd: 'difficulty', hint: 'difficulty <peaceful|easy|normal|hard>', args: [['peaceful', 'easy', 'normal', 'hard']] },
        { cmd: 'time', hint: 'time <set|add|query> <day|noon|sunset|night|midnight>', args: [['set', 'add', 'query'], ['day', 'noon', 'sunset', 'night', 'midnight', 'sunrise']] },
        { cmd: 'weather', hint: 'weather <clear|rain|thunder>', args: [['clear', 'rain', 'thunder']] },
        { cmd: 'gamerule', hint: 'gamerule <regla> <true|false>', args: [GAMERULES, ['true', 'false']] },
        { cmd: 'tp', hint: 'tp <jugador> <destino>', args: [['@player'], ['@player']] },
        { cmd: 'give', hint: 'give <jugador> <objeto> [cantidad]', args: [['@player'], ITEMS] },
        { cmd: 'kick', hint: 'kick <jugador> [motivo]', args: [['@player']] },
        { cmd: 'op', hint: 'op <jugador>', args: [['@player']] },
        { cmd: 'deop', hint: 'deop <jugador>', args: [['@player']] },
        { cmd: 'list', hint: 'Mostrar jugadores conectados', args: [] },
        { cmd: 'say', hint: 'say <mensaje>', args: [] },
        { cmd: 'tell', hint: 'tell <jugador> <mensaje>', args: [['@player']] },
        { cmd: 'effect', hint: 'effect <jugador> <efecto|clear>', args: [['@player'], ['clear', ...EFFECTS]] },
        { cmd: 'xp', hint: 'xp <cantidad> [jugador]', args: [[], ['@player']] },
        { cmd: 'kill', hint: 'kill [jugador|objetivo]', args: [['@player']] },
        { cmd: 'clear', hint: 'clear [jugador]', args: [['@player']] },
        { cmd: 'setworldspawn', hint: 'setworldspawn [x y z]', args: [] },
        { cmd: 'spawnpoint', hint: 'spawnpoint [jugador]', args: [['@player']] },
        { cmd: 'save', hint: 'save <hold|query|resume>', args: [['hold', 'query', 'resume']] },
        { cmd: 'changesetting', hint: 'changesetting <allow-cheats|difficulty> <valor>', args: [['allow-cheats', 'difficulty'], ['true', 'false', 'peaceful', 'easy', 'normal', 'hard']] },
        { cmd: 'permission', hint: 'permission <list|reload>', args: [['list', 'reload']] },
        { cmd: 'stop', hint: 'Detener servidor Bedrock', args: [] },
        { cmd: 'help', hint: 'Mostrar ayuda de comandos', args: [] }
      ];
    }

    const baseJava = [
      { cmd: 'gamemode', hint: 'gamemode <survival|creative|adventure|spectator> [jugador]', args: [['survival', 'creative', 'adventure', 'spectator'], ['@player']] },
      { cmd: 'defaultgamemode', hint: 'defaultgamemode <survival|creative|adventure|spectator>', args: [['survival', 'creative', 'adventure', 'spectator']] },
      { cmd: 'difficulty', hint: 'difficulty <peaceful|easy|normal|hard>', args: [['peaceful', 'easy', 'normal', 'hard']] },
      { cmd: 'time', hint: 'time <set|add|query> <day|noon|sunset|night|midnight>', args: [['set', 'add', 'query'], ['day', 'noon', 'sunset', 'night', 'midnight', 'sunrise', 'daytime', 'gametime']] },
      { cmd: 'weather', hint: 'weather <clear|rain|thunder> [duración]', args: [['clear', 'rain', 'thunder']] },
      { cmd: 'gamerule', hint: 'gamerule <regla> <true|false>', args: [GAMERULES, ['true', 'false']] },
      { cmd: 'tp', hint: 'tp <jugador> <destino>', args: [['@player'], ['@player']] },
      { cmd: 'teleport', hint: 'teleport <jugador> <destino>', args: [['@player'], ['@player']] },
      { cmd: 'give', hint: 'give <jugador> <objeto> [cantidad]', args: [['@player'], ITEMS] },
      { cmd: 'clear', hint: 'clear [jugador] [objeto]', args: [['@player'], ITEMS] },
      { cmd: 'effect', hint: 'effect <give|clear> <jugador> [efecto]', args: [['give', 'clear'], ['@player'], EFFECTS] },
      { cmd: 'enchant', hint: 'enchant <jugador> <encantamiento> [nivel]', args: [['@player']] },
      { cmd: 'xp', hint: 'xp <add|set|query> <jugador> [cantidad]', args: [['add', 'set', 'query'], ['@player']] },
      { cmd: 'experience', hint: 'experience <add|set|query> <jugador> [cantidad]', args: [['add', 'set', 'query'], ['@player']] },
      { cmd: 'op', hint: 'op <jugador>', args: [['@player']] },
      { cmd: 'deop', hint: 'deop <jugador>', args: [['@player']] },
      { cmd: 'whitelist', hint: 'whitelist <add|remove|list|on|off|reload> [jugador]', args: [['add', 'remove', 'list', 'on', 'off', 'reload'], ['@player']] },
      { cmd: 'kick', hint: 'kick <jugador> [motivo]', args: [['@player']] },
      { cmd: 'ban', hint: 'ban <jugador> [motivo]', args: [['@player']] },
      { cmd: 'ban-ip', hint: 'ban-ip <ip|jugador> [motivo]', args: [['@player']] },
      { cmd: 'banlist', hint: 'banlist [ips|players]', args: [['ips', 'players']] },
      { cmd: 'pardon', hint: 'pardon <jugador>', args: [['@player']] },
      { cmd: 'pardon-ip', hint: 'pardon-ip <ip>', args: [] },
      { cmd: 'say', hint: 'say <mensaje>', args: [] },
      { cmd: 'tell', hint: 'tell <jugador> <mensaje>', args: [['@player']] },
      { cmd: 'msg', hint: 'msg <jugador> <mensaje>', args: [['@player']] },
      { cmd: 'w', hint: 'w <jugador> <mensaje>', args: [['@player']] },
      { cmd: 'list', hint: 'list [uuids]', args: [['uuids']] },
      { cmd: 'kill', hint: 'kill [objetivo]', args: [['@player']] },
      { cmd: 'summon', hint: 'summon <entidad> [x y z]', args: [] },
      { cmd: 'locate', hint: 'locate <structure|biome|poi> <id>', args: [['structure', 'biome', 'poi']] },
      { cmd: 'setworldspawn', hint: 'setworldspawn [x y z]', args: [] },
      { cmd: 'spawnpoint', hint: 'spawnpoint [jugador] [x y z]', args: [['@player']] },
      { cmd: 'worldborder', hint: 'worldborder <set|add|center|get|warning> ...', args: [['set', 'add', 'center', 'get', 'warning', 'damage']] },
      { cmd: 'forceload', hint: 'forceload <add|remove|query>', args: [['add', 'remove', 'query']] },
      { cmd: 'datapack', hint: 'datapack <enable|disable|list>', args: [['enable', 'disable', 'list']] },
      { cmd: 'scoreboard', hint: 'scoreboard <objectives|players> ...', args: [['objectives', 'players']] },
      { cmd: 'team', hint: 'team <add|remove|join|leave|list|modify> ...', args: [['add', 'remove', 'join', 'leave', 'list', 'modify']] },
      { cmd: 'title', hint: 'title <jugador> <title|subtitle|actionbar|clear>', args: [['@player'], ['title', 'subtitle', 'actionbar', 'clear', 'reset']] },
      { cmd: 'advancement', hint: 'advancement <grant|revoke> <jugador> <everything|only>', args: [['grant', 'revoke'], ['@player'], ['everything', 'only', 'from', 'through', 'until']] },
      { cmd: 'tick', hint: 'tick <query|rate|freeze|unfreeze|step|sprint>', args: [['query', 'rate', 'freeze', 'unfreeze', 'step', 'sprint']] },
      { cmd: 'seed', hint: 'Muestra la semilla del mundo', args: [] },
      { cmd: 'save-all', hint: 'save-all [flush]', args: [['flush']] },
      { cmd: 'save-on', hint: 'Activa el autoguardado del mundo', args: [] },
      { cmd: 'save-off', hint: 'Pausa el autoguardado del mundo', args: [] },
      { cmd: 'reload', hint: 'Recarga datapacks / configuración', args: [] },
      { cmd: 'stop', hint: 'Guarda y detiene el servidor limpiamente', args: [] },
      { cmd: 'tps', hint: 'Muestra los TPS actuales del servidor', args: [] },
      { cmd: 'spark', hint: 'spark <tps|profiler|health|gc|tickmonitor>', args: [['tps', 'profiler', 'health', 'gc', 'tickmonitor']] },
      { cmd: 'plugins', hint: 'Lista los plugins instalados', args: [] },
      { cmd: 'version', hint: 'Muestra la versión del servidor', args: [] },
      { cmd: 'help', hint: 'help [comando]', args: [] }
    ];

    const seen = new Set(baseJava.map(c => c.cmd.toLowerCase()));
    const moddedPlayerArgCmds = new Set(['pokegive', 'pokeheal', 'pokeedit', 'givepokemon', 'pc', 'friendship', 'levelup', 'teach', 'heal', 'fly', 'god', 'tpa']);
    (this.customCommands || []).forEach((cname) => {
      const clean = String(cname || '').trim();
      if (!clean || seen.has(clean.toLowerCase())) return;
      seen.add(clean.toLowerCase());
      baseJava.push({
        cmd: clean,
        hint: moddedPlayerArgCmds.has(clean.toLowerCase()) ? `${clean} <jugador> ...` : 'Mod / Plugin',
        args: moddedPlayerArgCmds.has(clean.toLowerCase()) ? [['@player']] : []
      });
    });

    return baseJava;
  },

  _getPlayerCandidates() {
    const online = Array.isArray(this.onlinePlayerNames) ? this.onlinePlayerNames : [];
    const known = Array.isArray(this.knownPlayerNames) ? this.knownPlayerNames : [];
    const seen = new Set();
    const out = [];
    online.forEach(p => {
      if (p && !seen.has(p.toLowerCase())) {
        seen.add(p.toLowerCase());
        out.push({ value: p, hint: 'Online' });
      }
    });
    known.forEach(p => {
      if (p && !seen.has(p.toLowerCase())) {
        seen.add(p.toLowerCase());
        out.push({ value: p, hint: 'Jugador' });
      }
    });
    ['@a', '@p', '@r', '@s', '@e'].forEach(sel => {
      out.push({ value: sel, hint: 'Selector' });
    });
    return out;
  },

  _computeAutocomplete(rawValue) {
    const hasLeadingSlash = rawValue.startsWith('/');
    const stripped = hasLeadingSlash ? rawValue.slice(1) : rawValue;
    const trailingSpace = /\s$/.test(stripped);
    const parts = stripped.trim().length ? stripped.trim().split(/\s+/) : [];
    const catalog = this._getCommandCatalog();

    // Case 1: Completing command name (0 or 1 token with no trailing space)
    if (parts.length === 0 || (parts.length === 1 && !trailingSpace)) {
      const q = (parts[0] || '').toLowerCase();
      const prefix = hasLeadingSlash ? '/' : '';
      const matches = catalog
        .filter(item => !q || item.cmd.toLowerCase().startsWith(q))
        .sort((a, b) => a.cmd.localeCompare(b.cmd))
        .slice(0, 14)
        .map(item => ({
          insert: `${prefix}${item.cmd}${item.args && item.args.length ? ' ' : ''}`,
          display: `${prefix}${item.cmd}`,
          hint: item.hint || '',
          tokenValue: item.cmd
        }));
      return { basePrefix: prefix, matches };
    }

    // Case 2: Completing argument N of a known command
    const cmdName = parts[0].toLowerCase();
    const spec = catalog.find(item => item.cmd.toLowerCase() === cmdName);
    if (!spec || !spec.args || spec.args.length === 0) {
      return { basePrefix: '', matches: [] };
    }

    const argIdx = trailingSpace ? (parts.length - 1) : (parts.length - 2);
    if (argIdx < 0 || argIdx >= spec.args.length) {
      return { basePrefix: '', matches: [] };
    }

    const currentToken = trailingSpace ? '' : parts[parts.length - 1];
    const q = currentToken.toLowerCase();
    const baseTokens = trailingSpace ? parts : parts.slice(0, -1);
    const basePrefix = `${hasLeadingSlash ? '/' : ''}${baseTokens.join(' ')} `;
    const hasMoreArgs = (argIdx + 1) < spec.args.length;

    const rawCandidates = spec.args[argIdx] || [];
    const expanded = [];
    rawCandidates.forEach(entry => {
      if (entry === '@player') {
        this._getPlayerCandidates().forEach(pc => expanded.push(pc));
      } else {
        expanded.push({ value: entry, hint: '' });
      }
    });

    const matches = expanded
      .filter(c => !q || c.value.toLowerCase().startsWith(q))
      .slice(0, 14)
      .map(c => ({
        insert: `${basePrefix}${c.value}${hasMoreArgs ? ' ' : ''}`,
        display: c.value,
        hint: c.hint || spec.hint || '',
        tokenValue: c.value
      }));

    return { basePrefix, matches };
  },

  updateAutocompleteUI(forceOpen = false) {
    const input = document.getElementById('terminal-cmd-input');
    if (!input) return;
    const raw = input.value;
    if (!forceOpen && raw.trim() === '') {
      this.hideAutocomplete();
      return;
    }
    const { matches } = this._computeAutocomplete(raw);
    this._acMatches = matches;
    this._acIndex = matches.length > 0 ? 0 : -1;
    this._renderAutocompleteBox();
  },

  _renderAutocompleteBox() {
    const box = document.getElementById('terminal-autocomplete-box');
    if (!box) return;
    if (!this._acMatches || this._acMatches.length === 0) {
      box.style.display = 'none';
      box.innerHTML = '';
      return;
    }

    box.innerHTML = this._acMatches.map((m, idx) => {
      const isAct = idx === this._acIndex;
      return `<div class="cmd-ac-item${isAct ? ' active' : ''}" data-ac-idx="${idx}" onmousedown="event.preventDefault(); Console.applyAutocompleteItem(${idx});">
        <span class="cmd-ac-main">${this.escapeHtml(m.display)}</span>
        <span class="cmd-ac-hint">${this.escapeHtml(m.hint)}</span>
        ${isAct ? '<span class="cmd-ac-key">Tab</span>' : ''}
      </div>`;
    }).join('');
    box.style.display = 'block';

    const activeEl = box.querySelector('.cmd-ac-item.active');
    if (activeEl && activeEl.scrollIntoView) {
      activeEl.scrollIntoView({ block: 'nearest' });
    }
  },

  applyAutocompleteItem(idx) {
    const input = document.getElementById('terminal-cmd-input');
    const item = this._acMatches[idx];
    if (!input || !item) return;
    input.value = item.insert;
    input.focus();
    this._acCycling = false;
    // Immediately refresh suggestions for the next argument if a trailing space was added
    if (item.insert.endsWith(' ')) {
      this.updateAutocompleteUI(true);
    } else {
      this.hideAutocomplete();
    }
  },

  handleAutocompleteTab(reverse = false) {
    const input = document.getElementById('terminal-cmd-input');
    if (!input) return;

    if (this._acArrowSelected && this._acIndex >= 0 && this._acMatches[this._acIndex]) {
      this._acArrowSelected = false;
      this.applyAutocompleteItem(this._acIndex);
      return;
    }

    if (!this._acCycling || this._acMatches.length === 0) {
      const { matches } = this._computeAutocomplete(input.value);
      if (matches.length === 0) {
        this.hideAutocomplete();
        return;
      }
      this._acMatches = matches;
      if (matches.length === 1) {
        this.applyAutocompleteItem(0);
        return;
      }
      this._acCycling = true;
      this._acIndex = reverse ? (matches.length - 1) : 0;
    } else {
      const len = this._acMatches.length;
      this._acIndex = reverse ? ((this._acIndex - 1 + len) % len) : ((this._acIndex + 1) % len);
    }

    const chosen = this._acMatches[this._acIndex];
    if (chosen) {
      const cleanVal = chosen.insert.replace(/\s+$/, '');
      input.value = cleanVal;
      input.focus();
      this._renderAutocompleteBox();
    }
  },

  hideAutocomplete() {
    this._acMatches = [];
    this._acIndex = -1;
    this._acCycling = false;
    this._acArrowSelected = false;
    const box = document.getElementById('terminal-autocomplete-box');
    if (box) {
      box.style.display = 'none';
      box.innerHTML = '';
    }
  },

  sendCommand(cmd) {
    if (this.socket && this.socket.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify({ type: 'command', command: cmd }));
    } else {
      // Fallback via HTTP REST
      fetch('/api/server/command', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ command: cmd })
      });
    }
  },

  async serverAction(action) {
    if (action === 'start') {
      try {
        const eRes = await fetch('/api/server/eula');
        if (eRes.ok) {
          const eData = await eRes.json();
          if (!eData.accepted) {
            App.openEulaModal();
            return;
          }
        }
      } catch (e) {}
    }

    try {
      const res = await fetch(`/api/server/${action}`, { method: 'POST' });
      const data = await res.json();
      if (data.status === 'error') {
        App.showToast(data.message, 'danger');
      } else {
        const labels = {
          start: this._t('toast_server_started', 'Servidor iniciado'),
          stop: this._t('toast_server_stopped', 'Detención solicitada'),
          restart: this._t('toast_server_restarted', 'Reinicio solicitado'),
          kill: this._t('toast_server_killed', 'Servidor finalizado forzadamente (Kill)')
        };
        App.showToast(labels[action] || this._fmt('t_console_action_success', [action], `Acción ${action} ejecutada`), 'success');
      }
    } catch (e) {
      App.showToast(this._fmt('t_console_action_error', [action], `Error al ejecutar acción ${action}`), 'danger');
    }
  },

  checkedInitialInstall: false,

  checkInstalled(stats) {
    if (!stats) return;
    const banner = document.getElementById('console-uninstalled-banner');
    if (stats.is_installed === false) {
      if (banner) banner.style.display = 'flex';
      if (!this.checkedInitialInstall) {
        this.checkedInitialInstall = true;
        // Automatically switch to installer tab on first load if no server is installed
        setTimeout(() => {
          App.switchTab('installer');
          App.showToast(this._t('t_console_welcome_toast', 'Bienvenido: Selecciona una versión para instalar tu servidor'), 'info');
        }, 300);
      }
    } else {
      if (banner) banner.style.display = 'none';
      this.checkedInitialInstall = true;
    }
  },

  async pollStatus() {
    try {
      const res = await fetch('/api/server/status');
      if (res.ok) {
        const stats = await res.json();
        this.updateStatusUI(stats.status);
        this.updateStatsUI(stats);
        this.checkInstalled(stats);
        if ((stats.quota_stop_reason || stats.disk_quota_exceeded) && typeof App !== 'undefined' && App.loadServerAlerts) {
          App.loadServerAlerts();
        }
      }
    } catch (e) {}
  },

  updateStatusUI(status) {
    const pill = document.getElementById('status-pill');
    const text = document.getElementById('status-text');
    const btnStart = document.getElementById('btn-start');
    const btnStop = document.getElementById('btn-stop');
    const btnRestart = document.getElementById('btn-restart');
    const btnKill = document.getElementById('btn-kill');

    if (pill) {
      pill.className = `status-pill ${status.toLowerCase()}`;
    }
    if (text) {
      text.textContent = status;
    }

    const isOffline = status === 'OFFLINE';
    const isRunning = status === 'RUNNING';
    const isStarting = status === 'STARTING';
    const isStopping = status === 'STOPPING';

    const mobDot = document.getElementById('banner-mob-dot');
    if (mobDot) {
      mobDot.className = `status-dot ${(status || 'offline').toLowerCase()}`;
    }

    const diskLocked = Boolean(this._diskQuotaExceeded);
    const lockTip = diskLocked
      ? ((typeof I18n !== 'undefined' && I18n.t) ? I18n.t('disk_quota_power_locked', 'Bloqueado: cuota de disco superada. Libera espacio primero.') : 'Bloqueado: cuota de disco superada. Libera espacio primero.')
      : '';
    if (btnStart) {
      btnStart.disabled = !isOffline || diskLocked;
      if (diskLocked) btnStart.title = lockTip;
      else btnStart.removeAttribute('title');
    }
    if (btnStop) btnStop.disabled = isOffline || isStopping;
    if (btnRestart) {
      btnRestart.disabled = isOffline || isStopping || diskLocked;
      if (diskLocked) btnRestart.title = lockTip;
      else btnRestart.removeAttribute('title');
    }
    // Botón Kill siempre disponible como mecanismo de emergencia contra bloqueos o procesos huérfanos
    if (btnKill) btnKill.disabled = false;

    if (isStarting || isRunning) {
      this.hideCrashAlert();
    } else if (isOffline) {
      this.updateTpsUI(null);
    }
  },

  updateStatsUI(stats) {
    if (!stats) return;
    const prevDiskLocked = Boolean(this._diskQuotaExceeded);
    this._diskQuotaExceeded = Boolean(stats.disk_quota_exceeded);
    if (this._diskQuotaExceeded !== prevDiskLocked && stats.status) {
      this.updateStatusUI(stats.status);
    }

    // CPU (normalized to process usage)
    const cpuVal = document.getElementById('stat-cpu-val');
    const cpuBar = document.getElementById('stat-cpu-bar');
    const cpuPct = stats.cpu_percent !== undefined ? Number(stats.cpu_percent) : 0;
    if (cpuVal) cpuVal.textContent = `${cpuPct.toFixed(1)}%`;
    if (cpuBar) {
      cpuBar.style.width = `${Math.min(cpuPct, 100)}%`;
      cpuBar.className = cpuPct > 80 ? 'progress-bar-fill danger' : (cpuPct > 50 ? 'progress-bar-fill warning' : 'progress-bar-fill');
    }

    // Memory (relative to allocated server memory)
    const memVal = document.getElementById('stat-mem-val');
    const memBar = document.getElementById('stat-mem-bar');
    const assignedMem = stats.assigned_memory_mb || 2048;
    const currentMem = stats.memory_mb || 0;
    const memPct = stats.memory_percent !== undefined ? Number(stats.memory_percent) : Math.round((currentMem / assignedMem) * 100);

    if (memVal) {
      memVal.textContent = `${Math.round(currentMem)} MB / ${Math.round(assignedMem)} MB (${memPct}%)`;
    }
    if (memBar) {
      memBar.style.width = `${Math.min(memPct, 100)}%`;
      memBar.className = memPct > 85 ? 'progress-bar-fill danger' : (memPct > 65 ? 'progress-bar-fill warning' : 'progress-bar-fill');
    }

    // Disk Usage
    const diskVal = document.getElementById('stat-disk-val');
    const diskBar = document.getElementById('stat-disk-bar');
    if (diskVal) {
      const usedGb = ((stats.disk_used_mb || 0) / 1024).toFixed(2);
      const limitGb = ((stats.disk_limit_mb || 10240) / 1024).toFixed(1);
      const diskPct = stats.disk_percent !== undefined ? Number(stats.disk_percent) : 0;
      diskVal.textContent = `${usedGb} GB / ${limitGb} GB (${diskPct}%)`;
      if (diskBar) {
        diskBar.style.width = `${Math.min(diskPct, 100)}%`;
        diskBar.className = diskPct > 85 ? 'progress-bar-fill danger' : (diskPct > 65 ? 'progress-bar-fill warning' : 'progress-bar-fill');
      }
    }

    // Server ID / PID Badge
    const pidBadge = document.getElementById('stat-pid-badge');
    if (pidBadge) {
      if (stats.pid) {
        pidBadge.textContent = `ID: #${stats.pid}`;
        pidBadge.style.color = '#79c0ff';
        pidBadge.style.borderColor = 'rgba(56, 139, 253, 0.4)';
      } else {
        pidBadge.textContent = 'ID: --';
        pidBadge.style.color = 'var(--text-muted)';
        pidBadge.style.borderColor = 'var(--border-color)';
      }
    }

    // Top Overview 3-Column Banner (Reference Image Metrics)
    const topStatus = document.getElementById('top-server-status');
    const topStarted = document.getElementById('top-server-started');
    const topUptime = document.getElementById('top-server-uptime');
    const topTz = document.getElementById('top-server-timezone');
    const topCpu = document.getElementById('top-server-cpu');
    const topMem = document.getElementById('top-server-memory');
    const topPlayers = document.getElementById('top-server-players');
    const topName = document.getElementById('top-server-name');
    const topVersion = document.getElementById('top-server-version');
    const topMotd = document.getElementById('top-server-motd');
    const topType = document.getElementById('top-server-type');

    this.lastStats = stats;
    if (stats.instance_name && typeof App !== 'undefined' && App.updateInstanceBadge) {
      App.updateInstanceBadge(stats.instance_name);
    }
    if (topTz) topTz.textContent = stats.timezone || 'America/Guayaquil';

    if (!stats.is_installed) {
      if (topStatus) {
        topStatus.textContent = this._t('banner_none_installed', 'Ningún servidor instalado');
        topStatus.className = 'overview-val status-text-inline offline';
      }
      if (topName) topName.textContent = '--';
      if (topStarted) topStarted.textContent = '--';
      if (topUptime) topUptime.textContent = '--';
      if (topCpu) topCpu.textContent = '0 %';
      if (topMem) topMem.textContent = '0 MB / --';
      if (topPlayers) topPlayers.textContent = '--';
      if (topVersion) topVersion.textContent = this._t('t_console_banner_no_install', 'No instalado');
      if (topMotd) topMotd.textContent = this._t('t_console_banner_no_install', 'No instalado');
      if (topType) topType.textContent = '--';
    } else {
      const isOnline = stats.status === 'RUNNING';
      const isStarting = stats.status === 'STARTING';
      const isStopping = stats.status === 'STOPPING';
      if (topStatus) {
        let label = this._t('banner_status_offline', 'Apagado');
        if (isOnline) label = this._t('banner_status_running', 'En línea');
        else if (isStarting) label = this._t('banner_status_starting', 'Iniciando...');
        else if (isStopping) label = this._t('banner_status_stopping', 'Deteniendo...');
        else label = this._t('banner_status_offline', 'Apagado');
        topStatus.textContent = label;
        topStatus.className = `overview-val status-text-inline ${stats.status ? stats.status.toLowerCase() : 'offline'}`;
      }
      if (topName) topName.textContent = stats.server_name || 'Mi Servidor Dockraft';
      if (topStarted) {
        const hasStarted = stats.started_at_str && stats.started_at_str !== 'No iniciado';
        topStarted.textContent = hasStarted ? stats.started_at_str : this._t('t_console_not_started', 'No iniciado');
      }
      if (topUptime) {
        if (typeof I18n !== 'undefined' && I18n.formatUptime && stats.uptime_seconds !== undefined && stats.uptime_seconds !== null && Number(stats.uptime_seconds) > 0) {
          topUptime.textContent = I18n.formatUptime(Number(stats.uptime_seconds));
        } else {
          const hasUptime = stats.uptime_formatted && stats.uptime_formatted !== 'Fuera de línea' && stats.uptime_formatted !== 'No iniciado';
          topUptime.textContent = hasUptime ? stats.uptime_formatted : this._t('t_console_tps_offline', 'Fuera de línea');
        }
      }
      if (topCpu) topCpu.textContent = `${cpuPct.toFixed(1)} %`;
      if (topMem) {
        const curGb = (currentMem / 1024).toFixed(1);
        const maxGb = assignedMem > 0 ? (assignedMem / 1024).toFixed(1) : '2.0';
        topMem.textContent = `${curGb}GB / ${maxGb}GB`;
      }
      if (topPlayers) {
        topPlayers.textContent = `${stats.online_players || 0}/${stats.max_players || 20}`;
      }
      if (topVersion) {
        const typeLabel = stats.server_type ? (stats.server_type.charAt(0).toUpperCase() + stats.server_type.slice(1)) : this._t('t_console_type_server', 'Servidor');
        topVersion.textContent = `${typeLabel} ${stats.server_version || ''}`;
      }
      if (topMotd) topMotd.textContent = stats.motd || this._t('t_console_motd_default', 'A Dockraft Minecraft Server');
      if (topType) topType.textContent = stats.server_type || '--';
      if (stats.tps) this.updateTpsUI(stats.tps);
    }

    // Update mobile overview bar if present
    const mobDot = document.getElementById('banner-mob-dot');
    if (mobDot && stats) {
      const st = (stats.status || 'offline').toLowerCase();
      mobDot.className = `status-dot ${st}`;
    }
    if (stats && stats.tps) {
      this.updateTpsUI(stats.tps);
    } else if (stats && stats.status !== 'RUNNING') {
      this.updateTpsUI(null);
    }
  },

  escapeHtml(str) {
    return window.escapeHtml ? window.escapeHtml(str) : String(str || '');
  },

  convertAnsiToHtml(text) {
    let html = this.escapeHtml(text);
    // Simple ANSI regex replacement
    html = html
      .replace(/\u001b\[0;31;1m/g, '<span style="color:#ef4444;font-weight:bold;">')
      .replace(/\u001b\[0;32;1m/g, '<span style="color:#10b981;font-weight:bold;">')
      .replace(/\u001b\[0;33;1m/g, '<span style="color:#f59e0b;font-weight:bold;">')
      .replace(/\u001b\[0;34;1m/g, '<span style="color:#3b82f6;font-weight:bold;">')
      .replace(/\u001b\[0;35;1m/g, '<span style="color:#a855f7;font-weight:bold;">')
      .replace(/\u001b\[0;36;1m/g, '<span style="color:#06b6d4;font-weight:bold;">')
      .replace(/\u001b\[0;37;1m/g, '<span style="color:#f3f4f6;font-weight:bold;">')
      .replace(/\u001b\[m/g, '</span>')
      .replace(/\u001b\[0m/g, '</span>')
      .replace(/\u001b\[.*?m/g, ''); // strip remaining ansi codes

    return html;
  },

  appendTerminalLine(rawLine) {
    const container = document.getElementById('terminal-content');
    if (!container) return;

    const lineElem = document.createElement('div');
    lineElem.innerHTML = this.convertAnsiToHtml(rawLine);
    container.appendChild(lineElem);

    // Limit elements to prevent memory leak in long running tabs
    while (container.childNodes.length > this.maxLogs) {
      container.removeChild(container.firstChild);
    }

    // Auto-scroll: follow the tail only while enabled and the user hasn't scrolled up.
    if (this.followEnabled && !this.userScrolledAway) {
      container.scrollTop = container.scrollHeight;
    }
  },

  updateTpsUI(tps) {
    this.lastTps = tps;
    const topTps = document.getElementById('top-server-tps');
    const mobTps = document.getElementById('banner-mob-tps');
    const kpiVal = document.getElementById('metric-kpi-tps-val');
    const kpiBadge = document.getElementById('metric-kpi-tps-badge');
    const kpi1m = document.getElementById('metric-kpi-tps-1m');
    const kpi5m = document.getElementById('metric-kpi-tps-5m');
    const kpi15m = document.getElementById('metric-kpi-tps-15m');

    let raw1m = null;
    let raw5m = null;
    let raw15m = null;

    if (tps && typeof tps === 'object') {
      if (tps.status !== 'offline') {
        raw1m = tps['1m'] !== undefined ? tps['1m'] : tps.tps_1m;
        raw5m = tps['5m'] !== undefined ? tps['5m'] : tps.tps_5m;
        raw15m = tps['15m'] !== undefined ? tps['15m'] : tps.tps_15m;
      }
    } else if (typeof tps === 'number') {
      raw1m = tps;
    }

    if (raw1m === null || raw1m === undefined || isNaN(Number(raw1m))) {
      if (topTps) {
        topTps.textContent = '--';
        topTps.style.color = 'var(--text-dim)';
      }
      if (mobTps) {
        mobTps.textContent = '-- TPS';
        mobTps.style.color = '#8b949e';
        mobTps.style.background = 'rgba(110, 118, 129, 0.15)';
        mobTps.style.borderColor = 'rgba(110, 118, 129, 0.3)';
      }
      if (kpiVal) kpiVal.textContent = '--';
      if (kpiBadge) {
        kpiBadge.textContent = this._t('t_console_tps_offline', 'Fuera de línea');
        kpiBadge.style.color = '#8b949e';
        kpiBadge.style.background = 'rgba(139, 148, 158, 0.15)';
      }
      return;
    }

    const val1m = Number(raw1m);
    const val5m = Number(raw5m !== null && raw5m !== undefined ? raw5m : val1m);
    const val15m = Number(raw15m !== null && raw15m !== undefined ? raw15m : val1m);

    let color = '#3fb950'; // green
    let label = this._t('t_console_tps_optimal', 'Óptimo');
    let bg = 'rgba(46, 160, 67, 0.15)';
    let border = 'rgba(63, 185, 80, 0.35)';

    if (val1m < 16.0) {
      color = '#f85149'; // red lag
      label = this._t('t_console_tps_lag', 'Lag Severo');
      bg = 'rgba(248, 81, 73, 0.15)';
      border = 'rgba(248, 81, 73, 0.35)';
    } else if (val1m < 19.5) {
      color = '#d29922'; // amber moderate
      label = this._t('t_console_tps_moderate', 'Carga Moderada');
      bg = 'rgba(210, 153, 34, 0.15)';
      border = 'rgba(210, 153, 34, 0.35)';
    }

    const tpsText = `${val1m.toFixed(1)} TPS`;

    if (topTps) {
      topTps.textContent = tpsText;
      topTps.style.color = color;
    }
    if (mobTps) {
      mobTps.textContent = tpsText;
      mobTps.style.color = color;
      mobTps.style.background = bg;
      mobTps.style.borderColor = border;
    }
    if (kpiVal) {
      kpiVal.textContent = val1m.toFixed(1);
      kpiVal.style.color = color;
    }
    if (kpiBadge) {
      kpiBadge.textContent = label;
      kpiBadge.style.color = color;
      kpiBadge.style.background = bg;
    }
    if (kpi1m) {
      kpi1m.textContent = val1m.toFixed(1);
      kpi1m.style.color = color;
    }
    if (kpi5m) {
      kpi5m.textContent = val5m.toFixed(1);
    }
    if (kpi15m) {
      kpi15m.textContent = val15m.toFixed(1);
    }
  },

  showCrashAlert(diag) {
    this.lastCrashDiag = diag || null;
    const alertBox = document.getElementById('console-crash-alert');
    const alertText = document.getElementById('console-crash-text');
    if (alertBox) alertBox.style.display = 'flex';
    this.renderCrashAlertText(alertText);
    App.showToast(this._fmt('t_console_crash_toast', [diag.title || this._t('t_console_crash_title_default', 'Caída inesperada')], `El servidor se detuvo: ${diag.title || 'Caída inesperada'}`), 'danger');
  },

  refreshCrashAlert() {
    const alertBox = document.getElementById('console-crash-alert');
    if (!alertBox || alertBox.style.display === 'none') return;
    this.renderCrashAlertText(document.getElementById('console-crash-text'));
  },

  renderCrashAlertText(alertText) {
    if (!alertText) return;
    alertText.textContent = '';
    const strong = document.createElement('strong');
    strong.textContent = this._t('t_console_crash_alert', '¡Alerta de Caída! ');
    alertText.appendChild(strong);
    const diag = this.lastCrashDiag || {};
    alertText.appendChild(document.createTextNode(`${diag.title || this._t('t_console_crash_unknown', 'Error no controlado')}: ${diag.cause || ''}`));
  },

  hideCrashAlert() {
    const alertBox = document.getElementById('console-crash-alert');
    if (alertBox) {
      alertBox.style.display = 'none';
    }
  },

  openDiagnosticsModal() {
    const modal = document.getElementById('modal-diagnostics');
    if (modal) {
      modal.classList.add('open');
      this.switchDiagTab('analysis');
      this.loadDiagnostics();
    }
  },

  closeDiagnosticsModal() {
    const modal = document.getElementById('modal-diagnostics');
    if (modal) modal.classList.remove('open');
  },

  switchDiagTab(tab) {
    const btnAnalysis = document.getElementById('diag-tab-analysis-btn');
    const btnShare = document.getElementById('diag-tab-share-btn');
    const paneAnalysis = document.getElementById('diag-pane-analysis');
    const paneShare = document.getElementById('diag-pane-share');

    if (tab === 'analysis') {
      if (btnAnalysis) btnAnalysis.classList.add('active');
      if (btnShare) btnShare.classList.remove('active');
      if (paneAnalysis) paneAnalysis.style.display = 'block';
      if (paneShare) paneShare.style.display = 'none';
    } else {
      if (btnAnalysis) btnAnalysis.classList.remove('active');
      if (btnShare) btnShare.classList.add('active');
      if (paneAnalysis) paneAnalysis.style.display = 'none';
      if (paneShare) paneShare.style.display = 'block';
    }
  },

  async loadDiagnostics() {
    const loading = document.getElementById('diag-loading');
    const results = document.getElementById('diag-results');
    const alertBox = document.getElementById('diag-alert-box');
    const title = document.getElementById('diag-title');
    const cause = document.getElementById('diag-cause');
    const reco = document.getElementById('diag-recommendation');
    const excerptContainer = document.getElementById('diag-excerpt-container');
    const excerpt = document.getElementById('diag-excerpt');
    const source = document.getElementById('diag-source');

    if (loading) loading.style.display = 'block';
    if (results) results.style.display = 'none';

    try {
      const res = await fetch('/api/diagnostics/analyze');
      const data = await window.readApiJson(res, this._t('t_console_diag_err_query', 'No se pudo consultar el endpoint de diagnósticos.'));

      if (loading) loading.style.display = 'none';
      if (results) results.style.display = 'block';

      if (data.has_issue) {
        if (alertBox) {
          alertBox.style.borderLeftColor = data.severity === 'critical' ? '#f85149' : '#d29922';
          alertBox.style.background = data.severity === 'critical' ? 'rgba(248, 81, 73, 0.1)' : 'rgba(210, 153, 34, 0.1)';
        }
        if (title) {
          title.textContent = data.title;
          title.style.color = data.severity === 'critical' ? '#f85149' : '#e3b341';
        }
        if (cause) cause.textContent = data.cause;
        if (reco) reco.textContent = data.recommendation;

        if (data.excerpt && data.excerpt.trim()) {
          if (excerptContainer) excerptContainer.style.display = 'block';
          if (excerpt) excerpt.textContent = data.excerpt;
          if (source) source.textContent = data.source || 'latest.log';
        } else {
          if (excerptContainer) excerptContainer.style.display = 'none';
        }
      } else {
        if (alertBox) {
          alertBox.style.borderLeftColor = '#3fb950';
          alertBox.style.background = 'rgba(46, 160, 67, 0.1)';
        }
        if (title) {
          title.textContent = data.title || this._t('t_console_diag_no_issue', 'Sin problemas detectados');
          title.style.color = '#3fb950';
        }
        if (cause) cause.textContent = data.message || this._t('t_console_diag_ok_message', 'El servidor opera con normalidad.');
        if (reco) reco.textContent = data.recommendation || this._t('t_console_diag_ok_reco', 'Todo en orden.');
        if (excerptContainer) excerptContainer.style.display = 'none';
      }
    } catch (err) {
      if (loading) loading.style.display = 'none';
      if (results) results.style.display = 'block';
      if (title) title.textContent = this._t('t_console_diag_err_analysis', 'Error al ejecutar análisis');
      if (cause) cause.textContent = err.message || this._t('t_console_diag_err_query', 'No se pudo consultar el endpoint de diagnósticos.');
    }
  },

  async shareLogToMclogs() {
    const btn = document.getElementById('btn-do-share-log');
    const resultBox = document.getElementById('diag-share-result');
    const urlInput = document.getElementById('diag-share-url');
    const linkBtn = document.getElementById('diag-share-link');

    if (btn) {
      btn.disabled = true;
      btn.innerHTML = '<span class="spin-icon" style="display:inline-block;">↻</span> ' + this._t('t_console_share_uploading', 'Subiendo y anonimizando registro...');
    }

    try {
      const res = await fetch('/api/diagnostics/share', { method: 'POST' });
      const data = await window.readApiJson(res, this._t('t_console_share_err_upload', 'Error al subir log a mclo.gs'));

      if (resultBox) resultBox.style.display = 'block';
      if (urlInput) urlInput.value = data.url;
      if (linkBtn) linkBtn.href = data.url;

      App.showToast(this._t('t_console_share_ok', 'Log subido a mclo.gs con éxito'), 'success');
    } catch (err) {
      App.showToast(err.message || this._t('t_console_share_err', 'Error al compartir log'), 'danger');
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8"/><polyline points="16 6 12 2 8 6"/><line x1="12" y1="2" x2="12" y2="15"/></svg> ' + this._t('t_console_share_btn', 'Subir y Generar Enlace Seguro (mclo.gs)');
      }
    }
  },

  copyShareUrl() {
    const input = document.getElementById('diag-share-url');
    if (input && input.value) {
      navigator.clipboard.writeText(input.value).then(() => {
        App.showToast(this._t('t_console_share_copied_mclogs', 'Enlace de mclo.gs copiado al portapapeles'), 'success');
      }).catch(() => {
        input.select();
        document.execCommand('copy');
        App.showToast(this._t('t_console_share_copied', 'Enlace copiado'), 'success');
      });
    }
  }
};

