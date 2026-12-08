
/* HA only supplies the shell; the original go2rtc UI is served through HA. */
let nextFrame = 0;
class Go2RTCAdminPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'});
    this.generation = 0;
  }
  set hass(value) {
    this._hass = value;
    if (this.user !== value?.user?.id || this.connection !== value?.connection) {
      this.user = value?.user?.id;
      this.connection = value?.connection;
      this.stop();
      if (this.isConnected) this.start();
    }
  }
  connectedCallback() {
    this.measureHeight = this.measureHeight || (() => {
      // HA's custom panel wrapper can have height:auto. Size to the visible
      // viewport below the panel instead of inheriting that wrapper's height.
      const viewport = window.visualViewport;
      const bottom = viewport ? viewport.offsetTop + viewport.height : window.innerHeight;
      const top = Math.max(0, this.getBoundingClientRect().top);
      const size = Math.max(0, Math.floor(bottom - top)) + 'px';
      if (this.style.getPropertyValue('--go2rtc-panel-height') !== size) {
        this.style.setProperty('--go2rtc-panel-height', size);
      }
    });
    this.measureHeight();
    this.measureFrame = requestAnimationFrame(this.measureHeight);
    window.addEventListener('resize', this.measureHeight);
    window.visualViewport?.addEventListener('resize', this.measureHeight);
    const parent = this.parentElement || this.getRootNode().host;
    if (parent && typeof ResizeObserver !== 'undefined') {
      this.panelObserver = new ResizeObserver(this.measureHeight);
      this.panelObserver.observe(parent);
    }
    if (this.user && !this.started) this.start();
  }
  disconnectedCallback() {
    cancelAnimationFrame(this.measureFrame);
    window.removeEventListener('resize', this.measureHeight);
    window.visualViewport?.removeEventListener('resize', this.measureHeight);
    this.panelObserver?.disconnect();
    this.stop();
  }
  stop() {
    this.generation++;
    this.started = false;
    if (this.unsubscribe) {
      void Promise.resolve(this.unsubscribe()).catch(() => {});
      this.unsubscribe = null;
    }
  }
  async start() {
    if (!this.user || !this.connection || this.started) return;
    this.started = true;
    const generation = ++this.generation;
    this.shadowRoot.replaceChildren();
    const style = document.createElement('style');
    style.textContent = `
      :host{position:relative;display:flex;flex-direction:column;height:var(--go2rtc-panel-height,100vh);min-height:0;overflow:hidden;background:var(--primary-background-color,#f3f6fa);color:var(--primary-text-color,#242b36)}
      header{height:var(--header-height,56px);flex:none;display:flex;align-items:center;gap:12px;padding:0 12px;border-bottom:1px solid var(--divider-color,#dce4ef);background:var(--card-background-color,#fff)}
      strong{font:650 17px/1 system-ui,sans-serif}
      iframe{display:block;width:100%;flex:1 1 0;min-height:0;border:0}
      [hidden]{display:none}
      p{max-width:48rem;margin:16px}
    `;
    const header = document.createElement('header');
    const menu = document.createElement('ha-menu-button');
    menu.hass = this._hass;
    menu.narrow = this.narrow;
    header.append(menu);
    const title = document.createElement('strong');
    title.textContent = 'go2rtc';
    header.append(title);
    const status = document.createElement('p');
    status.setAttribute('role','status');
    status.textContent = 'Connecting to go2rtc…';
    const retry = document.createElement('button');
    retry.textContent = 'Retry';
    retry.hidden = true;
    retry.onclick = () => { this.stop(); this.start(); };
    status.after(retry);
    const frame = document.createElement('iframe');
    frame.name = 'go2rtc_panel_' + (++nextFrame);
    frame.title = 'go2rtc Web UI';
    frame.setAttribute('allow', 'autoplay; fullscreen; microphone');
    frame.setAttribute('sandbox', 'allow-same-origin allow-scripts allow-forms allow-popups allow-downloads');
    frame.hidden = true;
    this.shadowRoot.append(style, header, status, retry, frame);
    frame.addEventListener('load', () => {
      if (!frame.hidden) status.hidden = true;
    });
    const resume = this.scopeId('resume', 'localStorage');
    const tab = this.scopeId('tab', 'sessionStorage');
    try {
      const unsubscribe = await this.connection.subscribeMessage(msg => {
        if (generation !== this.generation || !msg?.ticket) return;
        const form = document.createElement('form');
        form.method = 'POST';
        form.action = '/api/go2rtc_panel/connect';
        form.target = frame.name;
        form.hidden = true;
        const input = document.createElement('input');
        input.type = 'hidden';
        input.name = 'ticket';
        input.value = msg.ticket;
        form.append(input);
        // Attach to the top document so the browser can resolve the frame name.
        document.body.append(form);
        frame.hidden = false;
        form.submit();
        form.remove();
      }, {type:'go2rtc_panel/connect', resume, tab});
      if (generation !== this.generation) await unsubscribe();
      else this.unsubscribe = unsubscribe;
    } catch (e) {
      if (generation !== this.generation) return;
      status.textContent = e?.message || 'Home Assistant could not connect to go2rtc.';
      retry.hidden = false;
    }
  }
  scopeId(kind, storage) {
    // Random route identifiers, not credentials. The cookie remains
    // HttpOnly and every request still requires a live HA administrator lease.
    const key = 'go2rtc_panel/' + kind + '/' + this.user;
    let id;
    try { id = window[storage].getItem(key); } catch {}
    if (!id || !/^[a-zA-Z0-9_-]{32,64}$/.test(id)) {
      id = Array.from(crypto.getRandomValues(new Uint8Array(24)), n => n.toString(16).padStart(2, '0')).join('');
      try { window[storage].setItem(key, id); } catch {}
    }
    return id;
  }
  set narrow(value) {
    this._narrow = value;
    const menu = this.shadowRoot.querySelector('ha-menu-button');
    if (menu) menu.narrow = value;
  }
  get narrow() { return this._narrow; }
}
if (!customElements.get('go2rtc-admin-panel')) {
  customElements.define('go2rtc-admin-panel', Go2RTCAdminPanel);
}
