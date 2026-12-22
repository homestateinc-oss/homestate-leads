/* HomeState chat bubble. Add to any website with one line:
 *   <script src="https://YOUR-APP-ADDRESS/widget.js" async></script>
 * Optional attributes on that tag:
 *   data-color="#4a7560"          bubble color
 *   data-label="Questions? Chat with us"   text next to the bubble (data-label="" hides it)
 *   data-position="left"          put the bubble bottom-left instead of bottom-right
 *   data-open-after="20"          open by itself after N seconds (once per visitor); off by default
 * Each conversation is saved as a lead tagged "website/chat_widget/<your site>".
 */
(function () {
  if (window.__homestateWidget) return;
  window.__homestateWidget = true;
  var script = document.currentScript || document.querySelector('script[src*="/widget.js"]');
  if (!script) return;
  var origin = new URL(script.src, location.href).origin;
  var color = script.getAttribute('data-color') || '#4a7560';
  var label = script.hasAttribute('data-label') ? script.getAttribute('data-label') : 'Questions? Chat with us';
  var left = script.getAttribute('data-position') === 'left';
  var openAfter = parseInt(script.getAttribute('data-open-after') || '0', 10);
  var side = left ? 'left' : 'right';
  var P = 'hsw-';

  var css = '' +
    '.' + P + 'wrap{position:fixed;bottom:20px;' + side + ':20px;z-index:2147483000;font:500 15px/1.3 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;display:flex;align-items:center;gap:10px;flex-direction:' + (left ? 'row' : 'row-reverse') + '}' +
    '.' + P + 'btn{width:60px;height:60px;border-radius:50%;border:0;cursor:pointer;background:' + color + ';box-shadow:0 10px 30px -8px rgba(40,35,25,.45);display:grid;place-items:center;padding:0;transition:transform .15s}' +
    '.' + P + 'btn:hover{transform:scale(1.06)}.' + P + 'btn:focus-visible{outline:3px solid ' + color + ';outline-offset:3px}' +
    '.' + P + 'label{background:#fffdf9;color:#2d2b27;border:1px solid #e8e1d5;border-radius:999px;padding:9px 14px;box-shadow:0 6px 20px -8px rgba(40,35,25,.3);cursor:pointer;white-space:nowrap}' +
    '.' + P + 'panel{position:fixed;bottom:92px;' + side + ':20px;z-index:2147483001;width:380px;height:min(620px,calc(100vh - 120px));border-radius:22px;overflow:hidden;background:#fffdf9;box-shadow:0 30px 70px -20px rgba(40,35,25,.45),0 0 0 1px rgba(40,35,25,.08);display:none}' +
    '.' + P + 'panel.' + P + 'on{display:block}' +
    '.' + P + 'panel iframe{border:0;width:100%;height:100%;display:block}' +
    '.' + P + 'close{position:absolute;top:12px;right:12px;width:36px;height:36px;border-radius:50%;border:0;cursor:pointer;background:rgba(45,43,39,.08);color:#2d2b27;font-size:22px;line-height:36px;padding:0}' +
    '@media (max-width:520px){.' + P + 'panel{inset:0;width:auto;height:auto;border-radius:0;bottom:0}.' + P + 'label{display:none}}' +
    '@media (prefers-reduced-motion:no-preference){.' + P + 'panel.' + P + 'on{animation:' + P + 'in .2s ease-out}@keyframes ' + P + 'in{from{opacity:0;transform:translateY(12px)}}}';
  var style = document.createElement('style');
  style.textContent = css;
  document.head.appendChild(style);

  var wrap = document.createElement('div');
  wrap.className = P + 'wrap';
  var btn = document.createElement('button');
  btn.className = P + 'btn';
  btn.type = 'button';
  btn.setAttribute('aria-label', 'Chat with us');
  btn.setAttribute('aria-expanded', 'false');
  var ICON_CHAT = '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/></svg>';
  var ICON_X = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18"/></svg>';
  btn.innerHTML = ICON_CHAT;
  wrap.appendChild(btn);
  var tag = null;
  if (label) {
    tag = document.createElement('span');
    tag.className = P + 'label';
    tag.textContent = label;
    tag.addEventListener('click', function () { toggle(true); });
    wrap.appendChild(tag);
  }

  var panel = document.createElement('div');
  panel.className = P + 'panel';
  panel.setAttribute('role', 'dialog');
  panel.setAttribute('aria-label', 'Chat with us');
  var close = document.createElement('button');
  close.className = P + 'close';
  close.type = 'button';
  close.setAttribute('aria-label', 'Close chat');
  close.textContent = '\u00d7';
  close.addEventListener('click', function () { toggle(false); });
  var frame = null;

  function toggle(open) {
    if (open && !frame) {  // load the chat only when someone opens it
      frame = document.createElement('iframe');
      frame.title = 'Chat with us';
      frame.src = origin + '/chat?embed=1&utm_source=website&utm_medium=chat_widget&utm_campaign=' + encodeURIComponent(location.hostname || 'site');
      panel.appendChild(frame);
      panel.appendChild(close);
    }
    panel.classList.toggle(P + 'on', open);
    btn.innerHTML = open ? ICON_X : ICON_CHAT;
    btn.setAttribute('aria-expanded', String(open));
    if (tag) tag.style.display = open ? 'none' : '';
    if (open) { try { sessionStorage.setItem('hsw-opened', '1'); } catch (e) {} }
  }
  btn.addEventListener('click', function () { toggle(!panel.classList.contains(P + 'on')); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') toggle(false); });

  // Let the host site's own analytics count a lead from the chat.
  window.addEventListener('message', function (e) {
    if (e.origin !== origin || !e.data || e.data.type !== 'homestate:lead') return;
    if (window.gtag) window.gtag('event', 'generate_lead', {method: 'chat_widget'});
    if (window.fbq) window.fbq('track', 'Lead');
    if (window.dataLayer) window.dataLayer.push({event: 'homestate_lead', lead: e.data.lead});
  });

  function mount() {
    document.body.appendChild(panel);
    document.body.appendChild(wrap);
    if (openAfter > 0) {
      var seen = false;
      try { seen = !!sessionStorage.getItem('hsw-opened'); } catch (e) {}
      if (!seen) setTimeout(function () { if (!panel.classList.contains(P + 'on')) toggle(true); }, openAfter * 1000);
    }
  }
  if (document.body) mount(); else document.addEventListener('DOMContentLoaded', mount);
})();
