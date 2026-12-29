import { buildIndex, byBarcode, byProduct, byText, canonical } from './match.js';

const $ = id => document.getElementById(id);
const FORMATS = ['ean_13', 'ean_8', 'upc_a', 'upc_e'];
const LIB = 'https://cdn.jsdelivr.net/npm/barcode-detector@3.2.6/dist/iife/ponyfill.js';
const LIB_HASH = 'sha256-PjMnuFjBw7RXuzDJyLbJJ2R9NNyfFeu/NqdJ85lbKWw=';
let data, ix, detector, stream, turn = 0;

// Text is always inserted as text, never as HTML.
function el(tag, props = {}, ...kids) {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...kids.filter(k => k != null));
  return n;
}
const niceDate = d => new Date(d.slice(0, 10) + 'T12:00').toLocaleDateString('en-CA', { year: 'numeric', month: 'short', day: 'numeric' });

// ---------- data ----------
async function load() {
  try {
    const res = await fetch('data/recalls.json');
    if (!res.ok) throw new Error(res.status);
    data = await res.json();
    ix = buildIndex(data.recalls);
    const old = Date.now() - Date.parse(data.built) > 7 * 864e5;
    $('status').textContent = `${data.recalls.length.toLocaleString('en-CA')} recalls, updated to ${niceDate(data.sourceDate)}` +
      (old ? '. This data is over a week old, so newer recalls will be missing.' : '');
    $('status').classList.toggle('bad', old);
    $('scan').disabled = $('photo').disabled = false;
  } catch {
    $('status').textContent = 'Recall data could not be loaded. Check your connection and reopen the app.';
    $('status').classList.add('bad');
  }
}

// ---------- barcode reading ----------
async function getDetector() {
  if (detector) return detector;
  if ('BarcodeDetector' in window) {
    const ok = await BarcodeDetector.getSupportedFormats().catch(() => []);
    if (FORMATS.every(f => ok.includes(f))) return (detector = new BarcodeDetector({ formats: FORMATS }));
  }
  if (!window.BarcodeDetectionAPI) {
    await new Promise((resolve, reject) => document.head.append(el('script', {
      src: LIB, integrity: LIB_HASH, crossOrigin: 'anonymous', onload: resolve, onerror: () => reject(new Error('library')),
    })));
  }
  return (detector = new window.BarcodeDetectionAPI.BarcodeDetector({ formats: FORMATS }));
}

function stopCamera() {
  stream?.getTracks().forEach(t => t.stop());
  stream = null;
  $('video').srcObject = null;
  if ($('camera').open) $('camera').close();
}

async function scan() {
  const me = ++turn;
  $('hint').textContent = 'Starting camera…';
  $('torch').hidden = true;
  $('camera').showModal();
  try {
    const [det, s] = await Promise.all([getDetector(), navigator.mediaDevices.getUserMedia({
      audio: false, video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } },
    }).then(s => {
      if (me !== turn) s.getTracks().forEach(t => t.stop());
      else stream = s;
      return s;
    })]);
    if (me !== turn) return;
    const track = s.getVideoTracks()[0];
    $('video').srcObject = s;
    await $('video').play();
    $('hint').textContent = 'Hold the barcode inside the frame';
    if (track.getCapabilities?.().torch) {
      let on = false;
      $('torch').hidden = false;
      $('torch').onclick = () => track.applyConstraints({ advanced: [{ torch: (on = !on) }] });
    }
    // Two identical reads in a row guard against a misread digit.
    let last = '';
    while (me === turn && stream) {
      const hits = await det.detect($('video')).catch(() => []);
      if (me !== turn) return;
      const hit = hits.find(h => canonical(h.rawValue, h.format).length);
      if (hit && hit.rawValue === last) {
        stopCamera();
        navigator.vibrate?.(60);
        return checkBarcode(hit.rawValue, hit.format);
      }
      if (hit) last = hit.rawValue;
      await new Promise(r => setTimeout(r, 120));
    }
  } catch (e) {
    if (me !== turn) return;
    stopCamera();
    const why = e.name === 'NotAllowedError' ? 'Camera access is blocked. Allow the camera for this site in your browser settings, or take a photo instead.'
      : e.message === 'library' ? 'The barcode reader could not load. Check your connection and try again.'
      : 'The camera could not start. Try taking a photo of the barcode instead.';
    show(verdict('', 'Can’t scan right now', why));
  }
}

