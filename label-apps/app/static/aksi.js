'use strict';

/*
 * Label Aksi (anotasi klip) — GRID + overlay pelabelan, DIPAGINASI SERVER.
 *
 * Padanan papan job gambar, untuk KLIP. Grid klip thumbnail DIAM (poster
 * /aksi/thumb), filter Belum/Sudah dilabeli + Di/Belum dataset + kelas,
 * multi-select + toolbar borongan. Melabeli di OVERLAY "Lihat / label": klip
 * berputar (auto-play + loop) HANYA di sini + tombol kelas + prev/next.
 *
 * Paginasi & penyaringan DI SERVER (/api/aksi/keterangan): peramban hanya
 * memegang SATU halaman, bukan seluruh klip — projek klip bisa puluhan ribu
 * ([[halaman-besar-wajib-paginasi]]). Angka ringkas & hitung-kelas datang dari
 * server (dihitung atas seluruh subset), jadi benar di halaman berapa pun.
 * Prev/next overlay melintasi batas halaman dengan memuat halaman tetangga.
 *
 * Kebenaran tetap di server — tiap tombol memanggil rute yang memeriksa izin
 * (tugas.boleh_labeli per-klip). send() + toast() global dari app.js.
 */

const D = JSON.parse(document.getElementById('ak-awal').textContent);
const EDS = encodeURIComponent(D.ds);
const JOB = D.job || '';
const enc = encodeURIComponent;
const el = id => document.getElementById(id);

// Palet kelas SAMA PERSIS dengan render.py / label.js / versi.js -> warna bawaan
// kelas aksi kontras-tinggi & konsisten. Warna pilihan projek (D.warna[i]) menang.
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
const IDX_KELAS = {};
(D.kelas || []).forEach((k, i) => { IDX_KELAS[k] = i; });

// -- keadaan halaman (satu halaman klip + meta dari server) ------------------
let page = (D.klips || []).map(c => ({ ...c }));   // klip halaman kini
let meta = {                                        // ringkasan dari server
  hal: D.hal || 1, n_hal: D.n_hal || 1, per: D.per || 60,
  mulai: D.mulai || 0,
  n_tampil: D.n_tampil || 0, n_total: D.n_total || 0,
  n_label: D.n_label || 0, n_dataset: D.n_dataset || 0,
  n_lingkup: D.n_lingkup || 0, n_lingkup_sudah: D.n_lingkup_sudah || 0,
  n_lingkup_belum: D.n_lingkup_belum || 0,
  kelas_hitung: D.kelas_hitung || {}, batch_hitung: D.batch_hitung || {},
};
// Keadaan awal DARI SERVER, bukan selalu "semua": papan menautkan ke sini
// per unggahan ("Labeli sendiri" -> &batch=..&saring=belum), dan kisi yang
// mengabaikannya akan membuka seluruh projek -- bukan unggahan yang diklik.
let saring = ['semua', 'belum', 'sudah'].includes(D.saring) ? D.saring : 'semua';
// Lingkup dataset BAWAAN halaman ini. Tab Dataset membukanya pada "di", kisi
// yang dibuka dari papan pada "semua" (lihat halaman_aksi di video.py). Bawaan
// itu dipegang supaya "Bersihkan saringan" pulang ke lingkup yang benar, dan
// supaya lingkup bawaan tak muncul sebagai pil saringan yang bisa dibuang:
// kisi gambar pun tak pernah memilkan dsf='di' miliknya.
const DSF0 = ['semua', 'di', 'belum'].includes(D.dsf0) ? D.dsf0 : 'semua';
let dsf = ['semua', 'di', 'belum'].includes(D.dsf) ? D.dsf : DSF0;
let fkelas = '';        // filter kelas (satu kelas)
let fbatch = D.batch || '';   // filter unggahan/batch, bisa disemai URL
let cari = '';          // cari nama berkas
let urut = 'nama';      // nama | nama-balik | batch
let perPage = D.per || 60;
const terpilih = new Set();   // rel terpilih (lintas halaman)
let memuat = false;

const grid = el('ak-grid');
const kosongEl = el('ak-kosong');
const halEl = el('ak-hal');
const selFKelas = el('ak-f-kelas');
const cbSemua = el('ak-semua');
const btnBulkDs = el('ak-bulk-ds');
const nPilihEl = el('ak-npilih');

/*
 * Alamat HALAMAN labeler untuk satu klip, membawa saringan yang sedang
 * berlaku. Saringan ikut supaya prev/next di sana menyusuri subset yang SAMA
 * dengan kisi ini: membuka klip dari "Belum dilabeli" lalu menekan Berikutnya
 * harus sampai di klip berikutnya yang belum dilabeli, bukan di klip
 * berikutnya menurut nama.
 */
