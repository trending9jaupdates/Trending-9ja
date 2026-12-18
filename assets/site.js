(function () {
  // ---- freshness: hide anything older than 7 days (in the visitor's browser) ----
  var MAXD = 7, now = new Date();
  function age(s) { var p = s.split('-'); return (Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) - Date.UTC(+p[0], +p[1] - 1, +p[2])) / 864e5; }
  document.querySelectorAll('.post-card[data-date]').forEach(function (c) { if (age(c.dataset.date) > MAXD) c.style.display = 'none'; });
  document.querySelectorAll('.posts-grid').forEach(function (g) {
    var vis = [].some.call(g.children, function (c) { return c.style.display !== 'none'; });
    var em = g.parentNode.querySelector('.empty'); if (em && !vis) em.hidden = false;
  });
  var art = document.querySelector('.article-layout[data-date]');
  if (art && age(art.dataset.date) > MAXD) document.querySelector('.stale-note').hidden = false;


  // ---- FEATURED POST (config.js > FEATURED) ----
  (function () {
    var F = window.FEATURED;
    if (!F || !F.live) return;
    var inNews = location.pathname.indexOf('/news/') > -1, base = inNews ? '../' : '';
    var href = base + (inNews ? '' : 'news/') + F.slug + '.html';
    var img = F.image || (F.youtubeId ? 'https://img.youtube.com/vi/' + F.youtubeId + '/hqdefault.jpg' : '');
    var fb = "this.onerror=null;this.src='data:image/svg+xml;utf8,<svg xmlns=%22http://www.w3.org/2000/svg%22 width=%22800%22 height=%22400%22><rect width=%22100%25%22 height=%22100%25%22 fill=%22%23008751%22/><text x=%2250%25%22 y=%2250%25%22 fill=%22white%22 font-family=%22sans-serif%22 font-size=%2236%22 text-anchor=%22middle%22>Trending9ja</text></svg>'";
    function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
    function card(cls) {
      return '<article class="post-card featured-card ' + cls + '"><a class="card-link" href="' + href + '" aria-label="' + esc(F.title) + '"></a>' +
        (img ? '<img src="' + esc(img) + '" alt="' + esc(F.title) + '" loading="lazy" referrerpolicy="no-referrer" onerror="' + fb + '">' : '') +
        '<div class="post-content"><span class="feat-badge"><i class="fas fa-star"></i> ' + esc(F.label) + '</span><span class="category-tag">' + esc(F.category) + '</span>' +
        '<h3>' + esc(F.title) + '</h3><p>' + esc(F.summary) + '</p><span class="read-more">Listen now →</span></div></article>';
    }
    // home: first card in Latest Buzz
    var grid = document.querySelector('.posts-main .posts-grid');
    if (grid && !inNews && document.getElementById('latest')) grid.insertAdjacentHTML('afterbegin', card('feat-home'));
    // story pages: right after the ESN advert in the sidebar
    var side = document.querySelector('.side-col');
    if (side && inNews && location.pathname.indexOf(F.slug) === -1) side.insertAdjacentHTML('afterbegin', card('feat-side'));
    // featured story page body
    var body = document.getElementById('featuredBody');
    if (body) {
      document.title = F.title + ' | Trending9ja';
      document.getElementById('featTitle').textContent = F.title;
      document.getElementById('featMeta').textContent = 'By Trending9ja Staff • ' + new Date(F.date + 'T00:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' });
      var h = '';
      if (img) h += '<img src="' + esc(img) + '" alt="' + esc(F.title) + '" referrerpolicy="no-referrer" onerror="' + fb + '">' + (F.imageCredit ? '<p class="credit">' + esc(F.imageCredit) + '</p>' : '');
      (F.paragraphs || []).forEach(function (p) { h += '<p>' + esc(p) + '</p>'; });
      if ((F.links || []).length) {
        h += '<div class="listen-box"><h3>Listen to ' + esc(F.title) + '</h3>';
        F.links.forEach(function (l) { if (l.url) h += '<a class="listen-btn" href="' + esc(l.url) + '" target="_blank" rel="noopener"><i class="fab ' + esc(l.icon || 'fa-music') + '"></i> ' + esc(l.name) + '</a>'; });
        h += '</div>';
      }
      if (F.creator && F.creator.instagram) h += '<a class="follow-btn" href="' + esc(F.creator.instagram) + '" target="_blank" rel="noopener"><i class="fab fa-instagram"></i> Follow ' + esc(F.creator.name) + ' on Instagram</a>';
      body.innerHTML = h;
    }
  })();

  // ---- Home page: Latest Buzz shows only the newest day's stories ----
  (function () {
    var g = document.querySelector('#latest .posts-main .posts-grid'); if (!g) return;
    var cs = [].slice.call(g.querySelectorAll(':scope > .post-card[data-date]'));
    var top = cs.reduce(function (m, c) { return c.dataset.date > m ? c.dataset.date : m; }, '');
    cs.forEach(function (c) { if (c.dataset.date < top) c.style.display = 'none'; });
  })();

  // ---- Monetag (bot-managed) ----
  (function () {
    var M = window.MONETAG_CONFIG || {};
    if (!M.enabled) return;
    var path = location.pathname;
    if (/(^|\/)(about|contact|privacy|terms)\.html$/.test(path)) return;      // no ads on the policy pages
    var inNews = path.indexOf('/news/') >= 0;
    var isHome = path === '/' || /(^|\/)index\.html$/.test(path) || /\/Trending-9ja\/?$/.test(path);
    var art = document.getElementsByClassName('full-post')[0];
    if (inNews) {
      if (!art) return;
      var words = (art.textContent || '').replace(/\s+/g, ' ').trim().split(' ').length;
      if (words < (M.minWords || 150)) return;                                  // thin pages get no ads
    }
    var S = M.sponsored || {}, L = M.layout || {};
    var texts = (S.texts && S.texts.length) ? S.texts : [S.text || 'Learn more'], tix = 0;
    function nextText() { return texts[(tix++) % texts.length]; }
    function urlFor(slot) { return (S.urls && S.urls[slot]) || S.url; }
    function has(e, re) { return re.test((e && e.className) || ''); }
    function mk(tag, cls, text) { var e = document.createElement(tag); e.className = cls; if (text) e.textContent = text; return e; }
    function link(slot, cls) {
      var a = mk('a', cls, nextText()); a.href = urlFor(slot); a.target = '_blank'; a.rel = 'sponsored nofollow noopener'; return a;
    }
    function strip(slot) { var d = mk('div', 'ad-strip'); d.appendChild(mk('span', 'ad-label', S.label || 'Sponsored')); d.appendChild(link(slot, 'ad-link')); return d; }
    function box(slot, extra) {
      var d = mk('div', 'ad-box' + (extra ? ' ' + extra : '')); d.appendChild(mk('span', 'ad-label', S.label || 'Sponsored'));
      d.appendChild(link(slot, 'ad-link')); d.appendChild(mk('span', 'ad-go', 'Learn more \u2192')); return d;
    }
    function line(slot) {
      var d = mk('div', 'sponsor-line'); d.appendChild(mk('span', '', S.label || 'Sponsored')); d.appendChild(link(slot, '')); return d;
    }
    function feedCard() {
      var c = mk('article', 'post-card sponsored-card');
      var a = mk('a', 'card-link'); a.href = urlFor('feed'); a.target = '_blank'; a.rel = 'sponsored nofollow noopener'; a.setAttribute('aria-label', S.label || 'Sponsored');
      var b = mk('div', 'post-content'); b.appendChild(mk('span', 'category-tag', S.label || 'Sponsored'));
      c.appendChild(a); c.appendChild(mk('div', 'ph sp-ph', nextText())); c.appendChild(b); return c;
    }
    function after(node, el) { if (node && node.parentNode) node.parentNode.insertBefore(el, node.nextSibling); }
    function skip(p) {
      for (var e = p; e && e !== art; e = e.parentNode) {
        if (has(e, /(^|\s)(prev-box|listen-box|share|update-box|nl-box|signup-box|related|sources|credit|meta)(\s|$)/)) return true;
      }
      return false;
    }
    if (S.url) {
      var hdr = document.getElementsByTagName('header')[0];
      if (L.topStrip) after(hdr, strip('top'));
      if (inNews) {
        var ps = [].filter.call(art.getElementsByTagName('p'), function (p) { return !skip(p); });
        var marks = Array.isArray(L.inArticleAfter) ? L.inArticleAfter : [3], seen = {}, targets = [];
        marks.forEach(function (n) { var p = ps[Math.min(n, ps.length) - 1]; if (p && !seen[n]) { seen[n] = 1; targets.push(p); } });
        if (L.afterStory && ps.length > 5) targets.push(ps[ps.length - 1]);
        targets.forEach(function (p, i) { after(p, line(i === targets.length - 1 && L.afterStory ? 'end' : 'article' + i)); });
        var rel = document.getElementsByClassName('related-wrap')[0];
        if (L.beforeRelated && rel && rel.parentNode) rel.parentNode.insertBefore(box('related', 'ad-wide'), rel);
      }
      var side = document.getElementsByClassName('side-col')[0];
      if (side && L.sidebar > 0) {
        side.insertBefore(box('side1', 'ad-sticky'), side.firstChild);
        if (L.sidebar > 1) side.appendChild(box('side2'));
      }
      if (!inNews) {
        var grids = document.getElementsByClassName('posts-grid');
        var shown = grids[0] ? [].filter.call(grids[0].children, function (c) { return has(c, /(^|\s)post-card(\s|$)/) && c.style.display !== 'none'; }) : [];
        if (L.homeBannerAfterCards > 0 && shown.length >= L.homeBannerAfterCards) after(shown[L.homeBannerAfterCards - 1], box('home', 'ad-wide'));
        var placed = 0, max = L.feedMax || 2;
        for (var g = 0; g < grids.length && L.feedEvery > 0 && placed < max; g++) {
          var cards = [].filter.call(grids[g].children, function (c) { return has(c, /(^|\s)post-card(\s|$)/) && c.style.display !== 'none'; });
          for (var i = L.feedEvery - 1; i < cards.length && placed < max; i += L.feedEvery) { after(cards[i], feedCard()); placed++; }
        }
      }
      var ft = document.getElementsByTagName('footer')[0];
      if (L.footerStrip && ft && ft.parentNode) ft.parentNode.insertBefore(strip('footer'), ft);
      var closed = false; try { closed = !!sessionStorage.getItem('adAnchorClosed'); } catch (e) { /* private mode */ }
      if (L.mobileAnchor && !closed && (window.innerWidth || 1024) <= 700 && document.body) {
        var an = mk('div', 'ad-anchor'); an.appendChild(mk('span', 'ad-label', S.label || 'Sponsored')); an.appendChild(link('anchor', 'ad-link'));
        var x = mk('button', 'ad-close', '\u00d7'); x.setAttribute('aria-label', 'Close');
        x.onclick = function () { if (an.parentNode) an.parentNode.removeChild(an); document.body.style.paddingBottom = ''; try { sessionStorage.setItem('adAnchorClosed', '1'); } catch (e) { /* ignore */ } };
        an.appendChild(x); document.body.appendChild(an); document.body.style.paddingBottom = '64px';
      }
    }
    (M.zones || []).forEach(function (z) {
      if (!z || !z.zone || !z.src) return;
      var on = z.on || 'story_open';
      if (on === 'story_open' && !inNews) return;
      if (on === 'home' && !isHome) return;
      var sc = document.createElement('script'); sc.dataset.zone = z.zone; sc.src = z.src; sc.async = true;
      (document.body || document.documentElement).appendChild(sc);
    });
  })();
  // ---- end Monetag ----

  // ---- Floating header (theme, bot-managed) ----
  (function () {
    var HIDE = true, UP = true;
    var h = document.getElementsByTagName('header')[0];
    if (!h) return;
    var lastY = window.pageYOffset || 0, ticking = false, upDist = 0;
    function show() { h.className = h.className.replace(/\s*hdr-hidden/g, ''); }
    function hide() { if (!/hdr-hidden/.test(h.className)) h.className += ' hdr-hidden'; }
    function step() {
      ticking = false;
      var y = window.pageYOffset || (document.documentElement && document.documentElement.scrollTop) || 0, dy = y - lastY;
      lastY = y;
      if (y < 80) { show(); upDist = 0; return; }
      if (dy > 4) { upDist = 0; hide(); }
      else if (dy < -4 && UP) { upDist += -dy; if (upDist > 60) show(); }
    }
    if (HIDE) window.addEventListener('scroll', function () {
      if (!ticking) { ticking = true; (window.requestAnimationFrame || window.setTimeout)(step); }
    }, { passive: true });
    h.addEventListener('focusin', show);
    try {
      if (window.matchMedia && window.matchMedia('(pointer: fine)').matches && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        h.addEventListener('mousemove', function (e) {
          var r = h.getBoundingClientRect(), x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
          h.style.setProperty('--ry', (x * 4).toFixed(2) + 'deg'); h.style.setProperty('--rx', (-y * 5).toFixed(2) + 'deg');
        });
        h.addEventListener('mouseleave', function () { h.style.setProperty('--rx', '0deg'); h.style.setProperty('--ry', '0deg'); });
      }
    } catch (e) { /* no tilt */ }
  })();
  // ---- end Floating header ----
  // ---- Popup ad (bot-managed) ----
  (function () {
    var P = {"campaign": "wondaluxe-1", "image": "/assets/wondaluxe-ad.jpg", "url": "https://wondaluxe.com.ng/?utm_source=trending9ja&utm_medium=popup&utm_campaign=wondaluxe-1", "alt": "Wonda Luxe - hair, beauty, fragrance and body care. Order on WhatsApp 08064674290", "label": "Sponsored", "delaySeconds": 8, "everyHours": 12.0, "pages": ["home", "story"], "minWords": 150};
    if (!P || !P.image || !P.url) return;
    var path = location.pathname;
    if (/(^|\/)(about|contact|privacy|terms)\.html$/.test(path)) return;      // never on the policy pages
    var inNews = path.indexOf('/news/') >= 0;
    var home = path === '/' || /(^|\/)index\.html$/.test(path) || /\/Trending-9ja\/?$/.test(path);
    var kind = inNews ? 'story' : (home ? 'home' : 'category');
    if ((P.pages || []).indexOf(kind) < 0) return;
    if (inNews) {
      var art = document.getElementsByClassName('full-post')[0];
      if (!art) return;
      var words = (art.textContent || '').replace(/\s+/g, ' ').trim().split(' ').length;
      if (words < (P.minWords || 150)) return;                                  // thin pages get no ads
    }
    var key = 'popup_' + P.campaign, now = Date.now();
    try {
      var last = parseInt(localStorage.getItem(key) || '0', 10);
      if (last && now - last < (P.everyHours || 12) * 3600000) return;          // once per visitor per period
    } catch (e) { /* storage blocked: still show, but only once per page */ }
    function mk(tag, cls, text) { var e = document.createElement(tag); e.className = cls; if (text) e.textContent = text; return e; }
    function open() {
      if (document.getElementById('t9-popup') || !document.body) return;
      var ov = mk('div', 't9-popup'); ov.id = 't9-popup'; ov.setAttribute('role', 'dialog'); ov.setAttribute('aria-modal', 'true');
      ov.setAttribute('aria-label', (P.label || 'Sponsored') + ': ' + (P.alt || ''));
      var card = mk('div', 't9-popup-card'), tag = mk('span', 't9-popup-tag', P.label || 'Sponsored');
      var x = mk('button', 't9-popup-close', '\u00d7'); x.setAttribute('aria-label', 'Close advert');
      var a = document.createElement('a'); a.href = P.url; a.target = '_blank'; a.rel = 'sponsored nofollow noopener';
      var img = document.createElement('img'); img.src = P.image; img.alt = P.alt || ''; a.appendChild(img);
      card.appendChild(tag); card.appendChild(x); card.appendChild(a); ov.appendChild(card); document.body.appendChild(ov);
      document.body.className += ' t9-popup-open';
      function onKey(e) { if (e.key === 'Escape' || e.keyCode === 27) close(); }
      function close() {
        if (ov.parentNode) ov.parentNode.removeChild(ov);
        document.body.className = document.body.className.replace(/\s*t9-popup-open/g, '');
        document.removeEventListener('keydown', onKey);
      }
      x.onclick = close;
      ov.onclick = function (e) { if (e.target === ov) close(); };
      a.onclick = function () { setTimeout(close, 300); };
      document.addEventListener('keydown', onKey);
      try { x.focus(); } catch (e) { /* ignore */ }
      try { localStorage.setItem(key, String(now)); } catch (e) { /* ignore */ }
    }
    setTimeout(open, (P.delaySeconds || 8) * 1000);
  })();
  // ---- end Popup ad ----
  // ---- cookie notice ----
  var bar = document.getElementById('cookieBar'), K = 'cookieOk', done = false;
  try { done = localStorage.getItem(K) === '1'; } catch (e) {}
  if (!done) bar.style.display = 'flex';
  document.getElementById('cookieOk').addEventListener('click', function () { bar.style.display = 'none'; try { localStorage.setItem(K, '1'); } catch (e) {} });

  // ---- share buttons ----
  var u = encodeURIComponent(location.href), t = encodeURIComponent(document.title);
  document.querySelectorAll('.share a').forEach(function (a) {
    var s = a.dataset.s;
    if (s === 'wa') { a.href = 'https://wa.me/?text=' + t + '%20' + u; a.target = '_blank'; a.rel = 'noopener'; }
    else if (s === 'x') { a.href = 'https://twitter.com/intent/tweet?text=' + t + '&url=' + u; a.target = '_blank'; a.rel = 'noopener'; }
    else if (s === 'fb') { a.href = 'https://www.facebook.com/sharer/sharer.php?u=' + u; a.target = '_blank'; a.rel = 'noopener'; }
    else a.addEventListener('click', function (ev) {
      ev.preventDefault();
      if (navigator.clipboard) navigator.clipboard.writeText(location.href).then(function () { a.textContent = 'Link copied'; }, function () {});
    });
  });

  // ---- Newsletter sign-up boxes (config.js > NEWSLETTER_CONFIG) ----
  (function () {
    var N = window.NEWSLETTER_CONFIG || {};
    if (!N.action) return;
    var pl = N.placements || {};
    function box(extra) {
      var d = document.createElement('div');
      d.className = 'nl-box' + (extra ? ' ' + extra : '');
      var h = document.createElement('h3'); h.textContent = N.title || 'Subscribe to our newsletter';
      var p = document.createElement('p'); p.textContent = N.text || '';
      var f = document.createElement('form'); f.method = 'POST'; f.action = N.action;
      var i = document.createElement('input');
      i.type = 'email'; i.name = N.emailField || 'email'; i.required = true;
      i.placeholder = 'Your email address'; i.setAttribute('aria-label', 'Email address');
      var b = document.createElement('button'); b.type = 'submit'; b.textContent = N.button || 'Subscribe';
      var m = document.createElement('div'); m.className = 'nl-msg'; m.setAttribute('role', 'status');
      f.appendChild(i); f.appendChild(b);
      Object.keys(N.hidden || {}).forEach(function (k) { var x = document.createElement('input'); x.type = 'hidden'; x.name = k; x.value = N.hidden[k]; f.appendChild(x); });
      f.addEventListener('submit', function (e) {
        e.preventDefault();
        b.disabled = true; m.textContent = 'Subscribing...';
        fetch(N.action, { method: 'POST', body: new URLSearchParams(new FormData(f)), mode: 'no-cors' })
          .then(function () { f.style.display = 'none'; m.textContent = 'Thank you! Check your inbox to confirm your subscription.'; })
          .catch(function () { b.disabled = false; m.textContent = 'Something went wrong. Please try again.'; });
      });
      d.appendChild(h); d.appendChild(p); d.appendChild(f); d.appendChild(m);
      return d;
    }
    if (pl.feed) [].forEach.call(document.querySelectorAll('.posts-grid'), function (g) {
      var cards = g.querySelectorAll(':scope > .post-card');
      if (cards.length > 3) g.insertBefore(box('nl-feed'), cards[2].nextSibling);
    });
    var post = document.querySelector('.full-post');
    if (post && pl.inPost) {
      var ps = [].filter.call(post.querySelectorAll('p'), function (p) { return !/\b(meta|sources|credit)\b/.test(p.className) && !p.closest('.prev-box,.listen-box,.share,.update-box'); });
      var at = ps[Math.min(1, ps.length - 1)];
      if (at) at.parentNode.insertBefore(box(), at.nextSibling);
    }
    var ft = document.querySelector('footer');
    if (ft && pl.footer) ft.parentNode.insertBefore(box('nl-footer'), ft);
  })();

  // ---- AdSense slots (only when configured) ----
  var cfg = window.ADSENSE_CONFIG || {};
  if (!document.documentElement.classList.contains('ads-on')) return;
  document.querySelectorAll('.ad-slot').forEach(function (el) {
    var id = (cfg.slots || {})[el.dataset.slot];
    if (!id) { el.style.display = 'none'; return; }
    var ins = document.createElement('ins');
    ins.className = 'adsbygoogle'; ins.style.display = 'block';
    ins.setAttribute('data-ad-client', cfg.client); ins.setAttribute('data-ad-slot', id);
    ins.setAttribute('data-ad-format', 'auto'); ins.setAttribute('data-full-width-responsive', 'true');
    el.appendChild(ins);
    var pushed = false;
    function push() { if (pushed) return; pushed = true; try { (window.adsbygoogle = window.adsbygoogle || []).push({}); } catch (e) {} }
    if ('IntersectionObserver' in window) {
      var io = new IntersectionObserver(function (en) { en.forEach(function (x) { if (x.isIntersecting && el.offsetWidth > 0) { push(); io.disconnect(); } }); }, { rootMargin: '200px' });
      io.observe(el);
    } else push();
  });
})();