async function readPhoto(file) {
  turn++;
  show(verdict('', 'Reading photo…'));
  try {
    const det = await getDetector();
    const bmp = await createImageBitmap(file);
    const hit = (await det.detect(bmp)).find(h => canonical(h.rawValue, h.format).length);
    if (hit) return checkBarcode(hit.rawValue, hit.format);
    show(verdict('', 'No barcode found in the photo', 'Move closer, avoid glare, and fit the whole barcode in the picture. You can also type the number.'));
  } catch {
    show(verdict('', 'The photo could not be read', 'Check your connection and try again, or type the barcode number.'));
  }
}

// ---------- checking ----------
async function productName(code) {
  try {
    const res = await fetch(`https://world.openfoodfacts.org/api/v2/product/${code}.json?fields=product_name,brands&product_type=all`,
      { signal: AbortSignal.timeout(7000) });
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(res.status);
    const { product } = await res.json();
    return product?.product_name ? { name: product.product_name, brand: product.brands || '' } : null;
  } catch { return undefined; } // undefined = lookup unavailable, null = unknown product
}

const CHECK = 'Compare the dates, lot codes and sizes below with the package. A recall often covers only some of them.';

async function checkBarcode(raw, format) {
  const me = ++turn;
  const codes = canonical(raw, format);
  if (!codes.length) return show(verdict('', 'That barcode number isn’t valid', 'Check the digits, including the small ones at each end.'));
  const { exact, likely } = byBarcode(ix, codes);
  if (exact.length) {
    remember(raw, format, exact[0].r.p || exact[0].r.t, 'stop');
    return show(verdict('stop', 'This barcode is in a recall', CHECK, raw), ...exact.map(card), ...likely.map(card));
  }
  if (likely.length) {
    remember(raw, format, likely[0].r.p || likely[0].r.t, 'warn');
    return show(verdict('warn', 'This may be a recalled item', 'The recall notice lists a related or partial barcode. ' + CHECK, raw), ...likely.map(card));
  }
  show(verdict('', 'No barcode match. Checking by name…', '', raw));
  const product = await productName(codes[0]);
  if (me !== turn) return;
  if (!product) {
    remember(raw, format, 'Unknown product', '');
    return show(verdict('', 'No recall lists this barcode', product === null
      ? 'I couldn’t identify the product, so its name wasn’t checked. Type the brand and product above to check that too.'
      : 'The product name lookup is unavailable, so only the barcode was checked. Type the brand and product above to check that too.', raw));
  }
  const label = [product.brand.split(',')[0], product.name].filter(Boolean).join(' – ');
  const near = byProduct(ix, product);
  remember(raw, format, label, near.length ? 'warn' : '');
  if (near.length) show(verdict('warn', 'Similar products were recalled', `This barcode isn’t listed, but these notices look related to ${label}. Open them to check.`, raw), ...near.map(card));
  else show(verdict('', 'No recall found', `Nothing matched ${label} by barcode or name. Some notices are vague, so search the brand if you’re unsure.`, raw));
}

