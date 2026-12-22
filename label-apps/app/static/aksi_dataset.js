'use strict';

/*
 * Tab DATASET projek VIDEO (classifier aksi) — padanan `/` gambar, untuk KLIP.
 * Grid klip yang SUDAH di dataset: thumbnail DIAM (poster /aksi/thumb), filter
 * kelas, pilih + Keluarkan (/api/aksi/dataset/keluarkan), "Lihat" memutar klip
 * (auto-play + loop) di overlay — satu-satunya tempat klip berputar.
 *
 * Dipaginasi DI SERVER lewat /api/aksi/keterangan?dsf=di: peramban hanya
 * memegang satu halaman, bukan seluruh dataset ([[halaman-besar-wajib-paginasi]]).
 * send() + toast() global dari app.js.
 */

const D = JSON.parse(document.getElementById('akd-awal').textContent);
const EDS = encodeURIComponent(D.ds);
const enc = encodeURIComponent;
const el = id => document.getElementById(id);

// Palet kelas SAMA PERSIS dengan render.py / label.js / versi.js, supaya warna
// bawaan kelas aksi kontras-tinggi & konsisten (bukan rona HSL serupa). Warna
// pilihan projek (D.warna[i], dari aksi.warna) tetap menang.
const PALET = [
  '#e6194b', '#3cb44b', '#4363d8', '#f58231', '#911eb4', '#008080',
  '#f032e6', '#9a6324', '#808000', '#e67e22', '#2980b9', '#c0392b',
  '#16a085', '#8e44ad', '#d35400', '#27ae60', '#2c3e50', '#e84393',
  '#00a8cc', '#f1c40f', '#6ab04c', '#eb4d4b', '#686de0', '#30336b',
];
function hashKode(s) {
  let h = 0;
  for (let k = 0; k < s.length; k++) h = (h * 31 + s.charCodeAt(k)) | 0;
  return Math.abs(h);
}
function warnaKelas(nama, i) {
  if (D.warna && D.warna[i] != null) return D.warna[i];
  return PALET[hashKode(String(nama)) % PALET.length];
}
const IDX_KELAS = {};
(D.kelas || []).forEach((k, i) => { IDX_KELAS[k] = i; });

let page = [];        // klip halaman kini (sudah di dataset)
let meta = { hal: 1, n_hal: 1, per: 60, mulai: 0, n_tampil: 0,
             kelas_hitung: {}, batch_hitung: {} };
let fkelas = '';
let fbatch = '';
let cari = '';
let urut = 'nama';
let perPage = 60;
const terpilih = new Set();
let memuat = false;

const grid = el('akd-grid');
const kosongEl = el('akd-kosong');
const halEl = el('akd-hal');
const nEl = el('akd-n');
const selKelas = el('akd-kelas');
const btnKeluar = el('akd-keluarkan');
const cbSemua = el('akd-semua');

function urlKet(hal) {
  let u = `/api/aksi/keterangan?ds=${EDS}&dsf=di&hal=${hal}&per=${perPage}`
    + `&urut=${urut}`;
  if (fkelas) u += '&kelas=' + enc(fkelas);
  if (fbatch) u += '&batch=' + enc(fbatch);
  if (cari) u += '&q=' + enc(cari);
  return u;
}

async function muat(hal) {
  if (memuat) return;
  memuat = true;
  const r = await send(urlKet(Math.max(1, hal)));
  memuat = false;
  if (!r || !r.ok) {
    grid.innerHTML = ''; kosongEl.hidden = false;
    kosongEl.textContent = (r && r.error) || T('gagal memuat'); return;
  }
  page = (r.klips || []).map(c => ({ ...c }));
  meta = { hal: r.hal, n_hal: r.n_hal, per: r.per, mulai: r.mulai || 0,
           n_tampil: r.n_tampil, kelas_hitung: r.kelas_hitung || {},
           batch_hitung: r.batch_hitung || {} };
  perPage = r.per;
  isiKelas();
  isiFilterBatch();
  gambarSaringPil();
  render();
}

