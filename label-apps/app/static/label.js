'use strict';

/* Kanvas baca-saja.
   Penjaga sungguhannya di server (tugas.tolak_tulis); yang di sini semata
   supaya orang tidak menggambar setengah jam lalu kehilangan semuanya saat
   Simpan menolak. Karena itu ia menghentikan di pintu masuk penulisan, bukan
   menyembunyikan kanvasnya. */
const BACA_SAJA = document.body.hasAttribute('data-baca-saja');
/*
 * Kanvas anotasi.
 *
 * Alur auto-labeling mengikuti AnyLabeling dan itu disengaja: prompt menumpuk,
 * poligonnya muncul lebih dulu sebagai PRATINJAU, diperbaiki dengan +Point /
 * -Point, baru disahkan jadi objek dengan Finish Object. Tanpa tahap pratinjau,
 * setiap klik langsung mengotori daftar objek dan memperbaikinya jadi lebih
 * mahal daripada mengulang.
 *
 * Koordinat: semua bentuk disimpan dalam koordinat GAMBAR (piksel asli), bukan
 * koordinat layar. Zoom dan pan hanya mengubah cara menggambar. Tanpa disiplin
 * ini, hasil anotasi bergeser setiap kali orang mengubah zoom.
 */

const D = JSON.parse(document.getElementById('data-awal').textContent);

// Kelas STARTER projek yang tersimpan (kelas_awal). Didefinisikan di sini supaya
// sudah ada sebelum render pertama. Kelas tingkat PROJEK, bukan per-batch.
let kelasAwal = (D.kelas_awal || []).slice();

const S = {
  shapes: D.shapes.map(s => ({ ...s, points: s.points.map(p => [p[0], p[1]]) })),
  kelas: D.kelas.slice(),
  // KOSONG di awal, seperti unique_label_list AnyLabeling yang mulai tanpa
  // seleksi (label_widget.py:1914-1917). Dulu diisi kelas pertama abjad, dan
  // karena pindah gambar memuat ulang halaman, nilai itu selalu direset ke
  // situ — orang yang lupa mengklik ulang melabeli objek dengan kelas yang
  // sama sekali tidak ia maksud, tanpa satu pun peringatan.
  label: '',
  mode: 'p+',
  sel: -1,           // bentuk utama terpilih (untuk Text Editor & vertex)
  terpilih: [],      // SEMUA bentuk terpilih; Ctrl+klik menambah/mengurangi
  selv: -1,        // indeks titik terpilih, untuk Backspace
  zoom: 1, panx: 0, pany: 0,
  prompt: [],        // { x, y, label } — 1 = objek, 0 = bukan objek
  kotak: null,       // prompt kotak terakhir, dalam koordinat gambar
  pratinjau: null,   // { points } hasil SAM, belum jadi objek
  draft: null,       // poligon manual yang sedang digambar
  seret: null,
  kursor: null,      // posisi kursor dalam koordinat gambar, untuk garis silang
  undo: [],
  redo: [],
  flags: { ...(D.flags_gambar || {}) },
  // Catatan tingkat GAMBAR, berbeda dari catatan per objek
  // (other_data["image_text"], label_widget.py:1699).
  teksGambar: D.teks_gambar || '',
  hover: null,       // { i, v } vertex atau bentuk di bawah kursor
  sisi: null,        // { i, e, titik } sisi terdekat, untuk add_point_to_edge
  kotor: false,
  altDitekan: false, // Alt ditahan -> snapping ke titik awal dimatikan
  salinanSeret: null, // bayangan salinan saat seret klik kanan
  seretKanan: null,
  cerah: 1, kontras: 1,   // faktor tampilan, 1 = normal
  // Setelan menu View. Namanya mengikuti menu View AnyLabeling.
  v: { teks: false, grup: false, isi: true, silang: true,
       namaKelas: true, tanyaKelas: true, labelTerakhir: true, zoomTetap: false,
       autosave: true, keepPrev: false },
};

const c = document.getElementById('c');
const g = c.getContext('2d');
const wrap = document.getElementById('wrap');
const img = new Image();
const el = id => document.getElementById(id);

// Konteks navigasi (job + filter) yang membawa kita ke kanvas. Dipertahankan
// di TIAP tautan/aksi pindah gambar supaya panah kiri/kanan, daftar Files, dan
// URL tetap dalam subset yang sama — mis. hanya "belum dianotasi" di penugasan
// ini. Kosong kalau kanvas dibuka dari grid Dataset/Lihat: navigasi penuh.
const KONTEKS = (() => {
  try {
    const q = new URLSearchParams(location.search), p = new URLSearchParams();
    // Lingkup JOB (saring/dsf/bg) dan lingkup KISI Dataset (f/s/q/m/bt dan
    // kawan-kawannya) dua kosakata yang berbeda, dan keduanya harus ikut.
    // Daftar ini WAJIB sama dengan konteks_kisi.KUNCI_URL di sisi server:
    // kunci yang tertinggal di sini membuat panah PERTAMA benar lalu panah
    // kedua diam-diam kembali menyusuri seluruh projek.
    // 'ds' paling depan: ia yang menentukan PROJEK mana yang menjawab,
    // jadi panah kiri/kanan dan simpan tetap di projek tab ini walau tab
    // sebelah membuka projek lain.
    for (const k of ['ds', 'job', 'saring', 'dsf', 'bg', 'f', 's', 'q', 'm', 'bt']) {
      if (q.get(k)) p.set(k, q.get(k));
    }
    for (const k of ['c', 'x', 'tg', 'fl', 'sp', 'tu']) {
      for (const v of q.getAll(k)) p.append(k, v);
    }
    const s = p.toString();
    return s ? '&' + s : '';
  } catch (e) { return ''; }
})();
const urlLabel = (path) => '/label?path=' + encodeURIComponent(path) + KONTEKS;
const urlData = (path) => '/api/label-data?path=' + encodeURIComponent(path) + KONTEKS;

// Panah "kembali" mengarah ke halaman ASAL (job / papan anotasi / grid tempat
// labeler dibuka), bukan selalu ke grid. Halamannya ditangkap dari referrer
// SATU KALI saat masuk lalu disimpan per-tab; pindah antar gambar menulis ulang
// URL (pushState/location.href ke /label?path=...) tetapi itu BUKAN asal baru,
// jadi tujuan kembalinya tidak bergeser ke gambar sebelumnya. Referrer beda-
// situs atau kosong diabaikan — jatuh ke "/" seperti sebelumnya.
function _asalDariReferrer(ref, hrefSekarang) {
  if (!ref || /\/label(?:[/?#]|$)/.test(ref)) return null;   // kosong / masih di labeler
  try {
    const u = new URL(ref, hrefSekarang);
    if (u.origin !== new URL(hrefSekarang).origin) return null;
    return u.pathname + u.search;
  } catch (e) { return null; }
}
(function () {
  const bal = document.querySelector('.lab-balik');
  if (!bal) return;
  let asal = '/';
  try {
    const a = _asalDariReferrer(document.referrer, location.href);
    if (a) sessionStorage.setItem('labelapp_asal', a);
    asal = sessionStorage.getItem('labelapp_asal') || '/';
  } catch (e) { /* mode privat / referrer disembunyikan */ }
  bal.setAttribute('href', asal);
})();

// ---------------------------------------------------------------- warna kelas

// Rumus yang sama dengan cls_color di server, supaya warna sebuah kelas
// konsisten antara grid, thumbnail, dan kanvas.
function hashKode(s) {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return Math.abs(h);
}
// Palet kelas, SAMA PERSIS dengan PALET di render.py & versi.js. Warna yang
// kontrasnya besar dan beda jelas, bukan rona HSL yang nyaris serupa.
const PALET = [
  '#e6194b', '#3cb44b', '#4363d8', '#f58231', '#911eb4', '#008080',
  '#f032e6', '#9a6324', '#808000', '#e67e22', '#2980b9', '#c0392b',
  '#16a085', '#8e44ad', '#d35400', '#27ae60', '#2c3e50', '#e84393',
  '#00a8cc', '#f1c40f', '#6ab04c', '#eb4d4b', '#686de0', '#30336b',
];
// Grid warna untuk PEMILIH: 100+ warna kontras, teratur per kolom warna dasar
// (kolom merah, oranye, ..., ungu, lalu abu-abu), tiap kolom bergradasi dari
// terang ke gelap. Satu sumber (HUE_KOLOM x TINGKAT), dicerminkan konsepnya di
// versi.js. Nilai disimpan sebagai hex supaya identik di server & kanvas.
function hslToHex(h, s, l) {
  s /= 100; l /= 100;
  const k = n => (n + h / 30) % 12;
  const a = s * Math.min(l, 1 - l);
  const f = n => {
    const c = l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)));
    return Math.round(255 * c).toString(16).padStart(2, '0');
  };
  return `#${f(0)}${f(8)}${f(4)}`;
}
const PALET_GRID = (() => {
  // 15 kolom warna + 1 kolom abu-abu. Hue dipilih supaya kolomnya terbaca
  // sebagai "merah/oranye/kuning/hijau/..." yang berbeda jelas.
  const hue = [0, 18, 32, 45, 60, 85, 135, 165, 190, 210, 230, 258, 280, 305, 330];
  const tingkat = [  // [lightness, saturation] terang -> gelap
    [78, 70], [66, 72], [55, 72], [46, 70], [38, 68], [30, 64], [22, 58],
  ];
  const kolom = hue.map(h => tingkat.map(([l, s]) => hslToHex(h, s, l)));
  // Kolom abu-abu: dari terang ke gelap, tanpa saturasi.
  kolom.push(tingkat.map(([l]) => hslToHex(0, 0, l)));
  return kolom;                       // 16 kolom x 7 = 112 warna
})();

// Warna identitas kelas pilihan projek (dari server) DIGABUNG suntingan lokal
// yang belum sempat termuat ulang. Dipakai lebih dulu sebelum palet.
const KELAS_WARNA = Object.assign({}, D.kelas_warna || {});
/* Warna sebuah kelas: warna pilihan projek kalau ada, kalau tidak dari palet
   menurut hash nama. Grup objek ('grup:<id>') tetap pakai rona hash lama —
   itu pewarnaan instance, bukan identitas kelas. */
function warna(label, alpha) {
  const s = String(label);
  if (!s.startsWith('grup:')) {
    const o = hexKeRgba(KELAS_WARNA[s], alpha);
    if (o) return o;
    return hexKeRgba(PALET[hashKode(s) % PALET.length], alpha);
  }
  const h = (hashKode(s) % 997) / 997 * 360;
  return `hsla(${h.toFixed(0)},62%,55%,${alpha})`;
}

/* Warna HEX "#rrggbb" -> string rgba() dengan alpha. null kalau bukan hex 6
   digit — supaya pemanggil bisa jatuh ke warna hash. */
