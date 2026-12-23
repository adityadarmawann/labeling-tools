'use strict';
/*
 * Labeler KLIP: satu halaman, satu klip, padanan /label untuk gambar.
 *
 * Seluruh fungsi overlay lama dibawa ke sini apa adanya, tak ada yang hilang:
 *   - klip berputar sendiri dan berulang;
 *   - tombol kelas dengan pintasan angka 1-9 (dan 0 untuk kelas ke-10);
 *   - maju otomatis ke klip berikut sesudah memberi label;
 *   - prev/next yang MENEMBUS BATAS HALAMAN dengan memuat halaman tetangga;
 *   - hapus label;
 *   - angka kemajuan yang ikut berubah seketika.
 *
 * Yang bertambah diambil dari labeler gambar, karena di sana sudah terbukti
 * dipakai: rel panel di kiri, daftar berkas untuk melompat jauh tanpa menekan
 * panah ratusan kali, dan menambah kelas tanpa meninggalkan halaman.
 *
 * Alamatnya sendiri yang paling berubah: klip kini bisa ditautkan, dibuka di
 * tab baru, dan tombol Kembali peramban berlaku. Overlay tak pernah bisa.
 */

const D = JSON.parse(document.getElementById('akl-awal').textContent);
const EDS = encodeURIComponent(D.ds);
const enc = encodeURIComponent;
const el = id => document.getElementById(id);

// Palet kelas SAMA PERSIS dengan render.py / aksi.js / label.js: warna satu
// kelas tak boleh berbeda antara kisi, labeler, dan thumbnail.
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
  if (D.warna && D.warna[i]) return D.warna[i];
  return PALET[hashKode(String(nama)) % PALET.length];
}
const namaBerkas = rel => String(rel).split('/').pop();

// -- keadaan: satu halaman klip + ringkasan server, persis seperti kisi ------
let kelas = (D.kelas || []).slice();
let page = (D.klips || []).map(c => ({ ...c }));
let meta = {
  hal: D.hal || 1, n_hal: D.n_hal || 1, per: D.per || 60,
  mulai: D.mulai || 0,
  n_tampil: D.n_tampil || 0, n_total: D.n_total || 0,
  n_label: D.n_label || 0, n_dataset: D.n_dataset || 0,
};
// Posisi di dalam halaman kini. Server sudah memilih halaman yang memuat klip
// yang diminta (fokus_i mutlak), jadi di sini tinggal selisihnya.
let vpos = Math.max(0, (D.fokus_i || 0) - meta.mulai);
let memuat = false;

const vid = el('akl-video');
const elMemuat = el('akl-memuat');

function urlKet(hal) {
  let u = `/api/aksi/keterangan?ds=${EDS}&hal=${hal}&per=${meta.per}`
    + `&saring=${D.saring || 'semua'}&dsf=${D.dsf || 'semua'}`
    + `&urut=${D.urut || 'nama'}`;
  if (D.job) u += '&job=' + enc(D.job);
  if (D.fkelas) u += '&kelas=' + enc(D.fkelas);
  if (D.fbatch) u += '&batch=' + enc(D.fbatch);
  if (D.q) u += '&q=' + enc(D.q);
  return u;
}

/** Muat satu halaman subset dari server. true kalau berhasil. */
async function muat(hal) {
  if (memuat) return false;
  memuat = true;
  try {
    const j = await send(urlKet(hal));
    if (!j || !j.ok) { toast((j && j.error) || T('gagal memuat klip')); return false; }
    page = (j.klips || []).map(c => ({ ...c }));
    meta = {
      hal: j.hal, n_hal: j.n_hal, per: j.per, mulai: j.mulai,
      n_tampil: j.n_tampil, n_total: j.n_total,
      n_label: j.n_label, n_dataset: j.n_dataset,
    };
    return true;
  } finally {
    memuat = false;
  }
}