function urlLabeli(rel) {
  let u = `/aksi/labeli?ds=${EDS}&klip=${enc(rel)}`;
  if (JOB) u += '&job=' + enc(JOB);
  if (saring !== 'semua') u += '&saring=' + saring;
  // Lingkup SELALU dititipkan, walau ia bawaan halaman ini: bawaan labeler
  // sendiri "semua", jadi menghilangkannya membuat panah prev/next di sana
  // menyusuri seluruh projek sementara kisi yang baru ditinggalkan cuma
  // memuat isi dataset.
  u += '&dsf=' + dsf;
  if (fkelas) u += '&kelas=' + enc(fkelas);
  if (fbatch) u += '&batch=' + enc(fbatch);
  if (cari) u += '&q=' + enc(cari);
  if (urut !== 'nama') u += '&urut=' + enc(urut);
  return u;
}

function urlKet(hal) {
  let u = `/api/aksi/keterangan?ds=${EDS}&hal=${hal}&per=${perPage}`
    + `&saring=${saring}&dsf=${dsf}&urut=${urut}`;
  if (JOB) u += '&job=' + enc(JOB);
  if (fkelas) u += '&kelas=' + enc(fkelas);
  if (fbatch) u += '&batch=' + enc(fbatch);
  if (cari) u += '&q=' + enc(cari);
  return u;
}

// Muat satu halaman dari server (saringan kini + `hal`). Mengembalikan true
// kalau berhasil, supaya pemanggil async (overlay lintas-halaman) bisa menyusul.
async function muat(hal) {
  if (memuat) return false;
  memuat = true;
  const r = await send(urlKet(Math.max(1, hal)));
  memuat = false;
  if (!r || !r.ok) { toast((r && r.error) || T('gagal memuat')); return false; }
  page = (r.klips || []).map(c => ({ ...c }));
  meta = {
    hal: r.hal, n_hal: r.n_hal, per: r.per, mulai: r.mulai || 0,
    n_tampil: r.n_tampil, n_total: r.n_total, n_label: r.n_label,
    n_dataset: r.n_dataset, kelas_hitung: r.kelas_hitung || {},
    n_lingkup: r.n_lingkup || 0, n_lingkup_sudah: r.n_lingkup_sudah || 0,
    n_lingkup_belum: r.n_lingkup_belum || 0,
    batch_hitung: r.batch_hitung || {},
  };
  perPage = r.per;
  render();
  return true;
}

// -- angka + dropdown kelas + grid ------------------------------------------
function angka() {
  el('ak-n-total').textContent = meta.n_total.toLocaleString(LOCALE);
  el('ak-n-label').textContent = meta.n_label.toLocaleString(LOCALE);
  el('ak-n-ds').textContent = meta.n_dataset.toLocaleString(LOCALE);
  pasangSaringKeadaan();
}

/* Saringan keadaan label menyebutkan isinya, dan menyingkir kalau isi itu tak
 * bisa dibelah.
 *
 * Di lingkup "Di dataset" setiap klip memang berlabel: klip tanpa label
 * ditolak masuk dataset di server. Jadi "Semua", "Sudah dilabeli", dan "Belum
 * dilabeli" di sana memberi hasil yang sama persis, dan tiga tombol yang tak
 * mengubah apa pun tetap harus dibaca satu per satu sebelum orang tahu itu.
 * Angkanya tidak diandaikan melainkan dihitung: label klip yang sudah masuk
 * dataset MASIH bisa dikosongkan dari labelernya, dan kalau itu terjadi
 * saringannya muncul kembali membawa angka yang bukan nol -- justru keadaan
 * rusak yang paling perlu ketemu. Pola yang sama dengan kisi gambar, yang
 * menawarkan keadaan auto-label hanya pada projek yang memang memakainya. */
function pasangSaringKeadaan() {
  const n = (x) => (x || 0).toLocaleString(LOCALE);
  el('ak-n-saring-semua').textContent = n(meta.n_lingkup);
  el('ak-n-saring-sudah').textContent = n(meta.n_lingkup_sudah);
  el('ak-n-saring-belum').textContent = n(meta.n_lingkup_belum);
  const bisaMembelah = meta.n_lingkup_sudah > 0 && meta.n_lingkup_belum > 0;
  // Saringan yang SEDANG berlaku tak pernah disembunyikan: tanpa tombolnya
  // orang terkurung di hasil saringan yang tak bisa ia lepas lagi.
  el('ak-saring-grup').hidden = !bisaMembelah && saring === 'semua';
}

function isiFilterKelas() {
  const ada = Object.keys(meta.kelas_hitung).sort();
  const lama = selFKelas.value;
  selFKelas.innerHTML = T('<option value="">Semua</option>')
    + ada.map(k => `<option value="${k}">${k} (${meta.kelas_hitung[k]})</option>`).join('');
  selFKelas.value = ada.includes(lama) ? lama : (fkelas || '');
}

