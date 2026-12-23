'use strict';

function toast(m) {
  const t = document.getElementById('t');
  t.textContent = m;
  t.setAttribute('data-on', '');
  setTimeout(() => t.removeAttribute('data-on'), 2200);
}

// Dua bentuk galat bisa datang dari server: {ok:false,error} dari endpoint
// sendiri, dan {detail} dari HTTPException FastAPI (401 sesi habis, 403 bukan
// dari mesin server). Disatukan di sini supaya pemanggil tidak perlu peduli.
async function send(url, opts) {
  const r = await fetch(url, opts);
  let j = {};
  try { j = await r.json(); } catch (e) { /* bukan JSON */ }
  if (r.status === 401) {
    toast(j.detail || T('Sesi habis, masuk lagi'));
    setTimeout(() => location.href = '/login', 900);
    return { ok: false, error: j.detail || T('sesi habis') };
  }
  if (typeof j.ok === 'boolean') return j;
  if (j.detail) return { ok: false, error: j.detail };
  return { ok: r.ok, error: r.ok ? null : 'galat ' + r.status };
}

const post = (url) => send(url, { method: 'POST' });

/*
 * Salin teks ke papan klip, di halaman yang TIDAK dilayani lewat HTTPS.
 *
 * navigator.clipboard cuma ada di secure context — HTTPS atau localhost.
 * Aplikasi ini dibuka satu tim lewat alamat IP di jaringan kantor dengan HTTP
 * biasa, jadi di sanalah API itu justru tidak ada, dan satu-satunya tombol
 * salin yang benar-benar penting — tautan undangan, satu-satunya jalan
 * seseorang masuk ke projek — jadi tombol yang selalu gagal.
 *
 * Cadangannya execCommand('copy'), yang usang tetapi tidak menuntut secure
 * context dan masih bekerja di semua peramban yang dipakai di sini. Kalau
 * keduanya gagal, teksnya disorot supaya tinggal Ctrl+C: menyuruh orang
 * "salin sendiri" tanpa menunjuk yang mana bukan jalan keluar.
 */
async function salinTeks(teks, el) {
  const s = String(teks == null ? '' : teks);
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(s);
      return true;
    }
  } catch (e) { /* jatuh ke cara lama */ }

  const ta = document.createElement('textarea');
  ta.value = s;
  // Di luar layar, tetapi HARUS ikut tata letak: elemen display:none atau
  // yang tak pernah difokus tidak bisa diseleksi, dan execCommand menyalin
  // dari seleksi.
  ta.setAttribute('readonly', '');
  ta.style.cssText = 'position:fixed;top:0;left:-9999px;opacity:0';
  document.body.appendChild(ta);
  let ok = false;
  try {
    ta.select();
    ta.setSelectionRange(0, s.length);
    ok = document.execCommand('copy');
  } catch (e) { ok = false; }
  ta.remove();
  if (ok) return true;

  // Sorot yang aslinya, kalau ada, supaya jelas yang mana yang harus disalin.
  if (el) {
    try {
      const r = document.createRange();
      r.selectNodeContents(el);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(r);
    } catch (e) { /* biarkan */ }
  }
  return false;
}

// Teks dari server sering memuat nama berkas milik pemakai, dan nama berkas
// boleh berisi '<'. Dipakai setiap kali teks itu masuk lewat innerHTML.
function esc(s) {
  const d = document.createElement('div');
  d.textContent = String(s == null ? '' : s);
  return d.innerHTML;
}

/*
 * Tema tampilan — padanan menu Theme (label_widget.py:715-750).
 *
 * "sistem" sengaja TIDAK menstempel apa pun ke <html>: pada keadaan itu yang
 * menentukan adalah prefers-color-scheme, dan stempel apa pun justru
 * mengunci pilihan sistemnya.
 */
const KUNCI_TEMA = 'labelapp_tema';

function pasangTema(nilai) {
  if (nilai === 'dark' || nilai === 'light') document.documentElement.dataset.theme = nilai;
  else delete document.documentElement.dataset.theme;
  try { localStorage.setItem(KUNCI_TEMA, nilai); } catch (e) { /* mode privat */ }
}

// Nilai tema tersimpan, bawaan "sistem". Dipakai init <select> DAN menu akun,
// jadi keduanya membaca sumber yang sama.
function temaTersimpan() {
  try { return localStorage.getItem(KUNCI_TEMA) || 'system'; } catch (e) { return 'system'; }
}

document.addEventListener('DOMContentLoaded', () => {
  // Terapkan tema tersimpan sekali saat muat, apa pun halamannya. Skrip dini di
  // <head> (base.html DAN label.html) sudah memasang dark/light sebelum CSS
  // melukis; yang ini menambah kasus "sistem" (melepas stempel) lalu
  // menuliskannya kembali agar konsisten. Pemilihnya — tiga menuitemradio di
  // menu akun, sama di KEDUA kepala — ditangani IIFE "menu akun" di bawah.
  // Sudah tidak ada <select id="tema"> di mana pun.
  pasangTema(temaTersimpan());
});

/* Posisi gulir grid dipertahankan lintas muat-ulang.
 * "Tandai latar" (markbg) dan refresh biasa memuat ulang HALAMAN PENUH; tanpa
 * ini grid balik ke baris-kolom paling atas dan pengguna harus menggulir lagi
 * ke tempat terakhir. Disimpan di sessionStorage (per-tab, hilang saat tab
 * ditutup -> hemat, bukan storage permanen di disk pengguna), SATU angka per
 * URL (termasuk filter + nomor halaman). Akibatnya: pindah halaman pager (URL
 * beda) tetap ke atas -- memang benar, itu halaman baru; hanya muat-ulang URL
 * YANG SAMA (markbg / F5) yang dipulihkan ke offset terakhir. Grid projek
 * menggulir di #grid-gulung; grid tanpa projek menggulir di jendela. */
(() => {
  if (!document.getElementById('grid')) return;      // hanya halaman grid
  const sc = document.getElementById('grid-gulung')
             || document.scrollingElement || document.documentElement;
  const kunci = 'gridscroll:' + location.pathname + location.search;
  try { history.scrollRestoration = 'manual'; } catch (e) { /* lawas */ }
  const simpan = () => {
    try { sessionStorage.setItem(kunci, String(sc.scrollTop | 0)); } catch (e) {}
  };
  // pagehide menangkap muat-ulang & navigasi; beforeunload cadangan untuk
  // peramban yang tak selalu memicu pagehide pada reload.
  window.addEventListener('pagehide', simpan);
  window.addEventListener('beforeunload', simpan);
  let v = 0;
  try { v = parseInt(sessionStorage.getItem(kunci) || '0', 10) || 0; } catch (e) {}
  if (v > 0) {
    const pulih = () => { sc.scrollTop = v; };
    pulih();                                          // kartu dirender server,
    requestAnimationFrame(pulih);                     // tingginya dari CSS -> bisa
    window.addEventListener('load', pulih, { once: true });  // disetel segera
  }
})();

// ---------------------------------------------------------------- menu akun
/*
 * Satu tombol beridentitas di ujung kanan kepala membuka menu berisi Tema,
 * Kelola akun, dan Keluar — menggantikan deret empat potong yang dulu melebar
 * dan membungkus di layar sempit. Buka/tutupnya meniru titik-tiga kartu projek:
 * klik membuka, klik-di-luar / Escape menutup, panah berpindah antar item. Ada
 * di SETIAP halaman base.html (kecuali kanvas label), jadi dipasang tanpa syarat.
 */
(() => {
  const akun = document.getElementById('akun');
  if (!akun) return;
  const tombol = document.getElementById('akun-tombol');
  const menu = document.getElementById('akun-menu');
  // Hanya yang benar-benar bisa difokus papan ketik — bukan kepala identitas
  // maupun pemisah. role^="menuitem" menjaring menuitem DAN menuitemradio.
  const items = () => [...menu.querySelectorAll('[role^="menuitem"]')];

  function setBuka(mau) {
    menu.hidden = !mau;
    tombol.setAttribute('aria-expanded', String(mau));
    if (mau) {
      // Tandai tema aktif dari nilai tersimpan TIAP kali dibuka: pilihannya
      // bisa berubah di tab/halaman lain, jadi tanda lama tak bisa dipercaya.
      const kini = temaTersimpan();
      menu.querySelectorAll('.akun-tema').forEach(b => {
        b.setAttribute('aria-checked', String(b.dataset.tema === kini));
      });
    }
  }

  function tutup(fokusKembali) {
    setBuka(false);
    if (fokusKembali) tombol.focus();
  }

  // Klik tombol menoggel. stopPropagation supaya penutup "klik di luar" di
  // bawah tidak langsung menutupnya lagi pada kejadian klik yang sama.
  tombol.addEventListener('click', ev => {
    ev.stopPropagation();
    setBuka(menu.hidden);
  });

  // Klik item tema: ganti tema, pindahkan tanda centang, dan biarkan menu
  // TETAP TERBUKA supaya perubahannya terlihat dan bisa dibanding cepat.
  // Kelola akun / Keluar adalah <a href> biasa: kliknya menavigasi (sekaligus
  // meninggalkan halaman), jadi tak perlu ditahan di sini.
  menu.addEventListener('click', ev => {
    const t = ev.target.closest('.akun-tema');
    if (!t) {
      // "Panduan" beraksi DI halaman (membuka dialog lewat IIFE panduan, yang
      // onclick-nya sudah berjalan lebih dulu) tanpa menavigasi — jadi menunya
      // ditutup di sini supaya tak nangkring di belakang dialog. <a href> lain
      // (Kelola akun/Keluar/Tempat sampah) menutup sendiri dengan menavigasi.
      if (ev.target.closest('#btn-panduan')) setBuka(false);
      return;
    }
    pasangTema(t.dataset.tema);
    menu.querySelectorAll('.akun-tema').forEach(b => {
      b.setAttribute('aria-checked', String(b === t));
    });
    t.focus();
  });

  // Klik di luar menutup TANPA merebut fokus.
  document.addEventListener('click', ev => {
    if (!menu.hidden && !akun.contains(ev.target)) tutup(false);
  });

  // Dari tombol: panah membuka lalu masuk ke item pertama/terakhir. Enter/Space
  // sudah ditangani peramban sebagai klik (menoggel).
  tombol.addEventListener('keydown', ev => {
    if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp') return;
    ev.preventDefault();
    if (menu.hidden) setBuka(true);
    const list = items();
    if (list.length) (ev.key === 'ArrowDown' ? list[0] : list[list.length - 1]).focus();
  });

  // Di dalam menu: Escape menutup + fokus balik ke tombol; panah berputar antar
  // item; Home/End ke ujung; Tab keluar menutup menunya (fokus lanjut wajar).
  menu.addEventListener('keydown', ev => {
    const list = items();
    const i = list.indexOf(document.activeElement);
    if (ev.key === 'Escape') { ev.preventDefault(); tutup(true); }
    else if (ev.key === 'ArrowDown') { ev.preventDefault(); list[(i + 1) % list.length].focus(); }
    else if (ev.key === 'ArrowUp') { ev.preventDefault(); list[(i - 1 + list.length) % list.length].focus(); }
    else if (ev.key === 'Home') { ev.preventDefault(); list[0].focus(); }
    else if (ev.key === 'End') { ev.preventDefault(); list[list.length - 1].focus(); }
    else if (ev.key === 'Tab') { tutup(false); }
  });
})();

// ---------------------------------------------------------------- papan periksa

/*
 * Chip kelas di kartu grid tidak lagi butuh JS.
 *
 * Sebelumnya katupLabel() mengukur lebar tiap jalur lalu menyembunyikan chip
 * yang tidak muat. Hasilnya benar, tetapi jumlah nama yang tampil jadi
 * berbeda-beda antar kartu di baris yang sama, dan deretnya terbaca tidak
 * rapi. Aturannya sekarang TETAP: dua nama, satu per baris, sisanya dihitung
 * di pil "+N" oleh template. Tidak ada yang perlu diukur saat berjalan, jadi
 * tidak ada pula yang perlu dihitung ulang saat jendela diubah ukuran.
 */


async function openIn(p, btn) {
  const old = btn.textContent;
  btn.textContent = T('Membuka...');
  try {
    const j = await post('/open?path=' + encodeURIComponent(p));
    toast(j.ok ? ('AnyLabeling: ' + (j.msg || 'dibuka')) : T('Gagal: ') + j.error);
  } catch (e) {
    toast(T('Gagal menghubungi server'));
  }
  btn.textContent = old;
}

async function markbg(p, on) {
  const j = await post((on ? '/markbg' : '/unmarkbg') + '?path=' + encodeURIComponent(p));
  toast(j.ok ? j.msg : T('Gagal: ') + j.error);
  if (j.ok) setTimeout(() => location.reload(), 450);
}

// rescan() dibuang bersama tombol "Pindai ulang" di atas grid. Menekan sebuah
// tombol supaya halaman menampilkan keadaan yang sebenarnya adalah pekerjaan
// yang tidak perlu diminta ke orang, dan memuat ulang halaman sekarang benar-
// benar menggantikannya: rute grid memanggil Session.periksa_disk, yang juga
// menangkap berkas yang disunting DI LUAR aplikasi (AnyLabeling desktop,
// salin-tempel, rsync) — persis kasus yang dulu jadi alasan tombol itu ada.
//
// Rute POST /rescan sendiri TETAP: unggah.js memakainya sesudah unggahan
// selesai, dan di sana pemindaiannya memang dipicu satu tindakan, bukan oleh
// orang yang menebak-nebak kapan perlu menekannya.

// Unduh dataset ASLI: satu ZIP datar images/ + labels/, tanpa split dan tanpa
// salinan hasil augmentasi.
//
// Angkanya diminta LEBIH DULU, bukan langsung mengunduh. Pada dataset yang
// diunggah dalam keadaan sudah ber-aug-bal, foto asli bisa tinggal seperlima
// isi folder — dan selisih sebesar itu, kalau baru ketahuan setelah ZIP-nya
// dibuka, terbaca sebagai berkas yang hilang, bukan sebagai pilihan yang
// memang diambil tombol ini.
(() => {
  const b = document.getElementById('unduh-asli');
  if (!b) return;
  b.onclick = async () => {
    b.disabled = true;
    const pr = Progres.mulai(T('Menyiapkan ZIP dataset asli'));
    pr.taktentu(T('menghitung isi dataset…'));
    let j;
    try {
      j = await (await fetch('/api/ekspor/asli')).json();
    } catch (e) {
      pr.gagal(T('Gagal menghubungi server'));
      b.disabled = false;
      return;
    }
    if (!j.ok) { pr.gagal(j.error); toast(T('Gagal: ') + j.error); b.disabled = false; return; }
    if (!j.n) {
      pr.gagal(T('tidak ada foto asli untuk diunduh'));
      toast(T('Seluruh isi dataset ini hasil augmentasi atau penyeimbangan.'));
      b.disabled = false;
      return;
    }
    const buang = j.aug + j.bal;
    if (buang && !confirm(
        T('%(a1)s foto asli (%(a2)s objek) akan diunduh sebagai satu ZIP ', {a1: j.n, a2: j.n_obj})
        + T('berisi images/ dan labels/, tanpa split train/valid/test.\n\n')
        + T('TIDAK ikut: %(a1)s hasil augmentasi dan %(a2)s hasil ', {a1: j.aug, a2: j.bal})
        + T('penyeimbangan. Keduanya salinan yang dibuat mesin, dan bisa dibuat ')
        + T('ulang kapan saja lewat halaman Versi.'))) {
      pr.selesai('dibatalkan');
      b.disabled = false;
      return;
    }
    // Cookie yang dipasang server saat balasannya mulai mengalir. Unduhan
    // lewat navigasi tidak punya kejadian yang bisa ditunggu JS, dan ZIP
    // dataset besar butuh menit-menit untuk dibentuk.
    const tanda = String(Date.now());
    const mulai = Date.now();
    pr.taktentu(T('jangan tutup tab ini'));
    location.href = '/ekspor/asli?tanda=' + tanda;
    const pantau = setInterval(() => {
      const lewat = (Date.now() - mulai) / 1000;
      if (document.cookie.includes('unduh_siap=' + tanda)) {
        clearInterval(pantau);
        document.cookie = 'unduh_siap=; Max-Age=0; path=/';
        pr.selesai(T('ZIP siap, %(a1)s gambar', {a1: j.n}));
        b.disabled = false;
      } else if (lewat > 1800) {
        clearInterval(pantau);
        pr.gagal(T('Belum selesai setelah 30 menit; periksa log server'));
        b.disabled = false;
      } else {
        pr.taktentu(T('%(a1)s dtk, jangan tutup tab ini', {a1: lewat.toFixed(0)}));
      }
    }, 500);
  };
})();

// Panah kiri/kanan untuk pindah gambar di tampilan besar.
document.addEventListener('keydown', e => {
  if (e.target.tagName === 'INPUT') return;
  const nav = document.querySelectorAll('a.chip[href^="/view"]');
  if (e.key === 'ArrowLeft' && nav.length) location.href = nav[0].href;
  if (e.key === 'ArrowRight' && nav.length) location.href = nav[nav.length - 1].href;
});

// ---------------------------------------------------------------- pilih dataset