// -- setelan pemutar (diingat antar klip & antar sesi) ----------------------
const KUNCI_SETELAN = 'labelapp_klip_setelan';
const setelan = Object.assign({ auto: true, ulang: true, laju: 100 }, (() => {
  try { return JSON.parse(localStorage.getItem(KUNCI_SETELAN) || '{}'); }
  catch (e) { return {}; }
})());
function simpanSetelan() {
  try { localStorage.setItem(KUNCI_SETELAN, JSON.stringify(setelan)); }
  catch (e) { /* mode privat */ }
}
function pasangSetelan() {
  vid.loop = !!setelan.ulang;
  vid.playbackRate = Math.max(0.25, Math.min(2, (setelan.laju || 100) / 100));
  el('akl-laju-n').textContent = (vid.playbackRate).toFixed(1).replace('.', ',') + '×';
}

// -- panel kelas ------------------------------------------------------------
const tombolKelas = new Map();
function gambarKelas() {
  const wadah = el('akl-kelas');
  wadah.textContent = '';
  tombolKelas.clear();
  el('akl-nkelas').textContent = String(kelas.length);
  el('akl-sepi').hidden = kelas.length > 0;
  kelas.forEach((nama, i) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'akl-kls';
    b.dataset.cls = nama;
    b.style.setProperty('--w', warnaKelas(nama, i));
    // Pintasan 1-9 lalu 0 untuk yang kesepuluh; kelas ke-11 dan seterusnya
    // tetap bisa diklik, hanya tak punya tombol papan tik.
    const hot = i < 9 ? String(i + 1) : (i === 9 ? '0' : '');
    b.setAttribute('aria-label', hot ? `${nama} (${T('pintasan')} ${hot})` : nama);
    b.innerHTML = '<span class="akl-kls-warna" aria-hidden="true"></span>'
      + '<span class="akl-kls-nama"></span>'
      + (hot ? `<kbd class="akl-kls-hot">${hot}</kbd>` : '');
    b.querySelector('.akl-kls-nama').textContent =
      nama + (nama === D.negatif ? ` (${T('negatif')})` : '');
    b.addEventListener('click', () => setLabel(nama));
    wadah.appendChild(b);
    tombolKelas.set(nama, b);
  });
}