function isiKelas() {
  const ada = Object.keys(meta.kelas_hitung).sort();
  const lama = selKelas.value;
  selKelas.innerHTML = T('<option value="">Semua</option>')
    + ada.map(k => `<option value="${k}">${k} (${meta.kelas_hitung[k]})</option>`).join('');
  selKelas.value = ada.includes(lama) ? lama : (fkelas || '');
}

function isiFilterBatch() {
  const wrap = el('akd-fbatch-wrap'), sel = el('akd-f-batch');
  if (!wrap || !sel) return;
  const ada = Object.keys(meta.batch_hitung || {}).sort();
  wrap.hidden = ada.length < 2 && !fbatch;
  const lama = sel.value;
  sel.innerHTML = T('<option value="">Semua unggahan</option>')
    + ada.map(b => `<option value="${b}">${b} (${meta.batch_hitung[b]})</option>`).join('');
  sel.value = ada.includes(lama) ? lama : (fbatch || '');
}

/* Satu pil per saringan aktif, bisa dibuang satu-satu. Alasan lengkapnya di
   aksi.js: tombol gabungan "× Bersihkan saringan 3" menyimpan rinciannya cuma
   di `title`, dan di layar sentuh `title` tak terjangkau sama sekali. Urut dan
   Per baris bukan saringan, jadi tak pernah muncul di sini. */
function bersihkanSemua() {
  fkelas = ''; fbatch = ''; cari = '';
  selKelas.value = '';
  if (selFBatch) selFBatch.value = '';
  const ci = el('akd-cari'); if (ci) ci.value = '';
  muat(1);
}

function pilSaring() {
  const out = [];
  if (fkelas) {
    out.push([T('kelas %(a1)s', {a1: fkelas}),
              () => { fkelas = ''; selKelas.value = ''; }]);
  }
  if (fbatch) {
    out.push([T('unggahan %(a1)s', {a1: fbatch}),
              () => { fbatch = ''; if (selFBatch) selFBatch.value = ''; }]);
  }
  if (cari) {
    out.push([T('cari "%(a1)s"', {a1: cari}),
              () => { cari = ''; const ci = el('akd-cari'); if (ci) ci.value = ''; }]);
  }
  return out;
}

function gambarSaringPil() {
  const wadah = el('akd-saring-pil');
  if (!wadah) return;
  const pil = pilSaring();
  wadah.innerHTML = '';
  for (const [teks, buang] of pil) {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'chip saring-pil';
    b.title = T('Buang saringan ini: %(a1)s', {a1: teks});
    b.appendChild(document.createTextNode(teks));
    const x = document.createElement('span');
    x.setAttribute('aria-hidden', 'true'); x.textContent = '\u00d7';
    b.appendChild(x);
    const sr = document.createElement('span');
    sr.className = 'sr-only'; sr.textContent = T('buang saringan');
    b.appendChild(sr);
    b.addEventListener('click', () => { buang(); muat(1); });
    wadah.appendChild(b);
  }
  if (pil.length > 1) {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'chip saring-bersih';
    b.title = pil.map(p => p[0]).join(' \u00b7 ');
    b.appendChild(document.createTextNode(T('\u00d7 Bersihkan semua') + ' '));
    const n = document.createElement('b');
    n.textContent = String(pil.length);
    b.appendChild(n);
    b.addEventListener('click', bersihkanSemua);
    wadah.appendChild(b);
  }
}

function render() {
  nEl.textContent = meta.n_tampil.toLocaleString(LOCALE);
  grid.innerHTML = '';
  kosongEl.hidden = page.length > 0;
  if (!page.length && !kosongEl.textContent) kosongEl.textContent =
    T('Belum ada klip di dataset pada saringan ini.');
  page.forEach(it => grid.appendChild(kartu(it)));
  renderHal();
  if (cbSemua) cbSemua.checked = page.length > 0
    && page.every(it => terpilih.has(it.rel));
  perbaruiKeluar();
}

/* Kartu klip dataset: komponen yang SAMA dengan kisi Anotasi dan kisi gambar
   (.akg-gbr -> .kartu-gbr, .kartu-pilih, .kartu-nama). Lihat komentar panjang
   di aksi.js: alasannya satu dan sama. */