function render() {
  angka();
  isiFilterKelas();
  isiFilterBatch();
  gambarSaringPil();
  grid.innerHTML = '';
  kosongEl.hidden = page.length > 0;
  if (!page.length) pasangKosong();
  page.forEach(it => grid.appendChild(kartu(it)));
  renderHal();
  if (cbSemua) cbSemua.checked = page.length > 0
    && page.every(it => terpilih.has(it.rel));
  perbaruiBulk();
}

/* Kisi kosong menyebut SEBABNYA, bukan satu kalimat untuk segala keadaan.
 *
 * Sejak tab Dataset terbuka pada lingkup "Di dataset", projek yang belum
 * memasukkan satu klip pun mendarat di halaman hampa tanpa pernah memasang
 * saringan apa pun -- dan "Tidak ada klip pada saringan ini" di sana
 * menyuruh orang membetulkan sesuatu yang tidak ia lakukan. Pembedaannya
 * sama persis dengan kisi gambar: dataset yang memang masih kosong diberi
 * jalan ke tempat pengisiannya, sedangkan saringan yang tak menemukan apa-apa
 * diberi daftar saringan yang berlaku dan satu tombol untuk membuangnya. */
function pasangKosong() {
  const judul = el('ak-kosong-judul'), ket = el('ak-kosong-ket');
  const barisSaring = el('ak-kosong-saring'), aksi = el('ak-kosong-aksi');
  const pil = pilSaring();
  // Lingkup bawaan tidak terhitung saringan (pilSaring sudah melewatkannya),
  // jadi "belum ada isinya" dan "saringanmu tak menemukan apa-apa" tak pernah
  // tertukar.
  const adaSaringan = pil.length > 0 || !!cari;
  aksi.innerHTML = '';
  barisSaring.hidden = true;
  if (!adaSaringan && dsf === 'di' && meta.n_total > 0) {
    judul.textContent = T('Belum ada klip yang masuk dataset');
    ket.textContent = T('Projek ini punya %(a1)s klip yang masih dikerjakan. Klip masuk ke sini setelah dilabeli lalu dimasukkan lewat tombol Tambahkan ke dataset.',
                        {a1: meta.n_total.toLocaleString(LOCALE)});
    const a = document.createElement('a');
    a.className = 'btn';
    a.href = `/aksi/papan?ds=${EDS}`;
    a.textContent = T('Buka Anotasi');
    aksi.appendChild(a);
    return;
  }
  if (!meta.n_total) {
    judul.textContent = T('Projek ini belum punya klip');
    ket.textContent = T('Unggah video dulu, lalu potong jadi klip di halaman Unggah data.');
    const a = document.createElement('a');
    a.className = 'btn';
    a.href = `/unggah?ds=${EDS}`;
    a.textContent = T('Buka Unggah data');
    aksi.appendChild(a);
    return;
  }
  judul.textContent = T('Tidak ada yang cocok');
  ket.textContent = T('Ubah saringan di atas untuk melihat klip lain.');
  if (adaSaringan) {
    const nama = pil.map(([teks]) => teks);
    if (cari) nama.push(T('cari "%(a1)s"', {a1: cari}));
    barisSaring.hidden = false;
    barisSaring.textContent = '';
    barisSaring.append(T('Saringan yang berlaku:') + ' ');
    const b = document.createElement('b');
    b.textContent = nama.join(' · ');
    barisSaring.appendChild(b);
    const tb = document.createElement('button');
    tb.type = 'button';
    tb.className = 'chip saring-bersih';
    tb.textContent = T('× Bersihkan saringan');
    tb.addEventListener('click', bersihkanSemua);
    aksi.appendChild(tb);
  }
}

// Dropdown unggahan/batch: hanya tampil kalau klip tersebar di >1 unggahan.
function isiFilterBatch() {
  const wrap = el('ak-fbatch-wrap'), sel = el('ak-f-batch');
  if (!wrap || !sel) return;
  const ada = Object.keys(meta.batch_hitung || {}).sort();
  wrap.hidden = ada.length < 2 && !fbatch;
  const lama = sel.value;
  sel.innerHTML = T('<option value="">Semua unggahan</option>')
    + ada.map(b => `<option value="${b}">${b} (${meta.batch_hitung[b]})</option>`).join('');
  sel.value = ada.includes(lama) ? lama : (fbatch || '');
}