// Menambah kelas dari sini, bukan hanya dari dialog di kisi: kelas aksi baru
// justru paling sering terpikir saat melihat klip yang tak muat di kelas mana
// pun, dan sebelum ini satu-satunya jalan adalah meninggalkan halaman.
const inBaru = el('akl-kelasbaru');
if (inBaru) {
  inBaru.addEventListener('keydown', async e => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    const nama = inBaru.value.trim();
    if (!nama) return;
    if (kelas.includes(nama)) { toast(T('Kelas itu sudah ada')); return; }
    inBaru.disabled = true;
    const r = await send(`/api/tugas/aksi?ds=${EDS}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ aksi: { kelas: kelas.concat([nama]),
                                     negatif: D.negatif || '' } }),
    });
    inBaru.disabled = false;
    if (!r || !r.ok) { toast((r && r.error) || T('gagal menyimpan kelas')); return; }
    kelas = kelas.concat([nama]);
    inBaru.value = '';
    gambarKelas();
    render();
    toast(T('Kelas %(a1)s ditambahkan', { a1: nama }));
    inBaru.focus();
  });
}

// -- panel klip (padanan panel Berkas) --------------------------------------
function gambarDaftar() {
  const wadah = el('akl-daftar');
  const q = (el('akl-cari').value || '').trim().toLowerCase();
  wadah.textContent = '';
  let n = 0;
  page.forEach((c, i) => {
    const nama = namaBerkas(c.rel);
    if (q && !nama.toLowerCase().includes(q)) return;
    n++;
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'akl-brs';
    if (i === vpos) b.setAttribute('data-on', '');
    b.innerHTML = '<span class="akl-brs-nama"></span>'
      + '<span class="akl-brs-lab"></span>';
    b.querySelector('.akl-brs-nama').textContent = nama;
    const lab = b.querySelector('.akl-brs-lab');
    if (c.label) {
      lab.textContent = c.label;
      lab.style.setProperty('--w', warnaKelas(c.label, kelas.indexOf(c.label)));
      lab.dataset.ada = '1';
    }
    b.title = c.rel;
    b.addEventListener('click', () => { vpos = i; render(); });
    wadah.appendChild(b);
  });
  const dari = meta.mulai + 1;
  const sampai = meta.mulai + page.length;
  el('akl-klip-ct').textContent = `${meta.mulai + vpos + 1}/${meta.n_tampil}`;
  // Dikatakan terang-terangan bahwa yang terdaftar cuma sepotong: daftar yang
  // diam-diam memotong 172 jadi 60 membuat orang mengira sisanya hilang.
  let ket = T('Menampilkan %(a1)s sampai %(a2)s dari %(a3)s klip',
               { a1: dari, a2: sampai, a3: meta.n_tampil });
  if (q) ket = T('%(a1)s cocok di bagian ini', { a1: n }) + ' · ' + ket;
  el('akl-daftar-ket').textContent = ket;
}

// -- render -----------------------------------------------------------------
function render() {
  const c = page[vpos];
  if (!c) { location.href = D.kembali; return; }

  const url = `/klip?ds=${EDS}&name=${enc(c.rel)}`;
  if (vid.getAttribute('src') !== url) {
    elMemuat.hidden = false;
    elMemuat.textContent = T('Memuat klip…');
    vid.setAttribute('src', url);
    vid.load();
    pasangSetelan();
    vid.play().catch(() => { /* peramban menolak autoplay: kontrolnya ada */ });
  }

  const absolut = meta.mulai + vpos + 1;
  el('akl-pos').textContent = `${absolut} / ${meta.n_tampil}`;
  const nama = namaBerkas(c.rel);
  const elNama = el('akl-nama');
  elNama.textContent = nama;
  elNama.title = c.rel;

  el('akl-dataset').hidden = !c.di_dataset;
  const st = el('akl-status');
  st.textContent = c.label || T('Belum dilabeli');
  if (c.label) {
    st.dataset.ada = '1';
    st.style.setProperty('--w', warnaKelas(c.label, kelas.indexOf(c.label)));
  } else {
    delete st.dataset.ada;
  }

  tombolKelas.forEach((b, nm) => {
    if (nm === c.label) b.setAttribute('data-on', '');
    else b.removeAttribute('data-on');
  });
  el('akl-hapus').disabled = !c.label;
  crop = Array.isArray(c.crop) && c.crop.length === 4 ? c.crop.slice() : null;
  ketCrop();

  // Ujung mutlak subset: panahnya dimatikan, bukan diam-diam tak berbuat apa.
  el('akl-prev').toggleAttribute('data-off', absolut <= 1);
  el('akl-next').toggleAttribute('data-off', absolut >= meta.n_tampil);
  angka();
  gambarDaftar();
}

function angka() {
  const n = meta.n_total || 0;
  const pct = n ? Math.round((meta.n_label / n) * 100) : 0;
  el('akl-bar-isi').style.width = pct + '%';
  const teks = T('%(a1)s dari %(a2)s klip berlabel',
                 { a1: meta.n_label, a2: n });
  el('akl-angka').textContent = teks;
  el('akl-bar').setAttribute('aria-label', teks);
}

vid.addEventListener('loadeddata', () => { elMemuat.hidden = true; });
// Rasio klip diberitahukan ke CSS supaya kotak panggungnya pas sebesar
// klipnya: tanpa ini kotaknya tetap 16:9 dan klip potret menyisakan dua
// palang kosong yang ikut terbingkai bayangan.
vid.addEventListener('loadedmetadata', () => {
  const w = vid.videoWidth, h = vid.videoHeight;
  if (w > 0 && h > 0) {
    el('akl-bingkai').style.setProperty('--ar', `${w} / ${h}`);
  }
  // Kotak crop berpatokan piksel video, yang baru diketahui sekarang.
  ketCrop();
});
vid.addEventListener('error', () => {
  elMemuat.hidden = false;
  elMemuat.textContent = T('Klip ini tidak bisa diputar.');
});

// -- menulis label ----------------------------------------------------------
async function setLabel(cls) {
  const c = page[vpos];
  if (!c) return;
  const r = await send(
    `/api/aksi/label?ds=${EDS}&klip=${enc(c.rel)}&label=${enc(cls)}`,
    { method: 'POST' });
  if (!r || !r.ok) { toast((r && r.error) || T('gagal menyimpan label')); return; }
  const adaDulu = !!c.label;
  if (r.label && !adaDulu) meta.n_label++;
  else if (!r.label && adaDulu) meta.n_label--;
  c.label = r.label;
  render();
  // Sesudah MEMBERI label (bukan menghapus), maju sendiri ke klip berikut:
  // inilah yang membuat melabeli 172 klip jadi 172 ketukan, bukan 344.
  if (cls && setelan.auto) await geser(1);
}

/** Pindah klip dengan kesadaran batas halaman. */
async function geser(d) {
  const tujuan = vpos + d;
  if (tujuan >= 0 && tujuan < page.length) { vpos = tujuan; render(); return; }
  if (d > 0 && meta.hal < meta.n_hal) {
    if (await muat(meta.hal + 1)) { vpos = 0; render(); }
  } else if (d < 0 && meta.hal > 1) {
    if (await muat(meta.hal - 1)) { vpos = page.length - 1; render(); }
  }
  // Di ujung mutlak: diam. Panahnya sudah ditandai mati di render().
}

el('akl-prev').addEventListener('click', () => geser(-1));
el('akl-next').addEventListener('click', () => geser(1));
el('akl-hapus').addEventListener('click', () => setLabel(''));
el('akl-cari').addEventListener('input', gambarDaftar);

el('akl-auto').checked = !!setelan.auto;
el('akl-ulang').checked = !!setelan.ulang;
el('akl-laju').value = String(setelan.laju || 100);
el('akl-auto').addEventListener('change', e => {
  setelan.auto = e.target.checked; simpanSetelan();
});
el('akl-ulang').addEventListener('change', e => {
  setelan.ulang = e.target.checked; simpanSetelan(); pasangSetelan();
});
el('akl-laju').addEventListener('input', e => {
  setelan.laju = Number(e.target.value) || 100; simpanSetelan(); pasangSetelan();
});
el('akl-laju-reset').addEventListener('click', () => {
  setelan.laju = 100; el('akl-laju').value = '100';
  simpanSetelan(); pasangSetelan();
});

// -- rel panel (perilaku sama dengan labeler gambar, termasuk laci di HP) ----
const KUNCI_PANEL = 'labelapp_klip_panel';
function pilihPanel(id) {
  const tombol = [...document.querySelectorAll('.lab-rel .rel')];
  if (!id || !document.querySelector(`.lab-rel .rel[data-pan="${id}"]`)) {
    const t = tombol[0];
    if (!t) return;
    id = t.dataset.pan;
  }
  tombol.forEach(b => {
    const aktif = b.dataset.pan === id;
    b.toggleAttribute('data-on', aktif);
    const pan = el(b.dataset.pan);
    if (pan) pan.toggleAttribute('data-aktif', aktif);
  });
  try { localStorage.setItem(KUNCI_PANEL, id); } catch (e) { /* mode privat */ }
}
const _sempit = () => window.matchMedia('(max-width: 620px)').matches;
const _labWrap = document.querySelector('.lab-wrap');
function tutupLaci() { if (_labWrap) _labWrap.removeAttribute('data-laci'); }
if (_labWrap) {
  const backdrop = document.createElement('div');
  backdrop.className = 'lab-laci-tutup';
  backdrop.addEventListener('click', tutupLaci);
  _labWrap.appendChild(backdrop);
  window.addEventListener('resize', () => { if (!_sempit()) tutupLaci(); });
}
document.querySelectorAll('.lab-rel .rel').forEach(b => {
  b.onclick = () => {
    if (_sempit()) {
      const terbuka = _labWrap.hasAttribute('data-laci');
      if (b.hasAttribute('data-on') && terbuka) { tutupLaci(); return; }
      pilihPanel(b.dataset.pan);
      _labWrap.setAttribute('data-laci', '1');
    } else {
      pilihPanel(b.dataset.pan);
    }
  };
});
try {
  const simpan = localStorage.getItem(KUNCI_PANEL);
  if (simpan) pilihPanel(simpan);
} catch (e) { /* mode privat */ }

// -- crop ------------------------------------------------------------------
/*
 * Kotak crop: bagian klip yang benar-benar dipakai, dalam PIKSEL VIDEO ASLI.
 *
 * Diambil dari alat lama (review_reclassify_v4.py, "Crop & Pan mode"): tarik
 * bebas untuk menggambar ulang kotaknya, +/- untuk memperbesar-memperkecil
 * isinya, R untuk kembali ke satu frame penuh. Bedanya di sini kotaknya
 * DICATAT, bukan langsung memotong berkas: klip aslinya utuh, kotaknya bisa
 * diubah kapan saja, dan pemotongan sungguhan terjadi saat versi dibangun --
 * atau saat orang menekan "Terapkan ke berkasnya sekarang".
 */
const lapis = el('akl-crop-lapis');
const kotakEl = el('akl-crop-kotak');
let cropOn = false;
let crop = null;            // [x, y, w, h] piksel video, null = satu frame penuh

const vidUkuran = () => ({ w: vid.videoWidth || 0, h: vid.videoHeight || 0 });

function gambarKotak() {
  const v = vidUkuran();
  if (!crop || !v.w || !v.h) { kotakEl.hidden = true; return; }
  kotakEl.hidden = false;
  const [x, y, w, h] = crop;
  kotakEl.style.left = (x / v.w * 100) + '%';
  kotakEl.style.top = (y / v.h * 100) + '%';
  kotakEl.style.width = (w / v.w * 100) + '%';
  kotakEl.style.height = (h / v.h * 100) + '%';
}

function ketCrop() {
  const v = vidUkuran();
  el('akl-crop-ct').textContent = crop
    ? `${crop[2]}×${crop[3]}` : T('penuh');
  el('akl-crop-ket').textContent = crop
    ? T('x %(a1)s · y %(a2)s · %(a3)s×%(a4)s dari %(a5)s×%(a6)s',
        { a1: crop[0], a2: crop[1], a3: crop[2], a4: crop[3], a5: v.w, a6: v.h })
    : T('Seluruh frame dipakai.');
  el('akl-crop-hapus').disabled = !crop;
  el('akl-crop-terap').disabled = !crop;
  gambarKotak();
}

/** Simpan kotak ke server. null = hapus catatannya. */
async function simpanCrop(kotak) {
  const c = page[vpos];
  if (!c) return;
  let u = `/api/aksi/crop?ds=${EDS}&klip=${enc(c.rel)}`;
  u += kotak ? `&x=${kotak[0]}&y=${kotak[1]}&w=${kotak[2]}&h=${kotak[3]}`
             : '&hapus=1';
  const r = await send(u, { method: 'POST' });
  if (!r || !r.ok) { toast((r && r.error) || T('gagal menyimpan kotak potong')); return; }
  crop = r.crop || null;
  c.crop = crop;
  ketCrop();
}

function jepit(kotak) {
  const v = vidUkuran();
  if (!v.w || !v.h) return null;
  let [x, y, w, h] = kotak.map(n => Math.round(n));
  w = Math.max(16, Math.min(w, v.w));
  h = Math.max(16, Math.min(h, v.h));
  x = Math.max(0, Math.min(x, v.w - w));
  y = Math.max(0, Math.min(y, v.h - h));
  // Sama dengan frame penuh = tak ada kotak. Menyimpan "crop seluruh frame"
  // cuma menambah baris di catatan yang tak mengubah apa pun.
  if (x === 0 && y === 0 && w === v.w && h === v.h) return null;
  return [x, y, w, h];
}

/** Perbesar/perkecil isi kotak dari pusatnya. f<1 = isi lebih besar. */
function zoomCrop(f) {
  const v = vidUkuran();
  if (!v.w || !v.h) return;
  const k = crop || [0, 0, v.w, v.h];
  const cx = k[0] + k[2] / 2, cy = k[1] + k[3] / 2;
  const w = k[2] * f, h = k[3] * f;
  simpanCrop(jepit([cx - w / 2, cy - h / 2, w, h]));
}

function pasangCropMode(on) {
  cropOn = !!on;
  lapis.toggleAttribute('data-gambar', cropOn);
  // Kontrol pemutar dimatikan selama menggambar: keduanya memperebutkan
  // area yang sama, dan tarikan yang mendarat di bilah waktu tak akan pernah
  // jadi kotak.
  if (cropOn) vid.removeAttribute('controls');
  else vid.setAttribute('controls', '');
  el('akl-crop-on').checked = cropOn;
}

el('akl-crop-on').addEventListener('change', e => pasangCropMode(e.target.checked));
el('akl-crop-zin').addEventListener('click', () => zoomCrop(0.88));
el('akl-crop-zout').addEventListener('click', () => zoomCrop(1 / 0.88));
el('akl-crop-hapus').addEventListener('click', () => simpanCrop(null));
el('akl-crop-terap').addEventListener('click', async () => {
  const c = page[vpos];
  if (!c || !crop) return;
  // Menulis ulang berkas klipnya: ditanya dulu, dengan ukuran hasilnya
  // disebut. Aslinya memang dicadangkan, tetapi jalan pulangnya lewat berkas
  // di _asli/ -- bukan sesuatu yang bisa dibatalkan dari halaman ini.
  if (!confirm(T('Klip ini ditulis ulang jadi %(a1)s×%(a2)s.\n\n', {
    a1: crop[2], a2: crop[3] })
    + T('Aslinya disalin ke _asli/ lebih dulu, jadi masih bisa ditarik kembali lewat berkas itu.'))) return;
  const b = el('akl-crop-terap');
  b.disabled = true;
  const r = await send(
    `/api/aksi/crop/terapkan?ds=${EDS}&klip=${enc(c.rel)}`, { method: 'POST' });
  b.disabled = false;
  if (!r || !r.ok) { toast((r && r.error) || T('gagal memotong klip')); return; }
  // Berkasnya sudah berubah: catatan cropnya dibuang server, dan videonya
  // dimuat ulang dengan pembeda cache supaya yang terlihat memang hasilnya.
  crop = null; c.crop = null;
  vid.removeAttribute('src');
  render();
  toast(T('Klip dipotong. Aslinya disimpan di _asli/'));
});

// Tarik bebas di atas klip: sekali tarik menggambar ulang kotaknya, persis
// perilaku alat lama. Tak ada pegangan sudut terpisah -- satu gerakan saja.
(() => {
  let mulai = null;
  const posVideo = (ev) => {
    const r = lapis.getBoundingClientRect();
    const v = vidUkuran();
    if (!r.width || !r.height || !v.w) return null;
    return { x: (ev.clientX - r.left) / r.width * v.w,
             y: (ev.clientY - r.top) / r.height * v.h };
  };
  lapis.addEventListener('pointerdown', ev => {
    if (ev.button !== 0) return;
    mulai = posVideo(ev);
    if (!mulai) return;
    lapis.setPointerCapture(ev.pointerId);
    ev.preventDefault();
  });
  lapis.addEventListener('pointermove', ev => {
    if (!mulai) return;
    const kini = posVideo(ev);
    if (!kini) return;
    crop = jepit([Math.min(mulai.x, kini.x), Math.min(mulai.y, kini.y),
                  Math.abs(kini.x - mulai.x), Math.abs(kini.y - mulai.y)]);
    ketCrop();
  });
  const selesai = ev => {
    if (!mulai) return;
    mulai = null;
    try { lapis.releasePointerCapture(ev.pointerId); } catch (e) { /* abai */ }
    simpanCrop(crop);
  };
  lapis.addEventListener('pointerup', selesai);
  lapis.addEventListener('pointercancel', selesai);
})();

// -- melipat bagian panel ---------------------------------------------------
// label.css sudah menggambar panah ▾ di tiap judul panel. Tanpa penggeraknya,
// panah itu menjanjikan sesuatu yang tak terjadi saat diklik.
const KUNCI_LIPAT = 'labelapp_klip_lipat';
(() => {
  let lipat = {};
  try { lipat = JSON.parse(localStorage.getItem(KUNCI_LIPAT)) || {}; }
  catch (e) { /* mode privat */ }
  document.querySelectorAll('.lab-side .pan').forEach((pan, i) => {
    const h = pan.querySelector('h3');
    if (!h) return;
    const kunci = (h.textContent || String(i)).trim().split('\n')[0].slice(0, 24);
    if (lipat[kunci]) pan.setAttribute('data-lipat', '');
    h.tabIndex = 0;
    h.setAttribute('role', 'button');
    h.title = T('Klik untuk melipat / membuka bagian ini');
    const alih = () => {
      pan.toggleAttribute('data-lipat');
      lipat[kunci] = pan.hasAttribute('data-lipat');
      try { localStorage.setItem(KUNCI_LIPAT, JSON.stringify(lipat)); }
      catch (e) { /* mode privat */ }
    };
    h.onclick = alih;
    h.onkeydown = ev => {
      if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); alih(); }
    };
  });
})();

// -- papan tik --------------------------------------------------------------
/** Fokus sedang berada di tempat yang menelan huruf?
 *
 * Kotak centang sengaja TIDAK dihitung. Di halaman ini fokus memang berhenti
 * di kotak centang setiap kali orang menyalakan "Gambar kotak potong" atau
 * salah satu setelan pemutar; kalau kotak centang dianggap "sedang mengetik",
 * seluruh pintasan mati persis sesudah orang memakai panelnya -- angka 1-9
 * berhenti melabeli dan +/- berhenti mengubah kotak, tanpa sebab yang
 * kelihatan. Penggeser (range) tetap dihitung: panah kiri/kanan miliknya.
 */
function sedangMengetik(t) {
  if (!t) return false;
  if (t.isContentEditable) return true;
  if (t.tagName === 'TEXTAREA' || t.tagName === 'SELECT') return true;
  if (t.tagName !== 'INPUT') return false;
  return !['checkbox', 'radio', 'button', 'submit', 'reset'].includes(t.type);
}

document.addEventListener('keydown', e => {
  if (sedangMengetik(e.target)) return;
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === 'Escape') { location.href = D.kembali; e.preventDefault(); return; }
  if (e.key === 'ArrowLeft') { geser(-1); e.preventDefault(); return; }
  if (e.key === 'ArrowRight') { geser(1); e.preventDefault(); return; }
  if (e.key === 'Backspace') { setLabel(''); e.preventDefault(); return; }
  // Crop, pintasan yang sama dengan alat lama.
  if (e.key === '+' || e.key === '=') { zoomCrop(0.88); e.preventDefault(); return; }
  if (e.key === '-') { zoomCrop(1 / 0.88); e.preventDefault(); return; }
  if (e.key === 'r' || e.key === 'R') { simpanCrop(null); e.preventDefault(); return; }
  // Angka: 1-9 lalu 0 untuk kelas kesepuluh, urutan yang sama dengan tombolnya.
  if (/^[0-9]$/.test(e.key)) {
    const i = e.key === '0' ? 9 : Number(e.key) - 1;
    const nama = kelas[i];
    if (nama) { setLabel(nama); e.preventDefault(); }
  }
});

pasangSetelan();
gambarKelas();
render();
