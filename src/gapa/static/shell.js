// GAPA shell: applies the saved theme immediately (load this in <head>), then draws the sidebar
// (navigation, API key / credit status, light-dark toggle) into <aside id="nav">.
(function () {
  const KEY = 'gapa-theme';
  const read = () => { try { return localStorage.getItem(KEY); } catch { return null; } };
  const write = v => { try { localStorage.setItem(KEY, v); } catch { /* private mode: ignore */ } };
  const forced = new URLSearchParams(location.search).get('theme');  // ?theme=light for previews
  document.documentElement.dataset.theme = (forced || read()) === 'light' ? 'light' : 'dark';

  const PAGES = [
    ['/', 'today', '◐', 'Today'],
    ['/calendar', 'calendar', '▦', 'Calendar'],
    ['/checkin', 'checkin', '✎', 'Check-in'],
    ['/usage', 'usage', '◔', 'Usage'],
    ['/digest', 'digest', '✦', 'AI digest'],
    ['/papers', 'papers', '❑', 'AI papers'],
    ['/gym', 'gym', '⚑', 'Gym'],
    ['/expenses', 'expenses', '€', 'Expenses'],
  ];

  function setTheme(v) {
    document.documentElement.dataset.theme = v;
    write(v);
    window.dispatchEvent(new CustomEvent('gapa:theme', { detail: v }));  // charts re-read their colours
  }

  function render() {
    const nav = document.getElementById('nav');
    if (!nav) return;
    const current = document.body.dataset.page;
    nav.className = 'side';
    nav.innerHTML = `
      <a class="brand" href="/"><span class="logo">G</span><b>GAPA</b></a>
      ${PAGES.map(([href, id, ic, label]) =>
        `<a class="item ${id === current ? 'on' : ''}" href="${href}"><span class="ic">${ic}</span>${label}</a>`).join('')}
      <div class="grow"></div>
      <div class="status" id="shellStatus">…</div>
      <button class="theme-toggle" id="themeToggle" type="button" aria-label="Switch light or dark theme">
        <span id="themeLabel"></span><span class="knob"></span>
      </button>`;
    const label = () => document.getElementById('themeLabel').textContent =
      document.documentElement.dataset.theme === 'light' ? 'Daylight' : 'Midnight';
    label();
    document.getElementById('themeToggle').onclick = () => {
      setTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');
      label();
    };
    fetch('/api/status').then(r => r.json()).then(s => {
      const el = document.getElementById('shellStatus');
      const parts = [];
      if (s.api_key_expires) {
        const days = Math.round((new Date(s.api_key_expires + 'T00:00') - new Date(new Date().toDateString())) / 864e5);
        parts.push(`<div class="${days <= 7 ? 'warn' : ''}">key · <b>${days >= 0 ? days + 'd left' : 'expired'}</b></div>`);
      }
      if (s.credit) {
        const low = s.credit.remaining_eur < s.credit.warn_below_eur;
        parts.push(`<div class="${low ? 'warn' : ''}">credit · <b>€${Math.max(0, s.credit.remaining_eur).toFixed(2)}</b></div>`);
      }
      el.innerHTML = parts.join('') || 'all good';
    }).catch(() => { document.getElementById('shellStatus').textContent = 'offline'; });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', render);
  else render();
})();
