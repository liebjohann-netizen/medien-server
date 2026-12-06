(async () => {
  // YouTube erzwingt Trusted Types → kein innerHTML, alles per createElement.
  const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };

  const { seen = [] } = await chrome.storage.local.get('seen');
  const done = new Set(seen);           // schon geswiped → kommt nie wieder
  const queue = [];
  let current = null;

  // Nur Video-IDs aus Links ziehen (Shorts haben /shorts/ und fallen raus); Titel holt oEmbed, das ist stabiler als YouTubes DOM.
  function scan() {
    for (const a of document.querySelectorAll('a[href*="/watch?v="]')) {
      const id = new URL(a.href).searchParams.get('v');
      if (id && !done.has(id) && !queue.includes(id) && id !== current) queue.push(id);
    }
  }

  const media = el('div', { id: 'ys-media' });
  const title = el('div', { id: 'ys-title' });
  const channel = el('div', { id: 'ys-channel' });
  const stamp = el('div', { id: 'ys-stamp' });
  const card = el('div', { id: 'ys-card' }, media, el('div', { id: 'ys-info' }, title, channel));
  const msg = el('div', { id: 'ys-msg', role: 'status' });
  const nope = el('button', { className: 'ys-btn', textContent: '✕', title: 'Weg (←)', ariaLabel: 'Überspringen' });
  const like = el('button', { className: 'ys-btn', textContent: '♥', title: 'Runterladen (→)', ariaLabel: 'Runterladen' });
  // Genre-Suche: lädt YouTubes Suchergebnisse, der Swipe-Modus geht dort direkt weiter
  const search = el('input', { id: 'ys-search', type: 'search', placeholder: 'Thema suchen, z. B. Geschichte Doku …', ariaLabel: 'Thema suchen',
    value: new URLSearchParams(location.search).get('search_query') || '' });
  search.onkeydown = e => { if (e.key === 'Enter' && search.value.trim()) location.href = '/results?search_query=' + encodeURIComponent(search.value.trim()); };
  const close = el('button', { id: 'ys-close', textContent: '×', title: 'Schließen (Esc)', ariaLabel: 'Schließen' });
  const overlay = el('div', { id: 'ys-overlay', hidden: true }, search, close, stamp, card, el('div', { className: 'ys-row' }, nope, like), msg);
  const open = el('button', { id: 'ys-open', textContent: '▶ Swipe' });
  document.body.append(overlay, open);

  async function next() {
    scan();
    if (queue.length < 5) window.scrollTo(0, document.documentElement.scrollHeight); // lädt mehr Empfehlungen nach
    current = queue.shift() || null;
    card.style.transform = '';
    stamp.style.opacity = 0;
    if (!current) {
      title.textContent = 'Lade mehr Videos …'; channel.textContent = ''; media.replaceChildren();
      media.style.backgroundImage = '';
      return setTimeout(() => !overlay.hidden && !current && next(), 1500);
    }
    const id = current;
    media.style.backgroundImage = `url(https://i.ytimg.com/vi/${id}/hqdefault.jpg)`;
    const play = el('button', { className: 'ys-play', textContent: '▶', ariaLabel: 'Vorschau abspielen' });
    play.onclick = e => { e.stopPropagation(); media.replaceChildren(el('iframe', { src: `https://www.youtube.com/embed/${id}?autoplay=1`, allow: 'autoplay; fullscreen' })); };
    play.onpointerdown = e => e.stopPropagation();
    media.replaceChildren(play);
    title.textContent = '…'; channel.textContent = '';
    try {
      const o = await (await fetch(`/oembed?format=json&url=https://www.youtube.com/watch?v=${id}`)).json();
      if (current === id) { title.textContent = o.title; channel.textContent = o.author_name; }
    } catch { if (current === id) title.textContent = id; }
  }

  async function decide(keep) {
    if (!current) return;
    const id = current;
    done.add(id);
    chrome.storage.local.set({ seen: [...done].slice(-5000) });
    card.style.transform = `translateX(${keep ? 150 : -150}vw) rotate(${keep ? 30 : -30}deg)`;
    current = null;
    setTimeout(next, 250);
    if (keep) {
      msg.textContent = 'Wird runtergeladen …';
      const r = await chrome.runtime.sendMessage({ url: `https://www.youtube.com/watch?v=${id}` });
      msg.textContent = r.status === 'ok' ? '✓ Ab in Jellyfin' : '⚠ ' + (r.msg || 'Fehler');
    } else msg.textContent = '';
  }

  // Ziehen mit Maus/Finger
  let startX = null;
  card.onpointerdown = e => { startX = e.clientX; card.setPointerCapture(e.pointerId); card.classList.add('dragging'); };
  card.onpointermove = e => {
    if (startX === null) return;
    const dx = e.clientX - startX;
    card.style.transform = `translateX(${dx}px) rotate(${dx / 20}deg)`;
    Object.assign(stamp.style, dx > 0
      ? { opacity: Math.min(dx / 120, 1), color: '#2ba640', left: '', right: '20%' }
      : { opacity: Math.min(-dx / 120, 1), color: '#ff4e45', right: '', left: '20%' });
    stamp.textContent = dx > 0 ? 'LADEN' : 'NÖ';
  };
  card.onpointerup = card.onpointercancel = e => {
    if (startX === null) return;
    const dx = e.clientX - startX;
    startX = null; card.classList.remove('dragging');
    if (Math.abs(dx) > 120) decide(dx > 0); else { card.style.transform = ''; stamp.style.opacity = 0; }
  };

  nope.onclick = () => decide(false);
  like.onclick = () => decide(true);
  const show = on => { overlay.hidden = !on; open.hidden = on; if (on && !current) next(); if (!on && current) { queue.unshift(current); current = null; media.replaceChildren(); } };
  close.onclick = () => show(false);
  open.onclick = () => show(true);
  document.addEventListener('keydown', e => {
    if (overlay.hidden || e.target === search) return;
    if (e.key === 'ArrowRight') decide(true);
    else if (e.key === 'ArrowLeft') decide(false);
    else if (e.key === 'Escape') show(false);
    else return;
    e.preventDefault(); e.stopPropagation();
  }, true);

  if (['/', '/results'].includes(location.pathname)) setTimeout(() => show(true), 1500); // Startseite/Suche → direkt Swipe-Modus
})();