/* Tiap saringan aktif jadi PIL-NYA SENDIRI yang bisa dibuang satu per satu,
 * pola yang sudah dipakai kisi gambar (index.html).
 *
 * Dulu semuanya dipadatkan ke satu tombol "× Bersihkan saringan 3" dan
 * rinciannya cuma di `title`: di layar sentuh rincian itu tak terjangkau sama
 * sekali, dan membuang SATU saringan dari tiga menuntut membuka dropdown yang
 * benar lalu mencari tombol bersihkan di dalamnya. "Bersihkan semua" tetap
 * ada, tetapi hanya ketika saringannya memang lebih dari satu.
 *
 * Urut dan Per baris BUKAN saringan: keduanya preferensi tampilan, tak pernah
 * muncul sebagai pil dan tak ikut dibatalkan.
 */

// Teks pil diambil dari tombol segmennya sendiri, bukan diketik ulang: satu
// sumber kalimat, dan terjemahannya ikut tanpa msgid kembar.
function teksSeg(sel, kunci, nilai) {
  const b = document.querySelector(`${sel} [data-${kunci}="${nilai}"]`);
  if (!b) return nilai;
  // Angka di tombolnya TIDAK ikut ke pil. Pil menyebut saringan yang sedang
  // dipasang, dan "Belum dilabeli 0" di sana terbaca seperti nama saringannya
  // memang begitu, padahal nolnya cuma isi sesaat yang berubah tiap muat.
  const n = b.querySelector('.seg-n');
  return (n ? b.textContent.replace(n.textContent, '') : b.textContent).trim();
}

function pilihSeg(sel, kunci, nilai) {
  document.querySelectorAll(`${sel} [data-${kunci}]`).forEach(
    b => b.toggleAttribute('data-on', b.dataset[kunci] === nilai));
}

function bersihkanSemua() {
  saring = 'semua'; dsf = DSF0; fkelas = ''; fbatch = ''; cari = '';
  pilihSeg('.ak-saring', 'saring', 'semua');
  pilihSeg('.ak-dsf', 'dsf', DSF0);
  selFKelas.value = '';
  if (selFBatch) selFBatch.value = '';
  const ci = el('ak-cari'); if (ci) ci.value = '';
  muat(1);
}

function pilSaring() {
  const out = [];
  if (saring !== 'semua') {
    out.push([teksSeg('.ak-saring', 'saring', saring),
              () => { saring = 'semua'; pilihSeg('.ak-saring', 'saring', 'semua'); }]);
  }
  if (dsf !== DSF0) {
    // Kalimatnya, bukan teks tombolnya: dipakai apa adanya, pil untuk dsf
    // "semua" berbunyi "All" -- dan pil yang berbunyi "semua" terbaca seperti
    // tak ada saringan sama sekali, padahal justru itu yang sedang dipasang
    // di tab Dataset. Kata-katanya sama persis dengan pil di kisi gambar.
    const kata = dsf === 'belum' ? T('belum masuk dataset')
      : dsf === 'di' ? T('di dataset') : T('termasuk di luar dataset');
    out.push([kata,
              () => { dsf = DSF0; pilihSeg('.ak-dsf', 'dsf', DSF0); }]);
  }
  if (fkelas) {
    out.push([T('kelas %(a1)s', {a1: fkelas}),
              () => { fkelas = ''; selFKelas.value = ''; }]);
  }
  if (fbatch) {
    out.push([T('unggahan %(a1)s', {a1: fbatch}),
              () => { fbatch = ''; if (selFBatch) selFBatch.value = ''; }]);
  }
  if (cari) {
    out.push([T('cari "%(a1)s"', {a1: cari}),
              () => { cari = ''; const ci = el('ak-cari'); if (ci) ci.value = ''; }]);
  }
  return out;
}

