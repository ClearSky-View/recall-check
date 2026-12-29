// Matching logic only: no page or network access, so it can be tested on its own.

export const checkDigit = body =>
  String((10 - [...body].reverse().reduce((t, c, i) => t + c * (i % 2 ? 1 : 3), 0) % 10) % 10);
export const isValid = c => /^\d+$/.test(c) && checkDigit(c.slice(0, -1)) === c.slice(-1);

export function expandUpcE(c) {
  if (!/^[01]\d{7}$/.test(c)) return null;
  const n = c[0], x = c.slice(1, 7), last = x[5];
  const body = '012'.includes(last) ? n + x.slice(0, 2) + last + '0000' + x.slice(2, 5)
    : last === '3' ? n + x.slice(0, 3) + '00000' + x.slice(3, 5)
    : last === '4' ? n + x.slice(0, 4) + '00000' + x[4]
    : n + x.slice(0, 5) + '0000' + last;
  return checkDigit(body) === c[7] ? body + c[7] : null;
}

// Every barcode style becomes one or more 13-digit codes; [] means not a valid product barcode.
export function canonical(raw, format = '') {
  const c = String(raw).replace(/[\s-]/g, '');
  if (!/^\d+$/.test(c)) return [];
  const out = [];
  if (c.length === 8) {
    const upca = format !== 'ean_8' && expandUpcE(c);
    if (upca) out.push('0' + upca);
    if (format !== 'upc_e' && isValid(c)) out.push(c.padStart(13, '0'));
  } else if ((c.length === 12 || c.length === 13) && isValid(c)) out.push(c.padStart(13, '0'));
  else if (c.length === 14 && isValid(c)) {
    const body = c.slice(1, 13);
    out.push(body + checkDigit(body));
  }
  return out;
}

const STOP = new Set(('a an and the of for in with to by from or de du des la le les et brand brands recalled recall due ' +
  'various certain sold product products g kg ml l oz lb pack size').split(' '));

export function tokens(text) {
  return [...new Set(String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
    .replace(/['’`®™©]/g, '').split(/[^a-z0-9]+/)
    .filter(w => w && !STOP.has(w))
    .map(w => (w.length > 3 && w.endsWith('s') && !w.endsWith('ss') ? w.slice(0, -1) : w)))];
}

export function buildIndex(recalls) {
  const exact = new Map(), inferred = new Map(), prefix = new Map(), df = new Map();
  const add = (map, key, hit) => map.has(key) ? map.get(key).push(hit) : map.set(key, [hit]);
  const docs = recalls.map(r => {
    const names = [r.t.split(/\brecalled\b/i)[0], r.p], all = [r.t, r.p, r.x];
    for (const row of r.r) {
      for (const g of row.g || []) add(exact, g, { r, row });
      for (const g of row.h || []) add(inferred, g, { r, row });
      for (const g of row.x || []) add(prefix, g, { r, row });
      for (const [label, value] of row.c) {
        all.push(value);
        if (/brand|product|name/i.test(label)) names.push(value);
      }
    }
    const name = new Set(tokens(names.join(' ')));
    for (const t of name) df.set(t, (df.get(t) || 0) + 1);
    return { r, name, all: new Set(tokens(all.join(' '))) };
  });
  const idf = t => Math.log(1 + docs.length / (1 + (df.get(t) || 0)));
  return { exact, inferred, prefix, docs, idf };
}

function group(hits) {
  const by = new Map();
  for (const { r, row } of hits) {
    if (!by.has(r.id)) by.set(r.id, { r, rows: [] });
    const g = by.get(r.id);
    if (!g.rows.includes(row)) g.rows.push(row);
  }
  return [...by.values()].sort((a, b) => b.r.d.localeCompare(a.r.d));
}

// exact: the barcode is printed in the notice. likely: derived from a case code,
// an incomplete barcode, or a store-weighed item prefix.
export function byBarcode(ix, codes) {
  const exact = [], likely = [];
  for (const c of codes) {
    exact.push(...(ix.exact.get(c) || []));
    likely.push(...(ix.inferred.get(c) || []));
    for (const [p, hits] of ix.prefix) if (c.startsWith(p)) likely.push(...hits);
  }
  const e = group(exact), ids = new Set(e.map(m => m.r.id));
  return { exact: e, likely: group(likely).filter(m => !ids.has(m.r.id)) };
}

// Same brand AND a meaningful share of the product name.
export function byProduct(ix, { brand, name }, limit = 5) {
  const brands = String(brand || '').split(',').map(tokens).filter(b => b.length);
  const brandWords = new Set(brands.flat());
  const named = tokens(name).filter(t => !/^\d+$/.test(t));
  const distinct = named.filter(t => !brandWords.has(t));
  const words = distinct.length ? distinct : named; // e.g. Nutella by Nutella
  if (!brands.length && words.length < 2) return []; // "milk" alone says nothing
  const total = words.reduce((s, t) => s + ix.idf(t), 0);
  if (!total) return [];
  const out = [];
  for (const d of ix.docs) {
    const brandOk = brands.some(b => b.every(t => d.name.has(t)));
    if (brands.length && !brandOk) continue;
    const score = words.reduce((s, t) => s + (d.name.has(t) ? ix.idf(t) : 0), 0) / total;
    if (score >= (brandOk ? 0.4 : 0.75)) out.push({ r: d.r, rows: [], score });
  }
  return out.sort((a, b) => b.score - a.score || b.r.d.localeCompare(a.r.d)).slice(0, limit);
}

// Typed search: every word must appear somewhere in the notice.
export function byText(ix, query, limit = 25) {
  const q = tokens(query);
  if (!q.length) return [];
  const has = (d, t) => d.all.has(t) || (t.length > 2 && [...d.all].some(w => w.startsWith(t)));
  return ix.docs.filter(d => q.every(t => has(d, t)))
    .map(d => ({ r: d.r, rows: [], score: q.filter(t => d.name.has(t)).length }))
    .sort((a, b) => b.score - a.score || b.r.d.localeCompare(a.r.d)).slice(0, limit);
}