function search(q) {
  turn++;
  if (!ix || !q.trim()) return;
  const digits = q.replace(/[\s-]/g, '');
  if (/^\d{12,14}$/.test(digits) || (/^\d{8}$/.test(digits) && canonical(digits).length && !byText(ix, digits, 1).length)) return checkBarcode(digits);
  const hits = byText(ix, q);
  show(hits.length ? verdict('warn', hits.length === 25 ? 'Showing the 25 closest recalls' : `${hits.length} recall${hits.length > 1 ? 's' : ''} mention${hits.length > 1 ? '' : 's'} “${q.trim()}”`, 'Open a notice to see if it covers your item.')
    : verdict('', `No recall mentions “${q.trim()}”`, 'Try fewer words, or just the brand.'), ...hits.map(card));
}

// ---------- display ----------
function verdict(tone, title, text, code) {
  return el('div', { className: 'verdict ' + tone }, el('h2', { textContent: title }),
    text ? el('p', { textContent: text }) : null,
    code ? el('p', { className: 'meta', textContent: 'Barcode ' + code }) : null);
}

function card({ r, rows }) {
  const c = el('article', { className: 'card' }, el('h3', { textContent: r.t }),
    el('p', { className: 'meta', textContent: [r.k, r.cl, niceDate(r.d)].filter(Boolean).join(' · ') }));
  if (r.s) c.append(el('p', {}, el('strong', { textContent: 'Reason: ' }), r.s));
  for (const row of rows.slice(0, 6)) {
    if (!row.c.length) continue;
    const dl = el('dl');
    for (const [label, value] of row.c) {
      const key = /code|lot|date|best|expir|model|serial/i.test(label) && !/upc|barcode/i.test(label);
      dl.append(el('dt', { textContent: label || 'Detail' }), el('dd', { textContent: value, className: key ? 'key' : '' }));
    }
    c.append(dl);
  }
  if (rows.length > 6) c.append(el('p', { className: 'meta', textContent: `${rows.length - 6} more entries in the notice` }));
  if (rows.length && !rows.some(x => x.c.length) && r.x) c.append(el('p', { textContent: r.x }));
  c.append(el('a', { href: data.base + r.u, target: '_blank', rel: 'noopener', textContent: 'Open the official notice' }));
  return c;
}

function show(...nodes) {
  $('result').replaceChildren(...nodes);
  $('result').scrollIntoView({ block: 'start' });
}

// ---------- history (kept on this phone only) ----------
const readHistory = () => { try { return JSON.parse(localStorage.getItem('history')) || []; } catch { return []; } };
function remember(raw, format, name, tone) {
  const list = [{ raw, format, name, tone }, ...readHistory().filter(h => h.raw !== raw)].slice(0, 15);
  try { localStorage.setItem('history', JSON.stringify(list)); } catch { /* private browsing */ }
  drawHistory();
}
function drawHistory() {
  const list = readHistory();
  $('history').replaceChildren(...(list.length ? [el('h3', { textContent: 'Recent scans' }),
    el('ul', {}, ...list.map(h => el('li', {}, el('button', { onclick: () => ix && checkBarcode(h.raw, h.format) },
      el('span', { textContent: h.name }),
      el('span', { className: h.tone, textContent: { stop: 'Recall', warn: 'Check' }[h.tone] || 'None found' }))))),
    el('button', { textContent: 'Clear recent scans', onclick: () => { localStorage.removeItem('history'); drawHistory(); } })] : []));
}

// ---------- start ----------
$('scan').onclick = scan;
$('cancel').onclick = () => { turn++; stopCamera(); };
$('camera').addEventListener('cancel', () => { turn++; stopCamera(); });
document.addEventListener('visibilitychange', () => { if (document.hidden && $('camera').open) { turn++; stopCamera(); } });
$('photo').onchange = e => { const f = e.target.files[0]; e.target.value = ''; if (f) readPhoto(f); };
$('search').onsubmit = e => { e.preventDefault(); $('q').blur(); search($('q').value); };
if (!navigator.mediaDevices?.getUserMedia) { // live camera needs https
  $('scan').hidden = true;
  $('photoLabel').classList.add('primary');
}
drawHistory();
load();
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