function gambarSaringPil() {
  const wadah = el('ak-saring-pil');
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

/* Kartu klip = kartu gambar, komponen yang SAMA.
 *
 * Sebelum ini keduanya dibangun sendiri-sendiri dan hasilnya beda di tiga hal
 * yang semuanya penting: kartu klip tak menampilkan nama berkas sama sekali
 * (hanya muncul di menu klik kanan, jadi tak terbaca saat memindai kisi),
 * kotak centangnya duduk di bilah bawah alih-alih di pojok gambar, dan
 * bingkainya digambar di kartu, bukan di gambarnya. Kini ia memakai .kartu-gbr
 * (lewat .akg-gbr), .kartu-pilih, dan .kartu-nama milik kisi gambar.
 *
 * Thumbnail-nya <a> SUNGGUHAN ke berkas klipnya, bukan <li> berpenangan klik:
 * dengan begitu ia bisa difokus papan ketik, Enter membukanya, dan
 * Ctrl/Cmd-klik atau klik tengah membuka klipnya di tab baru -- tiga hal yang
 * dulu mustahil karena satu-satunya jalan masuk adalah tombol "Lihat / label".
 * Klik biasa TETAP membuka overlay pelabelnya (href-nya dicegah), karena di
 * sanalah pekerjaannya; tab baru itu untuk menonton, bukan melabeli.
 */
function kartu(it) {
  const nama = it.rel.split('/').pop();
  const li = document.createElement('li');
  li.className = 'akg-kartu akg-klik';
  // title = identitas kartunya, sama seperti .card di kisi gambar.
  li.title = nama;
  li.setAttribute('aria-label', it.label
    ? T('%(a1)s, kelas %(a2)s', {a1: nama, a2: it.label})
    : T('%(a1)s, belum dilabeli', {a1: nama}));

  const gbr = document.createElement('div');
  gbr.className = 'akg-gbr';

  // Kotak centang di pojok KIRI-ATAS gambar, di luar tautannya: klik untuk
  // membuka dan klik untuk memilih tidak berebut area yang sama.
  if (cbSemua) {
    const lb = document.createElement('label');
    lb.className = 'kartu-pilih';
    const cb = document.createElement('input');
    cb.type = 'checkbox'; cb.className = 'kp-in';
    cb.checked = terpilih.has(it.rel);
    cb.setAttribute('aria-label', T('Pilih %(a1)s', {a1: nama}));
    cb.addEventListener('change', () => {
      if (cb.checked) terpilih.add(it.rel); else terpilih.delete(it.rel);
      perbaruiBulk();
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
  img.addEventListener('error', () => img.classList.add('akg-thumb-x'));
  a.appendChild(img);
  gbr.appendChild(a);

  const lab = document.createElement('span');
  if (it.label) {
    lab.className = 'akg-label';
    lab.style.background = warnaKelas(it.label, IDX_KELAS[it.label] ?? 0);
    lab.textContent = it.label;
  } else {
    lab.className = 'akg-label akg-label-x';
    lab.textContent = T('belum');
  }
  gbr.appendChild(lab);
  if (it.di_dataset) {
    const d = document.createElement('span');
    d.className = 'akg-ds'; d.textContent = T('dataset'); gbr.appendChild(d);
  }
  // Klip yang sudah diberi kotak potong ditandai. Posternya memang sudah
  // tampil terpotong, tetapi potongan yang rapat tak selalu kelihatan sebagai
  // potongan -- tanpa penanda, orang tak bisa tahu kotaknya sengaja atau
  // klipnya memang terekam begitu.
  if (Array.isArray(it.crop) && it.crop.length === 4) {
    const c = document.createElement('span');
    c.className = 'akg-crop';
    c.textContent = `${it.crop[2]}\u00d7${it.crop[3]}`;
    c.title = T('Dipotong jadi %(a1)s×%(a2)s', {a1: it.crop[2], a2: it.crop[3]});
    gbr.appendChild(c);
  }
  li.appendChild(gbr);

  // Nama berkas dipendekkan dari DEPAN, alasan yang sama dengan kisi gambar:
  // klip satu projek berbagi awalan panjang yang sama dan berbeda hanya di
  // ekornya (nomor potongan), jadi memotong dari belakang membuat semua kartu
  // menampilkan teks yang persis sama.
  const nm = document.createElement('div');
  nm.className = 'kartu-nama'; nm.title = nama;
  nm.textContent = nama.length <= 24 ? nama : '\u2026' + nama.slice(-23);
  li.appendChild(nm);

  // Tombol per kartu, sepola kisi gambar. Klik kiri pada kartu dan klik kanan
  // tetap ada dan tetap lebih cepat untuk pelabelan borongan, tapi keduanya
  // TAK TERLIHAT: orang yang datang dari projek gambar mencari tombol, dan
  // tidak menemukannya menyimpulkan fiturnya belum dibuat. Kata tombolnya ikut
  // memberi tahu ini pekerjaan baru atau perbaikan, tanpa harus membaca chip
  // kelas di atasnya dulu -- persis alasan kisi gambar memakai dua kata.
  const acts = document.createElement('div');
  acts.className = 'acts';

  const bLabel = document.createElement('button');
  bLabel.type = 'button';
  bLabel.className = 'btn pri';
  bLabel.textContent = it.label ? T('Perbaiki') : T('Labeli');
  bLabel.title = it.label
    ? T('Perbaiki label %(a1)s', {a1: it.label})
    : T('Buka pemutar dan mulai melabeli');
  bLabel.addEventListener('click', () => { location.href = urlLabeli(it.rel); });
  acts.appendChild(bLabel);

  // <a> sungguhan, bukan tombol: Ctrl/Cmd-klik dan klik tengah harus tetap
  // membuka klipnya di tab baru, alasan yang sama dengan thumbnail di atas.
  const bLihat = document.createElement('a');
  bLihat.className = 'btn';
  // Berkas klipnya apa adanya, untuk menonton atau mengunduh. Dibedakan dari
  // tombol utama yang membawa ke halaman labeler.
  bLihat.href = `/klip?ds=${EDS}&name=${enc(it.rel)}`;
  bLihat.target = '_blank';
  bLihat.rel = 'noopener';
  bLihat.textContent = T('Lihat');
  bLihat.title = T('Buka berkas klipnya di tab baru');
  acts.appendChild(bLihat);

  li.appendChild(acts);

  // Klik KIRI di mana pun pada kartu masuk ke HALAMAN labelernya. Dulu ini
  // membuka overlay: pemutar kecil melayang di atas kisi yang masih terlihat
  // separuh di belakangnya, tanpa alamat sendiri. Projek gambar tak pernah
  // bekerja begitu, dan kartunya pun membawa ke halaman, bukan ke popup.
  li.addEventListener('click', (e) => {
    // Kotak centang dan tombol punya tugasnya sendiri. `.acts` dijaga di sini,
    // bukan dengan stopPropagation di tiap tombol, supaya <a> "Lihat" tetap
    // dinavigasi peramban seperti tautan biasa.
    if (e.target.closest('input, label, .acts')) return;
    // Klik bertombol-rangkap dibiarkan jadi milik peramban: itulah cara
    // membuka klipnya di tab/jendela baru.
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    location.href = urlLabeli(it.rel);
  });
  // Klik KANAN: beri label, masukkan/keluarkan dataset, pilih -- tanpa membuka
  // pemutarnya. Melabeli 200 klip lewat overlay berarti 200 kali buka-tutup.
  li.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    menuKartu(e.clientX, e.clientY, it);
  });
  return li;
}

// ============================================================
// MENU KLIK KANAN kartu klip. Memakai ulang tampilan .ctx milik kanvas
// pelabel (app.css), supaya klik kanan terasa sama di seluruh aplikasi.
// ============================================================
const BOLEH_KELOLA = !!cbSemua;   // bilah borongan hanya dirender untuk pengelola
const ctxEl = document.createElement('div');
ctxEl.className = 'ctx';
document.body.appendChild(ctxEl);

function tutupMenu() { ctxEl.removeAttribute('data-on'); ctxEl.innerHTML = ''; }

/** `isi` = baris ['judul', teks] | ['pisah'] | ['aksi', teks, aktif, fn, bahaya]. */
function pasangMenu(x, y, isi) {
  ctxEl.innerHTML = '';
  for (const baris of isi) {
    if (baris[0] === 'pisah') { ctxEl.appendChild(document.createElement('hr')); continue; }
    if (baris[0] === 'judul') {
      const d = document.createElement('div');
      // baris[2] = kelas tambahan; 'judul-nama' mematikan huruf besar semua,
      // yang di label kelas membantu tetapi pada NAMA BERKAS justru merusak:
      // "clip_vid_t0001.mp4" jadi "CLIP_VID_T0001.MP4" dan tak lagi cocok
      // dengan apa yang tertulis di disk.
      d.className = baris[2] ? `judul ${baris[2]}` : 'judul';
      d.textContent = baris[1];
      ctxEl.appendChild(d);
      continue;
    }
    const [, teks, aktif, fn, bahaya] = baris;
    const b = document.createElement('button');
    b.type = 'button';
    b.disabled = !aktif;
    if (bahaya) b.setAttribute('data-bahaya', '');
    const sp = document.createElement('span');
    sp.textContent = teks;
    b.appendChild(sp);
    b.addEventListener('click', () => { tutupMenu(); fn(); });
    ctxEl.appendChild(b);
  }
  // Jangan sampai menunya terpotong tepi layar.
  ctxEl.setAttribute('data-on', '');
  const r = ctxEl.getBoundingClientRect();
  ctxEl.style.left = Math.max(8, Math.min(x, window.innerWidth - r.width - 8)) + 'px';
  ctxEl.style.top = Math.max(8, Math.min(y, window.innerHeight - r.height - 8)) + 'px';
}

function menuKartu(x, y, it) {
  const isi = [['judul', it.rel.split('/').pop(), 'judul-nama'],
               ['aksi', T('Buka labelernya'), true,
                () => { location.href = urlLabeli(it.rel); }, false]];
  const kelas = D.kelas || [];
  if (kelas.length) {
    isi.push(['pisah'], ['judul', T('Beri label')]);
    kelas.forEach(nama => isi.push(
      ['aksi', nama + (nama === it.label ? ' \u2713' : ''), nama !== it.label,
       () => setLabelKartu(it, nama), false]));
    isi.push(['aksi', T('Hapus label'), !!it.label,
              () => setLabelKartu(it, ''), true]);
  }
  if (BOLEH_KELOLA) {
    isi.push(['pisah']);
    if (it.di_dataset) {
      isi.push(['aksi', T('Keluarkan dari dataset'), true,
                () => keluarkanDataset([it.rel]), true]);
    } else {
      isi.push(['aksi', T('Tambah ke dataset'), !!it.label,
                () => kirimDataset([it.rel]), false]);
    }
    const sudah = terpilih.has(it.rel);
    isi.push(['aksi', sudah ? T('Batal pilih klip ini') : T('Pilih klip ini'), true,
              () => {
                if (sudah) terpilih.delete(it.rel); else terpilih.add(it.rel);
                render();
              }, false]);
  }
  pasangMenu(x, y, isi);
}

// Menunya tertutup oleh klik di mana pun, Escape, gulir, dan ubah ukuran.
// Gulir ditangkap pada fase CAPTURE: yang bergerak adalah .sisi-isi, bukan
// window, jadi pendengar biasa di window tak pernah terpanggil.
document.addEventListener('mousedown', (e) => {
  if (!ctxEl.contains(e.target)) tutupMenu();
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && ctxEl.hasAttribute('data-on')) { tutupMenu(); e.stopPropagation(); }
}, true);
document.addEventListener('scroll', tutupMenu, true);
window.addEventListener('resize', tutupMenu);

/** Beri/hapus label satu klip dari grid, tanpa membuka overlay. */
async function setLabelKartu(it, cls) {
  const r = await send(
    `/api/aksi/label?ds=${EDS}&klip=${enc(it.rel)}&label=${enc(cls)}`,
    { method: 'POST' });
  if (!r || !r.ok) { toast((r && r.error) || T('gagal menyimpan label')); return; }
  toast(r.label ? T('Label: %(a1)s', {a1: r.label}) : T('Label dihapus'));
  muat(meta.hal);        // angka ringkas & saringan tetap otoritatif dari server
}

async function keluarkanDataset(rels) {
  const r = await send(`/api/aksi/dataset/keluarkan?ds=${EDS}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ klip: rels }),
  });
  if (!r || !r.ok) { toast((r && r.error) || T('gagal mengeluarkan')); return; }
  toast(T('%(a1)s klip dikeluarkan', {a1: r.dikeluarkan || rels.length}));
  terpilih.clear();
  muat(meta.hal);
}

// Nomor halaman berjendela: 1, sekitar halaman kini (±2), dan terakhir, dengan
// "…" di selanya — sama polanya dengan pager grid gambar.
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

  // Per halaman
  const pp = document.createElement('div');
  pp.className = 'hal-pp'; pp.appendChild(document.createTextNode(T('Per halaman ')));
  const selPer = document.createElement('select');
  [24, 60, 120, 200].forEach(n => {
    const o = document.createElement('option'); o.value = n; o.textContent = n;
    if (n === meta.per) o.selected = true; selPer.appendChild(o);
  });
  selPer.addEventListener('change', () => { perPage = +selPer.value; muat(1); });
  pp.appendChild(selPer); halEl.appendChild(pp);

  // Rentang "a–b dari N"
  const info = document.createElement('span');
  info.className = 'hal-info';
  const a = meta.mulai + 1, b = meta.mulai + page.length;
  info.innerHTML = T('%(a1)s&ndash;%(a2)s dari %(a3)s <em>klip</em>', {
    a1: a.toLocaleString(LOCALE), a2: b.toLocaleString(LOCALE),
    a3: meta.n_tampil.toLocaleString(LOCALE)});
  halEl.appendChild(info);

  // Navigasi bernomor
  const nav = document.createElement('div'); nav.className = 'hal-nav';
  const arrow = (txt, ke, mati) => {
    const x = document.createElement('button');
    x.type = 'button'; x.className = 'hal-n'; x.textContent = txt;
    if (mati) x.setAttribute('data-mati', '');
    else x.addEventListener('click', ke);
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

  // Lompat ke halaman (saat banyak halaman)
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

function perbaruiBulk() {
  if (nPilihEl) nPilihEl.textContent = terpilih.size;
  if (btnBulkDs) btnBulkDs.disabled = terpilih.size === 0;
}

// -- saringan (muat ulang halaman 1) ----------------------------------------
document.querySelectorAll('.ak-saring [data-saring]').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.ak-saring [data-saring]').forEach(b => b.removeAttribute('data-on'));
    btn.setAttribute('data-on', ''); saring = btn.dataset.saring; muat(1);
  });
});
document.querySelectorAll('.ak-dsf [data-dsf]').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.ak-dsf [data-dsf]').forEach(b => b.removeAttribute('data-on'));
    btn.setAttribute('data-on', ''); dsf = btn.dataset.dsf; muat(1);
  });
});
selFKelas.addEventListener('change', () => { fkelas = selFKelas.value; muat(1); });

const selFBatch = el('ak-f-batch');
if (selFBatch) selFBatch.addEventListener('change', () => { fbatch = selFBatch.value; muat(1); });
const selUrut = el('ak-urut');
if (selUrut) selUrut.addEventListener('change', () => { urut = selUrut.value; muat(1); });
const cariForm = el('ak-cari-form');
if (cariForm) cariForm.addEventListener('submit', (e) => {
  e.preventDefault();
  cari = (el('ak-cari').value || '').trim();
  muat(1);
});

// -- pilih semua (halaman ini) + toolbar borongan ---------------------------
if (cbSemua) {
  cbSemua.addEventListener('change', () => {
    page.forEach(it => { if (cbSemua.checked) terpilih.add(it.rel); else terpilih.delete(it.rel); });
    render();
  });
}
if (btnBulkDs) {
  btnBulkDs.addEventListener('click', () => kirimDataset([...terpilih]));
}
const btnDsSemua = el('ak-ds-semua');
if (btnDsSemua) {
  btnDsSemua.addEventListener('click', async () => {
    // Daftar lengkap ada di server (peramban dipaginasi): kirim bendera, bukan rel.
    const r = await send(`/api/aksi/dataset?ds=${EDS}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ semua_berlabel: true, job: JOB }),
    });
    if (!r || !r.ok) { toast((r && r.error) || T('gagal memasukkan')); return; }
    toast(T('%(a1)s klip masuk dataset', {a1: r.ditambah || 0}));
    terpilih.clear();
    muat(meta.hal);
  });
}

