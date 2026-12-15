/*
 * Liquid transition: login -> menu.
 *
 * - On a page with <form data-liquid-submit>, submitting fills the screen with a
 *   green wave rising from the bottom, then really submits the form. Used by login
 *   and by logout (user menu); the attribute's value is the label shown.
 * - The next page that loads this script (home on success) starts covered and
 *   drains the liquid away.
 * - <form data-liquid-check> (login) is first POSTed with fetch: a wrong password
 *   shows the error at once, without any liquid; only a redirect (= signed in)
 *   fills the screen and then opens the redirect target. The form gets a
 *   "liquid:retry" event so its own script can reset the button.
 *
 * Load it in <head> (sync) so the cover is painted before the first frame.
 */
(function () {
  'use strict';
  // Loaded both in <head> and by the user menu include on some pages: run once.
  if (window.__f88LiquidTransition) return;
  window.__f88LiquidTransition = true;

  var FLAG = 'f88:liquid-reveal';
  var COLORS = ['#7fd3a6', '#00A651', '#00844a']; // back -> front
  var reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var root = document.documentElement;

  function readFlag() {
    try { return sessionStorage.getItem(FLAG) === '1'; } catch (e) { return false; }
  }
  function setFlag(on) {
    try { on ? sessionStorage.setItem(FLAG, '1') : sessionStorage.removeItem(FLAG); } catch (e) { /* private mode */ }
  }

  var shouldReveal = readFlag() && !reduceMotion;
  setFlag(false);

  // Paint a solid cover immediately so the page never flashes before the drain.
  var style = document.createElement('style');
  style.textContent =
    'html.lt-cover::after{content:"";position:fixed;inset:0;z-index:2147483646;background:' + COLORS[2] + ';}' +
    '.lt-layer{position:fixed;inset:0;z-index:2147483647;pointer-events:none;}' +
    '.lt-layer svg{width:100%;height:100%;display:block;}' +
    '.lt-label{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);color:#fff;' +
    'font:600 15px/1.4 "Be Vietnam Pro",Inter,"Segoe UI",Roboto,Arial,sans-serif;letter-spacing:.02em;opacity:0;transition:opacity .25s ease;' +
    'display:flex;flex-direction:column;align-items:center;gap:14px;}' +
    '.lt-label.show{opacity:1;}' +
    '.lt-dots{display:flex;gap:6px;}' +
    '.lt-dots i{width:8px;height:8px;border-radius:50%;background:#fff;animation:lt-bounce 1s infinite ease-in-out;}' +
    '.lt-dots i:nth-child(2){animation-delay:.15s}.lt-dots i:nth-child(3){animation-delay:.3s}' +
    '@keyframes lt-bounce{0%,80%,100%{transform:translateY(0);opacity:.5}40%{transform:translateY(-7px);opacity:1}}' +
    'html.lt-stagger [data-liquid-stagger]>*{animation:lt-rise .55s cubic-bezier(.2,.8,.2,1) both;}' +
    '@keyframes lt-rise{from{opacity:0;transform:translateY(18px) scale(.98)}to{opacity:1;transform:none}}';
  (document.head || root).appendChild(style);
  if (shouldReveal) root.classList.add('lt-cover');

  function easeInOut(t) { return t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; }

  function buildLayer(text) {
    var NS = 'http://www.w3.org/2000/svg';
    var wrap = document.createElement('div');
    wrap.className = 'lt-layer';
    var svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('preserveAspectRatio', 'none');
    var paths = COLORS.map(function (c) {
      var p = document.createElementNS(NS, 'path');
      p.setAttribute('fill', c);
      svg.appendChild(p);
      return p;
    });
    wrap.appendChild(svg);
    var label = document.createElement('div');
    label.className = 'lt-label';
    label.innerHTML = '<div class="lt-dots"><i></i><i></i><i></i></div><span></span>';
    label.querySelector('span').textContent = text || 'Đang đăng nhập…';
    wrap.appendChild(label);
    document.body.appendChild(wrap);
    return { wrap: wrap, svg: svg, paths: paths, label: label };
  }

  // Wave path whose surface sits at `level` (0 = top of screen, 1 = bottom).
  // The liquid is everything below the surface.
  function wavePath(w, h, level, amp, phase) {
    var y0 = level * h;
    var steps = 24;
    var d = 'M0 ' + (h + 2);
    for (var i = 0; i <= steps; i++) {
      var x = (i / steps) * w;
      var k = i / steps * Math.PI * 2;
      var y = y0 + amp * (Math.sin(k * 1.2 + phase) * .65 + Math.sin(k * 2.7 - phase * 1.4) * .35);
      d += ' L' + x.toFixed(1) + ' ' + y.toFixed(1);
    }
    return d + ' L' + w + ' ' + (h + 2) + ' Z';
  }

  // direction "fill": surface goes bottom -> above top. "drain": top -> below bottom.
  function animate(layer, direction, duration, done) {
    var w = window.innerWidth, h = window.innerHeight;
    layer.svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
    var amp = Math.min(70, h * .08);
    var lag = .14; // each layer trails the previous one
    var start = null;

    function frame(now) {
      if (start === null) start = now;
      var t = Math.min(1, (now - start) / duration);
      layer.paths.forEach(function (p, i) {
        // fill: back layer leads; drain: front layer (index 2) leaves last
        var order = direction === 'fill' ? i : (layer.paths.length - 1 - i);
        var lt = Math.max(0, Math.min(1, (t - order * lag) / (1 - lag * (layer.paths.length - 1))));
        var e = easeInOut(lt);
        var a = amp * Math.sin(Math.PI * lt); // calm at start/end, wavy mid-way
        var over = amp / h + .02;
        var level = direction === 'fill' ? (1 + over) - e * (1 + 2 * over) : -over + e * (1 + 2 * over);
        p.setAttribute('d', wavePath(w, h, level, a, now / 260 + i * 1.7));
      });
      if (t < 1) requestAnimationFrame(frame); else if (done) done();
    }
    requestAnimationFrame(frame);
  }

  function reveal() {
    var layer = buildLayer();
    var w = window.innerWidth, h = window.innerHeight;
    layer.svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
    layer.paths.forEach(function (p) { p.setAttribute('d', wavePath(w, h, -.1, 0, 0)); });
    root.classList.remove('lt-cover');
    root.classList.add('lt-stagger');
    requestAnimationFrame(function () {
      document.querySelectorAll('[data-liquid-stagger]').forEach(function (group) {
        Array.prototype.forEach.call(group.children, function (el, i) {
          el.style.animationDelay = (380 + i * 70) + 'ms';
        });
      });
      // [data-liquid-pop]: pops as the draining surface passes it (top first), small left->right offset.
      var vh = window.innerHeight || 1, vw = window.innerWidth || 1;
      document.querySelectorAll('[data-liquid-pop]').forEach(function (el) {
        var r = el.getBoundingClientRect();
        var y = Math.max(0, Math.min(1, r.top / vh));
        el.style.animationDelay = Math.round(300 + y * 650 + (r.left / vw) * 160) + 'ms';
      });
      animate(layer, 'drain', 950, function () { layer.wrap.remove(); });
      setTimeout(function () {
        root.classList.remove('lt-stagger');
        document.querySelectorAll('[data-liquid-pop]').forEach(function (el) { el.style.animationDelay = ''; });
      }, 2600);
    });
  }

  // Fill the screen, then run `go` (also after 1.5 s, whatever the animation does).
  function fillThen(form, go) {
    setFlag(true);
    // data-liquid-submit="Đang đăng xuất…" sets the label; empty keeps the default.
    var layer = buildLayer(form.getAttribute('data-liquid-submit'));
    var done = false;
    var once = function () { if (!done) { done = true; go(); } };
    animate(layer, 'fill', 750, function () {
      layer.label.classList.add('show');
      once();
    });
    setTimeout(once, 1500); // never hold the login hostage to an animation
  }

  // Put the response's alerts ([role="alert"]) into the live form, at the same place.
  function swapAlerts(form, fresh) {
    form.querySelectorAll('[role="alert"]').forEach(function (el) { el.remove(); });
    var kept = Array.prototype.slice.call(form.children);
    var index = 0;
    Array.prototype.forEach.call(fresh.children, function (el) {
      if (el.getAttribute('role') === 'alert') {
        form.insertBefore(document.importNode(el, true), kept[index] || null);
      } else {
        index++;
      }
    });
    var token = fresh.querySelector('input[name="csrfmiddlewaretoken"]');
    var live = form.querySelector('input[name="csrfmiddlewaretoken"]');
    if (token && live) live.value = token.value;
  }

  function checkThenFill(form) {
    var nativeSubmit = function () { setFlag(false); form.submit(); };
    var action = new URL(form.action, location.href);
    fetch(action.href, {
      method: 'POST',
      body: new FormData(form),
      credentials: 'same-origin',
      headers: { 'X-Requested-With': 'fetch' }
    }).then(function (res) {
      var target = new URL(res.url, location.href);
      if (res.ok && res.redirected && target.pathname !== action.pathname) {
        fillThen(form, function () { location.assign(target.href); });
        return;
      }
      if (res.status !== 200) { nativeSubmit(); return; } // 403/500…: let the browser show it
      return res.text().then(function (html) {
        var doc = new DOMParser().parseFromString(html, 'text/html');
        var fresh = form.className && doc.querySelector('form.' + form.className.trim().split(/\s+/).join('.'));
        if (!fresh) { nativeSubmit(); return; }
        swapAlerts(form, fresh);
        delete form.dataset.liquidBusy;
        form.dispatchEvent(new CustomEvent('liquid:retry'));
      });
    }).catch(nativeSubmit);
  }

  function bindForms() {
    document.querySelectorAll('form[data-liquid-submit]').forEach(function (form) {
      form.addEventListener('submit', function (event) {
        if (reduceMotion || form.dataset.liquidBusy) return;
        event.preventDefault();
        form.dataset.liquidBusy = '1';
        if (form.hasAttribute('data-liquid-check') && window.fetch && window.DOMParser) {
          checkThenFill(form);
          return;
        }
        fillThen(form, function () { form.submit(); });
      });
    });
  }

  // Coming back via the browser's back button would show the filled cover forever.
  window.addEventListener('pageshow', function (e) {
    if (!e.persisted) return;
    document.querySelectorAll('.lt-layer').forEach(function (el) { el.remove(); });
    document.querySelectorAll('form[data-liquid-busy]').forEach(function (f) { delete f.dataset.liquidBusy; });
  });

  function init() {
    bindForms();
    if (shouldReveal) reveal();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
