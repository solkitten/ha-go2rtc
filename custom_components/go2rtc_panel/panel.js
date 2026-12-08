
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
  connectedCallback() { if (this.user && !this.started) this.start(); }
  disconnectedCallback() { this.stop(); }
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
      :host{position:relative;display:flex;flex-direction:column;height:100%;min-height:0;background:var(--primary-background-color,#f3f6fa);color:var(--primary-text-color,#242b36)}
      header{height:var(--header-height,56px);flex:none;display:flex;align-items:center;gap:12px;padding:0 12px;border-bottom:1px solid var(--divider-color,#dce4ef);background:var(--card-background-color,#fff)}
      strong{font:650 17px/1 system-ui,sans-serif}
      iframe{display:block;width:100%;height:100%;flex:1;min-height:0;border:0}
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
    let resume;
    const key = 'go2rtc_panel/resume/' + this.user;
    try { resume = sessionStorage.getItem(key); } catch {}
    if (!resume || !/^[a-zA-Z0-9_-]{32,64}$/.test(resume)) {
      resume = Array.from(crypto.getRandomValues(new Uint8Array(24)), n => n.toString(16).padStart(2, '0')).join('');
      try { sessionStorage.setItem(key, resume); } catch {}
    }
    try {
      const unsubscribe = await this.connection.subscribeMessage(msg => {
        if (generation !== this.generation || !msg?.ticket) return;
        try { sessionStorage.setItem(key, msg.resume); } catch {}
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
      }, {type:'go2rtc_panel/connect', ...(resume ? {resume} : {})});
      if (generation !== this.generation) await unsubscribe();
      else this.unsubscribe = unsubscribe;
    } catch (e) {
      if (generation !== this.generation) return;
      status.textContent = e?.message || 'Home Assistant could not connect to go2rtc.';
      retry.hidden = false;
    }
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