async function kirimDataset(rels) {
  rels = [...new Set(rels)];
  if (!rels.length) { toast(T('Tidak ada klip untuk dimasukkan')); return; }
  const r = await send(`/api/aksi/dataset?ds=${EDS}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ klip: rels }),
  });
  if (!r || !r.ok) { toast((r && r.error) || T('gagal memasukkan')); return; }
  toast(T('%(a1)s klip masuk dataset', {a1: r.ditambah || 0}));
  terpilih.clear();
  muat(meta.hal);
}

// Pelabelan satu klip TIDAK lagi hidup di sini. Dulu ia overlay di halaman
// ini: pemutar kecil melayang di atas kisi yang masih terlihat separuh di
// belakangnya, tanpa alamat sendiri, jadi klip tak bisa ditautkan dan tombol
// Kembali peramban tak berlaku. Seluruh fungsinya pindah utuh ke /aksi/labeli
// (lihat aksi_labeli.js), halaman yang bentuknya sama dengan labeler gambar.


// -- editor kelas aksi (pemilik) ---------------------------------------------
(function editorKelas() {
  const buka = el('ak-set-kelas');
  const dlg = el('dlg-aksi');
  if (!buka || !dlg) return;
  const taKelas = el('aksi-kelas');
  const inNeg = el('aksi-negatif');
  const simpan = el('aksi-kelas-simpan');
  const tampilDlg = v => {
    dlg.hidden = !v;
    if (v) {
      taKelas.value = (D.kelas || []).join('\n');
      inNeg.value = D.negatif || '';
      setTimeout(() => taKelas.focus(), 30);
    }
  };
  buka.addEventListener('click', () => tampilDlg(true));
  el('dlg-aksi-tutup').addEventListener('click', () => tampilDlg(false));
  el('aksi-kelas-batal').addEventListener('click', () => tampilDlg(false));
  dlg.addEventListener('click', e => { if (e.target === dlg) tampilDlg(false); });
  simpan.addEventListener('click', async () => {
    const kelas = taKelas.value.split('\n').map(s => s.trim()).filter(Boolean);
    if (!kelas.length) { toast(T('Isi minimal satu kelas aksi')); return; }
    const negatif = (inNeg.value || '').trim();
    if (negatif && !kelas.includes(negatif)) {
      toast(T('Kelas negatif harus salah satu kelas di daftar')); return;
    }
    simpan.disabled = true;
    const r = await send(`/api/tugas/aksi?ds=${EDS}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ aksi: { kelas, negatif } }),
    });
    simpan.disabled = false;
    if (!r || !r.ok) { toast((r && r.error) || T('gagal menyimpan kelas')); return; }
    location.reload();
  });
})();

// Cermin keadaan awal ke kendali yang terlihat. Tanpa ini, kisi yang dibuka
// dari papan dengan &saring=belum menyaring dengan benar tetapi bilahnya
// menyorot "Semua" -- orang membaca saringan yang tidak sedang berlaku.
pilihSeg('.ak-saring', 'saring', saring);
pilihSeg('.ak-dsf', 'dsf', dsf);

render();