function hexKeRgba(hex, alpha) {
  const m = /^#?([0-9a-fA-F]{6})$/.exec(String(hex == null ? '' : hex).trim());
  if (!m) return null;
  const n = parseInt(m[1], 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha == null ? 1 : alpha})`;
}

/* Warna satu keypoint. UTAMAKAN warna[slot] dari template — itulah skema sisi
   yang ditetapkan saat impor YOLO-pose (kiri merah / kanan toska / tengah
   kuning, diturunkan dari flip_idx) — dan jatuh ke hash nama kalau template tak
   punya warna untuk slot itu. Dipakai baik di titik maupun di garis skeleton
   supaya kanvas memperlihatkan kiri-kanan seperti alat anotasi Roboflow. */
function warnaKp(label, alpha) {
  const tpl = skelTpl();
  const t = tpl.titik || [], w = tpl.warna || [];
  const i = t.indexOf(label);
  if (i >= 0 && w[i]) { const c = hexKeRgba(w[i], alpha); if (c) return c; }
  return warna(label, alpha);
}

/*
 * Gaya seleksi mengikuti bawaan AnyLabeling (~/.anylabelingrc):
 *   select_line_color [255,255,255,255]  vertex_fill_color [0,255,0,255]
 *   hvertex_fill_color [255,255,255,255] point_size 8
 * Warna isian tetap per kelas, bukan hijau seragam seperti AnyLabeling —
 * dengan banyak kelas itu jauh lebih terbaca, dan warnanya sama dengan grid.
 */
const GARIS_PILIH = 'rgba(255,255,255,1)';
const ISI_VERTEX = 'rgba(0,255,0,1)';
const UKURAN_TITIK = 8;
/* Konstanta ini nilainya diambil dari canvas.py AnyLabeling, bukan dikarang:
     epsilon = 10.0   ambang sentuh vertex/sisi, dibagi zoom supaya makin
                      presisi saat gambar diperbesar
     MOVE_SPEED = 5.0 langkah geser dengan tombol panah                     */
const EPSILON = 10.0;
const MOVE_SPEED = 5.0;

// ---------------------------------------------------------------- transform

const keLayarX = x => x * S.zoom + S.panx;
const keLayarY = y => y * S.zoom + S.pany;
const keGambarX = x => (x - S.panx) / S.zoom;
/* Setara out_off_pixmap + bounded_move_* di canvas.py: titik tidak boleh keluar
   gambar. Tanpa ini objek bisa diseret ke luar dan anotasinya jadi tidak sah —
   koordinat negatif atau melebihi lebar gambar. */
const kurungX = x => Math.min(Math.max(x, 0), D.W);
const kurungY = y => Math.min(Math.max(y, 0), D.H);
const keGambarY = y => (y - S.pany) / S.zoom;

function ukur() { c.width = wrap.clientWidth; c.height = wrap.clientHeight; }

function muatKeLayar() {
  S.zoomManual = false;
  S.zoom = Math.min(c.width / D.W, c.height / D.H) * 0.96;
  S.panx = (c.width - D.W * S.zoom) / 2;
  S.pany = (c.height - D.H * S.zoom) / 2;
  gambar();
}

/* Fit Width (label_widget.py:623-630, Ctrl+Shift+F). Untuk gambar tinggi-sempit,
   muat-jendela membuang seluruh lebar layar. */
function muatKeLebar() {
  S.zoomManual = false;
  S.zoom = (c.width / D.W) * 0.96;
  S.panx = (c.width - D.W * S.zoom) / 2;
  S.pany = 0;
  gambar();
}

function zoomDi(faktor, cx, cy) {
  S.zoomManual = true;             // sejak ini, ubah ukuran jendela tidak memaskan ulang
  const gx = keGambarX(cx), gy = keGambarY(cy);
  S.zoom = Math.min(Math.max(S.zoom * faktor, 0.05), 40);
  S.panx = cx - gx * S.zoom;
  S.pany = cy - gy * S.zoom;
  gambar();
}

// ---------------------------------------------------------------- gambar

/*
 * Gambar ulang dibatasi satu bingkai layar, meniru _update_interval = 0.016 di
 * canvas.py:96-97. Setiap gerakan tetikus dulu memicu penggambaran penuh; pada
 * gambar 4080 piksel dengan banyak poligon itu terasa berat. Permintaan yang
 * datang di tengah bingkai tidak dibuang, hanya digabung ke bingkai berikutnya.
 */
let bingkaiMenunggu = false;

function gambar() {
  if (bingkaiMenunggu) return;
  bingkaiMenunggu = true;
  requestAnimationFrame(() => { bingkaiMenunggu = false; gambarSekarang(); tampilZoom(); });
}

/* Perbesaran sekarang, di dok bawah. Dulu tidak pernah ditampilkan sama sekali:
   setelah beberapa kali Ctrl+roda tidak ada yang bisa dibaca untuk tahu apakah
   yang terlihat 100% atau 340%. */
function tampilZoom() {
  const n = el('lab-zoom');
  if (n) n.textContent = Math.round(S.zoom * 100) + '%';
}

function gambarSekarang() {
  g.clearRect(0, 0, c.width, c.height);
  if (img.complete && img.naturalWidth) {
    g.imageSmoothingEnabled = S.zoom < 4;
    // Kecerahan dan kontras hanya mengenai GAMBARNYA, tidak pernah mengenai
    // bentuk — kalau bentuknya ikut meredup, warnanya tidak lagi menandakan
    // kelas. Filter selalu diterapkan pada citra asli, jadi tidak menumpuk,
    // sama seperti BrightnessContrastDialog yang selalu memakai self.img.
    const perluFilter = S.cerah !== 1 || S.kontras !== 1;
    if (perluFilter) g.filter = `brightness(${S.cerah}) contrast(${S.kontras})`;
    g.drawImage(img, S.panx, S.pany, D.W * S.zoom, D.H * S.zoom);
    if (perluFilter) g.filter = 'none';
  }

  // Sorot instance pose DI BAWAH kursor (mode Sunting): bagian LUAR bbox-nya
  // digelapkan ("lampu sorot" Roboflow), jadi hanya wilayah instance yang
  // bercahaya normal. Digambar sesudah citra tetapi SEBELUM rangka & titik,
  // supaya keduanya tetap tajam dan tidak ikut digelapkan.
  if (poseProjek() && S.mode === 'edit' && img.complete && img.naturalWidth) {
    const gidS = gidSorotHover();
    if (gidS != null) sorotInstanceDalamBbox(gidS);
  }

  // Garis skeleton digambar DULU supaya titik keypoint menimpanya.
  gambarSkeleton();

  S.shapes.forEach((s, i) => {
    if (terlihat(s)) gambarBentuk(s, S.terpilih.includes(i));
  });

  if (S.v.grup) gambarPenandaGrup();
  if (S.pratinjau) gambarPratinjau(S.pratinjau);
  if (S.salinanSeret) gambarBayanganSalinan();
  if (S.draft) gambarDraft(S.draft);
  if (S.seret && S.seret.jenis.startsWith('kotak')) gambarKotakSeret(S.seret);
  if (S.seret && S.seret.jenis === 'lingkaran') gambarLingkaranSeret(S.seret);
  if (S.kotak && S.pratinjau) gambarKotakGambar(S.kotak);
  S.prompt.forEach(p => titikPrompt(p));
  if (S.sisi) gambarSisiDisorot(S.sisi);
  if (S.kursor && S.v.silang) garisSilang(S.kursor);
}

/*
 * Penanda grup, meniru canvas.py:757-801: satu kotak PUTUS-PUTUS #EEEEEE
 * membungkus seluruh anggota grup, dan titik berwarna di pusat tiap anggota.
 * Dulu di sini hanya ada tulisan "grup N" di atas tiap bentuk, sehingga anggota
 * satu grup tidak pernah terlihat sebagai satu kesatuan.
 */
function gambarPenandaGrup() {
  const grup = new Map();
  S.shapes.forEach((s, i) => {
    if (s.group_id == null || !terlihat(s)) return;
    if (!grup.has(s.group_id)) grup.set(s.group_id, []);
    grup.get(s.group_id).push(i);
  });
  grup.forEach((anggota, gid) => {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    const w = warna('grup:' + gid, 1);
    anggota.forEach(i => {
      const p = titikTampil(S.shapes[i]);
      const xs = p.map(a => a[0]), ys = p.map(a => a[1]);
      const a0 = Math.min(...xs), b0 = Math.min(...ys);
      const a1 = Math.max(...xs), b1 = Math.max(...ys);
      x0 = Math.min(x0, a0); y0 = Math.min(y0, b0);
      x1 = Math.max(x1, a1); y1 = Math.max(y1, b1);
      bulatan((a0 + a1) / 2, (b0 + b1) / 2, 3.5, w, w);
    });
    if (!isFinite(x0)) return;
    g.save();
    g.setLineDash([5, 4]);
    g.strokeStyle = '#EEEEEE';
    g.lineWidth = 1;
    g.strokeRect(keLayarX(x0), keLayarY(y0),
                 (x1 - x0) * S.zoom, (y1 - y0) * S.zoom);
    g.restore();
  });
}

/*
 * Padanan Canvas.is_visible (canvas.py:204-206). SATU sumber kebenaran, dan
 * ia menggerbangi penggambaran SEKALIGUS seluruh uji sentuh.
 *
 * Dulu penyembunyian hanya mematikan penggambaran, sementara pemilihan dan
 * sorotan memeriksa hal lain — sehingga bentuk yang tidak terlihat masih bisa
 * diklik dan DISERET. Perubahan yang tidak kasatmata, langsung diautosave.
 */
function terlihat(s) { return !s.sembunyi; }

function jalur(p) {
  g.beginPath();
  g.moveTo(keLayarX(p[0][0]), keLayarY(p[0][1]));
  for (let i = 1; i < p.length; i++) g.lineTo(keLayarX(p[i][0]), keLayarY(p[i][1]));
  g.closePath();
}

function gambarBentuk(s, terpilih) {
  const p = titikTampil(s);
  const disorot = S.hover && S.hover.i === S.shapes.indexOf(s);
  const lebar = terpilih ? 2.5 : (disorot ? 2.4 : 1.6);

  // `point` tidak punya garis maupun isian — di AnyLabeling vertex-nya SELALU
  // digambar, bahkan saat bentuknya tidak terpilih (shape.py:187-189).
  if (s.shape_type === 'point') {
    const [x, y] = p[0];
    const r = UKURAN_TITIK / 2 + (terpilih ? 1.5 : 0);
    // Keypoint pose (punya group_id) digambar menurut visibilitasnya menurut
    // semantik Roboflow: VISIBLE (v2) titik terisi, OCCLUDED (v1) tanda X,
    // DELETED (v0) hantu pudar — slotnya tetap disimpan, tak pernah dibuang.
    // Titik biasa (tanpa group) tetap seperti AnyLabeling. Warna titik pose
    // diambil dari template (warna[slot] = sisi kiri/kanan/tengah) lewat
    // warnaKp, jadi kanvas memperlihatkan skema warna impor Roboflow.
    const kp = s.group_id != null && s.flags && s.flags.v != null;
    const v = kp ? vKp(s) : 2;
    const ckp = kp ? warnaKp(s.label, 1) : warna(s.label, 1);
    if (v === 0) {
      g.save(); g.globalAlpha = 0.45;
      bulatan(x, y, r, 'rgba(150,150,150,.5)', '#bbb');
      g.restore();
    } else if (v === 1) {
      // Occluded = X (bukan cincin), seperti alat anotasi Roboflow.
      silang(x, y, r + 0.5, terpilih ? GARIS_PILIH : ckp, terpilih ? 2.6 : 2);
    } else {
      bulatan(x, y, r, terpilih ? '#fff' : ckp,
              terpilih ? GARIS_PILIH : '#fff');
    }
    gambarTeksBentuk(s, p);
    return;
  }
  if (p.length < 2) return;

  if (TERTUTUP.has(s.shape_type)) {
    jalur(p);
    // Kotak instance pose TIDAK dibanjiri warna — seperti Roboflow, bagian
    // dalamnya dibiarkan bersih (disorot dengan mencerahkan saat hover). Banjir
    // 0.2 itu persis yang bikin "ga enak dipandang" di pratinjau. Garisnya tetap
    // digambar di bawah. Kotak/poligon biasa tetap diisi seperti dulu.
    const poseBbox = s.shape_type === 'rectangle' && s.group_id != null && poseProjek();
    if (!poseBbox) {
      g.fillStyle = warna(s.label, terpilih ? 0.38 : 0.2);
      g.fill();
    }
  } else {
    // line dan linestrip TIDAK ditutup dan tidak diisi: jalurnya memang
    // terbuka (shape.py:176-185).
    g.beginPath();
    g.moveTo(keLayarX(p[0][0]), keLayarY(p[0][1]));
    for (let i = 1; i < p.length; i++) g.lineTo(keLayarX(p[i][0]), keLayarY(p[i][1]));
  }
  g.strokeStyle = terpilih ? GARIS_PILIH : warna(s.label, 1);
  g.lineWidth = lebar;
  g.stroke();
  gambarTeksBentuk(s, p);
  if (terpilih) {
    // Titik TERSIMPAN untuk semua tipe, bukan hasil pemekaran — di AnyLabeling
    // vertexnya digambar `for i in range(len(self.points))` (shape.py:165-167).
    // Rectangle karena itu punya DUA pegangan, bukan empat. Dulu di sini
    // dipakai titik yang sudah dimekarkan, sehingga rectangle menampilkan empat
    // pegangan padahal hanya dua yang bisa diseret, dan penanda titik terpilih
    // menyorot sudut yang salah karena indeksnya beda ruang.
    s.points.forEach(([x, y], v) => bulatan(x, y, UKURAN_TITIK / 2,
      v === S.selv ? '#fff' : ISI_VERTEX, GARIS_PILIH));
  }
}

/**
 * Tulisan di atas bentuk.
 *
 * "Show Texts" di AnyLabeling menggambar shape.text — isi Text Editor — bukan
 * nama kelas (canvas.py:832-855). Dulu saklar itu di sini menampilkan nama
 * kelas, sehingga catatan per objek yang justru dijaga bolak-balik tidak pernah
 * terlihat di kanvas. Nama kelas tetap bisa ditampilkan, tetapi lewat saklarnya
 * sendiri — itu tambahan kita, bukan bawaan AnyLabeling.
 */
function gambarTeksBentuk(s, p) {
  if (!S.v.teks && !S.v.grup && !S.v.namaKelas) return;
  const bagian = [];
  if (S.v.namaKelas) bagian.push(s.label || T('(tanpa kelas)'));
  if (S.v.teks && s.text) bagian.push(s.text);
  if (S.v.grup && s.group_id != null) bagian.push('grup ' + s.group_id);
  if (!bagian.length) return;
  const xs = p.map(a => a[0]), ys = p.map(a => a[1]);
  const t = bagian.join(' · ');
  g.font = '600 11px ui-sans-serif, sans-serif';
  const lb = g.measureText(t).width + 8;
  const tx = keLayarX(Math.min(...xs)), ty = keLayarY(Math.min(...ys)) - 4;
  g.fillStyle = 'rgba(20,30,45,.78)';
  g.fillRect(tx, ty - 14, lb, 15);
  g.fillStyle = '#fff';
  g.fillText(t, tx + 4, ty - 3);
}

/*
 * Enam tipe bentuk AnyLabeling (shape.py:89-103) dan jumlah titik minimalnya.
 * Angka ini yang menentukan kapan sebuah bentuk selesai digambar.
 */
const JENIS_BENTUK = {
  polygon: 3, rectangle: 2, circle: 2, line: 2, linestrip: 2, point: 1,
};
// Bentuk yang punya bagian dalam: hanya ini yang diisi warna dan bisa dipilih
// dengan mengklik tengahnya. Padanan Shape.contains_point, yang untuk
// line/point/linestrip memang hampir selalu False (path-nya tanpa area).
const BERISI = new Set(['polygon', 'rectangle', 'circle']);
const TERTUTUP = new Set(['polygon', 'rectangle', 'circle']);
// Padanan Shape.can_add_point() (shape.py:116-118).
const DAPAT_SISIP = new Set(['polygon', 'linestrip']);
const SISI_LINGKARAN = 32;

/*
 * Titik yang DISIMPAN -> titik yang DIGAMBAR.
 *
 * Rectangle dan circle disimpan 2 titik mengikuti konvensi labelme; pemekaran
 * di sini hanya untuk menggambar. Memisahkan keduanya itu penting: pernah
 * terjadi rectangle 2 titik buatan AnyLabeling tersimpan balik jadi 4 titik,
 * dan berkasnya tidak bisa dibuka lagi di desktop.
 */
function titikTampil(s) {
  const p = s.points;
  if (s.shape_type === 'rectangle' && p.length === 2) {
    return [[p[0][0], p[0][1]], [p[1][0], p[0][1]], [p[1][0], p[1][1]], [p[0][0], p[1][1]]];
  }
  if (s.shape_type === 'circle' && p.length === 2) {
    const r = Math.hypot(p[1][0] - p[0][0], p[1][1] - p[0][1]);
    return Array.from({ length: SISI_LINGKARAN }, (_, i) => {
      const a = i / SISI_LINGKARAN * Math.PI * 2;
      return [p[0][0] + r * Math.cos(a), p[0][1] + r * Math.sin(a)];
    });
  }
  return p;
}

function gambarPratinjau(pv) {
  jalur(pv.points);
  g.fillStyle = 'rgba(56,209,106,.22)';
  g.fill();
  g.strokeStyle = '#38d16a';
  g.lineWidth = 2;
  g.setLineDash([7, 4]);
  g.stroke();
  g.setLineDash([]);
  pv.points.forEach(([x, y]) => bulatan(x, y, 3, '#fff', '#38d16a'));
}

function gambarDraft(d) {
  const p = d.points;
  if (!p.length) return;
  const jenis = d.jenis || 'polygon';
  g.beginPath();
  g.moveTo(keLayarX(p[0][0]), keLayarY(p[0][1]));
  for (let i = 1; i < p.length; i++) g.lineTo(keLayarX(p[i][0]), keLayarY(p[i][1]));
  if (d.hover) g.lineTo(keLayarX(d.hover[0]), keLayarY(d.hover[1]));
  // Hanya poligon yang diisi saat digambar (fill_drawing di AnyLabeling hanya
  // berlaku untuk create_mode "polygon"); garis dan polyline memang terbuka.
  if (S.v.isi && jenis === 'polygon' && p.length > 2) {
    g.fillStyle = warna(S.label, 0.2);
    g.fill();
  }
  g.strokeStyle = warna(S.label, 1);
  g.lineWidth = 1.8;
  g.setLineDash([5, 4]);
  g.stroke();
  g.setLineDash([]);
  p.forEach(([x, y], i) => {
    // Titik pertama disorot lebih besar saat poligon sudah bisa ditutup —
    // padanan highlight_vertex(0, NEAR_VERTEX) saat snapping aktif, yang di
    // AnyLabeling jadi satu-satunya penanda "klik di sini untuk menutup".
    const siapTutup = jenis === 'polygon' && i === 0 && p.length > 2 && !S.altDitekan;
    bulatan(x, y, siapTutup ? 7 : 3.5, siapTutup ? ISI_VERTEX : '#fff',
            siapTutup ? '#fff' : warna(S.label, 1));
  });
}

function gambarKotakSeret(k) {
  g.strokeStyle = '#fff'; g.lineWidth = 1.4; g.setLineDash([6, 4]);
  g.strokeRect(Math.min(k.x0, k.x1), Math.min(k.y0, k.y1),
               Math.abs(k.x1 - k.x0), Math.abs(k.y1 - k.y0));
  g.setLineDash([]);
}

/* Bayangan salinan saat seret klik kanan: putus-putus supaya jelas ini belum
   jadi objek, dan belum tentu jadi — bergantung pilihan di menu. */
function gambarBayanganSalinan() {
  g.save();
  g.setLineDash([6, 4]);
  g.strokeStyle = '#fff';
  g.lineWidth = 1.8;
  S.salinanSeret.forEach(a => {
    const s = S.shapes[a.i];
    const p = titikTampil({ ...s, points: a.pts });
    if (s.shape_type === 'point') {
      bulatan(p[0][0], p[0][1], UKURAN_TITIK / 2, 'rgba(255,255,255,.6)', '#fff');
      return;
    }
    g.beginPath();
    g.moveTo(keLayarX(p[0][0]), keLayarY(p[0][1]));
    for (let i = 1; i < p.length; i++) g.lineTo(keLayarX(p[i][0]), keLayarY(p[i][1]));
    if (TERTUTUP.has(s.shape_type)) g.closePath();
    g.stroke();
  });
  g.restore();
  g.setLineDash([]);
}

function gambarLingkaranSeret(k) {
  const r = Math.hypot(k.x1 - k.x0, k.y1 - k.y0);
  g.strokeStyle = '#fff'; g.lineWidth = 1.4; g.setLineDash([6, 4]);
  g.beginPath();
  g.arc(k.x0, k.y0, r, 0, 6.2832);
  g.stroke();
  g.setLineDash([]);
}

function gambarKotakGambar(b) {
  g.strokeStyle = 'rgba(255,255,255,.5)'; g.lineWidth = 1; g.setLineDash([4, 4]);
  g.strokeRect(keLayarX(b[0]), keLayarY(b[1]),
               (b[2] - b[0]) * S.zoom, (b[3] - b[1]) * S.zoom);
  g.setLineDash([]);
}

function bulatan(x, y, r, isi, garis) {
  g.beginPath();
  g.arc(keLayarX(x), keLayarY(y), r, 0, 6.2832);
  g.fillStyle = isi; g.fill();
  g.strokeStyle = garis; g.lineWidth = 1.5; g.stroke();
}

/* Tanda silang (X) pada koordinat gambar — penanda keypoint OCCLUDED, meniru
   alat anotasi Roboflow (titiknya ADA tapi tertutup objek lain). Dibedakan
   tegas dari titik visible (bulatan terisi) supaya status terbaca sekilas. */
function silang(x, y, r, garis, lebar) {
  const cx = keLayarX(x), cy = keLayarY(y);
  g.save();
  g.strokeStyle = garis; g.lineWidth = lebar || 2; g.lineCap = 'round';
  g.beginPath();
  g.moveTo(cx - r, cy - r); g.lineTo(cx + r, cy + r);
  g.moveTo(cx + r, cy - r); g.lineTo(cx - r, cy + r);
  g.stroke();
  g.restore();
}

function titikPrompt(p) {
  bulatan(p.x, p.y, 5, p.label ? '#38d16a' : '#e8483a', '#fff');
}

/* Sisi yang disorot ditandai, dan calon titik baru ditampilkan sebagai kotak
   kecil — di AnyLabeling titik yang sedang digeser digambar P_SQUARE. */
function gambarSisiDisorot(sisi) {
  const p = S.shapes[sisi.i].points;
  const a = p[sisi.e], b = p[(sisi.e + 1) % p.length];
  g.strokeStyle = '#fff';
  g.lineWidth = 3;
  g.beginPath();
  g.moveTo(keLayarX(a[0]), keLayarY(a[1]));
  g.lineTo(keLayarX(b[0]), keLayarY(b[1]));
  g.stroke();
  const x = keLayarX(sisi.titik[0]), y = keLayarY(sisi.titik[1]);
  g.fillStyle = ISI_VERTEX;
  g.strokeStyle = '#fff';
  g.lineWidth = 1.5;
  g.fillRect(x - 4, y - 4, 8, 8);
  g.strokeRect(x - 4, y - 4, 8, 8);
}

function garisSilang(k) {
  const x = keLayarX(k[0]), y = keLayarY(k[1]);
  g.strokeStyle = 'rgba(56,209,106,.55)';
  g.lineWidth = 1;
  g.setLineDash([5, 4]);
  g.beginPath();
  // Membentang sepanjang gambar, bukan sepanjang kanvas (canvas.py:866-873).
  const x0 = keLayarX(0), x1 = keLayarX(D.W);
  const y0 = keLayarY(0), y1 = keLayarY(D.H);
  g.moveTo(x0, y); g.lineTo(x1, y);
  g.moveTo(x, y0); g.lineTo(x, y1);
  g.stroke();
  g.setLineDash([]);
}

// ---------------------------------------------------------------- hit test

/* Padanan Shape.nearest_vertex (shape.py:234-245): JARAK sesungguhnya, dan
   yang dikembalikan adalah titik TERDEKAT. Dulu daerah tangkapnya kotak
   (di sudutnya 1,41x lebih longgar) dan yang menang titik ber-indeks terkecil,
   bukan yang paling dekat — terasa saat dua titik berdempetan. */
function vertexTerdekatPada(s, gx, gy, r) {
  let terbaik = null, jarakMin = Infinity;
  for (let v = 0; v < s.points.length; v++) {
    const d = Math.hypot(s.points[v][0] - gx, s.points[v][1] - gy);
    if (d <= r && d < jarakMin) { jarakMin = d; terbaik = v; }
  }
  return terbaik;
}

function sisiTerdekatPada(s, gx, gy, r) {
  if (!DAPAT_SISIP.has(s.shape_type)) return null;
  const p = s.points;
  const nSisi = TERTUTUP.has(s.shape_type) ? p.length : p.length - 1;
  for (let j = 0; j < nSisi; j++) {
    const a = p[j], b = p[(j + 1) % p.length];
    const dx = b[0] - a[0], dy = b[1] - a[1];
    const pj = dx * dx + dy * dy;
    if (pj === 0) continue;
    let t = ((gx - a[0]) * dx + (gy - a[1]) * dy) / pj;
    t = Math.min(Math.max(t, 0), 1);
    const cx = a[0] + t * dx, cy = a[1] + t * dy;
    if (Math.hypot(gx - cx, gy - cy) < r) return { e: j, titik: [cx, cy] };
  }
  return null;
}

/*
 * Satu penelusuran untuk semua sorotan — meniru urutan canvas.py:351-395:
 * bentuk ditelusuri DARI ATAS, dan untuk TIAP bentuk diuji titik -> sisi ->
 * isi, lalu berhenti. Dulu ketiganya ditelusuri sebagai tiga sapuan terpisah,
 * sehingga titik milik bentuk di bawah mengalahkan isi bentuk yang ada di
 * atasnya.
 */
function sorotDi(gx, gy) {
  const r = EPSILON / S.zoom;
  for (let i = S.shapes.length - 1; i >= 0; i--) {
    const s = S.shapes[i];
    if (!terlihat(s)) continue;
    const v = vertexTerdekatPada(s, gx, gy, r);
    if (v !== null) return { hover: { i, v }, sisi: null, jenis: 'titik', s };
    const e = sisiTerdekatPada(s, gx, gy, r);
    if (e) return { hover: null, sisi: { i, e: e.e, titik: e.titik }, jenis: 'sisi', s };
    if (didalam(s, gx, gy)) return { hover: { i, v: -1 }, sisi: null, jenis: 'isi', s };
  }
  return { hover: null, sisi: null, jenis: null, s: null };
}

function dekatVertex(gx, gy) {
  const r = EPSILON / S.zoom;
  for (let i = S.shapes.length - 1; i >= 0; i--) {
    if (!terlihat(S.shapes[i])) continue;
    const v = vertexTerdekatPada(S.shapes[i], gx, gy, r);
    if (v !== null) return { i, v };
  }
  return null;
}

/* Padanan Shape.nearest_edge: sisi terdekat dalam jarak epsilon/zoom.
   Dipakai add_point_to_edge untuk menyisipkan titik di tengah sisi. */
function dekatSisi(gx, gy) {
  const r = EPSILON / S.zoom;
  for (let i = S.shapes.length - 1; i >= 0; i--) {
    const s = S.shapes[i];
    // Padanan Shape.can_add_point(): HANYA polygon dan linestrip yang boleh
    // disisipi titik. Rectangle dan circle bentuknya ditentukan 2 titik, dan
    // point tidak punya sisi.
    if (!terlihat(s) || !DAPAT_SISIP.has(s.shape_type)) continue;
    const p = s.points;
    // Sisi penutup (titik terakhir -> pertama) hanya ada pada bentuk tertutup;
    // linestrip terbuka, jadi sisinya satu lebih sedikit.
    const nSisi = TERTUTUP.has(s.shape_type) ? p.length : p.length - 1;
    for (let j = 0; j < nSisi; j++) {
      const a = p[j], b = p[(j + 1) % p.length];
      const dx = b[0] - a[0], dy = b[1] - a[1];
      const pj = dx * dx + dy * dy;
      if (pj === 0) continue;
      let t = ((gx - a[0]) * dx + (gy - a[1]) * dy) / pj;
      t = Math.min(Math.max(t, 0), 1);
      const cx = a[0] + t * dx, cy = a[1] + t * dy;
      if (Math.hypot(gx - cx, gy - cy) < r) {
        return { i, e: j, titik: [cx, cy] };
      }
    }
  }
  return null;
}

/* Padanan add_point_to_edge: sisipkan titik pada sisi yang sedang disorot,
   lalu jadikan vertex itu yang aktif — di AnyLabeling titik baru langsung
   bisa digeser (moving_shape = True). */
function tambahTitikDiSisi() {
  if (!S.sisi) { toast(T('Dekatkan kursor ke sisi poligon dulu (mode Sunting)')); return; }
  const { i, e, titik } = S.sisi;
  simpanUndo();
  S.shapes[i].points.splice(e + 1, 0, [kurungX(titik[0]), kurungY(titik[1])]);
  S.sel = i;
  S.selv = e + 1;
  S.sisi = null;
  tandaiKotor();
  render();
}

/* Padanan move_by_keyboard: panah menggeser objek terpilih sejauh MOVE_SPEED,
   tetap terkurung di dalam gambar. */
/*
 * move_by_keyboard (canvas.py:1081-1086) menggeser SELURUH bentuk terpilih,
 * bukan hanya satu. Riwayat urungkan dicatat sekali saat tombolnya DILEPAS
 * (keyReleaseEvent, canvas.py:1119-1126) — dulu setiap keydown mencatat, jadi
 * menahan panah satu detik mendorong puluhan entri dan menghapus seluruh
 * riwayat sebelumnya.
 */
let geserBerjalan = false;

function geserDenganPanah(dx, dy) {
  const idx = adaTerpilih() ? S.terpilih : (S.sel >= 0 ? [S.sel] : []);
  if (!idx.length) { toast(T('Pilih objeknya dulu')); return; }
  const semua = idx.flatMap(i => S.shapes[i].points);
  const xs = semua.map(a => a[0]), ys = semua.map(a => a[1]);
  dx = Math.min(Math.max(dx, -Math.min(...xs)), D.W - Math.max(...xs));
  dy = Math.min(Math.max(dy, -Math.min(...ys)), D.H - Math.max(...ys));
  if (!dx && !dy) return;
  if (!geserBerjalan) { simpanUndo(); geserBerjalan = true; }
  idx.forEach(i => {
    S.shapes[i].points = S.shapes[i].points.map(a => [a[0] + dx, a[1] + dy]);
  });
  tandaiKotor();
  render();
}

function didalam(s, gx, gy) {
  /*
   * Hanya bentuk yang punya bagian dalam yang bisa dipilih dengan mengklik
   * tengahnya. Untuk line, linestrip, dan point, Shape.contains_point di
   * AnyLabeling memakai path tanpa area sehingga hampir selalu False —
   * bentuk-bentuk itu memang dipilih lewat titiknya (nearest_vertex).
   */
  if (!BERISI.has(s.shape_type)) return false;
  if (s.shape_type === 'circle' && s.points.length === 2) {
    const [[cx, cy], [ex, ey]] = s.points;
    return Math.hypot(gx - cx, gy - cy) <= Math.hypot(ex - cx, ey - cy);
  }
  const p = titikTampil(s);
  let ada = false;
  for (let i = 0, j = p.length - 1; i < p.length; j = i++) {
    if (((p[i][1] > gy) !== (p[j][1] > gy)) &&
        (gx < (p[j][0] - p[i][0]) * (gy - p[i][1]) / (p[j][1] - p[i][1]) + p[i][0])) ada = !ada;
  }
  return ada;
}

/* Padanan select_shape_point(multiple_selection_mode) di canvas.py:
   Ctrl+klik menambahkan bentuk ke pilihan alih-alih menggantinya. */
function pilihBentuk(i, tambah) {
  if (i < 0) {
    if (!tambah) { S.sel = -1; S.terpilih = []; }
    return;
  }
  if (tambah) {
    const ada = S.terpilih.indexOf(i);
    if (ada >= 0) {
      S.terpilih.splice(ada, 1);
      S.sel = S.terpilih.length ? S.terpilih[S.terpilih.length - 1] : -1;
    } else {
      S.terpilih.push(i);
      S.sel = i;
    }
  } else {
    S.terpilih = [i];
    S.sel = i;
  }
}

/* Padanan canvas.py:503-512 — melepas satu bentuk dari seleksi tanpa
   mengosongkan sisanya. */
function batalPilih(i) {
  const k = S.terpilih.indexOf(i);
  if (k >= 0) S.terpilih.splice(k, 1);
  S.sel = S.terpilih.length ? S.terpilih[S.terpilih.length - 1] : -1;
  S.selv = -1;
}

const adaTerpilih = () => S.terpilih.length;

function bentukDi(gx, gy) {
  for (let i = S.shapes.length - 1; i >= 0; i--) {
    if (terlihat(S.shapes[i]) && didalam(S.shapes[i], gx, gy)) return i;
  }
  return -1;
}

// ---------------------------------------------------------------- riwayat

function simpanUndo() {
  S.undo.push(JSON.stringify(S.shapes));
  if (S.undo.length > 40) S.undo.shift();
  // Perubahan baru memutus cabang yang sudah diurungkan. Menyimpannya berarti
  // Ctrl+Y sesudah menggambar sesuatu yang lain akan melompat ke keadaan yang
  // tidak pernah ada.
  S.redo.length = 0;
}
function urungkan() {
  if (!S.undo.length) { toast(T('Tidak ada yang bisa diurungkan')); return; }
  S.redo.push(JSON.stringify(S.shapes));
  if (S.redo.length > 40) S.redo.shift();
  S.shapes = JSON.parse(S.undo.pop());
  S.sel = -1;
  S.terpilih = [];
  tandaiKotor();
  render();
}
/*
 * Ulangi — kebalikan urungkan.
 *
 * Sebelumnya tidak ada sama sekali: 40 langkah mundur, nol langkah maju. Satu
 * Ctrl+Z yang kelewat berarti menggambar ulang dari awal, dan itu justru
 * paling sering terjadi saat menggambar poligon berpuluh titik.
 */
function ulangi() {
  if (!S.redo.length) { toast(T('Tidak ada yang bisa diulangi')); return; }
  S.undo.push(JSON.stringify(S.shapes));
  if (S.undo.length > 40) S.undo.shift();
  S.shapes = JSON.parse(S.redo.pop());
  S.sel = -1;
  S.terpilih = [];
  tandaiKotor();
  render();
}
function tandaiKotor() {
  S.kotor = true;
  el('btn-simpan').setAttribute('data-kotor', '');
  status(T('Belum tersimpan'));
  jadwalkanAutosave();
}

/*
 * Autosave — begitu setiap objek sudah punya kelas, perubahan langsung ditulis
 * ke disk, seperti Roboflow. Tiga sifat yang dijaga:
 *
 *   1. Pratinjau SAM yang belum disahkan dengan F TIDAK pernah ikut tersimpan;
 *      ia hidup di S.pratinjau, bukan di S.shapes. Sama seperti AnyLabeling
 *      yang mengecualikan AUTOLABEL_* dari penyimpanan.
 *   2. Semuanya tetap bisa disunting sesudahnya. Salah klik atau salah nama
 *      kelas tinggal diperbaiki — tiap perbaikan menulis ulang, dan riwayat
 *      urungkan (40 langkah) tetap utuh.
 *   3. Objek tanpa kelas tidak memicu penyimpanan sama sekali, karena server
 *      memang menolaknya. Lebih baik diam daripada memunculkan galat berulang.
 *
 * Ditunda sesaat supaya menyeret titik tidak memicu puluhan permintaan.
 */
const JEDA_AUTOSAVE = 600;
let waktuAutosave = null;
const adaAnotasiAwal = (D.shapes || []).length > 0;

function jadwalkanAutosave() {
  clearTimeout(waktuAutosave);
  if (!S.v.autosave) return;
  if (S.shapes.some(s => !s.label)) return;
  // Menghapus objek terakhir pada gambar yang memang sudah beranotasi harus
  // ikut tersimpan. Tetapi gambar yang belum pernah dianotasi jangan diam-diam
  // ditandai "latar" hanya karena objeknya dibuat lalu dibatalkan.
  if (!S.shapes.length && !adaAnotasiAwal) return;
  waktuAutosave = setTimeout(() => { if (S.kotor) simpan(true); }, JEDA_AUTOSAVE);
}

// ---------------------------------------------------------------- mode

const NAMA_MODE = { 'p+': '+Point', 'p-': '−Point', rect: '+Rect',
                    kotak: 'Rectangle manual', poly: T('Poligon manual'),
                    circle: 'Circle', line: 'Line', linestrip: 'LineStrip',
                    point: 'Point', pose: 'Keypoint', edit: T('Sunting'),
                    geser: T('Geser') };
// Mode menggambar -> tipe bentuk yang dihasilkannya.
const JENIS_DARI_MODE = { poly: 'polygon', kotak: 'rectangle', circle: 'circle',
                          line: 'line', linestrip: 'linestrip', point: 'point' };
const NAMA_JENIS = { polygon: T('Poligon'), rectangle: 'Rectangle', circle: 'Circle',
                     line: 'Line', linestrip: 'LineStrip', point: 'Point' };

/* set_editing (canvas.py:234-239): berpindah ke mode menggambar melepas
   sorotan DAN pilihan. Tanpa itu, bentuk yang masih terpilih ikut bereaksi
   terhadap panah dan Delete padahal orang sudah beralih menggambar. */
function setMode(m) {
  S.mode = m;
  // Beralih KE alat AI juga memanaskan: gambar sering dibuka dengan alat
  // manual lebih dulu, dan tanpa ini pemanasannya terlewat sama sekali.
  if (MODE_AI.includes(m)) panaskanSam();
  S.draft = null;
  // 'geser' cuma memindahkan sudut pandang. Membuang pilihan di sini membuat
  // orang kehilangan objek yang sedang dikerjakan hanya karena menggeser
  // gambar untuk melihat sisi lainnya.
  if (m !== 'edit' && m !== 'geser') {
    S.hover = null; S.sisi = null; S.selv = -1;
    S.sel = -1; S.terpilih = [];
    petunjuk(null);
  }
  document.querySelectorAll('.tool[data-mode]').forEach(b => {
    b.toggleAttribute('data-on', b.dataset.mode === m);
  });
  ['p+', 'p-', 'rect'].forEach(k => {
    const b = el('ab-' + k);
    if (b) b.toggleAttribute('data-on', k === m);
  });
  wrap.dataset.mode = m;
  el('modeinfo').innerHTML = 'Mode: <b>' + NAMA_MODE[m] + '</b>';
  // Masuk/keluar mode Keypoint: mulai instance baru, tampilkan petunjuk titik.
  if (m === 'pose') { S.pose = null; petunjukPose(); }
  else if (S.pose) S.pose = null;
  gambar();
}

// ---------------------------------------------------------------- SAM

let samSibuk = false;

async function mintaSam(muatan) {
  if (samSibuk) return null;
  /* Popup saat klik SAM ditolak karena training sedang memakai GPU.
   *
   * Ini BUKAN galat, melainkan keadaan yang bisa dimengerti dan ada jalan
   * keluarnya, jadi ia tidak ditampilkan sebagai pesan merah sekilas.
   *
   * Dulu keadaan ini tidak pernah terlihat sama sekali: SAM diam-diam
   * diturunkan ke CPU, dan yang dirasakan orang cuma klik yang tiba-tiba
   * memakan 20 sampai 35 detik tanpa tahu sebabnya. Lebih buruk lagi,
   * inferensi di CPU itu memakan lebih dari 150% CPU di atas beban training,
   * dan pada 14 Desember 2026 kombinasi itu menghabiskan RAM mesin sampai
   * seluruh server tidak bisa diakses. Maka sekarang SAM tidak pernah
   * diturunkan ke CPU: kalau VRAM memang tidak cukup, permintaannya ditolak
   * dan orangnya diberi tahu apa adanya. */
  function popupGpuPenuh(alasan) {
    document.querySelector('.lb-gpu-tirai')?.remove();
    const tirai = document.createElement('div');
    tirai.className = 'lb-gpu-tirai';
    tirai.innerHTML = `
      <div class="lb-gpu-kartu" role="alertdialog" aria-modal="true"
           aria-labelledby="lb-gpu-judul">
        <div class="lb-gpu-atas">
          <div class="lb-gpu-ikon" aria-hidden="true">!</div>
          <div>
            <h3 class="lb-gpu-judul" id="lb-gpu-judul">${T('GPU sedang dipakai training')}</h3>
            <p class="lb-gpu-sub">${T('Pelabelan dengan SAM ditunda sebentar')}</p>
          </div>
        </div>
        <div class="lb-gpu-isi">
          <p>${T('Ada training berjalan di GPU server ini, dan sisa memorinya sedang tidak cukup untuk SAM. Training didahulukan supaya tidak gagal di tengah jalan.')}</p>
          <p><b>${T('SAM sengaja tidak dipindahkan ke CPU.')}</b> ${T('Di CPU satu klik bisa memakan 20 sampai 35 detik, dan bebannya justru membuat seluruh server melambat.')}</p>
          <p>${T('Yang bisa dilakukan:')}</p>
          <ul class="lb-gpu-daftar">
            <li>${T('Tunggu sampai trainingnya selesai, lalu klik lagi.')}</li>
            <li>${T('Atau hentikan training itu dari halaman Training kalau memang bisa ditunda.')}</li>
            <li>${T('Melabeli dengan kotak atau poligon manual tetap bisa dilakukan sekarang.')}</li>
          </ul>
          <div class="lb-gpu-teknis"></div>
        </div>
        <div class="lb-gpu-bawah">
          <button type="button" class="lb-gpu-ok">${T('Mengerti')}</button>
        </div>
      </div>`;
    // Alasan teknis disisipkan sebagai TEKS, bukan HTML: isinya datang dari
    // server dan tidak boleh bisa menyuntik markup.
    tirai.querySelector('.lb-gpu-teknis').textContent =
      alasan || T('VRAM tidak cukup untuk SAM saat ini.');
    const tutup = () => tirai.remove();
    tirai.querySelector('.lb-gpu-ok').addEventListener('click', tutup);
    tirai.addEventListener('click', (e) => { if (e.target === tirai) tutup(); });
    document.addEventListener('keydown', function esc(e) {
      if (e.key === 'Escape') { tutup(); document.removeEventListener('keydown', esc); }
    });
    document.body.appendChild(tirai);
    tirai.querySelector('.lb-gpu-ok').focus();
  }

  samSibuk = true;
  el('busy').setAttribute('data-on', '');
  const t0 = performance.now();
  try {
    const r = await fetch('/api/sam', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path: D.path,
        model: el('model').value,
        eps: el('eps').value / 10000,
        ...muatan,
      }),
    });
    const j = await r.json();
    if (r.status === 401) { toast(T('Sesi habis, masuk lagi')); location.href = '/login'; return null; }
    if (!j.ok && j.gpu_penuh) { popupGpuPenuh(j.error); return null; }
    if (!j.ok) { pesan('SAM: ' + (j.error || j.detail || 'gagal')); return null; }
    pesan(T('Selesai · %(a1)s titik · %(a2)s ms',
            {a1: j.points.length, a2: Math.round(performance.now() - t0)})
          + (j.dari_cache ? '' : T(' (encoder jalan)')) + T('. Periksa hasilnya, lalu Finish Object (F)'));
    return j;
  } catch (e) {
    pesan(T('Gagal menghubungi server'));
    return null;
  } finally {
    samSibuk = false;
    el('busy').removeAttribute('data-on');
  }
}

/** Jalankan ulang SAM dengan seluruh prompt yang terkumpul. */
async function jalankanSam() {
  if (!S.prompt.length && !S.kotak) return;
  const muatan = S.kotak
    ? { box: S.kotak,
        points: S.prompt.length ? S.prompt.map(p => [p.x, p.y]) : undefined,
        point_labels: S.prompt.length ? S.prompt.map(p => p.label) : undefined }
    : { points: S.prompt.map(p => [p.x, p.y]),
        point_labels: S.prompt.map(p => p.label) };
  // Prompt kotak dan titik tidak bisa digabung di satu panggilan SAM: kotak
  // memakai label 2/3 sedangkan titik memakai 1/0. Kalau keduanya ada, titik
  // yang menang karena itu perbaikan yang baru saja diminta pengguna.
  if (S.kotak && S.prompt.length) delete muatan.box;
  const j = await mintaSam(muatan);
  if (!j) return;
  S.pratinjau = { points: j.points };
  el('ab-finish').setAttribute('data-siap', '');
  gambar();
}

function bersihkanPrompt() {
  S.prompt = [];
  S.kotak = null;
  S.pratinjau = null;
  el('ab-finish').removeAttribute('data-siap');
  pesan('Prompt dibersihkan');
  gambar();
}

/** Sahkan pratinjau jadi objek — setara Finish Object (f) di AnyLabeling. */
async function finishObject() {
  if (!S.pratinjau) { toast(T('Belum ada pratinjau. Klik objeknya dulu.')); return; }
  let titik = S.pratinjau.points;
  let jenis = 'polygon';
  if (el('output').value === 'rectangle') {
    const xs = titik.map(p => p[0]), ys = titik.map(p => p[1]);
    titik = [[Math.min(...xs), Math.min(...ys)], [Math.max(...xs), Math.max(...ys)]];
    jenis = 'rectangle';
  }
  const b = await sahkanBentuk(jenis, titik);
  if (!b) return;                       // dialog dibatalkan -> pratinjau tetap
  S.prompt = [];
  S.kotak = null;
  S.pratinjau = null;
  el('ab-finish').removeAttribute('data-siap');
  pesan(T('Objek disahkan sebagai "%(a1)s"', {a1: b.label}));
  render();
}

// ---------------------------------------------------------------- mouse

let geser = null, spasi = false;

// Ditulis sebagai fungsi bernama (bukan penangan anonim) supaya jalur sentuh di
// bawah bisa memanggilnya dengan peristiwa tikus sintetis — satu-satunya logika
// kanvas, dipakai bersama oleh tikus dan jari.
function tikusTurun(ev) {
  const gx = keGambarX(ev.offsetX), gy = keGambarY(ev.offsetY);

  if (ev.button === 1 || spasi || S.mode === 'geser') {
    geser = { x: ev.offsetX, y: ev.offsetY, px: S.panx, py: S.pany };
    wrap.setAttribute('data-geser', '');
    return;
  }
  if (ev.button === 2) {
    // Belum diputuskan apa-apa: menu atau duplikat-dan-pindah baru ditentukan
    // saat tombol dilepas, tergantung sempat diseret atau tidak.
    tutupMenu();
    S.seretKanan = { x0: gx, y0: gy, bergerak: false, ev };
    return;
  }

  if (S.mode === 'edit') {
    /*
     * Urutan di bawah menirukan canvas.py:463-478 AnyLabeling, dan urutan
     * itulah yang membuat menyunting terasa ringan di sana: sisi dan titik
     * ditangani lebih dulu, seleksi belakangan. Tanpa ini, merapikan hasil SAM
     * menuntut pintasan atau menu untuk pekerjaan yang dilakukan ratusan kali.
     */

    // 1. Klik biasa di sisi poligon LANGSUNG menyisipkan titik. Sorotan sisi
    //    sudah dihitung saat hover (S.sisi), dan hover menjamin S.sisi kosong
    //    kalau ada vertex lebih dekat — sama seperti h_edge vs h_vertex.
    if (S.sisi) { tambahTitikDiSisi(); return; }

    const v = dekatVertex(gx, gy);

    // 2. Shift+klik pada titik membuang titik itu. AnyLabeling membandingkan
    //    modifier secara eksak, jadi Ctrl+Shift sengaja tidak ikut memicu.
    if (v && ev.shiftKey && !ev.ctrlKey && !ev.altKey) {
      hapusTitikDi(v.i, v.v);
      return;
    }

    if (v) {
      simpanUndo();
      // select_shape_point (canvas.py:579-581): kalau ada vertex tersorot,
      // yang terjadi HANYA penyorotan titiknya — selected_shapes tidak
      // disentuh. Dulu di sini seleksi ditimpa, sehingga menggeser satu titik
      // membubarkan seleksi jamak yang baru saja disusun dengan Ctrl+klik.
      if (!S.terpilih.includes(v.i)) pilihBentuk(v.i, false);
      else S.sel = v.i;
      S.selv = v.v;
      S.seret = { jenis: 'vertex', i: v.i, v: v.v, pose: tangkapPoseBox(v.i) };
      render();
      return;
    }

    const i = bentukDi(gx, gy);
    const sudahTerpilih = i >= 0 && S.terpilih.includes(i);
    S.selv = -1;
    pilihBentuk(i, ev.ctrlKey);
    if (i >= 0 && !ev.ctrlKey) {
      simpanUndo();
      // Seret memindahkan SELURUH bentuk terpilih, seperti bounded_move_shapes.
      // 3. `klikUlang` menandai klik pada objek yang memang sudah terpilih.
      //    Kalau ternyata tidak jadi digeser, pilihannya dibatalkan saat tombol
      //    dilepas — AnyLabeling menguji `not moving_shape` untuk hal yang sama,
      //    supaya menyeret objek terpilih tidak ikut melepas pilihannya.
      S.seret = { jenis: 'bentuk', i, x0: gx, y0: gy, klikUlang: sudahTerpilih,
                  pose: tangkapPoseBox(i),
                  awal: S.terpilih.map(k => ({
                    i: k, pts: S.shapes[k].points.map(p => [p[0], p[1]]) })) };
    }
    render();
    return;
  }

  // Keypoint/pose: tiap klik menaruh keypoint BERIKUTNYA dari template ke
  // instance yang sedang dikerjakan (Shift = occluded). bbox dibuat otomatis
  // saat instance lengkap. Lihat MODE KEYPOINT di bawah berkas.
  if (S.mode === 'pose') {
    tempatKeypoint(kurungX(gx), kurungY(gy), ev.shiftKey ? 1 : 2);
    return;
  }

  // `point`: satu klik = satu objek (canvas.py:454-455).
  if (S.mode === 'point') {
    sahkanBentuk('point', [[kurungX(gx), kurungY(gy)]]);
    return;
  }

  /*
   * Menggambar bertitik-banyak: poligon, garis, dan polyline. Bedanya hanya
   * pada cara mengakhiri, persis seperti canvas.py:436-449:
   *
   *   polygon   klik sampai kembali ke titik awal (snapping), atau Enter
   *   line      tepat 2 klik
   *   linestrip klik terus, diakhiri Ctrl+klik atau Enter
   */
  if (S.mode === 'poly' || S.mode === 'line' || S.mode === 'linestrip') {
    if (!S.draft) S.draft = { points: [], jenis: JENIS_DARI_MODE[S.mode] };
    const p0 = S.draft.points[0];
    // Snapping ke titik awal hanya untuk poligon, dan bisa dimatikan dengan
    // menahan Alt (canvas.py:292-302 + 1100-1101).
    if (S.mode === 'poly' && p0 && S.draft.points.length > 2 && !S.altDitekan &&
        Math.hypot(gx - p0[0], gy - p0[1]) < EPSILON / S.zoom) {
      tutupDraft();
      return;
    }
    S.draft.points.push([kurungX(gx), kurungY(gy)]);
    if (S.mode === 'line' && S.draft.points.length === 2) { tutupDraft(); return; }
    if (S.mode === 'linestrip' && ev.ctrlKey && S.draft.points.length >= 2) {
      tutupDraft();
      return;
    }
    gambar();
    return;
  }

  if (S.mode === 'rect' || S.mode === 'kotak' || S.mode === 'circle') {
    S.seret = { jenis: S.mode === 'kotak' ? 'kotakmanual'
                       : S.mode === 'circle' ? 'lingkaran' : 'kotak',
                x0: ev.offsetX, y0: ev.offsetY, x1: ev.offsetX, y1: ev.offsetY };
    return;
  }

  // +Point / -Point: prompt menumpuk, lalu SAM dijalankan ulang.
  // Shift juga membalik tanda, supaya tidak perlu bolak-balik tombol.
  const negatif = (S.mode === 'p-') !== ev.shiftKey;
  S.prompt.push({ x: gx, y: gy, label: negatif ? 0 : 1 });
  gambar();
  jalankanSam();
}
c.addEventListener('mousedown', tikusTurun);

function tikusGerak(ev) {
  const gx = keGambarX(ev.offsetX), gy = keGambarY(ev.offsetY);
  S.kursor = [gx, gy];
  el('koord').textContent =
    `${Math.round(gx)}, ${Math.round(gy)}  ·  ${Math.round(S.zoom * 100)}%`;

  if (geser) {
    S.panx = geser.px + (ev.offsetX - geser.x);
    S.pany = geser.py + (ev.offsetY - geser.y);
    gambar();
    return;
  }
  // Seret klik kanan: yang bergerak adalah bayangan salinan, aslinya diam.
  if (S.seretKanan) {
    const dx = gx - S.seretKanan.x0, dy = gy - S.seretKanan.y0;
    if (!S.seretKanan.bergerak && Math.hypot(dx, dy) * S.zoom > 3) {
      if (!adaTerpilih()) {
        const i = bentukDi(S.seretKanan.x0, S.seretKanan.y0);
        if (i >= 0) pilihBentuk(i, false);
      }
      if (adaTerpilih()) { S.seretKanan.bergerak = true; mulaiSalinanSeret(); }
    }
    if (S.salinanSeret) {
      const semua = S.salinanSeret.flatMap(a => S.shapes[a.i].points);
      const xs = semua.map(p => p[0]), ys = semua.map(p => p[1]);
      const kx = Math.min(Math.max(dx, -Math.min(...xs)), D.W - Math.max(...xs));
      const ky = Math.min(Math.max(dy, -Math.min(...ys)), D.H - Math.max(...ys));
      S.salinanSeret.forEach(a => {
        a.pts = S.shapes[a.i].points.map(p => [p[0] + kx, p[1] + ky]);
      });
      gambar();
    }
    return;
  }
  if (S.seret) {
    /*
     * `bergerak` membedakan seret sungguhan dari klik yang kebetulan bergetar
     * satu piksel. Tiga hal bergantung padanya: klik-ulang hanya membatalkan
     * pilihan kalau objeknya tidak jadi digeser, riwayat urungkan tidak diisi
     * langkah kosong, dan autosave tidak menulis ulang berkas tanpa perubahan.
     */
    if (S.seret.jenis === 'vertex') {
      const p = S.shapes[S.seret.i].points[S.seret.v];
      const nx = kurungX(gx), ny = kurungY(gy);
      if (nx !== p[0] || ny !== p[1]) {
        S.shapes[S.seret.i].points[S.seret.v] = [nx, ny];
        S.seret.bergerak = true;
        lepasKpAuto(S.seret.i);
        if (S.seret.pose) ikatKeypointKeBox(S.seret.pose);   // lebarkan box -> kp menskala
        tandaiKotor();
      }
    } else if (S.seret.jenis === 'bentuk') {
      // Geser seluruh bentuk terpilih, ditahan di tepi supaya tidak ada titik
      // yang keluar gambar — sama seperti bounded_move_shapes.
      let dx = gx - S.seret.x0, dy = gy - S.seret.y0;
      const semua = S.seret.awal.flatMap(a => a.pts);
      const xs = semua.map(p => p[0]), ys = semua.map(p => p[1]);
      dx = Math.min(Math.max(dx, -Math.min(...xs)), D.W - Math.max(...xs));
      dy = Math.min(Math.max(dy, -Math.min(...ys)), D.H - Math.max(...ys));
      // Selalu diterapkan, termasuk saat dx=dy=0: itu yang mengembalikan bentuk
      // ke posisi semula kalau kursor ditarik keluar lalu balik lagi.
      S.seret.awal.forEach(a => {
        S.shapes[a.i].points = a.pts.map(p => [p[0] + dx, p[1] + dy]);
      });
      if (dx || dy) {
        S.seret.bergerak = true;
        S.seret.awal.forEach(a => lepasKpAuto(a.i));
        if (S.seret.pose) ikatKeypointKeBox(S.seret.pose);   // pindah box -> kp ikut geser
        tandaiKotor();
      }
    } else {
      S.seret.x1 = ev.offsetX;
      S.seret.y1 = ev.offsetY;
    }
    gambar();
    return;
  }
  if (S.draft) S.draft.hover = [gx, gy];
  if (S.mode === 'edit') {
    const h = sorotDi(gx, gy);
    S.hover = h.hover;
    S.sisi = h.sisi;
    petunjuk(h);
  } else {
    S.hover = null;
    S.sisi = null;
    petunjuk(null);
  }
  gambar();
}
c.addEventListener('mousemove', tikusGerak);

/*
 * Kursor dan teks petunjuk menurut apa yang ada di bawahnya — canvas.py memasang
 * lima keadaan kursor beserta tooltipnya (canvas.py:364-393). Tanpa ini, tiga
 * jalan pintas terbaik di kanvas kita — sisip titik di sisi, Shift+klik hapus
 * titik, seret bentuk — sudah ada di kode tetapi tidak punya satu pun isyarat,
 * jadi tidak akan pernah ditemukan sendiri oleh pemakai.
 */
function petunjuk(h) {
  const n = el('petunjuk');
  if (!h || !h.jenis) { c.style.cursor = ''; n.textContent = ''; return; }
  if (h.jenis === 'titik') {
    c.style.cursor = 'pointer';
    n.textContent = T('Seret memindahkan titik · Shift+klik menghapusnya');
  } else if (h.jenis === 'sisi') {
    c.style.cursor = 'copy';
    n.textContent = T('Klik menyisipkan titik di sisi ini');
  } else {
    c.style.cursor = 'grab';
    n.textContent = T('Seret memindahkan objek "%(kelas)s"', {kelas: h.s.label || T('tanpa kelas')});
  }
}

// leaveEvent (canvas.py:195-198): sorotan dibersihkan saat kursor meninggalkan
// kanvas. Dulu S.hover dan S.sisi dibiarkan, sehingga sorotan tepi tertinggal di
// layar dan butir menu "Sisip titik" tetap hidup di lokasi yang sudah basi.
c.addEventListener('mouseleave', () => {
  S.kursor = null;
  S.hover = null;
  S.sisi = null;
  petunjuk(null);
  gambar();
});

function tikusNaik(ev) {
  if (S.seretKanan) {
    const k = S.seretKanan;
    S.seretKanan = null;
    if (k.bergerak && S.salinanSeret) bukaMenuSalinan(ev.clientX, ev.clientY);
    else klikKanan(k.ev);
    return;
  }
  if (geser) { geser = null; wrap.removeAttribute('data-geser'); return; }
  if (!S.seret) return;
  const s = S.seret;
  S.seret = null;
  if (s.jenis === 'lingkaran') {
    // Circle labelme = 2 titik: PUSAT lalu satu titik di tepi. Menyeret dari
    // titik tekan ke titik lepas persis memberi keduanya.
    const cx = keGambarX(s.x0), cy = keGambarY(s.y0);
    const ex = keGambarX(s.x1), ey = keGambarY(s.y1);
    if (Math.hypot(ex - cx, ey - cy) * S.zoom <= 4) {
      toast(T('Lingkarannya terlalu kecil'));
    } else {
      sahkanBentuk('circle',
        [[kurungX(cx), kurungY(cy)], [kurungX(ex), kurungY(ey)]]);
    }
    gambar();
  } else if (s.jenis.startsWith('kotak')) {
    // Dikurung ke dalam gambar, sama seperti titik, poligon, dan lingkaran.
    // AnyLabeling mencapainya dengan memproyeksikan posisi seret ke tepi pixmap
    // (canvas.py:288-291). Tanpa ini `.json` menyimpan koordinat di luar gambar
    // sementara penulisan YOLO mengurungnya — satu gambar menghasilkan dua
    // bentuk yang berbeda di dua berkas.
    const x0 = kurungX(keGambarX(Math.min(s.x0, s.x1))), y0 = kurungY(keGambarY(Math.min(s.y0, s.y1)));
    const x1 = kurungX(keGambarX(Math.max(s.x0, s.x1))), y1 = kurungY(keGambarY(Math.max(s.y0, s.y1)));
    if (Math.abs(x1 - x0) <= 3 || Math.abs(y1 - y0) <= 3) {
      toast(T('Kotaknya terlalu kecil'));
    } else if (s.jenis === 'kotakmanual') {
      // Rectangle manual (R): langsung jadi objek, tanpa SAM — persis
      // create_rectangle di AnyLabeling.
      sahkanBentuk('rectangle', [[x0, y0], [x1, y1]]);
    } else {
      S.prompt = [];
      S.kotak = [x0, y0, x1, y1];
      jalankanSam();
    }
    gambar();
  } else if (s.jenis === 'vertex' || s.jenis === 'bentuk') {
    // Klik yang tidak jadi menggeser apa pun bukan sebuah perubahan: buang
    // lagi cadangan urungkan yang terlanjur didorong saat tombol ditekan,
    // supaya Ctrl+Z tidak menghabiskan langkah untuk hal yang tidak terjadi.
    if (!s.bergerak) S.undo.pop();
    if (s.jenis === 'bentuk' && s.klikUlang && !s.bergerak) batalPilih(s.i);
    render();
  } else {
    render();
  }
}
window.addEventListener('mouseup', tikusNaik);

// ---------------------------------------------------------------- sentuh (HP/tablet)
/*
 * Kanvas ini seluruhnya berbasis tikus, dan layar sentuh tak punya tombol
 * maupun hover. Maka gerak jari diterjemahkan ke peristiwa tikus sintetis lalu
 * diumpan ke penangan yang sama: satu jari = klik kiri (gambar, seret titik,
 * pilih objek), dua jari = cubit-zoom + geser (padanan Ctrl+roda dan seret
 * tengah). Tak ada logika kanvas yang digandakan — sentuh cuma memanggil yang
 * sudah teruji di atas. touch-action:none (label.css) mematikan gulir/zoom
 * bawaan peramban supaya touchmove sampai ke sini, dan preventDefault menahan
 * peristiwa tikus tiruan yang biasa menyusul sentuhan.
 */
let cubit = null;       // { d, cx, cy } jarak & titik-tengah dua jari terakhir
let jariAktif = false;  // satu jari sedang menggambar/menyeret

function _relOffset(t) {
  const r = c.getBoundingClientRect();
  return { x: t.clientX - r.left, y: t.clientY - r.top };
}
function _acaraSentuh(t, tambahan) {
  const o = _relOffset(t);
  return { offsetX: o.x, offsetY: o.y, clientX: t.clientX, clientY: t.clientY,
           button: 0, buttons: 1, shiftKey: false, ctrlKey: false, altKey: false,
           preventDefault() {}, _sentuh: true, ...(tambahan || {}) };
}
function _dua(ts) {
  const r = c.getBoundingClientRect();
  const dx = ts[0].clientX - ts[1].clientX, dy = ts[0].clientY - ts[1].clientY;
  return { d: Math.hypot(dx, dy),
           cx: (ts[0].clientX + ts[1].clientX) / 2 - r.left,
           cy: (ts[0].clientY + ts[1].clientY) / 2 - r.top };
}
function _batalSeretJari() {
  // Jari kedua turun saat satu jari sedang menyeret: buang seretnya tanpa
  // mengesahkan apa-apa (kotak/lingkaran/geser vertex batal mentah).
  S.seret = null;
  S.seretKanan = null;
  S.salinanSeret = null;
  if (geser) { geser = null; wrap.removeAttribute('data-geser'); }
  jariAktif = false;
  gambar();
}

c.addEventListener('touchstart', ev => {
  if (ev.touches.length === 1 && !cubit) {
    jariAktif = true;
    tikusTurun(_acaraSentuh(ev.touches[0]));
    ev.preventDefault();
  } else if (ev.touches.length >= 2) {
    if (jariAktif) _batalSeretJari();
    cubit = _dua(ev.touches);
    ev.preventDefault();
  }
}, { passive: false });

c.addEventListener('touchmove', ev => {
  if (cubit && ev.touches.length >= 2) {
    const n = _dua(ev.touches);
    if (cubit.d > 0) zoomDi(n.d / cubit.d, n.cx, n.cy);  // cubit -> zoom di titik-tengah
    S.panx += n.cx - cubit.cx;                           // dua jari geser -> pan
    S.pany += n.cy - cubit.cy;
    S.zoomManual = true;
    cubit = n;
    gambar();
    ev.preventDefault();
  } else if (jariAktif && ev.touches.length === 1) {
    tikusGerak(_acaraSentuh(ev.touches[0]));
    ev.preventDefault();
  }
}, { passive: false });

c.addEventListener('touchend', ev => {
  if (cubit && ev.touches.length < 2) {
    cubit = null;
    jariAktif = false;              // jari sisa tak melanjutkan seret; perlu sentuh baru
    ev.preventDefault();
    return;
  }
  if (jariAktif && ev.touches.length === 0) {
    jariAktif = false;
    tikusNaik(_acaraSentuh(ev.changedTouches[0]));
    ev.preventDefault();
  }
}, { passive: false });

c.addEventListener('touchcancel', () => { cubit = null; _batalSeretJari(); },
  { passive: false });

/*
 * Klik ganda menutup bentuk (canvas.py:557-569). Dua hal yang dulu terlewat:
 * (1) klik kedua sudah menambah satu titik lewat mousedown, jadi titik itu
 *     harus DICABUT lebih dulu — di sana `self.current.pop_point()` tepat
 *     sebelum finalise(). Tanpa itu poligon selalu berakhir dengan sepasang
 *     titik nyaris bertumpuk.
 * (2) syaratnya can_close_shape(), yang tidak memeriksa create_mode — jadi
 *     linestrip pun bisa diakhiri dengan klik ganda, bukan hanya poligon.
 */
c.addEventListener('dblclick', () => {
  if (!S.draft) return;
  const jenis = S.draft.jenis || 'polygon';
  if (!DAPAT_SISIP.has(jenis)) return;          // polygon & linestrip saja
  // AnyLabeling mencabut satu titik tanpa syarat, karena Qt menjamin klik
  // ganda menghasilkan TEPAT satu mousePressEvent tambahan (canvas.py:561-568).
  // DOM tidak menjamin itu: sebagian jalur mengirim dua mousedown, sebagian
  // satu. Jadi yang dicabut di sini adalah titik yang benar-benar KEMBAR —
  // hasilnya sama dengan AnyLabeling saat dua mousedown datang, dan tidak
  // memakan titik yang disengaja saat cuma satu yang datang.
  const t = S.draft.points;
  while (t.length > JENIS_BENTUK[jenis] && t.length > 1) {
    const a = t[t.length - 1], b = t[t.length - 2];
    if (Math.hypot(a[0] - b[0], a[1] - b[1]) > 1e-6) break;
    t.pop();
  }
  tutupDraft();
});

/*
 * Klik kanan mengikuti canvas.py AnyLabeling:
 *   - saat menggambar  -> mencabut titik / prompt terakhir
 *   - saat menyunting  -> memilih bentuk di bawah kursor lalu membuka menu
 *
 * Aturan aktifnya juga dari sana (label_widget.py:1650-1653):
 *   hapus & duplikat butuh >=1 terpilih, ubah kelas tepat 1.
 */
/* Dijalankan kalau menu ditutup tanpa memilih apa pun. Dipakai seret klik
   kanan: menutup menunya membatalkan bayangan salinan, seperti AnyLabeling
   yang membuang selected_shapes_copy saat menu tidak mengembalikan aksi
   (canvas.py:499-502). */
let menuBatal = null;

function tutupMenu() {
  el('ctx').removeAttribute('data-on');
  const f = menuBatal;
  menuBatal = null;
  if (f) f();
}

function bukaMenu(x, y) {
  const n = S.terpilih.length;
  const adaSalinan = !!(sessionStorage.getItem(KUNCI_TEMPEL) || '').length;
  pasangMenu(x, y, [
    ['judul', n ? T('%(a1)s objek terpilih', {a1: n}) : T('tidak ada yang terpilih')],
    ['aksi', T('Ubah kelas'), 'Ctrl+E', n === 1, ubahKelasTerpilih, false],
    ['aksi', T('Duplikat'), 'Ctrl+D', n >= 1, duplikatTerpilih, false],
    ['aksi', T('Salin'), 'Ctrl+C', n >= 1, salinTerpilih, false],
    ['aksi', T('Tempel'), 'Ctrl+V', adaSalinan, tempel, false],
    ['aksi', n > 1 ? T('Sembunyikan %(a1)s objek', {a1: n}) : 'Sembunyikan', '', n >= 1,
     () => { S.terpilih.forEach(i => { S.shapes[i].sembunyi = true; }); render(); }, false],
    ['pisah'],
    ['aksi', T('Gabungkan jadi satu grup'), 'G', n >= 1, grupTerpilih, false],
    ['aksi', T('Lepas dari grup'), 'U',
     n >= 1 && S.terpilih.some(i => S.shapes[i].group_id != null),
     lepasGrupTerpilih, false],
    ['pisah'],
    ['aksi', T('Sisip titik di sisi'), T('klik di sisi'), !!S.sisi, tambahTitikDiSisi, false],
    ['aksi', T('Hapus titik terpilih'), T('Shift+klik'), S.sel >= 0 && S.selv >= 0,
     hapusTitikTerpilih, false],
    ['pisah'],
    ['aksi', n > 1 ? T('Hapus %(a1)s objek', {a1: n}) : T('Hapus objek'), 'Del', n >= 1,
     hapusTerpilih, true],
    ['aksi', T('Urungkan'), 'Ctrl+Z', S.undo.length > 0, urungkan, false],
  ]);
}

/*
 * Menu KEDUA, yang hanya muncul setelah seret klik kanan — padanan `menus[1]`
 * di AnyLabeling, yang isinya memang cuma dua pilihan itu.
 */
function bukaMenuSalinan(x, y) {
  const n = S.salinanSeret ? S.salinanSeret.length : 0;
  pasangMenu(x, y, [
    ['judul', n > 1 ? T('%(a1)s objek', {a1: n}) : T('1 objek')],
    ['aksi', T('Salin ke sini'), '', true, () => akhiriSalinanSeret(true), false],
    ['aksi', T('Pindahkan ke sini'), '', true, () => akhiriSalinanSeret(false), false],
  ], batalSalinanSeret);
}

/**
 * Bangun dan tampilkan menu konteks.
 * @param batal dijalankan kalau menu ditutup TANPA memilih apa pun. Dipakai
 *   seret klik kanan untuk membatalkan bayangan salinannya.
 */
function pasangMenu(x, y, isi, batal) {
  const m = el('ctx');
  m.dataset.batal = batal ? '1' : '';
  menuBatal = batal || null;
  m.innerHTML = '';
  for (const baris of isi) {
    if (baris[0] === 'pisah') { m.appendChild(document.createElement('hr')); continue; }
    if (baris[0] === 'judul') {
      const d = document.createElement('div');
      d.className = 'judul';
      d.textContent = baris[1];
      m.appendChild(d);
      continue;
    }
    const [, teks, kunci, aktif, fn, bahaya] = baris;
    const b = document.createElement('button');
    b.disabled = !aktif;
    if (bahaya) b.setAttribute('data-bahaya', '');
    b.innerHTML = '<span></span><i></i>';
    b.querySelector('span').textContent = teks;
    b.querySelector('i').textContent = kunci;
    b.onclick = () => { menuBatal = null; tutupMenu(); fn(); };
    m.appendChild(b);
  }
  // Jangan sampai menu terpotong tepi layar.
  m.setAttribute('data-on', '');
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, window.innerWidth - r.width - 8) + 'px';
  m.style.top = Math.min(y, window.innerHeight - r.height - 8) + 'px';
}

/*
 * Klik kanan cuma DICEGAH di sini, keputusannya diambil saat tombol dilepas.
 * Sebabnya: di Linux, Chrome memunculkan contextmenu pada saat tombol DITEKAN,
 * sehingga menu akan terbuka sebelum sempat diketahui apakah orangnya sedang
 * menyeret. Padahal seret klik kanan itulah yang memicu duplikat-dan-pindah.
 *
 * Ditahan di tingkat DOKUMEN, bukan di kanvas saja. Urutan peristiwanya beda
 * antar sistem: di Linux contextmenu datang saat tombol DITEKAN, di Windows
 * sesudah DILEPAS. Pada urutan Windows, mouseup lebih dulu membuka menu
 * aplikasi TEPAT DI BAWAH KURSOR, sehingga ketika contextmenu menyusul,
 * elemen di bawah kursor sudah #ctx -- yang berada di luar kanvas. Penahan
 * yang hanya menempel di kanvas tak pernah terpanggil, dan menu peramban
 * terbuka menutupi menu aplikasi, termasuk "Ubah kelas" di dalamnya.
 * Terlihat di prod pada Edge 158 di Windows.
 *
 * Kolom isian dikecualikan: di sana menu bawaan memang berguna (salin,
 * tempel, periksa ejaan), dan tak ada gerakan kanvas yang dimulai dari sana.
 */
document.addEventListener('contextmenu', ev => {
  const t = ev.target;
  if (t && t.closest && t.closest('input, textarea, select, [contenteditable]')) return;
  ev.preventDefault();
});

/** Padanan undo_last_point (canvas.py:1153-1163): cabut titik terakhir dari
    bentuk yang sedang digambar; kalau habis, draftnya sekalian dibuang. */
function cabutTitikTerakhir() {
  if (!S.draft || !S.draft.points.length) return;
  S.draft.points.pop();
  if (!S.draft.points.length) S.draft = null;
  gambar();
}

/** Klik kanan tanpa seret — perilaku lama, tidak berubah. */
function klikKanan(ev) {
  if (S.draft && S.draft.points.length) {
    cabutTitikTerakhir();
    return;
  }
  if (S.mode !== 'edit' && S.prompt.length) {
    S.prompt.pop();                     // mencabut prompt SAM terakhir
    if (S.prompt.length || S.kotak) jalankanSam();
    else bersihkanPrompt();
    return;
  }
  if (S.mode !== 'edit') { setMode('edit'); }
  const gx = keGambarX(ev.offsetX), gy = keGambarY(ev.offsetY);
  // Pose: titik dipilih lewat VERTEX-nya (didalam() selalu false untuk point),
  // jadi cek keypoint di bawah kursor dulu — klik kanan di atasnya membuka menu
  // per-keypoint (Visible/Occluded/Deleted/Jadikan Box/Edit visibilitas).
  if (poseProjek()) {
    const dv = dekatVertex(gx, gy);
    const st = dv && S.shapes[dv.i];
    if (st && st.shape_type === 'point' && st.group_id != null) {
      if (!S.terpilih.includes(dv.i)) pilihBentuk(dv.i, ev.ctrlKey);
      render();
      bukaMenuKeypoint(ev.clientX, ev.clientY, dv.i);
      return;
    }
  }
  // Padanan select_shape_point pada klik kanan: kalau yang diklik belum
  // terpilih, dia yang dipilih; kalau sudah, pilihan yang ada dipertahankan
  // supaya menu berlaku untuk semuanya.
  const i = bentukDi(gx, gy);
  if (i >= 0 && !S.terpilih.includes(i)) pilihBentuk(i, ev.ctrlKey);
  render();
  // Pose: klik kanan pada KOTAK instance membuka menu Opsi instance.
  const sh = i >= 0 ? S.shapes[i] : null;
  if (poseProjek() && sh && sh.shape_type === 'rectangle' && sh.group_id != null) {
    bukaMenuInstance(ev.clientX, ev.clientY, sh.group_id);
  } else {
    bukaMenu(ev.clientX, ev.clientY);
  }
}

/*
 * Seret klik kanan = duplikat-dan-pindah (canvas.py:323-331).
 *
 * Selama diseret, yang bergerak adalah BAYANGAN salinan, bukan objek aslinya.
 * Saat dilepas muncul menu kedua berisi hanya dua pilihan — di AnyLabeling itu
 * `menus[1]` (label_widget.py:1019-1024). Memilih "Salin ke sini" menambahkan
 * salinannya; "Pindahkan ke sini" memindahkan yang asli. Menutup menu tanpa
 * memilih membatalkan keduanya.
 */
function mulaiSalinanSeret() {
  S.salinanSeret = S.terpilih.map(i => ({
    i, pts: S.shapes[i].points.map(p => [p[0], p[1]]) }));
}

function akhiriSalinanSeret(salin) {
  if (!S.salinanSeret) return;
  simpanUndo();
  if (salin) {
    S.terpilih = [];
    S.salinanSeret.forEach(a => {
      S.shapes.push({ ...JSON.parse(JSON.stringify(S.shapes[a.i])), points: a.pts });
      S.terpilih.push(S.shapes.length - 1);
    });
    pesan(T('%(a1)s objek disalin ke sini', {a1: S.salinanSeret.length}));
  } else {
    S.salinanSeret.forEach(a => { S.shapes[a.i].points = a.pts; });
    pesan(T('%(a1)s objek dipindahkan', {a1: S.salinanSeret.length}));
  }
  S.sel = S.terpilih.length ? S.terpilih[S.terpilih.length - 1] : -1;
  S.salinanSeret = null;
  tandaiKotor();
  render();
}

function batalSalinanSeret() {
  if (!S.salinanSeret) return;
  S.salinanSeret = null;
  render();
}

document.addEventListener('click', ev => {
  if (!el('ctx').contains(ev.target)) tutupMenu();
});
window.addEventListener('blur', tutupMenu);
wrap.addEventListener('wheel', tutupMenu, { passive: true });

/*
 * wheelEvent (canvas.py:1067-1079): TEPAT Ctrl memperbesar, selain itu
 * menggulir — horizontal dari delta.x, vertikal dari delta.y. Dulu roda apa pun
 * memperbesar dan tidak pernah ada penggeseran, sehingga refleks menggulir
 * gambar besar justru mengubah zoom.
 */
wrap.addEventListener('wheel', ev => {
  ev.preventDefault();
  if (ev.ctrlKey) {
    zoomDi(ev.deltaY < 0 ? 1.15 : 1 / 1.15, ev.offsetX, ev.offsetY);
    return;
  }
  // Shift+roda menggeser mendatar, mengikuti kebiasaan peramban; roda polos
  // menggeser tegak. Keduanya jadi padanan scroll_request.
  if (ev.shiftKey) S.panx -= ev.deltaY;
  else { S.panx -= ev.deltaX; S.pany -= ev.deltaY; }
  S.zoomManual = true;
  gambar();
}, { passive: false });

/** Sahkan bentuk bertitik-banyak yang sedang digambar (padanan finalise). */
function tutupDraft() {
  if (!S.draft) return;
  const jenis = S.draft.jenis || 'polygon';
  const minimal = JENIS_BENTUK[jenis];
  if (S.draft.points.length < minimal) {
    toast(T('%(a1)s perlu minimal %(a2)s titik', {a1: NAMA_JENIS[jenis], a2: minimal}));
    return;
  }
  // `line` disimpan tepat 2 titik; klik berlebih diabaikan, bukan disimpan.
  const titik = jenis === 'line' ? S.draft.points.slice(0, 2) : S.draft.points;
  const draft = S.draft;
  S.draft = null;
  render();
  sahkanBentuk(jenis, titik).then(b => {
    // Dibatalkan: bentuknya dibuang, persis undo_last_line di AnyLabeling.
    if (!b) { S.draft = draft; render(); }
  });
}

// ------------------------------------------------------- melipat bagian panel

/*
 * Tiap judul bagian di kolom kanan bisa diklik untuk melipat isinya.
 *
 * Bukan penggantian menu View: di sana panel disembunyikan sama sekali, di sini
 * ia tetap ada dan judulnya tetap terlihat. Gunanya untuk bagian yang sedang
 * tidak dipakai — enam bagian bertumpuk membuat kolomnya panjang sekali, dan
 * yang dicari jadi tenggelam. Pilihannya diingat per peramban.
 */
const KUNCI_LIPAT = 'labelapp_panel_lipat';

(() => {
  let lipat = {};
  try { lipat = JSON.parse(localStorage.getItem(KUNCI_LIPAT)) || {}; } catch (e) { /* abai */ }

  document.querySelectorAll('.lab-side .pan').forEach((pan, i) => {
    const h = pan.querySelector('h3');
    if (!h) return;
    // Kunci diambil dari judulnya, bukan urutannya: menambah panel baru di
    // tengah tidak boleh menggeser pilihan panel lain.
    const kunci = (h.textContent || String(i)).trim().split('\n')[0].slice(0, 24);
    if (lipat[kunci]) pan.setAttribute('data-lipat', '');
    h.tabIndex = 0;
    h.setAttribute('role', 'button');
    h.title = T('Klik untuk melipat / membuka bagian ini');
    const alih = () => {
      pan.toggleAttribute('data-lipat');
      lipat[kunci] = pan.hasAttribute('data-lipat');
      try { localStorage.setItem(KUNCI_LIPAT, JSON.stringify(lipat)); } catch (e) { /* abai */ }
    };
    h.onclick = alih;
    h.onkeydown = ev => {
      if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); alih(); }
    };
  });
})();

// ---------------------------------------------------------------- panduan
//
// Mesinnya pindah ke app.js: halaman grid punya panduannya sendiri sekarang,
// dan menggandakan dialog beserta kotak carinya di dua berkas berarti
// memperbaiki dua kali setiap kali salah satunya kurang.

// ---------------------------------------------------------- deteksi dari teks

/*
 * Sebut nama kelasnya, seluruh gambar dipindai sekaligus.
 *
 * Hasilnya LANGSUNG jadi objek, tidak lewat dialog kelas satu per satu — kelas
 * tiap objek sudah ditentukan oleh kata yang memicunya, dan menanyakannya lagi
 * untuk tiga puluh objek sekaligus bukan bantuan. Sama seperti
 * new_shapes_from_auto_labeling di AnyLabeling, yang juga memasukkan hasilnya
 * apa adanya. Semuanya masuk dalam SATU langkah urungkan, jadi satu Ctrl+Z
 * membatalkan seluruh deteksi kalau hasilnya tidak sesuai.
 */
(() => {
  const tombol = el('teks-jalan');
  if (!tombol) return;
  const kotak = el('teks-kelas');
  const pilih = el('teks-model');
  const info = el('teks-info');

  function biaya() {
    const o = pilih.selectedOptions[0];
    if (!o) return '';
    // Tidak semua model berbiaya UNDUHAN. Ada yang tak mengunduh apa pun
    // tetapi memanggil layanan berbayar tiap gambar, dan biaya seperti itu
    // justru lebih perlu disebut sebelum tombolnya ditekan.
    if (o.dataset.catatan) return o.dataset.catatan;
    return o.dataset.terunduh === '1'
      ? ''
      : T('model ini perlu diunduh dulu, ±%(a1)s MB (sekali saja)', {a1: o.dataset.unduh});
  }
  pilih.onchange = () => { info.textContent = biaya(); };
  info.textContent = biaya();

  tombol.onclick = async () => {
    const teks = kotak.value.trim();
    if (!teks) { toast(T('Tulis dulu nama kelas yang dicari')); kotak.focus(); return; }
    const o = pilih.selectedOptions[0];
    if (o && o.dataset.terunduh !== '1' &&
        !confirm(T('Model "%(a1)s" belum ada di server dan perlu diunduh ', {a1: o.textContent})
               + T('sekitar %(a1)s MB. Unduhannya sekali saja, tapi ',
                     {a1: o.dataset.unduh})
               + T('deteksi pertama akan lama. Lanjutkan?'))) return;

    tombol.disabled = true;
    const semula = tombol.textContent;
    tombol.textContent = T('Mendeteksi…');
    info.textContent = o && o.dataset.terunduh !== '1'
      ? T('mengunduh model dulu, ini bisa beberapa menit') : T('memindai gambar…');
    try {
      const j = await send('/api/deteksi', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          path: D.path, teks, model: pilih.value,
          ambang: parseFloat(el('teks-ambang').value) || 0.1 }),
      });
      if (!j.ok && j.gpu_penuh) { info.textContent = ''; popupGpuPenuh(j.error); return; }
      if (!j.ok) { info.textContent = ''; toast(j.error); return; }
      if (!j.bentuk.length) { info.textContent = ''; toast(T('Tidak ada yang cocok')); return; }

      simpanUndo();
      j.bentuk.forEach(b => {
        S.shapes.push({ label: b.label, shape_type: b.shape_type,
                        points: b.points, text: '', group_id: null,
                        flags: {}, titipan: {} });
        if (!S.kelas.includes(b.label)) S.kelas.push(b.label);
      });
      S.kelas.sort();
      S.sel = S.shapes.length - 1;
      S.terpilih = [S.sel];
      tandaiKotor();
      render();
      info.textContent = T('%(a1)s objek ditemukan. Ctrl+Z membatalkan semuanya', {a1: j.n});
      toast(T('%(a1)s objek ditambahkan dari "%(a2)s"', {a1: j.n, a2: teks}));
      if (o) o.dataset.terunduh = '1';
    } catch (e) {
      info.textContent = '';
      toast(T('Gagal menghubungi server'));
    } finally {
      tombol.disabled = false;
      tombol.textContent = semula;
    }
  };
})();

// ---------------------------------------------------------------- dialog kelas

/*
 * Padanan LabelDialog (widgets/label_dialog.py) beserta pemanggilnya new_shape
 * (label_widget.py:1909-1961).
 *
 * Alur AnyLabeling: GAMBAR DULU, dialognya yang bertanya. Panel Labels hanya
 * memberi nilai awal kotak teks, bukan pengganti dialog. Dulu aplikasi ini
 * membalik alurnya — kelas wajib dipilih sebelum menggambar, dan bentuknya
 * DITOLAK kalau belum. Akibat sampingannya lebih besar daripada rasa tidak
 * nyaman: karena dialog itulah satu-satunya tempat mengisi group_id dan flag
 * per objek, keduanya tidak punya titik masuk sama sekali.
 *
 * Membatalkan dialog membuang bentuknya, sama seperti undo_last_line di sana.
 */

const KUNCI_KELAS_TERAKHIR = 'labelapp_kelas_terakhir';

/** Padanan LabelDialog._last_label. Di AnyLabeling ia hidup di objek dialog;
    di sini pindah gambar memuat ulang halaman, jadi harus dititipkan. */
function kelasTerakhir() {
  try { return sessionStorage.getItem(KUNCI_KELAS_TERAKHIR) || ''; }
  catch (e) { return ''; }
}
function simpanKelasTerakhir(v) {
  try { sessionStorage.setItem(KUNCI_KELAS_TERAKHIR, v); } catch (e) { /* mode privat */ }
}

/** Semua kelas yang boleh dipilih: yang resmi dari data.yaml lebih dulu, lalu
    yang sudah dipakai di folder ini. Panel dan dialog memakai daftar yang sama. */
function semuaKelas() {
  return [...new Set([...(D.kelas_resmi || []), ...S.kelas])];
}

/*
 * `^[^ \t].+` — utils.qt.label_validator di AnyLabeling: tidak boleh diawali
 * spasi atau tab, dan minimal dua karakter.
 */
function namaKelasSah(v) {
  return /^[^ \t].+/.test(v);
}

let dlgSelesai = null;          // resolve() dialog yang sedang terbuka

/**
 * Tanyakan kelas, group id, dan flag untuk satu objek.
 * Mengembalikan {label, group_id, flags} atau null kalau dibatalkan.
 */
function tanyaKelas({ label = '', group_id = null, flags = {}, judul = T('Kelas untuk objek ini') } = {}) {
  const kotak = el('dlg');
  const teks = el('dlg-teks');
  const grup = el('dlg-grup');
  const galat = el('dlg-galat');
  el('dlg-judul').textContent = judul;
  galat.textContent = '';
  teks.value = label || '';
  grup.value = group_id === null || group_id === undefined ? '' : String(group_id);
  el('dlg-flagbaru').value = '';

  let flagSekarang = { ...flags };

  function gambarFlags() {
    const box = el('dlg-flags');
    box.innerHTML = '';
    Object.keys(flagSekarang).sort().forEach(k => {
      const l = document.createElement('label');
      const c = document.createElement('input');
      c.type = 'checkbox';
      c.checked = !!flagSekarang[k];
      c.onchange = () => { flagSekarang[k] = c.checked; };
      const sp = document.createElement('span');
      sp.textContent = k;
      l.append(c, sp);
      box.appendChild(l);
    });
  }

  // Daftar hanya disaring SESUDAH orang mengetik sendiri. Kotaknya terisi
  // kelas terakhir (Pertahankan label terakhir), dan menyaring dengan isi
  // pra-isi itu meruntuhkan daftarnya jadi satu baris — persis pada saat
  // orang membukanya untuk memilih kelas yang LAIN.
  let disaring = false;

  function gambarDaftar() {
    const box = el('dlg-daftar');
    const resmi = new Set(D.kelas_resmi || []);
    const ketik = disaring ? teks.value.trim().toLowerCase() : '';
    box.innerHTML = '';
    /* Dicocokkan DI MANA SAJA dalam nama kelas, bukan hanya dari huruf
       pertama. Taksonomi di sini berawalan seragam ("pet_fanta",
       "pet_frestea", "pet_sprite"), jadi pencocokan berawalan menuntut orang
       mengetik ulang awalan yang sama berkali-kali sebelum daftarnya
       menyempit: "pet_s" hanya untuk sampai ke sprite. Dengan pencocokan di
       mana saja, "s" atau "spr" sudah cukup.

       Yang berawalan tetap DIDAHULUKAN. Mengetik "pet" pada projek yang punya
       "pet_fanta" dan "sample_pet" harus memberi yang pertama lebih dulu: itu
       yang hampir selalu dimaksud, dan membiarkan urutannya tercampur membuat
       pencocokan di mana saja terasa lebih berantakan daripada berawalan,
       bukan lebih berguna. */
    const cocok = semuaKelas().filter(k => !ketik || k.toLowerCase().includes(ketik));
    const awalan = ketik ? cocok.filter(k => k.toLowerCase().startsWith(ketik)) : cocok;
    const sisa = ketik ? cocok.filter(k => !k.toLowerCase().startsWith(ketik)) : [];
    [...awalan, ...sisa]
      .forEach(k => {
        const d = document.createElement('div');
        d.className = 'it';
        if (k === teks.value.trim()) d.setAttribute('data-on', '');
        const i = document.createElement('i');
        i.style.background = warna(k, 1);
        const sp = document.createElement('span');
        sp.textContent = k;
        d.append(i, sp);
        if (resmi.has(k)) {
          const r = document.createElement('span');
          r.className = 'resmi';
          r.textContent = 'data.yaml';
          d.appendChild(r);
        }
        // Satu klik mengisi kotak teks (label_selected), klik ganda langsung
        // menyimpan (label_double_clicked -> validate).
        d.onclick = () => { teks.value = k; gambarDaftar(); teks.focus(); };
        d.ondblclick = () => { teks.value = k; setuju(); };
        box.appendChild(d);
      });
  }

  // Pelengkapan sebaris, mode "startswith" bawaan AnyLabeling
  // (configs/anylabeling_config.yaml:63). Yang diketik tetap yang menentukan;
  // sisanya cuma tersorot dan hilang begitu diketik lagi.
  //
  // SENGAJA tetap berawalan, berbeda dari penyaring daftar di atas yang
  // mencocokkan di mana saja. Melengkapi sebaris berarti menambahkan huruf di
  // BELAKANG yang sudah diketik; dari "s" tak ada cara menambah huruf sampai
  // menjadi "pet_sprite" tanpa mengubah yang sudah diketik orang.
  let hapusTerakhir = false;
  teks.oninput = () => {
    disaring = true;
    const v = teks.value;
    if (!hapusTerakhir && v) {
      const cocok = semuaKelas().find(
        k => k.toLowerCase().startsWith(v.toLowerCase()) && k.length > v.length);
      if (cocok) {
        teks.value = cocok;
        teks.setSelectionRange(v.length, cocok.length);
      }
    }
    hapusTerakhir = false;
    galat.textContent = '';
    gambarDaftar();
  };
  teks.onkeydown = ev => {
    if (ev.key === 'Backspace' || ev.key === 'Delete') hapusTerakhir = true;
    // Panah Atas/Bawah menelusuri daftar dari dalam kotak teks
    // (LabelQLineEdit.keyPressEvent).
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      ev.preventDefault();
      const daftar = [...el('dlg-daftar').querySelectorAll('.it span:first-of-type')]
        .map(x => x.textContent);
      if (!daftar.length) return;
      const i = daftar.indexOf(teks.value.trim());
      // Berputar, tidak mentok: dari item teratas tekan panah atas lompat ke
      // item terbawah, dan sebaliknya. Kalau belum ada yang terpilih, panah
      // bawah mulai dari atas, panah atas mulai dari bawah.
      const n = i < 0
        ? (ev.key === 'ArrowDown' ? 0 : daftar.length - 1)
        : (i + (ev.key === 'ArrowDown' ? 1 : -1) + daftar.length) % daftar.length;
      teks.value = daftar[n];
      gambarDaftar();
      // Gulir item terpilih ke dalam pandang supaya kelas yang jauh di bawah
      // ikut terlihat saat dinavigasi panah -- tanpa scroll manual.
      const sorot = el('dlg-daftar').querySelector('.it[data-on]');
      if (sorot) sorot.scrollIntoView({ block: 'nearest' });
    }
  };
  el('dlg-flagbaru').onkeydown = ev => {
    if (ev.key !== 'Enter') return;
    ev.preventDefault();
    const v = ev.target.value.trim();
    if (!v) return;
    flagSekarang[v] = true;
    ev.target.value = '';
    gambarFlags();
  };

  function setuju() {
    const v = teks.value.trim();
    // validate() di AnyLabeling hanya menerima teks tidak kosong; validator
    // kotaknya yang menolak nama yang diawali spasi atau cuma satu huruf.
    if (!v) { galat.textContent = T('Nama kelas belum diisi.'); teks.focus(); return; }
    if (!namaKelasSah(v)) {
      // Spasi di tepi sudah dipangkas di atas, jadi kalimatnya tidak boleh
      // menjanjikan aturan yang tidak dijalankan.
      galat.textContent = T('Nama kelas minimal dua karakter.');
      teks.focus(); return;
    }
    const pesanGuard = periksaKelas(v);
    if (pesanGuard) { galat.textContent = pesanGuard; teks.focus(); return; }
    const g = grup.value.trim();
    if (g && !/^\d+$/.test(g)) {
      galat.textContent = T('Group ID hanya boleh angka.'); grup.focus(); return;
    }
    tutupDialog({ label: v, group_id: g === '' ? null : parseInt(g, 10),
                  flags: flagSekarang });
  }

  el('dlg-ok').onclick = setuju;
  el('dlg-batal').onclick = () => tutupDialog(null);

  gambarFlags();
  gambarDaftar();
  kotak.hidden = false;
  teks.focus();
  // Isi pra-isinya disorot: mengetik langsung menggantinya, tanpa perlu
  // menghapus dulu.
  teks.select();
  teks.setSelectionRange(0, teks.value.length);
  return new Promise(res => { dlgSelesai = res; });
}

function tutupDialog(hasil) {
  el('dlg').hidden = true;
  const res = dlgSelesai;
  dlgSelesai = null;
  if (res) res(hasil);
}

const dialogTerbuka = () => !el('dlg').hidden;

// Enter menyimpan, Escape membatalkan — dan keduanya ditangkap di fase penangkap
// supaya tidak pernah sampai ke pintasan kanvas.
window.addEventListener('keydown', ev => {
  if (!dialogTerbuka()) return;
  if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); tutupDialog(null); }
  else if (ev.key === 'Enter' && ev.target.id !== 'dlg-flagbaru') {
    ev.preventDefault(); ev.stopPropagation(); el('dlg-ok').click();
  }
}, true);

/*
 * Padanan new_shape (label_widget.py:1909-1961): satu-satunya pintu bentuk baru
 * masuk ke dataset. Semua mode menggambar mengalir ke sini supaya aturan
 * kelasnya cuma ada di satu tempat.
 */
async function sahkanBentuk(jenis, titik) {
  const dipanel = S.label;
  let hasil = null;

  if (!S.v.tanyaKelas && dipanel) {
    // Kelas sudah dipilih di panel dan dialog dimatikan -> langsung pakai,
    // seperti AnyLabeling saat display_label_popup mati.
    hasil = { label: dipanel, group_id: null, flags: {} };
  } else if (!S.v.tanyaKelas && S.v.labelTerakhir && kelasTerakhir()) {
    hasil = { label: kelasTerakhir(), group_id: null, flags: {} };
  } else {
    hasil = await tanyaKelas({ label: dipanel || kelasTerakhir() });
  }
  if (!hasil) return null;              // dibatalkan -> bentuknya dibuang

  simpanUndo();
  const b = { label: hasil.label, shape_type: jenis, points: titik, text: '',
              group_id: hasil.group_id, flags: hasil.flags || {}, titipan: {} };
  S.shapes.push(b);
  S.sel = S.shapes.length - 1;
  S.terpilih = [S.sel];
  if (!S.kelas.includes(hasil.label)) { S.kelas.push(hasil.label); S.kelas.sort(); }
  simpanKelasTerakhir(hasil.label);
  tandaiKotor();
  render();
  return b;
}

// ---------------------------------------------------------------- papan tombol

/*
 * Peta tombol mengikuti ~/.anylabelingrc supaya refleks orang yang sudah biasa
 * dengan AnyLabeling tetap berlaku. Yang paling penting: Backspace membuang
 * SATU TITIK, bukan seluruh objek — salah di sini berarti orang kehilangan
 * pekerjaan karena menekan tombol yang di aplikasi sebelahnya aman.
 */
/*
 * Di AnyLabeling pemetaan tombol ini adalah metode Canvas (canvas.py:1089),
 * jadi ia hanya berlaku saat kanvas yang memegang fokus dan dock Text Editor
 * menelan tombolnya sendiri. Di peramban pendengarnya menempel di window, jadi
 * pengecualian itu harus ditulis sendiri — dan TEXTAREA sempat tertinggal.
 * Akibatnya saat mengetik catatan objek: spasi tidak bisa diketik, Backspace
 * membuang TITIK BENTUK alih-alih huruf, dan Delete menghapus objeknya.
 */
function sedangMengetik(t) {
  return t && (t.tagName === 'INPUT' || t.tagName === 'SELECT'
               || t.tagName === 'TEXTAREA' || t.isContentEditable);
}

window.addEventListener('keydown', ev => {
  if (sedangMengetik(ev.target)) return;
  if (ev.key === ' ') { spasi = true; ev.preventDefault(); return; }

  if (ev.ctrlKey && ev.shiftKey && ev.key.toLowerCase() === 'p') {
    ev.preventDefault(); tambahTitikDiSisi(); return;
  }
  if (ev.key.startsWith('Arrow')) {
    ev.preventDefault();
    // Kiri/Kanan SELALU pindah gambar (sebelumnya/berikutnya), seperti di grid
    // dan tampilan besar. Dulu di mode Sunting dengan objek terpilih panah malah
    // menggeser objeknya -- padahal orang menekan panah untuk pindah gambar,
    // terutama sesudah "Jadikan objek" yang menyisakan objek dalam keadaan
    // terpilih. Penyesuaian halus posisi objek kini lewat Atas/Bawah atau seret.
    if (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight') {
      // Ada bentuk yang sudah digambar/disegmentasi tapi BELUM ditekan "Jadikan
      // objek", jadi belum berkelas (hidup di S.pratinjau, bukan S.shapes).
      // Jangan diam-diam dibuang saat pindah gambar: tanyakan dulu. "OK"
      // membawa ke pemilihan kelas; "Batal" membuang bentuknya TANPA menandai
      // gambar jadi latar (karena tak pernah masuk S.shapes).
      if (S.pratinjau) {
        if (confirm(T('Objek yang sudah Anda labeli belum dijadikan objek.\n\n')
                    + T('OK: jadikan objek (pilih kelas).\n')
                    + T('Batal: hapus objek ini (gambar tidak dijadikan latar).'))) {
          finishObject();
        } else {
          bersihkanPrompt();
        }
        return;
      }
      pindah(ev.key === 'ArrowLeft' ? D.prev : D.next);
      return;
    }
    // Atas/Bawah: geser objek terpilih di mode Sunting (penyesuaian halus).
    // canvas.py memasang panah di dalam `elif self.editing():`.
    if (S.mode === 'edit' && S.sel >= 0) {
      geserDenganPanah(0, (ev.key === 'ArrowUp' ? -1 : 1) * MOVE_SPEED);
    }
    return;
  }
  /*
   * Ctrl+Shift diperiksa LEBIH DULU dan terpisah. Sebelumnya blok Ctrl di bawah
   * tidak pernah menengok shiftKey, sehingga Ctrl+Shift+D — yang di AnyLabeling
   * berarti "gambar berikutnya" — jatuh ke penggandaan objek, lalu autosave
   * menuliskan gandaannya ke berkas tanpa satu pun tanda.
   */
  if (ev.ctrlKey && ev.shiftKey) {
    const sk = ev.key.toLowerCase();
    if (sk === 'd') { ev.preventDefault(); pindah(D.next); }
    else if (sk === 'a') { ev.preventDefault(); pindah(D.prev); }
    // Ctrl+Shift+Z: ulangi. Dipasang di sini, bukan di blok Ctrl polos,
    // supaya Ctrl+Z tetap berarti urungkan tanpa perlu menengok shiftKey.
    else if (sk === 'z') { ev.preventDefault(); ulangi(); }
    else if (sk === 'f') { ev.preventDefault(); muatKeLebar(); }
    else if (sk === 's') { ev.preventDefault(); simpan(); }
    return;
  }
  if (ev.ctrlKey && !ev.shiftKey) {
    const ck = ev.key.toLowerCase();
    if (ck === 'z') {
      ev.preventDefault();
      // Saat sedang menggambar, Ctrl+Z mencabut TITIK TERAKHIR, bukan
      // membatalkan suntingan sebelumnya. AnyLabeling memisahkannya lewat
      // enable/disable timbal balik (label_widget.py:1433-1441): selama
      // menggambar, `undo` mati dan `undo_last_point` hidup. Dulu di sini
      // keduanya satu jalur, sehingga refleks Ctrl+Z di tengah poligon memutar
      // balik objek yang sudah jadi — perubahan yang tidak diminta dan tidak
      // terlihat karena perhatian ada di poligon yang sedang digambar.
      if (S.draft) cabutTitikTerakhir(); else urungkan();
    }
    else if (ck === 'y') { ev.preventDefault(); ulangi(); }
    else if (ck === 's') { ev.preventDefault(); simpan(); }
    else if (ck === 'f') { ev.preventDefault(); muatKeLayar(); }
    else if (ck === 'e') { ev.preventDefault(); ubahKelasTerpilih(); }
    else if (ck === 'd') { ev.preventDefault(); duplikatTerpilih(); }
    else if (ck === 'c') { ev.preventDefault(); salinTerpilih(); }
    else if (ck === 'v') { ev.preventDefault(); tempel(); }
    else if (ev.key === '0') { ev.preventDefault(); zoomAsli(); }
    else if (ev.key === '+' || ev.key === '=') { ev.preventDefault(); zoomDi(1.25, c.width / 2, c.height / 2); }
    else if (ev.key === '-') { ev.preventDefault(); zoomDi(1 / 1.25, c.width / 2, c.height / 2); }
    else if (ck === 'p') {
      // Keep Previous Annotation (label_widget.py:387-394). Ditahan juga supaya
      // dialog cetak peramban tidak terbuka di tengah pekerjaan.
      ev.preventDefault();
      const kb = el('v-keepprev');
      if (kb) { kb.checked = !kb.checked; kb.dispatchEvent(new Event('change')); }
      toast(T('Pertahankan anotasi sebelumnya: ') + (kb && kb.checked ? 'nyala' : 'mati'));
    }
    return;
  }

  const k = ev.key.toLowerCase();
  let tertangani = true;
  if (k === 'q') setMode('p+');
  else if (k === 'e') setMode('p-');
  else if (k === 'r') setMode('kotak');          // rectangle manual, seperti AnyLabeling
  else if (k === 'p') setMode('poly');
  else if (k === 'v') setMode('edit');
  else if (k === 'h') setMode('geser');
  else if (k === 'g') grupTerpilih();
  else if (k === 'u') lepasGrupTerpilih();
  else if (k === 'f') finishObject();
  else if (k === 'c') bersihkanPrompt();
  else if (k === 'a') pindah(D.prev);
  else if (k === 'd') pindah(D.next);
  else if (k === 'k' && poseProjek()) setMode('pose');
  // Visibilitas keypoint terpilih/tersorot: 2 visible, 1 occluded, 0 absen.
  else if (ev.key === '2' && poseProjek() && visibilitasKeypoint(2)) { /* ok */ }
  else if (ev.key === '1' && poseProjek() && visibilitasKeypoint(1)) { /* ok */ }
  else if (ev.key === '0' && poseProjek() && visibilitasKeypoint(0)) { /* ok */ }
  else if (ev.key === 'Enter') {
    // Enter mengakhiri bentuk bertitik-banyak apa pun yang sedang digambar.
    if (S.draft) tutupDraft(); else finishObject();
  }
  else if (ev.key === 'Escape') { S.draft = null; S.sel = -1; S.terpilih = []; S.selv = -1; S.sisi = null; tutupMenu(); bersihkanPrompt(); render(); }
  else if (ev.key === 'Delete') hapusTerpilih();
  else if (ev.key === 'Backspace') hapusTitikTerpilih();
  else tertangani = false;

  /*
   * Pintasan yang DITANGANI selalu menahan aksi bawaan peramban.
   *
   * Bukan kerapian. Sebagian pintasan ini membuka dialog dan memindahkan fokus
   * ke kotak isian di dalamnya — F membuka "Kelas untuk objek ini". Aksi
   * bawaan keydown berjalan SESUDAH penangan ini selesai, dan yang menerimanya
   * adalah elemen yang fokusnya baru saja pindah. Akibatnya menekan F mengisi
   * kotak kelas dengan huruf "f": kotaknya tidak lagi kosong, daftar kelas di
   * bawahnya tersaring ke nama yang berawalan "f" sehingga tampak kosong juga,
   * dan orang mengetik nama kelasnya di belakang huruf yang tidak pernah ia
   * maksud ketikkan.
   *
   * Ditahan untuk semuanya, bukan cuma F, supaya pintasan berikutnya yang
   * membuka dialog tidak mengulang bug yang sama.
   */
  if (tertangani) ev.preventDefault();
});

window.addEventListener('keyup', ev => {
  if (ev.key === ' ') spasi = false;
  // Satu tahanan panah = satu langkah urungkan.
  if (ev.key.startsWith('Arrow')) geserBerjalan = false;
  // Snapping menyala lagi begitu Alt dilepas (canvas.py:1116-1118).
  if (!ev.altKey && S.altDitekan) { S.altDitekan = false; gambar(); }
});
// Alt mematikan tarik-magnet ke titik awal poligon (canvas.py:1100-1101).
// Tanpa ini, titik yang memang harus diletakkan dekat titik awal jadi mustahil.
window.addEventListener('keydown', ev => {
  if (ev.key === 'Alt' && !S.altDitekan) { S.altDitekan = true; gambar(); }
}, true);
// Kehilangan fokus jendela membuat keyup tidak pernah datang; tanpa ini
// snapping bisa tertinggal mati tanpa alasan yang terlihat.
window.addEventListener('blur', () => { S.altDitekan = false; spasi = false; });

// ---------------------------------------------------------------- salin & grup

/*
 * Papan tempel milik aplikasi, bukan papan tempel sistem — isinya bentuk, dan
 * disimpan di sessionStorage supaya bertahan saat pindah gambar. Itu intinya:
 * di AnyLabeling `_copied_shapes` hidup di objek jendela sehingga menyalin di
 * satu gambar lalu menempel di gambar lain memang bisa.
 */
const KUNCI_TEMPEL = 'labelapp_salinan';

function salinTerpilih() {
  if (!adaTerpilih()) { toast(T('Pilih objeknya dulu')); return; }
  const salinan = S.terpilih.map(i => JSON.parse(JSON.stringify(S.shapes[i])));
  try {
    sessionStorage.setItem(KUNCI_TEMPEL, JSON.stringify(salinan));
  } catch (e) {
    toast(T('Gagal menyalin'));
    return;
  }
  pesan(T('%(a1)s objek disalin. Ctrl+V untuk menempel, juga di gambar lain', {a1: salinan.length}));
}

function tempel() {
  let salinan;
  try {
    salinan = JSON.parse(sessionStorage.getItem(KUNCI_TEMPEL) || '[]');
  } catch (e) {
    salinan = [];
  }
  if (!salinan.length) { toast(T('Belum ada yang disalin')); return; }
  simpanUndo();
  S.terpilih = [];
  salinan.forEach(s => {
    // Ditempel dengan geseran kecil supaya tidak menumpuk persis di atas
    // aslinya dan jadi tak terlihat — AnyLabeling memakai offset (2,2).
    const p = s.points.map(([x, y]) => [kurungX(x + 2), kurungY(y + 2)]);
    S.shapes.push({ ...s, points: p });
    S.terpilih.push(S.shapes.length - 1);
  });
  S.sel = S.shapes.length - 1;
  tandaiKotor();
  pesan(T('%(a1)s objek ditempel', {a1: salinan.length}));
  render();
}

/*
 * Grup mengikuti canvas.py:1236-1285. Dua hal yang mudah salah dan sengaja
 * ditiru: id baru diambil dari id terkecil yang sudah ada di seleksi (bukan
 * selalu id baru), dan melepas grup melepaskan SEMUA bentuk dengan id itu,
 * termasuk yang tidak sedang terpilih.
 */
function idGrupBaru() {
  const ada = S.shapes.map(s => s.group_id).filter(v => v != null);
  return (ada.length ? Math.max(...ada) : 0) + 1;
}

function grupTerpilih() {
  if (!adaTerpilih()) { toast(T('Pilih dulu objek yang mau digabung')); return; }
  simpanUndo();
  const id = S.terpilih.map(i => S.shapes[i].group_id).filter(v => v != null);
  const baru = id.length ? Math.min(...id) : idGrupBaru();
  if (id.length > 1) {
    const gabung = new Set(id);
    S.shapes.forEach(s => { if (gabung.has(s.group_id)) s.group_id = baru; });
  }
  S.terpilih.forEach(i => { S.shapes[i].group_id = baru; });
  tandaiKotor();
  pesan(T('%(a1)s objek jadi grup %(a2)s', {a1: S.terpilih.length, a2: baru}));
  render();
}

function lepasGrupTerpilih() {
  if (!adaTerpilih()) { toast(T('Pilih objeknya dulu')); return; }
  const id = new Set(S.terpilih.map(i => S.shapes[i].group_id).filter(v => v != null));
  if (!id.size) { toast(T('Objek terpilih memang belum bergrup')); return; }
  simpanUndo();
  let n = 0;
  S.shapes.forEach(s => { if (id.has(s.group_id)) { s.group_id = null; n++; } });
  tandaiKotor();
  pesan(T('%(a1)s objek dilepas dari grup', {a1: n}));
  render();
}

function hapusTerpilih() {
  if (!adaTerpilih()) { toast(T('Pilih objeknya dulu: klik objek, Ctrl+klik untuk beberapa')); return; }
  simpanUndo();
  const n = S.terpilih.length;
  // Dihapus dari indeks terbesar supaya indeks yang belum dihapus tidak bergeser.
  [...S.terpilih].sort((a, b) => b - a).forEach(i => S.shapes.splice(i, 1));
  S.sel = -1;
  S.selv = -1;
  S.terpilih = [];
  tandaiKotor();
  pesan(T('%(a1)s objek dihapus', {a1: n}));
  render();
}

/** Backspace di AnyLabeling: buang satu titik, bukan seluruh objek. */
/**
 * Buang satu titik dari sebuah bentuk. Dipisah dari `hapusTitikTerpilih`
 * supaya Shift+klik bisa membuang titik yang sedang di bawah kursor tanpa
 * harus memilihnya lebih dulu — itu yang membuatnya terasa satu gerakan.
 */
function hapusTitikDi(i, v) {
  const s = S.shapes[i];
  if (!s || v < 0 || v >= s.points.length) return;
  if (s.shape_type === 'rectangle') { toast(T('Rectangle tidak bisa dikurangi titiknya')); return; }
  if (s.points.length <= 3) { toast(T('Poligon minimal 3 titik. Pakai Delete untuk membuang objeknya')); return; }
  simpanUndo();
  s.points.splice(v, 1);
  if (S.sel === i && S.selv === v) S.selv = -1;
  else if (S.sel === i && S.selv > v) S.selv--;
  tandaiKotor();
  render();
}

function hapusTitikTerpilih() {
  if (S.sel < 0 || S.selv < 0) {
    toast(T('Klik dulu titik yang mau dibuang, atau Shift+klik langsung di titiknya'));
    return;
  }
  hapusTitikDi(S.sel, S.selv);
}

/**
 * Ctrl+E: ubah kelas objek terpilih — padanan edit_label (label_widget.py:1558).
 *
 * Memakai dialog yang sama dengan objek baru, jadi group_id, flag per objek,
 * dan penjaga salah ketik berlaku di sini juga. Dulu jalur ini cuma prompt()
 * bawaan peramban tanpa satu pun pemeriksaan.
 */
async function ubahKelasTerpilih() {
  if (S.sel < 0) { toast(T('Pilih objeknya dulu')); return; }
  const s0 = S.shapes[S.sel];
  const hasil = await tanyaKelas({
    label: s0.label, group_id: s0.group_id, flags: s0.flags || {},
    judul: S.terpilih.length > 1
      ? T('Ubah %(a1)s objek terpilih', {a1: S.terpilih.length}) : T('Ubah kelas objek ini') });
  if (!hasil) return;
  const v = hasil.label;
  simpanUndo();
  // group_id dan flag hanya dikenakan ke objek utama; menyeragamkannya ke
  // seluruh seleksi akan menghapus grup yang berbeda-beda tanpa diminta.
  s0.group_id = hasil.group_id;
  s0.flags = hasil.flags || {};
  simpanKelasTerakhir(v);
  (adaTerpilih() ? S.terpilih : [S.sel]).forEach(i => { S.shapes[i].label = v; });
  if (!S.kelas.includes(v)) { S.kelas.push(v); S.kelas.sort(); }
  tandaiKotor();
  render();
}

/** Ctrl+D: duplikat objek terpilih, digeser sedikit supaya terlihat. */
function duplikatTerpilih() {
  if (!adaTerpilih()) { toast(T('Pilih objeknya dulu')); return; }
  simpanUndo();
  const baru = [];
  S.terpilih.forEach(i => {
    const s = S.shapes[i];
    S.shapes.push({ ...s, points: s.points.map(p => [kurungX(p[0] + 8), kurungY(p[1] + 8)]) });
    baru.push(S.shapes.length - 1);
  });
  S.terpilih = baru;
  S.sel = baru[baru.length - 1];
  tandaiKotor();
  render();
}

function zoomAsli() {
  const cx = c.width / 2, cy = c.height / 2;
  zoomDi(1 / S.zoom, cx, cy);
}

// ---------------------------------------------------------------- panel

function renderKelas() {
  const box = el('kelas');
  box.innerHTML = '';
  // Kelas resmi dataset (data.yaml / classes.txt) ikut tampil. Dulu daftar ini
  // hanya berisi kelas yang KEBETULAN sudah terpakai, sehingga dataset YOLO
  // yang belum dianotasi membuka panel kosong padahal nama kelasnya ada di
  // data.yaml — dan seluruhnya harus diketik ulang dengan tangan.
  const daftar = semuaKelas();
  if (!daftar.length) {
    box.innerHTML = T('<div class="obj-kosong">Belum ada kelas, tulis di bawah.</div>');
  }
  const resmi = new Set(D.kelas_resmi || []);
  daftar.forEach(k => {
    const d = document.createElement('div');
    d.className = 'kelas';
    if (k === S.label) d.setAttribute('data-on', '');
    const i = document.createElement('i');
    i.style.background = warna(k, 1);
    // Pemilik/Editor bisa menukar warna identitas kelas: klik swatch -> pemilih
    // warna. Pelabel biasa hanya melihat (swatch tak bisa diklik).
    if (D.boleh_warna) {
      i.classList.add('kelas-warna');
      i.title = T('Klik untuk mengubah warna kelas ini');
      i.onclick = (ev) => { ev.stopPropagation(); pilihWarnaKelas(k); };
    }
    const sp = document.createElement('span');
    sp.textContent = k;
    d.append(i, sp);
    if (resmi.has(k) && !i.title) d.title = T('kelas resmi dataset (data.yaml)');
    // Tombol hapus HANYA untuk kelas yang aman dibuang: kelas tambahan
    // (kelas_awal) milik pemilik yang BELUM dipakai satu objek pun dan bukan
    // kelas resmi. Kelas yang dipakai/resmi tak diutak-atik dari sini.
    if (kelasBisaHapus(k)) {
      const x = document.createElement('button');
      x.type = 'button'; x.className = 'kelas-hapus'; x.textContent = '×';
      x.title = T('Hapus kelas ini dari daftar projek');
      x.onclick = (ev) => { ev.stopPropagation(); hapusKelas(k); };
      d.appendChild(x);
    }
    // Klik ulang melepas pilihan, seperti Esc / klik area kosong pada
    // EscapableQListWidget (escapable_qlist_widget.py:5-10). Tanpa keadaan
    // "belum memilih kelas", tidak ada rem terhadap pelabelan yang salah.
    d.onclick = () => { S.label = (S.label === k) ? '' : k; render(); };
    box.appendChild(d);
  });
}

/* Pemilih warna kelas: popover grid 100+ warna, teratur per kolom warna dasar.
   Satu popover dipakai ulang; ditutup saat klik di luar atau Esc. */
let _popWarna = null;
function tutupPemilihWarna() {
  if (_popWarna) { _popWarna.remove(); _popWarna = null; }
  document.removeEventListener('keydown', _escWarna, true);
  document.removeEventListener('pointerdown', _luarWarna, true);
}
function _escWarna(e) { if (e.key === 'Escape') { e.stopPropagation(); tutupPemilihWarna(); } }
function _luarWarna(e) { if (_popWarna && !_popWarna.contains(e.target)) tutupPemilihWarna(); }

function pilihWarnaKelas(k) {
  tutupPemilihWarna();
  const pop = document.createElement('div');
  pop.className = 'warna-pop';
  const judul = document.createElement('div');
  judul.className = 'warna-pop-judul';
  judul.textContent = T('Warna kelas "%(a1)s"', {a1: k});
  pop.appendChild(judul);
  const grid = document.createElement('div');
  grid.className = 'warna-grid';
  const aktif = (KELAS_WARNA[k] || '').toLowerCase();
  PALET_GRID.forEach(kolom => {
    const col = document.createElement('div');
    col.className = 'warna-kolom';
    kolom.forEach(hex => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'warna-sel';
      b.style.background = hex;
      b.title = hex;
      if (hex.toLowerCase() === aktif) b.setAttribute('data-on', '');
      b.onclick = () => simpanWarnaKelas(k, hex);
      col.appendChild(b);
    });
    grid.appendChild(col);
  });
  pop.appendChild(grid);
  // Baris aksi: kembalikan ke warna bawaan (palet otomatis).
  const kaki = document.createElement('div');
  kaki.className = 'warna-pop-kaki';
  const reset = document.createElement('button');
  reset.type = 'button'; reset.className = 'warna-reset';
  reset.textContent = T('Pakai warna bawaan');
  reset.onclick = () => simpanWarnaKelas(k, '');
  kaki.appendChild(reset);
  pop.appendChild(kaki);
  document.body.appendChild(pop);
  // Posisikan dekat panel kelas (kiri bawah) tanpa keluar layar.
  const box = el('kelas').getBoundingClientRect();
  const x = Math.min(box.right + 8, window.innerWidth - pop.offsetWidth - 8);
  const y = Math.min(box.top, window.innerHeight - pop.offsetHeight - 8);
  pop.style.left = Math.max(8, x) + 'px';
  pop.style.top = Math.max(8, y) + 'px';
  _popWarna = pop;
  document.addEventListener('keydown', _escWarna, true);
  document.addEventListener('pointerdown', _luarWarna, true);
}

async function simpanWarnaKelas(k, hex) {
  try {
    const r = await fetch('/api/tugas/warna-kelas', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ nama: k, warna: hex || '' }),
    });
    const j = await r.json();
    if (!j.ok) { toast(j.error || T('Gagal menyimpan warna')); return; }
    // Peta dari server adalah kebenaran: kelas yang dikembalikan ke bawaan
    // hilang dari peta, jadi ganti seluruhnya, bukan sekadar menimpa satu.
    for (const key of Object.keys(KELAS_WARNA)) delete KELAS_WARNA[key];
    Object.assign(KELAS_WARNA, j.kelas_warna || {});
    D.kelas_warna = Object.assign({}, KELAS_WARNA);
    tutupPemilihWarna();
    render();                       // kanvas + swatch panel ikut berubah
    toast(hex ? T('Warna kelas diperbarui') : T('Warna kelas kembali ke bawaan'));
  } catch (e) {
    toast(T('Gagal menghubungi server'));
  }
}

const RINGKAS_JENIS = { rectangle: 'kotak', circle: 'lingkaran',
                        point: 'titik', line: 'garis' };

/** Pindahkan objek ke posisi lain di daftar (padanan label_order_changed). */
function pindahkanObjek(dari, ke) {
  if (dari === ke || dari < 0 || dari >= S.shapes.length) return;
  simpanUndo();
  const [s] = S.shapes.splice(dari, 1);
  S.shapes.splice(ke, 0, s);
  // Seleksi mengikuti objeknya, bukan posisinya — kalau tidak, objek lain
  // tiba-tiba jadi terpilih setelah urutannya digeser.
  S.terpilih = [ke];
  S.sel = ke;
  S.selv = -1;
  tandaiKotor();
  render();
}

/*
 * Tandai latar dari kanvas.
 *
 * "Latar" = gambar yang SENGAJA dinyatakan tanpa objek — contoh negatif, ikut
 * terekspor sebagai berkas label kosong. Berbeda dari "belum dilabeli" (belum
 * disentuh): yang membedakan keduanya cuma ada-tidaknya berkas anotasi.
 * Menyimpan gambar tanpa objek MEMANG sudah menuliskannya sebagai latar; yang
 * belum ada sebelum ini cuma tombol yang mengatakannya dengan jelas, tanpa
 * harus keluar ke grid.
 */
function gambarIni() {
  return D.berkas.find(x => x.path === D.path) || null;
}

function perbaruiLatar() {
  const btn = el('btn-latar');
  if (!btn) return;
  const f = gambarIni();
  const sudahLatar = f && f.sev === 'bg';
  // Menyala seperti mode aktif saat gambarnya SUDAH latar; sekali klik lagi
  // membatalkannya. Ikonnya tetap, cuma keadaannya yang berubah.
  btn.toggleAttribute('data-on', !!sudahLatar);
  btn.title = sudahLatar
    ? T('Gambar ini latar. Klik untuk membatalkan (kembali belum dilabeli)')
    : (S.shapes.length
        ? T('Tandai latar. %(a1)s objeknya akan dihapus lebih dulu', {a1: S.shapes.length})
        : T('Tandai gambar ini sebagai latar (tanpa objek)'));
}

async function toggleLatar() {
  if (BACA_SAJA) {
    toast(T('Gambar ini ditugaskan ke orang lain; hanya bisa dilihat'));
    return;
  }
  const f = gambarIni();
  if (f && f.sev === 'bg') {
    // Batal latar: hapus penanda, kembali ke belum dilabeli.
    try {
      const r = await fetch('/unmarkbg?path=' + encodeURIComponent(D.path),
                            { method: 'POST' });
      const j = await r.json();
      if (!j.ok) { toast(j.error || T('Gagal membatalkan latar')); return; }
    } catch (e) { toast(T('Gagal menghubungi server')); return; }
    if (f) { f.sev = 'stop'; f.n = 0; }
    S.kotor = false;
    el('btn-simpan').removeAttribute('data-kotor');
    status(T('Tanda latar dilepas'));
    renderBerkas();
    perbaruiLatar();
    toast(T('Tanda latar dilepas. Gambar kembali belum dilabeli'));
    return;
  }
  // Tandai latar: kosongkan objeknya lalu simpan. Menyimpan tanpa objek
  // menuliskannya sebagai latar (lihat /api/simpan).
  if (S.shapes.length && !confirm(
      T('Hapus %(a1)s objek dan tandai gambar ini sebagai latar?\n\n', {a1: S.shapes.length})
      + T('Latar berarti gambar sengaja dinyatakan tanpa objek, contoh negatif.'))) return;
  simpanUndo();
  S.shapes = [];
  S.sel = -1;
  S.terpilih = [];
  S.pratinjau = null;
  render();
  renderObjek();
  await simpan();
  perbaruiLatar();
}

function renderObjek() {
  const box = el('objek');
  el('nobj').textContent = S.shapes.length;
  perbaruiLatar();
  box.innerHTML = '';
  if (!S.shapes.length) {
    box.innerHTML = T('<div class="obj-kosong">Belum ada objek. Klik objeknya, ')
                  + T('lalu Finish Object.</div>');
    return;
  }
  S.shapes.forEach((s, i) => {
    const d = document.createElement('div');
    d.className = 'obj';
    if (S.terpilih.includes(i)) d.setAttribute('data-on', '');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = !s.sembunyi;
    cb.title = T('Tampilkan / sembunyikan');
    cb.onclick = e => { e.stopPropagation(); s.sembunyi = !cb.checked; gambar(); };
    d.appendChild(cb);
    const ik = document.createElement('i');
    ik.style.background = warna(s.label, 1);
    d.appendChild(ik);
    const sp = document.createElement('span');
    sp.textContent = s.label || T('(tanpa kelas)');
    d.appendChild(sp);
    const b = document.createElement('b');
    b.textContent = RINGKAS_JENIS[s.shape_type]
                    || T('%(a1)s titik', {a1: s.points.length});
    if (s.group_id != null) b.textContent += ` · g${s.group_id}`;
    d.appendChild(b);
    d.onclick = ev => { pilihBentuk(i, ev.ctrlKey); setMode('edit'); render(); };
    // item_double_clicked -> edit_label (label_widget.py:214)
    d.ondblclick = ev => {
      ev.preventDefault();
      pilihBentuk(i, false);
      setMode('edit');
      render();
      ubahKelasTerpilih();
    };
    // customContextMenuRequested -> menus.label_list, isinya Edit Label +
    // Delete (label_widget.py:801). Dulu klik kanan di sini memunculkan menu
    // peramban, dan satu-satunya jalan mengubah kelas dari daftar adalah
    // memutar lewat kanvas.
    d.oncontextmenu = ev => {
      ev.preventDefault();
      ev.stopPropagation();
      pilihBentuk(i, false);
      setMode('edit');
      render();
      pasangMenu(ev.clientX, ev.clientY, [
        ['judul', s.label || T('(tanpa kelas)')],
        ['aksi', T('Ubah kelas'), 'Ctrl+E', true, ubahKelasTerpilih, false],
        ['aksi', s.sembunyi ? 'Tampilkan' : 'Sembunyikan', '', true,
         () => { s.sembunyi = !s.sembunyi; render(); }, false],
        ['pisah'],
        ['aksi', T('Hapus objek'), 'Del', true, hapusTerpilih, true],
      ]);
    };

    /*
     * Urutan objek bisa diubah dengan menyeret, seperti LabelListWidget yang
     * memakai InternalMove. Urutannya BERMAKNA: yang di bawah digambar paling
     * akhir sehingga menang saat objek bertumpuk, dan urutan itu ikut
     * tersimpan ke berkas.
     */
    d.draggable = true;
    d.dataset.i = i;
    d.ondragstart = e => {
      e.dataTransfer.setData('text/plain', String(i));
      e.dataTransfer.effectAllowed = 'move';
      d.setAttribute('data-seret', '');
    };
    d.ondragend = () => {
      d.removeAttribute('data-seret');
      box.querySelectorAll('.obj').forEach(n => n.removeAttribute('data-jatuh'));
    };
    d.ondragover = e => { e.preventDefault(); d.setAttribute('data-jatuh', ''); };
    d.ondragleave = () => d.removeAttribute('data-jatuh');
    d.ondrop = e => {
      e.preventDefault();
      d.removeAttribute('data-jatuh');
      const dari = Number(e.dataTransfer.getData('text/plain'));
      pindahkanObjek(dari, i);
    };
    box.appendChild(d);
  });
  // scroll_to_item (label_widget.py:1645-1647). Tanpa ini, pada gambar berisi
  // puluhan objek, memilih objek di kanvas menyorot baris yang berada di luar
  // layar — orang mengira tidak terjadi apa-apa.
  const aktif = box.querySelector('.obj[data-on]');
  if (aktif) aktif.scrollIntoView({ block: 'nearest' });
}

/*
 * Daftar berkas.
 *
 * Dibatasi MAKS_BERKAS baris. QListWidget di AnyLabeling hanya menggambar baris
 * yang terlihat; di sini tiap baris adalah simpul DOM sungguhan, dan daftarnya
 * dibangun ulang pada SETIAP huruf yang diketik di kotak cari. Pada dataset
 * puluhan ribu gambar itu membuat halaman berat sejak dimuat dan tersendat saat
 * mengetik. Yang dipotong selalu dikatakan jumlahnya — daftar yang diam-diam
 * terpotong lebih buruk daripada daftar yang mengaku terpotong.
 */
const MAKS_BERKAS = 300;

function renderBerkas() {
  const box = el('berkas');
  const q = el('cari').value.trim().toLowerCase();
  box.innerHTML = '';
  const cocok = D.berkas.filter(f => !q || f.nama.toLowerCase().includes(q));
  // Berkas yang sedang dibuka selalu ikut ditampilkan walau di luar potongan,
  // supaya penanda "sedang dibuka" tidak pernah hilang dari daftar.
  const tampil = cocok.slice(0, MAKS_BERKAS);
  if (!tampil.some(f => f.path === D.path)) {
    const ini = cocok.find(f => f.path === D.path);
    if (ini) tampil.push(ini);
  }
  tampil.forEach(f => {
    const a = document.createElement('a');
    a.className = 'fitem';
    a.href = urlLabel(f.path);
    a.dataset.sev = f.sev;
    if (f.path === D.path) a.setAttribute('data-on', '');
    const i = document.createElement('i');
    const sp = document.createElement('span');
    sp.textContent = f.nama;
    a.append(i, sp);
    if (f.split) {
      const t = document.createElement('em');
      t.className = 'fsplit';
      t.textContent = f.split;
      a.appendChild(t);
    }
    if (f.n) {
      const b = document.createElement('b');
      b.textContent = f.n;
      a.appendChild(b);
    }
    a.onclick = e => {
      if (S.kotor && !confirm(T('Ada perubahan belum disimpan. Tinggalkan?'))) e.preventDefault();
    };
    box.appendChild(a);
  });
  const sisa = cocok.length - Math.min(cocok.length, MAKS_BERKAS);
  const info = el('berkasinfo');
  if (sisa > 0) {
    info.textContent = T('%(a1)s berkas lagi tidak ', {a1: sisa.toLocaleString(LOCALE)})
      + T('ditampilkan. Pakai kotak cari di atas untuk mempersempit.');
  } else {
    info.textContent = T('%(a1)s berkas',
                         {a1: cocok.length.toLocaleString(LOCALE)});
  }
}

/* Panel Text Editor: terikat ke objek terpilih. Isinya masuk field `text`
   pada .json — field yang sama dipakai AnyLabeling, jadi catatan yang ditulis
   di sini terbaca di desktop dan sebaliknya. */
/*
 * Satu panel melayani DUA tingkat catatan, seperti shape_text_changed
 * (label_widget.py:1692-1700): ada objek terpilih -> catatan objek itu; tidak
 * ada -> catatan tingkat GAMBAR (other_data["image_text"]). Judul panelnya ikut
 * berganti, sama seperti label "Object Text" / "Image Text" di sana.
 *
 * Dulu panelnya sekadar dimatikan saat tidak ada yang terpilih, sehingga
 * catatan tingkat gambar yang dibuat di desktop tidak pernah terlihat dari web
 * dan tidak bisa dibuat dari web.
 */
function renderTeks() {
  const ta = el('teks'), info = el('teksinfo'), judul = el('teksjudul');
  ta.disabled = false;
  if (S.sel < 0) {
    if (document.activeElement !== ta) ta.value = S.teksGambar || '';
    judul.textContent = T('Image Text');
    info.textContent = T('Catatan untuk gambar ini (tanpa objek terpilih)');
    return;
  }
  const s = S.shapes[S.sel];
  if (document.activeElement !== ta) ta.value = s.text || '';
  judul.textContent = T('Object Text');
  info.textContent = T('Catatan untuk objek "%(kelas)s"', {kelas: s.label || T('tanpa kelas')});
}

/* Panel Flags: flag tingkat gambar, disimpan di `flags` tingkat atas .json. */
function renderFlags() {
  const box = el('flags'), nama = Object.keys(S.flags).sort();
  el('nflag').textContent = nama.filter(k => S.flags[k]).length;
  box.innerHTML = '';
  if (!nama.length) {
    box.innerHTML = T('<div class="flag-kosong">Belum ada flag, tulis di bawah.</div>');
    return;
  }
  nama.forEach(k => {
    const d = document.createElement('label');
    d.className = 'flag';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = !!S.flags[k];
    cb.onchange = () => { S.flags[k] = cb.checked; tandaiKotor(); renderFlags(); };
    const sp = document.createElement('span');
    sp.textContent = k;
    const x = document.createElement('button');
    x.textContent = '\u00d7';
    x.title = T('Buang flag ini');
    x.onclick = e => { e.preventDefault(); delete S.flags[k]; tandaiKotor(); renderFlags(); };
    d.append(cb, sp, x);
    box.appendChild(d);
  });
}

function render() { gambar(); renderKelas(); renderObjek(); renderTeks(); renderFlags(); }
/*
 * Dua slot, dua isi — dulu satu isi di dua tempat.
 *
 * #status di dok bawah menjawab satu pertanyaan saja: sudah tersimpan atau
 * belum. #pesan di bar atas, di sebelah tombol Simpan, membawa kalimat
 * hasilnya. Sebelum tata letak ini keduanya berjauhan sehingga menulis teks
 * yang sama ke dua-duanya masuk akal; sekarang keduanya terlihat sekaligus,
 * dan kalimat yang sama tercetak dua kali di satu layar.
 */
function status(t) { el('status').textContent = t; }
function pesan(t) { el('pesan').textContent = t; }

// ---------------------------------------------------------------- simpan

/**
 * Tulis keadaan gambar ini ke berkas.
 * @param {boolean} diam  true saat dipanggil autosave — kabar sukses cukup di
 *   baris status, tidak perlu toast yang muncul tiap kali titik digeser.
 *   Kegagalan tetap selalu ditoastkan; itu justru yang harus terlihat.
 */
// Kepala kanvas: "oleh <pelabel> <tgl jam>". Dipakai setelah Simpan berhasil
// supaya jejaknya ikut berubah tanpa memuat ulang halaman. Format waktunya
// menyamai filter `waktusingkat` di server.
const _BULAN_JEJAK = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun',
                      'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des'];
// Dasar penjagaan tabrakan pada MUAT AWAL halaman. Perpindahan gambar
// berikutnya memakai /api/label-data (lihat S.dasarDisunting di bawah), tetapi
// gambar PERTAMA dirender server sebagai HTML dan tak pernah lewat sana.
(function () {
  try {
    const n = document.getElementById('lab-jejak');
    if (n) S.dasarDisunting = parseInt(n.dataset.disunting || '0', 10) || 0;
  } catch (e) { /* jejak tak dirender: biarkan 0, server menerima apa adanya */ }
})();

// Spanduk verifikasi di atas kanvas. Tiga keadaan, dan ketiganya harus bisa
// dicapai TANPA memuat ulang halaman: pindah gambar memakai /api/label-data,
// dan menyimpan juga tidak memuat ulang. Spanduk yang tetap berkata "belum
// diverifikasi" sesudah Simpan ditekan membuat orang menyimpan lagi dan lagi;
// spanduk yang menempel saat pindah gambar membuat gambar hasil kerja manusia
// tampak seperti hasil AI.
//   'belum'    hasil AI, belum ada manusia yang menyetujuinya
//   'sudah'    baru saja disimpan manusia di sesi ini
//   'tak-usah' bukan hasil AI: spanduk disembunyikan, labeler seperti biasa
/* "Tandai terverifikasi": menyimpan apa adanya supaya server membuang
 * perlu_dicek (lihat KUNCI_ATAS di routers/annotate.py). Dibutuhkan karena
 * autosave hanya menyimpan kalau ada yang BERUBAH: hasil AI yang sudah benar
 * tak pernah tersentuh, jadi ia menetap sebagai "belum diverifikasi"
 * selamanya walau sudah dibaca orang satu per satu. Spanduknya berpindah
 * keadaan lewat jalur simpan yang sama, jadi tak ada dua sumber kebenaran. */
function pasangTandaiVerif() {
  const b = el('lab-verif-ok');
  if (!b) return;
  b.addEventListener('click', async () => {
    b.disabled = true;
    try { await simpan(); } finally { b.disabled = false; }
  });
}

function keadaanVerif(k) {
  const n = el('lab-verif');
  if (!n) return;
  n.dataset.keadaan = k;
  n.hidden = (k === 'tak-usah');
}

function perbaruiJejak(pelabel, epoch) {
  const n = el('lab-jejak');
  if (!n) return;
  let wkt = '';
  if (epoch) {
    const t = new Date(epoch * 1000);
    const hh = String(t.getHours()).padStart(2, '0');
    const mm = String(t.getMinutes()).padStart(2, '0');
    wkt = `${t.getDate()} ${_BULAN_JEJAK[t.getMonth()]} ${hh}:${mm}`;
  }
  // Teks diisi lewat node, bukan string, supaya nama pelabel tak bisa jadi HTML.
  n.textContent = '';
  if (pelabel) {
    n.appendChild(document.createTextNode('oleh '));
    const b = document.createElement('b');
    b.textContent = pelabel;
    n.appendChild(b);
  }
  if (wkt) {
    const s = document.createElement('span');
    s.className = 'mono';
    s.textContent = (pelabel ? ' ' : '') + wkt;
    n.appendChild(s);
  }
  n.dataset.pelabel = pelabel || '';
  n.dataset.disunting = epoch || 0;
  n.hidden = !(pelabel || epoch);
}

// Satu simpanan pada satu waktu. Dua permintaan yang terbang BERSAMAAN
// membawa `dasar` yang sama -- cap waktu anotasi yang dipegang kanvas saat
// keduanya berangkat. Yang pertama tiba menulis cap baru di disk; yang kedua
// lalu dinilai server sebagai hendak menimpa tulisan orang lain, padahal itu
// tulisan sendiri yang baru saja lewat. Dari situlah peringatan "anotasi
// gambar ini sudah berubah di disk (terakhir disimpan <diri sendiri>)" muncul
// pada satu tab tanpa seorang pun menyentuh berkasnya.
//
// Terjadinya mudah: autosave menyala 600 ms sesudah coretan terakhir, lalu
// panah ditekan dan `pindah()` menyimpan lagi karena kanvas masih kotor,
// padahal simpanan autosave belum dijawab. Makin lambat server menjawab,
// makin lebar jendelanya. Diserialkan di sini, yang kedua berangkat SESUDAH
// yang pertama memperbarui `S.dasarDisunting`, jadi dasarnya sudah benar.
let _simpanJalan = null;

async function simpan(diam = false) {
  const sebelumnya = _simpanJalan;
  const jalan = (async () => {
    // Kegagalan yang sebelumnya tidak boleh membatalkan yang ini; ia cuma
    // ditunggu selesai, bukan dijadikan syarat.
    if (sebelumnya) { try { await sebelumnya; } catch (e) { /* diabaikan */ } }
    return _simpanSekali(diam);
  })();
  _simpanJalan = jalan;
  try {
    return await jalan;
  } finally {
    if (_simpanJalan === jalan) _simpanJalan = null;
  }
}

async function _simpanSekali(diam = false) {
  clearTimeout(waktuAutosave);
  // Satu pintu untuk seluruh jalur penulisan: tombol Simpan, Ctrl+S, dan
  // simpan otomatis semuanya lewat sini. Menjaganya di sini saja berarti tidak
  // ada jalur yang lupa dijaga.
  if (BACA_SAJA) {
    if (!diam) toast(T('Gambar ini ditugaskan ke orang lain; hanya bisa dilihat'));
    return;
  }
  const tanpaKelas = S.shapes.filter(s => !s.label).length;
  if (tanpaKelas) { toast(T('%(a1)s bentuk belum punya kelas', {a1: tanpaKelas})); return; }
  status(T('Menyimpan…'));
  // Gambar yang SEDANG disimpan. Jawabannya bisa tiba sesudah orangnya pindah
  // gambar -- tombol kembali peramban memanggil muatGambar tanpa menunggu
  // simpanan selesai. Keadaan kanvas sesudah itu milik gambar LAIN, dan
  // menimpanya dengan jawaban milik gambar tadi menaruh cap waktu gambar
  // sebelumnya pada gambar sekarang.
  const jalur = D.path;
  try {
    const r = await fetch('/api/simpan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path: D.path,
        // Seluruh field dikirim balik, termasuk `titipan` berisi field asing
        // dari AnyLabeling (difficult, attributes, ...). Kalau tidak, berkas
        // buatan desktop kehilangan datanya begitu disimpan dari web.
        shapes: S.shapes.map(s => ({
          label: s.label, shape_type: s.shape_type, points: s.points,
          text: s.text || '', group_id: s.group_id ?? null,
          flags: s.flags || {}, titipan: s.titipan || {},
        })),
        flags: S.flags,
        // Catatan tingkat gambar ikut dikirim supaya bisa DISUNTING dari web,
        // bukan sekadar terbawa lewat jalur field asing.
        teks_gambar: S.teksGambar,
        // Cap waktu anotasi yang SEDANG dipegang kanvas ini. Server memakainya
        // untuk menolak simpanan yang akan menimpa tulisan orang lain yang
        // datang sesudah gambar ini dibuka. Datanya sudah dikirim server sejak
        // dulu dan disimpan di sini; yang tak pernah ada cuma pemakaiannya.
        dasar: S.dasarDisunting || 0,
      }),
    });
    const j = await r.json();
    const masihDisini = (D.path === jalur);
    if (j && j.konflik) {
      // BUKAN sekadar toast yang lewat: autosave akan mencobanya lagi dan
      // orang tak pernah membaca pesan yang berkedip. Ditahan sampai dijawab.
      // Sudah pindah gambar: konfliknya milik gambar tadi. Memuat ulang
      // halaman di sini justru membuang pekerjaan di gambar yang sekarang.
      if (!masihDisini) { toast(j.error || T('Anotasi berubah di disk')); return; }
      S.kotor = true;
      status(T('Tidak disimpan: berubah di disk'));
      if (window.confirm((j.error || T('Anotasi berubah di disk.'))
          + T('\n\nMuat ulang gambar ini sekarang? Perubahan yang belum ')
          + T('tersimpan di layar akan hilang.'))) {
        location.reload();
      }
      return;
    }
    if (!j.ok) { toast(T('Gagal simpan: ') + (j.error || j.detail)); status(T('Gagal simpan')); return; }
    // Berhasil, tetapi orangnya sudah di gambar lain: berkasnya tersimpan,
    // dan itu saja yang perlu. Keadaan kanvas sekarang milik gambar lain.
    if (!masihDisini) return;
    if (j.disunting) S.dasarDisunting = j.disunting;
    S.kotor = false;
    el('btn-simpan').removeAttribute('data-kotor');
    status(T('Tersimpan'));
    // Jejak "oleh <aku> <waktu>" di kepala kanvas langsung diperbarui: saya baru
    // saja menyimpan gambar ini, jadi sayalah pelabel terakhirnya.
    perbaruiJejak(D.aku, Math.floor(Date.now() / 1000));
    // Menyimpan manual MENGHAPUS perlu_dicek di server (lihat KUNCI_ATAS di
    // routers/annotate.py), jadi spanduknya memang sudah berubah keadaan.
    if (el('lab-verif') && el('lab-verif').dataset.keadaan === 'belum') {
      keadaanVerif('sudah');
    }
    const f = D.berkas.find(x => x.path === D.path);
    if (f) { f.n = j.n; f.sev = j.sev; renderBerkas(); }
    perbaruiLatar();
    pesan(T('Tersimpan · %(a1)s objek · %(a2)s', {
      a1: j.n,
      a2: (j.issues || []).join(' · ') || T('tidak ada temuan')}));
    // Peringatan dari penulisan label YOLO selalu ditampilkan, termasuk saat
    // autosave: kalau sebuah bentuk atau kelas tidak ikut tersimpan ke berkas
    // latihan, itu justru hal yang tidak boleh lewat tanpa terlihat.
    if ((j.peringatan || []).length) toast(j.peringatan.join(' · '));
    // Bentuk yang titiknya kurang dibuang server. Diam soal itu membuat orang
    // mengira seluruh yang digambarnya tersimpan.
    else if (j.kurang_titik) {
      toast(T('Tersimpan · %(a1)s bentuk dibuang karena titiknya kurang', {a1: j.kurang_titik}));
    } else if (!diam) toast(T('Tersimpan'));
  } catch (e) {
    toast(T('Gagal menghubungi server'));
    status(T('Gagal simpan'));
  }
}

async function pindah(path) {
  if (!path) { toast(T('Sudah di ujung')); return; }
  // AnyLabeling bawaannya auto_save: True — pindah gambar menyimpan sendiri.
  if (S.kotor && S.v.autosave) {
    await simpan();
    if (S.kotor) { toast(T('Belum tersimpan, pindah dibatalkan')); return; }
  } else if (S.kotor && !confirm(T('Ada perubahan belum disimpan. Tinggalkan?'))) {
    return;
  }
  titipUntukKeepPrev();
  titipZoom();
  await muatGambar(path, true);
}

/* Pindah gambar TANPA memuat ulang halaman — inilah yang membuat panah terasa
 * seketika, seperti Roboflow. Dulu tiap pindah gambar `location.href` memuat
 * ulang seluruh halaman: server merender lagi, peramban mem-parse HTML,
 * daftar berkas (1,4 MB pada projek besar) diurai ulang, dan seluruh kanvas
 * dibangun dari nol. Di sini yang berganti cuma gambar dan anotasinya; daftar
 * berkas, kelas, penangan, dan kanvasnya tetap.
 *
 * Yang mengubah LEBIH dari sekadar gambar+anotasi tetap jatuh ke muat ulang
 * penuh — hak sunting yang berbeda (gambar orang lain jadi baca-saja) atau
 * berkas anotasi rusak menuntut tampilan yang berbeda, dan menyetengahkannya
 * di sini lebih berisiko daripada satu reload yang jujur.
 */
async function muatGambar(path, dorongRiwayat) {
  status(T('Memuat…'));
  let d;
  try {
    const r = await fetch(urlData(path));
    d = await r.json();
  } catch (e) {
    location.href = urlLabel(path);
    return;
  }
  if (!d.ok || d.boleh_ubah === BACA_SAJA || d.rusak) {
    location.href = urlLabel(path);
    return;
  }

  // Data per-gambar yang dipegang D.
  D.path = d.path; D.nama = d.nama; D.W = d.W; D.H = d.H;
  D.prev = d.prev; D.next = d.next; D.shapes = d.shapes;

  // Reset keadaan PER-GAMBAR. Yang global — kelas, mode, setelan View,
  // kecerahan — sengaja dipertahankan; me-reset-nya justru yang dulu bikin
  // kesal saat memuat ulang (kelas terpilih hilang tiap pindah).
  S.shapes = d.shapes.map(s => ({ ...s, points: s.points.map(p => [p[0], p[1]]) }));
  S.flags = { ...(d.flags_gambar || {}) };
  S.teksGambar = d.teks_gambar || '';
  S.label = ''; S.sel = -1; S.terpilih = []; S.selv = -1;
  S.prompt = []; S.kotak = null; S.pratinjau = null; S.draft = null;
  S.seret = null; S.seretKanan = null; S.salinanSeret = null;
  S.kursor = null; S.hover = null; S.sisi = null;
  S.undo = []; S.redo = [];
  S.kotor = false;
  el('btn-simpan').removeAttribute('data-kotor');
  // Salin anotasi gambar sebelumnya kalau "Pertahankan anotasi" menyala dan
  // gambar ini masih kosong — sama seperti saat memuat ulang.
  pakaiKeepPrev();

  // Bar atas dan daftar berkas.
  el('lab-berkas').textContent = d.nama; el('lab-berkas').title = d.nama;
  el('lab-ukuran').textContent = d.W + '×' + d.H;
  // Jejak "oleh <pelabel> <tgl>" ikut gambar yang sekarang -- bukan tertinggal
  // di gambar sebelumnya saat menyusuri dengan panah.
  // Dasar penjagaan tabrakan: cap waktu anotasi yang kanvas ini pegang.
  S.dasarDisunting = d.disunting || 0;
  perbaruiJejak(d.pelabel_terakhir || '', d.disunting || 0);
  keadaanVerif(d.perlu_dicek ? 'belum' : 'tak-usah');
  el('lab-urut-n').textContent = d.posisi[0] + ' / ' + d.posisi[1];
  // Kolom lompat ditutup begitu gambarnya berganti: kalau dibiarkan terbuka,
  // penunjuk posisinya tetap tersembunyi di belakangnya dan nomor barunya
  // tak pernah terlihat.
  lompatTutup();
  if (el('lab-files-ct')) el('lab-files-ct').textContent = d.posisi[0] + '/' + d.posisi[1];
  perbaruiNav('prev', d.prev);
  perbaruiNav('next', d.next);
  // sev gambar ini mungkin berubah (mis. baru ditandai latar di tempat lain);
  // segarkan catatannya supaya penanda di daftar berkas benar.
  const f = D.berkas.find(x => x.path === d.path);
  if (f) { f.sev = d.sev; f.n = d.n; }
  renderBerkas();

  // Alamatnya ikut berganti tanpa reload, jadi tombol Back peramban bekerja
  // dan menyalin URL tetap menunjuk gambar yang benar.
  if (dorongRiwayat) {
    history.pushState({ path: d.path }, '',
                      urlLabel(d.path));
  }

  // Gambar terakhir: sudah di cache dari praambil, jadi onload memicu seketika
  // dan render menggambar anotasi baru di atasnya.
  img.src = '/gambar?path=' + encodeURIComponent(d.path);
  pesan('');
}

function perbaruiNav(id, path) {
  const a = el(id);
  if (!a) return;
  if (path) {
    a.href = urlLabel(path);
    a.removeAttribute('data-off');
  } else {
    a.href = '#';
    a.setAttribute('data-off', '');
  }
}

/*
 * Lompat ke nomor urut.
 *
 * Pada job 690 gambar, berpindah dari gambar ke-1 ke gambar ke-500 lewat
 * panah berarti 499 kali tekan, dan di halaman ini tak ada jalan lain sama
 * sekali. Nomor di bilah atas kini bisa diklik lalu diketik.
 *
 * Urutannya memakai D.berkas, daftar yang SAMA dengan yang dipakai panah
 * kiri/kanan dan pra-ambil tetangga. Jadi "gambar ke-500" di sini berarti
 * gambar ke-500 yang sama dengan yang dicapai menekan panah 499 kali, bukan
 * urutan lain yang kebetulan juga ada di halaman ini.
 */
function lompatBuka() {
  const n = el('lab-urut-n'), k = el('lab-urut-ke');
  if (!n || !k || !D.berkas.length) return;
  const i = D.berkas.findIndex(f => f.path === D.path);
  k.value = i >= 0 ? String(i + 1) : '';
  k.placeholder = `1-${D.berkas.length}`;
  n.hidden = true;
  k.hidden = false;
  k.focus();
  k.select();
}

function lompatTutup() {
  const n = el('lab-urut-n'), k = el('lab-urut-ke');
  if (!n || !k) return;
  k.hidden = true;
  n.hidden = false;
}

/** Pindah ke gambar ke-`teks`. -> true kalau nomornya sah. */
function lompatKe(teks) {
  const total = D.berkas.length;
  // Angka saja: menempel nomor dari tempat lain sering membawa spasi,
  // titik ribuan, atau "/ 690" sekalian.
  const v = parseInt(String(teks).replace(/[^0-9]/g, ''), 10);
  if (!Number.isFinite(v) || v < 1 || v > total) {
    toast(`${T('Isi nomor 1 sampai ')}${total.toLocaleString(LOCALE)}`);
    return false;
  }
  const f = D.berkas[v - 1];
  if (!f) return false;
  if (f.path !== D.path) pindah(f.path);
  return true;
}

(() => {
  const n = el('lab-urut-n'), k = el('lab-urut-ke');
  if (!n || !k) return;
  n.addEventListener('click', lompatBuka);
  // Papan ketik juga: elemennya role=button dan bisa difokus, jadi ia harus
  // bisa dibuka tanpa tetikus.
  n.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); lompatBuka(); }
  });
  k.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      if (lompatKe(k.value)) lompatTutup();
    } else if (ev.key === 'Escape') {
      ev.preventDefault();
      lompatTutup();
    }
  });
  // Mengklik ke luar membatalkan, bukan melompat: nomor yang separuh diketik
  // tidak pernah berarti "bawa saya ke sana".
  k.addEventListener('blur', lompatTutup);
})();

// Tombol Back/Forward peramban: pindah tanpa reload juga. Perubahan yang belum
// tersimpan diamankan dulu kalau simpan-otomatis menyala — URL sudah terlanjur
// berganti saat popstate tiba, jadi tidak bisa dibatalkan seperti di pindah().
window.addEventListener('popstate', () => {
  const p = new URLSearchParams(location.search).get('path') || '';
  if (S.kotor && S.v.autosave) simpan();
  titipUntukKeepPrev();
  titipZoom();
  muatGambar(p, false);
});

window.addEventListener('beforeunload', ev => {
  if (S.kotor) { ev.preventDefault(); ev.returnValue = ''; }
});

// ---------------------------------------------------------------- pasang

document.querySelectorAll('.tool[data-mode]').forEach(b => {
  b.onclick = () => setMode(b.dataset.mode);
});
el('ab-clear').onclick = bersihkanPrompt;
el('ab-finish').onclick = finishObject;

/* Buang GAMBAR ini ke tempat sampah projek.
 *
 * Menghapus objek tetap di Del dan di menu klik kanan; tombol ini dulu jalan
 * KETIGA ke sana, sementara tindakan tingkat gambar tak ada sama sekali.
 * Pelabel yang menemukan foto jelas tak terpakai harus keluar ke grid,
 * mencarinya lagi di antara belasan ribu kartu, mencentangnya, lalu menekan
 * Hapus dari projek.
 *
 * Ditanya dulu, dan pertanyaannya menyebut NAMA berkasnya: "Buang gambar
 * ini?" tanpa nama adalah pertanyaan yang tak bisa dijawab orang yang baru
 * saja berpindah gambar dengan panah.
 *
 * `S.kotor` sengaja dimatikan sebelum berpindah: menanyakan "ada perubahan
 * belum disimpan, tinggalkan?" untuk gambar yang baru saja dibuang adalah
 * pertanyaan yang tidak punya jawaban benar.
 */
async function buangGambarIni() {
  if (!D.boleh_buang) return;
  if (!confirm(T('Buang "%(a1)s" dari projek?\n\n', {a1: D.nama})
      + T('Gambar dan anotasinya pindah ke tempat sampah projek, lalu hilang ')
      + T('dari grid, batch anotasi, dan dataset. Masih bisa dipulihkan dari ')
      + T('tempat sampah.'))) return;
  const lanjut = D.next || D.prev || '';
  status(T('Membuang gambar…'));
  let j = null;
  try {
    const r = await fetch('/api/tugas/hapus-gambar', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ gambar: [D.path] }),
    });
    j = await r.json();
  } catch (e) { j = null; }
  if (!j || !j.ok) {
    status('');
    alert((j && j.error) || T('gagal membuang gambar'));
    return;
  }
  S.kotor = false;
  /* Gambar terakhir di daftar: tak ada tetangga untuk dituju, jadi kembali ke
     tempat orangnya datang alih-alih menampilkan kanvas tanpa gambar. */
  if (lanjut) location.href = urlLabel(lanjut);
  else {
    const balik = document.querySelector('.lab-balik');
    location.href = balik ? balik.href : '/';
  }
}
el('btn-buang') && (el('btn-buang').onclick = buangGambarIni);
el('btn-undo').onclick = urungkan;
el('btn-redo').onclick = ulangi;
el('btn-simpan').onclick = simpan;
pasangTandaiVerif();
if (el('btn-latar')) el('btn-latar').onclick = toggleLatar;
el('btn-fit').onclick = muatKeLayar;
el('btn-zin').onclick = () => zoomDi(1.25, c.width / 2, c.height / 2);
el('btn-zout').onclick = () => zoomDi(1 / 1.25, c.width / 2, c.height / 2);
el('cari').oninput = renderBerkas;
el('btn-dup').onclick = duplikatTerpilih;
el('teks').oninput = () => {
  if (S.sel < 0) S.teksGambar = el('teks').value;
  else S.shapes[S.sel].text = el('teks').value;
  tandaiKotor();
};
el('flagbaru').addEventListener('keydown', ev => {
  if (ev.key !== 'Enter') return;
  const v = ev.target.value.trim();
  if (!v) return;
  S.flags[v] = true;
  ev.target.value = '';
  tandaiKotor();
  renderFlags();
});
el('model').onchange = () => { if (S.prompt.length || S.kotak) jalankanSam(); };

/*
 * Penjaga salah ketik nama kelas.
 *
 * Tanpa ini, mengetik "Botol" pada dataset yang kelasnya "botol" langsung
 * membuat kelas keenam tanpa peringatan apa pun. Baru ketahuan saat membuka
 * data.yaml hasil ekspor — atau lebih buruk, saat model dilatih dan satu kelas
 * cuma punya tiga contoh. Padanan `validate_label: exact` di AnyLabeling
 * (label_widget.py:1542-1556), tetapi menahan alih-alih menolak mentah:
 * kelas yang memang baru tetap bisa ditambahkan, hanya perlu disengaja.
 */

/** Jarak sunting Levenshtein, dibatasi supaya berhenti lebih awal. */
function jarakNama(a, b, batas = 2) {
  if (Math.abs(a.length - b.length) > batas) return batas + 1;
  let baris = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    let prev = baris[0];
    baris[0] = i;
    let min = i;
    for (let j = 1; j <= b.length; j++) {
      const simpan = baris[j];
      baris[j] = a[i - 1] === b[j - 1]
        ? prev
        : 1 + Math.min(prev, baris[j], baris[j - 1]);
      prev = simpan;
      if (baris[j] < min) min = baris[j];
    }
    if (min > batas) return batas + 1;      // tidak mungkin membaik lagi
  }
  return baris[b.length];
}

/** Kelas yang paling mirip dengan `v`, atau null kalau tidak ada yang dekat. */
function kelasMirip(v) {
  const p = v.toLowerCase();
  const daftar = [...new Set([...(D.kelas_resmi || []), ...S.kelas])];
  // Beda huruf besar-kecil saja itu tanda paling kuat, jadi didahulukan.
  const sama = daftar.find(k => k.toLowerCase() === p && k !== v);
  if (sama) return sama;
  let terbaik = null, terdekat = 3;
  for (const k of daftar) {
    if (k === v) continue;
    // Nama pendek terlalu mudah "mirip"; 1 huruf beda dari "cup" bisa jadi
    // kelas yang benar-benar lain.
    const batas = Math.min(k.length, v.length) >= 5 ? 2 : 1;
    const d = jarakNama(p, k.toLowerCase(), batas);
    if (d <= batas && d < terdekat) { terdekat = d; terbaik = k; }
  }
  return terbaik;
}

let kelasMenunggu = null;    // nama yang sudah diperingatkan, tinggal ditegaskan

/**
 * Periksa nama kelas. Mengembalikan pesan peringatan, atau '' kalau boleh.
 *
 * Dipakai oleh SEMUA jalur pemberian kelas — dialog objek baru, Ctrl+E, dan
 * kotak "kelas baru" di panel. Dulu penjaganya hanya terpasang di kotak panel,
 * sehingga Ctrl+E — jalur tercepat mengubah kelas — justru satu-satunya yang
 * tanpa pengaman, dan mengetik "Botol" di sana langsung membuat kelas keenam.
 *
 * Menahan, bukan menolak: menegaskan sekali lagi tetap membuat kelasnya.
 */
function periksaKelas(v) {
  if (S.kelas.includes(v) || (D.kelas_resmi || []).includes(v)) { kelasMenunggu = null; return ''; }
  if (kelasMenunggu === v) { kelasMenunggu = null; return ''; }
  const mirip = kelasMirip(v);
  const resmi = D.kelas_resmi || [];
  if (mirip) {
    kelasMenunggu = v;
    return T('"%(a1)s" mirip dengan "%(a2)s". Salah ketik? Tegaskan sekali lagi kalau memang kelas baru.', {a1: v, a2: mirip});
  }
  if (resmi.length) {
    kelasMenunggu = v;
    return T('"%(a1)s" belum ada di daftar %(a2)s kelas dataset. Tegaskan sekali lagi kalau memang kelas baru.', {a1: v, a2: resmi.length});
  }
  return '';                       // dataset tanpa daftar resmi: tidak ada yang dilanggar
}

/*
 * Pilih kelas untuk bentuk BERIKUTNYA. Objek yang sedang terpilih sengaja tidak
 * disentuh: di AnyLabeling panel Labels sama sekali tidak punya jalur ke bentuk
 * yang sudah ada — tooltipnya sendiri berbunyi "Select label to start
 * annotating for it" (label_widget.py:227-229). Dulu memilih kelas di sini
 * diam-diam melabeli ulang objek yang masih terpilih dari pekerjaan sebelumnya,
 * lalu autosave menuliskannya. Untuk mengubah objek yang ada, pakai Ctrl+E.
 */
function pakaiKelas(v) {
  if (!S.kelas.includes(v)) S.kelas.push(v);
  S.kelas.sort();
  S.label = v;
  el('kelasbaru').value = '';
  kelasMenunggu = null;
  render();
  simpanKelasAwal(v);
}

// Kelas yang diketik pemilik ditambahkan ke kelas_awal (tingkat PROJEK) supaya
// tak hilang saat refresh dan muncul di SEMUA batch. `kelasAwal` dideklarasikan
// di dekat awal berkas (sebelum render pertama).
function simpanKelasAwal(v) {
  if (!D.boleh_kelola) return;        // hanya pemilik/editor yang menetapkan kelas projek
  if (kelasAwal.includes(v)) return;  // sudah tersimpan
  kelasAwal.push(v);
  kelasAwal.sort();
  fetch('/api/tugas/kelas-starter', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kelas: kelasAwal }),
  }).then(x => x.json()).then(r => {
    if (!r || !r.ok) {
      kelasAwal = kelasAwal.filter(k => k !== v);   // batal catat kalau gagal
      toast((r && r.error) || T('gagal menyimpan kelas ke projek'));
    }
  }).catch(() => {
    kelasAwal = kelasAwal.filter(k => k !== v);
    toast(T('gagal menyimpan kelas (jaringan)'));
  });
}

// Kelas AMAN dibuang dari daftar: tambahan (kelas_awal) milik pemilik yang
// BELUM dipakai objek mana pun dan bukan kelas resmi classes.txt/data.yaml.
// Kelas yang dipakai/resmi TIDAK bisa dihapus dari sini (biar data asli aman);
// untuk itu pakai Modify Classes saat membuat versi.
function kelasBisaHapus(k) {
  return D.boleh_kelola && kelasAwal.includes(k)
    && !(D.kelas_resmi || []).includes(k)
    && !((D.kelas_hitung || {})[k]);
}

function hapusKelas(k) {
  if (!confirm(T('Hapus kelas "%(a1)s" dari daftar projek?\n\nBelum dipakai di objek ', {a1: k})
    + T('mana pun, jadi aman dibuang. Bisa ditambahkan lagi kapan saja.'))) return;
  const semula = kelasAwal.slice();
  kelasAwal = kelasAwal.filter(x => x !== k);
  S.kelas = S.kelas.filter(x => x !== k);
  if (S.label === k) S.label = '';
  render();
  fetch('/api/tugas/kelas-starter', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kelas: kelasAwal }),
  }).then(x => x.json()).then(r => {
    if (!r || !r.ok) {                      // gagal -> kembalikan
      kelasAwal = semula;
      if (!S.kelas.includes(k)) { S.kelas.push(k); S.kelas.sort(); }
      render();
      toast((r && r.error) || T('gagal menghapus kelas'));
    } else {
      toast(T('Kelas "%(a1)s" dihapus', {a1: k}));
    }
  }).catch(() => {
    kelasAwal = semula;
    if (!S.kelas.includes(k)) { S.kelas.push(k); S.kelas.sort(); }
    render();
    toast(T('gagal menghapus kelas (jaringan)'));
  });
}

el('kelasbaru').addEventListener('input', () => { kelasMenunggu = null; });

el('kelasbaru').addEventListener('keydown', ev => {
  if (ev.key !== 'Enter') return;
  const v = ev.target.value.trim();
  if (!v) return;

  if (!namaKelasSah(v)) {
    toast(T('Nama kelas minimal dua karakter.'));
    return;
  }
  const pesanGuard = periksaKelas(v);
  if (pesanGuard) { toast(pesanGuard); return; }
  pakaiKelas(v);
});

el('prev').onclick = e => { e.preventDefault(); pindah(D.prev); };
el('next').onclick = e => { e.preventDefault(); pindah(D.next); };
// href awal panah dibangun ulang dengan KONTEKS (templat menaruhnya tanpa
// konteks): klik-tengah / buka-tab-baru pun tetap dalam subset yang sama.
perbaruiNav('prev', D.prev);
perbaruiNav('next', D.next);
window.addEventListener('resize', () => {
  // resizeEvent -> adjust_scale() di AnyLabeling: selama bukan zoom manual,
  // gambar dipaskan ulang. Tanpa ini, membuka/menutup panel membuat gambar
  // tidak lagi muat dan sebagiannya keluar area tanpa cara mudah kembali.
  ukur();
  if (S.zoomManual) gambar(); else muatKeLayar();
});

img.onload = () => {
  ukur();
  // Zoom dipertahankan hanya kalau setelannya menyala; kalau tidak, kembali
  // muat-jendela seperti biasa.
  if (!pakaiZoomTitipan()) muatKeLayar();
  render();
  // Nama berkasnya sudah terpampang di bar atas; mengulangnya di slot pesan
  // hanya memakan tempat yang dipakai kalimat hasil menyimpan.
  pesan('');
  status(T('Siap'));
  // Baru SESUDAH gambar ini tampil: siapkan tetangganya di latar. Foto di
  // dataset ini 2296x4080 ~3 MB; di jaringan kantor mengunduhnya baru saat
  // panah ditekan memakan 2-3 detik tiap pindah. Diambil lebih dulu, ia sudah
  // di cache peramban saat panah ditekan, jadi pindahnya terasa seketika —
  // sama seperti Roboflow. Ditaruh di onload supaya tidak berebut jalur
  // dengan gambar yang sedang ditunggu orang.
  praambilTetangga();
  panaskanSam();
};
img.onerror = () => { pesan(T('Gambar gagal dimuat')); toast(T('Gambar gagal dimuat')); };

/* Siapkan embedding SAM gambar INI lebih awal, di latar.

   Klik PERTAMA pada sebuah gambar membayar satu kali jalan encoder: terukur
   di prod pada sam2:small, 1,5 sampai 2,0 detik. Klik kedua dan seterusnya
   0,03 detik, karena memakai embedding yang sama. Melabeli berarti terus
   berpindah gambar, jadi harga itu dibayar berulang-ulang, satu kali tiap
   gambar, dan itulah yang terasa lambat.

   Yang dilakukan di sini bukan mempercepat encodernya melainkan memindahkan
   waktunya: dikerjakan begitu gambarnya tampil, selagi orangnya masih
   memandangi objek dan memutuskan mau mengklik di mana.

   Hanya saat alat AI yang sedang dipakai. Orang yang melabeli manual tak
   perlu membebani GPU untuk sesuatu yang tak akan ia pakai, dan GPU itu
   dipakai bersama training serta pembuatan versi.

   Gagal tidak diapa-apakan: ini kenyamanan, bukan pekerjaan. Kalau gagal,
   klik pertama cuma kembali selambat sebelumnya. */
const MODE_AI = ['p+', 'p-', 'rect'];
let _panasUntuk = '';
let _panasWaktu = null;
/* Pemanasan DITUNDA sebentar, bukan dikirim begitu gambar tampil. Orang yang
   menyusuri dengan panah melewati belasan gambar dalam beberapa detik, dan
   tiap gambar yang cuma lewat menitipkan satu encode penuh yang tak pernah
   dipakai. Pada sam3 satu encode 1,29 detik dan seluruh pekerjaan SAM di
   server berbagi satu mesin, jadi titipan itu menumpuk di depan klik orang
   lain yang sungguhan ditunggu. Ditunda, yang dipanaskan hanya gambar yang
   benar-benar ditatap. */
const JEDA_PANAS = 350;

function panaskanSam() {
  clearTimeout(_panasWaktu);
  _panasWaktu = setTimeout(_panaskanSekarang, JEDA_PANAS);
}

async function _panaskanSekarang() {
  if (!D.path || _panasUntuk === D.path) return;
  if (!MODE_AI.includes(S.mode)) return;
  _panasUntuk = D.path;
  try {
    await fetch('/api/sam/panaskan', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: D.path, model: el('model').value }),
    });
  } catch (e) { /* biarkan: klik pertama cuma kembali selambat sebelumnya */ }
}

/* Ambil-dulu beberapa gambar tetangga ke cache peramban. ±2, bukan cuma ±1:
   orang menekan panah beruntun ke satu arah, dan yang kedua harus sudah siap
   juga sebelum yang pertama selesai dilihat. /gambar sudah mengizinkan cache
   (max-age 300), jadi Image() yang dibuang tetap meninggalkan isinya di cache
   untuk dipakai <img> di halaman berikutnya. */
let _praambil = [];
function praambilTetangga() {
  const i = D.berkas.findIndex(f => f.path === D.path);
  if (i < 0) return;
  // Urutan menentukan di jaringan lambat: satu foto 3 MB butuh detik untuk
  // sampai, jadi yang paling mungkin ditekan harus diambil DULUAN. Orang
  // menyusuri maju, maka next lebih dulu dari prev, dan yang dekat sebelum
  // yang jauh: [i+1, i-1, i+2, i-2].
  _praambil = [i + 1, i - 1, i + 2, i - 2]
    .filter(k => k >= 0 && k < D.berkas.length)
    .map(k => {
      const im = new Image();
      im.src = '/gambar?path=' + encodeURIComponent(D.berkas[k].path);
      return im;                 // referensi ditahan supaya tidak keburu di-GC
    });
}
img.src = '/gambar?path=' + encodeURIComponent(D.path);

setMode('p+');
renderBerkas();
render();

// ------------------------------------------------- kecerahan & kontras

/*
 * Nilainya diingat PER GAMBAR, sama seperti brightness_contrast_values di
 * AnyLabeling — bukan setelan global. Gambar yang gelap biasanya cuma
 * sebagian, jadi menyeret setelan itu ke seluruh dataset lebih sering
 * mengganggu daripada menolong.
 */
const KUNCI_CERAH = 'labelapp_cerah';

function bacaCerah() {
  try { return JSON.parse(sessionStorage.getItem(KUNCI_CERAH)) || {}; }
  catch (e) { return {}; }
}

function terapkanCerah(simpan) {
  const bs = el('cerah'), ks = el('kontras');
  if (!bs || !ks) return;
  S.cerah = bs.value / 50;
  S.kontras = ks.value / 50;
  el('cerah-nilai').textContent = S.cerah.toFixed(2);
  el('kontras-nilai').textContent = S.kontras.toFixed(2);
  if (simpan) {
    const d = bacaCerah();
    if (bs.value == 50 && ks.value == 50) delete d[D.path];
    else d[D.path] = [Number(bs.value), Number(ks.value)];
    try { sessionStorage.setItem(KUNCI_CERAH, JSON.stringify(d)); } catch (e) { /* abai */ }
  }
  gambar();
}

(function pasangCerah() {
  const bs = el('cerah'), ks = el('kontras');
  if (!bs || !ks) return;
  const tersimpan = bacaCerah()[D.path];
  if (Array.isArray(tersimpan)) { bs.value = tersimpan[0]; ks.value = tersimpan[1]; }
  bs.oninput = ks.oninput = () => terapkanCerah(true);
  el('btn-reset-cerah').onclick = () => {
    bs.value = 50; ks.value = 50; terapkanCerah(true);
  };
  terapkanCerah(false);
})();

// ------------------------------------------------- keep_prev

/*
 * Padanan "Keep Previous Annotation" (label_widget.py:2184-2195).
 *
 * Syaratnya sama persis dan itu penting: objek gambar sebelumnya hanya disalin
 * kalau gambar yang baru dibuka BELUM punya objek sama sekali. Tanpa syarat
 * itu, anotasi yang sudah benar akan tertimpa.
 */
const KUNCI_KEEPPREV = 'labelapp_bentuk_sebelumnya';

function titipUntukKeepPrev() {
  if (!S.v.keepPrev) return;
  try {
    sessionStorage.setItem(KUNCI_KEEPPREV, JSON.stringify(
      S.shapes.filter(s => s.label)));
  } catch (e) { /* abai */ }
}

// Dipanggil SETELAH muatView(), karena baru di sana S.v.keepPrev punya nilai
// yang sebenarnya. Dipanggil lebih awal, fiturnya diam-diam tidak pernah aktif.
function pakaiKeepPrev() {
  if (!S.v.keepPrev || S.shapes.length) return;
  let sebelumnya = [];
  try { sebelumnya = JSON.parse(sessionStorage.getItem(KUNCI_KEEPPREV)) || []; }
  catch (e) { /* abai */ }
  if (!sebelumnya.length) return;
  S.shapes = sebelumnya.map(s => ({
    ...s, points: s.points.map(([x, y]) => [kurungX(x), kurungY(y)]) }));
  tandaiKotor();
  pesan(T('%(a1)s objek disalin dari gambar sebelumnya, periksa dulu', {a1: S.shapes.length}));
  render();
}

// ---------------------------------------------------------------- menu View

/*
 * Meniru menu View AnyLabeling: panel bisa disembunyikan satu-satu, dan
 * beberapa hal tampilan dimatikan. Semua tersimpan di localStorage supaya
 * pilihan orang tidak hilang saat pindah gambar — di AnyLabeling setelan ini
 * juga bertahan lewat ~/.anylabelingrc.
 */
const VKUNCI = 'labelapp_view';

function simpanView() {
  const panel = {};
  document.querySelectorAll('#view-isi input[data-panel]').forEach(cb => {
    panel[cb.dataset.panel] = cb.checked;
  });
  localStorage.setItem(VKUNCI, JSON.stringify({ v: S.v, panel }));
}

/*
 * keep_prev_scale (label_widget.py:606-612). Di AnyLabeling zoom per gambar
 * disimpan di memori aplikasi; di sini pindah gambar memuat ulang halaman, jadi
 * nilainya dititipkan. Sebelumnya kotak centangnya sama sekali tidak pernah
 * dibaca — menyalakannya tidak mengubah apa pun.
 */
const KUNCI_ZOOM = 'labelapp_zoom_tetap';

function titipZoom() {
  if (!S.v.zoomTetap) return;
  try {
    sessionStorage.setItem(KUNCI_ZOOM, JSON.stringify(
      { zoom: S.zoom, panx: S.panx, pany: S.pany }));
  } catch (e) { /* mode privat */ }
}

function pakaiZoomTitipan() {
  if (!S.v.zoomTetap) return false;
  try {
    const d = JSON.parse(sessionStorage.getItem(KUNCI_ZOOM) || 'null');
    if (!d || !d.zoom) return false;
    S.zoom = d.zoom; S.panx = d.panx; S.pany = d.pany;
    gambar();
    return true;
  } catch (e) { return false; }
}

function terapkanPanel(id, tampil) {
  const n = el(id);
  if (n) n.hidden = !tampil;
  // Tombol relnya ikut: tombol yang ditekan lalu tidak melakukan apa-apa lebih
  // membingungkan daripada tombol yang memang tidak ada di situ.
  const tb = document.querySelector(`.lab-rel .rel[data-pan="${id}"]`);
  if (tb) tb.hidden = !tampil;
  if (!tampil && n && n.hasAttribute('data-aktif')) pilihPanel(null);
}

/*
 * Dengan "Simpan otomatis" menyala, tiap objek berkelas langsung ditulis ke
 * disk, jadi tombol "Simpan" manual di pojok kanan atas mubazir dan rancu
 * berdampingan dengan "Jadikan objek" (yang menyahkan pratinjau SAM jadi objek,
 * bukan menyimpan berkas). Sembunyikan saat autosave hidup; tampilkan lagi kalau
 * autosave dimatikan, karena di situ simpan manual memang perlu. Ctrl+S tetap.
 * Pakai style.display, bukan atribut `hidden`, karena .tbl menetapkan display
 * sendiri yang akan menang atas aturan [hidden] bawaan peramban.
 */
function perbaruiTombolSimpan() {
  const b = el('btn-simpan');
  if (b) b.style.display = S.v.autosave ? 'none' : '';
}

function muatView() {
  let d = {};
  try { d = JSON.parse(localStorage.getItem(VKUNCI)) || {}; } catch (e) { /* abai */ }
  Object.assign(S.v, d.v || {});
  const peta = { 'v-teks': 'teks', 'v-grup': 'grup',
                 'v-kelas': 'namaKelas',
                 'v-isi': 'isi', 'v-silang': 'silang',
                 'v-tanyakelas': 'tanyaKelas',
                 'v-labelterakhir': 'labelTerakhir', 'v-zoomtetap': 'zoomTetap',
                 'v-autosave': 'autosave', 'v-keepprev': 'keepPrev' };
  for (const [id, kunci] of Object.entries(peta)) {
    const cb = el(id);
    if (!cb) continue;
    cb.checked = !!S.v[kunci];
    cb.onchange = () => {
      S.v[kunci] = cb.checked; simpanView(); gambar(); perbaruiTombolSimpan();
    };
  }
  perbaruiTombolSimpan();
  document.querySelectorAll('#view-isi input[data-panel]').forEach(cb => {
    const p = cb.dataset.panel;
    if (d.panel && p in d.panel) cb.checked = d.panel[p];
    terapkanPanel(p, cb.checked);
    cb.onchange = () => { terapkanPanel(p, cb.checked); simpanView(); };
  });
}

/*
 * toggle_polygons (label_widget.py:2069-2073): mengubah centang SETIAP objek di
 * panel Objects, bukan menyalakan sebuah saringan tersendiri. Karena itulah di
 * AnyLabeling ia dua aksi terpisah, bukan satu centang — dan karena itu pula
 * objek yang disembunyikan satu-satu bisa dikembalikan sekaligus. Dulu di sini
 * tidak ada padanannya sama sekali: yang sudah disembunyikan hanya bisa
 * dimunculkan satu per satu.
 */
function tampilkanSemuaObjek(tampil) {
  S.shapes.forEach(s => { s.sembunyi = !tampil; });
  if (!tampil) { S.hover = null; S.sisi = null; petunjuk(null); }
  render();
  toast(tampil ? T('Semua objek ditampilkan') : T('Semua objek disembunyikan'));
}

el('v-tampilsemua').onclick = () => tampilkanSemuaObjek(true);
el('v-sembunyisemua').onclick = () => tampilkanSemuaObjek(false);

const menuView = el('menu-view');
el('view-tombol').onclick = ev => {
  ev.stopPropagation();
  menuView.toggleAttribute('data-buka');
};
document.addEventListener('click', ev => {
  if (!menuView.contains(ev.target)) menuView.removeAttribute('data-buka');
});

// ------------------------------------------------------------------ rel panel

/*
 * Rel ikon di kiri memilih SATU panel yang tampil. Sebelumnya keenam panel
 * bertumpuk sekaligus di satu kolom: yang paling sering dipakai — daftar objek
 * — terdorong ke tengah oleh Setelan dan Flags yang jarang disentuh, dan
 * kolomnya jadi lebih tinggi daripada layar.
 *
 * Menu View tetap berlaku di atas ini: panel yang dimatikan di sana hilang
 * beserta tombol relnya, dan kalau yang dimatikan kebetulan sedang tampil,
 * pilihannya pindah ke tombol pertama yang masih hidup.
 */
const KUNCI_PANEL = 'labelapp_panel_aktif';

function pilihPanel(id) {
  const tombol = [...document.querySelectorAll('.lab-rel .rel')];
  // null berarti "pilih apa saja yang masih hidup" — dipakai saat panel yang
  // sedang tampil dimatikan lewat menu View.
  if (!id || !document.querySelector(`.lab-rel .rel[data-pan="${id}"]:not([hidden])`)) {
    const t = tombol.find(b => !b.hidden);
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

/* Di layar sempit (<=620px) panel jadi laci melayang di atas kanvas: menekan
 * tombol rel MEMBUKA lacinya dengan panel itu; menekan tombol yang sama lagi
 * menutupnya. Di layar lebar perilakunya seperti biasa — panel langsung
 * berganti tanpa laci. */
const _sempit = () => window.matchMedia('(max-width: 620px)').matches;
const _labWrap = document.querySelector('.lab-wrap');
function tutupLaci() { if (_labWrap) _labWrap.removeAttribute('data-laci'); }
if (_labWrap) {
  const backdrop = document.createElement('div');
  backdrop.className = 'lab-laci-tutup';
  backdrop.addEventListener('click', tutupLaci);
  _labWrap.appendChild(backdrop);
  // Laci yang terbuka lalu layar dilebarkan lagi tidak boleh tertinggal
  // "terbuka" secara tak terlihat.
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

/* Di HP palet alat hanya menampilkan alat inti; tombol "Rincian" membuka
 * sisanya (Kotak AI, Bulat, Garis, Rantai, Titik, Latar, alat bantu keypoint).
 * Polanya sama dengan tombol saringan grid Dataset (.bar-saring.terbuka): satu
 * tombol melipat kontrol sekunder. Hanya berpengaruh di layar sempit —
 * tombolnya disembunyikan CSS di desktop dan .terbuka tak dipakai di sana, jadi
 * tata letak desktop tak tersentuh. Kami cuma menyalakan/mematikan kelas pada
 * tombol yang sudah ada; penangan setMode/aksi tiap alat tetap apa adanya. */
(() => {
  const palet = document.getElementById('lab-palet');
  const tombol = document.getElementById('palet-rincian');
  if (!palet || !tombol) return;
  const setBuka = buka => {
    palet.classList.toggle('terbuka', buka);
    tombol.setAttribute('aria-expanded', String(buka));
  };
  tombol.addEventListener('click', () => {
    if (!_sempit()) return;                 // desktop: tombol tak terlihat
    setBuka(!palet.classList.contains('terbuka'));
  });
  // Memilih salah satu alat sekunder langsung menutup lacinya lagi: begitu
  // modenya terpasang, palet balik ke tampilan ringkas.
  palet.querySelectorAll('.tool[data-sekunder]').forEach(b => {
    b.addEventListener('click', () => setBuka(false));
  });
  // Ketuk di luar palet menutupnya (seperti menu View & laci panel).
  document.addEventListener('click', ev => {
    if (palet.classList.contains('terbuka') && !palet.contains(ev.target)) setBuka(false);
  });
  // Layar dilebarkan lagi: jangan tertinggal "terbuka" secara tak terlihat.
  window.addEventListener('resize', () => { if (!_sempit()) setBuka(false); });
})();

muatView();
(() => {
  let simpanan = null;
  try { simpanan = localStorage.getItem(KUNCI_PANEL); } catch (e) { /* abai */ }
  pilihPanel(simpanan);
})();
pakaiKeepPrev();
render();

/* ============================================================ KEYPOINT
   Editor template skeleton/keypoint projek (hanya pemilik — tombolnya cuma
   dirender untuk boleh_kelola). Form sederhana: nama keypoint (urut = slot
   YOLO-pose), edge, dan pasangan cermin kiri-kanan -> flip_idx. Disimpan ke
   .tugas.json lewat /api/tugas/skeleton (ds kosong = projek yang dibuka).
   Mode MENGGAMBAR keypoint menyusul di langkah berikut; di sini baru templat. */
(() => {
  const tombol = el('btn-skeleton-tpl');
  if (!tombol) return;                       // bukan pemilik
  const dlg = el('dlg-skel');
  const baris = t => String(t || '').split('\n').map(s => s.trim()).filter(Boolean);

  // flip_idx -> daftar pasangan "i-j" (hanya yang saling tukar, i<j).
  function flipKePasangan(flip) {
    const out = [];
    for (let i = 0; i < flip.length; i++) {
      if (flip[i] > i && flip[flip[i]] === i) out.push(i + '-' + flip[i]);
    }
    return out.join('\n');
  }

  /* ---------------------------------------------- penyunting visual template

     Dua hal yang sebelumnya tak bisa diatur sama sekali:

       BENTUK  -- "Drop semua" menebak sendiri, dan tebakannya tak pernah
                  lurus. Di sini bentuknya disusun sekali lalu disimpan
                  sebagai `tata`, dan setiap drop memakainya.
       GARIS   -- edge diketik buta sebagai pasangan indeks. Menyusun 36 garis
                  untuk 33 titik berarti menghafal nomor tiap titik.

     Koordinat disimpan ternormalkan 0..1 terhadap kotak objek, sama seperti
     yang dipakai dropTemplate, jadi tak ada penerjemahan di tempat lain. */
  const SK = { tata: [], edge: [], mode: 'tata', snap: true, pilih: null,
               seret: -1 };
  const KISI = 40;                      // 1/40 -> garis lurus mudah didapat
  // Sisipan tepi. Nilai 0 dan 1 adalah tepi kotak objek, dan memetakannya
  // tepat ke pinggir kanvas memotong setengah bulatan titik beserta namanya,
  // lalu membuat titik di tepi mustahil diseret karena separuh sasarannya di
  // luar kanvas.
  const TEPI = 26;
  function skPeta(c) {
    return { x0: TEPI, y0: TEPI, w: c.width - TEPI * 2, h: c.height - TEPI * 2 };
  }

  function skNama() { return baris(el('skel-titik').value); }

  function skSesuaikanPanjang() {
    const n = skNama().length;
    while (SK.tata.length < n) {
      // Titik baru ditaruh melingkar, bukan menumpuk di satu sudut: yang
      // menumpuk mustahil dipisahkan lagi dengan tetikus.
      const i = SK.tata.length, a = (i / Math.max(n, 1)) * Math.PI * 2;
      SK.tata.push([0.5 + Math.cos(a) * 0.42, 0.5 + Math.sin(a) * 0.42]);
    }
    SK.tata.length = n;
    SK.edge = SK.edge.filter(([i, j]) => i < n && j < n && i !== j);
  }

  function skGambar() {
    const c = el('skel-kanvas');
    if (!c) return;
    const g = c.getContext('2d'), W = c.width, H = c.height;
    const nama = skNama();
    g.clearRect(0, 0, W, H);
    g.fillStyle = '#12161c'; g.fillRect(0, 0, W, H);
    /* Kisi gaya kertas matematika: tiga tingkat ketebalan.

       Satu tingkat saja tak cukup untuk menilai kelurusan. Garis seragam yang
       samar hilang di latar gelap, dan yang cukup terang jadi bising sampai
       bentuknya sendiri tenggelam. Dengan garis tebal tiap lima petak, mata
       bisa menghitung dan membandingkan dua titik yang berjauhan tanpa
       menyusuri satu per satu; sumbu tengah memberi acuan simetri. */
    const garis = (n, gaya, lebar) => {
      g.strokeStyle = gaya; g.lineWidth = lebar;
      for (let i = 0; i <= KISI; i += n) {
        const x = Math.round(i / KISI * W) + .5, y = Math.round(i / KISI * H) + .5;
        g.beginPath(); g.moveTo(x, 0); g.lineTo(x, H); g.stroke();
        g.beginPath(); g.moveTo(0, y); g.lineTo(W, y); g.stroke();
      }
    };
    garis(1, 'rgba(255,255,255,.08)', 1);          // petak halus
    garis(5, 'rgba(255,255,255,.20)', 1);          // tiap lima petak
    g.strokeStyle = 'rgba(120,200,255,.30)'; g.lineWidth = 1;
    g.beginPath(); g.moveTo(Math.round(W / 2) + .5, 0);
    g.lineTo(Math.round(W / 2) + .5, H); g.stroke();
    g.beginPath(); g.moveTo(0, Math.round(H / 2) + .5);
    g.lineTo(W, Math.round(H / 2) + .5); g.stroke();
    const m = skPeta(c);
    // Bingkai kotak objek: tanpa itu tak ada acuan di mana tepi objek berada,
    // dan 0..1 jadi angka tanpa tempat.
    g.strokeStyle = 'rgba(255,255,255,.22)';
    g.setLineDash([4, 4]); g.lineWidth = 1;
    g.strokeRect(m.x0 + .5, m.y0 + .5, m.w, m.h);
    g.setLineDash([]);
    const P = SK.tata.map(([x, y]) => [m.x0 + x * m.w, m.y0 + y * m.h]);
    g.strokeStyle = '#6fd18a'; g.lineWidth = 2;
    for (const [i, j] of SK.edge) {
      if (!P[i] || !P[j]) continue;
      g.beginPath(); g.moveTo(P[i][0], P[i][1]); g.lineTo(P[j][0], P[j][1]); g.stroke();
    }
    P.forEach(([x, y], i) => {
      const aktif = SK.pilih === i;
      g.fillStyle = aktif ? '#ffd166' : '#58c4ff';
      g.beginPath(); g.arc(x, y, aktif ? 7 : 5, 0, Math.PI * 2); g.fill();
      g.fillStyle = '#e9eef5'; g.font = '11px system-ui, sans-serif';
      g.fillText(nama[i] != null ? nama[i] : i, x + 8, y - 7);
    });
    el('skel-petunjuk').textContent = SK.mode === 'tata'
      ? T('Seret titik untuk menyusun bentuknya. Kisi membantu membuat garis lurus.')
      : (SK.pilih == null
          ? T('Klik titik pertama, lalu titik kedua, untuk menyambung atau memutus garis.')
          : T('Titik "%(a1)s" dipilih. Klik titik kedua.', {a1: nama[SK.pilih] ?? SK.pilih}));
  }

  /* Saat sebuah titik diseret, titik lain yang SEBARIS dengannya ditandai
     garis putus-putus. Kisi menunjukkan ke mana sebuah titik jatuh; ini
     menunjukkan apakah ia sejajar dengan titik yang memang harus sejajar --
     pertanyaan yang sebenarnya ditanyakan orang saat meluruskan bentuk. */
  function skSorotSebaris() {
    if (SK.seret < 0) return;
    const c = el('skel-kanvas'), g = c.getContext('2d'), m = skPeta(c);
    const [ax, ay] = SK.tata[SK.seret];
    const dekat = (a, b) => Math.abs(a - b) < 0.5 / KISI;
    g.save();
    g.strokeStyle = 'rgba(255,209,102,.75)';
    g.setLineDash([5, 4]); g.lineWidth = 1;
    SK.tata.forEach(([x, y], i) => {
      if (i === SK.seret) return;
      if (dekat(x, ax)) {
        g.beginPath();
        g.moveTo(m.x0 + ax * m.w, m.y0 + ay * m.h);
        g.lineTo(m.x0 + x * m.w, m.y0 + y * m.h);
        g.stroke();
      } else if (dekat(y, ay)) {
        g.beginPath();
        g.moveTo(m.x0 + ax * m.w, m.y0 + ay * m.h);
        g.lineTo(m.x0 + x * m.w, m.y0 + y * m.h);
        g.stroke();
      }
    });
    g.restore();
  }

  function skDekat(mx, my) {
    const c = el('skel-kanvas'), m = skPeta(c);
    let best = -1, bd = 14 * 14;
    SK.tata.forEach(([x, y], i) => {
      const dx = m.x0 + x * m.w - mx, dy = m.y0 + y * m.h - my;
      const d = dx * dx + dy * dy;
      if (d < bd) { bd = d; best = i; }
    });
    return best;
  }

  function skPasangEditor() {
    const c = el('skel-kanvas');
    if (!c) return;
    const pos = ev => {
      const r = c.getBoundingClientRect();
      return [(ev.clientX - r.left) * c.width / r.width,
              (ev.clientY - r.top) * c.height / r.height];
    };
    c.addEventListener('mousedown', ev => {
      const [mx, my] = pos(ev), i = skDekat(mx, my);
      if (SK.mode === 'edge') {
        if (i < 0) { SK.pilih = null; skGambar(); return; }
        if (SK.pilih == null || SK.pilih === i) { SK.pilih = i; skGambar(); return; }
        const a = Math.min(SK.pilih, i), b = Math.max(SK.pilih, i);
        const ada = SK.edge.findIndex(([p, q]) =>
          Math.min(p, q) === a && Math.max(p, q) === b);
        if (ada >= 0) SK.edge.splice(ada, 1); else SK.edge.push([a, b]);
        SK.pilih = null; skTulisEdge(); skGambar(); return;
      }
      if (i >= 0) { SK.seret = i; ev.preventDefault(); }
    });
    window.addEventListener('mousemove', ev => {
      if (SK.seret < 0) return;
      const [mx, my] = pos(ev), m = skPeta(c);
      let x = (mx - m.x0) / m.w, y = (my - m.y0) / m.h;
      if (SK.snap) { x = Math.round(x * KISI) / KISI; y = Math.round(y * KISI) / KISI; }
      SK.tata[SK.seret] = [Math.min(1, Math.max(0, x)), Math.min(1, Math.max(0, y))];
      skGambar();
      skSorotSebaris();
    });
    window.addEventListener('mouseup', () => { SK.seret = -1; });

    const mode = (m) => {
      SK.mode = m; SK.pilih = null;
      el('skel-m-tata').toggleAttribute('data-on', m === 'tata');
      el('skel-m-edge').toggleAttribute('data-on', m === 'edge');
      skGambar();
    };
    el('skel-m-tata').onclick = () => mode('tata');
    el('skel-m-edge').onclick = () => mode('edge');
    el('skel-snap').onchange = () => { SK.snap = el('skel-snap').checked; };
    // Merusak, jadi bertanya dulu. Tanpa konfirmasi, satu klik keliru
    // menghapus susunan yang mungkin disusun berjam-jam, dan tak ada jalan
    // kembali selain menutup dialog tanpa menyimpan -- yang tidak terpikirkan
    // oleh orang yang baru saja melihat kanvasnya berantakan.
    el('skel-reset-tata').onclick = () => {
      if (!SK.tata.length
          || confirm(T('Kosongkan susunan di kanvas dan mulai dari lingkaran?\n\n')
                   + T('Yang tersimpan di server belum berubah: selama kamu tidak ')
                   + T('menekan Simpan template, susunan lama masih bisa ')
                   + T('dikembalikan.'))) {
        SK.tata = []; skSesuaikanPanjang(); skGambar();
      }
    };
    el('skel-pulihkan').onclick = () => {
      const sk = D.skeleton || {};
      SK.tata = (sk.tata || []).map(p => [p[0], p[1]]);
      SK.edge = (sk.edge || []).map(e => [e[0], e[1]]);
      skSesuaikanPanjang(); skTulisEdge(); skGambar();
      toast((sk.tata || []).length
        ? T('Kembali ke susunan yang tersimpan')
        : T('Projek ini memang belum punya susunan tersimpan'));
    };
    el('skel-dari-gambar').onclick = skDariGambar;
    el('skel-dari-contoh').onclick = skDariContoh;
    el('skel-titik').addEventListener('input', () => { skSesuaikanPanjang(); skGambar(); });
    el('skel-edge').addEventListener('input', () => {
      try { SK.edge = parsePasangan(el('skel-edge').value, skNama().length); skGambar(); }
      catch (e) { /* diketik separuh: biarkan sampai sah */ }
    });
  }

  function skTulisEdge() {
    el('skel-edge').value = SK.edge.map(e => e[0] + '-' + e[1]).join('\n');
  }

  /* Ambil susunan dari instance LENGKAP di gambar yang sedang dibuka. Inilah
     jalan tercepat menuju bentuk yang benar: labeli satu gambar dengan rapi,
     lalu jadikan dia template. */
  function skDariGambar() {
    const nama = skNama();
    const gids = [...new Set(titikGrupSemua())];
    for (const gid of gids) {
      const pts = titikGrup(gid);
      const rect = S.shapes.find(s => s.group_id === gid && s.shape_type === 'rectangle');
      if (pts.length !== nama.length || !rect) continue;
      const [x0, y0] = rect.points[0], [x1, y1] = rect.points[1];
      const w = (x1 - x0) || 1, h = (y1 - y0) || 1;
      const byName = {};
      pts.forEach(s => { byName[s.label] = s.points[0]; });
      SK.tata = nama.map(n => {
        const p = byName[n] || [x0, y0];
        return [Math.min(1, Math.max(0, (p[0] - x0) / w)),
                Math.min(1, Math.max(0, (p[1] - y0) / h))];
      });
      skGambar();
      toast(T('Susunan diambil dari instance di gambar ini'));
      return;
    }
    toast(T('Butuh satu instance LENGKAP (semua titik + kotak) di gambar ini'));
  }

  async function skDariContoh() {
    const n = skNama().length;
    const c = await ambilTataContoh(n);
    if (c && c.belum_ada_rute) {
      toast(T('Fitur ini menunggu pembaruan server. Sementara itu pakai ')
            + T('"Dari gambar ini" atau susun sendiri di kanvas'));
      return;
    }
    if (!c || !c.tata) {
      toast(T('Belum ada gambar berlabel lengkap di projek ini'));
      return;
    }
    SK.tata = c.tata.map(p => p.slice());
    skGambar();
    toast(T('Susunan diambil dari gambar projek yang sudah dilabeli'));
  }

  function isiForm() {
    const sk = D.skeleton || {};
    el('skel-kelas').value = sk.kelas || '';
    el('skel-titik').value = (sk.titik || []).join('\n');
    el('skel-edge').value = (sk.edge || []).map(e => e[0] + '-' + e[1]).join('\n');
    el('skel-flip').value = flipKePasangan(sk.flip_idx || []);
    el('skel-galat').textContent = '';
    nomori();
    // Penyunting visual mengikuti isi yang baru dimuat.
    SK.tata = (sk.tata || []).map(p => [p[0], p[1]]);
    SK.edge = (sk.edge || []).map(e => [e[0], e[1]]);
    SK.pilih = null;
    skSesuaikanPanjang();
    skGambar();
  }

  function nomori() {
    const nama = baris(el('skel-titik').value);
    el('skel-nomor').textContent = nama.length
      ? nama.map((n, i) => i + '=' + n).join('   ')
      : T('Belum ada keypoint.');
  }

  // "i-j" per baris -> [[i,j]] dengan i,j di [0,K); melempar kalau salah.
  function parsePasangan(teks, K) {
    const out = [];
    for (const b of baris(teks)) {
      const m = b.match(/^(\d+)\s*[-,:]\s*(\d+)$/);
      if (!m) throw new Error(T('format harus "i-j", mis. 0-1 : ') + b);
      const i = +m[1], j = +m[2];
      if (i >= K || j >= K) throw new Error(T('indeks di luar jumlah keypoint: ') + b);
      if (i === j) throw new Error(T('tak boleh menghubungkan titik ke dirinya: ') + b);
      out.push([i, j]);
    }
    return out;
  }

  async function simpan(kosong) {
    const galat = el('skel-galat');
    galat.textContent = '';
    try {
      const titik = kosong ? [] : baris(el('skel-titik').value);
      const K = titik.length;
      if (!kosong) {
        if (K < 2) throw new Error(T('minimal 2 keypoint'));
        if (new Set(titik).size !== K) throw new Error(T('nama keypoint harus unik'));
        if (!(el('skel-kelas').value || '').trim()) throw new Error(T('isi kelas objeknya'));
      }
      const edge = kosong ? [] : parsePasangan(el('skel-edge').value, K);
      // `tata` IKUT dikirim. Sebelum ini tidak, jadi menyimpan template --
      // bahkan hanya untuk mengganti satu nama -- diam-diam MENGHAPUS tata
      // letak yang sudah disusun, dan "Drop semua" kembali menebak sendiri.
      const tata = (kosong || SK.tata.length !== K) ? [] : SK.tata;
      const pasFlip = kosong ? [] : parsePasangan(el('skel-flip').value, K);
      let flip_idx = [];
      if (pasFlip.length) {                   // identitas lalu tukar tiap pasangan
        flip_idx = Array.from({ length: K }, (_, i) => i);
        for (const [i, j] of pasFlip) { flip_idx[i] = j; flip_idx[j] = i; }
      }
      const r = await fetch('/api/tugas/skeleton', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ skeleton: {
          kelas: (el('skel-kelas').value || '').trim(),
          titik, edge, flip_idx, tata } }),
      });
      const j = await r.json();
      if (!j.ok) { galat.textContent = j.error || T('gagal menyimpan'); return; }
      D.skeleton = j.skeleton;
      dlg.hidden = true;
      // Muat ulang supaya mode menggambar keypoint ikut tersedia/hilang.
      location.reload();
    } catch (e) {
      galat.textContent = e.message || String(e);
    }
  }

  skPasangEditor();
  tombol.onclick = () => { isiForm(); dlg.hidden = false; el('skel-titik').focus(); };
  el('skel-batal').onclick = () => { dlg.hidden = true; };
  el('skel-simpan').onclick = () => simpan(false);
  el('skel-hapus').onclick = () => {
    if (confirm(T('Kosongkan template keypoint projek ini?\n\nAnotasi yang sudah ')
              + T('ada tidak dihapus, tapi projek lepas dari mode keypoint.'))) simpan(true);
  };
  el('skel-titik').addEventListener('input', nomori);
  dlg.addEventListener('click', ev => { if (ev.target === dlg) dlg.hidden = true; });
})();

/* ============================================================ MODE KEYPOINT
   Menggambar instance keypoint/pose. Satu instance = 1 rectangle (bbox, auto)
   + K titik `point` ber-group_id sama. Identitas keypoint = label titik = nama
   di template; visibilitas di flags.v (2 visible, 1 occluded, 0 absen). Dua
   cara menaruh: klik berurutan (tempatKeypoint) atau drop semua (dropTemplate).
   bbox dihitung dari hull titik v>=1 (perbaruiBbox); box manual tak diganggu. */

function skelTpl() { return D.skeleton || {}; }
function poseProjek() { return (skelTpl().titik || []).length > 0; }
function vKp(s) {
  const v = s.flags && s.flags.v;
  return (v === 0 || v === 1 || v === 2) ? v : 2;
}
function gidBaru() {
  const ada = new Set(S.shapes.map(s => s.group_id).filter(v => v != null));
  let g = 0; while (ada.has(g)) g++; return g;
}
function titikGrup(gid) {
  return S.shapes.filter(s => s.group_id === gid && s.shape_type === 'point');
}

function petunjukPose() {
  const info = el('modeinfo');
  if (!info) return;
  const t = skelTpl().titik || [];
  info.textContent = (S.pose && S.pose.idx < t.length)
    ? `${T('Keypoint. Taruh: ')}${t[S.pose.idx]} (${S.pose.idx + 1}/${t.length}) · `
      + `Shift = occluded · tombol "Lewati" = absen`
    : T('Keypoint. Klik objek untuk mulai instance baru (%(a1)s titik)', {a1: t.length});
}

function tempatKeypoint(x, y, v) {
  const t = skelTpl().titik || [];
  if (!t.length) { toast(T('Projek ini belum punya template keypoint')); return; }
  if (!S.pose || S.pose.idx >= t.length) S.pose = { gid: gidBaru(), idx: 0 };
  simpanUndo();
  S.shapes.push({ label: t[S.pose.idx], shape_type: 'point', points: [[x, y]],
                  group_id: S.pose.gid, flags: { v }, text: '', titipan: {} });
  S.pose.idx++;
  if (S.pose.idx >= t.length) { perbaruiBbox(S.pose.gid); S.pose = null; }
  tandaiKotor(); petunjukPose(); render();
}

function lewatiTitik() {                 // keypoint sekarang = absen (v=0)
  const t = skelTpl().titik || [];
  if (S.mode !== 'pose' || !t.length) { toast(T('Masuk mode Keypoint dulu')); return; }
  if (!S.pose || S.pose.idx >= t.length) S.pose = { gid: gidBaru(), idx: 0 };
  simpanUndo();
  S.shapes.push({ label: t[S.pose.idx], shape_type: 'point',
                  points: [[kurungX(D.W / 2), kurungY(D.H / 2)]],
                  group_id: S.pose.gid, flags: { v: 0 }, text: '', titipan: {} });
  S.pose.idx++;
  if (S.pose.idx >= t.length) { perbaruiBbox(S.pose.gid); S.pose = null; }
  tandaiKotor(); petunjukPose(); render();
}

/* Bbox pose yang DIGESER atau DIUBAH UKURANNYA dengan tangan tak lagi "auto":
   sejak itu perbaruiBbox membiarkannya (lihat syarat kp_auto di sana), jadi
   menghapus keypoint, meng-Deleted-kannya, atau mengubah visibilitasnya tak lagi
   mengembalikan box ke fit rapat keypoint. Tanpa ini, satu keypoint di-Deleted
   mengecilkan kembali box yang baru saja disesuaikan tangan. */
function lepasKpAuto(i) {
  const s = S.shapes[i];
  if (s && s.shape_type === 'rectangle' && s.group_id != null
      && s.titipan && s.titipan.kp_auto) delete s.titipan.kp_auto;
}

function perbaruiBbox(gid) {
  if (gid == null) return;
  let rect = S.shapes.find(s => s.group_id === gid && s.shape_type === 'rectangle');
  // Box yang pernah diubah tangan (bukan kp_auto) tak diganggu.
  if (rect && !(rect.titipan && rect.titipan.kp_auto)) return;
  const pts = titikGrup(gid).filter(s => vKp(s) >= 1).map(s => s.points[0]);
  if (!pts.length) return;
  const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
  let x0 = Math.min(...xs), y0 = Math.min(...ys),
      x1 = Math.max(...xs), y1 = Math.max(...ys);
  const pad = Math.max(3, (x1 - x0 + y1 - y0) * 0.04);
  const box = [[kurungX(x0 - pad), kurungY(y0 - pad)],
               [kurungX(x1 + pad), kurungY(y1 + pad)]];
  if (rect) rect.points = box;
  else S.shapes.push({ label: skelTpl().kelas || 'objek', shape_type: 'rectangle',
                       points: box, group_id: gid, flags: {}, text: '',
                       titipan: { kp_auto: true } });
}

/* "Saling mengikat" box <-> keypoint. `perbaruiBbox` sudah menangani arah
   keypoint -> box (auto-fit). Dua fungsi ini menangani arah SEBALIKNYA: saat
   bbox instance pose DIPINDAH atau DILEBARKAN, keypoint-nya ikut. Saat seret
   dimulai, posisi awal kotak + tiap titik direkam (tangkapPoseBox); tiap langkah
   seret, titik dipetakan ulang PROPORSIONAL dari kotak LAMA ke kotak BARU --
   geser murni saat dipindah, menskala saat dilebarkan. */
function tangkapPoseBox(i) {
  const s = S.shapes[i];
  if (!(poseProjek() && s && s.shape_type === 'rectangle' && s.group_id != null))
    return null;
  const xs = s.points.map(p => p[0]), ys = s.points.map(p => p[1]);
  const kp = [];
  S.shapes.forEach((t, k) => {
    if (t.group_id === s.group_id && t.shape_type === 'point')
      kp.push({ i: k, p0: [t.points[0][0], t.points[0][1]] });
  });
  if (!kp.length) return null;
  return { gid: s.group_id, kp,
           box0: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)] };
}

function ikatKeypointKeBox(pose) {
  const rect = S.shapes.find(s => s.group_id === pose.gid
                                  && s.shape_type === 'rectangle');
  if (!rect) return;
  const xs = rect.points.map(p => p[0]), ys = rect.points.map(p => p[1]);
  const nx0 = Math.min(...xs), ny0 = Math.min(...ys),
        nx1 = Math.max(...xs), ny1 = Math.max(...ys);
  const [ox0, oy0, ox1, oy1] = pose.box0;
  const ow = ox1 - ox0, oh = oy1 - oy0;
  pose.kp.forEach(k => {
    const fx = ow ? (k.p0[0] - ox0) / ow : 0.5;
    const fy = oh ? (k.p0[1] - oy0) / oh : 0.5;
    S.shapes[k.i].points[0] = [kurungX(nx0 + fx * (nx1 - nx0)),
                               kurungY(ny0 + fy * (ny1 - ny0))];
  });
}

function rapikanBbox() {              // re-fit semua bbox auto ke keypoint-nya
  const gids = new Set(titikGrupSemua());
  gids.forEach(gid => perbaruiBbox(gid));
  tandaiKotor(); render();
  toast(T('Bbox dirapikan ke keypoint'));
}
function titikGrupSemua() {
  return S.shapes.filter(s => s.shape_type === 'point' && s.group_id != null)
                 .map(s => s.group_id);
}

/* Menjatuhkan seluruh titik template sebagai satu instance baru.

   Urutan sumber tata letaknya, dari yang paling tepat:
     1. `tata` projek -- disimpan sendiri lewat "Jadikan tata letak default".
     2. Contoh dari anotasi yang SUDAH ada di projek ini (diambil sekali lewat
        /api/tugas/tata-contoh, lalu diingat selama halaman terbuka).
     3. Elips, cadangan terakhir.

   Nomor 2 ditambahkan karena nomor 3 praktis tak berguna: pada projek
   lapangan basket ia menjatuhkan 33 titik bernomor di sebuah CINCIN yang tak
   menyerupai apa pun, dan tiap titik harus digeser dari nol. Padahal projek
   yang sama sudah berisi ribuan instance lengkap yang bentuknya benar. */
let _tataContoh;                       // undefined = belum pernah diminta

async function ambilTataContoh(n) {
  if (_tataContoh !== undefined) return _tataContoh;
  _tataContoh = null;                  // jangan meminta dua kali walau gagal
  try {
    const r = await fetch('/api/tugas/tata-contoh');
    if (r.status === 404) {
      // Server belum punya rute ini (berkas tampilan sudah naik, kodenya
      // belum). Dibedakan dari "belum ada contoh" supaya pesannya tidak
      // menyalahkan data orang atas keterlambatan deploy.
      _tataContoh = { belum_ada_rute: true };
      return _tataContoh;
    }
    const j = await r.json();
    if (j && j.ok && Array.isArray(j.tata) && j.tata.length === n) {
      _tataContoh = { tata: j.tata, kotak: j.kotak || null };
    }
  } catch (e) { /* luring: jatuh ke cadangan */ }
  return _tataContoh;
}

async function dropTemplate() {
  const t = skelTpl().titik || [];
  if (!t.length) { toast(T('Projek ini belum punya template keypoint')); return; }
  if (S.pose) { perbaruiBbox(S.pose.gid); S.pose = null; }

  const simpan = skelTpl().tata;
  let tata = (simpan && simpan.length === t.length) ? simpan : null;
  let asal = T('tata letak default projek');
  // Kotak tempat template dijatuhkan. Bawaannya 40% di tengah bingkai, yang
  // memang cocok untuk cadangan melingkar. Begitu tata letaknya diambil dari
  // pekerjaan nyata, letaknya pun diambil dari sana: pada lapangan basket
  // kotak khasnya selebar penuh dan dua pertiga bawah bingkai, jadi tanpa ini
  // bentuknya benar tetapi seluruhnya masih harus diperbesar manual.
  let box = [0.3, 0.3, 0.4, 0.4];
  if (!tata) {
    const c = await ambilTataContoh(t.length);
    if (c && c.tata) {
      tata = c.tata;
      if (c.kotak && c.kotak.length === 4) box = c.kotak;
      asal = T('dicontoh dari gambar yang sudah dilabeli');
    }
  }

  simpanUndo();
  const gid = gidBaru();
  const ox = D.W * box[0], oy = D.H * box[1];
  const cw = D.W * box[2], ch = D.H * box[3];
  t.forEach((nama, i) => {
    let x, y;
    if (tata) { x = ox + tata[i][0] * cw; y = oy + tata[i][1] * ch; }
    else { const a = (i / t.length) * Math.PI * 2;
           x = D.W / 2 + Math.cos(a) * cw / 2; y = D.H / 2 + Math.sin(a) * ch / 2; }
    S.shapes.push({ label: nama, shape_type: 'point',
                    points: [[kurungX(x), kurungY(y)]], group_id: gid,
                    flags: { v: 2 }, text: '', titipan: {} });
  });
  perbaruiBbox(gid);
  tandaiKotor(); setMode('edit'); render();
  toast(tata
    ? T('Template dijatuhkan (%(a1)s). Geser tiap titik ke posisinya', {a1: asal})
    : T('Belum ada contoh tata letak di projek ini, jadi titiknya ditaruh ')
      + T('melingkar. Rapikan satu gambar lalu tekan "Jadikan tata letak default"'));
}

function visibilitasKeypoint(v) {
  let idx = [...S.terpilih];
  if (!idx.length && S.hover) idx = [S.hover.i];
  let n = 0;
  idx.forEach(i => {
    const s = S.shapes[i];
    if (s && s.shape_type === 'point' && s.group_id != null) {
      s.flags = { ...(s.flags || {}), v };
      perbaruiBbox(s.group_id);
      n++;
    }
  });
  if (n) { tandaiKotor(); render();
           toast(`${n} keypoint → ${[T('absen'), 'occluded', 'visible'][v]}`); }
  return n > 0;
}

function jadikanTataDefault() {
  const t = skelTpl().titik || [];
  if (!t.length) { toast(T('Belum ada template')); return; }
  const gids = [...new Set(titikGrupSemua())].reverse();
  for (const gid of gids) {
    const pts = titikGrup(gid);
    const rect = S.shapes.find(s => s.group_id === gid && s.shape_type === 'rectangle');
    if (pts.length !== t.length || !rect) continue;
    const [x0, y0] = rect.points[0], [x1, y1] = rect.points[1];
    const w = (x1 - x0) || 1, h = (y1 - y0) || 1;
    const byName = {};
    pts.forEach(s => { byName[s.label] = s.points[0]; });
    const tata = t.map(n => {
      const p = byName[n] || [x0, y0];
      return [Math.min(1, Math.max(0, (p[0] - x0) / w)),
              Math.min(1, Math.max(0, (p[1] - y0) / h))];
    });
    fetch('/api/tugas/skeleton', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ skeleton: { ...skelTpl(), tata } }),
    }).then(r => r.json()).then(j => {
      if (j.ok) { D.skeleton = j.skeleton; toast(T('Tata letak default disimpan dari instance ini')); }
      else toast(j.error || T('gagal menyimpan tata'));
    });
    return;
  }
  toast(T('Butuh satu instance LENGKAP (semua titik) untuk jadikan tata default'));
}

function gambarSkeleton() {
  if (!poseProjek()) return;
  const edge = skelTpl().edge || [];
  const titik = skelTpl().titik || [];
  if (!edge.length) return;
  const grup = new Map();
  S.shapes.forEach(s => {
    if (s.shape_type === 'point' && s.group_id != null && terlihat(s)) {
      if (!grup.has(s.group_id)) grup.set(s.group_id, {});
      grup.get(s.group_id)[s.label] = s;
    }
  });
  g.save();
  g.lineWidth = 2;
  grup.forEach(byName => {
    edge.forEach(([i, j]) => {
      const a = byName[titik[i]], b = byName[titik[j]];
      if (!a || !b || vKp(a) < 1 || vKp(b) < 1) return;   // lewati titik absen
      // Warna sisi mengikuti warna[slot] template (kiri/kanan/tengah) lewat
      // warnaKp, bukan hash nama — itulah tampilan kiri-merah/kanan-toska.
      g.strokeStyle = warnaKp(titik[i], 0.85);
      g.beginPath();
      g.moveTo(keLayarX(a.points[0][0]), keLayarY(a.points[0][1]));
      g.lineTo(keLayarX(b.points[0][0]), keLayarY(b.points[0][1]));
      g.stroke();
    });
  });
  g.restore();
}

/* ------------------------------------------------ PARITAS ROBOFLOW (Part 2)
   Menu & aksi per-instance/per-keypoint yang menyamai rasa Roboflow, semuanya
   menumpang mesin keypoint yang sudah ada (visibilitasKeypoint, perbaruiBbox,
   duplikatTerpilih). Semua aktif HANYA di projek pose (poseProjek()). */

/* gid instance yang sedang jadi fokus: dari seleksi, bentuk utama, lalu hover.
   Dipakai tombol "Opsi" palet yang tak tahu titik mana yang diklik kanan. */
function gidTerpilih() {
  const kand = [];
  if (S.terpilih && S.terpilih.length) kand.push(...S.terpilih);
  if (S.sel >= 0) kand.push(S.sel);
  if (S.hover && S.hover.i != null) kand.push(S.hover.i);
  for (const i of kand) {
    const s = S.shapes[i];
    if (s && s.group_id != null) return s.group_id;
  }
  return null;
}

/* Kotak pembatas instance: rectangle-nya kalau ada, kalau tidak hull titik.
   Dipakai flip sebagai cermin — x'/y' dipantulkan di dalam kotak ini. */
function kotakInstance(gid) {
  const rect = S.shapes.find(s => s.group_id === gid && s.shape_type === 'rectangle');
  if (rect) return { x0: rect.points[0][0], y0: rect.points[0][1],
                     x1: rect.points[1][0], y1: rect.points[1][1] };
  const pts = titikGrup(gid).map(s => s.points[0]);
  if (!pts.length) return null;
  const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
  return { x0: Math.min(...xs), y0: Math.min(...ys),
           x1: Math.max(...xs), y1: Math.max(...ys) };
}

/* group_id instance pose yang kotaknya MEMUAT kursor — yang terkecil kalau
   bertumpuk, supaya instance dalam selalu menang atas yang membungkusnya.
   null kalau kursor tak di atas instance mana pun. Dipakai sorotan hover. */
function gidSorotHover() {
  if (!S.kursor) return null;
  const [gx, gy] = S.kursor;
  const gids = new Set();
  S.shapes.forEach(s => { if (s.group_id != null && terlihat(s)) gids.add(s.group_id); });
  let pilih = null, luasMin = Infinity;
  gids.forEach(gid => {
    const k = kotakInstance(gid);
    if (!k) return;
    const x0 = Math.min(k.x0, k.x1), x1 = Math.max(k.x0, k.x1);
    const y0 = Math.min(k.y0, k.y1), y1 = Math.max(k.y0, k.y1);
    if (gx >= x0 && gx <= x1 && gy >= y0 && gy <= y1) {
      const luas = (x1 - x0) * (y1 - y0);
      if (luas < luasMin) { luasMin = luas; pilih = gid; }
    }
  });
  return pilih;
}

/* "Lampu sorot" instance pose — padanan hover Roboflow (light switch): bagian
   DALAM bbox dibiarkan NORMAL, dan SEMUA di luarnya digelapkan, sehingga cahaya
   normal hanya di wilayah instance (court). BUKAN mencerahkan bagian dalam —
   justru meredupkan bagian luar. Satu path = seluruh kanvas + lubang bbox,
   diisi aturan even-odd, jadi peredup hanya mengenai LUAR bbox. Dipanggil
   sesudah citra tetapi SEBELUM rangka/titik, supaya keduanya tetap tajam dan
   TIDAK ikut digelapkan. */
function sorotInstanceDalamBbox(gid) {
  const k = kotakInstance(gid);
  if (!k) return;
  const x0 = Math.min(k.x0, k.x1), x1 = Math.max(k.x0, k.x1);
  const y0 = Math.min(k.y0, k.y1), y1 = Math.max(k.y0, k.y1);
  const x = keLayarX(x0), y = keLayarY(y0);
  const w = (x1 - x0) * S.zoom, h = (y1 - y0) * S.zoom;
  if (w < 1 || h < 1) return;
  g.save();
  g.beginPath();
  g.rect(0, 0, c.width, c.height);   // seluruh kanvas (koordinat layar)
  g.rect(x, y, w, h);                // lubang: bbox instance
  g.fillStyle = 'rgba(0,0,0,0.5)';   // peredup; dalam bbox tak terisi
  g.fill('evenodd');
  g.restore();
}

/*
 * Balik instance pose. Horizontal memakai flip_idx — involusi yang sudah
 * divalidasi di _sah_skeleton & dipakai augmentasi_pose_sekali (olah.py:1047):
 * di sana baris aug menaruh titik slot i ke slot flip_idx[i] dengan x dicermin.
 * Di kanvas label titik = identitas slot, jadi setara: cermin x semua titik di
 * dalam bbox, LALU tukar KOORDINAT+visibilitas tiap pasangan (i,j=flip[i]).
 * Titik yang memetakan ke dirinya sendiri (garis tengah) hanya dicermin.
 * Vertical hanya mencermin y tanpa tukar slot — flip_idx cuma cermin kiri-kanan.
 */
function flipInstance(gid, arah) {
  if (gid == null || !poseProjek()) return;
  const pts = titikGrup(gid);
  if (!pts.length) { toast(T('Instance ini tak punya keypoint')); return; }
  const k = kotakInstance(gid);
  if (!k) return;
  const titik = skelTpl().titik || [];
  const flip = skelTpl().flip_idx || [];
  simpanUndo();
  if (arah === 'v') {
    pts.forEach(s => { s.points[0][1] = kurungY(k.y0 + k.y1 - s.points[0][1]); });
  } else {
    // 1) cermin x tiap titik di dalam bbox
    pts.forEach(s => { s.points[0][0] = kurungX(k.x0 + k.x1 - s.points[0][0]); });
    // 2) tukar pasangan flip (koordinat + flags), sekali per pasangan
    const useFlip = flip.length === titik.length && titik.length > 0;
    if (useFlip) {
      const byName = {};
      pts.forEach(s => { byName[s.label] = s; });
      const sudah = new Set();
      for (let i = 0; i < titik.length; i++) {
        const j = flip[i];
        if (j === i || j < 0 || j >= titik.length) continue;   // self-map: diam
        const key = i < j ? i + ':' + j : j + ':' + i;
        if (sudah.has(key)) continue;
        sudah.add(key);
        const a = byName[titik[i]], b = byName[titik[j]];
        if (!a || !b) continue;
        const ta = a.points[0], tb = b.points[0]; a.points[0] = tb; b.points[0] = ta;
        const fa = a.flags, fb = b.flags; a.flags = fb; b.flags = fa;
      }
    }
  }
  perbaruiBbox(gid);
  tandaiKotor(); render();
  toast(arah === 'v' ? T('Instance dibalik vertikal') : T('Instance dibalik horizontal'));
}

/* Jadikan Box: buang semua titik instance, sisakan rectangle sebagai deteksi
   biasa (lepas group_id & titipan.kp_auto). Dipakai menu titik & menu instance.
   Kotak yang tadinya auto jadi box manual — ekspor memperlakukannya detection. */
function jadikanBox(gid) {
  if (gid == null) return;
  const rect = S.shapes.find(s => s.group_id === gid && s.shape_type === 'rectangle');
  if (!rect) {
    // Tanpa rectangle tak ada yang bisa disisakan — sama saja menghapus instance.
    hapusInstance(gid);
    return;
  }
  simpanUndo();
  for (let k = S.shapes.length - 1; k >= 0; k--)
    if (S.shapes[k].group_id === gid && S.shapes[k].shape_type === 'point')
      S.shapes.splice(k, 1);
  rect.group_id = null;
  if (rect.titipan) delete rect.titipan.kp_auto;
  S.sel = -1; S.selv = -1; S.terpilih = [];
  tandaiKotor(); render();
  toast(T('Instance jadi box biasa (titik dibuang)'));
}

/* Duplikat seluruh instance. Menumpang duplikatTerpilih, lalu salinannya diberi
   gid BARU supaya jadi instance terpisah — kalau gid-nya sama, tiap slot punya
   dua titik dan _instansi_pose ekspor kacau. */
function duplikatInstance(gid) {
  if (gid == null) return;
  const idx = [];
  S.shapes.forEach((s, i) => { if (s.group_id === gid) idx.push(i); });
  if (!idx.length) return;
  S.terpilih = idx.slice(); S.sel = idx[idx.length - 1]; S.selv = -1;
  const sebelum = S.shapes.length;
  duplikatTerpilih();                         // simpanUndo + geser +8 di dalamnya
  const gbaru = gidBaru();
  for (let i = sebelum; i < S.shapes.length; i++) S.shapes[i].group_id = gbaru;
  render();
}

/* Hapus seluruh shape satu instance (titik + rectangle). */
function hapusInstance(gid) {
  if (gid == null) return;
  simpanUndo();
  for (let k = S.shapes.length - 1; k >= 0; k--)
    if (S.shapes[k].group_id === gid) S.shapes.splice(k, 1);
  S.sel = -1; S.selv = -1; S.terpilih = [];
  tandaiKotor(); render();
  toast(T('Instance dihapus'));
}

/* z-order instance: urutan S.shapes ADALAH urutan gambar (belakangan = di atas,
   lihat loop gambar & hit-test yang menelusuri dari belakang). "Ke depan" =
   pindahkan semua shape instance ke akhir array, "ke belakang" = ke awal.
   Reassign S.shapes (gaya yang sama dengan undo/redo), lalu lepas pilihan karena
   indeksnya berubah — sama seperti hapusInstance. */
function instanceZ(gid, kedepan) {
  if (gid == null) return;
  const inst = S.shapes.filter(s => s.group_id === gid);
  if (!inst.length) return;
  const lain = S.shapes.filter(s => s.group_id !== gid);
  simpanUndo();
  S.shapes = kedepan ? [...lain, ...inst] : [...inst, ...lain];
  S.sel = -1; S.selv = -1; S.terpilih = [];
  tandaiKotor(); render();
  toast(kedepan ? T('Instance dibawa ke depan') : T('Instance dikirim ke belakang'));
}

/* Jadikan contoh negatif: buang shape instance; kalau gambar jadi tanpa objek
   sama sekali, itu disengaja = sampel negatif (aturan projek "label kosong =
   negatif disengaja"). Bedanya dari Hapus cuma pesannya. */
function jadikanNegatif(gid) {
  if (gid == null) return;
  simpanUndo();
  for (let k = S.shapes.length - 1; k >= 0; k--)
    if (S.shapes[k].group_id === gid) S.shapes.splice(k, 1);
  S.sel = -1; S.selv = -1; S.terpilih = [];
  tandaiKotor(); render();
  toast(S.shapes.length ? T('Instance dibuang')
        : T('Gambar kosong, jadi contoh negatif (disengaja)'));
}

/* Menu klik-kanan untuk SATU keypoint (point ber-group). Semua butir menumpang
   visibilitasKeypoint, yang sudah men-set flags.v pada titik terpilih dan
   merapikan bbox auto. Label disebut di butirnya, seperti Roboflow. */
function bukaMenuKeypoint(x, y, i) {
  const s = S.shapes[i];
  if (!s) return;
  const nama = s.label || 'titik';
  const gid = s.group_id;
  const v = vKp(s);
  pasangMenu(x, y, [
    ['judul', `Keypoint "${nama}"`],
    ['aksi', T('Tandai "%(a1)s" Visible', {a1: nama}), '2', v !== 2,
     () => visibilitasKeypoint(2), false],
    ['aksi', T('Tandai "%(a1)s" Occluded', {a1: nama}), '1', v !== 1,
     () => visibilitasKeypoint(1), false],
    ['aksi', T('Hapus "%(a1)s" (Deleted)', {a1: nama}), '0', v !== 0,
     () => visibilitasKeypoint(0), true],
    ['pisah'],
    ['aksi', T('Edit visibilitas keypoint…'), '', true, () => bukaDlgKpVis(gid), false],
    ['aksi', T('Jadikan Box (buang titik)'), '', true, () => jadikanBox(gid), false],
  ]);
}

/* Menu "Opsi" untuk SATU instance pose — padanan menu Options Roboflow. */
function bukaMenuInstance(x, y, gid) {
  if (gid == null) return;
  const titik = skelTpl().titik || [];
  const flip = skelTpl().flip_idx || [];
  const adaFlip = titik.length > 0 && flip.length === titik.length;
  pasangMenu(x, y, [
    ['judul', T('Instance pose #%(a1)s', {a1: gid})],
    ['aksi', T('Balik horizontal (Flip H)'), adaFlip ? 'flip_idx' : 'cermin', true,
     () => flipInstance(gid, 'h'), false],
    ['aksi', T('Balik vertikal (Flip V)'), '', true, () => flipInstance(gid, 'v'), false],
    ['aksi', T('Edit visibilitas keypoint…'), '', true, () => bukaDlgKpVis(gid), false],
    ['pisah'],
    ['aksi', T('Duplikat instance'), 'Ctrl+D', true, () => duplikatInstance(gid), false],
    ['aksi', T('Jadikan Box (buang titik)'), '', true, () => jadikanBox(gid), false],
    ['pisah'],
    ['aksi', T('Bawa ke depan'), '', true, () => instanceZ(gid, true), false],
    ['aksi', T('Kirim ke belakang'), '', true, () => instanceZ(gid, false), false],
    ['pisah'],
    ['aksi', T('Jadikan contoh negatif'), '', true, () => jadikanNegatif(gid), true],
    ['aksi', T('Hapus instance'), 'Del', true, () => hapusInstance(gid), true],
  ]);
}

/* ---------------------------------------- dialog Edit Keypoint Visibility
   Daftar K baris (swatch + slot + nama + pilihan Visible/Occluded/Deleted) untuk
   satu instance. Simpan = terapkan tiap baris ke flags.v (mutasi sama dengan
   visibilitasKeypoint, dibatch), lalu perbaruiBbox + tandaiKotor + render. */
let _gidKpVis = null;

function _isiDlgKpVis(gid) {
  _gidKpVis = gid;
  const titik = skelTpl().titik || [];
  const warnaTpl = skelTpl().warna || [];
  const byName = {};
  titikGrup(gid).forEach(s => { byName[s.label] = s; });
  const wrap = el('kpvis-daftar');
  wrap.innerHTML = '';
  titik.forEach((nama, i) => {
    const s = byName[nama];
    const v = s ? vKp(s) : 0;            // slot yang tak ada di instance = Deleted
    const row = document.createElement('div');
    row.className = 'kpvis-baris';
    row.innerHTML =
      '<i class="kpvis-sw"></i>'
      + '<span class="kpvis-no mono"></span>'
      + '<span class="kpvis-nama"></span>'
      + T('<select class="kpvis-sel" aria-label="visibilitas">')
      + '<option value="2">Visible</option>'
      + '<option value="1">Occluded</option>'
      + '<option value="0">Deleted</option></select>';
    row.querySelector('.kpvis-sw').style.background =
      (warnaTpl[i] && hexKeRgba(warnaTpl[i], 1)) || warna(nama, 1);
    row.querySelector('.kpvis-no').textContent = '#' + i;
    row.querySelector('.kpvis-nama').textContent = nama;
    const sel = row.querySelector('.kpvis-sel');
    sel.value = String(v);
    sel.disabled = !s;                   // slot absen tak bisa diubah di sini
    sel.dataset.nama = nama;
    sel.title = T('Visible = terlihat · Occluded = tertutup objek lain (X) · ')
              + T('Deleted = tak ada di gambar (slot disimpan, ekspor 0 0 0)');
    wrap.appendChild(row);
  });
  el('kpvis-galat').textContent = '';
}

function _simpanDlgKpVis() {
  if (_gidKpVis == null) { el('dlg-kp-vis').hidden = true; return; }
  const byName = {};
  titikGrup(_gidKpVis).forEach(s => { byName[s.label] = s; });
  simpanUndo();
  let n = 0;
  el('kpvis-daftar').querySelectorAll('.kpvis-sel').forEach(sel => {
    const s = byName[sel.dataset.nama];
    if (!s) return;
    const v = +sel.value;
    if (vKp(s) !== v) { s.flags = { ...(s.flags || {}), v }; n++; }
  });
  perbaruiBbox(_gidKpVis);               // bbox auto re-fit dari titik v>=1
  tandaiKotor();
  el('dlg-kp-vis').hidden = true;
  render();
  toast(n ? `${n}${T(' keypoint diperbarui')}` : T('Tak ada perubahan'));
}

function bukaDlgKpVis(gid) {
  if (gid == null) { toast(T('Pilih satu instance dulu')); return; }
  if (!titikGrup(gid).length) { toast(T('Instance ini tak punya keypoint')); return; }
  _isiDlgKpVis(gid);
  const dlg = el('dlg-kp-vis');
  if (dlg) dlg.hidden = false;
}

/* Wiring tombol palet Keypoint (dirender server-side kalau projek pose). */
(() => {
  const w = (id, fn) => { const b = el(id); if (b) b.onclick = fn; };
  w('btn-drop-tpl', dropTemplate);
  w('btn-lewati-kp', lewatiTitik);
  w('btn-rapikan-bbox', rapikanBbox);
  w('btn-tata-default', jadikanTataDefault);
  // Tombol "Opsi" palet: buka menu instance untuk instance yang sedang fokus.
  w('btn-opsi-instance', () => {
    const gid = gidTerpilih();
    if (gid == null) { toast(T('Pilih dulu satu instance (klik kotak atau titiknya)')); return; }
    const b = el('btn-opsi-instance');
    const r = b.getBoundingClientRect();
    bukaMenuInstance(r.right, r.top, gid);
  });
  // Dialog Edit Keypoint Visibility.
  w('kpvis-simpan', _simpanDlgKpVis);
  const batal = el('kpvis-batal');
  if (batal) batal.onclick = () => { el('dlg-kp-vis').hidden = true; };
  const dlg = el('dlg-kp-vis');
  if (dlg) dlg.addEventListener('click', ev => { if (ev.target === dlg) dlg.hidden = true; });
})();

/* Alat DEFAULT mengikuti FORMAT ANOTASI projek (D.jenis_anotasi), supaya klik
   "Labeli" langsung pada alat yang sesuai jenis projek, bukan selalu Titik+
   (segmentasi):
     - "kotak"    -> alat Kotak (gambar bbox langsung).
     - "kerangka" -> mode Keypoint (kalau template skeleton ada).
     - selain itu ("poligon"/otomatis) -> Titik+ (SAM, segmentasi) seperti dulu.
   Hanya mengubah alat awal; semua alat lain tetap bisa dipilih manual. */
(function alatAwalSesuaiFormat() {
  try {
    let m = 'p+';
    if (D.jenis_anotasi === 'kotak') m = 'kotak';
    else if (D.jenis_anotasi === 'kerangka' && poseProjek()) m = 'pose';
    setMode(m);
  } catch (e) { /* abai: biarkan default p+ */ }
})();