async function setsrc(p) {
  if (!p) { toast(T('Path masih kosong')); return; }
  const pr = Progres.mulai(T('Membuka dataset'));
  pr.taktentu(T('memindai isinya…'));
  try {
    const j = await post('/setsrc?path=' + encodeURIComponent(p));
    /* Pindah halaman SAMBIL menyebut projeknya.
     *
     * Satu login boleh membuka beberapa projek sekaligus, satu per tab, dan
     * yang memilih di antaranya adalah ?ds= pada URL. URL yang TIDAK
     * menyebutnya dilayani tampilan yang terakhir dipakai -- dan "terakhir"
     * itu milik seluruh login, bukan milik satu tab.
     *
     * Jadi `location.href = '/'` di sini menjatuhkan tab ini ke tampilan
     * siapa pun yang paling baru bergerak. Dengan satu tab itu tak pernah
     * terlihat, sebab yang paling baru memang tab ini. Dengan dua tab,
     * tab yang satu mendapati projeknya berganti jadi projek tab sebelah
     * begitu ia mengeklik apa pun yang tak membawa ds. Terukur: buka A di
     * tab 1, buka B di tab 2, lalu GET / di tab 1 menjawab B.
     *
     * Halaman grid sendiri sudah menitipkan ds ke SEMUA tautannya, jadi
     * sekali tab ini mendarat dengan ds, ia tetap di projeknya. */
    if (j.ok) {
      pr.selesai();
      location.href = j.nama ? '/?ds=' + encodeURIComponent(j.nama) : '/';
    }
    else { pr.gagal(j.error); toast(j.error); }
  } catch (e) {
    pr.gagal(T('Gagal menghubungi server'));
  }
}

// Item dataset membawa path di data-path. Dipasang lewat delegasi supaya path
// tidak perlu disisipkan ke dalam string JavaScript di atribut HTML — cara itu
// pernah membuat seluruh daftar tidak bisa diklik karena tanda kutipnya
// menutup atribut onclick lebih awal.
document.addEventListener('click', ev => {
  // Kartu dataset bersama. Kelasnya berganti dari .ds saat halaman
  // pilih dirombak jadi kartu; pemilihnya harus ikut, kalau tidak
  // seluruh daftar bersama diam-diam berhenti bisa diklik.
  const a = ev.target.closest && ev.target.closest('a[data-path]');
  if (!a) return;
  ev.preventDefault();
  setsrc(a.dataset.path);
});

// ---------------------------------------------------------------- unggah

// Tiap berkas dikirim satu-satu lewat PUT dengan bodi mentah. Tanpa multipart,
// jadi berkas besar tidak ditahan di memori server, progres terhitung per
// berkas, dan satu berkas gagal tidak menggagalkan seluruh batch.
// Harus sama dengan IMG_EXT + ANN_EXT + META_EXT + ARSIP_EXT di app/config.py.
// Kalau daftar ini tertinggal, berkas yang sebenarnya diterima server justru
// disaring di sini dan tidak pernah terkirim — persis yang dulu terjadi pada
// data.yaml, sehingga nama kelas dataset Roboflow hilang tanpa pesan apa pun.
const UP_EXT = ['.jpg', '.jpeg', '.png', '.bmp', '.webp', '.tif', '.tiff',
                '.json', '.txt', '.yaml', '.yml', '.zip'];
const ARSIP_EXT = ['.zip'];
const adalahArsip = n => ARSIP_EXT.some(e => n.toLowerCase().endsWith(e));

// Nama yang dikirim ke server memuat subfolder kalau ada. Struktur itu
// bermakna: pemindai mengenali dataset YOLO dari adanya images/ dan labels/,
// jadi meratakan semuanya membuat dataset yang diunggah tidak terbaca.
const namaKirim = f => f.webkitRelativePath || f.relPath || f.name;

/* Folder yang di-drop tidak muncul di dataTransfer.files — hanya entri
   foldernya. Isinya harus ditelusuri sendiri lewat webkitGetAsEntry. */
async function bacaEntri(entry, awalan = '') {
  if (entry.isFile) {
    return new Promise(res => entry.file(f => {
      f.relPath = awalan + entry.name;
      res([f]);
    }, () => res([])));
  }
  const reader = entry.createReader();
  const semua = [];
  // readEntries hanya mengembalikan sebagian per panggilan; harus diulang
  // sampai kosong, kalau tidak folder besar terpotong diam-diam.
  for (;;) {
    const batch = await new Promise(res => reader.readEntries(res, () => res([])));
    if (!batch.length) break;
    for (const e of batch) semua.push(...await bacaEntri(e, awalan + entry.name + '/'));
  }
  return semua;
}

async function dariDrop(dt) {
  const item = [...(dt.items || [])];
  const entri = item.map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  if (!entri.length) return [...dt.files];
  const out = [];
  for (const e of entri) out.push(...await bacaEntri(e));
  return out;
}


/*
 * Menu saringan kelas. Klik di DALAM menunya tidak menutupnya — memilih tiga
 * kelas mustahil kalau menunya hilang begitu centang pertama disentuh.
 */
(() => {
  // Dropdown keadaan dan tag: bentuknya sama dengan dropdown kelas, jadi
  // pembukaannya dipasang di sini juga daripada menyalin satu blok lagi.
  // Bedanya isi: keadaan berisi TAUTAN (pilihan tunggal, satu klik langsung
  // berlaku), dua lainnya berisi form bercentang yang butuh Terapkan — jadi
  // klik di dalam menu keadaan sengaja TIDAK dihentikan.
  /*
   * Satu pemasang untuk SEMUA dropdown saringan, lengkap dengan papan tiknya.
   *
   * Sebelum ini keadaan buka/tutup cuma atribut `data-buka`: tidak ada
   * aria-expanded, tidak ada Escape, tidak ada navigasi panah. Pengguna papan
   * tik bisa MEMBUKA menu kelas tetapi tidak bisa menutupnya, dan daftar yang
   * bisa berisi lima puluh baris hanya bisa disusuri dengan Tab satu per satu.
   * Menu akun di berkas ini sudah punya semuanya sejak dulu; menu saringan
   * tertinggal.
   */
  function pasangMenu(mm, tombol, hentikanKlikDalam) {
    if (!mm || !tombol) return;
    const barisnya = () => [...mm.querySelectorAll(
      '.menu-isi a, .menu-isi label, .menu-isi button, .menu-isi select, '
      + '.menu-isi input:not([type=hidden])')]
      .filter(el => el.offsetParent !== null);

    function setel(buka) {
      mm.toggleAttribute('data-buka', buka);
      tombol.setAttribute('aria-expanded', buka ? 'true' : 'false');
    }
    tombol.setAttribute('aria-haspopup', 'true');
    tombol.setAttribute('aria-expanded', 'false');
    if (!tombol.getAttribute('type')) tombol.setAttribute('type', 'button');

    tombol.onclick = ev => {
      ev.stopPropagation();
      setel(!mm.hasAttribute('data-buka'));
    };
    tombol.addEventListener('keydown', ev => {
      if (ev.key === 'ArrowDown' || ev.key === 'Enter' || ev.key === ' ') {
        if (!mm.hasAttribute('data-buka')) {
          ev.preventDefault(); setel(true);
          const b = barisnya(); if (b.length) b[0].focus();
        }
      }
    });
    mm.addEventListener('keydown', ev => {
      if (ev.key === 'Escape') {
        // Fokus dikembalikan ke tombolnya: tanpa itu fokus tertinggal di
        // dalam menu yang baru saja disembunyikan dan Tab berikutnya
        // melompat ke tempat yang tak terduga.
        ev.stopPropagation(); setel(false); tombol.focus(); return;
      }
      if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp'
          && ev.key !== 'Home' && ev.key !== 'End') return;
      const b = barisnya();
      if (!b.length) return;
      ev.preventDefault();
      const i = b.indexOf(document.activeElement);
      const ke = ev.key === 'Home' ? 0
        : ev.key === 'End' ? b.length - 1
          : ev.key === 'ArrowDown' ? Math.min(i + 1, b.length - 1)
            : Math.max(i - 1, 0);
      b[ke < 0 ? 0 : ke].focus();
    });
    if (hentikanKlikDalam) mm.addEventListener('click', ev => ev.stopPropagation());
    document.addEventListener('click', () => setel(false));
  }

  // Dropdown keadaan dan tag: bentuknya sama dengan dropdown kelas. Bedanya
  // isi: keadaan berisi TAUTAN (pilihan tunggal, satu klik langsung berlaku),
  // dua lainnya berisi form bercentang yang butuh Terapkan -- jadi klik di
  // dalam menu keadaan sengaja TIDAK dihentikan.
  for (const [wadah, tombol, tautan] of [['menu-keadaan', 'keadaan-tombol', true],
                                         ['menu-tag', 'tag-tombol', false],
                                         ['menu-split', 'split-tombol', false]]) {
    pasangMenu(document.getElementById(wadah),
               document.getElementById(tombol), !tautan);
  }

  const m = document.getElementById('menu-kelas');
  if (!m) return;
  pasangMenu(m, document.getElementById('kelas-tombol'), true);

  // Penanda `data-on` pada segmen yang aktif. Dipasang lewat JS, bukan
  // selektor :has(), supaya tampilannya tidak bergantung pada dukungan
  // peramban terhadap :has() — yang belum lama ada.
  const seg = [...m.querySelectorAll('.seg-opt')];
  const tandai = () => {
    let aktif = 'atau';
    seg.forEach(o => {
      const c = o.querySelector('input');
      o.toggleAttribute('data-on', c.checked);
      if (c.checked) aktif = c.value;
    });
    // Keterangannya ikut berubah seketika. Tanpa ini ia baru menyusul setelah
    // Terapkan ditekan, dan sampai saat itu isinya berlawanan dengan segmen
    // yang tampak aktif.
    m.querySelectorAll('[data-ket]').forEach(n => {
      n.hidden = n.dataset.ket !== aktif;
    });
    // Latar dan Belum dilabeli tidak berlaku pada mode "semuanya": gambar
    // berobjek menurut definisinya bukan latar, jadi menggabungkannya selalu
    // memberi nol. Disembunyikan DAN dilepas centangnya — centang yang
    // tersembunyi tetapi masih terkirim adalah saringan yang tak terlihat.
    const tanpa = m.querySelector('.kelas-tanpa');
    if (tanpa) {
      tanpa.hidden = aktif === 'dan';
      if (aktif === 'dan') {
        tanpa.querySelectorAll('input[type=checkbox]').forEach(c => { c.checked = false; });
      }
    }
  };
  seg.forEach(o => o.querySelector('input').addEventListener('change', tandai));
  tandai();
  document.addEventListener('click', ev => {
    if (!m.contains(ev.target)) m.removeAttribute('data-buka');
  });
})();


/*
 * Pemilih projek tujuan: dipakai setiap kali isi satu projek disalin ke
 * projek lain.
 *
 * Dulu dua tempat memakai prompt() peramban, dan prompt() tak bisa dua hal
 * yang justru paling dibutuhkan di sini: menampilkan projek mana saja yang
 * ADA (namanya harus diketik ulang, salah satu huruf saja berarti gagal) dan
 * menanyakan apakah labelnya ikut. Keduanya juga lahir dengan gaya peramban,
 * bukan gaya aplikasi ini, dan tak kenal tema terang/gelap.
 *
 *   const p = await pilihProjek({judul, keterangan, daftar, aksi, labelKet});
 *   if (!p) return;                  // dibatalkan
 *   p.tujuan                         // nama projek terpilih
 *   p.label                          // true = anotasinya ikut disalin
 *
 * `daftar` = [{nama, jumlah, anotasi, jenis}] dari /api/projek/daftar.
 */
const pilihProjek = (() => {
  let akar = null;
  let tutupDgn = null;               // resolve() dialog yang sedang terbuka

  function bangun() {
    if (akar) return akar;
    akar = document.createElement('div');
    akar.className = 'dlg';
    akar.id = 'sp-dlg';
    akar.hidden = true;
    akar.innerHTML = `
      <div class="dlg-tirai" data-sp-tutup></div>
      <div class="dlg-kotak" role="dialog" aria-modal="true"
           aria-labelledby="sp-judul">
        <div class="op-dlg-atas">
          <h3 id="sp-judul"></h3>
          <p class="halus" id="sp-ket"></p>
          <input class="op-cari" id="sp-cari" type="search" autocomplete="off"
                 placeholder="${T('Cari projek&hellip;')}" aria-label="${T('Cari projek')}">
        </div>
        <div class="op-gulung" id="sp-daftar" role="radiogroup"
             aria-labelledby="sp-judul"></div>
        <div class="op-dlg-bawah">
          <label class="sp-centang">
            <input type="checkbox" id="sp-label">
            <span>
              <b>${T('Salin beserta label')}</b>
              <i id="sp-label-ket"></i>
            </span>
          </label>
          <span class="spacer"></span>
          <button class="wz-tbl wz-tbl-sek" type="button" data-sp-tutup>${T('Batal')}</button>
          <button class="wz-tbl wz-tbl-pri" type="button" id="sp-ok" disabled></button>
        </div>
      </div>`;
    document.body.appendChild(akar);

    for (const x of akar.querySelectorAll('[data-sp-tutup]')) {
      x.addEventListener('click', () => selesai(null));
    }
    akar.querySelector('#sp-cari').addEventListener('input', saring);
    akar.querySelector('#sp-ok').addEventListener('click', () => {
      const t = terpilih();
      if (t) selesai({ tujuan: t, label: akar.querySelector('#sp-label').checked });
    });
    // Panah naik/turun menyusuri daftar, Enter memilih, Esc membatalkan.
    // Tanpa ini pemilih yang isinya 40 projek cuma bisa dipakai dengan tetikus.
    akar.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') { ev.preventDefault(); selesai(null); return; }
      if (ev.key === 'Enter') {
        const t = terpilih();
        if (t) {
          ev.preventDefault();
          selesai({ tujuan: t, label: akar.querySelector('#sp-label').checked });
        }
        return;
      }
      if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp') return;
      ev.preventDefault();
      const baris = [...akar.querySelectorAll('.sp-baris:not([hidden])')];
      if (!baris.length) return;
      const i = baris.findIndex(b => b.getAttribute('aria-checked') === 'true');
      const ke = ev.key === 'ArrowDown'
        ? Math.min(baris.length - 1, i + 1)
        : Math.max(0, (i < 0 ? 0 : i - 1));
      pilih(baris[ke]);
      baris[ke].scrollIntoView({ block: 'nearest' });
    });
    return akar;
  }

  const terpilih = () => {
    const b = akar.querySelector('.sp-baris[aria-checked="true"]:not([hidden])');
    return b ? b.dataset.nama : '';
  };

  function pilih(b) {
    for (const x of akar.querySelectorAll('.sp-baris')) {
      x.setAttribute('aria-checked', x === b ? 'true' : 'false');
      x.tabIndex = x === b ? 0 : -1;
    }
    akar.querySelector('#sp-ok').disabled = !b;
  }

  function saring() {
    const q = (akar.querySelector('#sp-cari').value || '').trim().toLowerCase();
    let tampak = 0;
    for (const b of akar.querySelectorAll('.sp-baris')) {
      const cocok = !q || b.dataset.nama.toLowerCase().includes(q);
      b.hidden = !cocok;
      if (cocok) tampak++;
    }
    akar.querySelector('#sp-hampa').hidden = tampak > 0;
    // Pilihan yang tersaring hilang tak boleh tetap terhitung terpilih:
    // tombolnya akan mengirim nama yang tak kelihatan di layar.
    const t = akar.querySelector('.sp-baris[aria-checked="true"]');
    if (!t || t.hidden) {
      pilih(akar.querySelector('.sp-baris:not([hidden])'));
    }
  }

  function selesai(hasil) {
    if (!akar) return;
    akar.hidden = true;
    const f = tutupDgn;
    tutupDgn = null;
    if (f) f(hasil);
  }

  return function pilihProjek(opsi) {
    const o = opsi || {};
    const d = bangun();
    const daftar = (o.daftar || []).filter(x => x && x.nama);

    d.querySelector('#sp-judul').textContent = o.judul || T('Salin ke projek lain');
    d.querySelector('#sp-ket').textContent = o.keterangan || '';
    d.querySelector('#sp-ok').textContent = o.aksi || T('Salin');
    d.querySelector('#sp-label').checked = o.labelAwal !== false;
    d.querySelector('#sp-label-ket').textContent = o.labelKet
      || T('Kalau tidak dicentang, gambarnya saja yang disalin.');
    d.querySelector('#sp-cari').value = '';

    const isi = d.querySelector('#sp-daftar');
    isi.innerHTML = daftar.map((x) => {
      const ket = [];
      if (x.jumlah != null) ket.push(esc(String(x.jumlah)) + T(' gambar'));
      if (x.anotasi != null) ket.push(esc(String(x.anotasi)) + T(' beranotasi'));
      if (x.jenis) ket.push(esc(String(x.jenis)));
      return `<button type="button" class="sp-baris" role="radio"
                      aria-checked="false" tabindex="-1"
                      data-nama="${esc(x.nama)}">
                <span class="sp-nama">${esc(x.nama)}</span>
                <span class="sp-ket">${ket.join(' · ')}</span>
              </button>`;
    }).join('') + T('<p class="op-hampa" id="sp-hampa" hidden>Tak ada projek ')
      + T('yang cocok dengan pencarianmu</p>');
    for (const b of isi.querySelectorAll('.sp-baris')) {
      b.addEventListener('click', () => pilih(b));
      // Klik ganda = pilih lalu jalankan: kebiasaan daftar berkas di mana pun.
      b.addEventListener('dblclick', () => {
        pilih(b);
        selesai({ tujuan: b.dataset.nama, label: d.querySelector('#sp-label').checked });
      });
    }
    pilih(isi.querySelector('.sp-baris'));
    d.hidden = false;
    // Fokus ke kotak cari: pada daftar panjang, mengetik dua huruf jauh lebih
    // cepat daripada menggulir, dan panah tetap bekerja dari sana.
    setTimeout(() => d.querySelector('#sp-cari').focus(), 0);
    return new Promise((res) => { tutupDgn = res; });
  };
})();

