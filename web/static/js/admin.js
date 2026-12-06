// Dockraft Hub, Multi-Instance & User Administration Script
const Admin = {
  users: [],
  instances: [],
  searchQuery: '',

  _t(key, fallback) {
    if (typeof I18n !== 'undefined' && I18n.t) return I18n.t(key, fallback);
    return fallback !== undefined ? fallback : key;
  },

  _esc(val) {
    const s = String(val == null ? '' : val);
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  },

  _isAdmin() {
    const ctx = window.__DOCKRAFT_CTX__;
    return !ctx || !ctx.user || ctx.user.role === 'admin';
  },

  _isMultiUser() {
    return Boolean(window.__DOCKRAFT_CTX__ && window.__DOCKRAFT_CTX__.multi_user);
  },

  async loadAdmin() {
    return this.loadHub();
  },

  async loadHub() {
    try {
      if (this._isAdmin()) {
        const reqs = [fetch('/api/admin/overview'), fetch('/api/admin/instances'), fetch('/api/admin/playit')];
        if (this._isMultiUser()) reqs.push(fetch('/api/admin/users'));
        const responses = await Promise.all(reqs);
        const parsed = await Promise.all(responses.map(r => window.readApiJson(r)));
        const ov = parsed[0];
        const instData = parsed[1];
        const playitData = parsed[2];
        const usrData = this._isMultiUser() ? parsed[3] : null;
        this.instances = instData.instances || [];
        this.users = usrData ? (usrData.users || []) : [];
        this.renderOverview(ov, playitData);
        this.renderServerCards();
        this.renderPlayit(playitData);
        if (this._isMultiUser()) {
          this.renderUsers();
          this.populateOwnerDropdown();
        }
      } else {
        const res = await fetch('/api/instances');
        const instData = await window.readApiJson(res);
        this.instances = instData.instances || [];
        this.renderServerCards();
      }
    } catch (e) {
      if (typeof showToast === 'function') showToast(e.message || 'Error cargando servidores', 'error');
    }
  },

  filterServers(query) {
    this.searchQuery = (query || '').trim().toLowerCase();
    this.renderServerCards();
  },

  renderOverview(ov, playitData) {
    const ramEl = document.getElementById('admin-stat-ram');
    const cpuEl = document.getElementById('admin-stat-cpu');
    const instEl = document.getElementById('admin-stat-instances');
    const netEl = document.getElementById('admin-stat-net');
    const usrEl = document.getElementById('admin-stat-users');
    if (ramEl) ramEl.textContent = `${Math.round((ov.allocated_ram_mb || 0) / 1024 * 10) / 10} GB / ${Math.round((ov.host_ram_total_mb || 0) / 1024 * 10) / 10} GB`;
    if (cpuEl) cpuEl.textContent = `${ov.allocated_cpu_cores || 0} / ${ov.host_cpu_cores || 1} vCPU (${ov.host_cpu_percent || 0}%)`;
    if (instEl) instEl.textContent = `${ov.total_instances || 0} (${ov.running_instances || 0} online)`;
    if (netEl && playitData && playitData.network) {
      netEl.textContent = `↓ ${playitData.network.rx_kbps} · ↑ ${playitData.network.tx_kbps} KB/s`;
    }
    if (usrEl) usrEl.textContent = `${ov.active_users || 0} / ${ov.total_users || 0}`;
  },

  populateOwnerDropdown() {
    const sel = document.getElementById('admin-inst-owner');
    if (!sel) return;
    sel.innerHTML = this.users.map(u => `<option value="${u.id}">${this._esc(u.username)} (${this._esc(u.role)})</option>`).join('');
  },

  renderServerCards() {
    const grid = document.getElementById('hub-servers-grid');
    if (!grid) return;
    const isAdmin = this._isAdmin();
    const isMultiUser = this._isMultiUser();

    const filtered = this.instances.filter(inst => {
      if (!this.searchQuery) return true;
      return (
        (inst.name || '').toLowerCase().includes(this.searchQuery) ||
        (inst.id || '').toLowerCase().includes(this.searchQuery) ||
        (inst.display_address || '').toLowerCase().includes(this.searchQuery) ||
        (inst.owner_username || '').toLowerCase().includes(this.searchQuery)
      );
    });

    if (!filtered.length) {
      grid.innerHTML = `<div class="card" style="padding:28px; text-align:center; color:var(--text-muted); grid-column:1 / -1;">${this._esc(this._t('hub_no_servers', 'No hay servidores para mostrar.'))}</div>`;
      return;
    }

    grid.innerHTML = filtered.map(inst => {
      const rawStatus = (inst.status || 'OFFLINE').toUpperCase();
      const isRunning = rawStatus === 'RUNNING' || rawStatus === 'ONLINE' || rawStatus === 'STARTING';
      const dotClass = inst.suspended ? 'suspended' : (isRunning ? 'online' : 'offline');
      const statusBadge = inst.suspended
        ? `<span class="role-badge role-suspended">${this._esc(this._t('admin_status_suspended', 'Suspendida'))}</span>`
        : `<span class="role-badge ${isRunning ? 'role-online' : ''}">${this._esc(rawStatus)}</span>`;
      const ownerTag = isMultiUser && inst.owner_username
        ? `<span class="hub-owner-chip">@${this._esc(inst.owner_username)}</span>`
        : '';
      const swLabel = [inst.server_type, inst.server_version].filter(Boolean).join(' ') || 'Minecraft';
      const addrBox = inst.display_address
        ? `<div class="hub-card-addr">
             <span><code>:${this._esc(inst.mc_port)}</code> · <strong class="hub-playit-addr">${this._esc(inst.display_address)}</strong></span>
             <button type="button" class="btn-copy-address" onclick="Admin.copyServerAddress('${this._esc(inst.display_address)}')">${this._esc(this._t('banner_copy_ip', 'Copiar IP'))}</button>
           </div>`
        : `<div class="hub-card-addr"><span>${this._esc(this._t('admin_field_mc_port', 'Puerto Minecraft'))}: <code>:${this._esc(inst.mc_port)}</code></span></div>`;
      const ramGb = Math.round((inst.max_ram_mb || 2048) / 1024 * 10) / 10;
      const powerBtn = !inst.suspended
        ? (isRunning
            ? `<button type="button" class="btn btn-outline btn-xs" onclick="Admin.quickPower('${this._esc(inst.id)}', 'stop')">${this._esc(this._t('hub_btn_stop', 'Detener'))}</button>`
            : `<button type="button" class="btn btn-outline btn-xs" onclick="Admin.quickPower('${this._esc(inst.id)}', 'start')">${this._esc(this._t('hub_btn_start', 'Iniciar'))}</button>`)
        : '';
      const suspBtnLabel = inst.suspended ? this._t('admin_btn_resume', 'Reactivar') : this._t('admin_btn_suspend', 'Suspender');
      const adminBtns = isAdmin
        ? `<button type="button" class="btn btn-outline btn-xs" onclick="Admin.openInstanceModal('${this._esc(inst.id)}')">${this._esc(this._t('admin_btn_edit', 'Editar'))}</button>
           <button type="button" class="btn btn-outline btn-xs" onclick="Admin.toggleSuspend('${this._esc(inst.id)}', ${!inst.suspended})">${this._esc(suspBtnLabel)}</button>
           ${inst.id !== 'default' ? `<button type="button" class="btn btn-danger btn-xs" onclick="Admin.deleteInstance('${this._esc(inst.id)}')">${this._esc(this._t('admin_btn_delete', 'Eliminar'))}</button>` : ''}`
        : '';

      return `<div class="card hub-server-card">
        <div class="hub-card-top">
          <div style="display:flex; align-items:center; gap:8px; min-width:0;">
            <span class="hub-status-dot ${dotClass}"></span>
            <div style="min-width:0;">
              <div class="hub-card-title">${this._esc(inst.name)}</div>
              <div class="hub-card-sub">${this._esc(swLabel)} · <span>${this._esc(inst.id)}</span></div>
            </div>
          </div>
          <div style="display:flex; align-items:center; gap:6px; flex-shrink:0;">
            ${ownerTag}
            ${statusBadge}
          </div>
        </div>
        ${addrBox}
        <div class="hub-card-quotas">
          <span>${ramGb} GB RAM</span>
          <span>${this._esc(inst.max_cpu_cores)} vCPU</span>
          <span>${this._esc(inst.max_disk_gb)} GB Disco</span>
          <span>${this._esc(inst.max_backups)} Backups</span>
        </div>
        <div class="hub-card-actions">
          <button type="button" class="btn btn-primary btn-xs" onclick="App.openServer('${this._esc(inst.id)}')">${this._esc(this._t('hub_open_panel', 'Abrir Panel →'))}</button>
          ${powerBtn}
          ${adminBtns}
        </div>
      </div>`;
    }).join('');
  },

  async copyServerAddress(addr) {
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
      if (typeof showToast === 'function') showToast(this._t('banner_ip_copied', 'IP copiada al portapapeles'), 'success');
    } catch (_) {}
  },

  async quickPower(instId, action) {
    try {
      const res = await fetch(`/api/server/${action}`, {
        method: 'POST',
        headers: { 'X-Dockraft-Instance': instId }
      });
      await window.readApiJson(res);
      setTimeout(() => this.loadHub(), 700);
    } catch (e) {
      if (typeof showToast === 'function') showToast(e.message, 'error');
    }
  },

  renderPlayit(p) {
    if (!p) return;
    const badge = document.getElementById('admin-playit-status-badge');
    const chk = document.getElementById('admin-playit-enabled');
    const secInput = document.getElementById('admin-playit-secret');
    const claimBox = document.getElementById('admin-playit-claim-box');
    const claimLink = document.getElementById('admin-playit-claim-link');
    const netInfo = document.getElementById('admin-playit-net-info');
    const tunnelsEl = document.getElementById('admin-playit-tunnels');
    const logsEl = document.getElementById('admin-playit-logs');

    if (badge) badge.textContent = p.binary_installed ? (p.status || 'stopped') : this._t('admin_playit_no_bin', 'binario no instalado');
    if (chk) chk.checked = Boolean(p.enabled);
    if (secInput) secInput.placeholder = p.has_secret_key ? '•••••••• (configurada)' : 'PLAYIT_SECRET_KEY';
    if (claimBox && claimLink) {
      if (p.claim_url) {
        claimLink.href = p.claim_url;
        claimLink.textContent = p.claim_url;
        claimBox.style.display = 'block';
      } else {
        claimBox.style.display = 'none';
      }
    }
    if (netInfo && p.network) {
      netInfo.textContent = `RX ${p.network.rx_kbps} KB/s · TX ${p.network.tx_kbps} KB/s (Total: ${p.network.rx_total_mb} / ${p.network.tx_total_mb} MB)`;
    }
    if (tunnelsEl) {
      const ts = p.tunnels || [];
      tunnelsEl.innerHTML = ts.length
        ? ts.map(t => `<span class="role-badge" style="margin-right:6px;">${this._esc(t.public_address)} → :${this._esc(t.local_port)}</span>`).join('')
        : this._t('admin_playit_no_tunnels', 'Sin túneles detectados aún.');
    }
    if (logsEl) {
      const lns = p.logs || [];
      if (lns.length) {
        logsEl.textContent = lns.slice(-25).join('\n');
        logsEl.style.display = 'block';
      } else {
        logsEl.style.display = 'none';
      }
    }
  },

  async savePlayitConfig() {
    const enabled = Boolean(document.getElementById('admin-playit-enabled')?.checked);
    const secret = (document.getElementById('admin-playit-secret')?.value || '').trim();
    const payload = { enabled };
    if (secret) payload.secret_key = secret;
    try {
      const res = await fetch('/api/admin/playit/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await window.readApiJson(res);
      if (document.getElementById('admin-playit-secret')) document.getElementById('admin-playit-secret').value = '';
      this.renderPlayit(data.playit);
      if (typeof showToast === 'function') showToast(this._t('admin_saved_ok', 'Guardado correctamente'), 'success');
    } catch (e) {
      if (typeof showToast === 'function') showToast(e.message, 'error');
    }
  },

  async playitAction(action) {
    try {
      const res = await fetch('/api/admin/playit/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action })
      });
      const data = await window.readApiJson(res);
      this.renderPlayit(data.playit);
      if (action === 'sync_addresses') await this.loadHub();
      if (typeof showToast === 'function') showToast(this._t('admin_saved_ok', 'Guardado correctamente'), 'success');
    } catch (e) {
      if (typeof showToast === 'function') showToast(e.message, 'error');
    }
  },

  renderUsers() {
    const tbody = document.getElementById('admin-users-tbody');
    if (!tbody) return;
    tbody.innerHTML = this.users.map(u => {
      const statusTxt = u.is_active ? this._t('admin_status_active', 'Activo') : this._t('admin_status_inactive', 'Inactivo');
      const toggleTxt = u.is_active ? this._t('admin_btn_deactivate', 'Desactivar') : this._t('admin_btn_activate', 'Activar');
      return `<tr>
        <td><strong>${this._esc(u.username)}</strong></td>
        <td><span class="role-badge role-${this._esc(u.role)}">${this._esc(u.role)}</span></td>
        <td>${this._esc(statusTxt)}</td>
        <td>${u.instance_count || 0}</td>
        <td style="font-size:0.82rem;color:var(--text-muted);">${this._esc(u.notes || '')}</td>
        <td>
          <div style="display:flex;gap:5px;flex-wrap:wrap;">
            <button type="button" class="btn btn-outline btn-xs" onclick="Admin.openUserModal(${u.id})">${this._esc(this._t('admin_btn_edit', 'Editar'))}</button>
            <button type="button" class="btn btn-outline btn-xs" onclick="Admin.toggleUserActive(${u.id}, ${!u.is_active})">${this._esc(toggleTxt)}</button>
            <button type="button" class="btn btn-danger btn-xs" onclick="Admin.deleteUser(${u.id})">${this._esc(this._t('admin_btn_delete', 'Eliminar'))}</button>
          </div>
        </td>
      </tr>`;
    }).join('');
  },

  openUserModal(userId = null) {
    const card = document.getElementById('admin-user-form-card');
    if (!card) return;
    const titleEl = document.getElementById('admin-user-form-title');
    const idEl = document.getElementById('admin-user-edit-id');
    const userEl = document.getElementById('admin-user-username');
    const passEl = document.getElementById('admin-user-password');
    const roleEl = document.getElementById('admin-user-role');
    const notesEl = document.getElementById('admin-user-notes');

    if (userId) {
      const u = this.users.find(x => x.id === userId);
      if (!u) return;
      idEl.value = String(u.id);
      userEl.value = u.username;
      userEl.disabled = true;
      passEl.value = '';
      roleEl.value = u.role;
      notesEl.value = u.notes || '';
      if (titleEl) titleEl.textContent = this._t('admin_user_form_edit', 'Editar Usuario');
    } else {
      idEl.value = '';
      userEl.value = '';
      userEl.disabled = false;
      passEl.value = '';
      roleEl.value = 'client';
      notesEl.value = '';
      if (titleEl) titleEl.textContent = this._t('admin_user_form_new', 'Nuevo Usuario');
    }
    card.style.display = 'block';
    card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  },

  closeUserModal() {
    const card = document.getElementById('admin-user-form-card');
    if (card) card.style.display = 'none';
  },

  async saveUser() {
    const editId = document.getElementById('admin-user-edit-id').value;
    const username = document.getElementById('admin-user-username').value.trim();
    const password = document.getElementById('admin-user-password').value;
    const role = document.getElementById('admin-user-role').value;
    const notes = document.getElementById('admin-user-notes').value.trim();

    try {
      let res;
      if (editId) {
        const body = { role, notes };
        if (password) body.password = password;
        res = await fetch(`/api/admin/users/${editId}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body)
        });
      } else {
        res = await fetch('/api/admin/users', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username, password, role, notes })
        });
      }
      await window.readApiJson(res);
      if (typeof showToast === 'function') showToast(this._t('admin_saved_ok', 'Guardado correctamente'), 'success');
      this.closeUserModal();
      await this.loadHub();
    } catch (e) {
      if (typeof showToast === 'function') showToast(e.message, 'error');
    }
  },

  async toggleUserActive(userId, active) {
    try {
      const res = await fetch(`/api/admin/users/${userId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ is_active: active })
      });
      await window.readApiJson(res);
      await this.loadHub();
    } catch (e) {
      if (typeof showToast === 'function') showToast(e.message, 'error');
    }
  },

  async deleteUser(userId) {
    const ok = typeof App !== 'undefined' && App.confirm
      ? await App.confirm(this._t('admin_confirm_delete_user', '¿Eliminar este usuario?'), '', true)
      : window.confirm(this._t('admin_confirm_delete_user', '¿Eliminar este usuario?'));
    if (!ok) return;
    try {
      const res = await fetch(`/api/admin/users/${userId}`, { method: 'DELETE' });
      await window.readApiJson(res);
      if (typeof showToast === 'function') showToast(this._t('admin_deleted_ok', 'Eliminado correctamente'), 'success');
      await this.loadHub();
    } catch (e) {
      if (typeof showToast === 'function') showToast(e.message, 'error');
    }
  },

  openInstanceModal(instId = null) {
    const card = document.getElementById('admin-instance-form-card');
    if (!card) return;
    this.populateOwnerDropdown();
    const titleEl = document.getElementById('admin-instance-form-title');
    const idEl = document.getElementById('admin-inst-edit-id');
    const nameEl = document.getElementById('admin-inst-name');
    const ownerEl = document.getElementById('admin-inst-owner');
    const portEl = document.getElementById('admin-inst-port');
    const addrEl = document.getElementById('admin-inst-display-addr');
    const ramEl = document.getElementById('admin-inst-ram');
    const cpuEl = document.getElementById('admin-inst-cpu');
    const diskEl = document.getElementById('admin-inst-disk');
    const bkEl = document.getElementById('admin-inst-backups');

    if (instId) {
      const inst = this.instances.find(x => x.id === instId);
      if (!inst) return;
      idEl.value = inst.id;
      nameEl.value = inst.name;
      ownerEl.value = String(inst.owner_id);
      portEl.value = String(inst.mc_port);
      addrEl.value = inst.display_address || '';
      ramEl.value = String(inst.max_ram_mb);
      cpuEl.value = String(inst.max_cpu_cores);
      diskEl.value = String(inst.max_disk_gb);
      bkEl.value = String(inst.max_backups);
      if (titleEl) titleEl.textContent = this._t('admin_inst_form_edit', 'Editar Instancia');
    } else {
      idEl.value = '';
      nameEl.value = '';
      const usedPorts = new Set(this.instances.map(i => Number(i.mc_port)));
      let nextPort = 25565;
      while (usedPorts.has(nextPort)) nextPort++;
      portEl.value = String(nextPort);
      addrEl.value = '';
      ramEl.value = '4096';
      cpuEl.value = '2';
      diskEl.value = '15';
      bkEl.value = '5';
      if (titleEl) titleEl.textContent = this._t('admin_inst_form_new', 'Nueva Instancia');
    }
    card.style.display = 'block';
    card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  },

  closeInstanceModal() {
    const card = document.getElementById('admin-instance-form-card');
    if (card) card.style.display = 'none';
  },

  async saveInstance() {
    const editId = document.getElementById('admin-inst-edit-id').value;
    const ownerVal = document.getElementById('admin-inst-owner') ? Number(document.getElementById('admin-inst-owner').value) : null;
    const payload = {
      name: document.getElementById('admin-inst-name').value.trim(),
      mc_port: Number(document.getElementById('admin-inst-port').value),
      display_address: document.getElementById('admin-inst-display-addr').value.trim(),
      max_ram_mb: Number(document.getElementById('admin-inst-ram').value),
      max_cpu_cores: Number(document.getElementById('admin-inst-cpu').value),
      max_disk_gb: Number(document.getElementById('admin-inst-disk').value),
      max_backups: Number(document.getElementById('admin-inst-backups').value)
    };
    if (this._isMultiUser() && ownerVal) payload.owner_id = ownerVal;
    try {
      const res = await fetch(editId ? `/api/admin/instances/${encodeURIComponent(editId)}` : '/api/admin/instances', {
        method: editId ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      await window.readApiJson(res);
      if (typeof showToast === 'function') showToast(this._t('admin_saved_ok', 'Guardado correctamente'), 'success');
      this.closeInstanceModal();
      await this.loadHub();
    } catch (e) {
      if (typeof showToast === 'function') showToast(e.message, 'error');
    }
  },

  async toggleSuspend(instId, suspended) {
    try {
      const res = await fetch(`/api/admin/instances/${encodeURIComponent(instId)}/suspend`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ suspended })
      });
      await window.readApiJson(res);
      await this.loadHub();
    } catch (e) {
      if (typeof showToast === 'function') showToast(e.message, 'error');
    }
  },

  async deleteInstance(instId) {
    const ok = typeof App !== 'undefined' && App.confirm
      ? await App.confirm(this._t('admin_confirm_delete_instance', '¿Eliminar esta instancia de la base de datos?'), '', true)
      : window.confirm(this._t('admin_confirm_delete_instance', '¿Eliminar esta instancia de la base de datos?'));
    if (!ok) return;
    try {
      const res = await fetch(`/api/admin/instances/${encodeURIComponent(instId)}`, { method: 'DELETE' });
      await window.readApiJson(res);
      if (typeof showToast === 'function') showToast(this._t('admin_deleted_ok', 'Eliminado correctamente'), 'success');
      await this.loadHub();
    } catch (e) {
      if (typeof showToast === 'function') showToast(e.message, 'error');
    }
  }
};
window.Admin = Admin;
