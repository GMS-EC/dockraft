// Hydrate SSR initial state without inline <script> (CSP script-src 'self')
(function() {
  try {
    const statsEl = document.getElementById('server-initial-stats');
    const cfgEl = document.getElementById('server-initial-config');
    const ctxEl = document.getElementById('dockraft-initial-context');
    window.__INITIAL_STATS__ = statsEl ? JSON.parse(statsEl.textContent) : null;
    window.__INITIAL_CONFIG__ = cfgEl ? JSON.parse(cfgEl.textContent) : null;
    window.__DOCKRAFT_CTX__ = ctxEl ? JSON.parse(ctxEl.textContent) : null;
  } catch (e) {
    window.__INITIAL_STATS__ = null;
    window.__INITIAL_CONFIG__ = null;
    window.__DOCKRAFT_CTX__ = null;
  }
})();

// Global fetch interceptor to handle 401 Unauthorized / Session Expiration immediately
// and prevent stale browser/proxy caching on API requests.
(function() {
  const originalFetch = window.fetch;
  let sessionVerifyPromise = null;

  const isAuthBypassUrl = (url) => (
    url.includes('/api/auth/login') ||
    url.includes('/api/auth/logout') ||
    url.includes('/api/auth/status')
  );

  const getRequestMethod = (args) => {
    if (args[1] && args[1].method) return String(args[1].method).toUpperCase();
    if (args[0] instanceof Request && args[0].method) return String(args[0].method).toUpperCase();
    return 'GET';
  };

  const confirmSessionStillValid = async () => {
    if (typeof App !== 'undefined' && App._refreshPromise) {
      try { await App._refreshPromise; } catch (_) {}
    }
    if (!sessionVerifyPromise) {
      sessionVerifyPromise = (async () => {
        try {
          const checkRes = await originalFetch('/api/auth/status', { cache: 'no-store' });
          return Boolean(checkRes && checkRes.ok && !(checkRes.redirected && checkRes.url && checkRes.url.includes('/login')));
        } catch (_) {
          // Network/transient failure is not a confirmed session expiration
          return true;
        }
      })().finally(() => {
        sessionVerifyPromise = null;
      });
    }
    return sessionVerifyPromise;
  };

  window.fetch = async function(...args) {
    const url = (typeof args[0] === 'string') ? args[0] : (args[0] && args[0].url ? args[0].url : '');
    if (url.includes('/api/')) {
      const activeInstId = (typeof App !== 'undefined' && App.activeInstanceId)
        ? App.activeInstanceId
        : (window.__DOCKRAFT_CTX__ && window.__DOCKRAFT_CTX__.active_instance ? window.__DOCKRAFT_CTX__.active_instance.id : 'default');
      if (typeof args[0] === 'string') {
        const init = args[1] ? { ...args[1] } : {};
        if (!init.cache) init.cache = 'no-store';
        const hdrs = new Headers(init.headers || {});
        if (!hdrs.has('X-Dockraft-Instance') && activeInstId) {
          hdrs.set('X-Dockraft-Instance', activeInstId);
        }
        init.headers = hdrs;
        args[1] = init;
      } else if (args[0] instanceof Request && !args[1]) {
        const hdrs = new Headers(args[0].headers || {});
        if (!hdrs.has('X-Dockraft-Instance') && activeInstId) {
          hdrs.set('X-Dockraft-Instance', activeInstId);
        }
        args[1] = { cache: 'no-store', headers: hdrs };
      }
    }

    // Serialize non-auth API requests behind an in-flight /api/auth/refresh so they never
    // depart carrying an about-to-be-rotated cookie.
    if (
      url.includes('/api/') &&
      !url.includes('/api/auth/') &&
      typeof App !== 'undefined' &&
      App._refreshPromise
    ) {
      try { await App._refreshPromise; } catch (_) {}
    }

    let res = await originalFetch.apply(this, args);
    const isAuthRedirect = Boolean(
      res && res.redirected && res.url && res.url.includes('/login') && url.includes('/api/')
    );

    if (((res && res.status === 401) || isAuthRedirect) && !url.includes('/api/auth/login') && !url.includes('/api/auth/logout')) {
      if (!isAuthBypassUrl(url)) {
        const stillValid = await confirmSessionStillValid();
        if (stillValid) {
          const method = getRequestMethod(args);
          if (method === 'GET' || method === 'HEAD') {
            res = await originalFetch.apply(this, args);
            if (res && res.status !== 401 && !(res.redirected && res.url && res.url.includes('/login'))) {
              return res;
            }
          } else {
            return res;
          }
        }
      }

      if (typeof App !== 'undefined' && App.handleSessionExpired) {
        App.handleSessionExpired({ skipLogout: true });
      } else {
        window.location.href = '/login?expired=1';
      }
    }
    return res;
  };

  // Global XMLHttpRequest interceptor so chunked / file uploads ALWAYS carry X-Dockraft-Instance
  if (typeof XMLHttpRequest !== 'undefined' && XMLHttpRequest.prototype && !XMLHttpRequest.prototype._dockraftPatched) {
    const origOpen = XMLHttpRequest.prototype.open;
    const origSetHeader = XMLHttpRequest.prototype.setRequestHeader;
    const origSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype._dockraftPatched = true;
    XMLHttpRequest.prototype.open = function(method, url, ...rest) {
      this._dockraftUrl = typeof url === 'string' ? url : String(url || '');
      this._dockraftHasInstHeader = false;
      return origOpen.call(this, method, url, ...rest);
    };
    XMLHttpRequest.prototype.setRequestHeader = function(name, value) {
      if (String(name || '').toLowerCase() === 'x-dockraft-instance') {
        this._dockraftHasInstHeader = true;
      }
      return origSetHeader.call(this, name, value);
    };
    XMLHttpRequest.prototype.send = function(body) {
      try {
        if (this._dockraftUrl && this._dockraftUrl.includes('/api/') && !this._dockraftHasInstHeader) {
          const activeInstId = (typeof App !== 'undefined' && App.activeInstanceId)
            ? App.activeInstanceId
            : (window.__DOCKRAFT_CTX__ && window.__DOCKRAFT_CTX__.active_instance ? window.__DOCKRAFT_CTX__.active_instance.id : '');
          if (activeInstId) {
            origSetHeader.call(this, 'X-Dockraft-Instance', activeInstId);
          }
        }
      } catch (_) {}
      return origSend.call(this, body);
    };
  }

  window.readApiJson = async function(res, fallbackMsg = 'Error en la petición') {
    if (res && res.redirected && res.url && res.url.includes('/login')) {
      if (typeof App !== 'undefined' && App.handleSessionExpired) {
        App.handleSessionExpired();
      } else {
        window.location.href = '/login?expired=1';
      }
      throw new Error(fallbackMsg);
    }
    let data = null;
    let parseFailed = false;
    try {
      const raw = await res.text();
      if (raw) {
        data = JSON.parse(raw);
      } else if (res.ok) {
        data = {};
      }
    } catch (_) {
      parseFailed = true;
    }
    if (!res.ok) {
      let detail = data && (data.detail || data.message || data.error);
      if (Array.isArray(detail)) {
        detail = detail.map(item => {
          if (item && typeof item === 'object') {
            const loc = Array.isArray(item.loc) ? item.loc.slice(1).join('.') : '';
            return loc ? `${loc}: ${item.msg || ''}` : (item.msg || JSON.stringify(item));
          }
          return String(item);
        }).join(' · ');
      } else if (detail && typeof detail === 'object') {
        detail = JSON.stringify(detail);
      }
      throw new Error(detail || `${fallbackMsg} (HTTP ${res.status})`);
    }
    if (parseFailed || data === null) {
      throw new Error(fallbackMsg);
    }
    return data;
  };
})();