/*
 * Progres bersama.
 * ================
 * Satu bentuk untuk seluruh aplikasi, dan satu jaminan: tidak ada pekerjaan
 * panjang yang berjalan tanpa terlihat. Panel bisa saja tertutup atau
 * halaman sudah tergulir jauh, jadi selain bilah di tempatnya sendiri ada
 * penanda tetap di pojok layar selama masih ada yang berjalan.
 *
 *   const p = Progres.mulai('Menyalin berkas', {di: elemen});
 *   p.set(0.42, '4.200 dari 10.000');   // atau p.taktentu('Memindai…')
 *   p.selesai('Selesai, 33 dtk');
 *   p.gagal('Gagal menghubungi server');
 */
/**
 * Tirai "sedang membuka projek".
 *
 * MASALAHNYA. Membuka projek besar perlu beberapa detik, dan yang paling
 * lama justru TIDAK terlihat: sesudah /setsrc menjawab, peramban berpindah
 * ke /?ds=... dan selama perpindahan itu layar LAMA masih terpampang utuh,
 * tanpa tanda apa pun. Orang menyimpulkan kliknya tak termakan, lalu
 * mengklik lagi atau menekan menu lain, dan pekerjaan menumpuk.
 *
 * Panel Progres yang sudah ada tidak menolong di sini: ia kecil, menempel
 * di satu sudut halaman, dan tidak menghalangi klik lain.
 *
 * Tirai ini sengaja TIDAK pernah ditutup saat berhasil: yang menutupnya
 * adalah halaman baru yang menggantikan halaman ini. Ia hanya ditutup saat
 * GAGAL, supaya orang tidak terjebak menatap layar yang tak akan berubah.
 * Escape juga menutupnya, sebagai jalan keluar kalau sesuatu tersangkut.
 */
const TiraiBuka = (() => {
  let el = null, judul = null, lama = null, pewaktu = null, tunda = null;

  function bangun() {
    if (el) return;
    el = document.createElement('div');
    el.className = 'bk-tirai';
    el.setAttribute('role', 'status');
    el.setAttribute('aria-live', 'polite');
    el.hidden = true;
    el.innerHTML = '<div class="bk-kotak">'
      + '<div class="bk-cincin" aria-hidden="true"></div>'
      + '<p class="bk-judul"></p>'
      + T('<p class="bk-sub">Menyiapkan daftar gambarnya. Mohon tunggu, ')
      + T('jangan menutup halaman ini.</p>')
      + T('<p class="bk-lama" hidden>Projek dengan puluhan ribu gambar bisa ')
      + T('perlu sampai satu menit. Tekan Escape kalau ingin menutup pesan ')
      + T('ini.</p></div>');
    document.body.appendChild(el);
    judul = el.querySelector('.bk-judul');
    lama = el.querySelector('.bk-lama');
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape' && !el.hidden) sembunyi();
    });
  }

  function tampil(nama) {
    bangun();
    judul.textContent = T('Membuka ') + (nama || 'projek');
    lama.hidden = true;
    el.hidden = false;
    clearTimeout(pewaktu);
    // Keterangan tambahan baru muncul sesudah menunggu cukup lama, supaya
    // pembukaan yang cepat tidak ikut terasa berat.
    pewaktu = setTimeout(() => { if (lama) lama.hidden = false; }, 12000);
  }

  function sembunyi() {
    clearTimeout(pewaktu);
    clearTimeout(tunda);
    if (el) el.hidden = true;
  }

  // Ditunda sebentar, bukan langsung. Pindah tab yang cepat (Anotasi 1,6
  // sampai 3,6 detik) akan membuat tirai BERKEDIP kalau ia muncul seketika,
  // dan kedipan itu lebih mengganggu daripada menunggu diam. Perpindahan
  // halaman membongkar halaman ini, jadi yang cepat tak pernah sampai ke
  // pewaktunya; yang lambat barulah ia tampil.
  function tampilNanti(nama, jeda) {
    clearTimeout(tunda);
    tunda = setTimeout(() => tampil(nama), jeda || 400);
  }

  return {tampil, tampilNanti, sembunyi};
})();

// Kartu projek tamu memakai tautan biasa (href="/?ds=..."), jadi ia tak
// lewat penangan [data-buka] di papan. Perpindahannya sama lamanya, jadi
// tirainya dipasang di sini.
function namaTujuanTirai(a) {
  // Kartu projek: sebut nama projeknya.
  const kartu = a.closest('.pcard');
  if (kartu) {
    const nm = kartu.querySelector('.pnama');
    return nm ? 'projek ' + nm.textContent.trim() : 'projek';
  }
  // Bilah sisi: sebut nama tabnya. Ikon dan angka hitungan dibuang dulu,
  // kalau tidak judulnya jadi "Membuka Dataset 12345".
  if (a.classList.contains('sisi-item')) {
    const k = a.cloneNode(true);
    k.querySelectorAll('.sisi-ikon, .sisi-angka').forEach(x => x.remove());
    const t = k.textContent.replace(/\s+/g, ' ').trim();
    return t ? 'tab ' + t : 'halaman';
  }
  // Tautan lain: pakai tulisannya sendiri, dipendekkan.
  const t = (a.textContent || '').replace(/\s+/g, ' ').trim();
  return t && t.length <= 28 ? t : 'halaman';
}

/*
 * SETIAP perpindahan halaman ke alamat kita sendiri memasang tirai.
 *
 * Mulanya hanya tautan "/?ds=..." yang ikut, dan akibatnya langsung terasa:
 * menekan tab Training (href "/latih?ds=...") tidak memunculkan apa pun,
 * sehingga orang mengira kliknya tak termakan -- persis masalah yang tirai
 * ini dibuat untuk menyelesaikan. Daftar putih per-tautan seperti itu akan
 * selalu ketinggalan satu halaman; yang dipakai sekarang kebalikannya,
 * semuanya ikut kecuali yang memang TIDAK memindahkan halaman ini.
 *
 * Pengecualiannya penting, dan tiap satunya menutup satu cara tirai bisa
 * menggantung selamanya:
 *
 *   [download]   mengunduh berkas TANPA meninggalkan halaman ini, jadi tak
 *                akan pernah ada halaman baru yang menutup tirainya.
 *   target       membuka tab lain; halaman ini tetap di tempatnya.
 *   Ctrl/Cmd/Shift/klik-tengah  sama, membuka di tab atau jendela lain.
 *   href bukan "/"  jangkar "#", "javascript:", dan alamat luar.
 *   "//"         alamat luar yang menumpang protokol yang sama.
 *   defaultPrevented  sudah ditangani skrip lain; ia yang menentukan.
 *
 * Tundanya (400 ms) membuat perpindahan cepat tidak berkedip, jadi tirai
 * hanya terlihat pada yang memang lama.
 */
document.addEventListener('click', (ev) => {
  if (!ev.target.closest || ev.defaultPrevented) return;
  if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.button === 1) return;
  const a = ev.target.closest('a[href]');
  if (!a || a.hasAttribute('download')) return;
  if (a.target && a.target !== '_self') return;
  const h = a.getAttribute('href') || '';
  if (!h.startsWith('/') || h.startsWith('//')) return;
  TiraiBuka.tampilNanti(namaTujuanTirai(a));
});

