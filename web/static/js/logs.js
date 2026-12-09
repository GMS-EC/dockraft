// Dockraft Activity & Console Audit Logs Script
const Logs = {
  logs: [],
  currentCategory: 'all',
  searchQuery: '',
  pollingTimer: null,
  autoRefresh: true,
  isFetching: false,
  currentPage: 1,
  pageSize: 25,

  _msg(es, en) {
    return (typeof I18n !== 'undefined' && I18n.currentLang === 'en') ? en : es;
  },

  async init() {
    this._initialized = true;
    this.setupEvents();
  },

  setupEvents() {
    // Search input listener is attached via HTML oninput
    if (!this._langListener) {
      this._langListener = true;
      window.addEventListener('dockraft:language_changed', () => this.render());
    }
  },

  async loadLogs(showToast = false) {
    if (this.isFetching) return;
    this.isFetching = true;

    try {
      const res = await fetch('/api/activity/logs?limit=500');
      const data = await window.readApiJson(
        res,
        this._msg('Error al consultar registros de actividad', 'Failed to fetch activity logs')
      );
      this.logs = data.logs || [];

      // Update counters
      const totalEl = document.getElementById('logs-total-count');
      const cmdsEl = document.getElementById('logs-commands-count');
      const sysEl = document.getElementById('logs-system-count');

      const total = this.logs.length;
      const cmds = this.logs.filter(l => l.category === 'console').length;
      const sys = this.logs.filter(l => l.category !== 'console').length;

      if (totalEl) totalEl.textContent = this._msg(`${total} registros`, `${total} records`);
      if (cmdsEl) cmdsEl.textContent = this._msg(`${cmds} comandos`, `${cmds} commands`);
      if (sysEl) sysEl.textContent = this._msg(`${sys} eventos`, `${sys} events`);

      this.render();

      if (showToast) {
        App.showToast(this._msg('Registros actualizados correctamente', 'Logs refreshed successfully'), 'info');
      }
    } catch (err) {
      console.warn("Could not load activity logs:", err);
      if (this.logs.length === 0) {
        this.render();
      }
      if (showToast) {
        App.showToast(err.message, 'danger');
      }
    } finally {
      this.isFetching = false;
    }
  },

  render() {
    const tbody = document.getElementById('logs-table-body');
    const emptyState = document.getElementById('logs-empty-state');
    const pageInfo = document.getElementById('logs-pagination-info');
    const controls = document.getElementById('logs-pagination-controls');
    if (!tbody) return;

    const q = (this.searchQuery || '').trim().toLowerCase();
    const cat = this.currentCategory;

    const filtered = this.logs.filter(item => {
      // Category filter ("errors" matches both category === 'errors' and any entry with status/level === 'error')
      if (cat === 'errors') {
        if (item.category !== 'errors' && (item.status || item.level) !== 'error') return false;
      } else if (cat !== 'all' && item.category !== cat) {
        return false;
      }

      // Text search filter
      if (q) {
        const strAction = (item.action || '').toLowerCase();
        const strMsg = (item.message || '').toLowerCase();
        const strDetail = (item.details || item.detail || '').toLowerCase();
        const strUser = (item.user || '').toLowerCase();
        if (!strAction.includes(q) && !strMsg.includes(q) && !strDetail.includes(q) && !strUser.includes(q)) {
          return false;
        }
      }
      return true;
    });

    const tableEl = tbody.closest('table');
    if (filtered.length === 0) {
      tbody.innerHTML = '';
      if (tableEl) tableEl.style.display = 'none';
      if (emptyState) emptyState.style.display = 'block';
      if (pageInfo) pageInfo.textContent = this._msg('Mostrando 0 registros', 'Showing 0 records');
      if (controls) controls.innerHTML = '';
      return;
    }

    if (tableEl) tableEl.style.display = '';
    if (emptyState) emptyState.style.display = 'none';

    // Pagination calculations
    const totalPages = Math.ceil(filtered.length / this.pageSize) || 1;
    if (this.currentPage > totalPages) this.currentPage = totalPages;
    if (this.currentPage < 1) this.currentPage = 1;

    const startIndex = (this.currentPage - 1) * this.pageSize;
    const endIndex = Math.min(startIndex + this.pageSize, filtered.length);
    const pageItems = filtered.slice(startIndex, endIndex);

    if (pageInfo) {
      const rangeText = (typeof I18n !== 'undefined' && I18n.fmt)
        ? I18n.fmt('logs_page_range', [startIndex + 1, endIndex, filtered.length])
        : `Mostrando ${startIndex + 1}–${endIndex} de ${filtered.length} registros`;
      pageInfo.textContent = (filtered.length !== this.logs.length)
        ? `${rangeText} (${this.logs.length} totales)`
        : rangeText;
    }

    this.renderPaginationControls(totalPages);

    tbody.innerHTML = pageItems.map(item => {
      const catBadge = this.formatCategoryBadge(item.category);
      const statusBadge = this.formatStatusBadge(item.status || item.level);
      const timeStr = this.formatTimestamp(item.timestamp);
      const detailHtml = this.formatDetail(item);
      const userStr = escapeHtml(item.user || 'admin');
      const actionStr = escapeHtml(this.formatAction(item.action));

      return `
        <tr style="border-bottom: 1px solid rgba(48, 54, 61, 0.5); font-size: 0.83rem;">
          <td style="color: var(--text-dim); white-space: nowrap; font-family: var(--font-mono); font-size: 0.78rem;">
            ${timeStr}
          </td>
          <td>${catBadge}</td>
          <td style="font-weight: 500; color: #c9d1d9;">${actionStr}</td>
          <td style="word-break: break-word;">${detailHtml}</td>
          <td>
            <span style="font-size: 0.76rem; color: #8b949e; background: rgba(110, 118, 129, 0.1); padding: 2px 6px; border-radius: 4px;">
              ${userStr}
            </span>
          </td>
          <td style="text-align: center;">${statusBadge}</td>
        </tr>
      `;
    }).join('');
  },

  renderPaginationControls(totalPages) {
    const container = document.getElementById('logs-pagination-controls');
    if (!container) return;

    if (totalPages <= 1) {
      container.innerHTML = '';
      return;
    }

    const cur = this.currentPage;
    const btnBase = 'padding: 3px 8px; font-size: 0.76rem; border-radius: 4px; border: 1px solid var(--border-color); background: var(--bg-secondary); color: var(--text-color); cursor: pointer; transition: all 0.15s ease;';
    const btnActive = 'padding: 3px 8px; font-size: 0.76rem; border-radius: 4px; border: 1px solid #388bfd; background: rgba(56, 139, 253, 0.2); color: #58a6ff; font-weight: 600; cursor: default;';
    const btnDisabled = 'padding: 3px 8px; font-size: 0.76rem; border-radius: 4px; border: 1px solid rgba(48, 54, 61, 0.4); background: transparent; color: var(--text-dim); cursor: not-allowed; opacity: 0.4;';

    let html = '';

    // First button
    const firstDisabled = cur === 1;
    html += `<button class="btn btn-outline" style="${firstDisabled ? btnDisabled : btnBase}" ${firstDisabled ? 'disabled' : `onclick="Logs.changePage(1)"`} title="${I18n.t ? I18n.t('logs_page_first') : 'Primero'}">«</button>`;

    // Prev button
    const prevDisabled = cur === 1;
    html += `<button class="btn btn-outline" style="${prevDisabled ? btnDisabled : btnBase}" ${prevDisabled ? 'disabled' : `onclick="Logs.changePage(${cur - 1})"`} title="${I18n.t ? I18n.t('logs_page_prev') : 'Anterior'}">‹</button>`;

    // Numeric buttons with smart ellipsis
    const windowPages = [];
    const startP = Math.max(1, cur - 2);
    const endP = Math.min(totalPages, cur + 2);

    if (startP > 1) {
      windowPages.push(1);
      if (startP > 2) windowPages.push('...');
    }

    for (let p = startP; p <= endP; p++) {
      windowPages.push(p);
    }

    if (endP < totalPages) {
      if (endP < totalPages - 1) windowPages.push('...');
      windowPages.push(totalPages);
    }

    windowPages.forEach(p => {
      if (p === '...') {
        html += `<span style="padding: 2px 4px; color: var(--text-dim); font-size: 0.78rem;">...</span>`;
      } else if (p === cur) {
        html += `<button class="btn" style="${btnActive}">${p}</button>`;
      } else {
        html += `<button class="btn btn-outline" style="${btnBase}" onclick="Logs.changePage(${p})">${p}</button>`;
      }
    });

    // Next button
    const nextDisabled = cur === totalPages;
    html += `<button class="btn btn-outline" style="${nextDisabled ? btnDisabled : btnBase}" ${nextDisabled ? 'disabled' : `onclick="Logs.changePage(${cur + 1})"`} title="${I18n.t ? I18n.t('logs_page_next') : 'Siguiente'}">›</button>`;

    // Last button
    const lastDisabled = cur === totalPages;
    html += `<button class="btn btn-outline" style="${lastDisabled ? btnDisabled : btnBase}" ${lastDisabled ? 'disabled' : `onclick="Logs.changePage(${totalPages})"`} title="${I18n.t ? I18n.t('logs_page_last') : 'Último'}">»</button>`;

    container.innerHTML = html;
  },

  changePage(page) {
    this.currentPage = page;
    this.render();
  },

  changePageSize(size) {
    this.pageSize = Math.max(1, size || 25);
    this.currentPage = 1;
    this.render();
  },


  _t(key, fallback) {
    return (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(key, fallback) : fallback;
  },

  formatCategoryBadge(cat) {
    switch (cat) {
      case 'console':
        return `<span class="badge" style="background: rgba(163, 113, 247, 0.15); border: 1px solid #8957e5; color: #d2a8ff; font-size: 0.74rem; display: inline-flex; align-items: center; gap: 4px;"><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/></svg>${escapeHtml(this._t('logs_cat_console', 'Consola'))}</span>`;
      case 'players':
        return `<span class="badge" style="background: rgba(56, 189, 248, 0.15); border: 1px solid #38bdf8; color: #7dd3fc; font-size: 0.74rem; display: inline-flex; align-items: center; gap: 4px;"><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/></svg>${escapeHtml(this._t('logs_cat_players', 'Jugadores'))}</span>`;
      case 'errors':
        return `<span class="badge" style="background: rgba(248, 81, 73, 0.18); border: 1px solid #f85149; color: #fca5a5; font-size: 0.74rem; display: inline-flex; align-items: center; gap: 4px;"><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>${escapeHtml(this._t('logs_cat_errors', 'Errores'))}</span>`;
      case 'server':
        return `<span class="badge" style="background: rgba(46, 160, 67, 0.15); border: 1px solid #2ea043; color: #3fb950; font-size: 0.74rem; display: inline-flex; align-items: center; gap: 4px;"><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="2" width="20" height="8" rx="2" ry="2"/><rect x="2" y="14" width="20" height="8" rx="2" ry="2"/><line x1="6" y1="6" x2="6.01" y2="6"/><line x1="6" y1="18" x2="6.01" y2="18"/></svg>${escapeHtml(this._t('logs_cat_server', 'Servidor'))}</span>`;
      case 'backup':
        return `<span class="badge" style="background: rgba(56, 139, 253, 0.15); border: 1px solid #388bfd; color: #58a6ff; font-size: 0.74rem; display: inline-flex; align-items: center; gap: 4px;"><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><polyline points="17 21 17 13 7 13 7 21"/><polyline points="7 3 7 8 15 8"/></svg>${escapeHtml(this._t('logs_cat_backup', 'Respaldo'))}</span>`;
      case 'update':
        return `<span class="badge" style="background: rgba(45, 212, 191, 0.15); border: 1px solid #2dd4bf; color: #5eead4; font-size: 0.74rem; display: inline-flex; align-items: center; gap: 4px;"><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>${escapeHtml(this._t('logs_cat_update', 'Actualización'))}</span>`;
      case 'security':
        return `<span class="badge" style="background: rgba(248, 81, 73, 0.15); border: 1px solid #f85149; color: #ff7b72; font-size: 0.74rem; display: inline-flex; align-items: center; gap: 4px;"><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>${escapeHtml(this._t('logs_cat_security', 'Seguridad'))}</span>`;
      case 'tasks':
        return `<span class="badge" style="background: rgba(227, 179, 65, 0.15); border: 1px solid #d29922; color: #f2cc60; font-size: 0.74rem; display: inline-flex; align-items: center; gap: 4px;"><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>${escapeHtml(this._t('logs_cat_tasks', 'Tarea'))}</span>`;
      default:
        return `<span class="badge" style="font-size: 0.74rem;">${escapeHtml(cat || 'general')}</span>`;
    }
  },

  formatStatusBadge(level) {
    switch (level) {
      case 'success':
        return `<span class="badge badge-success" style="font-size: 0.72rem;">${escapeHtml(this._t('logs_status_success', 'Éxito'))}</span>`;
      case 'error':
        return `<span class="badge badge-danger" style="font-size: 0.72rem;">${escapeHtml(this._t('logs_status_error', 'Error'))}</span>`;
      case 'warning':
        return `<span class="badge badge-warning" style="font-size: 0.72rem;">${escapeHtml(this._t('logs_status_warning', 'Aviso'))}</span>`;
      default:
        return `<span class="badge" style="background: rgba(110, 118, 129, 0.2); border: 1px solid #30363d; color: #8b949e; font-size: 0.72rem;">${escapeHtml(this._t('logs_status_info', 'Info'))}</span>`;
    }
  },

  formatTimestamp(ts) {
    if (!ts) return '--';
    try {
      const d = new Date(ts);
      if (isNaN(d.getTime())) return escapeHtml(ts);
      const locale = (typeof I18n !== 'undefined' && I18n.currentLang === 'en') ? 'en-US' : 'es-ES';
      return d.toLocaleString(locale, {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false
      });
    } catch (e) {
      return escapeHtml(ts);
    }
  },

  _translateBackendText(text) {
    if (!text) return '';
    const raw = String(text);
    if (typeof I18n === 'undefined' || I18n.currentLang !== 'en') return raw;
    const exactMap = {
      'Inicio de sesión exitoso': 'Successful sign in',
      'Fallo de autenticación': 'Authentication failed',
      'Cierre de sesión': 'Sign out',
      'Sesión cerrada por el usuario': 'Session closed by user',
      'Inicio de servidor': 'Server started',
      'Parada de servidor': 'Server stopped',
      'Forzar apagado (Kill)': 'Force stop (Kill)',
      'Copia creada': 'Backup created',
      'Copia restaurada': 'Backup restored',
      'Copia eliminada': 'Backup deleted',
      'Actualización aplicada': 'Update applied',
      'Tarea programada': 'Scheduled task',
      'Comando ejecutado': 'Command executed',
      'Comando in-game': 'In-game command',
      'Jugador conectado': 'Player joined',
      'Jugador desconectado': 'Player left',
      'Error del servidor': 'Server error',
      'Diagnóstico de caída': 'Crash diagnostic',
      'Configuración actualizada': 'Configuration updated',
      'server.properties actualizado': 'server.properties updated'
    };
    if (exactMap[raw]) return exactMap[raw];
    let out = raw;
    out = out.replace(/^Usuario '([^']+)' conectado \(IP: ([^)]+)\)$/, "User '$1' signed in (IP: $2)");
    out = out.replace(/^Intento fallido para usuario '([^']+)' \(IP: ([^)]+)\)$/, "Failed login attempt for user '$1' (IP: $2)");
    return out;
  },

  formatAction(act) {
    if (!act) return this._t('logs_event_default', 'Evento');
    const isEn = typeof I18n !== 'undefined' && I18n.currentLang === 'en';
    const dict = isEn ? {
      'command_executed': 'Command executed',
      'server_start': 'Server started',
      'server_stop': 'Server stopped',
      'server_kill': 'Force stop (Kill)',
      'backup_created': 'Backup created',
      'backup_restored': 'Backup restored',
      'backup_deleted': 'Backup deleted',
      'server_update': 'Update applied',
      'login_success': 'Successful sign in',
      'login_failed': 'Authentication failed',
      'logout': 'Sign out',
      'task_run': 'Scheduled task'
    } : {
      'command_executed': 'Comando ejecutado',
      'server_start': 'Inicio de servidor',
      'server_stop': 'Parada de servidor',
      'server_kill': 'Forzar apagado (Kill)',
      'backup_created': 'Copia creada',
      'backup_restored': 'Copia restaurada',
      'backup_deleted': 'Copia eliminada',
      'server_update': 'Actualización aplicada',
      'login_success': 'Inicio de sesión',
      'login_failed': 'Fallo de autenticación',
      'logout': 'Cierre de sesión',
      'task_run': 'Tarea programada'
    };
    return dict[act] || this._translateBackendText(act);
  },

  formatDetail(item) {
    const rawDetail = item.details || item.detail || item.message || '';
    if (item.category === 'console') {
      const cleanCmd = String(rawDetail).replace(/^>\s*/, '');
      const cmd = escapeHtml(cleanCmd);
      return `
        <div style="display: inline-flex; align-items: center; gap: 6px; background: rgba(0, 0, 0, 0.35); padding: 3px 8px; border-radius: 4px; border: 1px solid rgba(163, 113, 247, 0.25);">
          <span style="color: #d2a8ff; font-family: var(--font-mono); font-size: 0.82rem;">&gt;</span>
          <code style="font-family: var(--font-mono); color: #79c0ff; font-size: 0.83rem; font-weight: 500;">${cmd}</code>
          <button data-cmd="${escapeHtml(cleanCmd)}" onclick="Logs.copyCommand(this.dataset.cmd)" title="${escapeHtml(this._t('logs_copy_cmd', 'Copiar comando'))}" style="background: none; border: none; color: #8b949e; cursor: pointer; padding: 2px 4px; display: inline-flex; align-items: center; font-size: 0.75rem;">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
          </button>
        </div>
      `;
    }

    const msgText = this._translateBackendText(item.message || '');
    const detailText = this._translateBackendText(rawDetail);
    const msg = escapeHtml(msgText);
    const detail = detailText && detailText !== msgText ? `<div style="font-size: 0.76rem; color: var(--text-dim); margin-top: 2px;">${escapeHtml(detailText)}</div>` : (msgText ? '' : escapeHtml(detailText));
    return `<div>${msg}${detail}</div>`;
  },

  copyCommand(cmd) {
    navigator.clipboard.writeText(cmd).then(() => {
      App.showToast(`Comando copiado: "${cmd}"`, 'info');
    }).catch(() => {
      App.showToast("No se pudo copiar al portapapeles", 'warning');
    });
  },

  setCategory(cat) {
    this.currentCategory = cat;
    this.currentPage = 1;
    document.querySelectorAll('.log-chip').forEach(chip => {
      chip.classList.toggle('active', chip.getAttribute('data-category') === cat);
    });
    this.render();
  },

  handleSearch(query) {
    this.searchQuery = query;
    this.currentPage = 1;
    this.render();
  },

  toggleAutoRefresh(enabled) {
    this.autoRefresh = enabled;
    if (enabled) {
      this.startPolling();
    } else {
      this.stopPolling();
    }
  },

  startPolling() {
    this.stopPolling();
    if (this.autoRefresh) {
      this.pollingTimer = setInterval(() => {
        if (App.activeTab === 'logs') {
          this.loadLogs(false);
        }
      }, 5000);
    }
  },

  stopPolling() {
    if (this.pollingTimer) {
      clearInterval(this.pollingTimer);
      this.pollingTimer = null;
    }
  },

  async clearLogs() {
    const ok = await App.confirm({
      title: this._msg('Vaciar Historial de Registros', 'Clear Log History'),
      message: this._msg(
        '¿Estás seguro de que deseas eliminar todo el historial de auditoría y comandos de consola?\n\nEsta acción no se puede deshacer.',
        'Are you sure you want to delete all audit and console command history?\n\nThis action cannot be undone.'
      ),
      confirmText: this._msg('Limpiar Todo', 'Clear All'),
      danger: true
    });
    if (!ok) return;

    try {
      const res = await fetch('/api/activity/clear', { method: 'POST' });
      await window.readApiJson(res, this._msg('Error al limpiar registros', 'Failed to clear logs'));
      App.showToast(this._msg('Historial de registros vaciado', 'Log history cleared'), 'success');
      await this.loadLogs();
    } catch (err) {
      App.showToast(err.message, 'danger');
    }
  },

  exportLogs(format = 'csv') {
    const link = document.createElement('a');
    link.href = `/api/activity/export?format=${format}`;
    link.download = `dockraft_audit_logs_${Date.now()}.${format}`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    App.showToast(
      this._msg(
        `Descargando registros en formato ${format.toUpperCase()}...`,
        `Downloading logs as ${format.toUpperCase()}...`
      ),
      'info'
    );
  }
};

window.Logs = Logs;

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => Logs.init());
} else {
  Logs.init();
}