function kartu(it) {
  const nama = it.rel.split('/').pop();
  const li = document.createElement('li');
  li.className = 'akg-kartu akg-klik';
  li.title = nama;
  li.setAttribute('aria-label', it.label
    ? T('%(a1)s, kelas %(a2)s', {a1: nama, a2: it.label})
    : T('%(a1)s, belum dilabeli', {a1: nama}));

  const gbr = document.createElement('div');
  gbr.className = 'akg-gbr';

  if (cbSemua || btnKeluar) {       // kontrol pilih hanya kalau boleh_kelola
    const lb = document.createElement('label');
    lb.className = 'kartu-pilih';
    const cb = document.createElement('input');
    cb.type = 'checkbox'; cb.className = 'kp-in';
    cb.checked = terpilih.has(it.rel);
    cb.setAttribute('aria-label', T('Pilih %(a1)s', {a1: nama}));
    cb.addEventListener('change', () => {
      if (cb.checked) terpilih.add(it.rel); else terpilih.delete(it.rel);
      perbaruiKeluar();
    });
    lb.appendChild(cb);
    gbr.appendChild(lb);
  }

  const a = document.createElement('a');
  a.className = 'akg-buka';
  a.href = `/klip?ds=${EDS}&name=${enc(it.rel)}`;
  a.setAttribute('aria-label', T('Lihat %(a1)s', {a1: nama}));
  const img = document.createElement('img');
  img.className = 'akg-thumb'; img.loading = 'lazy'; img.alt = nama;
  img.src = `/aksi/thumb?ds=${EDS}&rel=${enc(it.rel)}&s=240`;
  img.addEventListener('error', () => { img.classList.add('akg-thumb-x'); });
  a.appendChild(img);
  gbr.appendChild(a);

  if (it.label) {
    const b = document.createElement('span');
    b.className = 'akg-label';
    b.style.background = warnaKelas(it.label, IDX_KELAS[it.label] ?? 0);
    b.textContent = it.label;
    gbr.appendChild(b);
  }
  li.appendChild(gbr);

  const nm = document.createElement('div');
  nm.className = 'kartu-nama'; nm.title = nama;
  nm.textContent = nama.length <= 24 ? nama : '\u2026' + nama.slice(-23);
  li.appendChild(nm);

  li.addEventListener('click', (e) => {
    if (e.target.closest('input, label')) return;
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    putar(it);
  });
  return li;
}

function nomorHalaman(cur, total) {
  const out = []; let last = 0;
  for (let p = 1; p <= total; p++) {
    if (p === 1 || p === total || (p >= cur - 2 && p <= cur + 2)) {
      if (last && p - last > 1) out.push('…');
      out.push(p); last = p;
    }
  }
  return out;
}