const Progres = (() => {
  const jalan = new Set();        // yang masih berjalan
  const arsip = [];               // yang sudah selesai/gagal, belum dibuang
  let wadah = null, pil = null, panel = null, daftar = null;
  let liveSopan = null, liveTegas = null;
  let terbuka = false, detik = null, kenalan = null, rafMinta = false;
  let noUrut = 0;

  const pad = v => String(v).padStart(2, '0');
  const jam = d => d >= 60 ? `${Math.floor(d / 60)}:${pad(Math.round(d % 60))}`
                           : T('%(a1)s dtk', {a1: Math.round(d)});
  const esc = t => String(t == null ? '' : t).replace(/[&<>"']/g,
    c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

  function ucap(teks, tegas) {
    const el = tegas ? liveTegas : liveSopan;
    if (!el) return;
    // Pesan yang sama dua kali berturut-turut diabaikan pembaca layar kalau
    // isinya tidak sempat kosong lebih dulu.
    el.textContent = '';
    setTimeout(() => { el.textContent = teks; }, 60);
  }

  function bangun() {
    if (wadah) return;
    wadah = document.createElement('div');
    wadah.id = 'kerja-global';
    // Pil DULU di DOM, panel sesudahnya; column-reverse yang membalik
    // urutan visualnya. Disengaja: mata melihat panel di atas pil, tapi Tab
    // mencapai pil dulu lalu isi panelnya.
    wadah.innerHTML =
      '<button class="kg-pil" type="button" aria-expanded="false"'
      + ' aria-controls="kg-panel">'
      + '<span class="kg-cincin" aria-hidden="true"></span>'
      + '<span class="kg-judul"></span><span class="kg-teks"></span></button>'
      + '<div class="kg-panel" id="kg-panel" role="group"'
      + T(' aria-label="Pekerjaan berjalan" hidden>')
      + '<div class="kg-kepala"><h4>' + T('Pekerjaan berjalan') + '</h4>'
      + '<button class="kg-tutup" type="button"'
      + T(' aria-label="Tutup daftar pekerjaan">×</button></div>')
      + '<ul class="kg-daftar"></ul></div>';
    document.body.appendChild(wadah);
    pil = wadah.querySelector('.kg-pil');
    panel = wadah.querySelector('.kg-panel');
    daftar = wadah.querySelector('.kg-daftar');

    liveSopan = document.createElement('div');
    liveSopan.className = 'kg-live';
    liveSopan.setAttribute('aria-live', 'polite');
    liveSopan.setAttribute('aria-atomic', 'true');
    liveTegas = document.createElement('div');
    liveTegas.className = 'kg-live';
    liveTegas.setAttribute('role', 'alert');
    document.body.append(liveSopan, liveTegas);

    pil.addEventListener('click', () => setBuka(!terbuka));
    wadah.querySelector('.kg-tutup').addEventListener('click', () => {
      setBuka(false);
      pil.focus();
    });
    daftar.addEventListener('click', ev => {
      const b = ev.target.closest('.kg-buang');
      if (!b) return;
      const id = b.closest('.kg-item').dataset.id;
      const i = arsip.findIndex(x => String(x.id) === id);
      if (i >= 0) arsip.splice(i, 1);
      minta();
    });
    document.addEventListener('keydown', ev => {
      if (ev.key === 'Escape' && terbuka && wadah.contains(document.activeElement)) {
        setBuka(false);
        pil.focus();
      }
    });
    // Klik di luar menutup panel TANPA memindahkan fokus: kalau fokus sedang
    // di kanvas, merebutnya di tengah menggambar jauh lebih mengganggu
    // daripada panel yang terbuka.
    document.addEventListener('click', ev => {
      if (terbuka && !wadah.contains(ev.target)) setBuka(false);
    });
  }

  function setBuka(v) {
    terbuka = v;
    panel.hidden = !v;
    pil.setAttribute('aria-expanded', String(v));
    if (v) {
      // Membuka panel = mengakui kegagalan. Sejak saat itu barisnya punya
      // batas waktu; sebelum dilihat, ia menetap selamanya.
      const t = Date.now();
      arsip.forEach(a => { if (a.keadaan === 'gagal' && !a.dilihat) a.dilihat = t; });
    }
    minta();
  }

  function minta() {
    if (rafMinta) return;
    rafMinta = true;
    requestAnimationFrame(() => { rafMinta = false; gambar(); });
  }

  function baris() {
    // Yang masih berjalan di atas, dari yang PALING TUA. Versi lama
    // menampilkan yang terakhir dimulai, sehingga ekspor 13 menit hilang dari
    // layar begitu orang menekan "Pindai ulang" yang cuma 6 detik.
    const aktif = [...jalan].sort((a, b) => a.mulai - b.mulai);
    return aktif.concat(arsip.slice().sort((a, b) => b.tutupPada - a.tutupPada));
  }

  function gambar() {
    if (!wadah) return;
    const semua = baris();
    if (!semua.length) {
      wadah.removeAttribute('data-on');
      wadah.removeAttribute('data-keadaan');
      if (terbuka) setBuka(false);
      return;
    }
    wadah.setAttribute('data-on', '');

    const aktif = semua.filter(x => jalan.has(x));
    const gagal = arsip.filter(a => a.keadaan === 'gagal');
    const cincin = pil.querySelector('.kg-cincin');
    const teks = pil.querySelector('.kg-teks');
    const judul = pil.querySelector('.kg-judul');

    let keadaan = 'jalan', nilai = null, label, sebut;
    if (aktif.length) {
      const berpersen = aktif.filter(x => x.persen != null);
      nilai = berpersen.length === aktif.length
        ? berpersen.reduce((s, x) => s + x.persen, 0) / aktif.length : null;
      const utama = aktif[0];
      judul.textContent = utama.judul;
      label = aktif.length > 1 ? T('%(a1)s kerja', {a1: aktif.length})
            : nilai != null ? `${Math.round(nilai * 100)}%`
            : jam((Date.now() - utama.mulai) / 1000);
      sebut = aktif.length > 1
        ? T('%(a1)s pekerjaan berjalan. Buka daftar pekerjaan.', {a1: aktif.length})
        : T('%(a1)s%(a2)s. Buka daftar pekerjaan.', {
            a1: utama.judul,
            a2: nilai != null
              ? T(', %(a1)s persen', {a1: Math.round(nilai * 100)}) : ''});
    } else if (gagal.length) {
      keadaan = 'gagal';
      nilai = 1;
      judul.textContent = gagal[0].judul;
      label = gagal.length > 1 ? T('%(a1)s gagal', {a1: gagal.length}) : T('Gagal');
      sebut = T('%(a1)s pekerjaan gagal. Buka daftar untuk melihatnya.', {a1: gagal.length});
    } else {
      keadaan = 'selesai';
      nilai = 1;
      judul.textContent = semua[0].judul;
      label = T('Selesai');
      sebut = T('Pekerjaan selesai.');
    }
    wadah.setAttribute('data-keadaan', keadaan);
    cincin.toggleAttribute('data-tak-tentu', nilai == null);
    cincin.style.setProperty('--v', nilai == null ? 0 : (nilai * 100).toFixed(0));
    teks.textContent = label;
    pil.title = sebut;
    pil.setAttribute('aria-label', sebut);

    if (terbuka) gambarDaftar(semua);
  }

  function gambarDaftar(semua) {
    const ada = new Map(
      [...daftar.children].map(li => [li.dataset.id, li]));
    semua.forEach((s, i) => {
      let li = ada.get(String(s.id));
      if (!li) {
        li = document.createElement('li');
        li.className = 'kg-item';
        li.dataset.id = s.id;
        li.innerHTML =
          `<div class="kg-baris"><span class="kg-nama" id="kg-n${s.id}"></span>`
          + '<b class="kg-angka"></b></div>'
          + `<div class="prog" data-on role="progressbar" aria-labelledby="kg-n${s.id}"`
          + ' aria-valuemin="0" aria-valuemax="100"><i></i></div>'
          + '<div class="kg-rinci"></div>';
      }
      ada.delete(String(s.id));
      const hidup = jalan.has(s);
      li.dataset.keadaan = hidup ? 'jalan' : s.keadaan;
      li.querySelector('.kg-nama').textContent = s.judul;
      const dtk = ((hidup ? Date.now() : s.tutupPada) - s.mulai) / 1000;
      li.querySelector('.kg-angka').textContent = !hidup
        ? (s.keadaan === 'gagal' ? T('Gagal') : jam(dtk))
        : (s.persen != null ? `${Math.round(s.persen * 100)}%` : jam(dtk));
      const bar = li.querySelector('.prog');
      const isi = bar.querySelector('i');
      bar.toggleAttribute('data-tak-tentu', hidup && s.persen == null);
      isi.style.width = hidup
        ? (s.persen == null ? '' : (s.persen * 100).toFixed(1) + '%') : '100%';
      // Tanpa aria-valuenow berarti "tak tentu" menurut ARIA. valuenow="0"
      // justru dibacakan "0 persen" dan terdengar macet.
      if (hidup && s.persen == null) bar.removeAttribute('aria-valuenow');
      else bar.setAttribute('aria-valuenow',
                            String(Math.round((s.persen == null ? 1 : s.persen) * 100)));
      bar.setAttribute('aria-valuetext', hidup && s.persen == null
        ? T('sedang berjalan, %(a1)s', {a1: jam(dtk)}) : `${li.querySelector('.kg-angka').textContent}`
          + (s.rinci ? ', ' + s.rinci : ''));
      li.querySelector('.kg-rinci').textContent = s.rinci || '';
      if (!hidup && !li.querySelector('.kg-buang')) {
        const b = document.createElement('button');
        b.className = 'kg-buang';
        b.type = 'button';
        b.setAttribute('aria-label', 'Buang: ' + s.judul);
        b.innerHTML = '×';
        li.querySelector('.kg-baris').appendChild(b);
      }
      if (daftar.children[i] !== li) daftar.insertBefore(li, daftar.children[i] || null);
    });
    ada.forEach(li => li.remove());
  }

  function detakMulai() {
    if (detik) return;
    detik = setInterval(() => {
      // Detak hidup untuk pekerjaan tanpa persentase: tanpa ini orang menutup
      // tab karena mengira macet.
      const now = Date.now();
      jalan.forEach(s => {
        if (s.persen == null && now - (s.ucapPada || s.mulai) > 60000) {
          s.ucapPada = now;
          ucap(T('%(a1)s masih berjalan, %(a2)s.', {a1: s.judul, a2: jam((now - s.mulai) / 1000)}));
        }
      });
      bersihkanArsip();
      minta();
    }, 1000);
  }

  function detakBerhenti() {
    // Jangan biarkan hidup di tab yang menganggur.
    if (detik && !jalan.size && !arsip.length) { clearInterval(detik); detik = null; }
  }

  function bersihkanArsip() {
    const now = Date.now();
    let ubah = false;
    for (let i = arsip.length - 1; i >= 0; i--) {
      const a = arsip[i];
      const batas = a.keadaan === 'gagal'
        ? (a.dilihat ? a.dilihat + 12000 : Infinity)   // menetap sampai dilihat
        : a.tutupPada + 5000;
      if (now > batas) { arsip.splice(i, 1); ubah = true; }
    }
    if (ubah) minta();
    detakBerhenti();
  }

  class Sesi {
    constructor(judul, opsi) {
      this.id = ++noUrut;
      this.judul = judul;
      this.persen = null;
      this.rinci = '';
      this.mulai = Date.now();
      this.tonggak = 0;
      this.el = null;
      bangun();
      const di = opsi && opsi.di;
      if (di) {
        this.el = document.createElement('div');
        this.el.className = 'pr-kotak';
        this.el.innerHTML = '<div class="prog" data-on><i></i></div>'
          + '<div class="pr-teks"><span></span><b></b></div>';
        di.innerHTML = '';
        di.appendChild(this.el);
      }
      jalan.add(this);
      detakMulai();
      ucap(`${judul} dimulai.`);
      // Perkenalan: pil melebar menyebut namanya, lalu mengecil sendiri.
      // Dilewati kalau panelnya memang sedang terbuka.
      if (!terbuka) {
        wadah.setAttribute('data-kenalan', '');
        clearTimeout(kenalan);
        kenalan = setTimeout(() => wadah.removeAttribute('data-kenalan'), 3500);
      }
      minta();
    }
    _tulis() {
      if (this.el) {
        const bar = this.el.querySelector('.prog');
        bar.toggleAttribute('data-tak-tentu', this.persen == null);
        bar.querySelector('i').style.width =
          this.persen == null ? '' : (this.persen * 100).toFixed(1) + '%';
        this.el.querySelector('.pr-teks span').textContent = this.rinci;
        this.el.querySelector('.pr-teks b').textContent =
          this.persen == null ? '' : Math.round(this.persen * 100) + '%';
      }
      minta();
    }
    set(persen, rinci) {
      this.persen = Math.max(0, Math.min(1, persen));
      if (rinci != null) this.rinci = rinci;
      // Tonggak 25/50/75 saja. Mengumumkan tiap persen akan mengubur seluruh
      // percakapan lain pada ekspor yang berjalan belasan menit.
      const t = Math.floor(this.persen * 4) * 25;
      if (t > this.tonggak && t < 100) {
        this.tonggak = t;
        ucap(`${this.judul}, ${t} persen.`);
      }
      this._tulis();
      return this;
    }
    taktentu(rinci) {
      this.persen = null;
      if (rinci != null) this.rinci = rinci;
      this._tulis();
      return this;
    }
    _tutup(keadaan, pesan) {
      if (!jalan.delete(this)) return this;
      this.keadaan = keadaan;
      this.tutupPada = Date.now();
      this.rinci = pesan || (keadaan === 'gagal' ? T('Gagal') : T('Selesai'));
      const dtk = (this.tutupPada - this.mulai) / 1000;
      if (this.el) {
        this.el.dataset.keadaan = keadaan;
        this.el.querySelector('.prog').removeAttribute('data-tak-tentu');
        this.el.querySelector('.prog i').style.width = '100%';
        this.el.querySelector('.pr-teks span').textContent = this.rinci;
        this.el.querySelector('.pr-teks b').textContent =
          keadaan === 'gagal' ? T('gagal') : jam(dtk);
      }
      arsip.push(this);
      if (keadaan === 'gagal') {
        ucap(T('%(a1)s gagal: %(a2)s', {a1: this.judul, a2: this.rinci}), true);
      } else {
        ucap(T('%(a1)s selesai, %(a2)s.', {a1: this.judul, a2: jam(dtk)}));
      }
      minta();
      return this;
    }
    selesai(pesan) { return this._tutup('selesai', pesan || T('Selesai')); }
    gagal(pesan) { return this._tutup('gagal', pesan || T('Gagal')); }
    buang() {
      jalan.delete(this);
      const i = arsip.indexOf(this);
      if (i >= 0) arsip.splice(i, 1);
      if (this.el) this.el.remove();
      minta();
      detakBerhenti();
      return this;
    }
  }

  return {
    mulai: (judul, opsi) => new Sesi(judul, opsi || {}),
    adaYangJalan: () => jalan.size > 0,
    _buka: v => { bangun(); setBuka(v); },      // dipakai uji e2e
  };
})();

// ---------------------------------------------------------------- menu Ekspor

// Ringkasan diminta saat menu dibuka, bukan saat halaman dimuat: menghitung
// objek berarti menyusun ulang seluruh baris label, dan itu tidak perlu
// dilakukan untuk orang yang tidak berniat mengekspor.
(() => {
  const m = document.getElementById('menu-ekspor');
  if (!m) return;
  const tombol = document.getElementById('ekspor-tombol');
  const info = document.getElementById('ekspor-info');
  const kotak = ['s-train', 's-valid', 's-test'].map(i => document.getElementById(i));
  const rasio = () => kotak.map(k => k.value || '0').join(',');

  // Menunggui unduhan yang tidak punya kejadian sendiri.
  //
  // <a href> tidak memberi tahu apa pun setelah diklik. ZIP dibentuk di server
  // lebih dulu (paragon 1,27 GB butuh 33 detik; 11 ribu gambar sekitar 13
  // menit), dan selama itu layar diam sehingga tombolnya tampak rusak. Server
  // menaruh cookie saat balasannya dikirim, dan cookie itu yang ditunggu.
  const unduhInfo = document.getElementById('unduh-pakai');
  let unduhAsli = '';
  function tungguiUnduhan(a) {
    const tanda = String(Date.now());
    const u = new URL(a.href, location.origin);
    u.searchParams.set('tanda', tanda);
    a.href = u.pathname + '?' + u.searchParams.toString();
    if (!unduhInfo) return;
    if (!unduhAsli) unduhAsli = unduhInfo.innerHTML;
    // Server membentuk seluruh ZIP lebih dulu, jadi persentasenya tidak bisa
    // diketahui — yang bisa cuma menandai bahwa ia masih bekerja.
    const pr = Progres.mulai(T('Menyiapkan ZIP'), {di: unduhInfo});
    pr.taktentu(T('jangan tutup tab ini'));
    const mulai = Date.now();
    const pantau = setInterval(() => {
      const siap = document.cookie.includes('unduh_siap=' + tanda);
      const lewat = (Date.now() - mulai) / 1000;
      if (siap) {
        clearInterval(pantau);
        document.cookie = 'unduh_siap=; Max-Age=0; path=/';
        pr.selesai(T('ZIP siap, unduhan dimulai'));
        setTimeout(() => { unduhInfo.innerHTML = unduhAsli; }, 8000);
      } else if (lewat > 1800) {
        clearInterval(pantau);
        pr.gagal(T('Belum selesai setelah 30 menit; periksa log server'));
      } else {
        pr.taktentu(T('%(a1)s dtk, jangan tutup tab ini', {a1: lewat.toFixed(0)}));
      }
    }, 500);
  }

  // Tautan unduh membawa rasio yang sedang diketik, supaya angka di layar dan
  // isi ZIP selalu cocok.
  function perbaruiTautan() {
    m.querySelectorAll('a[href^="/ekspor"]').forEach(a => {
      const u = new URL(a.href, location.origin);
      u.searchParams.set('split', rasio());
      a.href = u.pathname + '?' + u.searchParams.toString();
    });
  }

  async function muatRingkasan() {
    info.textContent = T('menghitung…');
    try {
      const r = await fetch('/api/ekspor/ringkasan?format=yolo-seg&split='
                            + encodeURIComponent(rasio()));
      const j = await r.json();
      if (!j.ok) { info.textContent = T('Gagal: ') + (j.error || j.detail); return; }
      const s = j.split, pc = j.persen;
      const n = v => v.toFixed(1).replace('.', ',');
      // Baris pertama: persentase yang benar-benar tercapai, karena angka yang
      // diminta di kotak atas tidak selalu sama persis.
      // Kalau datasetnya sudah punya split sendiri, pembagian itu yang dipakai
      // dan rasio yang diketik tidak berlaku. Itu harus dikatakan, bukan
      // dibiarkan jadi teka-teki kenapa angkanya tidak berubah.
      // Yang diekspor cuma isi dataset, dan itu harus terbaca SEBELUM tombol
      // unduh ditekan. ZIP berisi 28 dari 476 gambar tanpa satu kata pun
      // terlihat seperti ekspor yang gagal separuh.
      const catatanDataset = (!j.warisan && j.n_semua !== j.n_dataset)
        ? `<br><b>${T('%(a1)s dari %(a2)s gambar', {a1: j.n_dataset, a2: j.n_semua})}</b> ${T('ada di dataset;')} `
          + T('sisanya masih dikerjakan dan tidak ikut diunduh.')
        : '';
      // Rasio yang tidak bisa dibaca tetap dipakai sebagai 80/10/10 supaya
      // panel ini tidak gagal, TETAPI ia dikatakan. Diam di sini persis yang
      // membuat seluruh rasio bertitik dua diam-diam jadi 80/10/10 tanpa satu
      // pun layar menyebutkannya.
      const keluhanRasio = j.rasio_pesan
        ? `<span class="split-warn">${j.rasio_pesan}</span><br>` : '';
      // Panel ini sudah menampilkan rasio nyata, tapi tidak pernah
      // mengatakan apakah angka itu memenuhi yang diminta atau jauh dari
      // situ. Pada split bawaan dataset, rasio yang diketik memang tidak
      // dipakai, jadi tidak ada yang perlu dipertanggungjawabkan.
      const bandingRasio = (!j.split_bawaan && j.rasio_banding
        && j.rasio_banding.pesan)
        ? `<span class="split-warn">${j.rasio_banding.pesan}</span><br>` : '';
      info.innerHTML = keluhanRasio + bandingRasio +
        (j.split_bawaan
          ? T('<b>memakai split asli dataset</b><br>')
          : `<b>nyata: ${n(pc.train)}% : ${n(pc.valid)}% : ${n(pc.test)}%</b><br>`)
        + `train ${s.train} · valid ${s.valid} · test ${s.test}`
        + T(', dari %(a1)s gambar, %(a2)s objek, %(a3)s kelas', {a1: j.gambar, a2: j.objek, a3: j.kelas})
        // Valid kosong pada pembelahan cepat: model akan dilatih tanpa satu pun
        // gambar validasi. Mudah terlewat sebagai angka "valid 0" di atas, jadi
        // dikatakan terang-terangan. Test kosong tidak diperingatkan — itu
        // lumrah di dataset kecil; yang mematikan evaluasi cuma valid.
        + (j.valid_kosong
           ? T('<br><span class="split-warn">split validasi kosong. Dataset ')
             + T('terlalu kecil untuk pembagian otomatis, model akan dilatih ')
             + T('tanpa validasi. Tambah gambar, atau jalankan splitting ')
             + T('anti-bocor di bawah.</span>') : '')
        + (j.split_bawaan
          ? T('<br>Dataset ini sudah terbagi train/valid/test, jadi pembagiannya ')
            + T('dipertahankan dan angka rasio di atas tidak dipakai.')
          : '')
        + catatanDataset
        + (j.latar ? `<br>${j.latar}${T(' ditandai latar (contoh negatif)')}` : '')
        // Disebut terpisah, dan dengan peringatan. Gambar yang belum disentuh
        // siapa pun terekspor persis seperti latar yang disengaja, dan sesudah
        // ZIP-nya jadi keduanya tidak bisa dibedakan lagi.
        + (j.belum_dilabeli
           ? `<br><span class="split-warn">${T('%(a1)s belum dilabeli', {a1: j.belum_dilabeli})} `
             + T('sama sekali, ikut terekspor sebagai label kosong</span>') : '')
        + (j.bentuk_dilewati ? T(' · %(a1)s bentuk dilewati', {a1: j.bentuk_dilewati}) : '')
        // Tanpa rencana, splitting-nya cuma mengelompokkan lewat nama berkas
        // dan isi gambarnya tidak pernah dibuka. Itu HARUS terbaca sebelum
        // orang menekan unduh: kalau tidak, satu-satunya penanda bahwa hasil
        // ekspornya bocor adalah tombol yang kebetulan tidak ditekan.
        // Dilipat, tapi baris ringkasnya tetap berwarna peringatan: yang
        // penting terbaca sekilas, penjelasannya sekali klik.
        + (j.rencana ? '' : lipat('peringatan', T('Isi gambar belum diperiksa'),
           T('Proses splitting ini masih mengandalkan nama berkas saja, sehingga ')
           + T('foto yang sebenarnya sama bisa masuk ke data train dan validasi. ')
           + T('Akibatnya, hasil validasi bisa terlihat lebih tinggi dari kondisi ')
           + T('sebenarnya. Karena itu, sebaiknya jalankan <b>splitting ')
           + T('anti-bocor</b> di bawah terlebih dahulu agar pembagian datanya ')
           + T('lebih aman dan hasil evaluasinya lebih akurat.')))
        + (!j.split_bawaan ? '' : lipat('peringatan',
           T('Memakai pembagian default dataset'),
           T('Dipakai apa adanya, termasuk kebocorannya kalau ada. Ekspor ')
           + T('Roboflow sering membelah per gambar. Menjalankan splitting ')
           + T('anti-bocor akan menyatukannya ulang lalu membelah dari nol.')));
      kotak.forEach(k => { if (k) k.disabled = !!j.split_bawaan; });
      // Rencana bertahan di sesi, jadi setelah halaman dimuat ulang keadaannya
      // harus ikut tampil kembali — kalau tidak, tombolnya tampak belum
      // pernah ditekan padahal splitting-nya masih berlaku.
      // Sambungan antara hasil splitting dan tombol unduh harus terlihat.
      // Tanpa ini, orang menjalankan splitting lalu tidak yakin apakah ZIP
      // yang diunduh benar-benar memakainya.
      const up = document.getElementById('unduh-pakai');
      if (up && !up.textContent.includes('ZIP')) {
        up.innerHTML = j.rencana
          ? T('memakai <b>hasil splitting</b> di bawah')
          : T('memakai pembagian cepat berbasis nama berkas');
      }
      if (j.rencana) {
        // Bilahnya hanya disembunyikan kalau splitting-nya tidak dijalankan
        // di sesi layar ini — mis. sesudah halaman dimuat ulang, ketika
        // rencananya datang dari server. Sesudah menekan tombolnya,
        // "Selesai 100%" justru penanda bahwa kerjanya kelar; menyembunyikan
        // bilah tepat saat penuh membuatnya berkedip lalu lenyap.
        if (!sudahJalan) sProg.hidden = true;
        tampilkanRencana(j.rencana);
      }
    } catch (e) {
      info.textContent = T('Gagal menghubungi server');
    }
    perbaruiTautan();
  }

  // Rencana yang sudah jadi mengunci pembagiannya, jadi mengubah angka rasio
  // sesudah itu tidak mengubah apa pun sampai splitting dijalankan ulang.
  // Tanpa diberitahu, kotaknya terlihat seperti tidak berfungsi.
  let rasioSaatJalan = null;
  function periksaRasioBerubah() {
    if (!sLupa || sLupa.hidden) return;
    const beda = rasioSaatJalan && rasio() !== rasioSaatJalan;
    sUlang.hidden = !beda;
  }

  kotak.forEach(k => {
    if (!k) return;
    k.onchange = () => { muatRingkasan(); periksaRasioBerubah(); };
    k.oninput = periksaRasioBerubah;
  });

  // ---- splitting anti-bocor -------------------------------------------
  //
  // Dijalankan sebagai langkah tersendiri karena membaca isi tiap gambar
  // makan waktu (56 ms/gambar terukur), dan karena angkanya harus bisa
  // dibaca SEBELUM ZIP-nya dibuat, bukan sesudah.

  const sJalan = document.getElementById('split-jalan');
  const sBatal = document.getElementById('split-batal');
  const sLupa  = document.getElementById('split-lupa');
  const sProg  = document.getElementById('prog-split');
  const sIsi   = document.getElementById('fill-split');
  const sFase  = document.getElementById('split-fase');
  const sPersen = document.getElementById('split-persen');
  const sHasil = document.getElementById('split-hasil');
  const sUlang = document.getElementById('split-ulang');
  const angka = v => (v || 0).toLocaleString(LOCALE);

  // Satu bentuk lipatan untuk semua: ringkasnya terbaca, isinya sekali klik.
  const lipat = (kelas, judul, isi) =>
    `<details class="catatan-lipat ${kelas}"><summary>${judul}</summary>`
    + `<span class="lipat-isi">${isi}</span></details>`;

  function tampilkanRencana(r) {
    if (!r) { sHasil.innerHTML = ''; sLupa.hidden = true; return; }
    sLupa.hidden = false;
    const n = v => v.toFixed(1).replace('.', ',');
    const pindah = (r.dipindah.valid || 0) + (r.dipindah.test || 0);
    const objek = s => Object.values(r.kelas[s] || {}).reduce((a, b) => a + b, 0);
    let h = '<span class="split-angka">'
      + `<b>${T('%(a1)s sesi pemotretan', {a1: angka(r.n_sesi)})}</b> `
      + T('(kunci per-%(a1)s, terbesar %(a2)s%)',
          {a1: r.granularitas, a2: n(r.grup_terbesar_pct)}) + '<br>';
    for (const s of ['train', 'valid', 'test']) {
      h += T('%(a1)s <b>%(a2)s</b> (%(a3)s%)', {
        a1: s, a2: angka(r.jumlah[s]), a3: n(r.persen[s])})
         + T(' · %(a1)s objek', {a1: angka(objek(s))}) + '<br>';
    }
    if (pindah) {
      h += T('%(a1)s gambar dipindah ke train karena punya kembaran ', {a1: angka(pindah)})
         + T('di sana<br>');
    }
    if (r.tanpa_stempel) {
      h += T('%(a1)s berkas tanpa stempel waktu; untuk yang ', {a1: angka(r.tanpa_stempel)})
         + T('ini hanya isi gambarnya yang menjaga<br>');
    }
    // Ambangnya diukur dari dataset ini sendiri, bukan angka tetap. Disebut
    // supaya angkanya bisa ditelusuri kalau hasilnya terasa aneh.
    const kal = r.kalibrasi;
    if (kal && kal.contoh) {
      h += `${T('ambang kemiripan')} <b>${r.ambang}</b> ${T('dari 256 bit, diukur dari')} `
         + T('%(a1)s foto dataset ini', {a1: kal.contoh})
         + (kal.beda_p1 != null
            ? T(' (olah ulang %(a1)s · ', {a1: Math.round(kal.kembaran_p99)})
              + `${T('beda sesi ')}${Math.round(kal.beda_p1)})`
            : '')
         + '<br>';
    }
    // Kebocoran nol tidak sama dengan angka yang bisa dipercaya, dan bedanya
    // bisa dihitung — jadi dihitung, bukan diserahkan ke firasat.
    const m = r.kemandirian || {};
    if (m.patokan) {
      for (const s of ['valid', 'test']) {
        const b = m[s];
        if (!b || !b.n || b.kemandirian == null) continue;
        const nilai = b.kemandirian;
        const kata = nilai >= 0.95 ? T('semandiri yang data ini bisa')
                   : nilai >= 0.8 ? T('cukup mandiri')
                   : T('masih mirip train');
        h += `${s} ` + T('%(a1)s mandiri (%(a2)s) · %(a3)s sesi',
                        {a1: `<b>${nilai.toFixed(2)}x</b>`, a2: kata,
                         a3: angka(b.n_sesi)}) + '<br>';
      }
    }
    h += '</span>';
    // Catatannya dilipat, bukan dibuang. Deretan kotak kuning membuat panel
    // ini terbaca seperti daftar kesalahan padahal hasilnya benar — sementara
    // isinya tetap satu-satunya tempat yang menjelaskan kalau angkanya aneh.
    const w = r.peringatan || [];
    if (w.length) {
      h += `<details class="catatan-lipat"><summary>${
              T('%(a1)s catatan tentang hasil ini', {a1: w.length})}</summary>`
         + w.map(x => `<span class="split-warn">${x}</span>`).join('')
         + '</details>';
    }
    sHasil.innerHTML = h;
  }

  let sudahJalan = false;
  let pantauSplit = null;
  function hentikanPantau() {
    if (pantauSplit) { clearInterval(pantauSplit); pantauSplit = null; }
  }

  sJalan.onclick = async ev => {
    ev.preventDefault();
    sudahJalan = true;
    sJalan.disabled = true;
    sBatal.hidden = false;
    sLupa.hidden = true;
    sHasil.innerHTML = '';
    sProg.hidden = false;
    sIsi.style.width = '0%';
    sPersen.textContent = '0%';
    sFase.textContent = T('Menyiapkan…');
    // Kemajuannya ditanyakan berkala: /api/split/jalankan menggantung sampai
    // selesai, jadi tidak bisa melaporkan apa pun di tengah jalan.
    pantauSplit = setInterval(async () => {
      let k;
      try { k = await (await fetch('/api/split/kemajuan')).json(); } catch (e) { return; }
      if (!k || k.persen == null) return;
      sIsi.style.width = k.persen.toFixed(1) + '%';
      sPersen.textContent = Math.round(k.persen) + '%';
      sFase.textContent = k.fase === 'dhash' && k.total
        ? T('%(a1)s: %(a2)s dari %(a3)s',
             {a1: k.fase_nama, a2: angka(k.n), a3: angka(k.total)})
        : (k.fase_nama || '…');
    }, 400);
    try {
      const j = await post('/api/split/jalankan?split=' + encodeURIComponent(rasio()));
      if (!j.ok) {
        sHasil.innerHTML = j.batal
          ? T('<span class="split-warn">Dihentikan. Splitting cepat berbasis ')
            + T('nama berkas tetap dipakai.</span>')
          : `<span class="split-warn">${T('Gagal: %(a1)s',
                                          {a1: esc(j.error || '')})}</span>`;
        return;
      }
      sIsi.style.width = '100%';
      sPersen.textContent = '100%';
      sFase.textContent = T('Selesai');
      rasioSaatJalan = rasio();
      sUlang.hidden = true;
      tampilkanRencana(j);
      // Ringkasan di atas masih menyebut pembagian yang lama.
      muatRingkasan();
    } catch (e) {
      sHasil.innerHTML = T('<span class="split-warn">Gagal menghubungi server</span>');
    } finally {
      hentikanPantau();
      sJalan.disabled = false;
      sBatal.hidden = true;
    }
  };

  sBatal.onclick = async ev => {
    ev.preventDefault();
    sBatal.disabled = true;
    sFase.textContent = T('Menghentikan…');
    try { await post('/api/split/batal'); } catch (e) {}
    sBatal.disabled = false;
  };

  sLupa.onclick = async ev => {
    ev.preventDefault();
    try { await post('/api/split/lupakan'); } catch (e) { return; }
    sHasil.innerHTML = '';
    sudahJalan = false;
    rasioSaatJalan = null;
    sProg.hidden = true;
    sLupa.hidden = true;
    sUlang.hidden = true;
    muatRingkasan();
  };

  m.querySelectorAll('a.unduh').forEach(a => {
    a.addEventListener('click', () => tungguiUnduhan(a));
  });

  let sudah = false;
  tombol.onclick = ev => {
    ev.stopPropagation();
    m.toggleAttribute('data-buka');
    if (!m.hasAttribute('data-buka') || sudah) return;
    sudah = true;
    muatRingkasan();
  };
  document.addEventListener('click', ev => {
    if (!m.contains(ev.target)) m.removeAttribute('data-buka');
  });
})();

// ---------------------------------------------------------------- menu Tambah

// ------------------------------------------------------- halaman Projek
/*
 * Kartu projek beserta menu ⋮-nya.
 *
 * Semua operasinya menyentuh berkas sungguhan, sebagian ribuan sekaligus,
 * jadi tiap yang tidak bisa dibatalkan meminta ketikan nama projeknya lebih
 * dulu. Konfirmasi "yakin?" biasa terlalu mudah dilewati dengan Enter, dan
 * yang hilang di sini adalah berjam-jam pekerjaan pelabelan.
 */
(() => {
  const grid = document.getElementById('projek-grid');
  if (!grid) return;
  const gridVideo = document.getElementById('projek-grid-video');
  const gridTamuImg = document.getElementById('grid-tamu-image');
  const gridTamuVid = document.getElementById('grid-tamu-video');
  // Folder server hanya-baca. Dulu tab atas tersendiri; sekarang sebuah seksi
  // yang hanya muncul DI DALAM Sharing → Image.
  const gridBersama = document.getElementById('grid-bersama');
  // Dua tingkat: sumber (My/Sharing) dan jenis media (Image/Video).
  let topTab = 'mine';                    // 'mine' | 'sharing'
  let subTab = 'image';                   // 'image' | 'video'
  const note = document.getElementById('projek-note');
  const cari = document.getElementById('projek-cari');
  const urut = document.getElementById('projek-urut');
  const lipatSampah = document.getElementById('sampah-lipat');
  const judulSampah = document.getElementById('sampah-judul');
  const isiSampah = document.getElementById('sampah-isi');
  const esc = t => String(t).replace(/[&<>"']/g,
    c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const n = v => (v || 0).toLocaleString(LOCALE);

  let semua = [];          // projek sendiri (My Project)
  let tamu = [];           // projek yang dibagikan ke aku (Sharing Project)

  const isVideo = p => p.jenis === 'video';
  const setTeks = (id, v) => {
    const el = document.getElementById(id); if (el) el.textContent = v;
  };

  // Angka di badge tab. Sub-tab menghitung SUMBER yang sedang aktif (My atau
  // Sharing), jadi "Image Project 3" berarti 3 di dalam tab atas yang terbuka.
  function hitungTab() {
    setTeks('n-mine', semua.length);
    setTeks('n-sharing', tamu.length);
    const src = topTab === 'sharing' ? tamu : semua;
    setTeks('n-sub-image', src.filter(p => !isVideo(p)).length);
    setTeks('n-sub-video', src.filter(isVideo).length);
  }

  // Grid mana yang terlihat, dihitung dari (topTab, subTab) di SATU tempat,
  // supaya muat(), render(), dan perpindahan tab tak pernah berbeda soal apa
  // yang tampil (dulu bug: muat() memunculkan kembali grid yang disembunyikan).
  function tampilkanGrid() {
    const mine = topTab === 'mine', sharing = topTab === 'sharing';
    grid.hidden = !(mine && subTab === 'image');
    if (gridVideo) gridVideo.hidden = !(mine && subTab === 'video');
    if (gridTamuImg) gridTamuImg.hidden = !(sharing && subTab === 'image');
    if (gridTamuVid) gridTamuVid.hidden = !(sharing && subTab === 'video');
    // Folder bersama (hanya-baca) hidup DI DALAM Sharing → Image, setelah kartu
    // projek yang mengundang. Tak punya jenis video, jadi cuma di sub-tab Image.
    if (gridBersama) gridBersama.hidden = !(sharing && subTab === 'image');
    const q = (cari.value || '').trim();
    document.getElementById('projek-hitung').hidden = !q;
  }

  async function muat() {
    let j;
    const pr = Progres.mulai(T('Memuat daftar projek'), {di: note});
    pr.taktentu(T('menghitung isi tiap folder…'));
    try { j = await (await fetch('/api/projek/daftar')).json(); }
    catch (e) { pr.gagal(T('Gagal menghubungi server')); return; }
    // Jalur !ok DULU diam saja: progresnya dibuang, fungsinya return, dan
    // panelnya tetap tersembunyi selamanya. Yang hilang bukan cuma daftar
    // projek — tempat sampah ada di dalam panel yang sama, jadi folder yang
    // baru dibuang tampak lenyap tanpa satu pun keterangan.
    if (!j || !j.ok) {
      pr.gagal((j && j.error) || T('Gagal memuat daftar projek'));
      return;
    }
    pr.buang();
    semua = j.projek || [];
    tamu = j.tamu || [];
    gambarSampah(j.sampah || []);
    render();            // isi semua grid + hitungan
    tampilkanGrid();     // lalu tentukan mana yang terlihat (hormati tab aktif)
  }

  /* Projek orang lain yang mengundang akun ini.

     Kartunya sengaja lebih sedikit tombolnya: ganti nama, gandakan, gabung,
     dan buang adalah hak pemilik projek, dan menampilkannya lalu ditolak
     server lebih buruk daripada tidak menampilkannya sama sekali.

     Dibuka lewat ?ds=pemilik/nama, bukan lewat path folder. Path folder milik
     orang lain memang ditolak /setsrc — itulah penjagaan yang benar, dan
     jalan masuk yang sah untuk tamu adalah nama projeknya. */
  function kartuTamu(p) {
    const pct = p.jumlah ? Math.min(100, Math.round(p.anotasi / p.jumlah * 100)) : 0;
    const ds = encodeURIComponent(p.ds);
    const peran = p.peran === 'editor' ? 'Editor'
                : p.peran === 'pelabel' ? 'Labeler' : T('Anggota');
    return `
      <div class="pcard">
        <a class="psampul${p.sampul ? '' : ' kosong'}" href="/?ds=${ds}"
           aria-label="${T('Buka projek %(nama)s', {nama: esc(p.nama)})}"
           tabindex="-1" aria-hidden="true">
          ${p.sampul ? `<img loading="lazy" alt="" src="/api/projek/sampul?path=`
                       + `${encodeURIComponent(p.sampul)}">` : '\u25a4'}
        </a>
        <div class="pisi">
          <a class="pnama pnama-link" href="/?ds=${ds}">${esc(p.nama)}${
            p.tugasku ? `<span class="plabel plabel-tugas">${n(p.gambarku)} jatah sendiri</span>`
                      : `<span class="plabel">${esc(peran)}</span>`}</a>
          <div class="pmeta">${T('milik %(a1)s &middot; %(a2)s &middot; %(a3)s gambar &middot; %(a4)s dilabeli &middot;', {a1: esc(p.pemilik), a2: esc(peran), a3: n(p.jumlah), a4: n(p.anotasi)})} <b>${pct}%</b></div>
          <div class="pbar" title="${T('%(a1)s dari %(a2)s gambar sudah dilabeli', {a1: n(p.anotasi), a2: n(p.jumlah)})}">
            <i style="width:${pct}%"></i></div>
          <div class="pmeta halus">
            <a href="/anotasi?ds=${ds}">${T('Lihat tugas di Anotasi &rarr;')}</a></div>
        </div>
      </div>`;
  }

  // Lencana "sedang dibuka" DIBUANG 18 Desember 2026 atas permintaan
  // pemakai. Ia menjanjikan sesuatu yang tidak ia tepati: orang membacanya
  // sebagai "ini sudah siap, pasti cepat", lalu tetap menunggu puluhan detik,
  // dan janji yang meleset lebih buruk daripada tidak berjanji sama sekali.
  // Kelas .dibuka pada kartunya tetap ada: ia hanya memberi warna lembut,
  // tanpa mengaku apa-apa.
  function kartuProjek(p) {
      const pct = p.jumlah ? Math.min(100, Math.round(p.anotasi / p.jumlah * 100)) : 0;
      return `
      <div class="pcard${p.dibuka ? ' dibuka' : ''}" data-nama="${esc(p.nama)}">
        <a class="psampul${p.sampul ? '' : ' kosong'}" href="#" tabindex="-1"
           aria-hidden="true" data-buka="${esc(p.path)}">
          ${p.sampul ? `<img loading="lazy" alt="" src="/api/projek/sampul?path=`
                       + `${encodeURIComponent(p.sampul)}">` : '\u25a4'}
        </a>
        <div class="pisi">
          <a class="pnama pnama-link" href="#" data-buka="${esc(p.path)}"
            >${esc(p.nama)}</a>
          <div class="pmeta">${T('%(a1)s%(a2)s gambar &middot; %(a3)s dilabeli &middot;', {a1: p.lebih ? '\u2265' : '', a2: n(p.jumlah), a3: n(p.anotasi)})} <b>${pct}%</b></div>
          <div class="pbar" title="${T('%(a1)s dari %(a2)s gambar sudah dilabeli', {a1: n(p.anotasi), a2: n(p.jumlah)})}">
            <i style="width:${pct}%"></i></div>
          <div class="pmeta halus">diubah ${esc(p.usia)}</div>
        </div>
        <button class="ptitik" type="button" title="${T("Fitur projek")}"
                aria-haspopup="menu" aria-expanded="false">\u22ee</button>
        <div class="pmenu" role="menu" hidden>
          <button type="button" role="menuitem" data-aksi="buka">${T('Buka projek ini')}</button>
          <button type="button" role="menuitem" data-aksi="salin">${T('Salin path')}</button>
          <span class="menu-pisah"></span>
          <button type="button" role="menuitem" data-aksi="ganti">${T('Ganti nama\u2026')}</button>
          <button type="button" role="menuitem" data-aksi="duplikat">${T('Duplikat')}</button>
          <button type="button" role="menuitem" data-aksi="gabung">${T('Gabungkan ke projek lain\u2026')}</button>
          <span class="menu-pisah"></span>
          <button type="button" role="menuitem" class="bahaya" data-aksi="sampah">
            ${T('Buang ke tempat sampah\u2026')}</button>
        </div>
      </div>`;
  }

  const kosongCocok = () =>
    T('<div class="pkosong"><b>Tidak ada yang cocok</b>Ubah kata pencarian.</div>');
  const kosongBox = (judul, pesan) =>
    `<div class="pkosong"><b>${judul}</b>${pesan}</div>`;

  function render() {
    const q = (cari.value || '').trim().toLowerCase();
    const cara = urut.value;
    const urutkan = (arr) => arr.slice().sort((a, b) =>
      cara === 'nama' ? a.nama.localeCompare(b.nama, 'id')
      : cara === 'besar' ? b.jumlah - a.jumlah
      : cara === 'label' ? b.anotasi - a.anotasi
      : b.diubah - a.diubah);
    const cocok = p => !q || p.nama.toLowerCase().includes(q);

    // ---- My Project (projek sendiri)
    const imgRows = urutkan(semua.filter(p => !isVideo(p) && cocok(p)));
    const vidRows = urutkan(semua.filter(p => isVideo(p) && cocok(p)));
    grid.innerHTML = imgRows.length ? imgRows.map(kartuProjek).join('')
      : (semua.some(p => !isVideo(p)) ? kosongCocok()
         : kosongBox(T('Belum ada Projek Image'),
             T('Buka "+ Projek baru" di atas untuk membuat yang pertama.')));
    if (gridVideo) gridVideo.innerHTML = vidRows.length ? vidRows.map(kartuProjek).join('')
      : (semua.some(isVideo) ? kosongCocok()
         : kosongBox(T('Belum ada Projek Video'),
             T('Pelabelan video akan muncul di sini begitu fiturnya siap.')));

    // ---- Sharing Project (projek yang mengundangku)
    const tImg = urutkan(tamu.filter(p => !isVideo(p) && cocok(p)));
    const tVid = urutkan(tamu.filter(p => isVideo(p) && cocok(p)));
    if (gridTamuImg) gridTamuImg.innerHTML = tImg.length ? tImg.map(kartuTamu).join('')
      : (tamu.some(p => !isVideo(p)) ? kosongCocok()
         : kosongBox(T('Belum ada Projek Image yang dibagikan'),
             T('Projek image milik orang lain yang dibagikan ke akun ini muncul di sini.')));
    if (gridTamuVid) gridTamuVid.innerHTML = tVid.length ? tVid.map(kartuTamu).join('')
      : (tamu.some(isVideo) ? kosongCocok()
         : kosongBox(T('Belum ada Projek Video yang dibagikan'),
             T('Projek video milik orang lain yang dibagikan ke akun ini muncul di sini.')));

    hitungTab();

    // Hitungan pencarian untuk kombinasi tab yang sedang aktif.
    const hit = document.getElementById('projek-hitung');
    const sharing = topTab === 'sharing';
    const src = sharing ? tamu : semua;
    const totalAktif = (subTab === 'video'
      ? src.filter(isVideo) : src.filter(p => !isVideo(p))).length;
    const tampilAktif = (sharing ? (subTab === 'video' ? tVid : tImg)
                                 : (subTab === 'video' ? vidRows : imgRows)).length;
    hit.hidden = !q;
    hit.textContent = q ? T('menampilkan %(a1)s dari %(a2)s', {a1: tampilAktif, a2: totalAktif}) : '';

    // Folder bersama ikut daftar server-rendered (statis), jadi disaring di DOM,
    // bukan digambar ulang. Subjudulnya ikut hilang kalau pencarian menyisakan
    // nol — supaya tak ada judul menggantung tanpa kartu di bawahnya.
    if (gridBersama) {
      const kartu = gridBersama.querySelectorAll('.pcard.bersama');
      if (kartu.length) {
        let tampak = 0;
        kartu.forEach(c => {
          const ok = !q || (c.dataset.nama || '').toLowerCase().includes(q);
          c.hidden = !ok; if (ok) tampak++;
        });
        const bagi = gridBersama.querySelector('.pbagi');
        if (bagi) bagi.hidden = !!q && !tampak;
      }
    }
  }

  // Panel dibuka sekali otomatis saat tiba lewat menu akun (/pilih#sampah).
  // Flag supaya pemuatan ulang data (tiap operasi memanggil muat()) tidak
  // menggulir layar balik ke sampah berkali-kali.
  let sampahDisorotSekali = false;

  function sorotSampah() {
    if (lipatSampah.hidden) { toast(T('Tempat sampah kosong')); return; }
    lipatSampah.open = true;
    lipatSampah.scrollIntoView({block: 'nearest', behavior: 'smooth'});
  }

  // Jumlah terpilih menyetir tombol borongan + keadaan "pilih semua"
  // (tercentang/sebagian/kosong). Dipanggil tiap centang berubah dan tiap
  // panel digambar ulang.
  function perbaruiPilihSampah() {
    const ceks = [...isiSampah.querySelectorAll('.sampah-cek')];
    const pilih = ceks.filter(c => c.checked);
    const tombol = document.getElementById('sampah-hapus-pilih');
    if (tombol) {
      tombol.disabled = !pilih.length;
      tombol.textContent = pilih.length
        ? T('Hapus permanen terpilih (%(a1)s)', {a1: pilih.length})
        : T('Hapus permanen terpilih');
    }
    const semua = document.getElementById('sampah-semua');
    if (semua) {
      semua.checked = ceks.length > 0 && pilih.length === ceks.length;
      semua.indeterminate = pilih.length > 0 && pilih.length < ceks.length;
    }
  }

  function gambarSampah(isi) {
    lipatSampah.hidden = !isi.length;
    if (!isi.length) {
      isiSampah.innerHTML = '';
      // Diminta lewat menu tapi kosong: beri tahu, jangan diam.
      if (!sampahDisorotSekali && location.hash === '#sampah') {
        sampahDisorotSekali = true;
        toast(T('Tempat sampah kosong'));
      }
      return;
    }
    judulSampah.textContent = `${T('Tempat sampah (')}${isi.length})`;
    // Bilah borongan (lengket di atas): pilih semua + hapus-permanen terpilih.
    // Per-baris "Kembalikan"/"Hapus permanen" tetap ada untuk tindakan satuan.
    isiSampah.innerHTML =
      `<div class="sampah-bar">
        <label><input type="checkbox" id="sampah-semua">
          ${T('Pilih semua')}</label>
        <span class="spacer"></span>
        <button class="chip chip-bahaya" id="sampah-hapus-pilih" type="button" disabled>
          ${T('Hapus permanen terpilih')}</button>
      </div>`
      + isi.map(s => `
      <div class="sampah-baris">
        <input type="checkbox" class="sampah-cek" data-folder="${esc(s.folder)}"
               aria-label="${T('Pilih %(nama)s', {nama: esc(s.nama)})}">
        <div class="sampah-info">
          <div class="sampah-nama">${esc(s.nama)}</div>
          <div class="sampah-meta">dibuang ${esc(s.usia)}${s.ukuran ? ' · ' + esc(s.ukuran) : ''}</div>
        </div>
        <button class="chip" data-pulih="${esc(s.folder)}">${T('Kembalikan')}</button>
        <button class="chip chip-bahaya" data-hapus="${esc(s.folder)}"
                data-nama="${esc(s.nama)}">${T('Hapus permanen')}</button>
      </div>`).join('')
      + '<div class="sampah-ket">'
      + T('<b>Kembalikan</b> mengembalikan projek utuh. ')
      + T('<b>Hapus permanen</b> menghapus berkasnya dari disk dan membebaskan ')
      + T('ruang. Tidak bisa dibatalkan.</div>');
    perbaruiPilihSampah();
    if (!sampahDisorotSekali && location.hash === '#sampah') {
      sampahDisorotSekali = true;
      sorotSampah();
    }
  }

  /*
   * Tiap operasi memakai bilah progres yang sama.
   *
   * `pantau` menyebutkan rute kemajuan yang harus ditanya berkala. Yang tidak
   * punya (ganti nama, buang, pulihkan) memakai bilah tak-tentu: ketiganya
   * memindahkan folder, biasanya seketika, tapi bisa lama kalau berkasnya di
   * disk jaringan. Yang tidak boleh terjadi adalah layar diam tanpa tanda.
   */
  async function kirim(url, params, pesan, pantau, batalUrl) {
    const pr = Progres.mulai(pesan, {di: note});
    pr.taktentu(T('menunggu server…'));
    // Tombolnya disisipkan SEBELAH panel progres, bukan di dalamnya: modul
    // Progres memiliki isi wadahnya dan menulisnya ulang tiap kali berubah.
    let stop = null;
    if (batalUrl) {
      stop = document.createElement('button');
      stop.className = 'chip';
      stop.type = 'button';
      stop.textContent = T('Hentikan');
      stop.onclick = () => {
        stop.disabled = true;
        stop.textContent = T('Menghentikan…');
        post(batalUrl);
      };
      note.parentElement.appendChild(stop);
    }
    let ketuk = null;
    if (pantau) {
      ketuk = setInterval(async () => {
        let k;
        try { k = await (await fetch(pantau)).json(); } catch (e) { return; }
        if (!k) return;
        const persen = k.persen != null ? k.persen
                     : (k.total ? (k.berkas || k.n || 0) / k.total : null);
        if (persen == null) return;
        const n = k.n != null ? k.n : (k.berkas || 0);
        pr.set(persen, k.total ? T('%(a1)s dari %(a2)s berkas',
                                   {a1: n.toLocaleString(LOCALE),
                                    a2: k.total.toLocaleString(LOCALE)}) : '');
      }, 400);
    }
    let j;
    try {
      j = await (await fetch(url + '?' + new URLSearchParams(params),
                             {method: 'POST'})).json();
    } catch (e) {
      pr.gagal(T('Gagal menghubungi server'));
      return null;
    } finally {
      if (ketuk) clearInterval(ketuk);
      if (stop) stop.remove();
    }
    if (!j.ok) { pr.gagal(j.error || 'gagal'); toast(j.error || 'gagal'); }
    else pr.selesai();
    return j;
  }

  const onKartuClick = async ev => {
    const kartu = ev.target.closest('.pcard');
    if (!kartu) return;
    const nama = kartu.dataset.nama;
    const wadah = kartu.parentElement;          // grid image ATAU grid video

    if (ev.target.closest('.ptitik')) {
      ev.preventDefault();
      const m = kartu.querySelector('.pmenu');
      const buka = m.hidden;
      wadah.querySelectorAll('.pmenu').forEach(x => { x.hidden = true; });
      wadah.querySelectorAll('.ptitik').forEach(
        x => x.setAttribute('aria-expanded', 'false'));
      m.hidden = !buka;
      kartu.querySelector('.ptitik').setAttribute('aria-expanded', String(buka));
      return;
    }
    const bukaLink = ev.target.closest('[data-buka]');
    const aksi = ev.target.closest('[data-aksi]');
    if (!bukaLink && !aksi) return;
    ev.preventDefault();
    const a = bukaLink ? 'buka' : aksi.dataset.aksi;
    kartu.querySelector('.pmenu').hidden = true;

    if (a === 'buka') {
      const proj = semua.find(x => x.nama === nama) || {};
      // Tirai dipasang SEBELUM permintaan, bukan sesudah: yang paling lama
      // justru perpindahan halaman di bawah, dan selama itu layar ini masih
      // terpampang utuh. Lihat TiraiBuka di atas.
      TiraiBuka.tampil(nama);
      // Projek video = classifier aksi: dibuka di halaman Label Aksi (/aksi),
      // yang memuat projeknya sendiri lalu menampilkan editor kelas (pemilik)
      // atau daftar klip. Tak lewat /setsrc karena projek video tak punya
      // gambar — /setsrc memang untuk dataset gambar.
      if (proj.jenis === 'video') {
        location.href = '/aksi?ds=' + encodeURIComponent(proj.nama);
        return;
      }
      const p = bukaLink ? bukaLink.dataset.buka : proj.path;
      const j = await kirim('/setsrc', {path: p}, T('Membuka projek'));
      // ?ds= ikut, alasannya sama seperti di setsrc() di atas. Cabang video
      // tepat di atas sudah melakukannya sejak dulu.
      if (j && j.ok) {
        const nm = j.nama || proj.nama;
        location.href = nm ? '/?ds=' + encodeURIComponent(nm) : '/';
      } else {
        // Gagal: tirainya HARUS dibuka lagi, kalau tidak orang terjebak
        // menatap layar yang tak akan pernah berubah.
        TiraiBuka.sembunyi();
      }
      return;
    }
    if (a === 'salin') {
      const p = semua.find(x => x.nama === nama).path;
      if (await salinTeks(p)) toast(T('Path disalin'));
      else prompt(T('Salin path ini:'), p);
      return;
    }
    if (a === 'ganti') {
      const baru = prompt(T('Nama baru untuk "%(a1)s":', {a1: nama}), nama);
      if (!baru || baru === nama) return;
      const j = await kirim('/api/projek/ganti-nama', {nama, baru},
                            T('Mengganti nama'));
      if (j && j.ok) { toast(T('Jadi "%(a1)s"', {a1: j.nama})); muat(); }
      return;
    }
    if (a === 'duplikat') {
      // Menggandakan projek 1,3 GB memakan menit; tanpa tombol henti,
      // satu klik keliru harus ditunggu sampai selesai. Server sudah bisa
      // dihentikan (projek.duplikat membuang salinan setengah jadi), yang
      // belum ada cuma tombolnya.
      const j = await kirim('/api/projek/duplikat', {nama},
                            `Menduplikat ${nama}`, '/api/projek/kemajuan',
                            '/api/projek/batal');
      if (j && j.ok) { toast(T('Salinan dibuat: %(a1)s', {a1: j.nama})); muat(); }
      return;
    }
    if (a === 'gabung') {
      const lain = semua.filter(x => x.nama !== nama);
      if (!lain.length) { toast(T('Belum ada projek lain untuk digabung')); return; }
      const pil = await pilihProjek({
        judul: T('Salin isi "%(a1)s" ke projek lain', {a1: nama}),
        keterangan: T('"%(a1)s" sendiri tidak dihapus. Berkas yang sudah ada ', {a1: nama})
          + T('di tujuan tidak ditimpa.'),
        daftar: lain,
        aksi: T('Salin ke sini'),
        labelKet: T('Kalau tidak dicentang, gambarnya saja yang disalin dan ')
          + T('tujuan mulai dari nol.'),
      });
      if (!pil) return;
      const tujuan = pil.tujuan;
      const j = await kirim('/api/projek/gabung',
                            {sumber: nama, tujuan, label: pil.label ? 1 : 0},
                            T('Menggabungkan %(a1)s ke %(a2)s', {a1: nama, a2: tujuan}),
                            '/api/impor/kemajuan');
      if (j && j.ok) {
        const ikut = pil.label ? T('beserta label') : T('gambar saja');
        toast(`${n(j.ditambah)}${T(' berkas masuk ke ')}${j.tujuan} (${ikut})`);
        note.textContent = `${n(j.ditambah)}${T(' berkas ditambahkan ke ')}`
          + T('%(a1)s (%(a2)s), %(a3)s sudah ada di sana.', {a1: j.tujuan, a2: ikut, a3: n(j.sudah_ada)});
        muat();
      }
      return;
    }
    if (a === 'sampah') {
      // Namanya harus DIKETIK. Ini memindahkan ribuan berkas sekaligus, dan
      // dialog "yakin?" biasa hilang hanya dengan menekan Enter.
      const jwb = prompt(
        T('Buang projek "%(a1)s" ke tempat sampah?\n\n', {a1: nama})
        + T('Berkasnya dipindah, bukan dihapus, dan bisa dikembalikan.\n\n')
        + T('Ketik nama projeknya untuk melanjutkan:'));
      if (jwb !== nama) {
        if (jwb !== null) toast(T('Nama tidak cocok, dibatalkan'));
        return;
      }
      const j = await kirim('/api/projek/sampah', {nama},
                            T('Memindahkan ke tempat sampah'));
      if (j && j.ok) { toast(`"${j.nama}${T('" masuk tempat sampah')}`); muat(); }
    }
  };
  grid.addEventListener('click', onKartuClick);
  if (gridVideo) gridVideo.addEventListener('click', onKartuClick);

  // Kartu Sharing video dibuka lewat tautan biasa (bukan onKartuClick), jadi
  // penjaga "video belum siap" harus dipasang terpisah di sini — kalau tidak,
  // projek video milik orang lain bisa dibuka padahal yang sendiri diblokir.
  if (gridTamuVid) gridTamuVid.addEventListener('click', ev => {
    if (!ev.target.closest('.pcard')) return;
    ev.preventDefault();
    toast(T('Pelabelan video sedang disiapkan. Projek ini belum bisa dibuka.'));
  });

  // Centang berubah (pilih semua / per-baris) → perbarui tombol borongan.
  isiSampah.addEventListener('change', ev => {
    if (ev.target.id === 'sampah-semua') {
      isiSampah.querySelectorAll('.sampah-cek')
        .forEach(c => { c.checked = ev.target.checked; });
    }
    if (ev.target.id === 'sampah-semua' || ev.target.classList.contains('sampah-cek')) {
      perbaruiPilihSampah();
    }
  });

  isiSampah.addEventListener('click', async ev => {
    const borongan = ev.target.closest('#sampah-hapus-pilih');
    if (borongan) {
      ev.preventDefault();
      const folders = [...isiSampah.querySelectorAll('.sampah-cek:checked')]
        .map(c => c.dataset.folder);
      if (!folders.length) return;
      // Permanen & tak terbalikkan. Mengetik tiap nama tak masuk akal untuk
      // banyak projek sekaligus, jadi konfirmasinya satu kata tegas: "HAPUS".
      const jwb = prompt(
        T('HAPUS PERMANEN %(a1)s projek dari disk?\n\n', {a1: folders.length})
        + T('Berkasnya dihapus betulan dan ruang disk dibebaskan. ')
        + T('TIDAK BISA dikembalikan lagi.\n\n')
        + T('Ketik HAPUS untuk melanjutkan:'));
      if (jwb !== T('HAPUS')) {
        if (jwb !== null) toast(T('Dibatalkan. Ketik HAPUS persis'));
        return;
      }
      // Satu bilah progres untuk seluruh rentetan, bukan satu per projek.
      // Tiap folder lewat rute satuan yang sama (penjagaannya di sana): satu
      // gagal tidak menghentikan sisanya.
      const pr = Progres.mulai(T('Menghapus permanen %(a1)s projek', {a1: folders.length}),
                               {di: note});
      let ok = 0, gagal = 0;
      for (let i = 0; i < folders.length; i++) {
        pr.taktentu(T('Menghapus %(a1)s dari %(a2)s…', {a1: i + 1, a2: folders.length}));
        try {
          const r = await (await fetch('/api/projek/hapus-permanen?'
            + new URLSearchParams({folder: folders[i]}), {method: 'POST'})).json();
          if (r && r.ok) ok++; else gagal++;
        } catch (e) { gagal++; }
      }
      if (gagal) pr.gagal(T('%(a1)s dihapus, %(a2)s gagal', {a1: ok, a2: gagal}));
      else pr.selesai(T('%(a1)s projek dihapus permanen', {a1: ok}));
      toast(T('%(a1)s projek dihapus permanen%(a2)s', {a1: ok, a2: gagal ? T(', %(a1)s gagal', {a1: gagal}) : ''}));
      muat();
      return;
    }
    const pulih = ev.target.closest('[data-pulih]');
    if (pulih) {
      ev.preventDefault();
      const j = await kirim('/api/projek/pulihkan', {folder: pulih.dataset.pulih},
                            T('Mengembalikan dari tempat sampah'));
      if (j && j.ok) { toast(T('"%(a1)s" dikembalikan', {a1: j.nama})); muat(); }
      return;
    }
    const hapus = ev.target.closest('[data-hapus]');
    if (hapus) {
      ev.preventDefault();
      // Penghapusan ini TIDAK bisa dibatalkan, jadi konfirmasinya sekuat
      // "buang ke sampah": namanya harus DIKETIK, bukan sekadar klik "yakin?".
      const nama = hapus.dataset.nama || '';
      const jwb = prompt(
        T('HAPUS PERMANEN projek "%(a1)s" dari disk?\n\n', {a1: nama})
        + T('Berkasnya dihapus betulan dan ruang disk dibebaskan. ')
        + T('TIDAK BISA dikembalikan lagi.\n\n')
        + T('Ketik nama projeknya untuk melanjutkan:'));
      if (jwb !== nama) {
        if (jwb !== null) toast(T('Nama tidak cocok, dibatalkan'));
        return;
      }
      const j = await kirim('/api/projek/hapus-permanen',
                            {folder: hapus.dataset.hapus},
                            T('Menghapus permanen dari disk'));
      if (j && j.ok) { toast(T('"%(a1)s" dihapus permanen', {a1: j.nama})); muat(); }
      return;
    }
  });

  document.addEventListener('click', ev => {
    if (!ev.target.closest('.pcard')) {
      grid.querySelectorAll('.pmenu').forEach(x => { x.hidden = true; });
      if (gridVideo) gridVideo.querySelectorAll('.pmenu').forEach(x => { x.hidden = true; });
    }
  });

  /* Penanda data-on pada segmen aktif. Pola yang sama dengan saringan
     kelas: dipasang lewat JS, bukan :has(), supaya tidak bergantung pada
     dukungan peramban terhadap :has(). */
  function segPasang(wadah, saatGanti) {
    if (!wadah) return;
    const opsi = [...wadah.querySelectorAll('.seg-opt')];
    const tandai = () => {
      let aktif = '';
      opsi.forEach(o => {
        const c = o.querySelector('input');
        o.toggleAttribute('data-on', c.checked);
        if (c.checked) aktif = c.value;
      });
      saatGanti(aktif);
    };
    wadah.addEventListener('change', tandai);
    tandai();
  }

  // Tab ATAS (My / Sharing) dan ANAK (Image / Video). Keduanya cuma mengubah
  // keadaan lalu memanggil tampilkanGrid() + render(); satu sumber kebenaran
  // soal apa yang terlihat & hitungannya.
  segPasang(document.getElementById('ptab-atas'), v => {
    topTab = v;
    tampilkanGrid();
    render();
  });
  segPasang(document.getElementById('ptab-sub'), v => {
    subTab = v;
    tampilkanGrid();
    render();
  });

  /* Dialog "Projek baru": menanyakan nama, itu saja.

     Dulu ia juga terbuka sendiri begitu ada berkas diseret ke halaman ini,
     karena kotak seretnya memang berada di dalamnya. Sekarang kotak seretnya
     ada di halaman Unggah data, jadi membuka dialog nama saat orang menyeret
     folder justru menyesatkan: yang muncul bukan tempat menaruhnya. */
  const dlgProjek = document.getElementById('dlg-projek');
  let fokusSemula = null;

  function bukaDlg(v) {
    dlgProjek.hidden = !v;
    if (v) {
      fokusSemula = document.activeElement;
      const isian = document.getElementById('dsname');
      if (isian) setTimeout(() => isian.focus(), 30);
    } else if (fokusSemula) {
      fokusSemula.focus();
      fokusSemula = null;
    }
  }

  document.getElementById('buka-tambah').onclick = () => bukaDlg(true);

  /* Membuat projek sekarang cuma soal nama. Berkasnya diurus di halaman
     Unggah data, yang bisa memperlihatkan APA yang akan terkirim sebelum
     benar-benar terkirim. */
  const tombolBuat = document.getElementById('buat-projek');
  if (tombolBuat) {
    const buat = async () => {
      const isian = document.getElementById('dsname');
      const nama = (isian.value || '').trim();
      if (!nama) { toast(T('Beri nama projeknya dulu')); isian.focus(); return; }
      const jr = document.querySelector('input[name="projek-jenis"]:checked');
      const jenis = jr && jr.value === 'video' ? 'video' : 'image';
      tombolBuat.disabled = true;
      const pr = Progres.mulai(T('Membuat projek ') + nama,
                               { di: document.getElementById('projek-baru-jalur') });
      pr.taktentu(T('Menyiapkan foldernya'));
      try {
        const j = await post('/api/projek/baru?nama=' + encodeURIComponent(nama)
                             + '&jenis=' + encodeURIComponent(jenis));
        if (!j.ok) { pr.gagal(j.error); tombolBuat.disabled = false; return; }
        if (jenis === 'video') {
          // Workflow pelabelan video masih disiapkan — jangan ke /unggah (image).
          // Projeknya sudah dibuat dan akan muncul di tab Video setelah muat ulang.
          pr.selesai(T('Projek video dibuat'));
          toast(T('Projek video "') + nama + T('" dibuat. Pelabelan video sedang disiapkan.'));
          bukaDlg(false);
          location.reload();
          return;
        }
        pr.selesai(T('Projek dibuat, membuka halaman unggah'));
        location.href = '/unggah?ds=' + encodeURIComponent(j.nama);
      } catch (e) {
        pr.gagal(T('Gagal menghubungi server'));
        tombolBuat.disabled = false;
      }
    };
    tombolBuat.onclick = buat;
    document.getElementById('dsname').addEventListener('keydown', ev => {
      if (ev.key === 'Enter') { ev.preventDefault(); buat(); }
    });
  }
  document.getElementById('dlg-projek-tutup').onclick = () => bukaDlg(false);

  // Pilihan jenis projek (Image/Video) di dialog "+ Projek baru".
  segPasang(document.getElementById('dlg-jenis'), v => {
    const ket = document.getElementById('dlg-jenis-ket');
    if (ket) ket.textContent = v === 'video'
      ? T('Projek video: pelabelan video sedang disiapkan. Projeknya tetap dibuat ')
        + T('dan muncul di tab Video.')
      : T('Projek image: unggah gambar (atau video yang otomatis diekstrak jadi frame).');
  });
  // Klik pada tirainya menutup; klik di dalam kotaknya tidak.
  dlgProjek.addEventListener('click', ev => {
    if (ev.target === dlgProjek) bukaDlg(false);
  });
  document.addEventListener('keydown', ev => {
    if (ev.key === 'Escape' && !dlgProjek.hidden) bukaDlg(false);
  });
  // "Tempat sampah" kini dibuka dari menu akun lewat tautan /pilih#sampah.
  // Dari halaman lain ia memuat halaman ini (gambarSampah menyorot sekali saat
  // data pertama tiba); kalau SUDAH di sini, hash berubah tanpa muat ulang,
  // jadi hashchange yang membukanya.
  window.addEventListener('hashchange', () => {
    if (location.hash === '#sampah') sorotSampah();
  });

  /* Urutan diingat. Sebelumnya tiap kunjungan kembali ke "Terakhir diubah",
     dan orang yang bekerja berdasarkan nama menggantinya lagi setiap kali. */
  try {
    const simpan = localStorage.getItem('labelapp_projek_urut');
    if (simpan) urut.value = simpan;
  } catch (e) { /* mode privat */ }
  urut.addEventListener('change', () => {
    try { localStorage.setItem('labelapp_projek_urut', urut.value); } catch (e) {}
  });

  // Escape menutup menu titik-tiga dan mengembalikan fokus ke tombolnya.
  document.addEventListener('keydown', ev => {
    if (ev.key !== 'Escape') return;
    const buka = grid.querySelector('.pmenu:not([hidden])');
    if (!buka) return;
    buka.hidden = true;
    const t = buka.closest('.pcard').querySelector('.ptitik');
    t.setAttribute('aria-expanded', 'false');
    t.focus();
  });

  cari.addEventListener('input', render);
  urut.addEventListener('change', render);
  muat();
})();

// ------------------------------------------------------- halaman kelola akun
/*
 * Menambah anggota tim sebelumnya hanya bisa lewat terminal server, sehingga
 * satu orang harus punya akses SSH untuk pekerjaan yang sebenarnya
 * administratif.
 *
 * Dua penjaga yang tidak boleh dilepas: yang menghapus akun harus mengetik
 * nama akunnya, dan admin terakhir tidak bisa dihapus atau diturunkan.
 * Keduanya juga ditegakkan di server; yang di sini semata supaya salahnya
 * ketahuan sebelum permintaan dikirim.
 */
// Monitor akun Kaggle tim — HANYA halaman Admin (/akun). Token tak pernah
// diminta/ditampilkan; endpoint /api/latih/akun/semua sudah admin-gated server.
(() => {
  const box = document.getElementById('kaggle-monitor');
  if (!box) return;
  const esc = t => String(t == null ? '' : t).replace(/[&<>"']/g,
    c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  (async () => {
    let j;
    try { j = await (await fetch('/api/latih/akun/semua')).json(); }
    catch (e) { box.textContent = T('gagal memuat'); return; }
    if (!j || j.ok === false) { box.textContent = (j && j.error) || T('gagal memuat'); return; }
    const semua = j.semua || [];
    if (!semua.length) { box.textContent = T('Belum ada anggota yang mendaftarkan akun Kaggle.'); return; }
    box.innerHTML = semua.map(u =>
      `<div class="akun-kaggle-baris"><b>${esc(u.pemilik)}</b>: `
      + (u.akun || []).map(a =>
        `${esc(a.user)}${a.utama ? ' (utama)' : ''} (${a.habis ? T('kuota habis')
          : (a.sumber === 'kaggle' ? 'sisa ' : 'sisa ~')
            + String(Math.round((a.sisa_jam || 0) * 10) / 10).replace('.', ',') + 'j'
            + (a.sumber === 'kaggle' ? '' : ' (perkiraan)')})`
      ).join(', ')
      + '</div>').join('');
  })();
})();

(() => {
  const daftar = document.getElementById('akun-daftar');
  if (!daftar) return;
  const note = document.getElementById('akun-note');
  const cari = document.getElementById('akun-cari');
  const esc = t => String(t == null ? '' : t).replace(/[&<>"']/g,
    c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  let semua = [], nAdmin = 1;

  async function muat() {
    let j;
    try { j = await (await fetch('/api/akun/daftar')).json(); } catch (e) { return; }
    if (!j || !j.ok) { note.textContent = (j && j.error) || T('gagal memuat'); return; }
    semua = j.akun; nAdmin = j.n_admin;
    render();
  }

  function render() {
    const q = (cari.value || '').trim().toLowerCase();
    const baris = semua.filter(a => !q
      || a.akun.includes(q) || (a.email || '').toLowerCase().includes(q)
      || (a.nama || '').toLowerCase().includes(q));
    // Yang menunggu persetujuan naik ke atas. Merekalah yang butuh keputusan;
    // sisanya cuma daftar.
    baris.sort((a, b) => (b.menunggu ? 1 : 0) - (a.menunggu ? 1 : 0));
    daftar.innerHTML = baris.map(a => `
      <div class="akun-baris${a.menunggu ? ' menunggu' : ''}"
           data-akun="${esc(a.akun)}">
        <div class="akun-kiri">
          <div class="akun-nama">${esc(a.nama)}
            ${a.menunggu ? T('<span class="lencana tunggu">menunggu persetujuan</span>') : ''}
            ${a.admin ? '<span class="lencana adm">admin</span>' : ''}
            ${a.diri_sendiri ? T('<span class="lencana aku">sendiri</span>') : ''}</div>
          <div class="akun-email${a.email ? '' : ' kosong'}">${
            a.email ? esc(a.email) : T('belum ada email')}</div>
          ${a.dibuat ? `<div class="akun-meta">dibuat ${esc(a.dibuat)}${
            a.oleh ? ' oleh ' + esc(a.oleh) : ''}</div>` : ''}
        </div>
        <div class="akun-aksi">
          ${a.menunggu
            ? T('<button class="chip aksi" data-aksi="setujui">Setujui</button>') : ''}
          <button class="chip" data-aksi="email">Email</button>
          <button class="chip" data-aksi="sandi">${T('Sandi')}</button>
          <button class="chip" data-aksi="admin">${
            a.admin ? T('Cabut admin') : T('Jadikan admin')}</button>
          ${a.diri_sendiri ? ''
            : T('<button class="chip bahaya" data-aksi="hapus">Hapus</button>')}
        </div>
      </div>`).join('') || T('<p class="sub" style="margin:0">Tidak ada yang cocok.</p>');
    const tunggu = semua.filter(a => a.menunggu).length;
    note.textContent = T('%(a1)s dari %(a2)s akun', {a1: baris.length, a2: semua.length})
      + ` · ${nAdmin} admin`
      + (tunggu ? T(' · %(a1)s menunggu persetujuan', {a1: tunggu}) : '');
  }

  async function kirim(url, params, judul) {
    const pr = Progres.mulai(judul, {di: note});
    pr.taktentu('menyimpan…');
    let j;
    try {
      j = await (await fetch(url + '?' + new URLSearchParams(params),
                             {method: 'POST'})).json();
    } catch (e) { pr.gagal(T('Gagal menghubungi server')); return null; }
    if (!j.ok) { pr.gagal(j.error); toast(j.error); } else pr.selesai();
    return j;
  }

  daftar.addEventListener('click', async ev => {
    const b = ev.target.closest('[data-aksi]');
    if (!b) return;
    const akun = b.closest('.akun-baris').dataset.akun;
    const rec = semua.find(x => x.akun === akun);
    const a = b.dataset.aksi;

    if (a === 'setujui') {
      const j = await kirim('/api/akun/setujui', {akun}, `Menyetujui ${akun}`);
      if (j && j.ok) { toast(T('"%(a1)s" sekarang bisa masuk', {a1: akun})); muat(); }
      return;
    }
    if (a === 'email') {
      const email = prompt(T('Email untuk "%(a1)s":\n\n', {a1: akun})
        + T('Dipakai untuk login Google. Kosongkan untuk menghapusnya.'),
        rec.email || '');
      if (email === null) return;
      const j = await kirim('/api/akun/ubah', {akun, email}, T('Menyimpan email'));
      if (j && j.ok) muat();
      return;
    }
    if (a === 'sandi') {
      const sandi = prompt(T('Kata sandi baru untuk "%(a1)s":\n\n', {a1: akun})
        + T('Minimal 8 karakter. Beri tahu orangnya lewat jalur lain,\n')
        + T('jangan lewat pesan yang bisa dibaca orang banyak.'));
      if (!sandi) return;
      const j = await kirim('/api/akun/ubah', {akun, sandi}, T('Mengganti sandi'));
      if (j && j.ok) { toast(T('Sandi "%(a1)s" diganti', {a1: akun})); muat(); }
      return;
    }
    if (a === 'admin') {
      const jadi = rec.admin ? 0 : 1;
      if (!jadi && nAdmin <= 1) {
        toast(T('Ini admin terakhir; angkat admin lain lebih dulu'));
        return;
      }
      const j = await kirim('/api/akun/ubah', {akun, admin: jadi},
                            jadi ? T('Mengangkat admin') : T('Mencabut admin'));
      if (j && j.ok) muat();
      return;
    }
    if (a === 'hapus') {
      // Namanya harus DIKETIK: ini melenyapkan akses orang, dan dialog
      // "yakin?" biasa hilang hanya dengan menekan Enter.
      const jwb = prompt(T('Hapus akun "%(a1)s"?\n\n', {a1: akun})
        + T('Orangnya langsung kehilangan akses. Dataset yang sudah dia unggah\n')
        + T('TIDAK ikut terhapus.\n\nKetik nama akunnya untuk melanjutkan:'));
      if (jwb !== akun) {
        if (jwb !== null) toast(T('Nama tidak cocok, dibatalkan'));
        return;
      }
      const j = await kirim('/api/akun/hapus', {akun},
                            T('Menghapus %(a1)s', {a1: akun}));
      if (j && j.ok) { toast(T('Akun "%(a1)s" dihapus', {a1: akun})); muat(); }
    }
  });

  const simpan = document.getElementById('a-simpan');
  simpan.onclick = async () => {
    const nama = document.getElementById('a-nama').value.trim();
    const email = document.getElementById('a-email').value.trim();
    const sandi = document.getElementById('a-sandi').value;
    const admin = document.getElementById('a-admin').checked ? 1 : 0;
    const n2 = document.getElementById('a-note');
    if (!nama) { toast(T('Nama akun masih kosong')); return; }
    if (sandi.length < 8) { toast(T('Kata sandi minimal 8 karakter')); return; }
    const pr = Progres.mulai(`Menambah ${nama}`, {di: n2});
    pr.taktentu('menyimpan…');
    let j;
    try {
      j = await (await fetch('/api/akun/tambah?' + new URLSearchParams(
        {nama, sandi, email, admin}), {method: 'POST'})).json();
    } catch (e) { pr.gagal(T('Gagal menghubungi server')); return; }
    if (!j.ok) { pr.gagal(j.error); toast(j.error); return; }
    pr.selesai(T('Akun "%(a1)s" dibuat', {a1: j.akun}));
    ['a-nama', 'a-email', 'a-sandi'].forEach(i => {
      document.getElementById(i).value = '';
    });
    document.getElementById('a-admin').checked = false;
    muat();
  };

  cari.addEventListener('input', render);
  muat();
})();

// ---------------------------------------------------------------- panduan

/*
 * Panduan: dialog bersama, isinya per halaman.
 *
 * Mesinnya di sini karena sama di tiap halaman sementara isinya tidak pernah
 * sama — kanvas menjelaskan pintasan, grid menjelaskan arti tiap chip dan
 * saringan. Menyaring lewat pasangan <dt>/<dd> membuat isi halaman mana pun
 * bisa dicari tanpa mesin ini tahu apa isinya.
 */
(() => {
  const kotak = document.getElementById('panduan');
  const tombol = document.getElementById('btn-panduan');
  if (!kotak || !tombol) return;
  const cari = document.getElementById('panduan-kotak-cari');
  const isi = document.getElementById('panduan-isi');
  const kosong = document.getElementById('panduan-kosong');

  function saring() {
    const q = cari.value.trim().toLowerCase();
    let ada = 0;
    isi.querySelectorAll('section').forEach(sec => {
      let cocokDiBagian = 0;
      const h4 = sec.querySelector('h4');
      const judul = (h4 ? h4.textContent : '').toLowerCase();
      sec.querySelectorAll('dt').forEach(dt => {
        const dd = dt.nextElementSibling;
        const teks = (dt.textContent + ' ' + (dd ? dd.textContent : '')
                      + ' ' + judul).toLowerCase();
        const cocok = !q || teks.includes(q);
        dt.hidden = !cocok;
        if (dd) dd.hidden = !cocok;
        if (cocok) cocokDiBagian++;
      });
      // Paragraf yang berdiri sendiri ikut dihitung sebagai satuan yang bisa
      // dicari. Dulu hanya <dt>/<dd> yang dihitung, jadi bagian berisi prosa
      // saja (panduan Versi, panduan Training) selalu ikut tersembunyi walau
      // kotak carinya kosong. Paragraf di dalam <dd> tidak dihitung dua kali:
      // teksnya sudah ada di dd, dan nasibnya ikut dd itu.
      sec.querySelectorAll(':scope > p').forEach(par => {
        const cocok = !q || (par.textContent + ' ' + judul)
                              .toLowerCase().includes(q);
        par.hidden = !cocok;
        if (cocok) cocokDiBagian++;
      });
      sec.hidden = cocokDiBagian === 0;
      ada += cocokDiBagian;
    });
    kosong.hidden = ada > 0;
  }

  function buka() {
    kotak.hidden = false;
    cari.value = '';
    saring();
    cari.focus();
  }
  function tutup() { kotak.hidden = true; }

  tombol.onclick = buka;
  document.getElementById('panduan-tutup').onclick = tutup;
  cari.oninput = saring;
  // Klik di luar kotaknya menutup — kebiasaan yang dipakai dialog mana pun.
  kotak.addEventListener('mousedown', ev => { if (ev.target === kotak) tutup(); });

  const mengetik = (n) => n && (n.tagName === 'INPUT' || n.tagName === 'SELECT'
                                || n.tagName === 'TEXTAREA' || n.isContentEditable);
  window.addEventListener('keydown', ev => {
    if (!kotak.hidden) {
      if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); tutup(); }
      return;
    }
    // `?` dan F1 membuka panduan dari mana saja, kecuali saat sedang mengetik.
    if (mengetik(ev.target)) return;
    if (ev.key === '?' || ev.key === 'F1') { ev.preventDefault(); buka(); }
  }, true);
})();


/* Pilih rentang dengan Shift, dipakai SEMUA grid multi-pilih (grid dataset di
 * bawah, rincian job di job.js). Klik satu centang, lalu Shift+klik centang
 * lain: semua yang di antaranya ikut mengambil keadaan centang terakhir —
 * seperti memilih berkas di penjelajah file mana pun.
 *
 * Dipasang di 'click', BUKAN 'change'. `change` bukan MouseEvent, jadi
 * `shiftKey`-nya selalu undefined di sana — itulah kenapa versi lama yang
 * memakai `change` tidak pernah benar-benar memilih rentang. `click` pada
 * kotak centang berjalan SESUDAH keadaannya berpindah, jadi `k.checked` sudah
 * bernilai baru saat rentangnya disamakan. `saatUbah` dipanggil supaya bilah
 * aksi ikut menghitung ulang — mengubah `.checked` lewat skrip tidak memicu
 * 'change' pada kotak yang lain.
 */
// Pelacak Shift global — dilacak dari keydown/keyup, BUKAN dibaca dari
// peristiwa kotak centang. Dua sebab: 'change' tidak punya shiftKey sama
// sekali, dan pada ubin job kotaknya tersembunyi (0x0) sementara gambarnya
// yang jadi label — klik yang DITERUSKAN label ke kotak itu bisa kehilangan
// shiftKey di peramban sungguhan. Keadaan tombol Shift yang sebenarnya selalu
// benar apa pun jalannya.
(function () {
  if (window.__lacakShift) return;
  window.__lacakShift = true;
  window.__shiftDitekan = false;
  addEventListener('keydown', (e) => { if (e.key === 'Shift') window.__shiftDitekan = true; });
  addEventListener('keyup', (e) => { if (e.key === 'Shift') window.__shiftDitekan = false; });
  addEventListener('blur', () => { window.__shiftDitekan = false; });
})();

window.pilihRentang = function (wadah, sel, saatUbah) {
  let jangkar = -1;                     // indeks kotak terakhir yang berubah
  // Dipasang di 'change' (bukan 'click'): change terpicu SEKALI tiap kotak yang
  // benar-benar berganti — diklik langsung (grid) maupun lewat labelnya (ubin
  // job) — dan `checked`-nya sudah final di situ. Rentang lalu disamakan ke
  // keadaan itu. Menyetel .checked lewat skrip TIDAK memicu change, jadi
  // saatUbah dipanggil sendiri supaya bilah aksi menghitung ulang seisi rentang.
  wadah.addEventListener('change', (ev) => {
    const k = ev.target;
    if (!k.matches || !k.matches(sel)) return;
    const semua = [...wadah.querySelectorAll(sel)];
    const idx = semua.indexOf(k);
    if (idx < 0) return;
    if (window.__shiftDitekan && jangkar >= 0 && jangkar !== idx && jangkar < semua.length) {
      for (let i = Math.min(idx, jangkar); i <= Math.max(idx, jangkar); i++) {
        semua[i].checked = k.checked;
      }
    }
    jangkar = idx;
    if (saatUbah) saatUbah();
  });
};


/* ============================================= kartu per baris grid Dataset
 * Preferensi tampilan MURNI di peramban (localStorage). Yang dipilih BUKAN
 * jumlah kolom yang dikunci, melainkan KERAPATAN: dari jumlah yang diinginkan
 * pada lebar grid SAAT INI dihitung lebar minimum kartu (--kartu-min), lalu
 * auto-fill (app.css) mengisi sebanyak yang muat.
 *
 * Kuncinya: --kartu-min disetel HANYA saat muat & saat pilihan diganti, TIDAK
 * pada resize/zoom. Justru itu yang membuat Ctrl +/- mengubah jumlah per baris
 * sendiri — lebar minimum kartu tetap, tampilan diperbesar berarti makin
 * sedikit yang muat satu baris (mis. 7 -> 5-6), dikecilkan makin banyak. */
/* Satu pelaksana untuk SEMUA kisi berkartu, bukan satu per halaman: kisi
   gambar (#grid), kisi klip Anotasi (#ak-grid) dan kisi klip Dataset
   (#akd-grid). Dulu hanya kisi gambar yang punya "Per baris"; kisi klip tidak,
   padahal keduanya kisi kartu persegi yang sama. Tiap kisi mengingat
   pilihannya sendiri (kunci localStorage terpisah) karena kerapatan yang enak
   untuk foto belum tentu enak untuk poster klip. */
(() => {
  const KISI = [
    { sel: 'kartu-kolom', grid: 'grid', gap: 18, kunci: 'labelapp_kartu_kolom' },
    { sel: 'ak-kartu-kolom', grid: 'ak-grid', gap: 10, kunci: 'labelapp_klip_kolom' },
    { sel: 'akd-kartu-kolom', grid: 'akd-grid', gap: 10, kunci: 'labelapp_klip_kolom' },
  ];
  const BAWAAN = '7';
  for (const k of KISI) {
    const sel = document.getElementById(k.sel);
    const grid = document.getElementById(k.grid);
    if (!sel || !grid) continue;
    const terapkan = (n) => {
      const w = grid.clientWidth || 0;
      // Lebar yang membuat PERSIS n kartu muat di lebar sekarang; floor supaya
      // n (bukan n-1) yang muat. Dipatok [72,260] agar tak jadi terlalu kecil
      // di layar sempit maupun terlalu besar.
      let min = w > 0 ? Math.floor((w - (n - 1) * k.gap) / n) : 128;
      min = Math.max(72, Math.min(260, min));
      grid.style.setProperty('--kartu-min', min + 'px');
    };
    let v = BAWAAN;
    try { v = localStorage.getItem(k.kunci) || BAWAAN; } catch (e) { /* mode privat */ }
    if (![...sel.options].some((o) => o.value === v)) v = BAWAAN;
    sel.value = v;
    terapkan(parseInt(v, 10));
    sel.addEventListener('change', () => {
      terapkan(parseInt(sel.value, 10));
      try { localStorage.setItem(k.kunci, sel.value); } catch (e) { /* abai */ }
    });
  }
})();


/* ==================================================== pilih borongan di grid
 * Memilih beberapa gambar lalu mengembalikannya ke antrean kerja. Gunanya
 * validasi menyeluruh: kalau saat memeriksa dataset ternyata ada yang salah
 * label, gambarnya dikeluarkan dari dataset dan kembali ke kolom "Belum
 * ditugaskan" supaya ada yang membetulkannya.
 *
 * Anotasinya TIDAK dihapus. Yang berubah cuma keanggotaan dataset, dan itu
 * bisa dibatalkan dengan memasukkannya kembali.
 */
(() => {
  const bar = document.getElementById('pilih-bar');
  const grid = document.getElementById('grid');
  if (!bar || !grid) return;

  const kotak = () => [...grid.querySelectorAll('.kp-in')];
  const dipilih = () => kotak().filter((k) => k.checked);

  function segarkan() {
    const n = dipilih().length;
    document.getElementById('pb-n').textContent = n;
    bar.hidden = n === 0;
    // Kartu terpilih ditandai supaya terlihat saat digulir jauh dari bilahnya.
    kotak().forEach((k) => k.closest('.card')
      .classList.toggle('kartu-terpilih', k.checked));
  }

  // pilihRentang mendengarkan 'change' pada grid: tiap centang yang berubah
  // (klik tunggal maupun rentang Shift) memanggil segarkan. Tombol "Pilih
  // semua/Bersihkan" di bawah memanggil segarkan sendiri karena menyetel
  // .checked lewat skrip tidak memicu change.
  pilihRentang(grid, '.kp-in', segarkan);

  document.getElementById('pb-semua').onclick = () => {
    kotak().forEach((k) => { k.checked = true; });
    segarkan();
  };
  document.getElementById('pb-bersih').onclick = () => {
    kotak().forEach((k) => { k.checked = false; });
    terakhir = null;
    segarkan();
  };

  document.getElementById('pb-kembalikan').onclick = async (ev) => {
    const pilih = dipilih();
    if (!pilih.length) return;
    const tombol = ev.currentTarget;
    if (!confirm(
        T('%(a1)s gambar dikeluarkan dari dataset.\n\n', {a1: pilih.length})
        + T('Anotasinya TIDAK dihapus dan penugasannya TIDAK dilepas: gambarnya ')
        + T('tetap di batch dan pelabelnya, kembali terhitung "siap ke dataset", ')
        + T('dan bisa dimasukkan lagi kapan saja.'))) return;
    tombol.disabled = true;
    const pr = Progres.mulai(
      T('Mengembalikan %(a1)s gambar ke Anotasi', {a1: pilih.length}), { di: grid })
      .taktentu('menyimpan');
    let j;
    try {
      j = await fetch('/api/tugas/dataset', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        // lepas_tugas:false, sama dengan halaman job.
        //
        // Dulu halaman ini melepas penugasannya juga, dan itu punya dua akibat
        // yang baru terlihat saat dipakai. Gambarnya jatuh ke "Belum
        // ditugaskan" sehingga tak ada kartu yang menampungnya di "Dikerjakan";
        // dan job yang jadi KOSONG kehilangan namanya, sebab judul kartu
        // diturunkan dari nama batch gambar yang sedang dimilikinya. Terukur
        // pada data dev, job tanpa judul tersimpan: 'Folder sesi-pagi' dengan
        // 40 gambar berubah jadi 'Dibagi 2026-08-31' dengan 0 gambar, dan
        // kolom Belum ditugaskan naik dari 111 ke 151.
        body: JSON.stringify({ gambar: pilih.map((k) => k.dataset.path),
                               keluarkan: true, lepas_tugas: false }),
      }).then((r) => r.json());
    } catch (e) {
      pr.gagal(T('Gagal menghubungi server'));
      tombol.disabled = false;
      return;
    }
    if (!j || !j.ok) {
      pr.gagal((j && j.error) || T('gagal'));
      tombol.disabled = false;
      return;
    }
    pr.selesai(T('%(a1)s gambar keluar dari dataset, kembali siap ke dataset', {a1: j.dikeluarkan})
               + (j.ditolak ? ` · ${j.ditolak}${T(' bukan jatah sendiri')}` : ''));
    setTimeout(() => location.reload(), 900);
  };

  segarkan();
})();

/* Toolbar saringan di HP: tombol "Filter" melipat/membuka kontrol sekunder
   (keadaan/kelas/tag/bagian/urut/unduh). Tombolnya cuma terlihat di layar
   sempit (CSS .saring-lipat), jadi di desktop blok ini tak berpengaruh -- barnya
   tak pernah memakai kelas .terbuka di sana. Pola mobile baku: cari selalu
   tampil, saringan lain di balik satu tombol. */
(() => {
  // Semua toolbar yang punya tombolnya, bukan cuma .bar-saring kisi gambar:
  // toolbar kisi klip (.akg-bar) memakai pola yang sama persis.
  for (const tombol of document.querySelectorAll('.saring-lipat')) {
    const bar = tombol.closest('.bar-saring, .akg-bar');
    if (!bar) continue;
    tombol.addEventListener('click', () => {
      const buka = !bar.classList.contains('terbuka');
      bar.classList.toggle('terbuka', buka);
      tombol.setAttribute('aria-expanded', String(buka));
    });
  }
})();