// Dockraft Core App Script
const App = {
  viewMode: (window.__DOCKRAFT_CTX__ && window.__DOCKRAFT_CTX__.view_mode) || 'hub',
  activeTab: ((window.__DOCKRAFT_CTX__ && window.__DOCKRAFT_CTX__.view_mode) === 'server') ? 'console' : 'hub-servers',
  authRequired: false,
  authenticated: true,
  multiInstance: true,
  multiUser: Boolean(window.__DOCKRAFT_CTX__ && window.__DOCKRAFT_CTX__.multi_user),
  activeInstanceId: (window.__DOCKRAFT_CTX__ && window.__DOCKRAFT_CTX__.active_instance && window.__DOCKRAFT_CTX__.active_instance.id) || 'default',
  currentUser: (window.__DOCKRAFT_CTX__ && window.__DOCKRAFT_CTX__.user) || null,
  sessionTimeoutMinutes: 60,
  lastActivityTime: Date.now(),
  sessionTimer: null,
  refreshTimer: null,
  hasRecentActivity: false,

  openServer(instanceId) {
    if (!instanceId) return;
    document.cookie = `dockraft_instance=${encodeURIComponent(instanceId)}; path=/; SameSite=Lax`;
    this.activeInstanceId = instanceId;
    window.location.href = `/?server=${encodeURIComponent(instanceId)}`;
  },

  enterHubView() {
    window.location.href = '/?view=hub';
  },

  switchInstance(instanceId) {
    this.openServer(instanceId);
  },

  async copyDisplayAddress(elementId = 'sidebar-display-address') {
    const el = document.getElementById(elementId || 'sidebar-display-address');
    const addr = el ? el.textContent.trim() : '';
    if (!addr) return;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(addr);
      } else {
        const ta = document.createElement('textarea');
        ta.value = addr;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      const msg = (typeof I18n !== 'undefined' && I18n.t) ? I18n.t('banner_ip_copied', 'IP copiada al portapapeles') : 'IP copiada al portapapeles';
      this.showToast(msg, 'success');
    } catch (_) {}
  },

  hydrateConnectAddress() {
    if (this.viewMode !== 'server') return;
    const host = window.location.hostname || 'localhost';
    ['sidebar-display-address', 'sidebar-bedrock-display-address'].forEach(id => {
      const el = document.getElementById(id);
      if (!el) return;
      const fallbackPort = el.getAttribute('data-fallback-port');
      if (fallbackPort) {
        el.textContent = `${host}:${fallbackPort}`;
      }
    });
  },

  init() {
    this.hydrateConnectAddress();
    this.setupTabs();
    this.applyInstancePermissions();
    this.checkAuth();
    if (this.viewMode === 'hub' && typeof Admin !== 'undefined' && Admin.loadHub) {
      Admin.loadHub();
    }
    
    // Global keyboard shortcuts
    window.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 's') {
        const editorModal = document.getElementById('file-editor-modal');
        if (editorModal && editorModal.classList.contains('open')) {
          e.preventDefault();
          Files.saveCurrentFile();
        }
      }
    });

    if (typeof Files !== 'undefined' && Files.init) {
      Files.init();
    }

    this.initBannerToggle();

    // Register Service Worker for PWA if supported
    if ('serviceWorker' in navigator && window.location.protocol.startsWith('http')) {
      navigator.serviceWorker.register('/static/sw.js', { updateViaCache: 'none' }).then((reg) => {
        reg.update().catch(() => {});
        console.log('[Dockraft PWA] Service Worker registrado con éxito:', reg.scope);
      }).catch((err) => {
        console.debug('[Dockraft PWA] Service Worker registration skipped:', err);
      });
    }
  },

  hasPermission(perm) {
    const ctx = window.__DOCKRAFT_CTX__;
    if (!ctx || !ctx.multi_user) return true;
    if (ctx.user && ctx.user.role === 'admin') return true;
    const inst = ctx.active_instance;
    if (!inst || inst.access_role !== 'member') return true;
    const perms = Array.isArray(inst.permissions) ? inst.permissions : [];
    return perms.includes(perm);
  },

  applyInstancePermissions() {
    if (this.viewMode !== 'server') return;
    const ctx = window.__DOCKRAFT_CTX__;
    if (!ctx || !ctx.active_instance || ctx.active_instance.access_role !== 'member') return;

    const tabPerms = {
      players: 'players',
      tasks: 'tasks',
      backups: 'backups',
      webhooks: 'settings',
      files: 'files',
      settings: 'settings',
      installer: 'installer'
    };
    Object.entries(tabPerms).forEach(([tab, perm]) => {
      const btn = document.getElementById(`tab-btn-${tab}`);
      if (btn && !this.hasPermission(perm)) {
        btn.style.display = 'none';
      }
    });

    if (!this.hasPermission('power')) {
      ['btn-start', 'btn-stop', 'btn-restart', 'btn-kill', 'banner-btn-start', 'banner-btn-stop', 'banner-btn-restart'].forEach(id => {
        const el = document.getElementById(id);
        if (el) {
          el.disabled = true;
          el.style.opacity = '0.45';
          el.style.pointerEvents = 'none';
        }
      });
    }

    if (!this.hasPermission('console')) {
      const cmdIn = document.getElementById('console-command-input');
      const cmdBtn = document.getElementById('btn-send-command');
      if (cmdIn) cmdIn.disabled = true;
      if (cmdBtn) cmdBtn.disabled = true;
    }

    const activeBtn = document.getElementById(`tab-btn-${this.activeTab}`);
    if (activeBtn && activeBtn.style.display === 'none') {
      const fallback = ['console', 'metrics', 'players', 'files', 'backups', 'tasks', 'settings', 'installer']
        .find(t => {
          const b = document.getElementById(`tab-btn-${t}`);
          return b && b.style.display !== 'none';
        });
      if (fallback && typeof this.switchTab === 'function') {
        this.switchTab(fallback);
      }
    }
  },

  initBannerToggle() {
    const banner = document.getElementById('server-overview-banner');
    const bar = document.getElementById('banner-mobile-bar');
    if (!banner) return;

    if (bar && !bar._toggleBound) {
      bar._toggleBound = true;
      bar.setAttribute('role', 'button');
      bar.setAttribute('tabindex', '0');
      bar.setAttribute('aria-expanded', 'false');

      const onToggle = (e) => {
        if (e) {
          e.preventDefault();
          e.stopPropagation();
        }
        this.toggleBannerDetails();
      };

      bar.addEventListener('click', onToggle);
      bar.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          this.toggleBannerDetails();
        }
      });
    }

    try {
      const saved = localStorage.getItem('dockraft_banner_expanded');
      if (saved === '1') {
        banner.classList.add('expanded');
        if (bar) bar.setAttribute('aria-expanded', 'true');
        const hint = document.getElementById('banner-toggle-hint');
        if (hint) hint.textContent = typeof I18n !== 'undefined' ? I18n.t('banner_collapse', 'Ocultar') : 'Ocultar';
      }
    } catch(e) {}
  },

  toggleBannerDetails() {
    const banner = document.getElementById('server-overview-banner');
    const bar = document.getElementById('banner-mobile-bar');
    const hint = document.getElementById('banner-toggle-hint');
    if (!banner) return;
    const isExpanded = banner.classList.toggle('expanded');
    if (bar) {
      bar.setAttribute('aria-expanded', isExpanded ? 'true' : 'false');
    }
    if (hint) {
      hint.textContent = isExpanded 
        ? (typeof I18n !== 'undefined' ? I18n.t('banner_collapse', 'Ocultar') : 'Ocultar')
        : (typeof I18n !== 'undefined' ? I18n.t('banner_expand', 'Expandir') : 'Expandir');
    }
    try {
      localStorage.setItem('dockraft_banner_expanded', isExpanded ? '1' : '0');
    } catch(e) {}
  },

  setupTabs() {
    const tabs = document.querySelectorAll('.nav-btn');
    tabs.forEach(tab => {
      tab.addEventListener('click', () => {
        const target = tab.getAttribute('data-tab');
        this.switchTab(target);
      });
    });
  },

  switchTab(tabId) {
    this.activeTab = tabId;
    document.querySelectorAll('.nav-btn').forEach(btn => {
      btn.classList.toggle('active', btn.getAttribute('data-tab') === tabId);
    });
    document.querySelectorAll('.tab-pane').forEach(pane => {
      pane.classList.toggle('active', pane.id === `tab-${tabId}`);
    });

    // Auto-scroll active tab into view inside .nav-tabs container ONLY (never scroll global window/page)
    const activeBtn = document.querySelector(`.nav-btn[data-tab="${tabId}"]`);
    const navContainer = document.querySelector('.nav-tabs');
    if (activeBtn && navContainer && navContainer.scrollWidth > navContainer.clientWidth) {
      const scrollTarget = activeBtn.offsetLeft - (navContainer.clientWidth / 2) + (activeBtn.offsetWidth / 2);
      navContainer.scrollTo({
        left: Math.max(0, scrollTarget),
        behavior: 'smooth'
      });
    }

    // Safety guard: Ensure document/window is never horizontally displaced on compact screens
    if (window.scrollX !== 0) {
      window.scrollTo({ left: 0, top: window.scrollY });
    }

    // Refresh content for selected tab
    if (tabId === 'metrics') {
      if (typeof Metrics !== 'undefined') Metrics.loadMetrics();
    } else {
      if (typeof Metrics !== 'undefined') Metrics.stopLivePolling();
    }

    if (tabId === 'players') {
      if (typeof Players !== 'undefined') Players.loadPlayers();
    } else {
      if (typeof Players !== 'undefined') Players.stopPolling();
    }

    if (tabId === 'files') {
      const targetPath = (typeof Files !== 'undefined' && Files.currentPath !== undefined)
        ? Files.currentPath
        : (sessionStorage.getItem('dockraft_files_current_path') || '');
      if (typeof Files !== 'undefined' && Files.loadDirectory) {
        Files.loadDirectory(targetPath);
      }
    } else {
      if (typeof Files !== 'undefined' && Files.hideContextMenu) Files.hideContextMenu();
    }
    
    if (tabId === 'installer') {
      Installer.loadInstaller();
    } else if (tabId === 'settings') {
      Settings.loadSettings();
    } else if (tabId === 'backups') {
      Backups.loadBackups();
    } else if (tabId === 'tasks') {
      Tasks.loadTasks();
    } else if (tabId === 'webhooks') {
      Webhooks.loadConfig();
    } else if (tabId === 'logs') {
      if (typeof Logs !== 'undefined') {
        Logs.loadLogs();
        Logs.startPolling();
      }
    } else if (tabId === 'hub-servers' || tabId === 'hub-users') {
      if (typeof Admin !== 'undefined' && Admin.loadHub) Admin.loadHub();
      if (typeof Admin !== 'undefined' && Admin.stopNetworkPolling) Admin.stopNetworkPolling();
    } else if (tabId === 'hub-network') {
      if (typeof Admin !== 'undefined' && Admin.loadNetworkMonitor) Admin.loadNetworkMonitor();
    } else if (tabId === 'hub-notifications') {
      if (typeof Admin !== 'undefined' && Admin.loadNotificationsTab) Admin.loadNotificationsTab();
    } else if (tabId === 'hub-billing') {
      if (typeof Admin !== 'undefined' && Admin.loadBilling) Admin.loadBilling();
    } else if (tabId === 'hub-plans') {
      if (typeof Admin !== 'undefined' && Admin.loadPlansAndSmtp) Admin.loadPlansAndSmtp();
    } else if (tabId === 'hub-create-server') {
      if (typeof Admin !== 'undefined' && Admin.loadCreateServerTab) Admin.loadCreateServerTab();
    }

    if (tabId !== 'hub-network' && typeof Admin !== 'undefined' && Admin.stopNetworkPolling) {
      Admin.stopNetworkPolling();
    }

    if (tabId !== 'logs' && typeof Logs !== 'undefined') {
      Logs.stopPolling();
    }
  },

  initModules() {
    Console.init();
    if (typeof Tasks !== 'undefined') Tasks.init();
    if (typeof Logs !== 'undefined' && !Logs._initialized) Logs.init();
    if (typeof Metrics !== 'undefined' && !Metrics._initialized) Metrics.init();
    if (typeof Installer !== 'undefined' && !Installer._initialized) Installer.init();
    if (this.viewMode === 'server') {
      this.loadServerAlerts();
    }
  },

  async checkAuth() {
    try {
      const res = await fetch('/api/auth/status');
      if (res.status === 401) {
        this.handleSessionExpired();
        return;
      }
      const data = await window.readApiJson(res, 'Error checking authentication status');
      this.authRequired = data.auth_required;
      if (data.session_timeout_minutes !== undefined && data.session_timeout_minutes !== null) {
        this.sessionTimeoutMinutes = Number(data.session_timeout_minutes);
      }
      if (this.authRequired) {
        this.setupSessionMonitoring(this.sessionTimeoutMinutes);
      }
      this.initModules();
    } catch (e) {
      console.warn("Auth check error:", e);
      this.initModules();
    }
  },

  setupSessionMonitoring(timeoutMinutes) {
    if (timeoutMinutes !== undefined && timeoutMinutes !== null && Number(timeoutMinutes) >= 0) {
      this.sessionTimeoutMinutes = Number(timeoutMinutes);
    }
    const now = Date.now();
    this.lastActivityTime = now;
    this.hasRecentActivity = false;
    this._sessionExpiring = false;
    let lastStorageWrite = 0;

    const persistActivity = (ts) => {
      if (ts - lastStorageWrite < 5000) return;
      lastStorageWrite = ts;
      try {
        localStorage.setItem('dockraft_last_activity', String(ts));
      } catch (_) {}
    };
    persistActivity(now);

    // Track user interactions across tabs
    const onActivity = () => {
      const t = Date.now();
      this.lastActivityTime = t;
      this.hasRecentActivity = true;
      persistActivity(t);
    };

    const onStorage = (ev) => {
      if (ev && ev.key === 'dockraft_last_activity' && ev.newValue) {
        const synced = Number(ev.newValue);
        if (synced > this.lastActivityTime) {
          this.lastActivityTime = synced;
        }
      }
    };

    const onVisibility = () => {
      if (!document.hidden) {
        const stillValid = !this.checkSessionInactivity();
        if (stillValid && this.authRequired) {
          const ts = Date.now();
          this.lastActivityTime = ts;
          this.hasRecentActivity = true;
          persistActivity(ts);
          this.refreshSession();
        }
      }
    };

    // Register listeners exactly once per session (removing previous duplicates if
    // setupSessionMonitoring is re-invoked after saving a new timeout).
    if (this._sessionActivityHandler) {
      ['mousedown', 'mousemove', 'keydown', 'scroll', 'touchstart', 'pointerdown'].forEach(evt => {
        window.removeEventListener(evt, this._sessionActivityHandler);
      });
    }
    if (this._sessionVisibilityHandler) {
      document.removeEventListener('visibilitychange', this._sessionVisibilityHandler);
    }
    if (this._sessionStorageHandler) {
      window.removeEventListener('storage', this._sessionStorageHandler);
    }
    this._sessionActivityHandler = onActivity;
    this._sessionVisibilityHandler = onVisibility;
    this._sessionStorageHandler = onStorage;

    ['mousedown', 'mousemove', 'keydown', 'scroll', 'touchstart', 'pointerdown'].forEach(evt => {
      window.addEventListener(evt, onActivity, { passive: true });
    });
    window.addEventListener('storage', onStorage);

    // Periodic watchdog checks for user inactivity (skip when sessionTimeoutMinutes === 0)
    if (this.sessionTimer) clearInterval(this.sessionTimer);
    if (this.sessionTimeoutMinutes > 0) {
      this.sessionTimer = setInterval(() => {
        this.checkSessionInactivity();
      }, 10000);
    }

    // Sliding refresh: keep cookie fresh cleanly without churning across tabs
    if (this.refreshTimer) clearInterval(this.refreshTimer);
    const refreshIntervalMs = this.sessionTimeoutMinutes > 0
      ? Math.max(60000, Math.min(300000, (this.sessionTimeoutMinutes * 60 * 1000) / 4))
      : 300000;
    this.refreshTimer = setInterval(() => {
      if (this.hasRecentActivity && this.authRequired) {
        this.refreshSession();
        this.hasRecentActivity = false;
      }
    }, refreshIntervalMs);

    // Immediate check & keepalive refresh on tab focus / wake
    document.addEventListener('visibilitychange', onVisibility);
  },

  _getLatestActivityTime() {
    let synced = 0;
    try {
      synced = Number(localStorage.getItem('dockraft_last_activity') || 0) || 0;
    } catch (_) {}
    if (synced > this.lastActivityTime) {
      this.lastActivityTime = synced;
    }
    return this.lastActivityTime;
  },

  checkSessionInactivity() {
    if (!this.authRequired || !this.sessionTimeoutMinutes || this.sessionTimeoutMinutes <= 0) {
      return false;
    }
    const idleSeconds = (Date.now() - this._getLatestActivityTime()) / 1000;
    const maxSeconds = this.sessionTimeoutMinutes * 60;
    if (idleSeconds >= maxSeconds) {
      this.handleSessionExpired();
      return true;
    }
    return false;
  },

  async refreshSession(force = false) {
    if (this._refreshPromise) {
      return this._refreshPromise;
    }
    const timeoutMs = (this.sessionTimeoutMinutes && this.sessionTimeoutMinutes > 0)
      ? this.sessionTimeoutMinutes * 60 * 1000
      : 0;
    const minGapMs = timeoutMs > 0
      ? Math.max(15000, Math.min(300000, timeoutMs / 4))
      : 600000;
    try {
      const lastRef = Number(localStorage.getItem('dockraft_last_refresh') || 0) || 0;
      if (!force && (Date.now() - lastRef < minGapMs)) return;
      localStorage.setItem('dockraft_last_refresh', String(Date.now()));
    } catch (_) {}

    this._refreshPromise = (async () => {
      try {
        const res = await fetch('/api/auth/refresh', { method: 'POST' });
        if (res && res.ok) {
          try {
            localStorage.setItem('dockraft_last_refresh', String(Date.now()));
          } catch (_) {}
          window.dispatchEvent(new Event('dockraft:session_refreshed'));
        }
      } catch (_) {}
    })().finally(() => {
      this._refreshPromise = null;
    });
    return this._refreshPromise;
  },

  async handleSessionExpired(options = {}) {
    if (this._sessionExpiring) return;
    this._sessionExpiring = true;
    if (this.sessionTimer) clearInterval(this.sessionTimer);
    if (this.refreshTimer) clearInterval(this.refreshTimer);
    if (!options || !options.skipLogout) {
      try {
        await fetch('/api/auth/logout', { method: 'POST' });
      } catch (_) {}
    }
    window.location.href = '/login?expired=1';
  },

  async logout() {
    if (this.sessionTimer) clearInterval(this.sessionTimer);
    if (this.refreshTimer) clearInterval(this.refreshTimer);
    try {
      await fetch('/api/auth/logout', { method: 'POST' });
    } catch (e) {
      console.warn("Logout error:", e);
    }
    window.location.href = '/login';
  },

  openEulaModal() {
    const modal = document.getElementById('eula-modal');
    if (modal) modal.classList.add('open');
  },

  closeEulaModal() {
    const modal = document.getElementById('eula-modal');
    if (modal) modal.classList.remove('open');
  },

  async acceptEula() {
    try {
      const res = await fetch('/api/server/eula', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ accepted: true })
      });
      if (res.ok) {
        this.closeEulaModal();
        this.showToast(I18n.t('t_app_eula_accepted', 'EULA aceptado correctamente'), 'success');
        // Auto start server if on console tab
        if (typeof Console !== 'undefined' && Console.serverAction) {
          Console.serverAction('start');
        }
      }
    } catch (e) {
      this.showToast(I18n.t('t_app_eula_error', 'Error al aceptar el EULA'), 'danger');
    }
  },

  async rejectEula() {
    try {
      await fetch('/api/server/eula', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ accepted: false })
      });
      this.closeEulaModal();
      this.showToast(I18n.t('t_app_eula_rejected', 'EULA rechazado. Minecraft no se iniciará.'), 'warning');
    } catch (e) {
      this.closeEulaModal();
    }
  },

  togglePasswordVisibility() {
    const input = document.getElementById('login-password-input');
    const btn = document.getElementById('login-password-toggle');
    if (!input) return;
    if (input.type === 'password') {
      input.type = 'text';
      if (btn) btn.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';
    } else {
      input.type = 'password';
      if (btn) btn.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>';
    }
  },

  async login(password) {
    const btn = document.getElementById('btn-login-submit');
    const input = document.getElementById('login-password-input');
    const errorEl = document.getElementById('login-error-msg');
    const card = document.getElementById('login-card');

    if (!password) {
      if (errorEl) {
        errorEl.textContent = I18n.t('t_app_login_need_password', 'Por favor ingresa la contraseña de administrador.');
        errorEl.style.display = 'block';
      }
      return;
    }

    if (errorEl) errorEl.style.display = 'none';
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = '<span class="spin-icon">↻</span> ' + I18n.t('t_app_login_verifying', 'Verificando...');
    }

    try {
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password })
      });
      if (res.ok) {
        const modal = document.getElementById('login-modal');
        if (modal) modal.classList.remove('open');
        this.showToast(I18n.t('t_app_welcome', '¡Bienvenido a Dockraft!'), 'success');
        if (input) input.value = '';
        Console.init();
      } else {
        if (card) {
          card.classList.remove('shake');
          void card.offsetWidth;
          card.classList.add('shake');
        }
        if (errorEl) {
          errorEl.textContent = I18n.t('t_app_login_wrong', 'Contraseña incorrecta. Inténtalo de nuevo.');
          errorEl.style.display = 'block';
        }
        if (input) {
          input.focus();
          input.select();
        }
      }
    } catch (e) {
      if (errorEl) {
        errorEl.textContent = I18n.t('t_app_login_conn_error', 'Error de conexión con el servidor Dockraft.');
        errorEl.style.display = 'block';
      }
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = I18n.t('t_app_login_submit', 'Ingresar a Dockraft →');
      }
    }
  },

  showToast(message, type = 'info') {
    const normalizedType = type === 'error' ? 'danger' : type;
    const key = String(message);
    let container = document.getElementById('toast-container');
    if (!container) {
      // Fallback: create the container if somehow missing
      container = document.createElement('div');
      container.id = 'toast-container';
      container.className = 'toast-container';
      document.body.appendChild(container);
    }

    // Do not spam identical messages: refresh the existing toast instead.
    const existing = Array.from(container.children).find(el => el.dataset.msg === key);
    if (existing) {
      this._armToastTimer(existing);
      return;
    }

    // Limit maximum toasts to 3
    while (container.children.length >= 3) {
      container.removeChild(container.firstChild);
    }

    const typeStyles = {
      success: { bg: '#238636', border: '#2ea043' },
      danger:  { bg: '#da3633', border: '#f85149' },
      warning: { bg: '#9e6a03', border: '#d29922' },
      info:    { bg: '#1f6feb', border: '#388bfd' },
    };
    const style = typeStyles[normalizedType] || typeStyles.info;

    const toast = document.createElement('div');
    toast.dataset.msg = key;
    toast.className = 'dockraft-toast';
    toast.style.cssText = `
      position: relative;
      display: flex;
      align-items: flex-start;
      gap: 8px;
      background: ${style.bg};
      border: 1px solid ${style.border};
      color: white;
      padding: 10px 12px 10px 16px;
      border-radius: 6px;
      font-size: 0.85rem;
      font-weight: 500;
      box-shadow: 0 4px 12px rgba(0,0,0,0.5);
      animation: fadeIn 0.15s ease-out;
      max-width: 320px;
      word-break: break-word;
    `;

    const text = document.createElement('span');
    text.style.cssText = 'flex: 1; min-width: 0; word-break: break-word;';
    text.textContent = message;

    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'toast-close';
    close.setAttribute('aria-label', 'Cerrar notificación');
    close.title = 'Cerrar';
    close.innerHTML = '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>';
    close.addEventListener('click', () => this.dismissToast(toast));

    toast.appendChild(text);
    toast.appendChild(close);
    container.appendChild(toast);

    // Pause the auto-dismiss timer while the mouse is over the toast.
    toast.addEventListener('mouseenter', () => this._clearToastTimer(toast));
    toast.addEventListener('mouseleave', () => this._armToastTimer(toast));
    this._armToastTimer(toast);
  },

  _clearToastTimer(toast) {
    if (toast.__autoCloseTimer) {
      clearTimeout(toast.__autoCloseTimer);
      toast.__autoCloseTimer = null;
    }
  },

  _armToastTimer(toast, ms = 4000) {
    this._clearToastTimer(toast);
    toast.__autoCloseTimer = setTimeout(() => this.dismissToast(toast), ms);
  },

  dismissToast(toast) {
    if (!toast || !toast.isConnected) return;
    this._clearToastTimer(toast);
    toast.style.opacity = '0';
    toast.style.transition = 'opacity 0.25s ease';
    setTimeout(() => {
      if (toast.isConnected) toast.remove();
    }, 250);
  },

  ensureConfirmModal() {
    let modal = document.getElementById('modal-app-confirm');
    if (modal) return modal;

    modal = document.createElement('div');
    modal.className = 'modal-backdrop modal-dialog-backdrop';
    modal.id = 'modal-app-confirm';
    modal.style.zIndex = '1200';
    modal.innerHTML = `
      <div class="modal-box modal-dialog-box" style="max-width: 480px;">
        <div class="modal-header" style="padding: 16px 20px; border-bottom: 1px solid #30363d;">
          <div style="display: flex; align-items: center; gap: 12px;">
            <div id="modal-confirm-icon" style="width: 36px; height: 36px; border-radius: 8px; display: flex; align-items: center; justify-content: center; flex-shrink: 0;"></div>
            <h3 id="modal-confirm-title-text" style="font-size: 1.05rem; font-weight: 600; color: #f0f6fc; margin: 0;">Confirmación</h3>
          </div>
          <button class="action-icon-btn" id="modal-confirm-btn-close" type="button" aria-label="Cerrar">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
          </button>
        </div>
        <div class="modal-body" style="padding: 20px;">
          <div id="modal-confirm-message" style="font-size: 0.92rem; line-height: 1.6; color: #cbd5e1; white-space: pre-line; word-break: break-word;"></div>
        </div>
        <div class="modal-footer" style="padding: 14px 20px; border-top: 1px solid #30363d; display: flex; justify-content: flex-end; gap: 10px;">
          <button type="button" class="btn btn-outline" id="modal-confirm-btn-cancel">Cancelar</button>
          <button type="button" class="btn btn-danger" id="modal-confirm-btn-ok">Confirmar</button>
        </div>
      </div>
    `;
    document.body.appendChild(modal);
    return modal;
  },

  ensurePromptModal() {
    let modal = document.getElementById('modal-app-prompt');
    if (modal) return modal;

    modal = document.createElement('div');
    modal.className = 'modal-backdrop modal-dialog-backdrop';
    modal.id = 'modal-app-prompt';
    modal.style.zIndex = '1200';
    modal.innerHTML = `
      <div class="modal-box modal-dialog-box" style="max-width: 480px;">
        <div class="modal-header" style="padding: 16px 20px; border-bottom: 1px solid #30363d;">
          <div style="display: flex; align-items: center; gap: 12px;">
            <div id="modal-prompt-icon" style="width: 36px; height: 36px; border-radius: 8px; background: rgba(56, 139, 253, 0.15); border: 1px solid rgba(56, 139, 253, 0.3); display: flex; align-items: center; justify-content: center; flex-shrink: 0;">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#58a6ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>
            </div>
            <h3 id="modal-prompt-title-text" style="font-size: 1.05rem; font-weight: 600; color: #f0f6fc; margin: 0;">Entrada Requerida</h3>
          </div>
          <button class="action-icon-btn" id="modal-prompt-btn-close" type="button" aria-label="Cerrar">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
          </button>
        </div>
        <div class="modal-body" style="padding: 20px;">
          <div id="modal-prompt-message" style="font-size: 0.92rem; line-height: 1.5; color: #cbd5e1; margin-bottom: 14px; white-space: pre-line; word-break: break-word;"></div>
          <div class="form-group" style="margin-bottom: 0;">
            <input type="text" class="form-input" id="modal-prompt-input" autocomplete="off" spellcheck="false" style="font-size: 0.95rem; padding: 9px 12px;">
          </div>
        </div>
        <div class="modal-footer" style="padding: 14px 20px; border-top: 1px solid #30363d; display: flex; justify-content: flex-end; gap: 10px;">
          <button type="button" class="btn btn-outline" id="modal-prompt-btn-cancel">Cancelar</button>
          <button type="button" class="btn btn-primary" id="modal-prompt-btn-ok">Aceptar</button>
        </div>
      </div>
    `;
    document.body.appendChild(modal);
    return modal;
  },

  confirm(options) {
    return new Promise((resolve) => {
      const modal = this.ensureConfirmModal();

      const opts = typeof options === 'string' ? { message: options } : (options || {});
      const isDanger = Boolean(opts.danger || opts.type === 'danger');
      const isWarning = Boolean(opts.warning || opts.type === 'warning');

      const titleEl = document.getElementById('modal-confirm-title-text');
      const iconEl = document.getElementById('modal-confirm-icon');
      const msgEl = document.getElementById('modal-confirm-message');
      const btnOk = document.getElementById('modal-confirm-btn-ok');
      const btnCancel = document.getElementById('modal-confirm-btn-cancel');
      const btnClose = document.getElementById('modal-confirm-btn-close');

      if (titleEl) titleEl.textContent = opts.title || (isDanger ? I18n.t('t_app_confirm_title_danger', 'Confirmación requerida') : I18n.t('t_app_confirm_title', 'Confirmar Acción'));
      if (msgEl) msgEl.textContent = opts.message || I18n.t('t_app_confirm_msg', '¿Estás seguro de continuar con esta acción?');

      if (btnOk) {
        btnOk.textContent = opts.confirmText || (isDanger ? I18n.t('t_app_confirm_ok_danger', 'Eliminar') : I18n.t('t_app_confirm_ok', 'Confirmar'));
        btnOk.className = isDanger ? 'btn btn-danger' : (isWarning ? 'btn btn-warning' : 'btn btn-primary');
      }
      if (btnCancel) {
        btnCancel.textContent = opts.cancelText || I18n.t('t_app_cancel', 'Cancelar');
      }

      if (iconEl) {
        if (isDanger) {
          iconEl.style.background = 'rgba(248, 81, 73, 0.15)';
          iconEl.style.border = '1px solid rgba(248, 81, 73, 0.3)';
          iconEl.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#f85149" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>';
        } else if (isWarning) {
          iconEl.style.background = 'rgba(210, 153, 34, 0.15)';
          iconEl.style.border = '1px solid rgba(210, 153, 34, 0.3)';
          iconEl.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#d29922" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>';
        } else {
          iconEl.style.background = 'rgba(56, 139, 253, 0.15)';
          iconEl.style.border = '1px solid rgba(56, 139, 253, 0.3)';
          iconEl.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#58a6ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>';
        }
      }

      let resolved = false;
      const finish = (result) => {
        if (resolved) return;
        resolved = true;
        modal.classList.remove('open');
        window.removeEventListener('keydown', onKeyDown);
        resolve(result);
      };

      const onKeyDown = (e) => {
        if (e.key === 'Escape') {
          e.preventDefault();
          finish(false);
        } else if (e.key === 'Enter') {
          if (document.activeElement === btnCancel) {
            e.preventDefault();
            finish(false);
          } else {
            e.preventDefault();
            finish(true);
          }
        }
      };

      if (btnOk) btnOk.onclick = () => finish(true);
      if (btnCancel) btnCancel.onclick = () => finish(false);
      if (btnClose) btnClose.onclick = () => finish(false);
      modal.onclick = (e) => {
        if (e.target === modal) finish(false);
      };

      window.addEventListener('keydown', onKeyDown);
      modal.classList.add('open');

      if (isDanger && btnCancel) {
        btnCancel.focus();
      } else if (btnOk) {
        btnOk.focus();
      }
    });
  },

  prompt(options) {
    return new Promise((resolve) => {
      const modal = this.ensurePromptModal();

      const opts = typeof options === 'string' ? { message: options } : (options || {});
      const titleEl = document.getElementById('modal-prompt-title-text');
      const msgEl = document.getElementById('modal-prompt-message');
      const inputEl = document.getElementById('modal-prompt-input');
      const btnOk = document.getElementById('modal-prompt-btn-ok');
      const btnCancel = document.getElementById('modal-prompt-btn-cancel');
      const btnClose = document.getElementById('modal-prompt-btn-close');

      if (titleEl) titleEl.textContent = opts.title || I18n.t('t_app_prompt_title', 'Entrada Requerida');
      if (msgEl) msgEl.textContent = opts.message || '';
      if (inputEl) {
        inputEl.placeholder = opts.placeholder || '';
        inputEl.value = opts.defaultValue || '';
      }
      if (btnOk) btnOk.textContent = opts.confirmText || I18n.t('t_app_ok', 'Aceptar');
      if (btnCancel) btnCancel.textContent = opts.cancelText || I18n.t('t_app_cancel', 'Cancelar');

      let resolved = false;
      const finish = (result) => {
        if (resolved) return;
        resolved = true;
        modal.classList.remove('open');
        window.removeEventListener('keydown', onKeyDown);
        resolve(result);
      };

      const onKeyDown = (e) => {
        if (e.key === 'Escape') {
          e.preventDefault();
          finish(null);
        } else if (e.key === 'Enter') {
          e.preventDefault();
          finish(inputEl ? inputEl.value : '');
        }
      };

      if (btnOk) btnOk.onclick = () => finish(inputEl ? inputEl.value : '');
      if (btnCancel) btnCancel.onclick = () => finish(null);
      if (btnClose) btnClose.onclick = () => finish(null);
      modal.onclick = (e) => {
        if (e.target === modal) finish(null);
      };

      window.addEventListener('keydown', onKeyDown);
      modal.classList.add('open');

      if (inputEl) {
        setTimeout(() => {
          inputEl.focus();
          inputEl.select();
        }, 50);
      }
    });
  },

  updateInstanceBadge(name) {
    if (this.viewMode !== 'server') return;
    const label = String(name || '').trim();
    if (!label) return;
    const badge = document.getElementById('sidebar-instance-name');
    if (badge) {
      badge.title = label;
      const span = badge.querySelector('.instance-badge-name');
      if (span) span.textContent = label;
    }
  },

  async openAccountModal() {
    const modal = document.getElementById('account-modal');
    if (!modal) return;
    const summaryEl = document.getElementById('account-profile-summary');
    const pwdSection = document.getElementById('account-password-section');
    const envNote = document.getElementById('account-env-admin-note');
    const errBox = document.getElementById('account-pwd-error');
    const profErrBox = document.getElementById('account-profile-error');
    const saveBtn = document.getElementById('btn-account-change-pwd');
    const curEl = document.getElementById('account-current-password');
    const newEl = document.getElementById('account-new-password');
    const confEl = document.getElementById('account-confirm-password');

    if (errBox) { errBox.textContent = ''; errBox.style.display = 'none'; }
    if (profErrBox) { profErrBox.textContent = ''; profErrBox.style.display = 'none'; }
    if (curEl) curEl.value = '';
    if (newEl) newEl.value = '';
    if (confEl) confEl.value = '';
    const bakBox = document.getElementById('account-2fa-backup-box');
    const confirmCodeEl = document.getElementById('account-2fa-confirm-code');
    const disablePwdEl = document.getElementById('account-2fa-disable-pwd');
    if (bakBox) bakBox.style.display = 'none';
    if (confirmCodeEl) confirmCodeEl.value = '';
    if (disablePwdEl) disablePwdEl.value = '';
    modal.classList.add('open');

    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    const _esc = (v) => String(v == null ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

    try {
      const res = await fetch('/api/auth/me');
      const me = await window.readApiJson(res);
      const canPwd = Boolean(me.can_change_password);
      if (pwdSection) pwdSection.style.display = canPwd ? 'block' : 'none';
      if (saveBtn) saveBtn.style.display = canPwd ? 'inline-flex' : 'none';
      if (envNote) envNote.style.display = canPwd ? 'none' : 'block';

      if (summaryEl) {
        const cycleMap = {
          none: _t('admin_cycle_none', 'Sin cobro'),
          monthly: _t('admin_cycle_monthly', 'Mensual'),
          quarterly: _t('admin_cycle_quarterly', 'Trimestral'),
          semiannual: _t('admin_cycle_semiannual', 'Semestral'),
          annual: _t('admin_cycle_annual', 'Anual')
        };
        const statusMap = {
          active: _t('admin_bstatus_active', 'Al día'),
          pending: _t('admin_bstatus_pending', 'Pendiente'),
          overdue: _t('admin_bstatus_overdue', 'Vencido'),
          free: _t('admin_bstatus_free', 'Cortesía')
        };
        const rows = [
          [_t('admin_field_username', 'Usuario'), me.username || '--']
        ];
        const fnEl = document.getElementById('account-profile-fullname');
        const emEl = document.getElementById('account-profile-email');
        const phEl = document.getElementById('account-profile-phone');
        if (fnEl) fnEl.value = me.full_name || '';
        if (emEl) emEl.value = me.email || '';
        if (phEl) phEl.value = me.phone || '';
        const srvBilling = this.multiUser && Array.isArray(me.servers_billing) ? me.servers_billing : [];
        if (srvBilling.length > 0) {
          srvBilling.forEach(sb => {
            const planLbl = sb.plan_name ? ` [${sb.plan_name}]` : '';
            const amtTxt = Number(sb.billing_amount || 0) > 0
              ? `${Number(sb.billing_amount).toFixed(2)} ${sb.billing_currency || 'USD'} (${cycleMap[sb.billing_cycle || 'monthly'] || sb.billing_cycle})`
              : _t('admin_bstatus_free', 'Cortesía');
            const stTxt = statusMap[sb.billing_status || 'active'] || sb.billing_status;
            const dueTxt = sb.next_billing_date ? ` · ${sb.next_billing_date}` : '';
            rows.push([
              `${sb.name}${planLbl}`,
              `${amtTxt} · ${stTxt}${dueTxt}`
            ]);
          });
        } else if (this.multiUser && me.billing_cycle && me.billing_cycle !== 'none') {
          rows.push([
            _t('admin_field_billing_cycle', 'Ciclo de facturación'),
            `${cycleMap[me.billing_cycle] || me.billing_cycle}${Number(me.billing_amount || 0) > 0 ? ` (${Number(me.billing_amount).toFixed(2)} ${me.billing_currency || 'USD'})` : ''}`
          ]);
          rows.push([_t('admin_field_next_billing', 'Próximo cobro'), me.next_billing_date || '--']);
          rows.push([_t('admin_field_billing_status', 'Estado de pago'), statusMap[me.billing_status || 'active'] || me.billing_status]);
        }
        summaryEl.innerHTML = rows.map(([lbl, val]) =>
          `<div class="account-info-item"><span class="account-info-label">${_esc(lbl)}</span><strong class="account-info-val">${_esc(val)}</strong></div>`
        ).join('');
      }
      await this.loadAccountSecurity();
      await this.loadAccountSessions();
    } catch (e) {
      if (errBox) {
        errBox.textContent = e.message || 'Error';
        errBox.style.display = 'block';
      }
    }
  },

  closeAccountModal() {
    const modal = document.getElementById('account-modal');
    if (modal) modal.classList.remove('open');
  },

  async saveOwnProfile() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    const errBox = document.getElementById('account-profile-error');
    const btn = document.getElementById('btn-account-save-profile');
    const full_name = (document.getElementById('account-profile-fullname')?.value || '').trim();
    const email = (document.getElementById('account-profile-email')?.value || '').trim();
    const phone = (document.getElementById('account-profile-phone')?.value || '').trim();

    if (errBox) { errBox.textContent = ''; errBox.style.display = 'none'; }
    if (email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
      if (errBox) {
        errBox.textContent = _t('account_profile_err_email', 'El correo electrónico no tiene un formato válido.');
        errBox.style.display = 'block';
      }
      return;
    }

    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/auth/me', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ full_name, email, phone })
      });
      await window.readApiJson(res, 'Error actualizando perfil');
      this.showToast(_t('account_profile_saved_ok', 'Perfil actualizado correctamente.'), 'success');
    } catch (e) {
      if (errBox) {
        errBox.textContent = e.message || 'Error';
        errBox.style.display = 'block';
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  async changeOwnPassword() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    const curEl = document.getElementById('account-current-password');
    const newEl = document.getElementById('account-new-password');
    const confEl = document.getElementById('account-confirm-password');
    const errBox = document.getElementById('account-pwd-error');
    const btn = document.getElementById('btn-account-change-pwd');

    const currentPassword = curEl ? curEl.value : '';
    const newPassword = newEl ? newEl.value : '';
    const confirmPassword = confEl ? confEl.value : '';

    const showErr = (msg) => {
      if (errBox) { errBox.textContent = msg; errBox.style.display = 'block'; }
      this.showToast(msg, 'danger');
    };
    if (errBox) { errBox.textContent = ''; errBox.style.display = 'none'; }

    if (!currentPassword) {
      return showErr(_t('account_err_current_required', 'Ingresa tu contraseña actual.'));
    }
    if (newPassword.length < 6) {
      return showErr(_t('admin_err_password_min', 'La contraseña debe tener al menos 6 caracteres.'));
    }
    if (newPassword !== confirmPassword) {
      return showErr(_t('account_err_pwd_mismatch', 'Las contraseñas nuevas no coinciden.'));
    }

    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/auth/change-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword })
      });
      await window.readApiJson(res);
      this.showToast(_t('account_pwd_changed_ok', 'Contraseña actualizada correctamente'), 'success');
      this.closeAccountModal();
    } catch (e) {
      showErr(e.message || 'Error');
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  async loadServerAlerts() {
    const box = document.getElementById('banner-resource-alerts');
    if (!box) return;
    try {
      const res = await fetch('/api/server/alerts');
      if (!res.ok) return;
      const data = await res.json();
      this.renderServerAlerts(Array.isArray(data.alerts) ? data.alerts : []);
    } catch (_) {}
  },

  renderServerAlerts(alerts) {
    const box = document.getElementById('banner-resource-alerts');
    if (!box) return;
    const esc = (s) => String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
    const dismissLabel = (typeof I18n !== 'undefined' && I18n.t)
      ? I18n.t('banner_alert_dismiss', 'Entendido')
      : 'Entendido';
    box.innerHTML = (alerts || []).map(al => {
      const sev = al.severity === 'danger' ? 'danger' : 'warning';
      const ts = al.created_at ? `<span class="banner-resource-alert-time">${esc(String(al.created_at).slice(0, 16).replace('T', ' '))} UTC</span>` : '';
      return `<div class="banner-resource-alert severity-${sev}" data-alert-id="${Number(al.id)}">
        <div class="banner-resource-alert-body">
          <div class="banner-resource-alert-head">
            <span class="banner-resource-alert-dot"></span>
            <strong>${esc(al.title)}</strong>
            ${ts}
          </div>
          <div class="banner-resource-alert-msg">${esc(al.message)}</div>
        </div>
        <button type="button" class="btn btn-outline btn-xs" onclick="App.dismissServerAlert(${Number(al.id)})">${esc(dismissLabel)}</button>
      </div>`;
    }).join('');
  },

  async dismissServerAlert(alertId) {
    try {
      const res = await fetch(`/api/server/alerts/${encodeURIComponent(alertId)}/dismiss`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      });
      if (!res.ok) return;
      const el = document.querySelector(`#banner-resource-alerts [data-alert-id="${Number(alertId)}"]`);
      if (el) el.remove();
    } catch (_) {}
  },

  async loadAccountSecurity() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    try {
      const [stRes, pkRes] = await Promise.all([fetch('/api/auth/2fa/status'), fetch('/api/auth/passkeys')]);
      if (stRes.ok) {
        const st = await stRes.json();
        const badge = document.getElementById('account-2fa-badge');
        const enArea = document.getElementById('account-2fa-enable-area');
        const disArea = document.getElementById('account-2fa-disable-area');
        const setupBox = document.getElementById('account-2fa-setup-box');
        if (setupBox) setupBox.style.display = 'none';
        if (st.totp_enabled) {
          if (badge) { badge.textContent = _t('account_2fa_status_active', 'Activo'); badge.style.color = '#7ee787'; }
          if (enArea) enArea.style.display = 'none';
          if (disArea) disArea.style.display = 'block';
        } else {
          if (badge) { badge.textContent = _t('account_2fa_status_disabled', 'Desactivado'); badge.style.color = ''; }
          if (enArea) enArea.style.display = 'block';
          if (disArea) disArea.style.display = 'none';
        }
      }
      if (pkRes.ok) {
        const pkData = await pkRes.json();
        const listEl = document.getElementById('account-passkeys-list');
        if (listEl) {
          const items = Array.isArray(pkData.passkeys) ? pkData.passkeys : [];
          if (!items.length) {
            listEl.innerHTML = `<div style="font-size:0.8rem; color:var(--text-dim);">${_t('account_passkey_empty', 'No hay Passkeys registrados.')}</div>`;
          } else {
            const delLabel = _t('account_passkey_delete', 'Eliminar');
            listEl.innerHTML = items.map(pk => `<div style="display:flex; justify-content:space-between; align-items:center; padding:6px 10px; background:rgba(22,27,34,0.65); border:1px solid var(--border-color); border-radius:6px; font-size:0.82rem;">
              <span><strong>${window.escapeHtml ? window.escapeHtml(pk.name) : pk.name}</strong> <span style="color:var(--text-dim); font-size:0.74rem;">${pk.last_used_at ? '· ' + pk.last_used_at.slice(0, 10) : ''}</span></span>
              <button type="button" class="btn btn-danger btn-xs" onclick="App.deletePasskey(${Number(pk.id)})">${delLabel}</button>
            </div>`).join('');
          }
        }
      }
    } catch (_) {}
  },

  async start2FASetup() {
    try {
      const res = await fetch('/api/auth/2fa/setup', { method: 'POST' });
      const data = await window.readApiJson(res, 'Error iniciando 2FA');
      const box = document.getElementById('account-2fa-setup-box');
      const qr = document.getElementById('account-2fa-qr-img');
      const sec = document.getElementById('account-2fa-secret');
      const bakBox = document.getElementById('account-2fa-backup-box');
      if (bakBox) bakBox.style.display = 'none';
      if (qr && data.qr_data_uri) qr.src = data.qr_data_uri;
      if (sec) sec.textContent = data.secret || '';
      if (box) box.style.display = 'block';
    } catch (e) {
      this.showToast(e.message, 'danger');
    }
  },

  async confirm2FASetup() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    const code = document.getElementById('account-2fa-confirm-code')?.value.trim() || '';
    try {
      const res = await fetch('/api/auth/2fa/confirm', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code })
      });
      const data = await window.readApiJson(res, 'Código 2FA inválido');
      const bakBox = document.getElementById('account-2fa-backup-box');
      const bakList = document.getElementById('account-2fa-backup-codes');
      const _esc = (v) => String(v == null ? '' : v)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
      if (bakList && Array.isArray(data.backup_codes)) {
        bakList.innerHTML = data.backup_codes.map(c => `<code>${_esc(c)}</code>`).join('');
      }
      if (bakBox) bakBox.style.display = 'block';
      this.showToast(_t('account_2fa_activated_ok', '2FA activado correctamente. Guarda tus códigos de recuperación.'), 'success');
      await this.loadAccountSecurity();
    } catch (e) {
      this.showToast(e.message, 'danger');
    }
  },

  async disable2FA() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    const pwdEl = document.getElementById('account-2fa-disable-pwd');
    const val = pwdEl?.value.trim() || '';
    if (!val) {
      this.showToast(_t('account_2fa_disable_need_input', 'Ingresa tu contraseña o un código 2FA para desactivar.'), 'warning');
      return;
    }
    try {
      const res = await fetch('/api/auth/2fa/disable', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: val, code: val })
      });
      await window.readApiJson(res, 'No se pudo desactivar 2FA');
      if (pwdEl) pwdEl.value = '';
      const bakBox = document.getElementById('account-2fa-backup-box');
      if (bakBox) bakBox.style.display = 'none';
      this.showToast(_t('account_2fa_disabled_ok', '2FA desactivado.'), 'success');
      await this.loadAccountSecurity();
    } catch (e) {
      this.showToast(e.message, 'danger');
    }
  },

  _b64uToBuf(b64u) {
    const pad = '='.repeat((4 - (b64u.length % 4)) % 4);
    const bin = atob((b64u + pad).replace(/-/g, '+').replace(/_/g, '/'));
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return bytes.buffer;
  },

  _bufToB64u(buf) {
    const bytes = new Uint8Array(buf);
    let bin = '';
    for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
    return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  },

  async registerPasskey() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    if (!window.PublicKeyCredential || !navigator.credentials) {
      this.showToast(_t('account_passkey_unsupported', 'Tu navegador no soporta WebAuthn / Passkeys.'), 'danger');
      return;
    }
    const name = document.getElementById('account-passkey-name')?.value.trim() || 'Passkey';
    try {
      const optRes = await fetch('/api/auth/passkeys/register/options', { method: 'POST' });
      const optData = await window.readApiJson(optRes, 'Error preparando Passkey');
      const pubOpts = optData.options;
      pubOpts.challenge = this._b64uToBuf(pubOpts.challenge);
      pubOpts.user.id = this._b64uToBuf(pubOpts.user.id);
      if (Array.isArray(pubOpts.excludeCredentials)) {
        pubOpts.excludeCredentials = pubOpts.excludeCredentials.map(c => ({ ...c, id: this._b64uToBuf(c.id) }));
      }
      const cred = await navigator.credentials.create({ publicKey: pubOpts });
      if (!cred) return;
      const payload = {
        id: cred.id,
        rawId: this._bufToB64u(cred.rawId),
        type: cred.type,
        response: {
          attestationObject: this._bufToB64u(cred.response.attestationObject),
          clientDataJSON: this._bufToB64u(cred.response.clientDataJSON),
          transports: typeof cred.response.getTransports === 'function' ? cred.response.getTransports() : []
        }
      };
      const verRes = await fetch('/api/auth/passkeys/register/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ challenge_id: optData.challenge_id, credential: payload, name })
      });
      await window.readApiJson(verRes, 'Error verificando Passkey');
      const nameEl = document.getElementById('account-passkey-name');
      if (nameEl) nameEl.value = '';
      this.showToast(_t('account_passkey_registered_ok', 'Passkey registrado correctamente.'), 'success');
      await this.loadAccountSecurity();
    } catch (e) {
      if (e && e.name !== 'AbortError' && e.name !== 'NotAllowedError') {
        this.showToast(e.message || 'Error registrando Passkey', 'danger');
      }
    }
  },

  async deletePasskey(id) {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    try {
      const res = await fetch(`/api/auth/passkeys/${encodeURIComponent(id)}`, { method: 'DELETE' });
      await window.readApiJson(res, 'Error eliminando Passkey');
      this.showToast(_t('account_passkey_deleted_ok', 'Passkey eliminado.'), 'success');
      await this.loadAccountSecurity();
    } catch (e) {
      this.showToast(e.message, 'danger');
    }
  },

  async loadAccountSessions() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    const _esc = (v) => String(v == null ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    const listEl = document.getElementById('account-sessions-list');
    if (!listEl) return;
    try {
      const res = await fetch('/api/auth/sessions', { cache: 'no-store' });
      const data = await window.readApiJson(res);
      const sessions = Array.isArray(data.sessions) ? data.sessions : [];
      if (!sessions.length) {
        listEl.innerHTML = `<div class="field-hint">${_esc(_t('account_sessions_empty', 'Sin inicios de sesión registrados todavía.'))}</div>`;
        return;
      }
      const methodMap = {
        password: _t('account_sess_method_pwd', 'Contraseña'),
        '2fa': '2FA',
        passkey: 'Passkey'
      };
      listEl.innerHTML = sessions.map((s) => {
        const dt = (s.created_at || '').replace('T', ' ').slice(0, 16);
        const methodLbl = methodMap[s.method] || s.method || 'Contraseña';
        const statusBadge = s.revoked
          ? `<span class="badge badge-muted">${_esc(_t('account_sess_revoked', 'Cerrada'))}</span>`
          : (s.is_current
            ? `<span class="badge badge-success">${_esc(_t('account_sess_current', 'Sesión actual'))}</span>`
            : `<span class="badge">${_esc(_t('account_sess_active', 'Activa'))}</span>`);
        const actionBtn = s.revoked
          ? ''
          : `<button type="button" class="btn btn-danger btn-xs" onclick="App.revokeSession(${Number(s.id)}, ${s.is_current ? 'true' : 'false'})">${_esc(_t('account_sess_close_btn', 'Cerrar sesión'))}</button>`;
        return `<div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; padding:8px 10px; background:rgba(255,255,255,0.03); border:1px solid var(--border-color); border-radius:6px; font-size:0.8rem;">
          <div style="min-width:0; flex:1 1 200px;">
            <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
              <strong>${_esc(s.device || 'Navegador')}</strong>
              ${statusBadge}
            </div>
            <div style="font-size:0.74rem; color:var(--text-muted); margin-top:2px;">
              ${_esc(methodLbl)} · IP: ${_esc(s.ip_address || '--')} · ${_esc(dt)}
            </div>
          </div>
          ${actionBtn}
        </div>`;
      }).join('');
    } catch (_e) {
      listEl.innerHTML = '';
    }
  },

  async revokeSession(sessionId, isCurrent) {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    try {
      const res = await fetch(`/api/auth/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE' });
      const data = await window.readApiJson(res, 'Error cerrando sesión');
      if (isCurrent || data.was_current) {
        window.location.href = '/login';
        return;
      }
      this.showToast(_t('account_sess_closed_ok', 'Sesión cerrada correctamente.'), 'success');
      await this.loadAccountSessions();
    } catch (e) {
      this.showToast(e.message || 'Error', 'danger');
    }
  },

  async revokeOtherSessions() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    try {
      const res = await fetch('/api/auth/sessions/revoke-others', { method: 'POST' });
      const data = await window.readApiJson(res, 'Error cerrando otras sesiones');
      this.showToast(
        `${_t('account_sess_others_closed', 'Otras sesiones cerradas')}: ${Number(data.revoked_count || 0)}`,
        'success'
      );
      await this.loadAccountSessions();
    } catch (e) {
      this.showToast(e.message || 'Error', 'danger');
    }
  }
};

window.App = App;
window.showToast = (message, type = 'info') => App.showToast(message, type);
window.toggleBannerDetails = () => App.toggleBannerDetails();

document.addEventListener('DOMContentLoaded', () => {
  App.init();

  // Wire up logout button hover effect (inline style can't do :hover)
  const logoutBtn = document.getElementById('btn-logout');
  if (logoutBtn) {
    logoutBtn.addEventListener('mouseenter', () => {
      logoutBtn.style.color = '#f85149';
      logoutBtn.style.borderColor = '#da3633';
      logoutBtn.style.backgroundColor = 'rgba(218,54,51,0.1)';
    });
    logoutBtn.addEventListener('mouseleave', () => {
      logoutBtn.style.color = '#8b949e';
      logoutBtn.style.borderColor = '#30363d';
      logoutBtn.style.backgroundColor = 'transparent';
    });
    // Intercept to call POST /api/auth/logout before navigating
    logoutBtn.addEventListener('click', async (e) => {
      e.preventDefault();
      try {
        await fetch('/api/auth/logout', { method: 'POST' });
      } catch (_) {}
      window.location.href = '/login';
    });
  }
});
