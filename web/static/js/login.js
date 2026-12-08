// Dockraft Secure Login Controller
const LoginApp = {
  countdownInterval: null,
  remainingSeconds: 0,
  pendingMfaToken: '',

  init() {
    const loginCard = document.getElementById('login-card');
    if (loginCard) {
      if (loginCard.dataset.lockout) {
        window.SERVER_LOCKOUT_REMAINING = parseInt(loginCard.dataset.lockout, 10) || 0;
      }
      if (loginCard.dataset.locked !== undefined) {
        window.IS_LOCKED_INIT = loginCard.dataset.locked === 'true';
      }
      if (loginCard.dataset.expired !== undefined) {
        window.SESSION_EXPIRED_INIT = loginCard.dataset.expired === 'true';
      }
    }

    if (window.SERVER_LOCKOUT_REMAINING && window.SERVER_LOCKOUT_REMAINING > 0) {
      this.startLockoutCountdown(window.SERVER_LOCKOUT_REMAINING);
    }

    // Check if arrived with expired session
    const urlParams = new URLSearchParams(window.location.search);
    const isExpired = window.SESSION_EXPIRED_INIT || urlParams.get('expired') === '1';
    const expiredEl = document.getElementById('login-expired-msg');
    if (expiredEl && isExpired) {
      expiredEl.style.display = 'flex';
    }

    // Auto-fill credentials when opened from the local Desktop Launcher (#autofill=...)
    let autofilled = false;
    if (window.location.hash && window.location.hash.startsWith('#autofill=')) {
      try {
        const rawB64 = window.location.hash.slice('#autofill='.length);
        const normB64 = rawB64.replace(/-/g, '+').replace(/_/g, '/');
        const padB64 = normB64 + '='.repeat((4 - (normB64.length % 4)) % 4);
        const binary = atob(padB64);
        const bytes = Uint8Array.from(binary, (c) => c.charCodeAt(0));
        const payload = JSON.parse(new TextDecoder().decode(bytes));
        const userInput = document.getElementById('login-username');
        const passInput = document.getElementById('login-password');
        if (userInput && payload.u) userInput.value = payload.u;
        if (passInput && payload.p) passInput.value = payload.p;
        if (payload.l && (payload.l === 'es' || payload.l === 'en') && typeof I18n !== 'undefined' && typeof I18n.setLanguage === 'function') {
          I18n.setLanguage(payload.l);
        }
        autofilled = Boolean(payload.u && payload.p);
      } catch (_e) {
        // Ignore malformed autofill hash
      } finally {
        if (window.history && window.history.replaceState) {
          window.history.replaceState(null, '', window.location.pathname + window.location.search);
        }
      }
    }

    // Delay focus so mobile password managers (Bitwarden, etc.) have time
    // to inject credentials before we force focus on an input field.
    setTimeout(() => {
      const userInput = document.getElementById('login-username');
      const passInput = document.getElementById('login-password');
      const submitBtn = document.getElementById('btn-login-submit');
      if (autofilled && submitBtn && !submitBtn.disabled) {
        submitBtn.focus();
      } else if (userInput && !userInput.value) {
        userInput.focus();
      } else if (passInput && !passInput.value) {
        passInput.focus();
      }
    }, 600);

    const pkBox = document.getElementById('login-passkey-box');
    if (pkBox && window.PublicKeyCredential) {
      pkBox.style.display = 'block';
    }
  },

  async submitLogin(event) {
    if (event) event.preventDefault();

    if (this.remainingSeconds > 0) {
      return;
    }

    const userInput = document.getElementById('login-username');
    const passInput = document.getElementById('login-password');
    const submitBtn = document.getElementById('btn-login-submit');
    const btnIcon = document.getElementById('btn-login-icon');
    const btnText = document.getElementById('btn-login-text');
    const errorAlert = document.getElementById('login-error-msg');

    const username = userInput ? userInput.value.trim() : '';
    const password = passInput ? passInput.value : '';

    if (!username || !password) {
      this.showError(typeof I18n !== 'undefined' ? I18n.t('login_err_empty_credentials', 'Por favor ingresa tu usuario y contraseña') : 'Por favor ingresa tu usuario y contraseña');
      if (!username && userInput) userInput.focus();
      else if (passInput) passInput.focus();
      return;
    }

    // Set UI loading state
    if (submitBtn) submitBtn.disabled = true;
    if (btnIcon) btnIcon.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" class="spin-icon"><line x1="12" y1="2" x2="12" y2="6"/><line x1="12" y1="18" x2="12" y2="22"/><line x1="4.93" y1="4.93" x2="7.76" y2="7.76"/><line x1="16.24" y1="16.24" x2="19.07" y2="19.07"/><line x1="2" y1="12" x2="6" y2="12"/><line x1="18" y1="12" x2="22" y2="12"/><line x1="4.93" y1="19.07" x2="7.76" y2="16.24"/><line x1="16.24" y1="7.76" x2="19.07" y2="4.93"/></svg>';
    if (btnText) btnText.textContent = typeof I18n !== 'undefined' ? I18n.t('login_btn_signing_in', 'Verificando...') : 'Verificando...';
    if (errorAlert) errorAlert.style.display = 'none';

    try {
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password })
      });

      const data = await res.json().catch(() => ({}));

      if (res.status === 200 && data.status === 'mfa_required' && data.mfa_token) {
        this.pendingMfaToken = data.mfa_token;
        const form = document.getElementById('login-form');
        const mfaStep = document.getElementById('login-2fa-step');
        const pkBox = document.getElementById('login-passkey-box');
        const codeIn = document.getElementById('login-totp-code');
        if (form) form.style.display = 'none';
        if (pkBox) pkBox.style.display = 'none';
        if (mfaStep) mfaStep.style.display = 'block';
        if (codeIn) { codeIn.value = ''; codeIn.focus(); }
        return;
      }

      if (res.status === 200 && data.status === 'success') {
        if (btnIcon) btnIcon.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>';
        if (btnText) btnText.textContent = 'Acceso concedido';
        if (submitBtn) submitBtn.style.backgroundColor = '#238636';

        // Redirect to authenticated dashboard
        setTimeout(() => {
          window.location.href = '/';
        }, 300);
        return;
      }

      if (res.status === 429) {
        // Rate limited / Locked out
        const retryAfter = parseInt(res.headers.get('Retry-After') || '600', 10);
        this.startLockoutCountdown(retryAfter);
        return;
      }

      // 401 or other error
      const detail = data.detail || 'Usuario o contraseña incorrectos.';
      this.showError(detail);
      this.shakeCard();
      if (passInput) {
        passInput.value = '';
        passInput.focus();
      }

    } catch (err) {
      this.showError("Error de conexión con el servidor: " + err.message);
    } finally {
      if (this.remainingSeconds <= 0 && submitBtn) {
        submitBtn.disabled = false;
        if (btnIcon) btnIcon.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><polyline points="10 17 15 12 10 7"/><line x1="15" y1="12" x2="3" y2="12"/></svg>';
        if (btnText) btnText.textContent = 'Iniciar Sesión';
      }
    }
  },

  startLockoutCountdown(seconds) {
    if (this.countdownInterval) {
      clearInterval(this.countdownInterval);
      this.countdownInterval = null;
    }

    this.remainingSeconds = seconds;
    const userInput = document.getElementById('login-username');
    const passInput = document.getElementById('login-password');
    const submitBtn = document.getElementById('btn-login-submit');
    const btnIcon = document.getElementById('btn-login-icon');
    const btnText = document.getElementById('btn-login-text');
    const errorAlert = document.getElementById('login-error-msg');

    if (userInput) userInput.disabled = true;
    if (passInput) passInput.disabled = true;
    if (submitBtn) {
      submitBtn.disabled = true;
      if (btnIcon) btnIcon.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>';
      if (btnText) btnText.textContent = 'Bloqueado';
    }

    const updateUI = () => {
      if (this.remainingSeconds <= 0) {
        clearInterval(this.countdownInterval);
        this.countdownInterval = null;
        this.remainingSeconds = 0;

        if (userInput) userInput.disabled = false;
        if (passInput) passInput.disabled = false;
        if (submitBtn) {
          submitBtn.disabled = false;
          if (btnIcon) btnIcon.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><polyline points="10 17 15 12 10 7"/><line x1="15" y1="12" x2="3" y2="12"/></svg>';
          if (btnText) btnText.textContent = 'Iniciar Sesión';
        }

        if (errorAlert) {
          errorAlert.style.display = 'block';
          errorAlert.style.backgroundColor = 'rgba(56, 139, 253, 0.1)';
          errorAlert.style.borderColor = '#388bfd';
          errorAlert.style.color = '#79c0ff';
          errorAlert.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#58a6ff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:text-bottom; margin-right:4px;"><polyline points="20 6 9 17 4 12"/></svg> El periodo de bloqueo ha finalizado. Ya puedes intentar acceder nuevamente.';
        }
        return;
      }

      const m = Math.floor(this.remainingSeconds / 60);
      const s = this.remainingSeconds % 60;
      const fmt = `${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;

      if (errorAlert) {
        errorAlert.style.display = 'block';
        errorAlert.style.backgroundColor = 'rgba(248, 81, 73, 0.12)';
        errorAlert.style.borderColor = '#f85149';
        errorAlert.style.color = '#ff7b72';
        errorAlert.innerHTML = `
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#f85149" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:text-bottom; margin-right:4px;"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
          <strong>Acceso bloqueado por seguridad</strong> debido a demasiados intentos fallidos.<br>
          Podrás intentar de nuevo en: <span style="font-weight: 700; font-family: var(--font-mono); color: #f85149;">${fmt}</span>
        `;
      }

      this.remainingSeconds--;
    };

    updateUI();
    this.countdownInterval = setInterval(updateUI, 1000);
  },

  togglePasswordVisibility() {
    const passInput = document.getElementById('login-password');
    const toggleBtn = document.getElementById('login-password-toggle');
    if (!passInput) return;

    if (passInput.type === 'password') {
      passInput.type = 'text';
      if (toggleBtn) toggleBtn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';
    } else {
      passInput.type = 'password';
      if (toggleBtn) toggleBtn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>';
    }
  },

  showError(message) {
    const errorAlert = document.getElementById('login-error-msg');
    if (errorAlert) {
      errorAlert.style.display = 'block';
      errorAlert.style.backgroundColor = 'rgba(248, 81, 73, 0.12)';
      errorAlert.style.borderColor = '#f85149';
      errorAlert.style.color = '#f85149';
      errorAlert.innerHTML = `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#f85149" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:text-bottom; margin-right:4px;"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg> ${this.escapeHtml(message)}`;
    }
  },

  shakeCard() {
    const card = document.getElementById('login-card');
    if (card) {
      card.classList.remove('shake-anim');
      // Trigger reflow
      void card.offsetWidth;
      card.classList.add('shake-anim');
    }
  },

  escapeHtml(str) {
    return window.escapeHtml ? window.escapeHtml(str) : String(str || '');
  },

  showSuccess(message) {
    const okAlert = document.getElementById('login-success-msg');
    const errAlert = document.getElementById('login-error-msg');
    if (errAlert) errAlert.style.display = 'none';
    if (okAlert) {
      okAlert.textContent = message;
      okAlert.style.display = 'block';
    }
  },

  openForgotPassword() {
    const form = document.getElementById('login-form');
    const mfaStep = document.getElementById('login-2fa-step');
    const pkBox = document.getElementById('login-passkey-box');
    const resetStep = document.getElementById('login-reset-step');
    const reqPane = document.getElementById('login-reset-request-pane');
    const confPane = document.getElementById('login-reset-confirm-pane');
    const errAlert = document.getElementById('login-error-msg');
    const okAlert = document.getElementById('login-success-msg');
    if (errAlert) errAlert.style.display = 'none';
    if (okAlert) okAlert.style.display = 'none';
    if (form) form.style.display = 'none';
    if (mfaStep) mfaStep.style.display = 'none';
    if (pkBox) pkBox.style.display = 'none';
    if (reqPane) reqPane.style.display = 'block';
    if (confPane) confPane.style.display = 'none';
    if (resetStep) resetStep.style.display = 'block';
    const emailEl = document.getElementById('login-reset-email');
    if (emailEl) emailEl.focus();
  },

  cancelForgotPassword() {
    const form = document.getElementById('login-form');
    const pkBox = document.getElementById('login-passkey-box');
    const resetStep = document.getElementById('login-reset-step');
    const errAlert = document.getElementById('login-error-msg');
    if (errAlert) errAlert.style.display = 'none';
    if (resetStep) resetStep.style.display = 'none';
    if (form) form.style.display = 'block';
    if (pkBox && window.PublicKeyCredential) pkBox.style.display = 'block';
  },

  async requestPasswordReset() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    const email = (document.getElementById('login-reset-email')?.value || '').trim();
    if (!email || !email.includes('@')) {
      this.showError(_t('login_reset_err_email', 'Ingresa un correo electrónico válido.'));
      return;
    }
    const btn = document.getElementById('btn-reset-send-code');
    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/auth/forgot-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (res.status === 429) {
          const retryAfter = parseInt(res.headers.get('Retry-After') || '600', 10);
          this.cancelForgotPassword();
          this.startLockoutCountdown(retryAfter);
          return;
        }
        throw new Error(data.detail || _t('login_reset_err_send', 'No se pudo enviar el código.'));
      }
      const reqPane = document.getElementById('login-reset-request-pane');
      const confPane = document.getElementById('login-reset-confirm-pane');
      if (reqPane) reqPane.style.display = 'none';
      if (confPane) confPane.style.display = 'block';
      this.showSuccess(data.message || _t('login_reset_sent_ok', 'Si el correo está registrado, recibirás un código de verificación.'));
      const codeEl = document.getElementById('login-reset-code');
      if (codeEl) codeEl.focus();
    } catch (e) {
      this.showError(e.message || _t('login_reset_err_send', 'No se pudo enviar el código.'));
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  async submitPasswordReset() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    const email = (document.getElementById('login-reset-email')?.value || '').trim();
    const code = (document.getElementById('login-reset-code')?.value || '').trim();
    const newPassword = document.getElementById('login-reset-new-pwd')?.value || '';
    const confirmPassword = document.getElementById('login-reset-confirm-pwd')?.value || '';
    if (!code || code.replace(/\D/g, '').length !== 6) {
      this.showError(_t('login_reset_err_code', 'Ingresa el código de 6 dígitos recibido por correo.'));
      return;
    }
    if (newPassword.length < 6) {
      this.showError(_t('login_reset_err_short', 'La nueva contraseña debe tener al menos 6 caracteres.'));
      return;
    }
    if (newPassword !== confirmPassword) {
      this.showError(_t('login_reset_err_mismatch', 'Las contraseñas no coinciden.'));
      return;
    }
    const btn = document.getElementById('btn-reset-confirm');
    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/auth/reset-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, code, new_password: newPassword })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (res.status === 429) {
          const retryAfter = parseInt(res.headers.get('Retry-After') || '600', 10);
          this.cancelForgotPassword();
          this.startLockoutCountdown(retryAfter);
          return;
        }
        throw new Error(data.detail || _t('login_reset_err_invalid', 'Código inválido o expirado.'));
      }
      ['login-reset-code', 'login-reset-new-pwd', 'login-reset-confirm-pwd'].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.value = '';
      });
      this.cancelForgotPassword();
      this.showSuccess(data.message || _t('login_reset_done_ok', 'Contraseña restablecida correctamente. Ya puedes iniciar sesión.'));
    } catch (e) {
      this.showError(e.message || _t('login_reset_err_invalid', 'Código inválido o expirado.'));
      this.shakeCard();
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  cancel2FA() {
    this.pendingMfaToken = '';
    const form = document.getElementById('login-form');
    const mfaStep = document.getElementById('login-2fa-step');
    const pkBox = document.getElementById('login-passkey-box');
    if (mfaStep) mfaStep.style.display = 'none';
    if (form) form.style.display = 'block';
    if (pkBox && window.PublicKeyCredential) pkBox.style.display = 'block';
  },

  async submit2FA() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    const codeIn = document.getElementById('login-totp-code');
    const code = codeIn ? codeIn.value.trim() : '';
    if (!code || !this.pendingMfaToken) {
      this.showError(_t('login_2fa_err_empty', 'Ingresa el código 2FA o un código de recuperación.'));
      return;
    }
    const btn = document.getElementById('btn-login-2fa-submit');
    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/auth/login/2fa', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mfa_token: this.pendingMfaToken, code })
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.status === 'success') {
        window.location.href = '/';
        return;
      }
      if (res.status === 429) {
        const retryAfter = parseInt(res.headers.get('Retry-After') || '600', 10);
        this.cancel2FA();
        this.startLockoutCountdown(retryAfter);
        return;
      }
      this.showError(data.detail || _t('login_2fa_err_invalid', 'Código 2FA inválido.'));
      this.shakeCard();
    } catch (e) {
      this.showError(_t('login_err_connection', 'Error de conexión') + ': ' + e.message);
    } finally {
      if (btn) btn.disabled = false;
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

  async loginWithPasskey() {
    const _t = (k, fb) => (typeof I18n !== 'undefined' && I18n.t) ? I18n.t(k, fb) : fb;
    if (!window.PublicKeyCredential || !navigator.credentials) {
      this.showError(_t('login_passkey_unsupported', 'Tu navegador no soporta Passkeys / WebAuthn.'));
      return;
    }
    const username = document.getElementById('login-username')?.value.trim() || '';
    const btn = document.getElementById('btn-login-passkey');
    if (btn) btn.disabled = true;
    try {
      const optRes = await fetch('/api/auth/passkeys/login/options', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: username || null })
      });
      const optData = await optRes.json().catch(() => ({}));
      if (!optRes.ok) throw new Error(optData.detail || _t('login_passkey_err_init', 'Error iniciando Passkey'));

      const pubOpts = optData.options;
      pubOpts.challenge = this._b64uToBuf(pubOpts.challenge);
      if (Array.isArray(pubOpts.allowCredentials)) {
        pubOpts.allowCredentials = pubOpts.allowCredentials.map(c => ({ ...c, id: this._b64uToBuf(c.id) }));
      }
      const assertion = await navigator.credentials.get({ publicKey: pubOpts });
      if (!assertion) throw new Error(_t('login_passkey_err_cancelled', 'Autenticación cancelada.'));

      const payload = {
        id: assertion.id,
        rawId: this._bufToB64u(assertion.rawId),
        type: assertion.type,
        response: {
          authenticatorData: this._bufToB64u(assertion.response.authenticatorData),
          clientDataJSON: this._bufToB64u(assertion.response.clientDataJSON),
          signature: this._bufToB64u(assertion.response.signature),
          userHandle: assertion.response.userHandle ? this._bufToB64u(assertion.response.userHandle) : null
        }
      };

      const verRes = await fetch('/api/auth/passkeys/login/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ challenge_id: optData.challenge_id, credential: payload })
      });
      const verData = await verRes.json().catch(() => ({}));
      if (verRes.ok && verData.status === 'success') {
        window.location.href = '/';
        return;
      }
      throw new Error(verData.detail || _t('login_passkey_err_invalid', 'Passkey inválido.'));
    } catch (e) {
      if (e && e.name !== 'AbortError' && e.name !== 'NotAllowedError') {
        this.showError(e.message || _t('login_passkey_err_generic', 'Error al iniciar sesión con Passkey.'));
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  }
};

document.addEventListener('DOMContentLoaded', () => {
  LoginApp.init();
  const loginForm = document.getElementById('login-form');
  if (loginForm) {
    loginForm.addEventListener('submit', (e) => LoginApp.submitLogin(e));
  }
  const toggleBtn = document.getElementById('login-password-toggle');
  if (toggleBtn) {
    toggleBtn.addEventListener('click', () => LoginApp.togglePasswordVisibility());
  }
  const totpInput = document.getElementById('login-totp-code');
  if (totpInput) {
    totpInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        LoginApp.submit2FA();
      }
    });
  }
  const langToggleBtn = document.getElementById('login-lang-toggle');
  if (langToggleBtn && typeof I18n !== 'undefined') {
    const syncLangLabel = () => {
      langToggleBtn.textContent = (I18n.currentLang || 'es').toUpperCase();
    };
    syncLangLabel();
    langToggleBtn.addEventListener('click', () => {
      I18n.toggleLanguage();
      syncLangLabel();
    });
  }
});
