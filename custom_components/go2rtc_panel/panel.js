
/* Native Home Assistant panel. All server traffic goes over authenticated HA WS. */
class Go2RTCAdminPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'});
    this.tab = 'Streams';
    this.session = '';
    this.generation = 0;
  }
  set hass(value) {
    this._hass = value;
    if (this.isConnected && !this.started) {
      this.started = true;
      this.show();
    }
  }
  connectedCallback() {
    if (this._hass && !this.started) {
      this.started = true;
      this.show();
    }
  }
  disconnectedCallback() {
    this.generation++;
    this.started = false;
  }
  call(operation, data = {}) {
    return this._hass.callWS({
      type: 'go2rtc_panel/admin', operation, ...data, ...(this.session ? {session: this.session} : {}),
    });
  }
  el(tag, label, parent) {
    const node = document.createElement(tag);
    if (label !== undefined) node.textContent = label;
    if (parent) parent.append(node);
    return node;
  }
  button(parent, label, action, primary = false) {
    const b = this.el('button', label, parent);
    b.type = 'button';
    if (primary) b.className = 'primary';
    b.onclick = async () => {
      b.disabled = true;
      try { await action(); } catch (e) { this.error(e); }
      finally { b.disabled = false; }
    };
    return b;
  }
  error(e) {
    if (e?.code === 'go2rtc_login') {
      this.session = '';
      this.show();
      return;
    }
    if (this.notice) this.notice.textContent = e?.message || 'Request failed.';
  }
  async show() {
    const g = ++this.generation;
    this.shadowRoot.replaceChildren();
    const css = this.el('style', undefined, this.shadowRoot);
    css.textContent = `
      :host{display:block;color:var(--primary-text-color,#202124);background:var(--primary-background-color,#f5f6f7);height:100%;overflow:auto}
      *{box-sizing:border-box} .shell{max-width:1060px;margin:auto;padding:16px}
      header,nav,.actions{display:flex;align-items:center;flex-wrap:wrap;gap:8px}header{justify-content:space-between}
      h1{font-size:23px;margin:0} nav{margin:12px 0}
      button{font:inherit;border:1px solid var(--divider-color,#c4cbd0);border-radius:8px;padding:7px 11px;color:inherit;background:var(--card-background-color,#fff);cursor:pointer}
      button.primary,button[aria-current=page]{background:var(--primary-color,#007eab);border-color:transparent;color:var(--text-primary-color,#fff)}
      button:disabled{opacity:.55} button:focus-visible,input:focus-visible,textarea:focus-visible{outline:2px solid var(--primary-color,#007eab)}
      section{padding:14px;background:var(--card-background-color,#fff);border:1px solid var(--divider-color,#d7dde0);border-radius:12px}
      .notice{min-height:1.55em;margin:8px 0}.row{display:flex;justify-content:space-between;align-items:center;gap:8px;border-top:1px solid var(--divider-color,#d7dde0);padding:7px 0;overflow-wrap:anywhere}
      form{display:grid;max-width:360px;gap:8px} input,textarea{width:100%;color:inherit;background:var(--primary-background-color,#f5f6f7);border:1px solid var(--divider-color,#c4cbd0);border-radius:6px;padding:8px;font-size:16px}
      textarea{margin-top:10px;height:60dvh;font:15px/1.45 monospace;white-space:pre;overflow:auto;tab-size:2}
      pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:10px 0 0;font:13px/1.55 monospace}
      img{display:block;width:min(100%,320px);height:auto;margin:8px 0;border-radius:6px}
      .shell.signin{max-width:none;min-height:100%;padding:28px 16px 40px;color:#242b36;background:#f3f6fa;font:16px/1.45 system-ui,sans-serif}
      .signin > :not(.signin-screen){display:none}
      .signin-screen{width:min(100%,360px);margin-inline:auto}
      .signin-brand{font-size:.875rem;font-weight:650;letter-spacing:.025em;margin:0 0 .45rem}
      .signin-screen h1{font-size:1.55rem;font-weight:750;line-height:1.2}
      .signin-copy{margin:.25rem 0 1.15rem;color:#364357}
      .signin-card{display:grid;gap:.65rem;max-width:none;background:#fff;border:1px solid #e8ebf0;border-radius:13px;padding:12px;box-shadow:0 8px 18px #19243418}
      .signin-card label{display:grid;gap:.35rem;font-size:.95rem;font-weight:620}
      .signin-card input{background:#fff;border:1px solid #cbd2df;box-shadow:inset 0 1px 2px #1f28340d;padding:7px 9px;min-height:40px}
      .signin-card button.primary{background:#00c7aa;color:#071b19;border:0;min-height:40px;font-weight:650}
      .signin-card button.primary:hover:not(:disabled){background:#00bda2}
      .signin-card :is(input,button):focus-visible{outline:2px solid #008574;outline-offset:2px}
      .signin-feedback{margin:0;color:#a32036;font-size:.875rem}
      .signin-feedback:empty{display:none}
      @media(prefers-color-scheme:dark){
        .shell.signin{background:#131d2c;color:#edf2f8}
        .signin-copy{color:#c3d0e0}
        .signin-card{background:#1b2739;border-color:#354259;box-shadow:0 8px 18px #0005}
        .signin-card input{background:#141f2f;border-color:#455570;color:#edf2f8}
        .signin-feedback{color:#ffb5c3}
      }
      @media(max-width:599px){.shell{padding:10px}textarea{font-size:16px}.row button{flex:none}}
    `;
    const shell = this.el('main', undefined, this.shadowRoot);
    shell.className = 'shell';
    const header = this.el('header', undefined, shell);
    this.el('h1', 'go2rtc', header);
    const headActions = this.el('div', undefined, header);
    headActions.className = 'actions';
    const notice = this.el('p', 'Connecting…', shell);
    notice.className = 'notice';
    notice.setAttribute('role', 'status');
    this.notice = notice;
    const nav = this.el('nav', undefined, shell);
    const main = this.el('section', undefined, shell);
    try {
      const current = await this.call('status');
      if (g !== this.generation) return;
      notice.textContent = '';
      if (current.enabled && !current.authenticated) {
        this.session = '';
        this.renderLogin(shell);
        return;
      }
      if (current.enabled) this.button(headActions, 'Log out', async () => {
        if (!this.confirmDraft()) return;
        try { await this.call('logout'); }
        finally { this.session = ''; this.draft = null; this.show(); }
      });
      for (const name of ['Streams', 'Config', 'Logs']) {
        const b = this.button(nav, name, async () => { this.tab = name; await this.show(); });
        if (this.tab === name) b.setAttribute('aria-current', 'page');
      }
      if (this.tab === 'Config') await this.renderConfig(main, g);
      else if (this.tab === 'Logs') await this.renderLogs(main, g);
      else await this.renderStreams(main, g);
    } catch (e) {
      if (g !== this.generation) return;
      this.error(e);
      this.button(main, 'Retry', () => this.show());
    }
  }
  renderLogin(shell) {
    shell.classList.add('signin');
    const page = this.el('div', undefined, shell);
    page.className = 'signin-screen';
    this.el('p', 'GO2RTC', page).className = 'signin-brand';
    this.el('h1', 'Sign in', page);
    this.el('p', 'Use your go2rtc API username and password.', page).className = 'signin-copy';
    const form = this.el('form', undefined, page);
    form.className = 'signin-card';
    const feedback = this.el('p', '', form);
    feedback.className = 'signin-feedback';
    feedback.setAttribute('role', 'alert');
    this.notice = feedback;
    const username = this.el('input', undefined, this.el('label', 'Username', form));
    username.name = 'username';
    username.autocomplete = 'username';
    username.autocapitalize = 'off';
    username.spellcheck = false;
    username.required = true;
    const password = this.el('input', undefined, this.el('label', 'Password', form));
    password.type = 'password';
    password.name = 'password';
    password.autocomplete = 'current-password';
    password.required = true;
    const button = this.el('button', 'Sign in', form);
    button.className = 'primary';
    form.onsubmit = async ev => {
      ev.preventDefault();
      button.disabled = true;
      this.notice.textContent = '';
      try {
        const result = await this.call('login', {username: username.value, password: password.value});
        this.session = result.session;
        await this.show();
      } catch (e) {
        this.notice.textContent = e?.code === 'go2rtc_login' ? 'Incorrect username or password.' : (e?.message || 'Sign-in failed.');
      } finally { password.value = ''; button.disabled = false; }
    };
  }
  async renderStreams(main, g) {
    this.button(main, 'Refresh streams', () => this.show());
    const streams = await this.call('streams');
    if (g !== this.generation) return;
    if (!streams.length) this.el('p', 'No streams configured.', main);
    for (const stream of streams) {
      const row = this.el('div', undefined, main);
      row.className = 'row';
      const name = this.el('div', undefined, row);
      this.el('strong', stream.name, name);
      this.el('div', stream.viewers ? stream.viewers + ' active connections' : 'Idle', name);
      let img;
      this.button(row, 'Preview', async () => {
        const result = await this.call('preview', {name: stream.name});
        if (g !== this.generation) return;
        if (!img) {
          img = document.createElement('img');
          row.after(img);
          img.alt = stream.name;
        }
        img.src = 'data:image/jpeg;base64,' + result.jpeg;
      });
    }
  }
  confirmDraft() {
    return !this.draft || this.draft.yaml === this.draft.saved || window.confirm('Discard unsaved config changes?');
  }
  async renderConfig(main, g) {
    if (!this.draft) {
      const loaded = await this.call('config_get');
      if (g !== this.generation) return;
      this.draft = {...loaded, saved: loaded.yaml};
    }
    const bar = this.el('div', undefined, main);
    bar.className = 'actions';
    this.button(bar, 'Reload', async () => {
      if (!this.confirmDraft()) return;
      this.draft = null;
      await this.show();
    });
    this.button(bar, 'Check YAML', async () => {
      await this.call('config_check', {yaml: this.draft.yaml});
      this.notice.textContent = 'YAML is valid.';
    });
    const save = async () => {
      const draft = this.draft;
      const yaml = draft.yaml;
      const saved = await this.call('config_save', {yaml, etag: draft.etag});
      if (!saved.etag) throw new Error('Saved, but the revision could not be verified. Reload config.');
      draft.etag = saved.etag;
      draft.saved = yaml;
      this.notice.textContent = 'Config saved.';
    };
    this.button(bar, 'Save', save);
    this.button(bar, 'Save & Restart', async () => {
      if (!window.confirm('Save config and restart go2rtc? Running streams will briefly stop.')) return;
      await save();
      if (this.draft.yaml !== this.draft.saved) {
        throw new Error('Config changed while saving. Restart cancelled.');
      }
      try {
        await this.call('restart');
        this.notice.textContent = 'Restart requested. Reload when go2rtc is back.';
      } catch (e) {
        if (e?.code !== 'go2rtc_unavailable') throw e;
        this.notice.textContent = 'Config saved. Connection closed during restart; reload to verify.';
      }
      this.session = '';
      this.draft = null;
      editor.readOnly = true;
      for (const b of bar.querySelectorAll('button')) if (b.textContent !== 'Reload') b.remove();
    }, true);
    const editor = this.el('textarea', undefined, main);
    editor.setAttribute('aria-label', 'go2rtc YAML configuration');
    editor.wrap = 'off';
    editor.spellcheck = false;
    editor.autocapitalize = 'off';
    editor.value = this.draft.yaml;
    editor.oninput = () => { if (this.draft) this.draft.yaml = editor.value; };
  }
  async renderLogs(main, g) {
    this.button(main, 'Refresh logs', () => this.show());
    const data = await this.call('logs');
    if (g === this.generation) this.el('pre', data.log || 'No recent logs.', main);
  }
}
if (!customElements.get('go2rtc-admin-panel')) {
  customElements.define('go2rtc-admin-panel', Go2RTCAdminPanel);
}
