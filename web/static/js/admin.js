// Dockraft Hub, Multi-Instance & User Administration Script
const Admin = {
  users: [],
  instances: [],
  searchQuery: '',
  netHistory: [],
  netSummary: null,
  netServers: [],
  netPollTimer: null,
  netHoverPoint: null,
  netCanvas: null,
  netCtx: null,
  netInitialized: false,
  netSeriesVisibility: { host_rx: true, host_tx: true },
  netServerColors: ['#10b981', '#f59e0b', '#38bdf8', '#f472b6', '#fb7185', '#facc15', '#34d399', '#60a5fa'],

  _t(key, fallback) {
    if (typeof I18n !== 'undefined' && I18n.t) return I18n.t(key, fallback);
    return fallback !== undefined ? fallback : key;
  },

  _tf(key, args, fallback) {
    if (typeof I18n !== 'undefined' && I18n.fmt) return I18n.fmt(key, args || [], fallback);
    let text = (fallback !== undefined ? fallback : key);
    (args || []).forEach((value, i) => {
      text = String(text).split(`{${i}}`).join(value);
    });
    return text;
  },

  _toast(msg, type = 'info') {
    const normType = type === 'error' ? 'danger' : type;
    if (typeof App !== 'undefined' && App.showToast) {
      App.showToast(msg, normType);
    } else if (typeof window.showToast === 'function') {
      window.showToast(msg, normType);
    }
  },

  _clearFormErrors(cardId, boxId) {
    const box = document.getElementById(boxId);
    if (box) {
      box.textContent = '';
      box.style.display = 'none';
    }
    const card = document.getElementById(cardId);
    if (card) {
      card.querySelectorAll('.input-error').forEach(el => el.classList.remove('input-error'));
    }
    if (cardId === 'admin-instance-form-card') {
      const portErr = document.getElementById('admin-inst-port-error');
      if (portErr) {
        portErr.textContent = '';
        portErr.style.display = 'none';
      }
    }
  },

  _showFormError(boxId, msg, invalidFieldIds = []) {
    const box = document.getElementById(boxId);
    if (box) {
      box.textContent = msg;
      box.style.display = 'block';
    }
    invalidFieldIds.forEach(fid => {
      const el = document.getElementById(fid);
      if (el) el.classList.add('input-error');
    });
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

  _formatNetRate(kbps) {
    const val = Number(kbps || 0);
    if (val >= 1024) return `${(val / 1024).toFixed(2)} MB/s`;
    return `${val.toFixed(1)} KB/s`;
  },

  async loadHub() {
    try {
      if (this._isAdmin()) {
        const reqs = [fetch('/api/admin/overview'), fetch('/api/admin/instances'), fetch('/api/admin/billing')];
        if (this._isMultiUser()) reqs.push(fetch('/api/admin/users'));
        const responses = await Promise.all(reqs);
        const parsed = await Promise.all(responses.map(r => window.readApiJson(r)));
        const ov = parsed[0];
        const instData = parsed[1];
        const billingData = parsed[2];
        const usrData = this._isMultiUser() ? parsed[3] : null;
        this.instances = instData.instances || [];
        this.users = usrData ? (usrData.users || []) : [];
        this.billingItems = billingData ? (billingData.items || []) : [];
        this.billingSummary = billingData ? (billingData.summary || null) : null;
        this.updateBillingBadge();
        this.renderOverview(ov);
        this.renderServerCards();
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
      this._toast(e.message || 'Error cargando servidores', 'danger');
    }
  },

  filterServers(query) {
    this.searchQuery = (query || '').trim().toLowerCase();
    this.renderServerCards();
  },

  renderOverview(ov) {
    const ramEl = document.getElementById('admin-stat-ram');
    const cpuEl = document.getElementById('admin-stat-cpu');
    const instEl = document.getElementById('admin-stat-instances');
    const netEl = document.getElementById('admin-stat-net');
    const usrEl = document.getElementById('admin-stat-users');
    if (ramEl) ramEl.textContent = `${Math.round((ov.allocated_ram_mb || 0) / 1024 * 10) / 10} GB / ${Math.round((ov.host_ram_total_mb || 0) / 1024 * 10) / 10} GB`;
    if (cpuEl) cpuEl.textContent = `${ov.allocated_cpu_cores || 0} / ${ov.host_cpu_cores || 1} vCPU (${ov.host_cpu_percent || 0}%)`;
    if (instEl) instEl.textContent = `${ov.total_instances || 0} (${ov.running_instances || 0} online)`;
    if (netEl && ov.network) {
      const n = ov.network;
      netEl.textContent = `↓ ${this._formatNetRate(n.rx_kbps)} · ↑ ${this._formatNetRate(n.tx_kbps)}`;
      netEl.title = `↓ ${Number(n.rx_mbps || 0).toFixed(2)} Mbps · ↑ ${Number(n.tx_mbps || 0).toFixed(2)} Mbps | Total: ${Number(n.rx_total_mb || 0).toFixed(1)} / ${Number(n.tx_total_mb || 0).toFixed(1)} MB`;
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
             <span><code>:${this._esc(inst.mc_port)}</code> · <strong class="hub-connect-addr">${this._esc(inst.display_address)}</strong></span>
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
           <button type="button" class="btn btn-danger btn-xs" onclick="Admin.deleteInstance('${this._esc(inst.id)}')">${this._esc(this._t('admin_btn_delete', 'Eliminar'))}</button>`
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
      this._toast(this._t('banner_ip_copied', 'IP copiada al portapapeles'), 'success');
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
      this._toast(e.message, 'danger');
    }
  },

  _formatBillingCycle(cycle) {
    const map = {
      none: this._t('admin_cycle_none', 'Sin cobro'),
      monthly: this._t('admin_cycle_monthly', 'Mensual'),
      quarterly: this._t('admin_cycle_quarterly', 'Trimestral'),
      semiannual: this._t('admin_cycle_semiannual', 'Semestral'),
      annual: this._t('admin_cycle_annual', 'Anual')
    };
    return map[cycle || 'none'] || cycle;
  },

  _formatBillingStatus(status) {
    const st = status || 'active';
    const labels = {
      active: this._t('admin_bstatus_active', 'Al día'),
      pending: this._t('admin_bstatus_pending', 'Pendiente'),
      overdue: this._t('admin_bstatus_overdue', 'Vencido'),
      free: this._t('admin_bstatus_free', 'Cortesía')
    };
    const cls = st === 'active' ? 'role-online' : (st === 'overdue' ? 'role-suspended' : (st === 'pending' ? 'role-pending' : ''));
    return { label: labels[st] || st, cls };
  },

  renderUsers() {
    const tbody = document.getElementById('admin-users-tbody');
    if (!tbody) return;
    tbody.innerHTML = this.users.map(u => {
      const statusTxt = u.is_active ? this._t('admin_status_active', 'Activo') : this._t('admin_status_inactive', 'Inactivo');
      const toggleTxt = u.is_active ? this._t('admin_btn_deactivate', 'Desactivar') : this._t('admin_btn_activate', 'Activar');
      const contactParts = [u.full_name, u.email, u.phone].filter(Boolean);
      const subLine = contactParts.length
        ? `<div style="font-size:0.76rem; color:var(--text-muted); margin-top:2px;">${this._esc(contactParts.join(' · '))}</div>`
        : '';

      const isAdminRow = u.role === 'admin';
      const extraActions = isAdminRow
        ? ''
        : `<button type="button" class="btn btn-outline btn-xs" onclick="Admin.openResetPasswordModal(${u.id})">${this._esc(this._t('admin_btn_reset_pwd', 'Restablecer clave'))}</button>
           <button type="button" class="btn btn-outline btn-xs" onclick="Admin.toggleUserActive(${u.id}, ${!u.is_active})">${this._esc(toggleTxt)}</button>
           <button type="button" class="btn btn-danger btn-xs" onclick="Admin.deleteUser(${u.id})">${this._esc(this._t('admin_btn_delete', 'Eliminar'))}</button>`;

      return `<tr>
        <td><strong>${this._esc(u.username)}</strong>${subLine}</td>
        <td><span class="role-badge role-${this._esc(u.role)}">${this._esc(u.role)}</span></td>
        <td>${this._esc(statusTxt)}</td>
        <td>${u.instance_count || 0}</td>
        <td>
          <div style="display:flex;gap:5px;flex-wrap:wrap;">
            <button type="button" class="btn btn-outline btn-xs" onclick="Admin.openUserModal(${u.id})">${this._esc(this._t('admin_btn_edit', 'Editar'))}</button>
            ${extraActions}
          </div>
        </td>
      </tr>`;
    }).join('');
  },

  openUserModal(userId = null) {
    const card = document.getElementById('admin-user-form-card');
    if (!card) return;
    this._clearFormErrors('admin-user-form-card', 'admin-user-form-error');
    const titleEl = document.getElementById('admin-user-form-title');
    const idEl = document.getElementById('admin-user-edit-id');
    const userEl = document.getElementById('admin-user-username');
    const passEl = document.getElementById('admin-user-password');
    const passHintEl = document.getElementById('admin-user-password-hint');
    const roleEl = document.getElementById('admin-user-role');
    const fullNameEl = document.getElementById('admin-user-full-name');
    const emailEl = document.getElementById('admin-user-email');
    const phoneEl = document.getElementById('admin-user-phone');
    const notesEl = document.getElementById('admin-user-notes');

    if (userId) {
      const u = this.users.find(x => x.id === userId);
      if (!u) return;
      const curUserId = window.__DOCKRAFT_CTX__ && window.__DOCKRAFT_CTX__.user ? Number(window.__DOCKRAFT_CTX__.user.id) : null;
      const isSelfAdmin = u.role === 'admin' && curUserId !== null && Number(u.id) === curUserId;
      idEl.value = String(u.id);
      userEl.value = u.username;
      userEl.disabled = isSelfAdmin;
      passEl.value = '';
      if (passHintEl) passHintEl.style.display = 'block';
      roleEl.value = u.role;
      roleEl.disabled = isSelfAdmin;
      if (fullNameEl) fullNameEl.value = u.full_name || '';
      if (emailEl) emailEl.value = u.email || '';
      if (phoneEl) phoneEl.value = u.phone || '';
      notesEl.value = u.notes || '';
      if (titleEl) titleEl.textContent = this._t('admin_user_form_edit', 'Editar Usuario');
    } else {
      idEl.value = '';
      userEl.value = '';
      userEl.disabled = false;
      passEl.value = '';
      if (passHintEl) passHintEl.style.display = 'none';
      roleEl.value = 'client';
      roleEl.disabled = false;
      if (fullNameEl) fullNameEl.value = '';
      if (emailEl) emailEl.value = '';
      if (phoneEl) phoneEl.value = '';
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
    this._clearFormErrors('admin-user-form-card', 'admin-user-form-error');
    const editId = document.getElementById('admin-user-edit-id').value;
    const userEl = document.getElementById('admin-user-username');
    const username = userEl ? userEl.value.trim() : '';
    const password = document.getElementById('admin-user-password').value;
    const role = document.getElementById('admin-user-role').value;
    const fullName = (document.getElementById('admin-user-full-name')?.value || '').trim();
    const email = (document.getElementById('admin-user-email')?.value || '').trim();
    const phone = (document.getElementById('admin-user-phone')?.value || '').trim();
    const notes = document.getElementById('admin-user-notes').value.trim();

    if (!userEl || !userEl.disabled) {
      if (!/^[A-Za-z0-9_.-]{3,32}$/.test(username)) {
        const msg = this._t('admin_err_username_invalid', 'El nombre de usuario debe tener entre 3 y 32 caracteres (letras, números, ., _, -).');
        this._showFormError('admin-user-form-error', msg, ['admin-user-username']);
        userEl?.focus();
        this._toast(msg, 'danger');
        return;
      }
      if (this.users.some(u => Number(u.id) !== Number(editId || 0) && (u.username || '').toLowerCase() === username.toLowerCase())) {
        const msg = this._tf('admin_err_username_exists', [username], `El usuario "${username}" ya existe.`);
        this._showFormError('admin-user-form-error', msg, ['admin-user-username']);
        userEl?.focus();
        this._toast(msg, 'danger');
        return;
      }
    }
    if (!editId) {
      if (password.length < 6) {
        const msg = this._t('admin_err_password_min', 'La contraseña debe tener al menos 6 caracteres.');
        this._showFormError('admin-user-form-error', msg, ['admin-user-password']);
        document.getElementById('admin-user-password')?.focus();
        this._toast(msg, 'danger');
        return;
      }
    } else if (password && password.length < 6) {
      const msg = this._t('admin_err_password_min', 'La contraseña debe tener al menos 6 caracteres.');
      this._showFormError('admin-user-form-error', msg, ['admin-user-password']);
      document.getElementById('admin-user-password')?.focus();
      this._toast(msg, 'danger');
      return;
    }

    if (email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
      const msg = this._t('admin_err_email_invalid', 'El correo electrónico no tiene un formato válido.');
      this._showFormError('admin-user-form-error', msg, ['admin-user-email']);
      document.getElementById('admin-user-email')?.focus();
      this._toast(msg, 'danger');
      return;
    }

    const saveBtn = document.getElementById('admin-user-save-btn');
    if (saveBtn) saveBtn.disabled = true;
    try {
      let res;
      const profilePayload = {
        role,
        notes,
        full_name: fullName,
        email,
        phone
      };
      if (editId) {
        const body = { ...profilePayload };
        if (userEl && !userEl.disabled) body.username = username;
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
          body: JSON.stringify({ username, password, ...profilePayload })
        });
      }
      await window.readApiJson(res);
      this._toast(this._t('admin_saved_ok', 'Guardado correctamente'), 'success');
      this.closeUserModal();
      await this.loadHub();
    } catch (e) {
      const msg = e.message || 'Error guardando usuario';
      this._showFormError('admin-user-form-error', msg);
      this._toast(msg, 'danger');
    } finally {
      if (saveBtn) saveBtn.disabled = false;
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
      this._toast(e.message, 'danger');
    }
  },

  openResetPasswordModal(userId) {
    const u = this.users.find(x => Number(x.id) === Number(userId));
    const modal = document.getElementById('admin-reset-pwd-modal');
    if (!u || !modal) return;
    const idEl = document.getElementById('admin-reset-pwd-user-id');
    const nameEl = document.getElementById('admin-reset-pwd-username');
    const inpEl = document.getElementById('admin-reset-pwd-input');
    const errEl = document.getElementById('admin-reset-pwd-error');
    const resBox = document.getElementById('admin-reset-pwd-result');
    const resVal = document.getElementById('admin-reset-pwd-value');

    if (idEl) idEl.value = String(u.id);
    if (nameEl) nameEl.textContent = u.full_name ? `${u.username} (${u.full_name})` : u.username;
    if (inpEl) inpEl.value = '';
    if (errEl) { errEl.textContent = ''; errEl.style.display = 'none'; }
    if (resBox) resBox.style.display = 'none';
    if (resVal) resVal.textContent = '';
    modal.classList.add('open');
  },

  closeResetPasswordModal() {
    const modal = document.getElementById('admin-reset-pwd-modal');
    if (modal) modal.classList.remove('open');
  },

  generateRandomPassword() {
    const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#';
    let out = 'Dk-';
    for (let i = 0; i < 10; i++) {
      out += chars.charAt(Math.floor(Math.random() * chars.length));
    }
    const inpEl = document.getElementById('admin-reset-pwd-input');
    if (inpEl) inpEl.value = out;
  },

  async submitResetPassword() {
    const userId = document.getElementById('admin-reset-pwd-user-id')?.value;
    const inpEl = document.getElementById('admin-reset-pwd-input');
    const errEl = document.getElementById('admin-reset-pwd-error');
    const resBox = document.getElementById('admin-reset-pwd-result');
    const resVal = document.getElementById('admin-reset-pwd-value');
    const btn = document.getElementById('btn-admin-reset-pwd-submit');
    if (!userId) return;

    const customPwd = inpEl ? inpEl.value.trim() : '';
    if (errEl) { errEl.textContent = ''; errEl.style.display = 'none'; }
    if (customPwd && customPwd.length < 6) {
      const msg = this._t('admin_err_password_min', 'La contraseña debe tener al menos 6 caracteres.');
      if (errEl) { errEl.textContent = msg; errEl.style.display = 'block'; }
      this._toast(msg, 'danger');
      return;
    }

    if (btn) btn.disabled = true;
    try {
      const payload = customPwd ? { new_password: customPwd } : {};
      const res = await fetch(`/api/admin/users/${encodeURIComponent(userId)}/reset-password`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await window.readApiJson(res);
      if (resVal) resVal.textContent = data.temporary_password || customPwd;
      if (resBox) resBox.style.display = 'block';
      this._toast(this._t('admin_reset_pwd_ok', 'Contraseña restablecida correctamente'), 'success');
    } catch (e) {
      const msg = e.message || 'Error';
      if (errEl) { errEl.textContent = msg; errEl.style.display = 'block'; }
      this._toast(msg, 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  async copyResetPassword() {
    const val = document.getElementById('admin-reset-pwd-value')?.textContent || '';
    if (!val) return;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(val);
      } else {
        const ta = document.createElement('textarea');
        ta.value = val;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      this._toast(this._t('admin_reset_pwd_copied', 'Contraseña copiada al portapapeles'), 'success');
    } catch (_) {}
  },

  async deleteUser(userId) {
    const confirmMsg = this._t('admin_confirm_delete_user', '¿Eliminar este usuario?');
    const ok = typeof App !== 'undefined' && App.confirm
      ? await App.confirm({
          title: this._t('admin_btn_delete', 'Eliminar'),
          message: confirmMsg,
          confirmText: this._t('admin_btn_delete', 'Eliminar'),
          danger: true
        })
      : window.confirm(confirmMsg);
    if (!ok) return;
    try {
      const res = await fetch(`/api/admin/users/${userId}`, { method: 'DELETE' });
      await window.readApiJson(res);
      this._toast(this._t('admin_deleted_ok', 'Eliminado correctamente'), 'success');
      await this.loadHub();
    } catch (e) {
      this._toast(e.message, 'danger');
    }
  },

  _formatNetData(mb) {
    const val = Number(mb || 0);
    if (val >= 1024) return `${(val / 1024).toFixed(2)} GB`;
    return `${val.toFixed(1)} MB`;
  },

  initNetworkMonitor() {
    if (this.netInitialized) return;
    this.netCanvas = document.getElementById('hub-net-chart-canvas');
    this.resCanvas = document.getElementById('hub-res-chart-canvas');
    if (!this.netCanvas && !this.resCanvas) return;
    this.netInitialized = true;
    this.resMode = this.resMode || 'cpu';
    this.resSeriesVisibility = this.resSeriesVisibility || {};
    this.resHoverPoint = null;

    if (this.netCanvas) {
      this.netCtx = this.netCanvas.getContext('2d');
      this.netCanvas.addEventListener('mousemove', (e) => this.handleNetMouseMove(e));
      this.netCanvas.addEventListener('mouseleave', () => this.handleNetMouseLeave());
    }
    if (this.resCanvas) {
      this.resCtx = this.resCanvas.getContext('2d');
      this.resCanvas.addEventListener('mousemove', (e) => this.handleResMouseMove(e));
      this.resCanvas.addEventListener('mouseleave', () => this.handleResMouseLeave());
    }

    const redrawAll = () => {
      this.redrawNetworkChart();
      this.redrawResourceChart();
    };
    if (window.ResizeObserver) {
      const ro = new ResizeObserver(redrawAll);
      if (this.netCanvas && this.netCanvas.parentElement) ro.observe(this.netCanvas.parentElement);
      if (this.resCanvas && this.resCanvas.parentElement) ro.observe(this.resCanvas.parentElement);
    } else {
      window.addEventListener('resize', redrawAll);
    }
    window.addEventListener('dockraft:language_changed', () => {
      this.renderNetworkKPIs();
      this.renderNetworkLegend();
      this.renderResourceLegend();
      this.renderNetworkTable();
    });
  },

  async loadNetworkMonitor() {
    if (!this._isAdmin()) return;
    this.initNetworkMonitor();
    await this.fetchNetworkHistory();
    this.startNetworkPolling();
  },

  startNetworkPolling() {
    this.stopNetworkPolling();
    this.netPollTimer = setInterval(() => {
      if (typeof App !== 'undefined' && App.activeTab === 'hub-network') {
        this.fetchNetworkHistory();
      }
    }, 10000);
  },

  stopNetworkPolling() {
    if (this.netPollTimer) {
      clearInterval(this.netPollTimer);
      this.netPollTimer = null;
    }
  },

  async fetchNetworkHistory() {
    try {
      const res = await fetch('/api/admin/network/history');
      const data = await window.readApiJson(res);
      this.netHistory = data.history || [];
      this.netSummary = data.summary || null;
      this.netServers = data.servers || [];
      this.renderNetworkKPIs();
      this.renderNetworkLegend();
      this.renderResourceLegend();
      this.renderNetworkTable();
      this.redrawNetworkChart();
      this.redrawResourceChart();
    } catch (_) {}
  },

  async resetNetworkHistory() {
    const confirmMsg = this._t('hub_net_reset_confirm', '¿Deseas vaciar el historial de red y reiniciar los contadores de sesión?');
    const ok = typeof App !== 'undefined' && App.confirm
      ? await App.confirm({
          title: this._t('t_metric_btn_reset', 'Vaciar Historial'),
          message: confirmMsg,
          confirmText: this._t('t_metric_btn_reset', 'Vaciar Historial'),
          danger: true
        })
      : window.confirm(confirmMsg);
    if (!ok) return;
    try {
      const res = await fetch('/api/admin/network/reset', { method: 'POST' });
      await window.readApiJson(res);
      this.netHistory = [];
      await this.fetchNetworkHistory();
      this._toast(this._t('hub_net_reset_ok', 'Historial de red reiniciado correctamente'), 'success');
    } catch (e) {
      this._toast(e.message, 'danger');
    }
  },

  async pingServer(instId) {
    try {
      const res = await fetch(`/api/admin/network/ping/${encodeURIComponent(instId)}`, { method: 'POST' });
      await window.readApiJson(res);
      await this.fetchNetworkHistory();
    } catch (e) {
      this._toast(e.message, 'danger');
    }
  },

  renderNetworkKPIs() {
    const countEl = document.getElementById('hub-net-sample-count');
    const resCountEl = document.getElementById('hub-res-sample-count');
    const overlay = document.getElementById('hub-net-empty-overlay');
    const resOverlay = document.getElementById('hub-res-empty-overlay');
    const n = this.netHistory.length;
    const sampleTxt = this._tf('t_metric_samples', [n], `${n} muestras`);
    if (countEl) countEl.textContent = sampleTxt;
    if (resCountEl) resCountEl.textContent = sampleTxt;
    if (overlay) overlay.style.display = (n < 2) ? 'flex' : 'none';
    if (resOverlay) resOverlay.style.display = (n < 2) ? 'flex' : 'none';
    if (!this.netSummary) return;
    const s = this.netSummary;

    const cpuEl = document.getElementById('hub-mon-kpi-cpu');
    const cpuSubEl = document.getElementById('hub-mon-kpi-cpu-sub');
    const ramEl = document.getElementById('hub-mon-kpi-ram');
    const ramSubEl = document.getElementById('hub-mon-kpi-ram-sub');
    if (cpuEl) cpuEl.textContent = `${Number(s.host_cpu_pct || 0).toFixed(1)}%`;
    if (cpuSubEl) cpuSubEl.textContent = `${s.host_cpu_cores || 1} vCPU`;
    if (ramEl) ramEl.textContent = `${Number(s.host_ram_pct || 0).toFixed(1)}%`;
    if (ramSubEl) {
      const usedGb = (Number(s.host_ram_used_mb || 0) / 1024).toFixed(1);
      const totGb = (Number(s.host_ram_total_mb || 0) / 1024).toFixed(1);
      ramSubEl.textContent = `${usedGb} / ${totGb} GB`;
    }

    const liveEl = document.getElementById('hub-net-kpi-live');
    const mbpsEl = document.getElementById('hub-net-kpi-mbps');
    const peaksEl = document.getElementById('hub-net-kpi-peaks');
    const avgEl = document.getElementById('hub-net-kpi-avg');
    const totalEl = document.getElementById('hub-net-kpi-total');
    const dropsEl = document.getElementById('hub-net-kpi-drops');
    const connsEl = document.getElementById('hub-net-kpi-conns');
    const srvsEl = document.getElementById('hub-net-kpi-servers');

    if (liveEl) liveEl.textContent = `↓ ${this._formatNetRate(s.rx_kbps)} · ↑ ${this._formatNetRate(s.tx_kbps)}`;
    if (mbpsEl) mbpsEl.textContent = `${Number(s.rx_mbps || 0).toFixed(2)} / ${Number(s.tx_mbps || 0).toFixed(2)} Mbps`;
    if (peaksEl) peaksEl.textContent = `↓ ${this._formatNetRate(s.peak_rx_kbps)} · ↑ ${this._formatNetRate(s.peak_tx_kbps)}`;
    if (avgEl) avgEl.textContent = `${this._t('t_metric_avg', 'Media:')} ↓ ${this._formatNetRate(s.avg_rx_kbps)} · ↑ ${this._formatNetRate(s.avg_tx_kbps)}`;
    if (totalEl) totalEl.textContent = `↓ ${this._formatNetData(s.rx_total_mb)} · ↑ ${this._formatNetData(s.tx_total_mb)}`;
    if (dropsEl) {
      const drops = Number(s.dropin || 0) + Number(s.dropout || 0);
      const errs = Number(s.errin || 0) + Number(s.errout || 0);
      dropsEl.textContent = `${drops} drop · ${errs} err`;
    }
    if (connsEl) connsEl.textContent = `${s.total_players || 0} jug · ${s.total_connections || 0} conn`;
    if (srvsEl) srvsEl.textContent = `${s.running_servers || 0} / ${s.total_servers || 0} online`;
  },

  renderNetworkLegend() {
    const container = document.getElementById('hub-net-legend');
    if (!container) return;

    const items = [
      { key: 'host_rx', color: '#22d3ee', label: this._t('hub_net_legend_rx', 'Host Bajada (↓ RX)') },
      { key: 'host_tx', color: '#a78bfa', label: this._t('hub_net_legend_tx', 'Host Subida (↑ TX)') }
    ];
    this.netServers.forEach((srv, idx) => {
      const key = `srv_${srv.id}`;
      if (this.netSeriesVisibility[key] === undefined) {
        this.netSeriesVisibility[key] = true;
      }
      items.push({
        key,
        color: this.netServerColors[idx % this.netServerColors.length],
        label: srv.name || srv.id
      });
    });

    container.innerHTML = items.map(item => {
      const checked = this.netSeriesVisibility[item.key] !== false ? 'checked' : '';
      return `<label style="display:flex; align-items:center; gap:6px; font-size:0.82rem; cursor:pointer; color:#cbd5e1;">
        <input type="checkbox" ${checked} onchange="Admin.toggleNetSeries('${this._esc(item.key)}', this.checked)">
        <span style="display:inline-block; width:10px; height:10px; background-color:${item.color}; border-radius:2px;"></span>
        <span>${this._esc(item.label)}</span>
      </label>`;
    }).join('');
  },

  toggleNetSeries(key, visible) {
    this.netSeriesVisibility[key] = Boolean(visible);
    this.redrawNetworkChart();
  },

  renderNetworkTable() {
    const tbody = document.getElementById('hub-net-servers-tbody');
    if (!tbody) return;
    if (!this.netServers.length) {
      tbody.innerHTML = `<tr><td colspan="7" style="text-align:center; color:var(--text-muted);">${this._esc(this._t('hub_no_servers', 'No hay servidores para mostrar.'))}</td></tr>`;
      return;
    }

    tbody.innerHTML = this.netServers.map((srv, idx) => {
      const color = this.netServerColors[idx % this.netServerColors.length];
      const rawStatus = (srv.status || 'OFFLINE').toUpperCase();
      const isRunning = rawStatus === 'RUNNING' || rawStatus === 'ONLINE' || rawStatus === 'STARTING';
      const statusBadge = `<span class="role-badge ${isRunning ? 'role-online' : ''}">${this._esc(rawStatus)}</span>`;
      const ownerSub = srv.owner_username
        ? `<div style="font-size:0.74rem; color:var(--text-muted); margin-top:2px;">@${this._esc(srv.owner_username)} · :${this._esc(srv.mc_port)}</div>`
        : `<div style="font-size:0.74rem; color:var(--text-muted); margin-top:2px;">:${this._esc(srv.mc_port)}</div>`;

      const cpuTxt = `${Number(srv.cpu_pct || 0).toFixed(1)}%`;
      const maxRamGb = (Number(srv.max_ram_mb || 2048) / 1024).toFixed(1);
      const usedRamTxt = `${Math.round(Number(srv.ram_mb || 0))} MB / ${maxRamGb} GB`;

      let pingHtml = `<span style="color:var(--text-muted);">${this._esc(this._t('hub_net_no_ip', 'Sin IP pública'))}</span>`;
      if (srv.display_address) {
        if (srv.reachable === true) {
          pingHtml = `<span class="role-badge role-online">${srv.latency_ms != null ? srv.latency_ms + ' ms' : 'Online'}</span>`;
        } else if (srv.reachable === false) {
          pingHtml = `<span class="role-badge role-suspended">${this._esc(this._t('hub_net_down', 'Sin respuesta'))}</span>`;
        } else {
          pingHtml = `<span class="role-badge">--</span>`;
        }
        pingHtml += ` <button type="button" class="btn btn-outline btn-xs" onclick="Admin.pingServer('${this._esc(srv.id)}')">${this._esc(this._t('hub_net_ping_btn', 'Ping'))}</button>`;
      }

      return `<tr>
        <td><span style="display:inline-block; width:8px; height:8px; border-radius:2px; background:${color}; margin-right:6px;"></span><strong>${this._esc(srv.name)}</strong>${ownerSub}</td>
        <td>${statusBadge}</td>
        <td style="font-family:var(--font-mono);">${cpuTxt}</td>
        <td style="font-family:var(--font-mono); font-size:0.8rem;">${usedRamTxt}</td>
        <td style="font-family:var(--font-mono);">${srv.players || 0} jug · ${srv.connections || 0} conn</td>
        <td style="font-family:var(--font-mono); font-size:0.8rem;"><span style="color:#22d3ee;">↓ ${this._formatNetRate(srv.rx_kbps)}</span> · <span style="color:#a78bfa;">↑ ${this._formatNetRate(srv.tx_kbps)}</span></td>
        <td>${pingHtml}</td>
      </tr>`;
    }).join('');
  },

  setMonitorResourceMode(mode) {
    this.resMode = mode || 'cpu';
    ['cpu', 'ram', 'players'].forEach(m => {
      const btn = document.getElementById(`hub-res-mode-${m}`);
      if (btn) btn.classList.toggle('active', m === this.resMode);
    });
    this.renderResourceLegend();
    this.redrawResourceChart();
  },

  renderResourceLegend() {
    const container = document.getElementById('hub-res-legend');
    if (!container) return;
    const mode = this.resMode || 'cpu';
    const items = [];
    if (mode === 'cpu') {
      items.push({ key: 'host_res', color: '#f59e0b', label: this._t('hub_mon_host_cpu', 'CPU Host (%)') });
    } else if (mode === 'ram') {
      items.push({ key: 'host_res', color: '#3fb950', label: this._t('hub_mon_host_ram', 'RAM Host (%)') });
    } else {
      items.push({ key: 'host_res', color: '#d29922', label: this._t('hub_mon_total_players', 'Total Jugadores') });
    }
    this.netServers.forEach((srv, idx) => {
      const key = `res_srv_${srv.id}`;
      if (this.resSeriesVisibility[key] === undefined) {
        this.resSeriesVisibility[key] = true;
      }
      items.push({
        key,
        color: this.netServerColors[idx % this.netServerColors.length],
        label: srv.name || srv.id
      });
    });

    container.innerHTML = items.map(item => {
      const checked = this.resSeriesVisibility[item.key] !== false ? 'checked' : '';
      return `<label style="display:flex; align-items:center; gap:6px; font-size:0.82rem; cursor:pointer; color:#cbd5e1;">
        <input type="checkbox" ${checked} onchange="Admin.toggleResourceSeries('${this._esc(item.key)}', this.checked)">
        <span style="display:inline-block; width:10px; height:10px; background-color:${item.color}; border-radius:2px;"></span>
        <span>${this._esc(item.label)}</span>
      </label>`;
    }).join('');
  },

  toggleResourceSeries(key, visible) {
    this.resSeriesVisibility[key] = Boolean(visible);
    this.redrawResourceChart();
  },

  redrawResourceChart() {
    if (!this.resCanvas || !this.resCtx) return;
    const parent = this.resCanvas.parentElement;
    if (!parent) return;

    const dpr = window.devicePixelRatio || 1;
    const w = parent.clientWidth;
    const h = parent.clientHeight;
    if (w === 0 || h === 0) return;

    this.resCanvas.width = w * dpr;
    this.resCanvas.height = h * dpr;
    this.resCtx.resetTransform ? this.resCtx.resetTransform() : this.resCtx.setTransform(1, 0, 0, 1, 0, 0);
    this.resCtx.scale(dpr, dpr);

    const ctx = this.resCtx;
    ctx.clearRect(0, 0, w, h);

    const padding = { top: 20, right: 24, bottom: 30, left: 54 };
    const chartW = w - padding.left - padding.right;
    const chartH = h - padding.top - padding.bottom;
    if (chartW <= 0 || chartH <= 0) return;

    const mode = this.resMode || 'cpu';
    let maxScale = 100;
    if (mode === 'players') {
      let maxPl = 5;
      for (const s of this.netHistory) {
        maxPl = Math.max(maxPl, Number(s.total_players || 0));
      }
      maxScale = Math.max(5, Math.ceil(maxPl * 1.25));
    }

    ctx.lineWidth = 1;
    ctx.strokeStyle = 'rgba(48, 54, 61, 0.45)';
    ctx.fillStyle = '#8b949e';
    ctx.font = '10px Inter, -apple-system, sans-serif';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';

    const ySteps = 4;
    for (let i = 0; i <= ySteps; i++) {
      const val = (maxScale / ySteps) * i;
      const y = padding.top + chartH - (chartH * (i / ySteps));
      ctx.beginPath();
      ctx.moveTo(padding.left, y);
      ctx.lineTo(w - padding.right, y);
      ctx.stroke();
      const label = mode === 'players' ? String(Math.round(val)) : `${Math.round(val)}%`;
      ctx.fillText(label, padding.left - 8, y);
    }

    if (this.netHistory.length < 2) return;

    const dataLen = this.netHistory.length;
    const stepX = chartW / (dataLen - 1);

    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    const xTicks = Math.min(5, dataLen);
    for (let i = 0; i < xTicks; i++) {
      const idx = Math.floor((dataLen - 1) * (i / Math.max(1, xTicks - 1)));
      const x = padding.left + idx * stepX;
      ctx.fillText(this.netHistory[idx].time_str || '', x, h - padding.bottom + 8);
    }

    const drawSeries = (points, color, dashed = false) => {
      ctx.save();
      ctx.beginPath();
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.lineJoin = 'round';
      if (dashed) ctx.setLineDash([5, 4]);
      points.forEach((val, i) => {
        const x = padding.left + i * stepX;
        const norm = Math.min(1, Math.max(0, Number(val || 0) / maxScale));
        const y = padding.top + chartH - (norm * chartH);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
      ctx.restore();
    };

    if (this.resSeriesVisibility.host_res !== false) {
      const hostColor = mode === 'cpu' ? '#f59e0b' : (mode === 'ram' ? '#3fb950' : '#d29922');
      const hostPts = this.netHistory.map(s => {
        if (mode === 'cpu') return Number(s.host_cpu_pct || 0);
        if (mode === 'ram') return Number(s.host_ram_pct || 0);
        return Number(s.total_players || 0);
      });
      drawSeries(hostPts, hostColor, true);
    }

    this.netServers.forEach((srv, idx) => {
      if (this.resSeriesVisibility[`res_srv_${srv.id}`] === false) return;
      const color = this.netServerColors[idx % this.netServerColors.length];
      const pts = this.netHistory.map(s => {
        const sv = s.servers && s.servers[srv.id] ? s.servers[srv.id] : null;
        if (!sv) return 0;
        if (mode === 'cpu') return Number(sv.cpu_pct || 0);
        if (mode === 'ram') return Number(sv.ram_pct || 0);
        return Number(sv.players || 0);
      });
      drawSeries(pts, color, false);
    });

    if (this.resHoverPoint && this.resHoverPoint.idx >= 0 && this.resHoverPoint.idx < dataLen) {
      const hx = padding.left + this.resHoverPoint.idx * stepX;
      ctx.save();
      ctx.beginPath();
      ctx.strokeStyle = 'rgba(245, 158, 11, 0.55)';
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      ctx.moveTo(hx, padding.top);
      ctx.lineTo(hx, padding.top + chartH);
      ctx.stroke();
      ctx.restore();
    }
  },

  handleResMouseMove(e) {
    if (!this.resCanvas || this.netHistory.length < 2) return;
    const rect = this.resCanvas.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    const padding = { left: 54, right: 24 };
    const chartW = rect.width - padding.left - padding.right;
    if (x < padding.left || x > rect.width - padding.right) {
      this.handleResMouseLeave();
      return;
    }

    const ratio = (x - padding.left) / Math.max(1, chartW);
    const idx = Math.min(this.netHistory.length - 1, Math.max(0, Math.round(ratio * (this.netHistory.length - 1))));
    this.resHoverPoint = { idx };
    this.redrawResourceChart();

    const sample = this.netHistory[idx];
    const tooltip = document.getElementById('hub-res-tooltip');
    const tTime = document.getElementById('hub-res-tooltip-time');
    const tBody = document.getElementById('hub-res-tooltip-body');
    if (!tooltip || !tTime || !tBody) return;

    tTime.textContent = sample.time_str || '--:--:--';
    const mode = this.resMode || 'cpu';
    const rows = [];
    if (mode === 'cpu') {
      rows.push(`<div style="display:flex; justify-content:space-between; gap:14px;"><span style="color:#f59e0b;">CPU Host</span><span style="font-family:var(--font-mono);">${Number(sample.host_cpu_pct || 0).toFixed(1)}%</span></div>`);
    } else if (mode === 'ram') {
      rows.push(`<div style="display:flex; justify-content:space-between; gap:14px;"><span style="color:#3fb950;">RAM Host</span><span style="font-family:var(--font-mono);">${Number(sample.host_ram_pct || 0).toFixed(1)}%</span></div>`);
    } else {
      rows.push(`<div style="display:flex; justify-content:space-between; gap:14px;"><span style="color:#d29922;">Total Jugadores</span><span style="font-family:var(--font-mono);">${sample.total_players || 0}</span></div>`);
    }

    if (sample.servers) {
      this.netServers.forEach((srv, sIdx) => {
        const sv = sample.servers[srv.id];
        if (!sv) return;
        const color = this.netServerColors[sIdx % this.netServerColors.length];
        const val = mode === 'cpu'
          ? `${Number(sv.cpu_pct || 0).toFixed(1)}%`
          : (mode === 'ram' ? `${Number(sv.ram_pct || 0).toFixed(1)}% (${Math.round(sv.ram_mb || 0)} MB)` : `${sv.players || 0} jug`);
        rows.push(`<div style="display:flex; justify-content:space-between; gap:14px; border-top:1px solid rgba(48,54,61,0.5); padding-top:2px;">
          <span style="color:${color}; font-weight:600;">${this._esc(srv.name || srv.id)}</span>
          <span style="font-family:var(--font-mono);">${val}</span>
        </div>`);
      });
    }

    tBody.innerHTML = rows.join('');
    tooltip.style.display = 'block';
    const tooltipW = 240;
    let posX = x + 15;
    if (posX + tooltipW > rect.width) posX = x - tooltipW - 15;
    tooltip.style.left = `${posX}px`;
    tooltip.style.top = `${Math.max(10, y - 40)}px`;
  },

  handleResMouseLeave() {
    this.resHoverPoint = null;
    const tooltip = document.getElementById('hub-res-tooltip');
    if (tooltip) tooltip.style.display = 'none';
    this.redrawResourceChart();
  },

  redrawNetworkChart() {
    if (!this.netCanvas || !this.netCtx) return;
    const parent = this.netCanvas.parentElement;
    if (!parent) return;

    const dpr = window.devicePixelRatio || 1;
    const w = parent.clientWidth;
    const h = parent.clientHeight;
    if (w === 0 || h === 0) return;

    this.netCanvas.width = w * dpr;
    this.netCanvas.height = h * dpr;
    this.netCtx.resetTransform ? this.netCtx.resetTransform() : this.netCtx.setTransform(1, 0, 0, 1, 0, 0);
    this.netCtx.scale(dpr, dpr);

    const ctx = this.netCtx;
    ctx.clearRect(0, 0, w, h);

    const padding = { top: 20, right: 24, bottom: 30, left: 68 };
    const chartW = w - padding.left - padding.right;
    const chartH = h - padding.top - padding.bottom;
    if (chartW <= 0 || chartH <= 0) return;

    let rawMax = 0;
    for (const s of this.netHistory) {
      if (this.netSeriesVisibility.host_rx !== false) rawMax = Math.max(rawMax, Number(s.rx_kbps || 0));
      if (this.netSeriesVisibility.host_tx !== false) rawMax = Math.max(rawMax, Number(s.tx_kbps || 0));
      if (s.servers) {
        this.netServers.forEach(srv => {
          if (this.netSeriesVisibility[`srv_${srv.id}`] !== false && s.servers[srv.id]) {
            const sv = s.servers[srv.id];
            rawMax = Math.max(rawMax, Number(sv.rx_kbps || 0) + Number(sv.tx_kbps || 0));
          }
        });
      }
    }
    const maxScale = Math.max(64, Math.ceil(rawMax * 1.15));

    ctx.lineWidth = 1;
    ctx.strokeStyle = 'rgba(48, 54, 61, 0.45)';
    ctx.fillStyle = '#8b949e';
    ctx.font = '10px Inter, -apple-system, sans-serif';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';

    const ySteps = 4;
    for (let i = 0; i <= ySteps; i++) {
      const val = (maxScale / ySteps) * i;
      const y = padding.top + chartH - (chartH * (i / ySteps));
      ctx.beginPath();
      ctx.moveTo(padding.left, y);
      ctx.lineTo(w - padding.right, y);
      ctx.stroke();
      ctx.fillText(this._formatNetRate(val), padding.left - 8, y);
    }

    if (this.netHistory.length < 2) return;

    const dataLen = this.netHistory.length;
    const stepX = chartW / (dataLen - 1);

    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    const xTicks = Math.min(5, dataLen);
    for (let i = 0; i < xTicks; i++) {
      const idx = Math.floor((dataLen - 1) * (i / (xTicks - 1)));
      const sample = this.netHistory[idx];
      if (!sample) continue;
      const x = padding.left + (idx * stepX);
      ctx.fillText(sample.time_str || '', x, padding.top + chartH + 8);
    }

    if (this.netSeriesVisibility.host_rx !== false) {
      this.drawNetSeries(ctx, this.netHistory, s => Number(s.rx_kbps || 0), maxScale, '#22d3ee', 'rgba(34, 211, 238, 0.12)', padding, chartH, stepX);
    }
    if (this.netSeriesVisibility.host_tx !== false) {
      this.drawNetSeries(ctx, this.netHistory, s => Number(s.tx_kbps || 0), maxScale, '#a78bfa', 'rgba(167, 139, 250, 0.12)', padding, chartH, stepX);
    }

    this.netServers.forEach((srv, idx) => {
      if (this.netSeriesVisibility[`srv_${srv.id}`] === false) return;
      const color = this.netServerColors[idx % this.netServerColors.length];
      this.drawNetSeries(
        ctx,
        this.netHistory,
        s => {
          const sv = s.servers && s.servers[srv.id];
          return sv ? (Number(sv.rx_kbps || 0) + Number(sv.tx_kbps || 0)) : 0;
        },
        maxScale,
        color,
        null,
        padding,
        chartH,
        stepX
      );
    });

    if (this.netHoverPoint && this.netHoverPoint.index >= 0 && this.netHoverPoint.index < dataLen) {
      const hx = padding.left + (this.netHoverPoint.index * stepX);
      ctx.beginPath();
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = '#22d3ee';
      ctx.lineWidth = 1.5;
      ctx.moveTo(hx, padding.top);
      ctx.lineTo(hx, padding.top + chartH);
      ctx.stroke();
      ctx.setLineDash([]);
    }
  },

  drawNetSeries(ctx, data, valExtractor, maxVal, strokeColor, fillColor, padding, chartH, stepX) {
    if (!data.length) return;
    ctx.beginPath();
    const points = [];
    for (let i = 0; i < data.length; i++) {
      const raw = valExtractor(data[i]);
      const norm = Math.max(0, Math.min(100, (raw / maxVal) * 100));
      const x = padding.left + (i * stepX);
      const y = padding.top + chartH - (chartH * (norm / 100));
      points.push({ x, y });
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = strokeColor;
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    ctx.stroke();

    if (fillColor && points.length > 1) {
      ctx.beginPath();
      ctx.moveTo(points[0].x, padding.top + chartH);
      for (const pt of points) ctx.lineTo(pt.x, pt.y);
      ctx.lineTo(points[points.length - 1].x, padding.top + chartH);
      ctx.closePath();
      ctx.fillStyle = fillColor;
      ctx.fill();
    }
  },

  handleNetMouseMove(e) {
    if (this.netHistory.length < 2 || !this.netCanvas) return;
    const rect = this.netCanvas.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;

    const padding = { top: 20, right: 24, bottom: 30, left: 68 };
    const chartW = rect.width - padding.left - padding.right;
    if (x < padding.left || x > rect.width - padding.right || chartW <= 0) {
      this.handleNetMouseLeave();
      return;
    }

    const relX = x - padding.left;
    const idx = Math.round((relX / chartW) * (this.netHistory.length - 1));
    const safeIdx = Math.max(0, Math.min(this.netHistory.length - 1, idx));
    this.netHoverPoint = { index: safeIdx, x, y };
    this.redrawNetworkChart();
    this.showNetTooltip(this.netHistory[safeIdx], x, y, rect);
  },

  showNetTooltip(sample, x, y, rect) {
    const tooltip = document.getElementById('hub-net-tooltip');
    const tTime = document.getElementById('hub-net-tooltip-time');
    const tBody = document.getElementById('hub-net-tooltip-body');
    if (!tooltip || !tTime || !tBody || !sample) return;

    tTime.textContent = sample.time_str || '--:--:--';
    const rows = [
      `<div style="display:flex; justify-content:space-between; gap:14px;">
         <span style="color:#22d3ee; font-weight:600;">${this._esc(this._t('hub_net_legend_rx', 'Host Bajada (↓ RX)'))}</span>
         <span style="font-family:var(--font-mono);">${this._formatNetRate(sample.rx_kbps)}</span>
       </div>`,
      `<div style="display:flex; justify-content:space-between; gap:14px;">
         <span style="color:#a78bfa; font-weight:600;">${this._esc(this._t('hub_net_legend_tx', 'Host Subida (↑ TX)'))}</span>
         <span style="font-family:var(--font-mono);">${this._formatNetRate(sample.tx_kbps)}</span>
       </div>`
    ];

    if (sample.servers) {
      this.netServers.forEach((srv, idx) => {
        const sv = sample.servers[srv.id];
        if (!sv) return;
        const color = this.netServerColors[idx % this.netServerColors.length];
        rows.push(`<div style="display:flex; justify-content:space-between; gap:14px; border-top:1px solid rgba(48,54,61,0.5); padding-top:2px;">
          <span style="color:${color}; font-weight:600;">${this._esc(srv.name || srv.id)}</span>
          <span style="font-family:var(--font-mono);">↓ ${this._formatNetRate(sv.rx_kbps)} · ↑ ${this._formatNetRate(sv.tx_kbps)}</span>
        </div>`);
      });
    }

    tBody.innerHTML = rows.join('');
    tooltip.style.display = 'block';
    const tooltipW = 240;
    let posX = x + 15;
    if (posX + tooltipW > rect.width) {
      posX = x - tooltipW - 15;
    }
    tooltip.style.left = `${posX}px`;
    tooltip.style.top = `${Math.max(10, y - 40)}px`;
  },

  handleNetMouseLeave() {
    this.netHoverPoint = null;
    const tooltip = document.getElementById('hub-net-tooltip');
    if (tooltip) tooltip.style.display = 'none';
    this.redrawNetworkChart();
  },

  validateInstancePort() {
    const portEl = document.getElementById('admin-inst-port');
    const portErr = document.getElementById('admin-inst-port-error');
    const editId = (document.getElementById('admin-inst-edit-id')?.value || '').trim();
    if (!portEl) return { valid: true, message: '' };

    const raw = (portEl.value || '').trim();
    const port = Number(raw);
    let errMsg = '';

    if (!raw || !Number.isInteger(port) || port < 1024 || port > 65535) {
      errMsg = this._t('admin_err_port_range', 'El puerto debe ser un número entero entre 1024 y 65535.');
    } else {
      const conflict = this.instances.find(i => i.id !== editId && Number(i.mc_port) === port);
      if (conflict) {
        errMsg = this._tf('admin_err_port_in_use', [port, conflict.name || conflict.id], `El puerto ${port} ya está en uso por "${conflict.name || conflict.id}".`);
      } else if (port >= 19133 && port <= 19999 && port % 2 === 1) {
        const pairConflict = this.instances.find(i => i.id !== editId && Number(i.mc_port) === (port - 1));
        if (pairConflict) {
          errMsg = this._tf('admin_err_port_bedrock_v6', [port, pairConflict.name || pairConflict.id, port - 1], `El puerto ${port} está reservado como par IPv6 de Bedrock para "${pairConflict.name || pairConflict.id}" (puerto ${port - 1}). Usa otro puerto.`);
        }
      }
    }

    if (errMsg) {
      portEl.classList.add('input-error');
      if (portErr) {
        portErr.textContent = errMsg;
        portErr.style.display = 'block';
      }
      return { valid: false, message: errMsg };
    }

    portEl.classList.remove('input-error');
    if (portErr) {
      portErr.textContent = '';
      portErr.style.display = 'none';
    }
    return { valid: true, message: '' };
  },

  openInstanceModal(instId = null) {
    const card = document.getElementById('admin-instance-form-card');
    if (!card) return;
    this._clearFormErrors('admin-instance-form-card', 'admin-instance-form-error');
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
    this.validateInstancePort();
    card.style.display = 'block';
    card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  },

  closeInstanceModal() {
    const card = document.getElementById('admin-instance-form-card');
    if (card) card.style.display = 'none';
  },

  async saveInstance() {
    this._clearFormErrors('admin-instance-form-card', 'admin-instance-form-error');
    const editId = document.getElementById('admin-inst-edit-id').value;
    const ownerVal = document.getElementById('admin-inst-owner') ? Number(document.getElementById('admin-inst-owner').value) : null;
    const name = document.getElementById('admin-inst-name').value.trim();
    const mcPort = Number(document.getElementById('admin-inst-port').value);
    const displayAddress = document.getElementById('admin-inst-display-addr').value.trim();
    const maxRamMb = Number(document.getElementById('admin-inst-ram').value);
    const maxCpuCores = Number(document.getElementById('admin-inst-cpu').value);
    const maxDiskGb = Number(document.getElementById('admin-inst-disk').value);
    const maxBackups = Number(document.getElementById('admin-inst-backups').value);

    const fail = (msg, fieldId) => {
      this._showFormError('admin-instance-form-error', msg, fieldId ? [fieldId] : []);
      if (fieldId) document.getElementById(fieldId)?.focus();
      this._toast(msg, 'danger');
    };

    if (!name || name.length > 64) {
      return fail(this._t('admin_err_name_required', 'El nombre del servidor es obligatorio (1 a 64 caracteres).'), 'admin-inst-name');
    }
    const portCheck = this.validateInstancePort();
    if (!portCheck.valid) {
      return fail(portCheck.message, 'admin-inst-port');
    }
    if (!Number.isInteger(maxRamMb) || maxRamMb < 512 || maxRamMb > 262144) {
      return fail(this._t('admin_err_ram_invalid', 'La RAM máxima debe estar entre 512 MB y 262144 MB.'), 'admin-inst-ram');
    }
    if (!Number.isInteger(maxCpuCores) || maxCpuCores < 1 || maxCpuCores > 128) {
      return fail(this._t('admin_err_cpu_invalid', 'Los núcleos de CPU deben estar entre 1 y 128.'), 'admin-inst-cpu');
    }
    if (Number.isNaN(maxDiskGb) || maxDiskGb < 0 || maxDiskGb > 10000) {
      return fail(this._t('admin_err_disk_invalid', 'La cuota de disco debe estar entre 0 y 10000 GB.'), 'admin-inst-disk');
    }
    if (!Number.isInteger(maxBackups) || maxBackups < 1 || maxBackups > 200) {
      return fail(this._t('admin_err_backups_invalid', 'El máximo de respaldos debe estar entre 1 y 200.'), 'admin-inst-backups');
    }

    const payload = {
      name,
      mc_port: mcPort,
      display_address: displayAddress,
      max_ram_mb: maxRamMb,
      max_cpu_cores: maxCpuCores,
      max_disk_gb: maxDiskGb,
      max_backups: maxBackups
    };
    if (this._isMultiUser() && ownerVal) payload.owner_id = ownerVal;

    const saveBtn = document.getElementById('admin-inst-save-btn');
    if (saveBtn) saveBtn.disabled = true;
    try {
      const res = await fetch(editId ? `/api/admin/instances/${encodeURIComponent(editId)}` : '/api/admin/instances', {
        method: editId ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      await window.readApiJson(res);
      this._toast(this._t('admin_saved_ok', 'Guardado correctamente'), 'success');
      this.closeInstanceModal();
      await this.loadHub();
    } catch (e) {
      const msg = e.message || 'Error guardando instancia';
      this._showFormError('admin-instance-form-error', msg);
      this._toast(msg, 'danger');
    } finally {
      if (saveBtn) saveBtn.disabled = false;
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
      this._toast(e.message, 'danger');
    }
  },

  async deleteInstance(instId) {
    const confirmMsg = this._t('admin_confirm_delete_instance', '¿Eliminar esta instancia de la base de datos?');
    const ok = typeof App !== 'undefined' && App.confirm
      ? await App.confirm({
          title: this._t('admin_btn_delete', 'Eliminar'),
          message: confirmMsg,
          confirmText: this._t('admin_btn_delete', 'Eliminar'),
          danger: true
        })
      : window.confirm(confirmMsg);
    if (!ok) return;
    try {
      const res = await fetch(`/api/admin/instances/${encodeURIComponent(instId)}`, { method: 'DELETE' });
      await window.readApiJson(res);
      this._toast(this._t('admin_deleted_ok', 'Eliminado correctamente'), 'success');
      await this.loadHub();
    } catch (e) {
      this._toast(e.message, 'danger');
    }
  },

  _formatNetData(mb) {
    const val = Number(mb || 0);
    if (val >= 1024) return `${(val / 1024).toFixed(2)} GB`;
    return `${val.toFixed(1)} MB`;
  },

  initNetworkMonitor() {
    if (this.netInitialized) return;
    this.netCanvas = document.getElementById('hub-net-chart-canvas');
    this.resCanvas = document.getElementById('hub-res-chart-canvas');
    if (!this.netCanvas && !this.resCanvas) return;
    this.netInitialized = true;
    this.resMode = this.resMode || 'cpu';
    this.resSeriesVisibility = this.resSeriesVisibility || {};
    this.resHoverPoint = null;

    if (this.netCanvas) {
      this.netCtx = this.netCanvas.getContext('2d');
      this.netCanvas.addEventListener('mousemove', (e) => this.handleNetMouseMove(e));
      this.netCanvas.addEventListener('mouseleave', () => this.handleNetMouseLeave());
    }
    if (this.resCanvas) {
      this.resCtx = this.resCanvas.getContext('2d');
      this.resCanvas.addEventListener('mousemove', (e) => this.handleResMouseMove(e));
      this.resCanvas.addEventListener('mouseleave', () => this.handleResMouseLeave());
    }

    const redrawAll = () => {
      this.redrawNetworkChart();
      this.redrawResourceChart();
    };
    if (window.ResizeObserver) {
      const ro = new ResizeObserver(redrawAll);
      if (this.netCanvas && this.netCanvas.parentElement) ro.observe(this.netCanvas.parentElement);
      if (this.resCanvas && this.resCanvas.parentElement) ro.observe(this.resCanvas.parentElement);
    } else {
      window.addEventListener('resize', redrawAll);
    }
    window.addEventListener('dockraft:language_changed', () => {
      this.renderNetworkKPIs();
      this.renderNetworkLegend();
      this.renderResourceLegend();
      this.renderNetworkTable();
    });
  },

  async loadNetworkMonitor() {
    if (!this._isAdmin()) return;
    this.initNetworkMonitor();
    await this.fetchNetworkHistory();
    this.startNetworkPolling();
  },

  startNetworkPolling() {
    this.stopNetworkPolling();
    this.netPollTimer = setInterval(() => {
      if (typeof App !== 'undefined' && App.activeTab === 'hub-network') {
        this.fetchNetworkHistory();
      }
    }, 10000);
  },

  stopNetworkPolling() {
    if (this.netPollTimer) {
      clearInterval(this.netPollTimer);
      this.netPollTimer = null;
    }
  },

  async fetchNetworkHistory() {
    try {
      const res = await fetch('/api/admin/network/history');
      const data = await window.readApiJson(res);
      this.netHistory = data.history || [];
      this.netSummary = data.summary || null;
      this.netServers = data.servers || [];
      this.renderNetworkKPIs();
      this.renderNetworkLegend();
      this.renderResourceLegend();
      this.renderNetworkTable();
      this.redrawNetworkChart();
      this.redrawResourceChart();
    } catch (_) {}
  },

  async resetNetworkHistory() {
    const confirmMsg = this._t('hub_net_reset_confirm', '¿Deseas vaciar el historial de red y reiniciar los contadores de sesión?');
    const ok = typeof App !== 'undefined' && App.confirm
      ? await App.confirm({
          title: this._t('t_metric_btn_reset', 'Vaciar Historial'),
          message: confirmMsg,
          confirmText: this._t('t_metric_btn_reset', 'Vaciar Historial'),
          danger: true
        })
      : window.confirm(confirmMsg);
    if (!ok) return;
    try {
      const res = await fetch('/api/admin/network/reset', { method: 'POST' });
      await window.readApiJson(res);
      this.netHistory = [];
      await this.fetchNetworkHistory();
      this._toast(this._t('hub_net_reset_ok', 'Historial de red reiniciado correctamente'), 'success');
    } catch (e) {
      this._toast(e.message, 'danger');
    }
  },

  async pingServer(instId) {
    try {
      const res = await fetch(`/api/admin/network/ping/${encodeURIComponent(instId)}`, { method: 'POST' });
      await window.readApiJson(res);
      await this.fetchNetworkHistory();
    } catch (e) {
      this._toast(e.message, 'danger');
    }
  },

  renderNetworkKPIs() {
    const countEl = document.getElementById('hub-net-sample-count');
    const resCountEl = document.getElementById('hub-res-sample-count');
    const overlay = document.getElementById('hub-net-empty-overlay');
    const resOverlay = document.getElementById('hub-res-empty-overlay');
    const n = this.netHistory.length;
    const sampleTxt = this._tf('t_metric_samples', [n], `${n} muestras`);
    if (countEl) countEl.textContent = sampleTxt;
    if (resCountEl) resCountEl.textContent = sampleTxt;
    if (overlay) overlay.style.display = (n < 2) ? 'flex' : 'none';
    if (resOverlay) resOverlay.style.display = (n < 2) ? 'flex' : 'none';
    if (!this.netSummary) return;
    const s = this.netSummary;

    const cpuEl = document.getElementById('hub-mon-kpi-cpu');
    const cpuSubEl = document.getElementById('hub-mon-kpi-cpu-sub');
    const ramEl = document.getElementById('hub-mon-kpi-ram');
    const ramSubEl = document.getElementById('hub-mon-kpi-ram-sub');
    if (cpuEl) cpuEl.textContent = `${Number(s.host_cpu_pct || 0).toFixed(1)}%`;
    if (cpuSubEl) cpuSubEl.textContent = `${s.host_cpu_cores || 1} vCPU`;
    if (ramEl) ramEl.textContent = `${Number(s.host_ram_pct || 0).toFixed(1)}%`;
    if (ramSubEl) {
      const usedGb = (Number(s.host_ram_used_mb || 0) / 1024).toFixed(1);
      const totGb = (Number(s.host_ram_total_mb || 0) / 1024).toFixed(1);
      ramSubEl.textContent = `${usedGb} / ${totGb} GB`;
    }

    const liveEl = document.getElementById('hub-net-kpi-live');
    const mbpsEl = document.getElementById('hub-net-kpi-mbps');
    const peaksEl = document.getElementById('hub-net-kpi-peaks');
    const avgEl = document.getElementById('hub-net-kpi-avg');
    const totalEl = document.getElementById('hub-net-kpi-total');
    const dropsEl = document.getElementById('hub-net-kpi-drops');
    const connsEl = document.getElementById('hub-net-kpi-conns');
    const srvsEl = document.getElementById('hub-net-kpi-servers');

    if (liveEl) liveEl.textContent = `↓ ${this._formatNetRate(s.rx_kbps)} · ↑ ${this._formatNetRate(s.tx_kbps)}`;
    if (mbpsEl) mbpsEl.textContent = `${Number(s.rx_mbps || 0).toFixed(2)} / ${Number(s.tx_mbps || 0).toFixed(2)} Mbps`;
    if (peaksEl) peaksEl.textContent = `↓ ${this._formatNetRate(s.peak_rx_kbps)} · ↑ ${this._formatNetRate(s.peak_tx_kbps)}`;
    if (avgEl) avgEl.textContent = `${this._t('t_metric_avg', 'Media:')} ↓ ${this._formatNetRate(s.avg_rx_kbps)} · ↑ ${this._formatNetRate(s.avg_tx_kbps)}`;
    if (totalEl) totalEl.textContent = `↓ ${this._formatNetData(s.rx_total_mb)} · ↑ ${this._formatNetData(s.tx_total_mb)}`;
    if (dropsEl) {
      const drops = Number(s.dropin || 0) + Number(s.dropout || 0);
      const errs = Number(s.errin || 0) + Number(s.errout || 0);
      dropsEl.textContent = `${drops} drop · ${errs} err`;
    }
    if (connsEl) connsEl.textContent = `${s.total_players || 0} jug · ${s.total_connections || 0} conn`;
    if (srvsEl) srvsEl.textContent = `${s.running_servers || 0} / ${s.total_servers || 0} online`;
  },

  renderNetworkLegend() {
    const container = document.getElementById('hub-net-legend');
    if (!container) return;

    const items = [
      { key: 'host_rx', color: '#22d3ee', label: this._t('hub_net_legend_rx', 'Host Bajada (↓ RX)') },
      { key: 'host_tx', color: '#a78bfa', label: this._t('hub_net_legend_tx', 'Host Subida (↑ TX)') }
    ];
    this.netServers.forEach((srv, idx) => {
      const key = `srv_${srv.id}`;
      if (this.netSeriesVisibility[key] === undefined) {
        this.netSeriesVisibility[key] = true;
      }
      items.push({
        key,
        color: this.netServerColors[idx % this.netServerColors.length],
        label: srv.name || srv.id
      });
    });

    container.innerHTML = items.map(item => {
      const checked = this.netSeriesVisibility[item.key] !== false ? 'checked' : '';
      return `<label style="display:flex; align-items:center; gap:6px; font-size:0.82rem; cursor:pointer; color:#cbd5e1;">
        <input type="checkbox" ${checked} onchange="Admin.toggleNetSeries('${this._esc(item.key)}', this.checked)">
        <span style="display:inline-block; width:10px; height:10px; background-color:${item.color}; border-radius:2px;"></span>
        <span>${this._esc(item.label)}</span>
      </label>`;
    }).join('');
  },

  toggleNetSeries(key, visible) {
    this.netSeriesVisibility[key] = Boolean(visible);
    this.redrawNetworkChart();
  },

  renderNetworkTable() {
    const tbody = document.getElementById('hub-net-servers-tbody');
    if (!tbody) return;
    if (!this.netServers.length) {
      tbody.innerHTML = `<tr><td colspan="7" style="text-align:center; color:var(--text-muted);">${this._esc(this._t('hub_no_servers', 'No hay servidores para mostrar.'))}</td></tr>`;
      return;
    }

    tbody.innerHTML = this.netServers.map((srv, idx) => {
      const color = this.netServerColors[idx % this.netServerColors.length];
      const rawStatus = (srv.status || 'OFFLINE').toUpperCase();
      const isRunning = rawStatus === 'RUNNING' || rawStatus === 'ONLINE' || rawStatus === 'STARTING';
      const statusBadge = `<span class="role-badge ${isRunning ? 'role-online' : ''}">${this._esc(rawStatus)}</span>`;
      const ownerSub = srv.owner_username
        ? `<div style="font-size:0.74rem; color:var(--text-muted); margin-top:2px;">@${this._esc(srv.owner_username)} · :${this._esc(srv.mc_port)}</div>`
        : `<div style="font-size:0.74rem; color:var(--text-muted); margin-top:2px;">:${this._esc(srv.mc_port)}</div>`;

      const cpuTxt = `${Number(srv.cpu_pct || 0).toFixed(1)}%`;
      const maxRamGb = (Number(srv.max_ram_mb || 2048) / 1024).toFixed(1);
      const usedRamTxt = `${Math.round(Number(srv.ram_mb || 0))} MB / ${maxRamGb} GB`;

      let pingHtml = `<span style="color:var(--text-muted);">${this._esc(this._t('hub_net_no_ip', 'Sin IP pública'))}</span>`;
      if (srv.display_address) {
        if (srv.reachable === true) {
          pingHtml = `<span class="role-badge role-online">${srv.latency_ms != null ? srv.latency_ms + ' ms' : 'Online'}</span>`;
        } else if (srv.reachable === false) {
          pingHtml = `<span class="role-badge role-suspended">${this._esc(this._t('hub_net_down', 'Sin respuesta'))}</span>`;
        } else {
          pingHtml = `<span class="role-badge">--</span>`;
        }
        pingHtml += ` <button type="button" class="btn btn-outline btn-xs" onclick="Admin.pingServer('${this._esc(srv.id)}')">${this._esc(this._t('hub_net_ping_btn', 'Ping'))}</button>`;
      }

      return `<tr>
        <td><span style="display:inline-block; width:8px; height:8px; border-radius:2px; background:${color}; margin-right:6px;"></span><strong>${this._esc(srv.name)}</strong>${ownerSub}</td>
        <td>${statusBadge}</td>
        <td style="font-family:var(--font-mono);">${cpuTxt}</td>
        <td style="font-family:var(--font-mono); font-size:0.8rem;">${usedRamTxt}</td>
        <td style="font-family:var(--font-mono);">${srv.players || 0} jug · ${srv.connections || 0} conn</td>
        <td style="font-family:var(--font-mono); font-size:0.8rem;"><span style="color:#22d3ee;">↓ ${this._formatNetRate(srv.rx_kbps)}</span> · <span style="color:#a78bfa;">↑ ${this._formatNetRate(srv.tx_kbps)}</span></td>
        <td>${pingHtml}</td>
      </tr>`;
    }).join('');
  },

  setMonitorResourceMode(mode) {
    this.resMode = mode || 'cpu';
    ['cpu', 'ram', 'players'].forEach(m => {
      const btn = document.getElementById(`hub-res-mode-${m}`);
      if (btn) btn.classList.toggle('active', m === this.resMode);
    });
    this.renderResourceLegend();
    this.redrawResourceChart();
  },

  renderResourceLegend() {
    const container = document.getElementById('hub-res-legend');
    if (!container) return;
    const mode = this.resMode || 'cpu';
    const items = [];
    if (mode === 'cpu') {
      items.push({ key: 'host_res', color: '#f59e0b', label: this._t('hub_mon_host_cpu', 'CPU Host (%)') });
    } else if (mode === 'ram') {
      items.push({ key: 'host_res', color: '#3fb950', label: this._t('hub_mon_host_ram', 'RAM Host (%)') });
    } else {
      items.push({ key: 'host_res', color: '#d29922', label: this._t('hub_mon_total_players', 'Total Jugadores') });
    }
    this.netServers.forEach((srv, idx) => {
      const key = `res_srv_${srv.id}`;
      if (this.resSeriesVisibility[key] === undefined) {
        this.resSeriesVisibility[key] = true;
      }
      items.push({
        key,
        color: this.netServerColors[idx % this.netServerColors.length],
        label: srv.name || srv.id
      });
    });

    container.innerHTML = items.map(item => {
      const checked = this.resSeriesVisibility[item.key] !== false ? 'checked' : '';
      return `<label style="display:flex; align-items:center; gap:6px; font-size:0.82rem; cursor:pointer; color:#cbd5e1;">
        <input type="checkbox" ${checked} onchange="Admin.toggleResourceSeries('${this._esc(item.key)}', this.checked)">
        <span style="display:inline-block; width:10px; height:10px; background-color:${item.color}; border-radius:2px;"></span>
        <span>${this._esc(item.label)}</span>
      </label>`;
    }).join('');
  },

  toggleResourceSeries(key, visible) {
    this.resSeriesVisibility[key] = Boolean(visible);
    this.redrawResourceChart();
  },

  redrawResourceChart() {
    if (!this.resCanvas || !this.resCtx) return;
    const parent = this.resCanvas.parentElement;
    if (!parent) return;

    const dpr = window.devicePixelRatio || 1;
    const w = parent.clientWidth;
    const h = parent.clientHeight;
    if (w === 0 || h === 0) return;

    this.resCanvas.width = w * dpr;
    this.resCanvas.height = h * dpr;
    this.resCtx.resetTransform ? this.resCtx.resetTransform() : this.resCtx.setTransform(1, 0, 0, 1, 0, 0);
    this.resCtx.scale(dpr, dpr);

    const ctx = this.resCtx;
    ctx.clearRect(0, 0, w, h);

    const padding = { top: 20, right: 24, bottom: 30, left: 54 };
    const chartW = w - padding.left - padding.right;
    const chartH = h - padding.top - padding.bottom;
    if (chartW <= 0 || chartH <= 0) return;

    const mode = this.resMode || 'cpu';
    let maxScale = 100;
    if (mode === 'players') {
      let maxPl = 5;
      for (const s of this.netHistory) {
        maxPl = Math.max(maxPl, Number(s.total_players || 0));
      }
      maxScale = Math.max(5, Math.ceil(maxPl * 1.25));
    }

    ctx.lineWidth = 1;
    ctx.strokeStyle = 'rgba(48, 54, 61, 0.45)';
    ctx.fillStyle = '#8b949e';
    ctx.font = '10px Inter, -apple-system, sans-serif';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';

    const ySteps = 4;
    for (let i = 0; i <= ySteps; i++) {
      const val = (maxScale / ySteps) * i;
      const y = padding.top + chartH - (chartH * (i / ySteps));
      ctx.beginPath();
      ctx.moveTo(padding.left, y);
      ctx.lineTo(w - padding.right, y);
      ctx.stroke();
      const label = mode === 'players' ? String(Math.round(val)) : `${Math.round(val)}%`;
      ctx.fillText(label, padding.left - 8, y);
    }

    if (this.netHistory.length < 2) return;

    const dataLen = this.netHistory.length;
    const stepX = chartW / (dataLen - 1);

    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    const xTicks = Math.min(5, dataLen);
    for (let i = 0; i < xTicks; i++) {
      const idx = Math.floor((dataLen - 1) * (i / Math.max(1, xTicks - 1)));
      const x = padding.left + idx * stepX;
      ctx.fillText(this.netHistory[idx].time_str || '', x, h - padding.bottom + 8);
    }

    const drawSeries = (points, color, dashed = false) => {
      ctx.save();
      ctx.beginPath();
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.lineJoin = 'round';
      if (dashed) ctx.setLineDash([5, 4]);
      points.forEach((val, i) => {
        const x = padding.left + i * stepX;
        const norm = Math.min(1, Math.max(0, Number(val || 0) / maxScale));
        const y = padding.top + chartH - (norm * chartH);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
      ctx.restore();
    };

    if (this.resSeriesVisibility.host_res !== false) {
      const hostColor = mode === 'cpu' ? '#f59e0b' : (mode === 'ram' ? '#3fb950' : '#d29922');
      const hostPts = this.netHistory.map(s => {
        if (mode === 'cpu') return Number(s.host_cpu_pct || 0);
        if (mode === 'ram') return Number(s.host_ram_pct || 0);
        return Number(s.total_players || 0);
      });
      drawSeries(hostPts, hostColor, true);
    }

    this.netServers.forEach((srv, idx) => {
      if (this.resSeriesVisibility[`res_srv_${srv.id}`] === false) return;
      const color = this.netServerColors[idx % this.netServerColors.length];
      const pts = this.netHistory.map(s => {
        const sv = s.servers && s.servers[srv.id] ? s.servers[srv.id] : null;
        if (!sv) return 0;
        if (mode === 'cpu') return Number(sv.cpu_pct || 0);
        if (mode === 'ram') return Number(sv.ram_pct || 0);
        return Number(sv.players || 0);
      });
      drawSeries(pts, color, false);
    });

    if (this.resHoverPoint && this.resHoverPoint.idx >= 0 && this.resHoverPoint.idx < dataLen) {
      const hx = padding.left + this.resHoverPoint.idx * stepX;
      ctx.save();
      ctx.beginPath();
      ctx.strokeStyle = 'rgba(245, 158, 11, 0.55)';
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      ctx.moveTo(hx, padding.top);
      ctx.lineTo(hx, padding.top + chartH);
      ctx.stroke();
      ctx.restore();
    }
  },

  handleResMouseMove(e) {
    if (!this.resCanvas || this.netHistory.length < 2) return;
    const rect = this.resCanvas.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    const padding = { left: 54, right: 24 };
    const chartW = rect.width - padding.left - padding.right;
    if (x < padding.left || x > rect.width - padding.right) {
      this.handleResMouseLeave();
      return;
    }

    const ratio = (x - padding.left) / Math.max(1, chartW);
    const idx = Math.min(this.netHistory.length - 1, Math.max(0, Math.round(ratio * (this.netHistory.length - 1))));
    this.resHoverPoint = { idx };
    this.redrawResourceChart();

    const sample = this.netHistory[idx];
    const tooltip = document.getElementById('hub-res-tooltip');
    const tTime = document.getElementById('hub-res-tooltip-time');
    const tBody = document.getElementById('hub-res-tooltip-body');
    if (!tooltip || !tTime || !tBody) return;

    tTime.textContent = sample.time_str || '--:--:--';
    const mode = this.resMode || 'cpu';
    const rows = [];
    if (mode === 'cpu') {
      rows.push(`<div style="display:flex; justify-content:space-between; gap:14px;"><span style="color:#f59e0b;">CPU Host</span><span style="font-family:var(--font-mono);">${Number(sample.host_cpu_pct || 0).toFixed(1)}%</span></div>`);
    } else if (mode === 'ram') {
      rows.push(`<div style="display:flex; justify-content:space-between; gap:14px;"><span style="color:#3fb950;">RAM Host</span><span style="font-family:var(--font-mono);">${Number(sample.host_ram_pct || 0).toFixed(1)}%</span></div>`);
    } else {
      rows.push(`<div style="display:flex; justify-content:space-between; gap:14px;"><span style="color:#d29922;">Total Jugadores</span><span style="font-family:var(--font-mono);">${sample.total_players || 0}</span></div>`);
    }

    if (sample.servers) {
      this.netServers.forEach((srv, sIdx) => {
        const sv = sample.servers[srv.id];
        if (!sv) return;
        const color = this.netServerColors[sIdx % this.netServerColors.length];
        const val = mode === 'cpu'
          ? `${Number(sv.cpu_pct || 0).toFixed(1)}%`
          : (mode === 'ram' ? `${Number(sv.ram_pct || 0).toFixed(1)}% (${Math.round(sv.ram_mb || 0)} MB)` : `${sv.players || 0} jug`);
        rows.push(`<div style="display:flex; justify-content:space-between; gap:14px; border-top:1px solid rgba(48,54,61,0.5); padding-top:2px;">
          <span style="color:${color}; font-weight:600;">${this._esc(srv.name || srv.id)}</span>
          <span style="font-family:var(--font-mono);">${val}</span>
        </div>`);
      });
    }

    tBody.innerHTML = rows.join('');
    tooltip.style.display = 'block';
    const tooltipW = 240;
    let posX = x + 15;
    if (posX + tooltipW > rect.width) posX = x - tooltipW - 15;
    tooltip.style.left = `${posX}px`;
    tooltip.style.top = `${Math.max(10, y - 40)}px`;
  },

  handleResMouseLeave() {
    this.resHoverPoint = null;
    const tooltip = document.getElementById('hub-res-tooltip');
    if (tooltip) tooltip.style.display = 'none';
    this.redrawResourceChart();
  },

  redrawNetworkChart() {
    if (!this.netCanvas || !this.netCtx) return;
    const parent = this.netCanvas.parentElement;
    if (!parent) return;

    const dpr = window.devicePixelRatio || 1;
    const w = parent.clientWidth;
    const h = parent.clientHeight;
    if (w === 0 || h === 0) return;

    this.netCanvas.width = w * dpr;
    this.netCanvas.height = h * dpr;
    this.netCtx.resetTransform ? this.netCtx.resetTransform() : this.netCtx.setTransform(1, 0, 0, 1, 0, 0);
    this.netCtx.scale(dpr, dpr);

    const ctx = this.netCtx;
    ctx.clearRect(0, 0, w, h);

    const padding = { top: 20, right: 24, bottom: 30, left: 68 };
    const chartW = w - padding.left - padding.right;
    const chartH = h - padding.top - padding.bottom;
    if (chartW <= 0 || chartH <= 0) return;

    let rawMax = 0;
    for (const s of this.netHistory) {
      if (this.netSeriesVisibility.host_rx !== false) rawMax = Math.max(rawMax, Number(s.rx_kbps || 0));
      if (this.netSeriesVisibility.host_tx !== false) rawMax = Math.max(rawMax, Number(s.tx_kbps || 0));
      if (s.servers) {
        this.netServers.forEach(srv => {
          if (this.netSeriesVisibility[`srv_${srv.id}`] !== false && s.servers[srv.id]) {
            const sv = s.servers[srv.id];
            rawMax = Math.max(rawMax, Number(sv.rx_kbps || 0) + Number(sv.tx_kbps || 0));
          }
        });
      }
    }
    const maxScale = Math.max(64, Math.ceil(rawMax * 1.15));

    ctx.lineWidth = 1;
    ctx.strokeStyle = 'rgba(48, 54, 61, 0.45)';
    ctx.fillStyle = '#8b949e';
    ctx.font = '10px Inter, -apple-system, sans-serif';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';

    const ySteps = 4;
    for (let i = 0; i <= ySteps; i++) {
      const val = (maxScale / ySteps) * i;
      const y = padding.top + chartH - (chartH * (i / ySteps));
      ctx.beginPath();
      ctx.moveTo(padding.left, y);
      ctx.lineTo(w - padding.right, y);
      ctx.stroke();
      ctx.fillText(this._formatNetRate(val), padding.left - 8, y);
    }

    if (this.netHistory.length < 2) return;

    const dataLen = this.netHistory.length;
    const stepX = chartW / (dataLen - 1);

    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    const xTicks = Math.min(5, dataLen);
    for (let i = 0; i < xTicks; i++) {
      const idx = Math.floor((dataLen - 1) * (i / (xTicks - 1)));
      const sample = this.netHistory[idx];
      if (!sample) continue;
      const x = padding.left + (idx * stepX);
      ctx.fillText(sample.time_str || '', x, padding.top + chartH + 8);
    }

    if (this.netSeriesVisibility.host_rx !== false) {
      this.drawNetSeries(ctx, this.netHistory, s => Number(s.rx_kbps || 0), maxScale, '#22d3ee', 'rgba(34, 211, 238, 0.12)', padding, chartH, stepX);
    }
    if (this.netSeriesVisibility.host_tx !== false) {
      this.drawNetSeries(ctx, this.netHistory, s => Number(s.tx_kbps || 0), maxScale, '#a78bfa', 'rgba(167, 139, 250, 0.12)', padding, chartH, stepX);
    }

    this.netServers.forEach((srv, idx) => {
      if (this.netSeriesVisibility[`srv_${srv.id}`] === false) return;
      const color = this.netServerColors[idx % this.netServerColors.length];
      this.drawNetSeries(
        ctx,
        this.netHistory,
        s => {
          const sv = s.servers && s.servers[srv.id];
          return sv ? (Number(sv.rx_kbps || 0) + Number(sv.tx_kbps || 0)) : 0;
        },
        maxScale,
        color,
        null,
        padding,
        chartH,
        stepX
      );
    });

    if (this.netHoverPoint && this.netHoverPoint.index >= 0 && this.netHoverPoint.index < dataLen) {
      const hx = padding.left + (this.netHoverPoint.index * stepX);
      ctx.beginPath();
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = '#22d3ee';
      ctx.lineWidth = 1.5;
      ctx.moveTo(hx, padding.top);
      ctx.lineTo(hx, padding.top + chartH);
      ctx.stroke();
      ctx.setLineDash([]);
    }
  },

  drawNetSeries(ctx, data, valExtractor, maxVal, strokeColor, fillColor, padding, chartH, stepX) {
    if (!data.length) return;
    ctx.beginPath();
    const points = [];
    for (let i = 0; i < data.length; i++) {
      const raw = valExtractor(data[i]);
      const norm = Math.max(0, Math.min(100, (raw / maxVal) * 100));
      const x = padding.left + (i * stepX);
      const y = padding.top + chartH - (chartH * (norm / 100));
      points.push({ x, y });
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = strokeColor;
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    ctx.stroke();

    if (fillColor && points.length > 1) {
      ctx.beginPath();
      ctx.moveTo(points[0].x, padding.top + chartH);
      for (const pt of points) ctx.lineTo(pt.x, pt.y);
      ctx.lineTo(points[points.length - 1].x, padding.top + chartH);
      ctx.closePath();
      ctx.fillStyle = fillColor;
      ctx.fill();
    }
  },

  handleNetMouseMove(e) {
    if (this.netHistory.length < 2 || !this.netCanvas) return;
    const rect = this.netCanvas.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;

    const padding = { top: 20, right: 24, bottom: 30, left: 68 };
    const chartW = rect.width - padding.left - padding.right;
    if (x < padding.left || x > rect.width - padding.right || chartW <= 0) {
      this.handleNetMouseLeave();
      return;
    }

    const relX = x - padding.left;
    const idx = Math.round((relX / chartW) * (this.netHistory.length - 1));
    const safeIdx = Math.max(0, Math.min(this.netHistory.length - 1, idx));
    this.netHoverPoint = { index: safeIdx, x, y };
    this.redrawNetworkChart();
    this.showNetTooltip(this.netHistory[safeIdx], x, y, rect);
  },

  showNetTooltip(sample, x, y, rect) {
    const tooltip = document.getElementById('hub-net-tooltip');
    const tTime = document.getElementById('hub-net-tooltip-time');
    const tBody = document.getElementById('hub-net-tooltip-body');
    if (!tooltip || !tTime || !tBody || !sample) return;

    tTime.textContent = sample.time_str || '--:--:--';
    const rows = [
      `<div style="display:flex; justify-content:space-between; gap:14px;">
         <span style="color:#22d3ee; font-weight:600;">${this._esc(this._t('hub_net_legend_rx', 'Host Bajada (↓ RX)'))}</span>
         <span style="font-family:var(--font-mono);">${this._formatNetRate(sample.rx_kbps)}</span>
       </div>`,
      `<div style="display:flex; justify-content:space-between; gap:14px;">
         <span style="color:#a78bfa; font-weight:600;">${this._esc(this._t('hub_net_legend_tx', 'Host Subida (↑ TX)'))}</span>
         <span style="font-family:var(--font-mono);">${this._formatNetRate(sample.tx_kbps)}</span>
       </div>`
    ];

    if (sample.servers) {
      this.netServers.forEach((srv, idx) => {
        const sv = sample.servers[srv.id];
        if (!sv) return;
        const color = this.netServerColors[idx % this.netServerColors.length];
        rows.push(`<div style="display:flex; justify-content:space-between; gap:14px; border-top:1px solid rgba(48,54,61,0.5); padding-top:2px;">
          <span style="color:${color}; font-weight:600;">${this._esc(srv.name || srv.id)}</span>
          <span style="font-family:var(--font-mono);">↓ ${this._formatNetRate(sv.rx_kbps)} · ↑ ${this._formatNetRate(sv.tx_kbps)}</span>
        </div>`);
      });
    }

    tBody.innerHTML = rows.join('');
    tooltip.style.display = 'block';
    const tooltipW = 240;
    let posX = x + 15;
    if (posX + tooltipW > rect.width) {
      posX = x - tooltipW - 15;
    }
    tooltip.style.left = `${posX}px`;
    tooltip.style.top = `${Math.max(10, y - 40)}px`;
  },

  handleNetMouseLeave() {
    this.netHoverPoint = null;
    const tooltip = document.getElementById('hub-net-tooltip');
    if (tooltip) tooltip.style.display = 'none';
    this.redrawNetworkChart();
  },

  // --- Plans, Global SMTP & Admin Telegram ---
  plans: [],
  smtpConfig: null,
  telegramConfig: null,

  async loadPlansAndSmtp() {
    try {
      const plansRes = await fetch('/api/admin/plans');
      const plansData = await window.readApiJson(plansRes);
      this.plans = Array.isArray(plansData.plans) ? plansData.plans : [];
      this.renderPlans();
    } catch (e) {
      this._toast(e.message || 'Error cargando planes', 'danger');
    }
  },

  async loadNotificationsTab() {
    try {
      const [smtpRes, tgRes, bAutoRes] = await Promise.all([
        fetch('/api/admin/smtp'),
        fetch('/api/admin/telegram'),
        fetch('/api/admin/billing/automation')
      ]);
      const smtpData = await window.readApiJson(smtpRes);
      this.smtpConfig = smtpData.smtp || {};
      this.populateSmtpForm(this.smtpConfig);

      const tgData = await window.readApiJson(tgRes);
      this.telegramConfig = tgData.telegram || {};
      this.populateTelegramForm(this.telegramConfig);

      const bAutoData = await window.readApiJson(bAutoRes);
      this.populateBillingAutomationForm(bAutoData.automation || {});
    } catch (e) {
      this._toast(e.message || 'Error cargando notificaciones', 'danger');
    }
  },

  _formatBillingType(bType) {
    const map = {
      recurring: this._t('admin_btype_recurring', 'Recurrente'),
      one_time: this._t('admin_btype_one_time', 'Pago único'),
      free: this._t('admin_btype_free', 'Gratuito / Cortesía')
    };
    return map[bType || 'recurring'] || bType;
  },

  renderPlans() {
    const tbody = document.getElementById('admin-plans-tbody');
    if (!tbody) return;
    if (!this.plans.length) {
      tbody.innerHTML = `<tr><td colspan="5" style="text-align:center; color:var(--text-muted);">${this._esc(this._t('admin_plans_empty', 'No hay planes creados todavía.'))}</td></tr>`;
      return;
    }
    tbody.innerHTML = this.plans.map(p => {
      const ramGb = Math.round((p.max_ram_mb || 2048) / 1024 * 10) / 10;
      const resTxt = `${ramGb} GB RAM · ${p.max_cpu_cores} vCPU · ${p.max_disk_gb} GB · ${p.max_backups} Backups`;
      const bTypeTxt = this._formatBillingType(p.billing_type);
      const bCycleTxt = this._formatBillingCycle(p.billing_cycle);
      const priceTxt = p.billing_type === 'free' || Number(p.price || 0) <= 0
        ? bTypeTxt
        : `${Number(p.price).toFixed(2)} ${p.currency || 'USD'} (${p.billing_type === 'one_time' ? bTypeTxt : bCycleTxt})`;
      const activeBadge = p.is_active
        ? `<span class="role-badge role-online">${this._esc(this._t('admin_status_active', 'Activo'))}</span>`
        : `<span class="role-badge">${this._esc(this._t('admin_status_inactive', 'Inactivo'))}</span>`;
      const descLine = p.description
        ? `<div style="font-size:0.76rem; color:var(--text-muted); margin-top:2px;">${this._esc(p.description)}</div>`
        : '';

      return `<tr>
        <td><strong>${this._esc(p.name)}</strong>${descLine}</td>
        <td style="font-size:0.82rem; font-family:var(--font-mono);">${this._esc(resTxt)}</td>
        <td style="font-size:0.82rem;">${this._esc(priceTxt)}</td>
        <td>${activeBadge}</td>
        <td>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            <button type="button" class="btn btn-outline btn-xs" onclick="Admin.openPlanForm('${this._esc(p.id)}')">${this._esc(this._t('admin_btn_edit', 'Editar'))}</button>
            <button type="button" class="btn btn-danger btn-xs" onclick="Admin.deletePlan('${this._esc(p.id)}')">${this._esc(this._t('admin_btn_delete', 'Eliminar'))}</button>
          </div>
        </td>
      </tr>`;
    }).join('');
  },

  openPlanForm(planId = null) {
    const card = document.getElementById('admin-plan-form-card');
    if (!card) return;
    this._clearFormErrors('admin-plan-form-card', 'admin-plan-form-error');
    const titleEl = document.getElementById('admin-plan-form-title');
    const idEl = document.getElementById('admin-plan-edit-id');
    const nameEl = document.getElementById('admin-plan-name');
    const descEl = document.getElementById('admin-plan-desc');
    const ramEl = document.getElementById('admin-plan-ram');
    const cpuEl = document.getElementById('admin-plan-cpu');
    const diskEl = document.getElementById('admin-plan-disk');
    const bkpEl = document.getElementById('admin-plan-backups');
    const bTypeEl = document.getElementById('admin-plan-billing-type');
    const bCycleEl = document.getElementById('admin-plan-billing-cycle');
    const priceEl = document.getElementById('admin-plan-price');
    const curEl = document.getElementById('admin-plan-currency');
    const activeEl = document.getElementById('admin-plan-active');

    if (planId) {
      const p = this.plans.find(x => x.id === planId);
      if (!p) return;
      idEl.value = p.id;
      nameEl.value = p.name || '';
      descEl.value = p.description || '';
      ramEl.value = String(p.max_ram_mb || 2048);
      cpuEl.value = String(p.max_cpu_cores || 2);
      diskEl.value = String(p.max_disk_gb != null ? p.max_disk_gb : 10);
      bkpEl.value = String(p.max_backups || 5);
      bTypeEl.value = p.billing_type || 'recurring';
      bCycleEl.value = p.billing_cycle || 'monthly';
      priceEl.value = String(p.price != null ? p.price : 0);
      curEl.value = p.currency || 'USD';
      activeEl.checked = Boolean(p.is_active);
      if (titleEl) titleEl.textContent = this._t('admin_plan_form_edit', 'Editar Plan');
    } else {
      idEl.value = '';
      nameEl.value = '';
      descEl.value = '';
      ramEl.value = '4096';
      cpuEl.value = '2';
      diskEl.value = '15';
      bkpEl.value = '5';
      bTypeEl.value = 'recurring';
      bCycleEl.value = 'monthly';
      priceEl.value = '5.00';
      curEl.value = 'USD';
      activeEl.checked = true;
      if (titleEl) titleEl.textContent = this._t('admin_plan_form_new', 'Nuevo Plan');
    }
    card.style.display = 'block';
    card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  },

  closePlanForm() {
    const card = document.getElementById('admin-plan-form-card');
    if (card) card.style.display = 'none';
  },

  async savePlan() {
    this._clearFormErrors('admin-plan-form-card', 'admin-plan-form-error');
    const editId = document.getElementById('admin-plan-edit-id')?.value || '';
    const name = (document.getElementById('admin-plan-name')?.value || '').trim();
    const description = (document.getElementById('admin-plan-desc')?.value || '').trim();
    const max_ram_mb = Number(document.getElementById('admin-plan-ram')?.value || 2048);
    const max_cpu_cores = Number(document.getElementById('admin-plan-cpu')?.value || 2);
    const max_disk_gb = Number(document.getElementById('admin-plan-disk')?.value || 10);
    const max_backups = Number(document.getElementById('admin-plan-backups')?.value || 5);
    const billing_type = document.getElementById('admin-plan-billing-type')?.value || 'recurring';
    const billing_cycle = document.getElementById('admin-plan-billing-cycle')?.value || 'monthly';
    const price = Number(document.getElementById('admin-plan-price')?.value || 0);
    const currency = document.getElementById('admin-plan-currency')?.value || 'USD';
    const is_active = Boolean(document.getElementById('admin-plan-active')?.checked);

    if (!name) {
      const msg = this._t('admin_plan_err_name', 'Ingresa un nombre para el plan.');
      this._showFormError('admin-plan-form-error', msg, ['admin-plan-name']);
      return;
    }

    const btn = document.getElementById('admin-plan-save-btn');
    if (btn) btn.disabled = true;
    try {
      const payload = {
        name, description, max_ram_mb, max_cpu_cores, max_disk_gb, max_backups,
        billing_type, billing_cycle, price, currency, is_active
      };
      const res = await fetch(editId ? `/api/admin/plans/${encodeURIComponent(editId)}` : '/api/admin/plans', {
        method: editId ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      await window.readApiJson(res);
      this._toast(this._t('admin_saved_ok', 'Guardado correctamente'), 'success');
      this.closePlanForm();
      await this.loadPlansAndSmtp();
    } catch (e) {
      const msg = e.message || 'Error';
      this._showFormError('admin-plan-form-error', msg);
      this._toast(msg, 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  async deletePlan(planId) {
    const confirmMsg = this._t('admin_plan_confirm_delete', '¿Eliminar este plan?');
    const ok = typeof App !== 'undefined' && App.confirm
      ? await App.confirm({ title: this._t('admin_btn_delete', 'Eliminar'), message: confirmMsg, confirmText: this._t('admin_btn_delete', 'Eliminar'), danger: true })
      : window.confirm(confirmMsg);
    if (!ok) return;
    try {
      const res = await fetch(`/api/admin/plans/${encodeURIComponent(planId)}`, { method: 'DELETE' });
      await window.readApiJson(res);
      this._toast(this._t('admin_deleted_ok', 'Eliminado correctamente'), 'success');
      await this.loadPlansAndSmtp();
    } catch (e) {
      this._toast(e.message || 'Error', 'danger');
    }
  },

  populateSmtpForm(cfg) {
    const enabledEl = document.getElementById('admin-smtp-enabled');
    const tlsEl = document.getElementById('admin-smtp-use-tls');
    const hostEl = document.getElementById('admin-smtp-host');
    const portEl = document.getElementById('admin-smtp-port');
    const userEl = document.getElementById('admin-smtp-username');
    const passEl = document.getElementById('admin-smtp-password');
    const fromNameEl = document.getElementById('admin-smtp-from-name');
    const fromAddrEl = document.getElementById('admin-smtp-from-addr');
    const panelUrlEl = document.getElementById('admin-smtp-panel-url');
    const badgeEl = document.getElementById('admin-smtp-status-badge');

    if (enabledEl) enabledEl.checked = Boolean(cfg.enabled);
    if (tlsEl) tlsEl.checked = cfg.use_tls !== false;
    if (hostEl) hostEl.value = cfg.host || '';
    if (portEl) portEl.value = String(cfg.port || 587);
    if (userEl) userEl.value = cfg.username || '';
    if (passEl) passEl.value = cfg.password || '';
    if (fromNameEl) fromNameEl.value = cfg.from_name || 'Dockraft';
    if (fromAddrEl) fromAddrEl.value = cfg.from_addr || '';
    if (panelUrlEl) panelUrlEl.value = cfg.panel_url || '';
    if (badgeEl) {
      if (cfg.enabled && cfg.host) {
        badgeEl.textContent = this._t('admin_smtp_badge_on', 'Activo');
        badgeEl.className = 'badge badge-success';
      } else {
        badgeEl.textContent = this._t('admin_smtp_badge_off', 'Deshabilitado');
        badgeEl.className = 'badge badge-muted';
      }
    }
  },

  _collectSmtpPayload() {
    return {
      enabled: Boolean(document.getElementById('admin-smtp-enabled')?.checked),
      use_tls: Boolean(document.getElementById('admin-smtp-use-tls')?.checked),
      host: (document.getElementById('admin-smtp-host')?.value || '').trim(),
      port: Number(document.getElementById('admin-smtp-port')?.value || 587),
      username: (document.getElementById('admin-smtp-username')?.value || '').trim(),
      password: document.getElementById('admin-smtp-password')?.value || '',
      from_name: (document.getElementById('admin-smtp-from-name')?.value || 'Dockraft').trim(),
      from_addr: (document.getElementById('admin-smtp-from-addr')?.value || '').trim(),
      panel_url: (document.getElementById('admin-smtp-panel-url')?.value || '').trim()
    };
  },

  async saveSmtpConfig() {
    this._clearFormErrors('admin-smtp-details', 'admin-smtp-error');
    const btn = document.getElementById('admin-smtp-save-btn');
    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/admin/smtp', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(this._collectSmtpPayload())
      });
      const data = await window.readApiJson(res);
      this.smtpConfig = data.smtp || {};
      this.populateSmtpForm(this.smtpConfig);
      this._toast(this._t('admin_saved_ok', 'Guardado correctamente'), 'success');
    } catch (e) {
      const msg = e.message || 'Error';
      this._showFormError('admin-smtp-error', msg);
      this._toast(msg, 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  async sendSmtpTest() {
    this._clearFormErrors('admin-smtp-details', 'admin-smtp-error');
    const toAddr = (document.getElementById('admin-smtp-test-to')?.value || '').trim();
    if (!toAddr) {
      this._showFormError('admin-smtp-error', this._t('admin_smtp_err_test_to', 'Ingresa un correo destino para enviar la prueba.'), ['admin-smtp-test-to']);
      return;
    }
    const btn = document.getElementById('admin-smtp-test-btn');
    if (btn) btn.disabled = true;
    try {
      const payload = { ...this._collectSmtpPayload(), to_addr: toAddr };
      const res = await fetch('/api/admin/smtp/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      await window.readApiJson(res);
      this._toast(this._t('admin_smtp_test_ok', 'Correo de prueba enviado correctamente'), 'success');
    } catch (e) {
      const msg = e.message || 'Error';
      this._showFormError('admin-smtp-error', msg);
      this._toast(msg, 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  // --- Create Server Wizard Tab ---
  _suggestFreePort() {
    const usedPorts = new Set(this.instances.map(i => Number(i.mc_port)));
    let nextPort = 25565;
    while (usedPorts.has(nextPort) && nextPort < 65535) nextPort++;
    return nextPort;
  },

  async loadCreateServerTab() {
    try {
      const reqs = [
        fetch('/api/admin/instances'),
        fetch('/api/admin/plans')
      ];
      if (this._isMultiUser()) {
        reqs.push(fetch('/api/admin/users'));
      }
      const resps = await Promise.all(reqs);
      const instData = await window.readApiJson(resps[0]);
      this.instances = Array.isArray(instData.instances) ? instData.instances : [];
      const plansData = await window.readApiJson(resps[1]);
      this.plans = Array.isArray(plansData.plans) ? plansData.plans : [];

      if (this._isMultiUser() && resps[2]) {
        const usersData = await window.readApiJson(resps[2]);
        this.users = Array.isArray(usersData.users) ? usersData.users : [];
      }

      const ownerSel = document.getElementById('create-srv-owner');
      if (ownerSel) {
        const clients = this.users
          .filter(u => u.role !== 'admin')
          .slice()
          .sort((a, b) => (a.full_name || a.username || '').localeCompare(b.full_name || b.username || ''));
        const admins = this.users.filter(u => u.role === 'admin');
        const fmtOpt = (u) => {
          const displayName = (u.full_name || '').trim() || u.username;
          const extraParts = [];
          if (u.full_name && u.username) extraParts.push(`@${u.username}`);
          if (u.email) extraParts.push(u.email);
          if (u.role === 'admin') extraParts.push('Admin');
          const suffix = extraParts.length ? ` — ${extraParts.join(' · ')}` : '';
          return `<option value="${u.id}">${this._esc(displayName)}${this._esc(suffix)}</option>`;
        };
        ownerSel.innerHTML = `<option value="__new__">${this._esc(this._t('create_srv_owner_new', '+ Nuevo cliente (generar usuario y clave automáticamente)'))}</option>`
          + clients.map(fmtOpt).join('')
          + admins.map(fmtOpt).join('');
        ownerSel.value = clients.length ? String(clients[0].id) : '__new__';
        this.onCreateOwnerChange(ownerSel.value);
      }

      const planSel = document.getElementById('create-srv-plan');
      if (planSel) {
        const activePlans = this.plans.filter(p => p.is_active);
        planSel.innerHTML = activePlans.map(p => {
          const ramGb = Math.round((p.max_ram_mb || 2048) / 1024 * 10) / 10;
          const priceLabel = p.billing_type === 'free' || Number(p.price || 0) <= 0
            ? this._t('admin_bstatus_free', 'Cortesía')
            : `${Number(p.price).toFixed(2)} ${p.currency || 'USD'}`;
          return `<option value="${this._esc(p.id)}">${this._esc(p.name)} (${ramGb}GB · ${priceLabel})</option>`;
        }).join('') + `<option value="">${this._esc(this._t('create_srv_plan_custom', 'Personalizado (manual)'))}</option>`;

        if (activePlans.length > 0 && !planSel.value) {
          planSel.value = activePlans[0].id;
        }
        this.applyPlanToCreateForm(planSel.value);
      }

      const portEl = document.getElementById('create-srv-port');
      if (portEl && (!portEl.value || portEl.value === '25565')) {
        portEl.value = String(this._suggestFreePort());
      }
      this.validateCreateServerPort();
      this.updateCreateNextBillingPreview();
    } catch (e) {
      this._toast(e.message || 'Error', 'danger');
    }
  },

  _computeLocalNextBillingDate(cycle) {
    const monthsMap = { monthly: 1, quarterly: 3, semiannual: 6, annual: 12, yearly: 12 };
    const m = monthsMap[cycle];
    if (!m) return '';
    const now = new Date();
    const origDay = now.getDate();
    const target = new Date(now.getFullYear(), now.getMonth() + m, 1);
    const maxDay = new Date(target.getFullYear(), target.getMonth() + 1, 0).getDate();
    target.setDate(Math.min(origDay, maxDay));
    const y = target.getFullYear();
    const mo = String(target.getMonth() + 1).padStart(2, '0');
    const da = String(target.getDate()).padStart(2, '0');
    return `${y}-${mo}-${da}`;
  },

  updateCreateNextBillingPreview() {
    const previewEl = document.getElementById('create-srv-next-preview');
    if (!previewEl) return;
    const bStatus = document.getElementById('create-srv-billing-status')?.value || 'active';
    const planId = document.getElementById('create-srv-plan')?.value || '';
    const selectedPlan = planId ? this.plans.find(x => x.id === planId) : null;
    const bType = selectedPlan ? (selectedPlan.billing_type || 'recurring') : (document.getElementById('create-srv-billing-type')?.value || 'recurring');
    const cycle = document.getElementById('create-srv-billing-cycle')?.value || 'monthly';
    if (bStatus === 'free' || bType !== 'recurring' || cycle === 'none') {
      previewEl.textContent = this._t('create_srv_next_none', 'Sin vencimiento recurrente');
      return;
    }
    const nextDate = this._computeLocalNextBillingDate(cycle);
    previewEl.textContent = nextDate
      ? this._tf('create_srv_next_auto', [nextDate], `Próximo cobro automático: ${nextDate}`)
      : '';
  },

  applyPlanToCreateForm(planId) {
    const summaryEl = document.getElementById('create-srv-plan-summary');
    const customBox = document.getElementById('create-srv-custom-fields');
    const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = String(v); };

    if (!planId) {
      if (summaryEl) summaryEl.style.display = 'none';
      if (customBox) customBox.style.display = 'grid';
      this.updateCreateNextBillingPreview();
      return;
    }
    const p = this.plans.find(x => x.id === planId);
    if (!p) return;

    if (customBox) customBox.style.display = 'none';
    setVal('create-srv-ram', p.max_ram_mb || 2048);
    setVal('create-srv-cpu', p.max_cpu_cores || 2);
    setVal('create-srv-disk', p.max_disk_gb != null ? p.max_disk_gb : 10);
    setVal('create-srv-backups', p.max_backups || 5);
    setVal('create-srv-billing-type', p.billing_type || 'recurring');
    setVal('create-srv-billing-cycle', p.billing_cycle || 'monthly');
    setVal('create-srv-billing-amount', p.price != null ? p.price : 0);
    setVal('create-srv-billing-status', p.billing_type === 'free' ? 'free' : 'active');

    if (summaryEl) {
      const ramGb = Math.round((p.max_ram_mb || 2048) / 1024 * 10) / 10;
      const priceTxt = p.billing_type === 'free' || Number(p.price || 0) <= 0
        ? this._t('admin_bstatus_free', 'Cortesía')
        : `${Number(p.price).toFixed(2)} ${p.currency || 'USD'}`;
      summaryEl.innerHTML = `
        <strong>${this._esc(p.name)}</strong>
        <span>${ramGb} GB RAM</span>
        <span>${this._esc(p.max_cpu_cores)} vCPU</span>
        <span>${this._esc(p.max_disk_gb)} GB Disco</span>
        <span>${this._esc(p.max_backups)} Backups</span>
        <span><strong>${this._esc(priceTxt)}</strong></span>
      `;
      summaryEl.style.display = 'flex';
    }
    this.updateCreateNextBillingPreview();
  },

  validateCreateServerPort() {
    const portEl = document.getElementById('create-srv-port');
    const hintEl = document.getElementById('create-srv-port-hint');
    if (!portEl || !hintEl) return true;
    const raw = (portEl.value || '').trim();
    const port = Number(raw);
    portEl.classList.remove('input-error');
    if (!raw || !Number.isInteger(port) || port < 1024 || port > 65535) {
      portEl.classList.add('input-error');
      hintEl.textContent = this._t('admin_err_port_range', 'El puerto debe ser un número entero entre 1024 y 65535.');
      hintEl.style.color = '#f85149';
      return false;
    }
    const conflict = this.instances.find(i => Number(i.mc_port) === port);
    if (conflict) {
      portEl.classList.add('input-error');
      hintEl.textContent = this._tf('admin_err_port_in_use', [String(port), conflict.name], `El puerto ${port} ya está ocupado por "${conflict.name}".`);
      hintEl.style.color = '#f85149';
      return false;
    }
    hintEl.textContent = this._t('admin_hint_port_free', 'Puerto disponible (Java: 25565+, Bedrock: 19132, 19134...)');
    hintEl.style.color = 'var(--text-muted)';
    return true;
  },

  _isSelectedCreateOwnerAdmin(val) {
    if (!val || val === '__new__') return false;
    const u = this.users.find(x => String(x.id) === String(val));
    return Boolean(u && u.role === 'admin');
  },

  onCreateOwnerChange(val) {
    const isNew = val === '__new__';
    const isAdminOwner = this._isSelectedCreateOwnerAdmin(val);
    const newFields = document.getElementById('create-srv-new-client-fields');
    const existingPwdWrap = document.getElementById('create-srv-existing-pwd-wrap');
    const tempPwdGrp = document.getElementById('create-srv-temp-pwd-group');
    const cycleGroup = document.getElementById('create-srv-billing-cycle-group');
    const statusGroup = document.getElementById('create-srv-billing-status-group');
    const emailSection = document.getElementById('create-srv-email-section');
    const resetCb = document.getElementById('create-srv-reset-pwd');

    if (newFields) newFields.style.display = isNew ? 'grid' : 'none';
    if (cycleGroup) cycleGroup.style.display = isAdminOwner ? 'none' : 'block';
    if (statusGroup) statusGroup.style.display = isAdminOwner ? 'none' : 'block';
    if (emailSection) emailSection.style.display = isAdminOwner ? 'none' : 'flex';

    if (isAdminOwner) {
      if (resetCb) resetCb.checked = false;
      if (existingPwdWrap) existingPwdWrap.style.display = 'none';
      if (tempPwdGrp) tempPwdGrp.style.display = 'none';
    } else if (isNew) {
      if (existingPwdWrap) existingPwdWrap.style.display = 'none';
      if (tempPwdGrp) tempPwdGrp.style.display = 'block';
      this.updateNewClientUsernamePreview();
    } else {
      if (existingPwdWrap) existingPwdWrap.style.display = 'block';
      this.toggleCreateTempPwd();
    }
  },

  _previewUsernameFromFullName(fullName) {
    const ascii = String(fullName || '')
      .normalize('NFKD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase();
    const words = ascii.match(/[a-z0-9]+/g) || [];
    let base = words.length >= 2 ? `${words[0]}.${words[words.length - 1]}` : (words[0] || 'cliente');
    if (base.length < 3) base = `${base}_mc`;
    return base.slice(0, 26);
  },

  updateNewClientUsernamePreview() {
    const el = document.getElementById('create-srv-client-username-preview');
    const input = document.getElementById('create-srv-client-fullname');
    if (!el || !input) return;
    const raw = input.value.trim();
    if (!raw) {
      el.textContent = '';
      return;
    }
    const preview = this._previewUsernameFromFullName(raw);
    el.textContent = this._tf('create_srv_auto_user_preview', [preview], `Usuario automático: ${preview} (+ contraseña temporal)`);
  },

  toggleCreateTempPwd() {
    const ownerSel = document.getElementById('create-srv-owner');
    if (ownerSel && ownerSel.value === '__new__') return;
    const cb = document.getElementById('create-srv-reset-pwd');
    const grp = document.getElementById('create-srv-temp-pwd-group');
    if (grp) grp.style.display = cb && cb.checked ? 'block' : 'none';
  },

  resetCreateServerForm() {
    const ids = [
      'create-srv-name',
      'create-srv-address',
      'create-srv-temp-pwd',
      'create-srv-client-fullname',
      'create-srv-client-email',
      'create-srv-client-phone'
    ];
    ids.forEach(id => { const el = document.getElementById(id); if (el) el.value = ''; });
    const planEl = document.getElementById('create-srv-plan');
    if (planEl) {
      const firstActive = this.plans.find(p => p.is_active);
      planEl.value = firstActive ? firstActive.id : '';
      this.applyPlanToCreateForm(planEl.value);
    }
    const ownerSel = document.getElementById('create-srv-owner');
    if (ownerSel) {
      const firstClient = this.users.find(u => u.role !== 'admin');
      ownerSel.value = firstClient ? String(firstClient.id) : '__new__';
      this.onCreateOwnerChange(ownerSel.value);
    }
    const portEl = document.getElementById('create-srv-port');
    if (portEl) portEl.value = String(this._suggestFreePort());
    const resetCb = document.getElementById('create-srv-reset-pwd');
    if (resetCb) resetCb.checked = false;
    this.toggleCreateTempPwd();
    this._clearFormErrors('tab-hub-create-server', 'create-srv-error');
    this.validateCreateServerPort();
    this.updateCreateNextBillingPreview();
  },

  async submitCreateServer() {
    this._clearFormErrors('tab-hub-create-server', 'create-srv-error');
    const name = (document.getElementById('create-srv-name')?.value || '').trim();
    const mc_port = Number(document.getElementById('create-srv-port')?.value || 25565);
    const display_address = (document.getElementById('create-srv-address')?.value || '').trim();
    const ownerEl = document.getElementById('create-srv-owner');
    const ownerVal = ownerEl ? ownerEl.value : '';
    const isNewClient = ownerVal === '__new__';
    const owner_id = (!isNewClient && ownerVal) ? Number(ownerVal) : null;
    const new_client_full_name = isNewClient ? (document.getElementById('create-srv-client-fullname')?.value || '').trim() : '';
    const new_client_email = isNewClient ? (document.getElementById('create-srv-client-email')?.value || '').trim() : '';
    const new_client_phone = isNewClient ? (document.getElementById('create-srv-client-phone')?.value || '').trim() : '';

    const planEl = document.getElementById('create-srv-plan');
    const plan_id = planEl ? planEl.value : '';
    const selectedPlan = plan_id ? this.plans.find(p => p.id === plan_id) : null;

    const max_ram_mb = selectedPlan ? Number(selectedPlan.max_ram_mb || 2048) : Number(document.getElementById('create-srv-ram')?.value || 2048);
    const max_cpu_cores = selectedPlan ? Number(selectedPlan.max_cpu_cores || 2) : Number(document.getElementById('create-srv-cpu')?.value || 2);
    const max_disk_gb = selectedPlan ? Number(selectedPlan.max_disk_gb != null ? selectedPlan.max_disk_gb : 10) : Number(document.getElementById('create-srv-disk')?.value || 10);
    const max_backups = selectedPlan ? Number(selectedPlan.max_backups || 5) : Number(document.getElementById('create-srv-backups')?.value || 5);
    const ownerUser = owner_id ? this.users.find(u => Number(u.id) === owner_id) : null;
    const isAdminOwner = Boolean(!isNewClient && ownerUser && ownerUser.role === 'admin');

    let billing_status = document.getElementById('create-srv-billing-status')?.value || 'active';
    let billing_type = selectedPlan ? (selectedPlan.billing_type || 'recurring') : (document.getElementById('create-srv-billing-type')?.value || 'recurring');
    let billing_cycle = document.getElementById('create-srv-billing-cycle')?.value || 'monthly';
    let billing_amount = selectedPlan ? Number(selectedPlan.price || 0) : Number(document.getElementById('create-srv-billing-amount')?.value || 0);
    const billing_currency = selectedPlan ? (selectedPlan.currency || 'USD') : 'USD';
    if (isAdminOwner || billing_status === 'free') {
      billing_status = 'free';
      billing_type = 'free';
      billing_cycle = 'none';
      billing_amount = 0;
    }

    const send_welcome_email = isNewClient
      ? Boolean(new_client_email)
      : Boolean(this._isMultiUser() && !isAdminOwner && ownerUser && ownerUser.email);
    const reset_client_password = !isNewClient && !isAdminOwner && Boolean(document.getElementById('create-srv-reset-pwd')?.checked);
    const client_temp_password = isAdminOwner ? null : ((document.getElementById('create-srv-temp-pwd')?.value || '').trim() || null);

    if (!name) {
      this._showFormError('create-srv-error', this._t('admin_err_inst_name', 'Ingresa un nombre para el servidor.'), ['create-srv-name']);
      return;
    }
    if (isNewClient && !new_client_full_name) {
      this._showFormError('create-srv-error', this._t('create_srv_err_client_fullname', 'Ingresa el nombre y apellido del nuevo cliente.'), ['create-srv-client-fullname']);
      return;
    }
    if (isNewClient && new_client_email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(new_client_email)) {
      this._showFormError('create-srv-error', this._t('admin_err_email_invalid', 'El correo electrónico no tiene un formato válido.'), ['create-srv-client-email']);
      return;
    }
    if (!this.validateCreateServerPort()) {
      this._showFormError('create-srv-error', document.getElementById('create-srv-port-hint')?.textContent || 'Puerto inválido', ['create-srv-port']);
      return;
    }

    const btn = document.getElementById('create-srv-submit-btn');
    if (btn) btn.disabled = true;
    try {
      const payload = {
        name,
        id: null,
        owner_id,
        new_client_full_name,
        new_client_email,
        new_client_phone,
        mc_port,
        display_address,
        max_ram_mb,
        max_cpu_cores,
        max_disk_gb,
        max_backups,
        plan_id,
        plan_name: selectedPlan ? selectedPlan.name : '',
        billing_type,
        billing_cycle,
        billing_amount,
        billing_currency,
        next_billing_date: '',
        billing_status,
        send_welcome_email,
        reset_client_password,
        client_temp_password
      };
      const res = await fetch('/api/admin/instances', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await window.readApiJson(res);
      if (send_welcome_email) {
        if (data.email_sent) {
          this._toast(this._t('create_srv_ok_email', 'Servidor creado y correo de bienvenida enviado.'), 'success');
        } else {
          this._toast(this._tf('create_srv_ok_no_email', [data.email_error || 'SMTP'], `Servidor creado, pero no se envió el correo: ${data.email_error || 'SMTP'}`), 'warning');
        }
      } else {
        this._toast(this._t('admin_saved_ok', 'Guardado correctamente'), 'success');
      }
      const genUser = data.created_user ? data.created_user.username : (ownerUser ? ownerUser.username : '');
      const genPwd = data.temporary_password || '';
      this.resetCreateServerForm();
      await this.loadHub();
      if (typeof App !== 'undefined' && App.switchTab) {
        App.switchTab('hub-servers');
      }
      if (genPwd && genUser) {
        this.showCreatedCredentials(genUser, genPwd);
      }
    } catch (e) {
      const msg = e.message || 'Error creando servidor';
      this._showFormError('create-srv-error', msg);
      this._toast(msg, 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  showCreatedCredentials(username, tempPwd) {
    const banner = document.getElementById('hub-new-credentials-banner');
    const userEl = document.getElementById('hub-new-cred-user');
    const pwdEl = document.getElementById('hub-new-cred-pwd');
    if (userEl) userEl.textContent = username;
    if (pwdEl) pwdEl.textContent = tempPwd;
    if (banner) banner.style.display = 'block';
  },

  async copyCreatedCredentials() {
    const u = document.getElementById('hub-new-cred-user')?.textContent || '';
    const p = document.getElementById('hub-new-cred-pwd')?.textContent || '';
    if (!u || !p) return;
    const text = `Usuario: ${u}\nContraseña temporal: ${p}`;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement('textarea');
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      this._toast(this._t('hub_cred_copied', 'Credenciales copiadas al portapapeles'), 'success');
    } catch (_) {}
  },

  dismissCreatedCredentials() {
    const banner = document.getElementById('hub-new-credentials-banner');
    if (banner) banner.style.display = 'none';
  },

  // --- Billing & Expirations Tab ---
  billingItems: [],
  billingSummary: null,
  billingFilter: 'all',

  updateBillingBadge() {
    const badge = document.getElementById('nav-billing-badge');
    if (!badge) return;
    const s = this.billingSummary;
    const alerts = s ? (Number(s.overdue_count || 0) + Number(s.expiring_soon_count || 0)) : 0;
    if (alerts > 0) {
      badge.textContent = String(alerts);
      badge.style.display = 'inline-flex';
    } else {
      badge.style.display = 'none';
    }
  },

  async loadBilling() {
    try {
      const res = await fetch('/api/admin/billing');
      const data = await window.readApiJson(res);
      this.billingSummary = data.summary || {};
      this.billingItems = Array.isArray(data.items) ? data.items : [];
      this.updateBillingBadge();
      this.renderBilling();
    } catch (e) {
      this._toast(e.message || 'Error cargando facturación', 'danger');
    }
  },

  setBillingFilter(filter) {
    this.billingFilter = filter || 'all';
    document.querySelectorAll('.billing-filter-btn').forEach(btn => btn.classList.remove('active'));
    const map = {
      all: 'billing-filter-all',
      overdue: 'billing-filter-overdue',
      expiring_soon: 'billing-filter-expiring',
      ok: 'billing-filter-ok'
    };
    const activeEl = document.getElementById(map[this.billingFilter] || 'billing-filter-all');
    if (activeEl) activeEl.classList.add('active');
    this.renderBilling();
  },

  renderBilling() {
    const s = this.billingSummary || {};
    const overdueEl = document.getElementById('billing-kpi-overdue');
    const expEl = document.getElementById('billing-kpi-expiring');
    const actEl = document.getElementById('billing-kpi-active');
    const revEl = document.getElementById('billing-kpi-revenue');
    if (overdueEl) overdueEl.textContent = String(s.overdue_count || 0);
    if (expEl) expEl.textContent = String(s.expiring_soon_count || 0);
    if (actEl) actEl.textContent = String(s.active_paid_count || 0);
    if (revEl) {
      const revMap = s.monthly_revenue_by_currency || {};
      const entries = Object.entries(revMap);
      revEl.textContent = entries.length
        ? entries.map(([cur, val]) => `${Number(val).toFixed(2)} ${cur}`).join(' · ')
        : '0.00 USD';
    }

    const tbody = document.getElementById('admin-billing-tbody');
    if (!tbody) return;
    const filtered = this.billingItems.filter(it => {
      if (this.billingFilter === 'all') return true;
      return it.urgency === this.billingFilter;
    });

    if (!filtered.length) {
      tbody.innerHTML = `<tr><td colspan="5" style="text-align:center; color:var(--text-muted);">${this._esc(this._t('billing_empty', 'No hay servidores en esta categoría.'))}</td></tr>`;
      return;
    }

    tbody.innerHTML = filtered.map(it => {
      const ownerLine = it.owner_username
        ? `<div style="font-size:0.76rem; color:var(--text-muted); margin-top:2px;">@${this._esc(it.owner_username)}${it.owner_email ? ` · ${this._esc(it.owner_email)}` : ''}</div>`
        : '';
      const planLabel = it.plan_name || this._t('create_srv_plan_custom', 'Personalizado');
      const amtLabel = it.billing_type === 'free' || Number(it.billing_amount || 0) <= 0
        ? this._t('admin_bstatus_free', 'Cortesía')
        : `${Number(it.billing_amount).toFixed(2)} ${it.billing_currency || 'USD'} · ${this._formatBillingCycle(it.billing_cycle)}`;

      let countdownHtml = `<span class="billing-countdown-ok">--</span>`;
      if (it.next_billing_date) {
        if (it.days_remaining !== null && it.days_remaining !== undefined) {
          if (it.days_remaining < 0) {
            countdownHtml = `<div class="billing-countdown-overdue">${this._esc(it.next_billing_date)} (${this._tf('billing_days_overdue', [Math.abs(it.days_remaining)], `vencido hace ${Math.abs(it.days_remaining)} d`)})</div>`;
          } else if (it.days_remaining === 0) {
            countdownHtml = `<div class="billing-countdown-soon">${this._esc(it.next_billing_date)} (${this._t('billing_due_today', 'vence hoy')})</div>`;
          } else if (it.days_remaining <= 5) {
            countdownHtml = `<div class="billing-countdown-soon">${this._esc(it.next_billing_date)} (${this._tf('billing_days_left', [it.days_remaining], `en ${it.days_remaining} d`)})</div>`;
          } else {
            countdownHtml = `<div class="billing-countdown-ok">${this._esc(it.next_billing_date)} (${this._tf('billing_days_left', [it.days_remaining], `en ${it.days_remaining} d`)})</div>`;
          }
        } else {
          countdownHtml = `<div class="billing-countdown-ok">${this._esc(it.next_billing_date)}</div>`;
        }
      }
      if (it.delete_scheduled_date) {
        countdownHtml += `<div style="font-size:0.74rem; color:#f85149; margin-top:2px;">${this._tf('billing_delete_on', [it.delete_scheduled_date], `Eliminación: ${it.delete_scheduled_date}`)}</div>`;
      }

      const stBadge = it.urgency === 'overdue'
        ? `<span class="role-badge role-suspended">${this._esc(this._t('admin_bstatus_overdue', 'Vencido'))}</span>`
        : (it.urgency === 'expiring_soon'
            ? `<span class="role-badge role-pending">${this._esc(this._t('billing_status_soon', 'Por vencer'))}</span>`
            : `<span class="role-badge ${this._formatBillingStatus(it.billing_status).cls}">${this._esc(this._formatBillingStatus(it.billing_status).label)}</span>`);

      const renewBtn = it.billing_type !== 'free'
        ? `<button type="button" class="btn btn-primary btn-xs" onclick="Admin.renewInstanceBilling('${this._esc(it.id)}')">${this._esc(this._t('billing_btn_renew', 'Renovar'))}</button>`
        : '';

      return `<tr>
        <td><strong>${this._esc(it.name)}</strong>${ownerLine}</td>
        <td style="font-size:0.82rem;"><div>${this._esc(planLabel)}</div><div style="color:var(--text-muted);">${this._esc(amtLabel)}</div></td>
        <td style="font-size:0.82rem;">${countdownHtml}</td>
        <td>${stBadge}</td>
        <td>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            ${renewBtn}
            <button type="button" class="btn btn-outline btn-xs" onclick="Admin.openInstanceModal('${this._esc(it.id)}')">${this._esc(this._t('admin_btn_edit', 'Editar'))}</button>
          </div>
        </td>
      </tr>`;
    }).join('');
  },

  async renewInstanceBilling(instId) {
    try {
      const res = await fetch(`/api/admin/billing/${encodeURIComponent(instId)}/renew`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({})
      });
      const data = await window.readApiJson(res);
      this._toast(
        this._tf('billing_renew_ok', [data.next_billing_date || ''], `Renovado. Próximo cobro: ${data.next_billing_date || ''}`),
        'success'
      );
      await Promise.all([this.loadBilling(), this.loadHub()]);
    } catch (e) {
      this._toast(e.message || 'Error renovando facturación', 'danger');
    }
  },

  async sendBillingExpirationAlert() {
    const btn = document.getElementById('billing-notify-tg-btn');
    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/admin/billing/notify-expirations', { method: 'POST' });
      const data = await window.readApiJson(res);
      if (data.notified > 0) {
        this._toast(this._tf('billing_tg_sent', [data.notified], `Resumen enviado a Telegram (${data.notified} alerta(s)).`), 'success');
      } else {
        this._toast(data.message || this._t('billing_tg_none', 'No hay vencimientos pendientes por alertar.'), 'info');
      }
    } catch (e) {
      this._toast(e.message || 'Error enviando alerta a Telegram', 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  populateTelegramForm(cfg) {
    const enEl = document.getElementById('admin-tg-enabled');
    const tokEl = document.getElementById('admin-tg-token');
    const chatEl = document.getElementById('admin-tg-chat-id');
    const crEl = document.getElementById('admin-tg-crashes');
    const faEl = document.getElementById('admin-tg-failures');
    const reEl = document.getElementById('admin-tg-renewals');
    const exEl = document.getElementById('admin-tg-expirations');
    const badgeEl = document.getElementById('admin-tg-status-badge');

    if (enEl) enEl.checked = Boolean(cfg.enabled);
    if (tokEl) tokEl.value = cfg.bot_token || '';
    if (chatEl) chatEl.value = cfg.chat_id || '';
    if (crEl) crEl.checked = cfg.notify_crashes !== false;
    if (faEl) faEl.checked = cfg.notify_failures !== false;
    if (reEl) reEl.checked = cfg.notify_renewals !== false;
    if (exEl) exEl.checked = cfg.notify_expirations !== false;

    if (badgeEl) {
      if (cfg.enabled && cfg.chat_id) {
        badgeEl.textContent = this._t('admin_smtp_badge_on', 'Activo');
        badgeEl.className = 'badge badge-success';
      } else {
        badgeEl.textContent = this._t('admin_smtp_badge_off', 'Deshabilitado');
        badgeEl.className = 'badge badge-muted';
      }
    }
  },

  _collectTelegramPayload() {
    return {
      enabled: Boolean(document.getElementById('admin-tg-enabled')?.checked),
      bot_token: document.getElementById('admin-tg-token')?.value || '',
      chat_id: (document.getElementById('admin-tg-chat-id')?.value || '').trim(),
      notify_crashes: Boolean(document.getElementById('admin-tg-crashes')?.checked),
      notify_failures: Boolean(document.getElementById('admin-tg-failures')?.checked),
      notify_renewals: Boolean(document.getElementById('admin-tg-renewals')?.checked),
      notify_expirations: Boolean(document.getElementById('admin-tg-expirations')?.checked)
    };
  },

  async saveTelegramConfig() {
    this._clearFormErrors('admin-telegram-details', 'admin-tg-error');
    const btn = document.getElementById('admin-tg-save-btn');
    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/admin/telegram', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(this._collectTelegramPayload())
      });
      const data = await window.readApiJson(res);
      this.telegramConfig = data.telegram || {};
      this.populateTelegramForm(this.telegramConfig);
      this._toast(this._t('admin_saved_ok', 'Guardado correctamente'), 'success');
    } catch (e) {
      const msg = e.message || 'Error';
      this._showFormError('admin-tg-error', msg);
      this._toast(msg, 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  async sendTelegramTest() {
    this._clearFormErrors('admin-telegram-details', 'admin-tg-error');
    const btn = document.getElementById('admin-tg-test-btn');
    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/admin/telegram/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(this._collectTelegramPayload())
      });
      await window.readApiJson(res);
      this._toast(this._t('admin_tg_test_ok', 'Mensaje de prueba enviado a Telegram'), 'success');
    } catch (e) {
      const msg = e.message || 'Error';
      this._showFormError('admin-tg-error', msg);
      this._toast(msg, 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  populateBillingAutomationForm(cfg) {
    const enEl = document.getElementById('admin-bauto-enabled');
    const suspEl = document.getElementById('admin-bauto-auto-suspend');
    const delEl = document.getElementById('admin-bauto-auto-delete');
    const remEl = document.getElementById('admin-bauto-remind-days');
    const grEl = document.getElementById('admin-bauto-grace-days');
    const badgeEl = document.getElementById('admin-bauto-status-badge');

    if (enEl) enEl.checked = cfg.enabled !== false;
    if (suspEl) suspEl.checked = cfg.auto_suspend !== false;
    if (delEl) delEl.checked = cfg.auto_delete !== false;
    if (remEl) remEl.value = String(cfg.remind_days_before != null ? cfg.remind_days_before : 3);
    if (grEl) grEl.value = String(cfg.grace_days_before_delete != null ? cfg.grace_days_before_delete : 7);

    if (badgeEl) {
      if (cfg.enabled !== false) {
        badgeEl.textContent = this._t('admin_smtp_badge_on', 'Activo');
        badgeEl.className = 'badge badge-success';
      } else {
        badgeEl.textContent = this._t('admin_smtp_badge_off', 'Deshabilitado');
        badgeEl.className = 'badge badge-muted';
      }
    }
  },

  async saveBillingAutomation() {
    this._clearFormErrors('admin-billing-auto-details', 'admin-bauto-error');
    const btn = document.getElementById('admin-bauto-save-btn');
    if (btn) btn.disabled = true;
    try {
      const payload = {
        enabled: Boolean(document.getElementById('admin-bauto-enabled')?.checked),
        auto_suspend: Boolean(document.getElementById('admin-bauto-auto-suspend')?.checked),
        auto_delete: Boolean(document.getElementById('admin-bauto-auto-delete')?.checked),
        remind_days_before: Number(document.getElementById('admin-bauto-remind-days')?.value || 3),
        suspend_after_days: 1,
        grace_days_before_delete: Number(document.getElementById('admin-bauto-grace-days')?.value || 7)
      };
      const res = await fetch('/api/admin/billing/automation', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await window.readApiJson(res);
      this.populateBillingAutomationForm(data.automation || {});
      this._toast(this._t('admin_saved_ok', 'Guardado correctamente'), 'success');
    } catch (e) {
      const msg = e.message || 'Error';
      this._showFormError('admin-bauto-error', msg);
      this._toast(msg, 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  async runBillingLifecycleNow() {
    const btn = document.getElementById('admin-bauto-run-btn');
    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/admin/billing/run-lifecycle', { method: 'POST' });
      const data = await window.readApiJson(res);
      const s = data.summary || {};
      this._toast(
        this._tf(
          'admin_bauto_run_ok',
          [s.reminded_3d || 0, s.reminded_due || 0, s.suspended || 0, s.warned_delete || 0, s.deleted || 0],
          `Revisión completada: ${s.reminded_3d || 0} avisos, ${s.reminded_due || 0} hoy, ${s.suspended || 0} susp., ${s.warned_delete || 0} pre-elim., ${s.deleted || 0} elim.`
        ),
        'success'
      );
      await this.loadHub();
    } catch (e) {
      this._toast(e.message || 'Error', 'danger');
    } finally {
      if (btn) btn.disabled = false;
    }
  }
};
window.Admin = Admin;