function renderHal() {
  halEl.className = 'hal';
  halEl.innerHTML = '';
  if (meta.n_tampil === 0) { halEl.hidden = true; return; }
  halEl.hidden = false;
  const goto = (h) => { muat(h); window.scrollTo({ top: 0, behavior: 'smooth' }); };

  const pp = document.createElement('div');
  pp.className = 'hal-pp'; pp.appendChild(document.createTextNode(T('Per halaman ')));
  const selPer = document.createElement('select');
  [24, 60, 120, 200].forEach(n => {
    const o = document.createElement('option'); o.value = n; o.textContent = n;
    if (n === meta.per) o.selected = true; selPer.appendChild(o);
  });
  selPer.addEventListener('change', () => { perPage = +selPer.value; muat(1); });
  pp.appendChild(selPer); halEl.appendChild(pp);

  const info = document.createElement('span');
  info.className = 'hal-info';
  const a = meta.mulai + 1, b = meta.mulai + page.length;
  info.innerHTML = T('%(a1)s&ndash;%(a2)s dari %(a3)s <em>klip</em>', {
    a1: a.toLocaleString(LOCALE), a2: b.toLocaleString(LOCALE),
    a3: meta.n_tampil.toLocaleString(LOCALE)});
  halEl.appendChild(info);

  const nav = document.createElement('div'); nav.className = 'hal-nav';
  const arrow = (txt, ke, mati) => {
    const x = document.createElement('button');
    x.type = 'button'; x.className = 'hal-n'; x.textContent = txt;
    if (mati) x.setAttribute('data-mati', ''); else x.addEventListener('click', ke);
    return x;
  };
  nav.appendChild(arrow('‹', () => goto(meta.hal - 1), meta.hal <= 1));
  nomorHalaman(meta.hal, meta.n_hal).forEach(p => {
    if (p === '…') {
      const g = document.createElement('span'); g.className = 'hal-gap'; g.textContent = '…';
      nav.appendChild(g);
    } else {
      const bn = document.createElement('button');
      bn.type = 'button'; bn.className = 'hal-n'; bn.textContent = p;
      if (p === meta.hal) bn.setAttribute('data-on', '');
      else bn.addEventListener('click', () => goto(p));
      nav.appendChild(bn);
    }
  });
  nav.appendChild(arrow('›', () => goto(meta.hal + 1), meta.hal >= meta.n_hal));
  halEl.appendChild(nav);

  if (meta.n_hal > 10) {
    const j = document.createElement('div'); j.className = 'hal-loncat';
    j.appendChild(document.createTextNode(T('Ke halaman ')));
    const inp = document.createElement('input');
    inp.type = 'number'; inp.min = 1; inp.max = meta.n_hal; inp.value = meta.hal;
    inp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') goto(Math.min(meta.n_hal, Math.max(1, +inp.value || 1)));
    });
    j.appendChild(inp); halEl.appendChild(j);
  }
}

function perbaruiKeluar() {
  if (btnKeluar) btnKeluar.disabled = terpilih.size === 0;
}

// -- pilih semua (halaman ini) ----------------------------------------------
if (cbSemua) {
  cbSemua.addEventListener('change', () => {
    page.forEach(it => {
      if (cbSemua.checked) terpilih.add(it.rel); else terpilih.delete(it.rel);
    });
    perbaruiKeluar();
    render();
  });
}

// -- keluarkan terpilih dari dataset ----------------------------------------
if (btnKeluar) {
  btnKeluar.addEventListener('click', async () => {
    const rels = [...terpilih];
    if (!rels.length) return;
    btnKeluar.disabled = true;
    const r = await send(`/api/aksi/dataset/keluarkan?ds=${EDS}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ klip: rels }),
    });
    if (!r || !r.ok) { toast((r && r.error) || 'gagal'); btnKeluar.disabled = false; return; }
    toast(T('%(a1)s klip dikeluarkan', {a1: r.dikeluarkan || rels.length}));
    terpilih.clear();
    muat(meta.hal);
  });
}

selKelas.addEventListener('change', () => { fkelas = selKelas.value; muat(1); });

const selFBatch = el('akd-f-batch');
if (selFBatch) selFBatch.addEventListener('change', () => { fbatch = selFBatch.value; muat(1); });
const selUrut = el('akd-urut');
if (selUrut) selUrut.addEventListener('change', () => { urut = selUrut.value; muat(1); });
const cariForm = el('akd-cari-form');
if (cariForm) cariForm.addEventListener('submit', (e) => {
  e.preventDefault();
  cari = (el('akd-cari').value || '').trim();
  muat(1);
});

// -- overlay pemutar (Lihat): auto-play + loop DI SINI saja -----------------
const overlay = el('akg-overlay');
const vid = el('akg-video');
const vnama = el('akg-vnama');
function putar(it) {
  vid.src = `/klip?ds=${EDS}&name=${enc(it.rel)}`;
  vnama.textContent = `${it.label || T('(belum dilabeli)')} · ${it.rel.split('/').pop()}`;
  overlay.hidden = false;
  vid.play().catch(() => {});
}
function tutup() {
  vid.pause(); vid.removeAttribute('src'); vid.load();
  overlay.hidden = true;
}
el('akg-tutup').addEventListener('click', tutup);
overlay.addEventListener('click', e => { if (e.target === overlay) tutup(); });
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !overlay.hidden) tutup();
});

muat(1);
