// Dockraft Players Management Controller
const Players = {
  playersList: [],
  bannedList: [],
  whitelistEnabled: false,
  whitelistCount: 0,
  filterText: '',
  pollTimer: null,
  pendingAction: null, // { type: 'kick'|'ban', player: string }
  loaded: false,

  tr(key, fallback) {
    return (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(key, fallback) : fallback;
  },

  trf(key, args, fallback) {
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
    // Localize the online KPI badge before the first fetch (uses current cached count)
    const badge = document.getElementById('players-online-badge');
    if (badge) {
      const onlineCount = this.playersList.filter(p => p.is_online).length;
      badge.textContent = this.trf('t_player_online_badge', [onlineCount], `${onlineCount} en línea`);
    }

    // Re-render the current tables (no toast, no network) when the language changes
    window.addEventListener('dockraft:language_changed', () => {
      const isActive = (typeof App === 'undefined' || App.activeTab === 'players');
      if (isActive && this.loaded && document.getElementById('players-table-body')) {
        this.render();
      }
    });
  },

  async loadPlayers() {
    await this.fetchPlayers();
    this.startPolling();
  },

  startPolling() {
    this.stopPolling();
    this.pollTimer = setInterval(() => {
      if (typeof App !== 'undefined' && App.activeTab === 'players') {
        this.fetchPlayers(true);
      }
    }, 8000);
  },

  stopPolling() {
    if (this.pollTimer) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
  },

  async fetchPlayers(isBackground = false) {
    try {
      const res = await fetch('/api/players/list');
      if (!res.ok) return;
      const data = await res.json();
      this.playersList = data.players || [];
      this.bannedList = data.banned || [];
      this.whitelistEnabled = Boolean(data.whitelist_enabled);
      this.whitelistCount = typeof data.whitelist_count === 'number'
        ? data.whitelist_count
        : this.playersList.filter(p => p.is_whitelisted).length;
      this.loaded = true;

      this.render();
    } catch (e) {
      if (!isBackground) {
        console.error("Players fetch error:", e);
      }
    }
  },

  filterPlayers() {
    const input = document.getElementById('players-search-input');
    this.filterText = (input ? input.value : '').trim().toLowerCase();
    this.renderLeftTable();
  },

  render() {
    // Update KPI badges
    const onlineCount = this.playersList.filter(p => p.is_online).length;
    const onlineBadge = document.getElementById('players-online-badge');
    if (onlineBadge) {
      onlineBadge.textContent = this.trf('t_player_online_badge', [onlineCount], `${onlineCount} en línea`);
      onlineBadge.style.background = onlineCount > 0 ? 'rgba(46, 160, 67, 0.15)' : 'rgba(56, 189, 248, 0.15)';
      onlineBadge.style.color = onlineCount > 0 ? '#3fb950' : '#38bdf8';
    }

    const bannedBadge = document.getElementById('players-banned-count-badge');
    if (bannedBadge) {
      bannedBadge.textContent = this.bannedList.length;
    }

    // Update Kick All button state
    const kickAllBtn = document.getElementById('btn-kick-all');
    if (kickAllBtn) {
      if (onlineCount === 0) {
        kickAllBtn.style.opacity = '0.5';
        kickAllBtn.title = this.tr('t_player_kickall_none_title', 'No hay jugadores conectados actualmente');
      } else {
        kickAllBtn.style.opacity = '1';
        kickAllBtn.title = this.trf('t_player_kickall_count_title', [onlineCount], `Expulsar a los ${onlineCount} jugador(es) en línea`);
      }
    }

    this.renderWhitelistBar();
    this.renderLeftTable();
    this.renderRightTable();
  },

  renderWhitelistBar() {
    const statusBadge = document.getElementById('players-whitelist-status-badge');
    const countBadge = document.getElementById('players-whitelist-count-badge');
    const toggleBtn = document.getElementById('btn-toggle-whitelist');
    const toggleLabel = document.getElementById('btn-toggle-whitelist-label');
    const addAllBtn = document.getElementById('btn-whitelist-all');
    const addAllLabel = document.getElementById('btn-whitelist-all-label');

    if (statusBadge) {
      statusBadge.textContent = this.whitelistEnabled
        ? this.tr('t_player_wl_enabled', 'Activa')
        : this.tr('t_player_wl_disabled', 'Desactivada');
      statusBadge.style.background = this.whitelistEnabled
        ? 'rgba(46, 160, 67, 0.2)'
        : 'rgba(110, 118, 129, 0.2)';
      statusBadge.style.color = this.whitelistEnabled ? '#3fb950' : '#8b949e';
    }

    if (countBadge) {
      countBadge.textContent = this.trf('t_player_wl_count_badge', [this.whitelistCount], `${this.whitelistCount} en whitelist`);
    }

    if (toggleBtn && toggleLabel) {
      if (this.whitelistEnabled) {
        toggleBtn.className = 'btn btn-outline';
        toggleBtn.style.borderColor = '#d29922';
        toggleBtn.style.color = '#e3b341';
        toggleLabel.textContent = this.tr('t_player_wl_btn_disable', 'Desactivar Whitelist');
      } else {
        toggleBtn.className = 'btn btn-primary';
        toggleBtn.style.borderColor = '';
        toggleBtn.style.color = '';
        toggleLabel.textContent = this.tr('t_player_wl_btn_enable', 'Activar Whitelist');
      }
    }

    if (addAllBtn && addAllLabel) {
      const pendingCount = this.playersList.filter(p => !p.is_whitelisted && !p.is_banned).length;
      if (pendingCount === 0) {
        addAllBtn.disabled = true;
        addAllBtn.style.opacity = '0.45';
        addAllBtn.style.cursor = 'not-allowed';
        addAllLabel.textContent = this.tr('t_player_wl_all_added', 'Todos en whitelist');
      } else {
        addAllBtn.disabled = false;
        addAllBtn.style.opacity = '1';
        addAllBtn.style.cursor = 'pointer';
        addAllLabel.textContent = this.trf('t_player_wl_add_all_count', [pendingCount], `Añadir existentes (${pendingCount})`);
      }
    }
  },

  renderLeftTable() {
    const tbody = document.getElementById('players-table-body');
    const emptyState = document.getElementById('players-empty-state');
    if (!tbody) return;

    tbody.innerHTML = '';

    let filtered = this.playersList;
    if (this.filterText) {
      filtered = filtered.filter(p => p.name.toLowerCase().includes(this.filterText));
    }

    if (filtered.length === 0) {
      if (emptyState) emptyState.style.display = 'block';
      return;
    }
    if (emptyState) emptyState.style.display = 'none';

    filtered.forEach(p => {
      const tr = document.createElement('tr');
      tr.style.borderBottom = '1px solid #21262d';

      // Player Cell
      const opBadge = p.is_op ? `<span class="badge" style="background: rgba(234, 179, 8, 0.15); border: 1px solid #eab308; color: #fbbf24; font-size: 0.68rem; padding: 1px 6px;">OP</span>` : '';
      const wlBadgeTitle = this.tr('t_player_wl_badge_title', 'Permitido en la whitelist');
      const wlBadge = p.is_whitelisted ? `<span class="badge" style="background: rgba(46, 160, 67, 0.16); border: 1px solid #2ea043; color: #3fb950; font-size: 0.68rem; padding: 1px 6px;" title="${wlBadgeTitle}">WL</span>` : '';
      const safeName = this.escapeHtml(p.name);

      // Status Cell
      const onlineLabel = this.tr('t_player_online', 'En línea');
      const offlineLabel = this.tr('t_player_offline', 'Fuera de línea');
      let statusHtml = '';
      if (p.is_online) {
        statusHtml = `
          <div style="display: flex; align-items: center; gap: 6px; color: #3fb950; font-weight: 600;">
            <span class="status-dot" style="background-color: #34d399; width: 7px; height: 7px; box-shadow: 0 0 6px #34d399;"></span>
            <span>${onlineLabel}</span>
          </div>
        `;
      } else {
        let connText = p.last_connection;
        const isNever = !connText || connText === 'never' || connText === '--' || connText.toLowerCase() === 'nunca' || connText.toLowerCase() === 'never';
        if (isNever) {
          connText = this.tr('t_player_never', 'Nunca');
        }
        const lastConnLabel = this.tr('t_player_last_seen', 'Última vez');
        statusHtml = `
          <div style="display: flex; flex-direction: column; gap: 2px;">
            <div style="display: flex; align-items: center; gap: 6px; color: #8b949e; font-weight: 500; font-size: 0.8rem;">
              <span class="status-dot" style="background-color: #6e7681; width: 7px; height: 7px;"></span>
              <span>${offlineLabel}</span>
            </div>
            <span style="font-size: 0.72rem; color: var(--text-dim); padding-left: 13px; white-space: nowrap;">${lastConnLabel}: ${this.escapeHtml(connText)}</span>
          </div>
        `;
      }

      // Action Buttons Cell
      const kickDisabled = !p.is_online ? 'opacity: 0.45; cursor: not-allowed;' : '';
      const kickAttr = !p.is_online ? 'disabled' : 'data-action="kick"';

      const banBtnTitle = this.tr('t_player_btn_ban_title', 'Banear jugador');
      const banBtnLabel = this.tr('t_player_btn_ban', 'Banear');
      const kickBtnTitle = this.tr('t_player_btn_kick_title', 'Expulsar jugador');
      const kickBtnLabel = this.tr('t_player_btn_kick', 'Expulsar');
      const deopTitle = this.tr('t_player_btn_deop_title', 'Revocar permisos de operador');
      const opTitle = this.tr('t_player_btn_op_title', 'Hacer Operador del servidor');
      const wlAddTitle = this.tr('t_player_btn_wl_add_title', 'Añadir a la whitelist');
      const wlRemoveTitle = this.tr('t_player_btn_wl_remove_title', 'Quitar de la whitelist');
      const wlAddLabel = this.tr('t_player_btn_wl_add', '+ WL');
      const wlRemoveLabel = this.tr('t_player_btn_wl_remove', '✓ WL');

      const wlDisabled = (p.is_banned && !p.is_whitelisted) ? 'opacity: 0.45; cursor: not-allowed;' : '';
      const wlAttr = (p.is_banned && !p.is_whitelisted)
        ? 'disabled'
        : `data-action="${p.is_whitelisted ? 'wl-remove' : 'wl-add'}"`;
      const wlBtn = p.is_whitelisted
        ? `<button class="btn btn-outline" style="padding: 4px 8px; font-size: 0.74rem; min-height: 26px; border-color: #2ea043; background: rgba(46, 160, 67, 0.14); color: #3fb950; font-weight: 600;" ${wlAttr} title="${wlRemoveTitle}">${wlRemoveLabel}</button>`
        : `<button class="btn btn-outline" style="padding: 4px 8px; font-size: 0.74rem; min-height: 26px; border-color: #30363d; color: #8b949e; ${wlDisabled}" ${wlAttr} title="${wlAddTitle}">${wlAddLabel}</button>`;

      const opBtn = p.is_op
        ? `<button class="btn btn-outline" style="padding: 4px 8px; font-size: 0.74rem; min-height: 26px; border-color: #eab308; color: #fbbf24;" data-action="deop" title="${deopTitle}">De-OP</button>`
        : `<button class="btn btn-warning" style="padding: 4px 8px; font-size: 0.74rem; min-height: 26px; background-color: #eab308; border-color: #ca8a04; color: #000; font-weight: 600;" data-action="op" title="${opTitle}">OP</button>`;

      tr.innerHTML = `
        <td style="padding: 10px 12px;">
          <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
            <div style="width: 26px; height: 26px; border-radius: 4px; background: #21262d; display: flex; align-items: center; justify-content: center; overflow: hidden; flex-shrink: 0; border: 1px solid #30363d;">
              <img src="https://mc-heads.net/avatar/${safeName}/24" alt="${safeName}" width="24" height="24" onerror="this.style.display='none'; this.nextElementSibling.style.display='block';" style="image-rendering: pixelated;">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#8b949e" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display: none;"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
            </div>
            <span style="font-family: var(--font-mono); font-weight: 600; color: #c9d1d9; font-size: 0.88rem;">${safeName}</span>
            ${opBadge}
            ${wlBadge}
          </div>
        </td>
        <td style="padding: 10px 12px;">
          ${statusHtml}
        </td>
        <td style="padding: 10px 12px; text-align: right;">
          <div style="display: inline-flex; gap: 6px; align-items: center; flex-wrap: wrap; justify-content: flex-end;">
            ${wlBtn}
            <button class="btn btn-danger" style="padding: 4px 10px; font-size: 0.78rem; min-height: 28px;" data-action="ban" title="${banBtnTitle}">${banBtnLabel}</button>
            <button class="btn btn-outline" style="padding: 4px 10px; font-size: 0.78rem; min-height: 28px; border-color: #da3633; color: #f85149; ${kickDisabled}" ${kickAttr} title="${kickBtnTitle}">${kickBtnLabel}</button>
            ${opBtn}
          </div>
        </td>
      `;
      tr.querySelectorAll('[data-action]').forEach(btn => {
        const act = btn.getAttribute('data-action');
        const playerName = p.name;
        btn.addEventListener('click', (e) => {
          e.preventDefault();
          e.stopPropagation();
          if (act === 'ban') this.promptBan(playerName);
          else if (act === 'kick') this.promptKick(playerName);
          else if (act === 'op') this.setOp(playerName, true);
          else if (act === 'deop') this.setOp(playerName, false);
          else if (act === 'wl-add') this.togglePlayerWhitelist(playerName, true);
          else if (act === 'wl-remove') this.togglePlayerWhitelist(playerName, false);
        });
      });
      tbody.appendChild(tr);
    });
  },

  renderRightTable() {
    const tbody = document.getElementById('banned-table-body');
    const emptyState = document.getElementById('banned-empty-state');
    if (!tbody) return;

    tbody.innerHTML = '';

    if (this.bannedList.length === 0) {
      if (emptyState) emptyState.style.display = 'block';
      return;
    }
    if (emptyState) emptyState.style.display = 'none';

    this.bannedList.forEach(b => {
      const tr = document.createElement('tr');
      tr.style.borderBottom = '1px solid #21262d';
      const safeName = this.escapeHtml(b.name);
      const bannedLabel = this.tr('t_player_status_banned', 'Baneado');
      const defaultReason = this.tr('t_player_reason_default', 'Baneado por un operador');
      const pardonTitle = this.tr('t_player_btn_pardon_title', 'Desbanear jugador');
      const pardonLabel = this.tr('t_player_btn_pardon', 'Desbanear');

      tr.innerHTML = `
        <td style="padding: 10px 12px;">
          <div style="display: flex; align-items: center; gap: 8px;">
            <div style="width: 26px; height: 26px; border-radius: 4px; background: #21262d; display: flex; align-items: center; justify-content: center; overflow: hidden; flex-shrink: 0; border: 1px solid #da3633;">
              <img src="https://mc-heads.net/avatar/${safeName}/24" alt="${safeName}" width="24" height="24" onerror="this.style.display='none'; this.nextElementSibling.style.display='block';" style="image-rendering: pixelated; filter: grayscale(100%);">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#f85149" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display: none;"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
            </div>
            <span style="font-family: var(--font-mono); font-weight: 600; color: #f85149; font-size: 0.88rem;">${safeName}</span>
          </div>
        </td>
        <td style="padding: 10px 12px;">
          <span style="display: inline-flex; align-items: center; gap: 6px; color: #f85149; font-size: 0.82rem; font-weight: 600;">
            <span class="status-dot" style="background-color: #f85149; width: 7px; height: 7px;"></span> ${bannedLabel}
          </span>
        </td>
        <td style="padding: 10px 12px; font-size: 0.82rem; color: var(--text-dim); max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${this.escapeHtml(b.reason || defaultReason)}">
          ${this.escapeHtml(b.reason || defaultReason)}
        </td>
        <td style="padding: 10px 12px; text-align: right;">
          <button class="btn btn-outline" style="padding: 4px 10px; font-size: 0.78rem; min-height: 28px; border-color: #2ea043; color: #3fb950; display: inline-flex; align-items: center; gap: 4px;" data-action="pardon" title="${pardonTitle}">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5"/></svg>
            ${pardonLabel}
          </button>
        </td>
      `;
      tr.querySelector('[data-action="pardon"]')?.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        this.pardon(b.name);
      });
      tbody.appendChild(tr);
    });
  },

  renderActionChips(type) {
    const container = document.getElementById('modal-player-action-chips');
    if (!container) return;
    container.innerHTML = '';

    let chips = [];
    if (type === 'ban') {
      chips = [
        this.tr('t_player_chip_ban_hacks', 'Uso de Hacks / Trampas'),
        this.tr('t_player_chip_ban_grief', 'Griefing / Destrucción'),
        this.tr('t_player_chip_ban_toxic', 'Comportamiento Tóxico'),
        this.tr('t_player_chip_ban_spam', 'Spam o Publicidad'),
        this.tr('t_player_chip_ban_rules', 'Incumplimiento de Reglas')
      ];
    } else if (type === 'kick') {
      chips = [
        this.tr('t_player_chip_kick_afk', 'Inactividad prolongada (AFK)'),
        this.tr('t_player_chip_kick_warn', 'Advertencia del Administrador'),
        this.tr('t_player_chip_kick_lag', 'Lag / Ping excesivo'),
        this.tr('t_player_chip_kick_chat', 'Spam en el chat'),
        this.tr('t_player_chip_kick_maint', 'Mantenimiento temporal')
      ];
    } else if (type === 'kick_all') {
      chips = [
        this.tr('t_player_chip_all_maint', 'Mantenimiento programado del servidor'),
        this.tr('t_player_chip_all_restart', 'Reinicio del servidor'),
        this.tr('t_player_chip_all_backup', 'Copia de seguridad en progreso'),
        this.tr('t_player_chip_all_update', 'Actualización del sistema')
      ];
    }

    chips.forEach(text => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-outline';
      btn.style.cssText = 'padding: 3px 8px; font-size: 0.74rem; border-color: #30363d; color: #8b949e; background: rgba(22, 27, 34, 0.6); cursor: pointer;';
      btn.textContent = text;
      btn.onclick = () => this.selectReasonChip(text);
      container.appendChild(btn);
    });
  },

  selectReasonChip(text) {
    const input = document.getElementById('modal-player-action-reason');
    if (input) {
      input.value = text;
      input.focus();
    }
  },

  promptKick(playerName) {
    this.pendingAction = { type: 'kick', player: playerName };
    const modal = document.getElementById('modal-player-action');
    const title = document.getElementById('modal-player-action-title');
    const avatarBox = document.getElementById('modal-player-avatar-box');
    const nameEl = document.getElementById('modal-player-target-name');
    const subEl = document.getElementById('modal-player-target-subtitle');
    const callout = document.getElementById('modal-player-action-callout');
    const calloutIcon = document.getElementById('modal-player-callout-icon');
    const desc = document.getElementById('modal-player-action-desc');
    const reasonInput = document.getElementById('modal-player-action-reason');
    const reasonLabel = document.getElementById('modal-player-action-reason-label');
    const confirmBtn = document.getElementById('btn-modal-confirm-action');

    const safeName = this.escapeHtml(playerName);

    if (title) {
      title.style.color = '#f59e0b';
      title.innerHTML = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><polyline points="10 17 15 12 10 7"/><line x1="15" y1="12" x2="3" y2="12"/></svg> ${this.trf('t_player_kick_title', [safeName], `Expulsar a ${safeName}`)}`;
    }

    if (avatarBox) {
      avatarBox.innerHTML = `
        <img src="https://mc-heads.net/avatar/${safeName}/32" alt="${safeName}" width="32" height="32" onerror="this.style.display='none'; this.nextElementSibling.style.display='block';" style="image-rendering: pixelated;">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#8b949e" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display: none;"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
      `;
    }

    if (nameEl) nameEl.textContent = playerName;
    if (subEl) subEl.textContent = this.tr('t_player_kick_subtitle', 'Jugador conectado a la partida');

    if (callout) {
      callout.style.background = 'rgba(245, 158, 11, 0.1)';
      callout.style.borderColor = 'rgba(245, 158, 11, 0.3)';
    }
    if (calloutIcon) {
      calloutIcon.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`;
    }
    if (desc) {
      desc.textContent = this.tr('t_player_kick_desc', 'El jugador será desconectado inmediatamente pero podrá volver a conectarse. Minecraft mostrará este motivo directamente en su pantalla de desconexión.');
    }

    if (reasonLabel) reasonLabel.textContent = this.tr('t_player_kick_reason_label', 'Motivo de Expulsión (Visible en Minecraft):');
    if (reasonInput) {
      reasonInput.value = '';
      reasonInput.placeholder = this.tr('t_player_kick_reason_placeholder', 'ej: Inactividad prolongada o advertencia del admin');
    }

    if (confirmBtn) {
      confirmBtn.textContent = this.tr('t_player_kick_confirm_btn', 'Expulsar (Kick)');
      confirmBtn.className = 'btn btn-warning';
      confirmBtn.style.background = '#d97706';
      confirmBtn.style.borderColor = '#b45309';
      confirmBtn.style.color = '#fff';
    }

    this.renderActionChips('kick');
    if (modal) modal.classList.add('open');
    if (reasonInput) setTimeout(() => reasonInput.focus(), 60);
  },

  promptBan(playerName) {
    this.pendingAction = { type: 'ban', player: playerName };
    const modal = document.getElementById('modal-player-action');
    const title = document.getElementById('modal-player-action-title');
    const avatarBox = document.getElementById('modal-player-avatar-box');
    const nameEl = document.getElementById('modal-player-target-name');
    const subEl = document.getElementById('modal-player-target-subtitle');
    const callout = document.getElementById('modal-player-action-callout');
    const calloutIcon = document.getElementById('modal-player-callout-icon');
    const desc = document.getElementById('modal-player-action-desc');
    const reasonInput = document.getElementById('modal-player-action-reason');
    const reasonLabel = document.getElementById('modal-player-action-reason-label');
    const confirmBtn = document.getElementById('btn-modal-confirm-action');

    const safeName = this.escapeHtml(playerName);

    if (title) {
      title.style.color = '#f85149';
      title.innerHTML = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/></svg> ${this.trf('t_player_ban_title', [safeName], `Banear a ${safeName}`)}`;
    }

    if (avatarBox) {
      avatarBox.innerHTML = `
        <img src="https://mc-heads.net/avatar/${safeName}/32" alt="${safeName}" width="32" height="32" onerror="this.style.display='none'; this.nextElementSibling.style.display='block';" style="image-rendering: pixelated;">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#8b949e" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display: none;"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
      `;
    }

    if (nameEl) nameEl.textContent = playerName;
    if (subEl) subEl.textContent = this.tr('t_player_ban_subtitle', 'Bloqueo permanente en banned-players.json');

    if (callout) {
      callout.style.background = 'rgba(218, 54, 51, 0.1)';
      callout.style.borderColor = 'rgba(218, 54, 51, 0.3)';
    }
    if (calloutIcon) {
      calloutIcon.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#f85149" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/></svg>`;
    }
    if (desc) {
      desc.textContent = this.tr('t_player_ban_desc', 'El jugador será desconectado inmediatamente y bloqueado permanentemente. Minecraft mostrará este motivo cada vez que intente conectarse al servidor.');
    }

    if (reasonLabel) reasonLabel.textContent = this.tr('t_player_ban_reason_label', 'Motivo del Baneo (Visible en Minecraft):');
    if (reasonInput) {
      reasonInput.value = '';
      reasonInput.placeholder = this.tr('t_player_ban_reason_placeholder', 'ej: Infracción de normas o trampas');
    }

    if (confirmBtn) {
      confirmBtn.textContent = this.tr('t_player_ban_confirm_btn', 'Banear Jugador');
      confirmBtn.className = 'btn btn-danger';
      confirmBtn.style.background = '#da3633';
      confirmBtn.style.borderColor = '#b62324';
      confirmBtn.style.color = '#fff';
    }

    this.renderActionChips('ban');
    if (modal) modal.classList.add('open');
    if (reasonInput) setTimeout(() => reasonInput.focus(), 60);
  },

  promptKickAll() {
    const onlinePlayers = this.playersList.filter(p => p.is_online);
    const onlineCount = onlinePlayers.length;

    this.pendingAction = { type: 'kick_all' };
    const modal = document.getElementById('modal-player-action');
    const title = document.getElementById('modal-player-action-title');
    const avatarBox = document.getElementById('modal-player-avatar-box');
    const nameEl = document.getElementById('modal-player-target-name');
    const subEl = document.getElementById('modal-player-target-subtitle');
    const callout = document.getElementById('modal-player-action-callout');
    const calloutIcon = document.getElementById('modal-player-callout-icon');
    const desc = document.getElementById('modal-player-action-desc');
    const reasonInput = document.getElementById('modal-player-action-reason');
    const reasonLabel = document.getElementById('modal-player-action-reason-label');
    const confirmBtn = document.getElementById('btn-modal-confirm-action');

    if (title) {
      title.style.color = '#f85149';
      title.innerHTML = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/><line x1="18" y1="8" x2="23" y2="13"/><line x1="23" y1="8" x2="18" y2="13"/></svg> ${this.tr('t_player_kickall_modal_title', 'Expulsar a Todos los Jugadores')}`;
    }

    if (avatarBox) {
      avatarBox.innerHTML = `
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#f85149" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
      `;
    }

    if (nameEl) nameEl.textContent = this.tr('t_player_kickall_target', 'Todos los jugadores en línea (@a)');
    if (subEl) subEl.textContent = this.trf('t_player_kickall_subtitle', [onlineCount], `${onlineCount} jugador(es) conectado(s) actualmente`);

    if (callout) {
      callout.style.background = 'rgba(234, 88, 12, 0.12)';
      callout.style.borderColor = 'rgba(234, 88, 12, 0.35)';
    }
    if (calloutIcon) {
      calloutIcon.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#f97316" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`;
    }
    if (desc) {
      desc.textContent = this.tr('t_player_kickall_desc', 'Se desconectará de inmediato a todos los jugadores que están dentro de la partida. Todos verán este motivo en su pantalla de Minecraft.');
    }

    if (reasonLabel) reasonLabel.textContent = this.tr('t_player_kickall_reason_label', 'Motivo de Expulsión Masiva (Visible para todos):');
    if (reasonInput) {
      reasonInput.value = this.tr('t_player_kickall_default_reason', 'Mantenimiento del servidor');
      reasonInput.placeholder = this.tr('t_player_kickall_reason_placeholder', 'ej: Mantenimiento del servidor o reinicio');
    }

    if (confirmBtn) {
      confirmBtn.textContent = this.tr('t_player_kickall_confirm_btn', 'Expulsar a Todos');
      confirmBtn.className = 'btn btn-danger';
      confirmBtn.style.background = '#da3633';
      confirmBtn.style.borderColor = '#b62324';
      confirmBtn.style.color = '#fff';
    }

    this.renderActionChips('kick_all');
    if (modal) modal.classList.add('open');
    if (reasonInput) setTimeout(() => {
      reasonInput.focus();
      reasonInput.select();
    }, 60);
  },

  closeActionModal() {
    const modal = document.getElementById('modal-player-action');
    if (modal) modal.classList.remove('open');
    this.pendingAction = null;
  },

  async executePendingAction() {
    if (!this.pendingAction) return;
    const { type, player } = this.pendingAction;
    const reasonInput = document.getElementById('modal-player-action-reason');
    const reason = reasonInput ? reasonInput.value.trim() : '';

    this.closeActionModal();

    if (type === 'kick') {
      await this.kick(player, reason);
    } else if (type === 'ban') {
      await this.ban(player, reason);
    } else if (type === 'kick_all') {
      await this.kickAll(reason);
    }
  },

  async _postAction(endpoint, payload, fallbackMsg) {
    try {
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await window.readApiJson(res, fallbackMsg);
      if (typeof App !== 'undefined' && App.showToast && data && data.message) {
        const toastType = data.status === 'warning' ? 'warning' : (data.status === 'info' ? 'info' : 'success');
        App.showToast(data.message, toastType);
      }
      await this.fetchPlayers();
      return true;
    } catch (e) {
      if (typeof App !== 'undefined' && App.showToast) {
        App.showToast(e.message || fallbackMsg, 'danger');
      }
      return false;
    }
  },

  async kickAll(reason = '') {
    return this._postAction(
      '/api/players/kick-all',
      { reason },
      this.tr('t_player_err_kickall', 'Error al expulsar a todos')
    );
  },

  async kick(player, reason = '') {
    return this._postAction(
      '/api/players/kick',
      { player, reason },
      this.tr('t_player_err_kick', 'Error al expulsar')
    );
  },

  async ban(player, reason = '') {
    return this._postAction(
      '/api/players/ban',
      { player, reason },
      this.tr('t_player_err_ban', 'Error al banear')
    );
  },

  async pardon(player) {
    const ok = await App.confirm({
      title: this.tr('t_player_pardon_confirm_title', 'Desbanear Jugador'),
      message: this.trf('t_player_pardon_confirm_msg', [player], `¿Deseas desbanear y permitir el acceso de nuevo a ${player}?`),
      confirmText: this.tr('t_player_pardon_confirm_btn', 'Desbanear'),
      type: 'info'
    });
    if (!ok) return;
    return this._postAction(
      '/api/players/pardon',
      { player },
      this.tr('t_player_err_pardon', 'Error al desbanear')
    );
  },

  async setOp(player, isOp) {
    const endpoint = isOp ? '/api/players/op' : '/api/players/deop';
    const ok = await App.confirm({
      title: this.tr(
        isOp ? 't_player_op_confirm_title' : 't_player_deop_confirm_title',
        isOp ? 'Dar Operador (OP)' : 'Quitar Operador (DEOP)'
      ),
      message: this.trf(
        isOp ? 't_player_op_confirm_msg' : 't_player_deop_confirm_msg',
        [player],
        isOp ? `¿Confirmas dar permisos de Operador (OP) a ${player}?` : `¿Confirmas quitar permisos de Operador (DEOP) a ${player}?`
      ),
      confirmText: this.tr(
        isOp ? 't_player_op_confirm_btn' : 't_player_deop_confirm_btn',
        isOp ? 'Hacer OP' : 'Quitar OP'
      ),
      warning: !isOp
    });
    if (!ok) return;

    return this._postAction(
      endpoint,
      { player },
      this.tr('t_player_err_op', 'Error al cambiar permisos de operador')
    );
  },

  async toggleWhitelist() {
    const nextState = !this.whitelistEnabled;
    return this._postAction(
      '/api/players/whitelist/toggle',
      { enabled: nextState },
      this.tr('t_player_err_wl_toggle', 'Error al cambiar el estado de la whitelist')
    );
  },

  async togglePlayerWhitelist(player, add) {
    const endpoint = add ? '/api/players/whitelist/add' : '/api/players/whitelist/remove';
    return this._postAction(
      endpoint,
      { player },
      this.tr('t_player_err_wl_player', 'Error al actualizar la whitelist del jugador')
    );
  },

  async whitelistAllPlayers() {
    const pendingCount = this.playersList.filter(p => !p.is_whitelisted && !p.is_banned).length;
    if (pendingCount === 0) return false;
    const ok = await App.confirm({
      title: this.tr('t_player_wl_add_all_confirm_title', 'Añadir jugadores a la Whitelist'),
      message: this.trf(
        't_player_wl_add_all_confirm_msg',
        [pendingCount],
        `¿Deseas añadir a los ${pendingCount} jugador(es) existentes a la whitelist?`
      ),
      confirmText: this.tr('t_player_wl_add_all_confirm_btn', 'Añadir a Whitelist'),
      type: 'info'
    });
    if (!ok) return false;
    return this._postAction(
      '/api/players/whitelist/add-all',
      { only_online: false },
      this.tr('t_player_err_wl_all', 'Error al añadir jugadores a la whitelist')
    );
  },

  openAddModal() {
    const modal = document.getElementById('modal-add-player');
    const input = document.getElementById('add-player-name');
    const wlCheck = document.getElementById('add-player-whitelist');
    if (input) input.value = '';
    if (wlCheck) wlCheck.checked = Boolean(this.whitelistEnabled);
    if (modal) modal.classList.add('open');
    if (input) setTimeout(() => input.focus(), 50);
  },

  closeAddModal() {
    const modal = document.getElementById('modal-add-player');
    if (modal) modal.classList.remove('open');
  },

  async submitAddPlayer() {
    const input = document.getElementById('add-player-name');
    const wlCheck = document.getElementById('add-player-whitelist');
    const player = input ? input.value.trim() : '';
    if (!player) return;

    const ok = await this._postAction(
      '/api/players/add',
      { player, whitelist: Boolean(wlCheck && wlCheck.checked) },
      this.tr('t_player_err_add', 'Error al añadir jugador')
    );
    if (ok) this.closeAddModal();
  },

  escapeHtml(str) {
    return window.escapeHtml ? window.escapeHtml(str) : String(str || '');
  }
};

// Initialize on DOM Ready
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => Players.init());
} else {
  Players.init();
}
