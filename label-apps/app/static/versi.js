/*
 * Halaman Versi: daftar versi + wizard enam langkah.
 *
 * Wizardnya bekerja pada SATU objek `resep` yang dikirim utuh ke server saat
 * Buat ditekan. Tidak ada keadaan yang disimpan di server di tengah jalan —
 * menutup wizard membuang seluruhnya, dan itu memang yang diinginkan: separuh
 * resep yang tertinggal di server adalah hal yang tidak ada yang bisa
 * membersihkannya.
 */
(() => {
  const el = (id) => document.getElementById(id);
  const isi = el('vs-isi');
  if (!isi) return;
  const ds = isi.dataset.ds || '';
  // Tombol hapus hanya untuk yang boleh mengelola. Templat sudah
  // menyembunyikan wizardnya untuk yang lain; ini mengikuti penanda
  // yang sama supaya tidak ada dua sumber kebenaran.
  const BOLEH = !!document.getElementById('wz');

  // ------------------------------------------------- daftar versi & detail
  const detail = el('vs-detail');
  const cincin = [...document.querySelectorAll('.vs-ring')];

  const mb = (b) => (b / 1073741824 >= 1
    ? (b / 1073741824).toFixed(1) + ' GB'
    : Math.round(b / 1048576) + ' MB');

  async function bukaVersi(n) {
    cincin.forEach((c) => c.toggleAttribute('data-on', c.dataset.nomor === String(n)));
    if (!detail) return;
    detail.innerHTML = '<div class="vs-detail-muat">' + T('memuat…') + '</div>';
    const r = await fetch(`/api/versi/isi?nomor=${n}`).then((x) => x.json())
      .catch(() => null);
    if (!r || !r.ok) {
      detail.innerHTML = `<div class="vs-detail-muat">${(r && r.error) || T('gagal memuat')}</div>`;
      return;
    }
    // Kegagalan menggambar TIDAK boleh menyisakan "memuat…" yang menetap.
    // Itu yang terjadi selama ini: satu ReferenceError di dalam template
    // membuat panelnya menggantung tanpa batas, dan dari layar ia terbaca
    // sebagai server yang lambat — bukan sebagai kekeliruan yang harus
    // diperbaiki. Kalau gagal, katakan gagal.
    try {
      gambarDetail(r.versi, r.isi || {}, r.rasio_banding || null);
    } catch (e) {
      detail.innerHTML = T('<div class="vs-detail-muat">gagal menggambar ')
        + T('rincian versi ini. Muat ulang halaman; kalau tetap begini, ')
        + T('sebutkan pesan ini: ') + (e && e.message ? e.message : e) + '</div>';
      throw e;          // tetap masuk konsol, supaya bisa dilacak
    }
  }

  // Warna kelas: rumus yang SAMA dengan kanvas (label.js) dan thumbnail
  // (render.py cls_color). Disalin, bukan diimpor, karena halaman ini tidak
  // memuat label.js — dan yang penting bukan berbagi kode melainkan berbagi
  // HASIL: satu kelas harus berwarna sama di kanvas, di grid, dan di sini.
  // Kalau berbeda, warna berhenti jadi penanda dan jadi hiasan.
  function hashKode(s) {
    let h = 0;
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
    return Math.abs(h);
  }
  // Palet SAMA PERSIS dengan PALET di render.py & label.js, dan warna pilihan
  // projek (data-kelas-warna) diutamakan — supaya satu kelas berwarna identik
  // di sini, di kanvas, dan di grid.
  const PALET = [
    '#e6194b', '#3cb44b', '#4363d8', '#f58231', '#911eb4', '#008080',
    '#f032e6', '#9a6324', '#808000', '#e67e22', '#2980b9', '#c0392b',
    '#16a085', '#8e44ad', '#d35400', '#27ae60', '#2c3e50', '#e84393',
    '#00a8cc', '#f1c40f', '#6ab04c', '#eb4d4b', '#686de0', '#30336b',
  ];
  let KELAS_WARNA = {};
  try { KELAS_WARNA = JSON.parse(isi.dataset.kelasWarna || '{}') || {}; }
  catch (e) { KELAS_WARNA = {}; }
  const warnaKelas = (label) => {
    const s = String(label);
    const o = KELAS_WARNA[s];
    if (/^#?[0-9a-fA-F]{6}$/.test(String(o || ''))) return o[0] === '#' ? o : '#' + o;
    return PALET[hashKode(s) % PALET.length];
  };

  // Satu angka desimal, format Indonesia. Tanpa ini panelnya menulis "1.203"
  // dan "48.7%" berdampingan: titik yang sama berarti ribuan di satu tempat
  // dan desimal di sebelahnya.
  const desimal = (x) => x.toLocaleString(LOCALE, {minimumFractionDigits: 1,
                                                 maximumFractionDigits: 1});

  /**
   * Objek per kelas sebagai bagan batang.
   *
   * Yang benar-benar ditanyakan orang saat melihat daftar ini bukan "berapa
   * botol", melainkan "dataset saya timpang tidak?" — karena itulah yang
   * menentukan model belajar dengan adil atau tidak. Deretan angka menjawab
   * pertanyaan pertama dan diam soal yang kedua: 12.031 lawan 1.204 harus
   * dibaca dua kali dan dibagi di kepala sebelum ketimpangannya terasa.
   *
   * Karena itu ada tiga hal di sini, bukan cuma batang yang lebih cantik:
   *   - panjang batang, supaya perbandingannya terbaca tanpa membaca angka;
   *   - persentase di samping jumlah, karena "berapa bagian dari seluruhnya"
   *     itulah yang menentukan;
   *   - rasio timpang (terbanyak : tersedikit) sebagai satu angka ringkas.
   *
   * Sampel negatif dipisah di bawah garis: ia bukan kelas, dan menaruhnya
   * dalam deret yang sama membuat persentase seluruh kelas ikut salah.
   */
  function baganKelas(kelas, negatif) {
    const total = kelas.reduce((a, [, c]) => a + c, 0);
    const maks = kelas[0][1];
    const min = kelas[kelas.length - 1][1];
    const rasio = min > 0 ? maks / min : 0;
    // Ambangnya sengaja longgar. Yang mau ditandai ketimpangan yang benar-
    // benar mengubah hasil latihan, bukan selisih wajar antarkelas.
    const timpang = kelas.length > 1 && rasio >= 3;
    const baris = kelas.map(([n, c]) => {
      const persen = total ? (c / total * 100) : 0;
      return `<div class="vk-baris" title="${n}: ${T('%(jumlah)s objek', {jumlah: c.toLocaleString(BAHASA === 'en' ? 'en' : 'id')})} (${desimal(persen)}%)">
        <span class="vk-nama"><i style="background:${warnaKelas(n)}"></i>${n}</span>
        <span class="vk-bar"><i style="width:${(c / maks * 100).toFixed(1)}%;
          background:${warnaKelas(n)}"></i></span>
        <b class="vk-n">${c.toLocaleString(LOCALE)}</b>
        <em class="vk-persen">${desimal(persen)}%</em>
      </div>`;
    }).join('');
    const kaki = negatif
      ? `<div class="vk-baris vk-negatif" title="${T('Gambar tanpa objek, sampel negatif yang disengaja')}">
           <span class="vk-nama"><i class="vk-kosong"></i>${T('sampel negatif')}</span>
           <span class="vk-bar"></span>
           <b class="vk-n">${negatif.toLocaleString(LOCALE)}</b>
           <em class="vk-persen">${T('gambar')}</em>
         </div>`
      : '';
    return `<div class="vs-bagian">
      <h4>${T('Objek per kelas')}
        <span class="vk-total">${T('%(a1)s objek · %(a2)s kelas', {a1: total.toLocaleString(LOCALE), a2: kelas.length})}</span>
      </h4>
      <div class="vk-bagan">${baris}${kaki}</div>
      ${kelas.length > 1 ? `<p class="vk-rasio${timpang ? ' vk-timpang' : ''}">
        ${T('Terbanyak')} <b>${kelas[0][0]}</b> ${T('berbanding tersedikit')}
        <b>${kelas[kelas.length - 1][0]}</b> =
        <b>${desimal(rasio)}&times;</b>${timpang
          ? T(', cukup timpang. "Seimbangkan jumlah kelas" di langkah 5 memperkecil selisih ini.')
          : T(', cukup seimbang.')}</p>` : ''}
    </div>`;
  }

  function gambarDetail(v, isi, banding) {
    // Ringkasan hasil pembuatan versi. HARUS lewat `v`: sebagai `hasil` polos
    // ia bukan variabel yang ada di mana pun, dan JavaScript menjawab itu
    // dengan ReferenceError di tengah menyusun template — sehingga baris
    // `detail.innerHTML = ...` di bawah tidak pernah tercapai dan panelnya
    // menetap di "memuat…" selamanya, tanpa satu pun pesan.
    const hasil = v.hasil || {};
    const j = isi.jumlah || v.jumlah || {};
    const tot = (j.train || 0) + (j.valid || 0) + (j.test || 0);
    // Jumlah HASIL, dipisah dari jumlah sumber. Keduanya ditampilkan supaya
    // selisih yang disebabkan augmentasi tidak lagi dipakai menerangkan
    // selisih pada angka sumber, yang augmentasi tidak menyentuhnya.
    const hj = hasil.jumlah || {};
    const bandingTeks = ['train', 'valid', 'test'].map((k) => (tot
      ? (100 * (j[k] || 0) / tot).toFixed(1).replace('.', ',') : '0,0')).join(' / ')
      + '%';
    const resep = v.resep || {};
    const rs = ((resep.pra || {}).resize) || {};
    const punyaHasil = !!(isi.contoh && isi.contoh.length);

    // Versi yang berkas hasilnya tidak lengkap. Disebut terang-terangan:
    // tanpa data.yaml versi ini tidak bisa dipakai melatih, dan orang yang
    // tidak diberi tahu akan mencarinya di halaman Training sampai menyerah.
    const rusak = isi.rusak
      ? `<div class="vs-rusak"><b>${T('Hasil versi ini tidak lengkap.')}</b>
           ${T('Berkas penyertanya (data.yaml) tidak ada, jadi versi ini tidak bisa dipilih sebagai sumber di halaman Training dan contoh gambarnya tidak bisa ditampilkan. Pembagian train/valid/test di bawah tetap tercatat. Buat ulang versinya untuk memakainya.')}</div>`
      : '';

    // Deretan contoh: hanya untuk versi yang benar-benar punya berkas hasil.
    // Versi lama cuma membekukan pembagian, jadi tidak ada gambar hasil untuk
    // ditunjukkan — dan deretan kosong yang selalu ada lebih membingungkan
    // daripada tidak ada deretan sama sekali.
    const contoh = punyaHasil
      ? `<div class="vs-bagian"><h4>${T('%(a1)s contoh dari %(a2)s gambar', {a1: (isi.contoh.length), a2: tot})}
           <a class="vs-buka-hasil" href="/versi/hasil?nomor=${v.nomor}">${T('Buka hasil augmentasi &rarr;')}</a></h4>
           <div class="vs-strip">` +
        isi.contoh.map((n) =>
          `<img loading="lazy" src="/versi/gambar?nomor=${v.nomor}` +
          `&nama=${encodeURIComponent(n)}&s=200" alt="">`).join('') +
        '</div></div>'
      : '';

    const kelas = Object.entries(isi.per_kelas || {})
      .sort((a, b) => b[1] - a[1]);
    const barisKelas = kelas.length ? baganKelas(kelas, isi.negatif || 0) : '';

    // Resep yang disimpan hanya memuat yang DITIMPA pemakai; yang tidak
    // disebut memakai bawaan katalog dan tetap berjalan. Menampilkan isi
    // resep apa adanya karena itu membuat versi yang menjalankan 16 transform
    // tertulis "-". Yang ditampilkan harus yang BERJALAN.
    const langkah = (tahap) => {
      const d = resep[tahap] || {};
      const kat = (katalog && katalog[tahap]) || {};
      const nyala = Object.keys(kat).filter((k) => (
        d[k] !== undefined ? d[k].aktif !== false : kat[k].bawaan_aktif));
      if (nyala.length) return nyala.map((k) => kat[k].nama).join(', ');
      // Katalog belum sempat dimuat: tampilkan apa adanya daripada berbohong.
      const eks = Object.keys(d).filter((k) => d[k] && d[k].aktif !== false);
      return eks.length ? eks.join(', ') : '-';
    };

    detail.innerHTML = `
      <div class="vs-detail-atas">
        <b class="vs-nomor">v${v.nomor}</b>
        <span class="vs-detail-judul">${v.dibuat}</span>
        <span class="halus">${T('oleh')} ${v.oleh}</span>
        <span class="spacer"></span>
        ${BOLEH ? `<button class="chip vs-hapus" type="button" data-nomor="${v.nomor}">${T('Hapus')}</button>` : ''}
      </div>
      ${v.catatan ? `<p class="an-catatan">${v.catatan}</p>` : ''}

      <div class="vs-bagian"><h4>${T('Unduh')}</h4>
        <div class="vs-unduh">
          <a class="chip" href="/ekspor?nomor=${v.nomor}&format=yolo-seg">${T('YOLO-seg')}</a>
          <a class="chip" href="/ekspor?nomor=${v.nomor}&format=yolo">YOLO</a>
          <a class="chip" href="/ekspor?nomor=${v.nomor}&format=coco">COCO</a>
          <a class="chip" href="/ekspor?nomor=${v.nomor}&format=voc">VOC</a>
          <a class="chip" href="/ekspor?nomor=${v.nomor}&format=createml">CreateML</a>
          <a class="chip" href="/ekspor?nomor=${v.nomor}&format=yolo-seg&gambar=0">${T('label saja')}</a>
        </div>
      </div>

      <div class="vs-bagian"><h4>${T('Pembagian')}</h4>
        <div class="vs-split">
          <div class="vs-kotak vs-k-train"><span>TRAIN</span><b>${(j.train || 0).toLocaleString(LOCALE)}</b>
            <em>${tot ? Math.round((j.train || 0) / tot * 100) : 0}%</em></div>
          <div class="vs-kotak vs-k-valid"><span>VALID</span><b>${(j.valid || 0).toLocaleString(LOCALE)}</b>
            <em>${tot ? Math.round((j.valid || 0) / tot * 100) : 0}%</em></div>
          <div class="vs-kotak vs-k-test"><span>TEST</span><b>${(j.test || 0).toLocaleString(LOCALE)}</b>
            <em>${tot ? Math.round((j.test || 0) / tot * 100) : 0}%</em></div>
        </div>
        <p class="halus">${T('Angka di atas jumlah gambar SUMBER, bukan jumlah hasil augmentasi. Rasio yang diminta')}
          <b>${(v.rasio || '').replace(/,/g, ' / ')}</b>${T(', yang terjadi')}
          <b>${bandingTeks}</b>.${banding && banding.pesan
            ? ` <span class="split-warn">${banding.pesan}</span>` : ''}</p>
        ${hj.train || hj.valid || hj.test ? `<p class="halus">${T('Sesudah preprocessing dan augmentasi: train %(a1)s, valid %(a2)s, test %(a3)s. Augmentasi hanya menyentuh train, jadi selisih di baris ini memang wajar. Selisih di baris atasnya tidak wajar, dan sebabnya disebut di situ.', {a1: (hj.train || 0).toLocaleString(LOCALE), a2: (hj.valid || 0).toLocaleString(LOCALE), a3: (hj.test || 0).toLocaleString(LOCALE)})}</p>` : ''}
        <p class="halus">${v.berencana
          ? T('Dibelah dengan pemeriksaan isi gambar (anti-bocor): foto yang sama tidak berada di train sekaligus di valid.')
          : T('Dibelah cepat berdasarkan nama berkas; isi gambarnya tidak diperiksa.')}</p>
      </div>

      ${rusak}
      ${contoh}
      ${barisKelas}

      <div class="vs-bagian"><h4>${T('Resep')}</h4>
        <div class="vs-tinjau">
          <div><span>${T('Preprocessing')}</span><b>${langkah('pra')}</b></div>
          <div><span>${T('Augmentasi')}</span><b>${langkah('aug')}</b></div>
          <div><span>${T('Salinan per gambar')}</span><b>${(resep.volume || {}).per_gambar ?? '-'}</b></div>
          <div><span>${T('Ukuran')}</span><b>${punyaHasil ? `${rs.lebar || 640}×${rs.tinggi || 640}` : '-'}</b></div>
          <div><span>${T('Rasio diminta')}</span><b>${v.rasio || '-'}</b></div>
          ${hasil.jenis ? `<div><span>${T('Format anotasi')}</span><b>${
            ({kotak: T('Kotak (deteksi)'), poligon: T('Poligon (segmentasi)'),
              campuran: T('Campuran (mask + kotak)'), kerangka: T('Kerangka (pose)')}
             [hasil.jenis]) || T('Poligon (segmentasi)')
          }</b></div>` : ''}
          ${isi.byte ? `<div><span>${T('Ukuran di disk')}</span><b>${mb(isi.byte)}</b></div>` : ''}
        </div>
        ${hasil.dipulangkan ? `<p class="vs-pulang"><b>${T('%(a1)s gambar', {a1: hasil.dipulangkan})}</b> ${T('tidak ikut ke versi ini: bentuknya tidak bisa jadi mask di dataset poligon. Semuanya sudah dikembalikan ke kolom')} <b>${T('Belum ditugaskan')}</b> ${T('di halaman Anotasi supaya ada yang membetulkannya. Anotasinya tidak dihapus; yang berubah hanya keanggotaan dataset.')}</p>` : ''}
      </div>`;

    const h = detail.querySelector('.vs-hapus');
    if (h) h.onclick = () => hapus(h.dataset.nomor);
  }

  async function hapus(n) {
    if (!confirm(T('Hapus versi v%(a1)s? Berkas hasilnya ikut terhapus permanen.', {a1: n}))) return;
    const r = await fetch(`/api/versi/hapus?nomor=${n}`, { method: 'POST' })
      .then((x) => x.json()).catch(() => ({ ok: false }));
    if (r.ok) location.reload();
    else alert(r.error || T('gagal menghapus'));
  }

  cincin.forEach((c) => { c.onclick = () => bukaVersi(c.dataset.nomor); });
  if (cincin.length) {
    // Katalog dibutuhkan panel detail untuk menerjemahkan resep jadi nama
    // langkah, jadi ia dimuat di sini juga — bukan hanya saat wizard dibuka.
    fetch('/api/versi/katalog').then((r) => r.json()).then((k) => {
      if (k && k.ok) katalog = k;
      bukaVersi(cincin[0].dataset.nomor);
    }).catch(() => bukaVersi(cincin[0].dataset.nomor));
  }

  const wz = el('wz');
  if (!wz) return;                       // bukan pemilik projek

  // ------------------------------------------------------------- keadaan
  // buang_bantalan: bawaan KATALOGnya mati, tetapi versi BARU menyalakannya.
  // Dua kebutuhan yang bertabrakan diselesaikan di dua tempat yang berbeda.
  // Resep lama tidak menyimpan entri untuk operasi yang belum ada waktu itu,
  // dan terapkan_pra membaca operasi tanpa entri sebagai "ikut bawaan
  // katalog" -- jadi bawaan katalog yang menyala akan diam-diam mengubah
  // hasil setiap versi lama yang dibangun ulang. Sebaliknya, 93-98% gambar
  // projek RVM memang berbantalan putih, jadi mati untuk versi baru berarti
  // perbaikannya tersembunyi di balik sakelar yang tak ada yang tahu harus
  // dicari. Menyalakannya DI SINI memberi keduanya: versi lama tak tersentuh,
  // versi baru dapat perbaikannya, dan ia tampil di daftar Langkah 4 berlabel
  // "ditambahkan" sehingga bisa dimatikan kalau memang tak diinginkan.
  const resep = { pra: { buang_bantalan: { aktif: true } },
                  aug: {}, fase: {}, volume: { per_gambar: 1, aug_negatif: true },
                  warna: { mode: 'bentuk' }, format: '' };
  let katalog = null;
  let sumber = null;                     // hasil /api/versi/estimasi terakhir

  // ------------------------------------------------------------- langkah
  function buka(n) {
    wz.querySelectorAll('.wz-item').forEach((li) => {
      li.toggleAttribute('data-buka', Number(li.dataset.langkah) === n);
      li.toggleAttribute('data-lewat', Number(li.dataset.langkah) < n);
    });
    if (n === 2) muatKelas();
    if (n === 6) hitungPerkiraan();
  }
  /* Mode warna. Begitu dipilih, operasi penggeser rona di daftar augmentasi
     ditandai mati — bukan sekadar diabaikan diam-diam di server. Orang harus
     melihat apa yang berubah karena pilihannya, bukan menemukannya nanti di
     dataset yang sudah jadi. */
  const OP_RONA = ['hue_sat', 'blackbody', 'iluminan', 'color_jitter',
                   'grayscale', 'saturasi'];
  // Flip (cermin) ikut dimatikan di mode yang bergantung warna/desain: produk
  // dikenali dari kemasannya, dan flip mencerminkan teks/logo jadi orientasi
  // yang tak pernah ada. Backend menegakkannya juga (mode_warna.OP_FLIP); di
  // sini supaya daftar aug ikut mencerminkannya. Rotasi TIDAK ikut.
  const OP_FLIP = ['flip_h', 'flip_v'];
  function terapkanModeWarna(gambarUlang = true) {
    const dipilih = wz.querySelector('input[name="wz-warna"]:checked');
    const m = dipilih ? dipilih.value : 'bentuk';
    const kunciRona = (m === 'warna' || m === 'color-gated');
    const berubah = (resep.warna || {}).mode !== m;
    resep.warna = { mode: m };
    // Gerbang warna: sertakan tingkat ketat, dan tampilkan pilihannya.
    const gbox = document.getElementById('wz-gerbang');
    if (gbox) gbox.hidden = (m !== 'color-gated');
    if (m === 'color-gated') {
      const rk = wz.querySelector('input[name="wz-ketat"]:checked');
      resep.warna.ketat = rk ? rk.value : 'sedang';
    }

    /* Saklarnya BENAR-BENAR disetel, bukan sekadar ditandai.
       Versi pertama cuma menambahkan penanda visual pada barisnya, dan itu
       tidak berpengaruh apa pun: operasi yang mati memang TIDAK dirender
       sama sekali di daftar ini, jadi penandanya tidak pernah mengenai apa-
       apa. Akibatnya pilihan mode terlihat "sudah jalan" padahal resep yang
       dikirim tetap membawa keenam operasi penggeser rona dalam keadaan
       menyala.

       Keenamnya DIMILIKI mode ini: memilih "warna" mematikannya, memilih
       "bentuk" mengembalikannya ke bawaan katalog. Menyerahkannya setengah-
       setengah ke orang berarti membuka kombinasi yang tidak konsisten —
       mode warna dengan hue_sat menyala menghasilkan dataset yang labelnya
       diam-diam salah. */
    if (berubah) {
      OP_RONA.concat(OP_FLIP).forEach((oid) => {
        if (!katalog || !katalog.aug || !katalog.aug[oid]) return;
        if (kunciRona) {
          resep.aug[oid] = { ...(resep.aug[oid] || {}), aktif: false };
        } else {
          delete resep.aug[oid];          // kembali ke bawaan katalog
        }
      });
      if (gambarUlang && katalog) gambarOperasi();
    }

    const ket = document.getElementById('wz-mode-ket');
    if (ket) {
      if (m === 'color-gated') {
        ket.textContent = OP_RONA.length + T(' langkah pengubah warna dimatikan ')
          + T('untuk produk asli, dan flip (cermin) ikut dimatikan (rotasi tetap). ')
          + T('Sistem juga akan membuat salinan berwarna salah ')
          + T('sebagai contoh yang ditolak. Warnanya diukur otomatis dari kotak ')
          + T('anotasi tiap kelas, tidak perlu disetel manual.');
      } else if (m === 'warna') {
        ket.textContent = OP_RONA.length + T(' langkah pengubah warna dimatikan di ')
          + T('daftar bawah, dan flip (cermin) juga dimatikan supaya teks kemasan ')
          + T('tak tercermin. Rotasi tetap boleh. Saat melatih nanti, warna asli ')
          + T('dan flip-off juga dipertahankan.');
      } else {
        ket.textContent = OP_RONA.length + T(' langkah pengubah warna dinyalakan di ')
          + T('daftar bawah. Warna diacak lebar di sini dan juga saat melatih nanti.');
      }
    }
    jadwalPratinjauGerbang();
  }
  wz.querySelectorAll('input[name="wz-warna"]').forEach((r) => {
    // Menyetel mode warna langsung = menyimpang dari preset; lupakan preset
    // terpilih supaya penanda jatuh kembali ke tebakan dari mode.
    r.addEventListener('change', () => {
      presetDipilih = null; terapkanModeWarna();
      if (!el('op-dlg').hidden) gambarPopup();   // segarkan baris preset di popup
    });
  });
  // Tingkat ketat gerbang warna: cuma memperbarui resep, tak menyentuh daftar
  // operasi (modenya sudah 'color-gated').
  wz.querySelectorAll('input[name="wz-ketat"]').forEach((r) => {
    r.addEventListener('change', () => {
      if ((resep.warna || {}).mode === 'color-gated') {
        resep.warna.ketat = r.value;
        jadwalPratinjauGerbang();
      }
    });
  });
  // Format anotasi versi (kotak/poligon): perbarui resep + cek kompatibilitas.
  wz.querySelectorAll('input[name="wz-format"]').forEach((r) => {
    r.addEventListener('change', () => { resep.format = r.value; gambarBentuk(); });
  });

  /* Pratinjau gerbang warna: ukur warna diterima tiap kelas + contoh warna yang
     akan ditolak, supaya orang MEMERIKSA DULU bahwa warna salahnya beda dari
     produk asli — gerbang yang menabrak warna sah malah menurunkan akurasi.
     Dipanggil berjeda supaya tak menembak server tiap ketukan. */
  let _praTimer = null;
  function jadwalPratinjauGerbang() {
    clearTimeout(_praTimer);
    _praTimer = setTimeout(muatPratinjauGerbang, 350);
  }
  function chipWarna(c) {
    return `<span title="${c}" style="display:inline-block;width:22px;height:22px;`
      + `border-radius:5px;margin:2px;border:1px solid rgba(0,0,0,.25);`
      + `vertical-align:middle;background:${c}"></span>`;
  }
  async function muatPratinjauGerbang() {
    const box = el('wz-gerbang-pra');
    if (!box) return;
    if ((resep.warna || {}).mode !== 'color-gated') {
      box.hidden = true; box.innerHTML = ''; return;
    }
    box.hidden = false;
    box.innerHTML = T('<p class="halus">Mengukur warna dari anotasi…</p>');
    let r = null;
    try {
      // Payload RINGAN (cuma mode warna) supaya tak memanggil kumpulkanResep →
      // terapkanModeWarna → jadwal lagi (rekursi).
      const resp = await fetch('/api/versi/warna-band', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ resep: { warna: resep.warna } }) });
      r = await resp.json();
    } catch (e) { r = null; }
    if ((resep.warna || {}).mode !== 'color-gated') { box.hidden = true; return; }
    if (!r || !r.ok) { box.innerHTML = T('<p class="halus">Gagal mengukur warna.</p>'); return; }
    const judul = (t) => `<div style="font-weight:600;margin-top:8px;font-size:13px">${t}</div>`;
    const baris = (isi) => `<div style="margin:3px 0;display:flex;align-items:center;`
      + `gap:6px;flex-wrap:wrap">${isi}</div>`;
    let html = '';
    if (!r.cukup) {
      html += T('<p class="halus" style="color:#b45309">Warna produk belum terukur jelas ')
        + T('(objek pucat/putih) atau hampir semua warna sudah diterima. Contoh ')
        + T('warna-salah bisa sedikit atau tidak ada. Mode ini cocok untuk produk ')
        + T('yang warnanya tegas dan berbeda dari pesaing.</p>');
    }
    html += judul(T('Warna yang DITERIMA (diukur otomatis dari anotasi):'));
    for (const k of (r.kelas || [])) {
      html += baris(`<span style="min-width:130px;font-size:12px">${k.nama}</span>`
        + ((k.rona || []).map(chipWarna).join('') || '<span class="halus">' + T('pucat, tak terukur') + '</span>'));
    }
    html += judul(T('Contoh warna yang akan DITOLAK (jadi contoh negatif):'));
    html += baris((r.salah || []).map(chipWarna).join('') || T('<span class="halus">tidak ada</span>'));
    html += `<p class="halus" style="margin-top:6px">${T('Diukur dari %(a1)s gambar', {a1: r.contoh || 0})} `
      + T('contoh. Saat versi dibangun, warnanya diukur ulang dari SELURUH gambar.</p>');
    box.innerHTML = html;
  }

  /* Registry "jenis dataset/proyek". Tiap entri menyetel default yang masuk akal
     untuk use-case itu dalam SATU klik, dibahasakan awam. Menambah jenis baru =
     menambah SATU entri di sini; kartunya digambar otomatis dan membungkus
     sendiri — tak ada tombol yang di-hardcode di HTML, tak terbatas dua.
       warna  : mode warna ('bentuk' = warna diacak / 'warna' = warna dijaga)
       off    : operasi augmentasi non-warna yang dimatikan
       resize : ukuran preprocessing {mode, lebar, tinggi}
     Hanya menggerakkan mekanisme resep yang sudah ada -> server tak perlu tahu;
     SmartBin = bawaan lama, jalur RVM tak berubah. */
  const PRESET_DETEKSI = [
    { id: 'smartbin', nama: 'SmartBin', sub: T('botol · kaleng · tetra'),
      jelas: T('Warna diacak kuat supaya model belajar BENTUK, bukan warna. ')
           + T('Cocok untuk benda yang bentuknya sama walau warnanya beda. ')
           + T('Ukuran 640×640, memakai latar ruang detektor RVM.'),
      warna: 'bentuk', off: ['flip_h', 'flip_v'],
      // Objek RVM jatuh dengan orientasi apa pun dan sudut kamera berpindah,
      // jadi rotasi penuh (sampai 180 derajat) supaya sudut tak terlalu
      // berpengaruh. Flip dimatikan sesuai permintaan.
      aug: { rotasi: { aktif: true, derajat: 180 } },
      resize: { mode: 'fit', lebar: 640, tinggi: 640 },
      // RVM: pakai pelat latar bawaan + fase crop/zoom & balans ukuran (perilaku lama).
      latarRvm: true, fase: { crop_zoom: true, balans_skala: true } },
    { id: 'basket', nama: T('Basket / olahraga'), sub: T('pemain · bola · lapangan'),
      jelas: T('Warna tiap tim DIJAGA supaya bisa dibedakan, tanpa bayangan yang ')
           + T('menutupi pemain, tak dibalik atas-bawah, dan TANPA latar ruang RVM. ')
           + T('Frame video 16:9 (1280×720); blur/pecah dibiarkan karena crop 1 ')
           + T('frame kadang jelek.'),
      warna: 'warna', off: ['flip_h', 'flip_v', 'bayangan'],
      // Terang dan derau dipertahankan di angka LAMA secara eksplisit.
      // Bawaan katalog dipersempit mengikuti ragam terang yang terukur di
      // ruang detektor RVM (olah._PAR_AUG), dan pengukuran itu tidak berlaku
      // untuk lapangan: cahaya siang, lampu stadion, dan frame video punya
      // ragam sendiri yang belum pernah diukur. Mempersempitnya ikut-ikutan
      // sama tak berdasarnya dengan melebarkannya ikut-ikutan.
      aug: { terang_kontras: { terang_min: -0.45, terang_maks: 0.35 },
             derau_gauss: { maks: 0.10 } },
      resize: { mode: 'regang', lebar: 1280, tinggi: 720 },
      // NON-RVM: jangan pakai pelat RVM bawaan; matikan fase yang menempel objek
      // ke pelat (crop/zoom, balans ukuran) karena itu teknik khas ruang RVM.
      latarRvm: false, fase: { crop_zoom: false, balans_skala: false } },
  ];
  // Peta id-fase -> id checkbox di langkah 5 (kumpulkanResep membangun ulang
  // resep.fase dari checkbox ini, jadi preset HARUS menyetel checkboxnya).
  const FASE_CB = { crop_zoom: 'wz-f-crop', balans_skala: 'wz-f-skala',
                    balans_kelas: 'wz-f-kelas', porsi_negatif: 'wz-f-neg' };
  // Semua operasi yang PERNAH dimatikan preset mana pun — direset tiap pindah
  // preset supaya tak ada sisa dari pilihan sebelumnya.
  const OP_OFF_SEMUA = [...new Set(PRESET_DETEKSI.flatMap((p) => p.off))];
  let presetDipilih = null;

  function terapkanPresetDeteksi(id) {
    const p = PRESET_DETEKSI.find((x) => x.id === id);
    if (!p) return;
    presetDipilih = id;
    // 1) mode warna -> nyala/matikan 6 operasi warna lewat mekanisme yang ada.
    const r = wz.querySelector(`input[name="wz-warna"][value="${p.warna}"]`);
    if (r) r.checked = true;
    resep.warna = { mode: '__paksa__' };        // paksa terapkanModeWarna anggap berubah
    terapkanModeWarna(false);
    // 2) operasi non-warna yang dimatikan preset ini (reset semua kandidat dulu).
    OP_OFF_SEMUA.forEach((oid) => {
      if (!(katalog && katalog.aug && katalog.aug[oid])) return;
      if (p.off.includes(oid)) resep.aug[oid] = { ...(resep.aug[oid] || {}), aktif: false };
      else delete resep.aug[oid];
    });
    // 2b) Parameter op yang disetel preset (mis. sudut rotasi penuh untuk RVM
    // supaya tahan pergeseran sudut kamera). Digabung di atas bawaan katalog.
    Object.entries(p.aug || {}).forEach(([oid, par]) => {
      if (!(katalog && katalog.aug && katalog.aug[oid])) return;
      resep.aug[oid] = { ...(resep.aug[oid] || {}), ...par };
    });
    // 3) ukuran resize (preprocessing, langkah 4).
    if (p.resize) {
      resep.pra = resep.pra || {};
      resep.pra.resize = { ...(resep.pra.resize || {}), aktif: true, ...p.resize };
    }
    // 4) LATAR RVM: pelat ruang RVM bawaan HANYA untuk RVM. Non-RVM -> false,
    //    supaya latar ruang RVM tak menyusup ke dataset lewat fase crop/zoom.
    // Preset menyetel CHECKBOX-nya, bukan cuma resepnya: kumpulkanResep
    // membangun ulang resep.latar dari checkbox itu, jadi preset yang hanya
    // menyentuh resep akan tertimpa saat versinya dibuat.
    setLatar(p.latarRvm !== false);
    // 5) Fase pelat (crop/zoom, balans ukuran) = teknik ruang RVM. Setel LEWAT
    //    CHECKBOX langkah 5 karena kumpulkanResep membangun resep.fase dari situ.
    Object.entries(p.fase || {}).forEach(([oid, on]) => {
      const cb = el(FASE_CB[oid]);
      if (cb) cb.checked = !!on;
      resep.fase = resep.fase || {};
      resep.fase[oid] = { ...(resep.fase[oid] || {}), aktif: !!on };
    });
    gambarOperasi();
    // Popup (kalau terbuka) digambar ulang -> baris preset yang aktif tampil
    // nyala, lainnya mati (pilih-salah-satu).
    if (!el('op-dlg').hidden) gambarPopup();
  }

  wz.querySelectorAll('[data-lanjut]').forEach((b) => {
    b.onclick = () => buka(Number(b.closest('.wz-item').dataset.langkah) + 1);
  });
  wz.querySelectorAll('[data-mundur]').forEach((b) => {
    b.onclick = () => buka(Number(b.closest('.wz-item').dataset.langkah) - 1);
  });
  wz.querySelectorAll('.wz-ubah').forEach((b) => {
    b.onclick = () => buka(Number(b.closest('.wz-item').dataset.langkah));
  });

  el('vs-mulai').onclick = async () => {
    // Satu atribut menyembunyikan daftar versi, kotak kosong, dan tombolnya
    // sekaligus (lihat app.css). DOM-nya TIDAK dibongkar: Batal lalu masuk
    // lagi karena itu tidak menghapus satu pun isian yang sudah dipilih.
    isi.dataset.mode = 'wizard';
    wz.hidden = false;
    buka(1);
    if (!katalog) katalog = await fetch('/api/versi/katalog').then((r) => r.json());
    // Modenya diterapkan SEBELUM daftar digambar: kalau tidak, wizard yang
    // dibuka ulang dengan mode `warna` masih menampilkan keenam langkah
    // penggeser rona menyala, dan orang melihat daftar yang berselisih
    // dengan pilihannya sendiri.
    resep.warna = { mode: 'tidak-ada' };      // paksa dianggap berubah
    terapkanModeWarna(false);
    gambarOperasi();
    // Pemilih "jenis proyek" (SmartBin/Basket) kini digambar DI DALAM popup
    // "Atur formula" Preprocessing (gambarPopup), jadi tak perlu dirender di sini.
    await muatFilter();
    await muatRencana();
    await muatSumber();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };
  el('wz-tutup').onclick = () => {
    wz.hidden = true;
    delete isi.dataset.mode;
    window.scrollTo({ top: 0 });
  };

  // --------------------------------------------------- langkah 1: sumber
  async function muatSumber() {
    const r = await kirimResep('/api/versi/estimasi');
    if (!r || !r.ok) {
      el('wz-sumber').textContent = (r && r.error) || T('gagal membaca dataset');
      return;
    }
    sumber = r;
    el('wz-nama').value = 'v' + (r.nomor_berikut || (jumlahVersi() + 1));
    const buang = r.dibuang_saring || 0;
    const asli = r.n_sumber + buang;                 // total sebelum filter
    const frac = asli ? buang / asli : 0;
    // Ambang peringatan: filter yang membuang lebih dari 40% dataset hampir
    // pasti tak disengaja (mis. salah lepas centang batch besar). Diberitahu,
    // bukan diblokir — subset kecil yang disengaja tetap boleh.
    const banjir = frac > 0.4;
    el('wz-sumber').innerHTML =
      `<span><b>${r.n_sumber}</b> ${T('gambar')}</span>` +
      `<span><b>${r.objek_sumber}</b> ${T('objek')}</span>` +
      `<span><b>${r.kelas}</b> ${T('kelas')}</span>` +
      `<span><b>${r.negatif_sumber}</b> ${T('sampel negatif')}</span>` +
      (buang ? `<span class="wz-buang${banjir ? ' wz-buang-banyak' : ''}">`
        + T('−%(a1)s dibuang filter', {a1: buang}) + '</span>' : '');
    el('wz-r1').textContent = T('%(a1)s gambar · %(a2)s kelas',
      {a1: r.n_sumber, a2: r.kelas})
      + (buang ? T(' · −%(a1)s filter', {a1: buang}) : '');
    const ket = el('wz-filter-ket');
    ket.classList.toggle('wz-filter-awas', banjir);
    ket.textContent = !buang ? ''
      : banjir
        ? T('⚠ Filter membuang %(a1)s gambar (%(a2)s%), ', {a1: buang, a2: Math.round(frac * 100)})
          + T('dari %(a1)s jadi %(a2)s. Pastikan ini disengaja: versi yang ', {a1: asli, a2: r.n_sumber})
          + `${T('terlalu kecil bikin model lemah.')}`
        : T('%(a1)s gambar dibuang dari versi ini oleh filter ', {a1: buang})
          + T('(dataset sumber tetap utuh).');
    gambarSplit();
    muatKelas();
  }

  // Daftar batch & tag yang ada di isi dataset, untuk panel filter langkah 1.
  // Dipanggil sekali saat wizard dibuka; centang batch = ikut, centang tag =
  // dibuang. Tiap perubahan menghitung ulang perkiraan lewat muatSumber.
  async function muatFilter() {
    const r = await fetch('/api/versi/sumber').then((x) => x.json()).catch(() => null);
    if (!r || !r.ok) return;
    const batch = r.batch || {}, tag = r.tag || {};
    const nb = Object.keys(batch).length, nt = Object.keys(tag).length;
    // Panel selalu tampil: opsi "buang katalog" berlaku walau tak ada batch/tag.
    el('wz-filter').hidden = false;
    const kat = el('wz-buang-katalog');
    if (kat) kat.onchange = () => muatSumber();
    const esc = (s) => String(s).replace(/[&<>"]/g, (c) =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    el('wz-filter-batch').innerHTML = nb ? T('<b class="wz-filter-jdl">Batch (yang dicentang ikut)</b>')
      + Object.entries(batch).map(([b, n]) =>
        `<label class="wz-filter-baris"><input type="checkbox" class="wz-fb" checked
          data-batch="${esc(b)}"> ${esc(b)} <i>${n}</i></label>`).join('') : '';
    el('wz-filter-tag').innerHTML = nt ? T('<b class="wz-filter-jdl">Tag (yang dicentang dibuang)</b>')
      + Object.entries(tag).map(([t, n]) =>
        `<label class="wz-filter-baris"><input type="checkbox" class="wz-ft"
          data-tag="${esc(t)}"> ${esc(t)} <i>${n}</i></label>`).join('') : '';
    el('wz-filter').querySelectorAll('.wz-fb, .wz-ft').forEach((c) => {
      c.onchange = () => muatSumber();
    });
  }
  const jumlahVersi = () => document.querySelectorAll('.vs-kartu').length;

  // ---------------------------------------------------- langkah 3: split
  const rasioTeks = () =>
    `${el('wz-train').value},${el('wz-valid').value},${el('wz-test').value}`;

  // Cara membelah yang DIPILIH orang. Sebelumnya nilai radio ini tidak pernah
  // dibaca siapa pun: yang menentukan hanyalah ada atau tidaknya rencana di
  // sesi, sehingga memilih "Anti-bocor" tanpa menjalankan splittingnya tetap
  // menghasilkan pembagian berdasarkan nama berkas -- tanpa peringatan.
  const belahMode = () => (document.querySelector(
    'input[name="wz-belah"]:checked') || {}).value || 'cepat';

  // Rencana anti-bocor hidup di SESI SERVER, bukan di halaman ini. Tiga
  // keadaan yang harus dibedakan, dan dulu ketiganya tampak sama:
  //   1. belum pernah dijalankan      -> harus dijalankan
  //   2. ada dan cocok                -> boleh lanjut
  //   3. ada tetapi sudah tidak sah   -> harus dijalankan ulang, dan orang
  //      berhak tahu kenapa
  let adaRencana = false;
  let rencanaRasio = null;     // rasio yang memesan rencana itu
  let rencanaBaru = 0;         // gambar yang belum tercakup petanya

  // Dinormalkan supaya 80/10/10 dan 8/1/1 dihitung sama: yang menentukan
  // rasionya, bukan satuan yang dipakai orang mengetiknya.
  function rasioNorm(a) {
    const t = a.reduce((x, y) => x + y, 0);
    return t ? a.map((v) => Math.round((v / t) * 1e4) / 1e4) : null;
  }
  const rasioKini = () => rasioNorm(
    ['wz-train', 'wz-valid', 'wz-test'].map((i) => Number(el(i).value) || 0));
  const rasioSama = (x, y) => !!x && !!y && x.length === y.length
    && x.every((v, i) => Math.abs(v - y[i]) < 0.002);

  // Tanya server apa yang tersimpan, lalu samakan tampilan dengan jawabannya.
  // Dipanggil saat wizard dibuka: inilah yang membuat rencana selamat dari
  // muat ulang halaman dan dari pindah-pindah langkah.
  async function muatRencana() {
    const r = await fetch('/api/split/rencana').then((x) => x.json())
      .catch(() => null);
    adaRencana = !!(r && r.ok && r.ada);
    rencanaRasio = adaRencana ? rasioNorm(r.rasio || []) : null;
    rencanaBaru = adaRencana ? (r.baru || 0) : 0;
    if (adaRencana) {
      const b = document.querySelector('input[name="wz-belah"][value="bocor"]');
      if (b) b.checked = true;
      // Rasio dikembalikan ke angka yang memesan rencananya. Isian ini masih
      // bawaan templat saat ini (wizard baru dibuka, belum disentuh siapa
      // pun), jadi tidak ada ketikan orang yang ditimpa -- dan membiarkannya
      // di 80/10/10 justru akan melaporkan rencana yang sah sebagai basi.
      if (rencanaRasio) {
        ['wz-train', 'wz-valid', 'wz-test'].forEach((id, i) => {
          el(id).value = Math.round(rencanaRasio[i] * 100);
        });
      }
      const h = el('wz-bocor-hasil');
      if (h) {
        // Peringatannya IKUT, sama seperti jalur "dijalankan". Tanpa ini,
        // memuat ulang halaman memulihkan rencananya tetapi menyembunyikan
        // kalimat yang menentukan apakah anti-bocor benar-benar melindungi
        // projek ini -- misalnya "tidak ada nama berkas yang memuat stempel
        // waktu, jadi pengelompokan sesi tidak memberi perlindungan apa pun",
        // atau "hanya 3 sesi foto untuk 12.000 gambar". Orang lalu melihat
        // "Rencana anti-bocor tersimpan" dan mengira sudah terlindungi.
        const pesan = T('Rencana anti-bocor tersimpan: %(a1)s sesi pemotretan, %(a2)s gambar.',
          {a1: r.n_sesi || 0, a2: r.total || 0});
        const ingat = (r.peringatan || []).filter(Boolean);
        h.textContent = ingat.length ? `${pesan} · ${ingat.join(' · ')}` : pesan;
      }
    }
    segarkanBelah();
  }

  function segarkanBelah() {
    const bocor = belahMode() === 'bocor';
    // Basi, bukan tidak ada: rencananya tersimpan, tetapi untuk rasio lain.
    const basi = adaRencana && !rasioSama(rasioKini(), rencanaRasio);
    const sah = adaRencana && !basi;
    const pr = el('wz-belah-pesan');
    if (pr) {
      pr.hidden = !(bocor && !sah);
      pr.textContent = basi
        ? T('Rasionya berubah sesudah splitting dijalankan. Rencana yang ')
          + T('tersimpan memutuskan train/valid/test per berkas untuk rasio ')
          + T('%(a1)s, dan angka baru tidak menggeser satu pun di antaranya. ', {
            a1: (rencanaRasio || []).map((v) => Math.round(v * 100)).join('/')})
          + T('Jalankan ulang splittingnya, atau kembalikan rasio lamanya.')
        : T('Anti-bocor dipilih, tetapi pemeriksaan isi gambarnya ')
          + T('belum dijalankan. Tekan "Jalankan splitting anti-bocor" di bawah; ')
          + T('tanpa itu pembagiannya tetap memakai nama berkas.');
    }
    // Gambar yang masuk SESUDAH rencana dibuat tidak ada di petanya, jadi ia
    // dibagi dengan hash nama berkas -- tepat yang dihindari orang dengan
    // memilih anti-bocor. Ini tidak mengunci Lanjut: rencananya sendiri masih
    // sah untuk yang tercakup, dan memaksa splitting ulang tiap kali satu
    // gambar bertambah akan lebih menghalangi daripada menolong.
    const bar = el('wz-bocor-baru');
    if (bar) {
      bar.hidden = !(bocor && sah && rencanaBaru > 0);
      bar.textContent = T('%(a1)s gambar masuk sesudah rencana ini dibuat dan ', {a1: rencanaBaru})
        + T('tidak tercakup olehnya; yang sebanyak itu dibagi memakai nama ')
        + T('berkas. Jalankan ulang splitting supaya ikut terjaga.');
    }
    const lanjut = document.querySelector(
      '[data-langkah="3"] [data-lanjut]');
    if (lanjut) lanjut.disabled = bocor && !sah;
  }

  document.querySelectorAll('input[name="wz-belah"]').forEach((r) => {
    r.addEventListener('change', () => {
      segarkanBelah();
      // Angka perkiraan ikut berubah, jadi jangan biarkan yang lama terbaca
      // seolah masih berlaku.
      if (sumber) hitungPerkiraan().catch(() => {});
    });
  });

  function gambarSplit() {
    if (!sumber) return;
    const a = ['wz-train', 'wz-valid', 'wz-test'].map((i) => Number(el(i).value) || 0);
    const tot = a.reduce((x, y) => x + y, 0) || 1;
    const n = sumber.n_sumber;
    const jml = a.map((v) => Math.round((v / tot) * n));
    el('wz-bilah').innerHTML =
      `<i class="p-ok" style="flex-grow:${a[0]}"></i>` +
      `<i class="p-warn" style="flex-grow:${a[1]}"></i>` +
      `<i class="p-bg" style="flex-grow:${a[2]}"></i>`;
    el('wz-split').innerHTML = ['Train', 'Valid', 'Test']
      .map((s, i) => `<span>${s} <b>${jml[i]}</b> (${Math.round(a[i] / tot * 100)}%)</span>`)
      .join('');
    el('wz-r2').textContent = `${a[0]}/${a[1]}/${a[2]}`;
  }
  ['wz-train', 'wz-valid', 'wz-test'].forEach((i) => {
    el(i).oninput = () => { gambarSplit(); segarkanBelah(); };
  });

  el('wz-jalan-bocor').onclick = async () => {
    const jalur = el('wz-bocor-jalur');
    const pr = Progres.mulai(T('Splitting anti-bocor'), { di: jalur }).taktentu();
    el('wz-batal-bocor').hidden = false;
    const pantau = setInterval(async () => {
      const k = await fetch('/api/split/kemajuan').then((r) => r.json()).catch(() => null);
      if (k && k.persen != null) pr.set(k.persen / 100, k.fase_nama || '');
    }, 500);
    try {
      const r = await fetch(`/api/split/jalankan?split=${encodeURIComponent(rasioTeks())}`,
                            { method: 'POST' }).then((x) => x.json());
      clearInterval(pantau);
      el('wz-batal-bocor').hidden = true;
      if (r && r.peringatan) {
        pr.selesai(`${r.n_sesi}${T(' sesi pemotretan')}`);
        el('wz-bocor-hasil').textContent =
          `${r.n_sesi}${T(' sesi · terbesar ')}${(r.grup_terbesar_pct * 100 || 0).toFixed(1)}%` +
          (r.peringatan.length ? ` · ${r.peringatan.join(' · ')}` : '');
        document.querySelector('input[name="wz-belah"][value="bocor"]').checked = true;
        adaRencana = true;
        rencanaRasio = rasioKini();
        rencanaBaru = 0;
        segarkanBelah();
      } else {
        pr.gagal((r && r.error) || 'gagal');
      }
    } catch (e) {
      clearInterval(pantau);
      el('wz-batal-bocor').hidden = true;
      pr.gagal(T('gagal menghubungi server'));
    }
  };
  el('wz-batal-bocor').onclick = () => fetch('/api/split/batal', { method: 'POST' });

  // ------------------------------------------- langkah 4 & 5: daftar operasi
  function aktif(tahap, oid) {
    const p = resep[tahap][oid];
    if (p !== undefined) return p.aktif !== false;
    return !!(katalog && katalog[tahap][oid] && katalog[tahap][oid].bawaan_aktif);
  }

  // Membuat entri resep TANPA ikut menyalakan operasinya. aktif() membaca
  // "ada entri tanpa aktif:false" sebagai menyala, jadi menulis angka ke
  // operasi yang bawaannya mati akan diam-diam menyalakannya. Yang menggeser
  // batang Cutout tidak sedang meminta Cutout ikut dipakai.
  function entri(tahap, oid) {
    if (!resep[tahap][oid]) resep[tahap][oid] = { aktif: aktif(tahap, oid) };
    return resep[tahap][oid];
  }

  // Nilai yang BERLAKU untuk satu angka: geseran orang kalau ada, kalau tidak
  // bawaan katalog (yang isinya angka v14).
  function nilaiPar(tahap, oid, kunci) {
    const par = resep[tahap][oid] || {};
    const s = katalog[tahap][oid].param[kunci];
    return par[kunci] !== undefined ? par[kunci] : s.bawaan;
  }

  function digeser(tahap, oid, kunci) {
    const par = resep[tahap][oid] || {};
    if (par[kunci] === undefined) return false;
    const b = katalog[tahap][oid].param[kunci].bawaan;
    // Bukan cuma angka. Warna isian tepi bernilai teks '#rrggbb', dan
    // pengurangan pada teks menghasilkan NaN — yang membuat setiap warna yang
    // dipilih orang terbaca "belum diubah", lencana operasinya ikut kosong.
    if (typeof par[kunci] === 'number' && typeof b === 'number') {
      return Math.abs(par[kunci] - b) > 1e-9;
    }
    return par[kunci] !== b;
  }

  // Berapa hal yang sudah diubah orang pada satu operasi, untuk lencana di
  // tombolnya. Peta kelas dihitung per KELAS yang tersentuh, bukan per
  // parameter: "1" pada operasi yang membuang tiga kelas tidak menjawab apa
  // pun, dan `peta` serta `nama` adalah dua parameter untuk satu layar.
  function jumlahUbah(tahap, oid) {
    const spec = katalog[tahap][oid].param || {};
    if (spec.peta && spec.peta.jenis === 'peta_kelas') {
      const par = resep[tahap][oid] || {};
      return new Set([...Object.keys(par.peta || {}),
                      ...Object.keys(par.nama || {})]).size;
    }
    return Object.keys(spec).filter((k) => digeser(tahap, oid, k)).length;
  }

  // Angka jadi teks. Peluang ditulis persen karena "0,18" tidak menjawab
  // pertanyaan yang sedang diajukan orang, yaitu "seberapa sering".
  function teksPar(s, v) {
    if (s.jenis === 'peluang') return `${Math.round(v * 100)}%`;
    if (s.jenis === 'int') return `${Math.round(v)}${s.satuan || ''}`;
    if (s.jenis === 'float') {
      const desimal = (s.langkah || 0.01) < 0.05 ? 2 : 1;
      return `${Number(v).toFixed(desimal).replace('.', ',')}${s.satuan || ''}`;
    }
    return String(v);
  }

  function gambarOperasi() {
    if (!katalog) return;
    for (const tahap of ['pra', 'aug']) {
      const wadah = el(tahap === 'pra' ? 'wz-pra' : 'wz-aug');
      // ubah_kelas punya langkahnya sendiri (Langkah 2 · Kelas), jadi tidak
      // ikut di daftar operasi Preprocessing — dua tempat mengatur hal yang
      // sama cuma membingungkan.
      const urut = (tahap === 'pra' ? katalog.urut_pra : Object.keys(katalog.aug))
        .filter((oid) => oid !== 'ubah_kelas');
      const nyala = urut.filter((oid) => aktif(tahap, oid));
      // Bawaan yang DIMATIKAN: tidak muncul di daftar, tetapi harus disebut.
      // Tanpa ini, mematikan langkah adalah pintu satu arah yang tidak
      // menyebutkan jalan pulangnya.
      const mati = urut.filter((oid) => !aktif(tahap, oid)
                                     && katalog[tahap][oid].bawaan_aktif);
      wadah.innerHTML = '';

      // Petak, bukan daftar menurun: 16 langkah dalam tiga kolom cuma enam
      // baris, jadi seluruhnya terbaca sekaligus tanpa perlu dilipat. Versi
      // sebelumnya menyembunyikannya di balik "Lihat ▾" justru karena sebagai
      // daftar menurun ia memanjang 600px dan mendorong sisa wizard keluar
      // layar.
      const kotak = document.createElement('div');
      kotak.className = 'op-daftar-isi';
      for (const oid of nyala) {
        const meta = katalog[tahap][oid];
        const par = resep[tahap][oid] || {};
        const baris = document.createElement('div');
        baris.className = 'op-baris';
        // Penanda HANYA pada yang menyimpang dari bawaan, dan dibaca dari
        // bawaan_aktif — bukan dari kelompok. Auto-Orient berkelompok
        // "tambahan" tetapi menyala sejak awal, dan penanda berbasis kelompok
        // membuatnya tampil polos di antara baris berlencana.
        baris.innerHTML =
          `<div class="op-nama" title="${meta.nama}">${meta.nama}` +
          (meta.bawaan_aktif ? '' : '<span class="op-tanda">' + T('ditambahkan') + '</span>') +
          `</div><div class="op-ket">${ringkasPar(meta, par)}</div>`;
        const x = document.createElement('button');
        x.className = 'op-mati';
        x.type = 'button';
        x.textContent = '×';
        const matikan = T('Matikan %(a1)s', {a1: meta.nama});
        x.setAttribute('aria-label', matikan);
        x.title = matikan;
        x.onclick = () => {
          resep[tahap][oid] = { ...(resep[tahap][oid] || {}), aktif: false };
          gambarOperasi();
        };
        baris.appendChild(x);
        kotak.appendChild(baris);
      }
      if (!nyala.length) kotak.innerHTML = T('<div class="op-kosong">Tidak ada langkah.</div>');
      wadah.appendChild(kotak);

      if (mati.length) {
        const q = document.createElement('div');
        q.className = 'op-balik';
        q.innerHTML = `${mati.length}${T(' langkah default dimatikan · ')}`;
        const a = document.createElement('button');
        a.type = 'button';
        a.textContent = T('Nyalakan lagi');
        a.onclick = () => { mati.forEach((o) => delete resep[tahap][o]); gambarOperasi(); };
        q.appendChild(a);
        wadah.appendChild(q);
      }

      // Buang bantalan + Resize mode Regang. Memotong sendiri tidak pernah
      // meregang, tetapi Regang menarik APA PUN yang diterimanya jadi persegi:
      // sebelum bantalannya dibuang, 640x640 yang diregangkan ke 640x640
      // kebetulan tidak mengubah apa-apa, sesudahnya 640x480 yang diregangkan
      // ke 640x640 membuat objeknya 33% lebih tinggi. Terukur pada versi yang
      // sudah ada, mode regang cuma dipakai 5 dari 23 versi dan semuanya
      // projek non-RVM, jadi ini pagar untuk kombinasi yang jarang, bukan
      // untuk jalur biasa. Diperingatkan, bukan dilarang: yang memilih regang
      // boleh saja memang menginginkannya.
      if (tahap === 'pra' && aktif('pra', 'buang_bantalan')
          && aktif('pra', 'resize')
          && nilaiPar('pra', 'resize', 'mode') === 'regang') {
        const w = document.createElement('p');
        w.className = 'wz-peringatan';
        w.id = 'wz-pra-regang';
        // Tiga kalimat, tiga T() terpisah. Pengumpul msgid cuma membaca
        // literal yang PERSIS sesudah T(, jadi satu teks yang disambung dengan
        // + akan terdaftar sebagai penggalan pertamanya saja lalu tak pernah
        // ketemu terjemahannya saat dijalankan.
        w.textContent = [
          T('Buang bantalan menyala bersama Resize mode Regang.'),
          T('Bantalannya dipotong lalu sisanya diregangkan jadi persegi, jadi bentuk objeknya ikut berubah.'),
          T('Pilih mode Fit, atau matikan Buang bantalan.'),
        ].join(' ');
        wadah.appendChild(w);
      }

      // Projek kerangka + Flip horizontal nyala, tetapi templatnya tak punya
      // pasangan cermin kiri-kanan (flip_idx). Jalur pose MEMATIKAN flip di
      // keadaan itu (olah.p_flip_pose): mencerminkan gambar tanpa menukar
      // nomor titik melatih kiri sebagai kanan. Dikatakan di sini, karena
      // saklar yang menyala tetapi tidak berbuat apa-apa persis itulah yang
      // membuat orang mengira datanya sudah bervariasi kiri-kanan.
      if (tahap === 'aug' && sumber && sumber.kerangka
          && !sumber.flip_pasangan && aktif('aug', 'flip_h')) {
        const w = document.createElement('p');
        w.className = 'wz-peringatan';
        w.id = 'wz-aug-flip-pose';
        w.textContent = [
          T('Flip horizontal tidak akan dipakai pada projek kerangka ini.'),
          T('Template keypointnya belum punya pasangan cermin kiri-kanan, jadi mencerminkan gambar akan melatih titik kiri sebagai titik kanan.'),
          T('Isi pasangan cerminnya dulu di Template keypoint projek, di halaman Anotasi.'),
        ].join(' ');
        wadah.appendChild(w);
      }

      el(tahap === 'pra' ? 'wz-r3' : 'wz-r4').textContent =
        nyala.length ? `${nyala.length} langkah` : T('tidak ada');
      const tbl = document.querySelector(`[data-tambah="${tahap}"]`);
      if (tbl) {
        tbl.textContent =
          T('Atur formula · %(a1)s dari %(a2)s menyala', {a1: nyala.length, a2: Object.keys(katalog[tahap]).length});
      }
    }
  }

  // Parameter saja. Operasi tanpa parameter meninggalkan slot ini KOSONG —
  // dulu ia jatuh ke kalimat deskripsi, dan 16 baris augmentasi berubah jadi
  // 16 kalimat penuh. Deskripsi adalah bahan untuk MEMILIH; tempatnya di
  // popup, bukan di daftar hal yang sudah dipilih.
  function ringkasPar(meta, par) {
    const spec = Object.entries(meta.param || {});
    if (!spec.length) return '';
    const nilai = (k, s) => (par[k] !== undefined ? par[k] : s.bawaan);
    const beda = (k, s) => par[k] !== undefined
      && Math.abs(par[k] - s.bawaan) > 1e-9;
    // Peta kelas bukan angka: nilainya objek, dan teksPar akan mencetak
    // "[object Object]". Yang berguna dibaca sekilas adalah berapa kelas
    // yang tersentuh, bukan isi petanya.
    if (meta.param.peta && meta.param.peta.jenis === 'peta_kelas') {
      const peta = par.peta || {};
      const nama = par.nama || {};
      const buang = Object.values(peta).filter((v) => v === null).length;
      const gabung = Object.values(peta).filter((v) => v !== null).length;
      const bagian = [];
      if (gabung) bagian.push(`${gabung} digabung`);
      if (buang) bagian.push(`${buang} dibuang`);
      if (Object.keys(nama).length) bagian.push(T('%(a1)s ganti nama', {a1: Object.keys(nama).length}));
      return bagian.length ? bagian.join(' · ') : T('belum ada perubahan');
    }
    const pel = meta.param.p;
    if (pel) {
      // Augmentasi: yang paling ingin diketahui sekilas adalah seberapa
      // sering efeknya kena, jadi peluang selalu tampil. Angka lain hanya
      // kalau digeser; menuliskan kelimanya membuat petaknya jadi paragraf.
      const sisa = spec.filter(([k, s]) => k !== 'p' && beda(k, s))
        .map(([k, s]) => `${(s.label || k).toLowerCase()} ${teksPar(s, nilai(k, s))}`);
      return [teksPar(pel, nilai('p', pel)), ...sisa].join(' · ');
    }
    return spec.map(([k, s]) => teksPar(s, nilai(k, s))).join(' · ');
  }

  // -------------------------------------------------------------- popup
  const dlg = el('op-dlg');
  dlg.querySelectorAll('[data-tutup]').forEach((b) => {
    b.onclick = () => { dlg.hidden = true; };
  });
  wz.querySelectorAll('[data-tambah]').forEach((b) => {
    b.onclick = () => bukaPopup(b.dataset.tambah);
  });

  let tahapPopup = 'pra';
  // Operasi yang sedang diatur angkanya. null = popup sedang menampilkan
  // daftar operasi.
  let oidAtur = null;

  function kepalaDaftar() {
    const tahap = tahapPopup;
    el('op-kembali').hidden = true;
    el('op-judul').textContent = tahap === 'pra' ? 'Preprocessing' : 'Augmentasi';
    el('op-ket').textContent = tahap === 'pra'
      ? T('Dikenakan ke setiap gambar di train, valid, dan test.')
      : T('Menghasilkan salinan tambahan dari data train.');
    // Kotak cari hanya kalau daftarnya memang panjang. Pada 8 operasi
    // preprocessing ia cuma satu kotak lagi untuk dilewati.
    el('op-cari').hidden = Object.keys(katalog[tahap]).length <= 12;
    el('op-bawaan').textContent = T('Ubah ke default');
  }

  function bukaPopup(tahap) {
    if (!katalog) return;
    tahapPopup = tahap;
    oidAtur = null;
    el('op-cari').value = '';
    gambarPopup();
    dlg.hidden = false;
    const cari = el('op-cari');
    (cari.hidden ? dlg.querySelector('.sk-in') : cari)?.focus();
  }

  el('op-kembali').onclick = () => { oidAtur = null; gambarPopup(); };

  // Satu angka: batang geser, nilai berjalan di kanan label, dan bawaan v14
  // tercetak di bawahnya sebagai tombol supaya jalan pulangnya selalu ada.
  function barisAngka(tahap, oid, kunci, s) {
    const baris = document.createElement('div');
    baris.className = 'pr';
    const v = nilaiPar(tahap, oid, kunci);
    baris.innerHTML =
      `<div class="pr-atas"><span class="pr-label">${s.label || kunci}</span>` +
      `<span class="pr-nilai">${teksPar(s, v)}</span></div>` +
      `<input class="pr-bar" type="range" min="${s.min}" max="${s.maks}" ` +
      `step="${s.langkah || 1}" value="${v}">` +
      `<div class="pr-kaki"><span>${teksPar(s, s.min)}</span>` +
      `<button type="button" class="pr-bawaan">default ${teksPar(s, s.bawaan)}</button>` +
      `<span>${teksPar(s, s.maks)}</span></div>`;
    const bar = baris.querySelector('.pr-bar');
    const cap = baris.querySelector('.pr-nilai');
    const tandai = () => {
      cap.textContent = teksPar(s, nilaiPar(tahap, oid, kunci));
      cap.classList.toggle('pr-geser', digeser(tahap, oid, kunci));
      const rentang = s.maks - s.min;
      bar.style.setProperty('--isi',
        `${rentang ? ((Number(bar.value) - s.min) / rentang) * 100 : 0}%`);
    };
    // Ditulis saat digeser supaya angkanya tidak pernah tertinggal di
    // belakang batangnya; daftar di langkah 4/5 baru digambar ulang saat
    // jarinya lepas, karena itu menyentuh seluruh petak.
    bar.oninput = () => {
      entri(tahap, oid)[kunci] = s.jenis === 'int'
        ? Math.round(Number(bar.value)) : Number(bar.value);
      tandai();
    };
    bar.onchange = () => { gambarOperasi(); };
    baris.querySelector('.pr-bawaan').onclick = () => {
      delete (resep[tahap][oid] || {})[kunci];
      bar.value = s.bawaan;
      tandai();
      gambarOperasi();
    };
    tandai();
    return baris;
  }

  // Pemilih warna. Tidak memakai batang seperti angka: yang ditanyakan bukan
  // "seberapa besar" melainkan "yang mana", dan tiga batang RGB memaksa orang
  // menyusun warna dari komponennya.
  function barisWarna(tahap, oid, kunci, s) {
    const baris = document.createElement('div');
    baris.className = 'pr pr-warna';
    const v = nilaiPar(tahap, oid, kunci) || s.bawaan || '#000000';
    baris.innerHTML =
      `<div class="pr-atas"><span class="pr-label">${s.label || kunci}</span>` +
      `<span class="pr-nilai">${String(v).toUpperCase()}</span></div>` +
      `<input class="pr-warna-in" type="color" value="${v}">` +
      '<div class="pr-kaki"><span></span>' +
      `<button type="button" class="pr-bawaan">default ${String(s.bawaan || '').toUpperCase()}</button>` +
      '<span></span></div>';
    const inp = baris.querySelector('.pr-warna-in');
    const cap = baris.querySelector('.pr-nilai');
    const tandai = () => {
      cap.textContent = String(inp.value).toUpperCase();
      cap.classList.toggle('pr-geser', digeser(tahap, oid, kunci));
    };
    inp.oninput = () => { entri(tahap, oid)[kunci] = inp.value; tandai(); };
    inp.onchange = () => { gambarOperasi(); };
    baris.querySelector('.pr-bawaan').onclick = () => {
      delete (resep[tahap][oid] || {})[kunci];
      inp.value = s.bawaan || '#000000';
      tandai();
      gambarOperasi();
    };
    tandai();
    return baris;
  }

  function barisPilih(tahap, oid, kunci, s) {
    const baris = document.createElement('div');
    baris.className = 'pr pr-pilih';
    const v = nilaiPar(tahap, oid, kunci);
    baris.innerHTML =
      `<div class="pr-atas"><span class="pr-label">${s.label || kunci}</span></div>` +
      '<select class="pr-sel">' + (s.pilihan || []).map(
        ([a, b]) => `<option value="${a}"${a === v ? ' selected' : ''}>${b}</option>`)
        .join('') + '</select>';
    const sel = baris.querySelector('.pr-sel');
    sel.onchange = () => {
      entri(tahap, oid)[kunci] = sel.value;
      gambarOperasi();
    };
    return baris;
  }

  // Satu layar untuk seluruh kelas projek (Langkah 2 · Kelas): centang =
  // dipakai, lepas centang = jadi latar (buang), plus gabung ke kelas lain atau
  // ganti nama. `peta` memakai INDEKS kelas — itu yang dibaca mesinnya — tetapi
  // yang tampil harus nama, jadi keduanya datang bersama dari
  // /api/versi/estimasi. Perubahan apa pun MENYALAKAN operasinya sendiri
  // (aktif=true); kalau semua dikembalikan ke "dipakai + Biarkan", ia mati lagi
  // supaya versi yang tak menyentuh kelas tidak membayar apa-apa.
  function layarKelas(tahap, oid) {
    const bagian = document.createElement('div');
    const daftar = (sumber && sumber.daftar_kelas) || [];
    if (!daftar.length) {
      bagian.innerHTML = T('<p class="op-hampa">Dataset ini belum punya kelas ')
        + T('bernama, jadi tidak ada yang bisa diatur.</p>');
      return bagian;
    }
    const par = resep[tahap][oid] || {};
    const peta = par.peta || {};
    const nama = par.nama || {};

    const jumlahDipakai = () =>
      [...bagian.querySelectorAll('.kl-pakai')].filter((x) => x.checked).length;

    for (const k of daftar) {
      const baris = document.createElement('div');
      baris.className = 'kl';
      const dibuang = peta[k.i] === null;
      if (dibuang) baris.classList.add('kl-latar');
      const lain = daftar.filter((x) => x.i !== k.i);
      const kini = (typeof peta[k.i] === 'number') ? `g:${peta[k.i]}`
        : (nama[k.i] !== undefined ? 'nama' : '');
      baris.innerHTML =
        `<label class="kl-pakai-bungkus" title="${T("Centang: dipakai. Lepas: jadi latar.")}">` +
        `<input class="kl-pakai" type="checkbox"${dibuang ? '' : ' checked'}></label>` +
        `<div class="kl-kiri"><b>${k.nama}</b>` +
        `<span class="kl-n">${T('%(a1)s objek', {a1: k.objek.toLocaleString(LOCALE)})}${
          bentukRingkas(k) ? ' · ' + bentukRingkas(k) : ''}</span></div>` +
        '<select class="kl-sel">' +
        `<option value=""${kini === '' ? ' selected' : ''}>${T('Biarkan')}</option>` +
        `<option value="nama"${kini === 'nama' ? ' selected' : ''}>${T('Ganti nama')}</option>` +
        lain.map((x) => `<option value="g:${x.i}"` +
          `${kini === `g:${x.i}` ? ' selected' : ''}>${T('Gabung ke %(a1)s', {a1: x.nama})}</option>`).join('') +
        '</select>' +
        `<input class="kl-nama" type="text" maxlength="60" placeholder="${T("nama baru")}" ` +
        `value="${nama[k.i] !== undefined ? String(nama[k.i]).replace(/"/g, '&quot;') : ''}"` +
        `${kini === 'nama' ? '' : ' hidden'}>` +
        `<span class="kl-latar-tanda"${dibuang ? '' : ' hidden'}>${T('&rarr; jadi latar')}</span>`;
      const cb = baris.querySelector('.kl-pakai');
      const sel = baris.querySelector('.kl-sel');
      const inp = baris.querySelector('.kl-nama');
      const tulis = () => {
        const e = entri(tahap, oid);
        e.peta = { ...(e.peta || {}) };
        e.nama = { ...(e.nama || {}) };
        delete e.peta[k.i];
        delete e.nama[k.i];
        if (!cb.checked) e.peta[k.i] = null;                 // jadi latar (buang)
        else if (sel.value.startsWith('g:')) e.peta[k.i] = Number(sel.value.slice(2));
        else if (sel.value === 'nama') e.nama[k.i] = inp.value;
        // Nyalakan/matikan operasinya sendiri menurut ada-tidaknya perubahan.
        e.aktif = !!(Object.keys(e.peta).length || Object.keys(e.nama).length);
        ringkasKelas();
        gambarOperasi();
      };
      cb.onchange = () => {
        // Jangan biarkan SEMUA kelas jadi latar: versi tanpa satu pun kelas
        // cuma berisi contoh negatif dan tak bisa melatih apa pun.
        if (!cb.checked && jumlahDipakai() < 1) {
          cb.checked = true;
          toast(T('Sisakan minimal satu kelas. Versi tanpa kelas cuma berisi latar.'));
          return;
        }
        baris.classList.toggle('kl-latar', !cb.checked);
        sel.disabled = !cb.checked;
        inp.hidden = !cb.checked || sel.value !== 'nama';
        baris.querySelector('.kl-latar-tanda').hidden = cb.checked;
        tulis();
      };
      sel.onchange = () => {
        inp.hidden = sel.value !== 'nama';
        if (!inp.hidden && !inp.value) inp.value = k.nama;
        tulis();
        if (!inp.hidden) inp.focus();
      };
      inp.oninput = tulis;
      sel.disabled = dibuang;
      bagian.appendChild(baris);
    }
    return bagian;
  }

  // Langkah 2 · Kelas: gambar panelnya + ringkasannya. Dipanggil saat sumber
  // termuat dan tiap kali langkah 2 dibuka, jadi ia selalu mencerminkan keadaan
  // resep.pra.ubah_kelas terkini (mis. sesudah diubah lalu dibuka lagi).
  function muatKelas() {
    const wrap = el('wz-kelas');
    if (!wrap) return;
    if (!sumber) { wrap.textContent = T('memuat…'); return; }
    wrap.innerHTML = '';
    wrap.appendChild(layarKelas('pra', 'ubah_kelas'));
    ringkasKelas();
  }

  function ringkasKelas() {
    const daftar = (sumber && sumber.daftar_kelas) || [];
    const peta = ((resep.pra.ubah_kelas || {}).peta) || {};
    const nama = ((resep.pra.ubah_kelas || {}).nama) || {};
    const latar = daftar.filter((k) => peta[k.i] === null).length;
    const gabung = daftar.filter((k) => typeof peta[k.i] === 'number').length;
    const rename = daftar.filter((k) => nama[k.i] !== undefined).length;
    const pakai = daftar.length - latar;
    const bagian = [];
    if (latar) bagian.push(`${latar}${T(' jadi latar')}`);
    if (gabung) bagian.push(`${gabung} digabung`);
    if (rename) bagian.push(T('%(a1)s diganti nama', {a1: rename}));
    const r = el('wz-r-kelas');
    if (r) {
      r.textContent = daftar.length
        ? (bagian.length ? T('%(a1)s kelas dipakai · %(a2)s', {a1: pakai, a2: bagian.join(' · ')})
                         : T('%(a1)s kelas, semua dipakai', {a1: daftar.length}))
        : '';
    }
    gambarBentuk();
  }

  /* Bentuk anotasi per kelas + pilihan format versi (langkah 2).
     - tampilkan tiap kelas DIPAKAI: berapa poligon, berapa kotak, dominannya;
     - pilih format: Deteksi (kotak) atau Segmentasi (poligon);
     - cek kompatibilitas: versi poligon menolak kelas yang didominasi kotak
       (logo) -- "tolak campuran" -- dan tombol lanjut/buat dikunci sampai
       diperbaiki. Projek pose (tanpa kotak/poligon) menyembunyikan blok ini. */
  let formatAwalDipilih = false;
  let formatBlokir = false;
  const bentukDominan = (k) => (k.kotak || 0) > (k.poligon || 0) ? 'kotak' : 'poligon';
  // Ringkasan bentuk anotasi sebuah kelas ("poligon ×120 · kotak ×2"), dipakai
  // DI BARIS kelas (layarKelas) supaya tak ganda dengan daftar terpisah.
  function bentukRingkas(k) {
    const p = [];
    if (k.poligon) p.push(`${T('poligon ×')}${k.poligon}`);
    if (k.kotak) p.push(`${T('kotak ×')}${k.kotak}`);
    if (k.lain) p.push(`${T('lain ×')}${k.lain}`);
    return p.join(' · ');
  }
  function gambarBentuk() {
    const box = el('wz-bentuk');
    if (!box) return;
    const daftar = (sumber && sumber.daftar_kelas) || [];
    const total = (sumber && sumber.bentuk_total) || { kotak: 0, poligon: 0, lain: 0 };
    // Projek kerangka (pose): pemilih kotak/poligon tak berlaku -- versinya SELALU
    // pose (server memaksanya). Sembunyikan blok supaya default "kotak" tak diam-
    // diam membangun versi deteksi yang membuang keypoint. Projek pose bisa tetap
    // punya kotak (mis. court-basketball: keypoint court + kotak nomor jersey),
    // jadi syarat "tak ada kotak/poligon" saja tidak cukup.
    if ((sumber && sumber.kerangka)
        || (total.kotak || 0) + (total.poligon || 0) === 0) {
      box.hidden = true;
      resep.format = '';
      return;
    }
    box.hidden = false;
    const peta = ((resep.pra.ubah_kelas || {}).peta) || {};
    const dipakai = daftar.filter((k) => peta[k.i] !== null);   // null = jadi latar

    // Default format SEKALI, lalu hormati pilihan user. Poligon hanya jadi
    // default kalau SEMUA kelas dipakai memang poligon -- supaya projek campuran
    // (ada kelas kotak) tidak membuka langkah ini dalam keadaan terblokir.
    if (!formatAwalDipilih && dipakai.length) {
      const def = dipakai.every((k) => bentukDominan(k) === 'poligon')
        ? 'poligon' : 'kotak';
      const rd = wz.querySelector(`input[name="wz-format"][value="${def}"]`);
      if (rd) rd.checked = true;
      resep.format = def;
      formatAwalDipilih = true;
    }
    const fmt = (wz.querySelector('input[name="wz-format"]:checked') || {}).value || 'kotak';
    resep.format = fmt;

    // Rincian per kelas tampil DI BARIS kelas (layarKelas, di bawah nama kelas);
    // di sini cukup totalnya saja supaya tidak ganda.
    el('wz-bentuk-hitung').innerHTML =
      `<span class="halus">${T('Total anotasi: %(a1)s kotak · %(a2)s poligon',
          {a1: total.kotak, a2: total.poligon})}${
          total.lain ? T(' · %(a1)s lain', {a1: total.lain}) : ''}</span>`;

    // Kompatibilitas format.
    const awas = el('wz-format-awas');
    formatBlokir = false;
    awas.hidden = false;
    if (fmt === 'kotak') {
      awas.style.color = '#15803d';
      awas.textContent = T('Semua kelas jadi kotak: polygon diringkas ke kotak ')
        + T('pembungkusnya. Semua gambar ikut, tidak ada yang dikembalikan ke ')
        + T('"Belum ditugaskan".');
    } else if (fmt === 'campuran') {
      // Campuran (Mask R-CNN): objek kotak TETAP kotak, polygon jadi mask.
      // Tidak ada yang diblokir atau dikembalikan -- server memperlakukannya
      // sebagai jenis tersendiri (versi_mulai: kelas_tak_bisa_poligon hanya
      // berlaku saat jenis_ds == 'poligon'). Dulu campuran jatuh ke cabang
      // poligon di bawah, lalu kelas dominan-kotak mengunci tombol Buat.
      awas.style.color = '#15803d';
      awas.textContent = T('Campuran: objek kotak tetap kotak, objek polygon jadi ')
        + T('mask (untuk Mask R-CNN). Semua gambar ikut, tidak ada yang ')
        + T('dikembalikan ke "Belum ditugaskan".');
    } else {
      const blok = dipakai.filter((k) => bentukDominan(k) === 'kotak');
      const perbaiki = dipakai.filter((k) => bentukDominan(k) === 'poligon')
        .reduce((s, k) => s + (k.kotak || 0), 0);
      if (blok.length) {
        formatBlokir = true;
        awas.style.color = '#b91c1c';
        awas.innerHTML = T('Tidak bisa jadi segmentasi. Kelas ')
          + `<b>${blok.map((k) => k.nama).join(', ')}</b> ${T('didominasi kotak, dan')} `
          + T('kotak tidak bisa jadi mask. Versi segmentasi menyingkirkan semua ')
          + T('gambar ber-kotak, jadi hampir semua gambar akan hilang. Pilih ')
          + `<b>${T('Deteksi (kotak)')}</b> ${T('supaya semua ikut (polygon diringkas jadi')} `
          + T('kotak), atau gambar ulang kotaknya jadi polygon dulu.');
      } else {
        awas.style.color = perbaiki ? '#b45309' : '#15803d';
        awas.textContent = T('Objek ditulis sebagai mask.')
          + (perbaiki ? T(' %(a1)s anotasi kotak di kelas polygon akan ', {a1: perbaiki})
            + T('dikembalikan ke "Belum ditugaskan" untuk diperbaiki jadi polygon.') : '');
      }
    }
    // Kunci lanjut (langkah 2) + tombol buat selama belum sah.
    const lanjut2 = wz.querySelector('.wz-item[data-langkah="2"] [data-lanjut]');
    if (lanjut2) lanjut2.disabled = formatBlokir;
    const buat = el('wz-buat');
    if (buat) buat.disabled = formatBlokir;
  }

  function gambarAtur() {
    const tahap = tahapPopup;
    const oid = oidAtur;
    const meta = katalog[tahap][oid];
    const spec = meta.param || {};
    el('op-kembali').hidden = false;
    el('op-judul').textContent = meta.nama;
    el('op-ket').textContent = meta.ket;
    el('op-cari').hidden = true;
    // Layar kelas tidak berisi satu angka pun; menyebutnya "angka bawaan"
    // di sana menamai tombol menurut cara kerjanya, bukan akibatnya.
    el('op-bawaan').textContent = (spec.peta && spec.peta.jenis === 'peta_kelas')
      ? T('Ubah semua kelas ke default') : T('Ubah ke default');
    const wadah = el('op-isi');
    wadah.innerHTML = '';
    for (const [kunci, s] of Object.entries(spec)) {
      if (s.jenis === 'pilih') wadah.appendChild(barisPilih(tahap, oid, kunci, s));
      else if (s.jenis === 'warna') wadah.appendChild(barisWarna(tahap, oid, kunci, s));
      else if (s.jenis === 'int' || s.jenis === 'float' || s.jenis === 'peluang') {
        wadah.appendChild(barisAngka(tahap, oid, kunci, s));
      } else if (s.jenis === 'peta_kelas') {
        // `peta` dan `nama` diatur di SATU layar, karena keduanya menjawab
        // pertanyaan yang sama ("kelas ini mau diapakan?"). `nama` karena itu
        // tidak menggambar apa-apa sendiri.
        wadah.appendChild(layarKelas(tahap, oid));
      } else if (s.jenis !== 'nama_kelas') {
        const p = document.createElement('p');
        p.className = 'op-hampa';
        p.textContent = T('%(a1)s: belum bisa diatur dari sini.', {a1: s.label || kunci});
        wadah.appendChild(p);
      }
    }
    if (!wadah.children.length) {
      wadah.innerHTML = T('<p class="op-hampa">Operasi ini tidak punya angka.</p>');
    }
  }

  function gambarPopup() {
    const tahap = tahapPopup;
    if (oidAtur) { gambarAtur(); return; }
    kepalaDaftar();
    const q = (el('op-cari').value || '').trim().toLowerCase();
    const wadah = el('op-isi');
    wadah.innerHTML = '';
    const semua = Object.keys(katalog[tahap]).filter((i) => i !== 'ubah_kelas');
    // PREPROCESSING: grup PALING ATAS = pemilih JENIS PROYEK (SmartBin / Basket),
    // baris SAKLAR KECIL (pilih salah satu), bukan card. Ia menyetel default
    // resize di sini + warna/latar/fase di Augmentasi. Hanya tahap 'pra', dan
    // disembunyikan saat sedang mencari (biar tak mengganggu hasil pencarian).
    if (tahap === 'pra' && !q) {
      const hp = document.createElement('div');
      hp.className = 'op-grup';
      hp.textContent = T('Jenis proyek (default)');
      wadah.appendChild(hp);
      const aktifId = presetDipilih
        || ((resep.warna || {}).mode === 'warna' ? 'basket' : 'smartbin');
      for (const p of PRESET_DETEKSI) {
        const pil = document.createElement('div');
        pil.className = 'op-pil';
        const lab = document.createElement('label');
        lab.className = 'sk';
        lab.innerHTML =
          `<input class="sk-in" type="checkbox" role="switch"${p.id === aktifId ? ' checked' : ''}>`
          + '<span class="sk-track"><span class="sk-knob"></span></span>'
          + `<span class="sk-teks"><b>${p.nama}</b><em>${p.sub}</em></span>`;
        // Pilih-salah-satu: klik mana pun MENERAPKAN preset itu lalu gambar ulang
        // (yang aktif tampil nyala, lainnya mati) — tak ada keadaan kosong/dobel.
        lab.querySelector('.sk-in').onchange = () => terapkanPresetDeteksi(p.id);
        pil.appendChild(lab);
        wadah.appendChild(pil);
      }
    }

    // AUGMENTASI: grup PALING ATAS = PERAN WARNA di projek ini (bentuk / warna),
    // baris SAKLAR KECIL (pilih salah satu), bukan card di badan langkah. Ia
    // menentukan mana dari operasi penggeser rona di bawahnya yang boleh menyala.
    // Radio #wz-mode (tersembunyi) tetap jadi sumber kebenaran; baris ini hanya
    // menyetelnya. Disembunyikan saat sedang mencari.
    if (tahap === 'aug' && !q) {
      const hp = document.createElement('div');
      hp.className = 'op-grup';
      hp.textContent = T('Peran warna di projek ini');
      wadah.appendChild(hp);
      const modeVal = (resep.warna || {}).mode;
      const modeKini = (modeVal === 'warna' || modeVal === 'color-gated')
        ? modeVal : 'bentuk';
      const MODE = [
        { v: 'bentuk', nama: T('Bentuk yang menentukan kelas'),
          sub: T('Warna sengaja dirusak supaya model belajar bentuk, botol/kaleng/')
             + T('tetra. Rona digeser lebar.') },
        { v: 'warna', nama: T('Warna bagian dari kelas'),
          sub: T('Rona dipertahankan; hanya terang yang divariasikan, pengenalan ')
             + T('produk/SKU atau warna jersey tim. Penggeser rona dimatikan.') },
        { v: 'color-gated', nama: T('Warna menentukan, tolak warna lain'),
          sub: T('Seperti "warna bagian dari kelas", tapi sistem juga membuat ')
             + T('salinan produk berwarna salah (biru→coklat/merah/hijau) sebagai ')
             + T('contoh yang ditolak. Untuk menolak barang sebentuk tapi warnanya ')
             + T('beda tanpa perlu foto produk pesaing.') },
      ];
      for (const mo of MODE) {
        const pil = document.createElement('div');
        pil.className = 'op-pil';
        const lab = document.createElement('label');
        lab.className = 'sk';
        lab.innerHTML =
          `<input class="sk-in" type="checkbox" role="switch"${mo.v === modeKini ? ' checked' : ''}>`
          + '<span class="sk-track"><span class="sk-knob"></span></span>'
          + `<span class="sk-teks"><b>${mo.nama}</b><em>${mo.sub}</em></span>`;
        // Pilih-salah-satu: setel radio kanonik lalu terapkanModeWarna (sinkron
        // resep + saklar rona) + gambar ulang popup (baris & daftar ikut berubah).
        lab.querySelector('.sk-in').onchange = () => {
          const r = wz.querySelector(`input[name="wz-warna"][value="${mo.v}"]`);
          if (r) r.checked = true;
          presetDipilih = null;          // pilih mode manual = menyimpang dari preset
          terapkanModeWarna();
          gambarPopup();
        };
        pil.appendChild(lab);
        wadah.appendChild(pil);
      }
      // Gerbang warna aktif -> tampilkan pilihan tingkat ketat (pilih-salah-satu).
      if (modeKini === 'color-gated') {
        const hk = document.createElement('div');
        hk.className = 'op-grup';
        hk.textContent = T('Seberapa ketat gerbang warnanya?');
        wadah.appendChild(hk);
        const ketatKini = (resep.warna || {}).ketat || 'sedang';
        const KETAT = [
          { v: 'longgar', nama: T('Longgar'),
            sub: T('Hanya warna yang jauh beda yang ditolak.') },
          { v: 'sedang', nama: T('Sedang (disarankan)'),
            sub: T('Seimbang untuk kebanyakan kasus.') },
          { v: 'ketat', nama: T('Ketat'),
            sub: T('Selisih warna kecil pun ditolak; contoh warna-salah dibuat ')
               + T('lebih banyak.') },
        ];
        for (const kt of KETAT) {
          const pil = document.createElement('div');
          pil.className = 'op-pil';
          const lab = document.createElement('label');
          lab.className = 'sk';
          lab.innerHTML =
            `<input class="sk-in" type="checkbox" role="switch"${kt.v === ketatKini ? ' checked' : ''}>`
            + '<span class="sk-track"><span class="sk-knob"></span></span>'
            + `<span class="sk-teks"><b>${kt.nama}</b><em>${kt.sub}</em></span>`;
          lab.querySelector('.sk-in').onchange = () => {
            const r = wz.querySelector(`input[name="wz-ketat"][value="${kt.v}"]`);
            if (r) r.checked = true;
            resep.warna.ketat = kt.v;
            gambarPopup();
          };
          pil.appendChild(lab);
          wadah.appendChild(pil);
        }
      }
    }

    // Operasi. Preprocessing -> SATU grup "Formula Preprocessing" (semua op);
    // Augmentasi -> tetap dipisah Bawaan/Opsional menurut bawaan_aktif.
    const grup = tahap === 'pra'
      ? [[null, 'Formula Preprocessing']]
      : [[true, T('Default (menyala sejak awal)')], [false, T('Opsional (mati sejak awal)')]];
    for (const [kunci, judul] of grup) {
      const ids = semua.filter((i) =>
        (kunci === null || !!katalog[tahap][i].bawaan_aktif === kunci)
        && (!q || (katalog[tahap][i].nama + ' ' + katalog[tahap][i].ket)
          .toLowerCase().includes(q)));
      if (!ids.length) continue;
      const h = document.createElement('div');
      h.className = 'op-grup';
      h.textContent = judul;
      wadah.appendChild(h);
      for (const oid of ids) {
        const meta = katalog[tahap][oid];
        // Hanya yang benar-benar punya kendali. Tombol yang membuka halaman
        // berisi "belum bisa diatur" adalah jalan buntu yang terlihat seperti
        // pintu. `nama` tidak ikut dihitung: ia digambar oleh layar yang sama
        // dengan `peta`, jadi menghitungnya membuat satu layar terhitung dua.
        const angka = Object.entries(meta.param || {})
          .filter(([, s]) => ['int', 'float', 'peluang', 'pilih', 'peta_kelas',
            'warna'].includes(s.jenis))
          .map(([k]) => k);
        const pil = document.createElement('div');
        pil.className = 'op-pil';
        const lab = document.createElement('label');
        lab.className = 'sk';
        lab.innerHTML =
          `<input class="sk-in" type="checkbox" role="switch"${aktif(tahap, oid) ? ' checked' : ''}>` +
          '<span class="sk-track"><span class="sk-knob"></span></span>' +
          `<span class="sk-teks"><b>${meta.nama}</b><em>${meta.ket}</em></span>`;
        const inp = lab.querySelector('.sk-in');
        // Diterapkan seketika, tanpa OK. Daftar di belakang popup ikut berubah
        // dan terlihat di sela dialog yang lebarnya cuma 560px, jadi akibatnya
        // langsung terbaca.
        inp.onchange = () => {
          resep[tahap][oid] = { ...(resep[tahap][oid] || {}), aktif: inp.checked };
          gambarOperasi();
          cacah();
        };
        pil.appendChild(lab);
        // Tombolnya di LUAR <label>: di dalamnya, tiap klik pada tombol ikut
        // membalik saklarnya, karena label meneruskan klik ke input miliknya.
        if (angka.length) {
          const a = document.createElement('button');
          a.type = 'button';
          a.className = 'op-angka';
          const n = jumlahUbah(tahap, oid);
          a.innerHTML = `Angka${n ? `<span class="op-angka-n">${n}</span>` : ''} \u203a`;
          a.title = `${T('Atur angka ')}${meta.nama}`;
          a.onclick = () => { oidAtur = oid; gambarPopup(); };
          pil.appendChild(a);
        }
        wadah.appendChild(pil);
      }
    }
    if (!wadah.children.length) {
      wadah.innerHTML = T('<p class="op-hampa">Tidak ada operasi yang cocok.</p>');
    }
    cacah();

    function cacah() {
      const n = semua.filter((i) => aktif(tahap, i)).length;
      let c = el('op-cacah');
      if (!c) {
        c = document.createElement('span');
        c.className = 'op-cacah';
        c.id = 'op-cacah';
        el('op-judul').appendChild(c);
      }
      c.textContent = `${n} / ${semua.length} nyala`;
    }
  }

  el('op-cari').oninput = gambarPopup;
  el('op-bawaan').onclick = () => {
    if (oidAtur) {
      // Hanya angka operasi ini. Menyala atau matinya adalah keputusan lain,
      // dan membatalkannya sekalian berarti tombol ini melakukan dua hal yang
      // tidak diminta bersamaan.
      resep[tahapPopup][oidAtur] = { aktif: aktif(tahapPopup, oidAtur) };
      gambarPopup();
      gambarOperasi();
      return;
    }
    // Jaring pengaman: seluruh penyimpangan dibuang, katalog yang berlaku lagi.
    resep[tahapPopup] = {};
    gambarPopup();
    gambarOperasi();
  };

  // ------------------------------------------------------- langkah 6: buat
  function kumpulkanResep() {
    // Dibaca ulang di sini, bukan cuma mengandalkan handler change: kalau
    // radionya dipulihkan browser (muat ulang, kembali dari tab lain) tanpa
    // memicu change, resep akan terkirim dengan mode yang sudah tidak sesuai
    // dengan yang terlihat di layar.
    terapkanModeWarna();
    // Format anotasi per-versi (kosong = ikut projek). Dibaca ulang di sini,
    // seperti mode warna, supaya pemulihan radio oleh browser tak terlewat.
    const rf = wz.querySelector('input[name="wz-format"]:checked');
    resep.format = rf ? rf.value : '';
    resep.volume.per_gambar = Number(el('wz-salin').value) || 0;
    resep.volume.aug_negatif = el('wz-aug-neg') ? el('wz-aug-neg').checked : true;
    // Sakelar induk latar. Dibaca di sini, seperti fase lain, supaya resep
    // yang terkirim selalu sama dengan yang terlihat di layar. Mati berarti
    // tak ada pelat sama sekali, termasuk pelat bawaan aplikasi.
    resep.latar = el('wz-f-latar') ? el('wz-f-latar').checked : true;
    resep.latar_bawaan = resep.latar;
    resep.fase = {
      crop_zoom: { aktif: el('wz-f-crop').checked },
      balans_skala: { aktif: el('wz-f-skala').checked },
      balans_kelas: { aktif: el('wz-f-kelas').checked },
      porsi_negatif: { aktif: el('wz-f-neg').checked },
    };
    // Filter sumber: batch yang centangnya DILEPAS dibuang; tag yang dicentang
    // dibuang. Cuma berlaku untuk versi ini — dataset sumber tak tersentuh.
    resep.sumber = {
      batch_buang: [...document.querySelectorAll('.wz-fb:not(:checked)')]
        .map((c) => c.dataset.batch),
      tag_buang: [...document.querySelectorAll('.wz-ft:checked')]
        .map((c) => c.dataset.tag),
      buang_katalog: !!(el('wz-buang-katalog') && el('wz-buang-katalog').checked),
    };
    return resep;
  }

  const kirimResep = (url) => fetch(
    `${url}?split=${encodeURIComponent(rasioTeks())}`
    + `&belah=${encodeURIComponent(belahMode())}`,
    { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ resep: kumpulkanResep() }) })
    .then((r) => r.json()).catch(() => null);

  async function hitungPerkiraan() {
    const t = el('wz-tinjau');
    const daftar = (tahap) => Object.keys(katalog ? katalog[tahap] : {})
      .filter((i) => aktif(tahap, i))
      .map((i) => katalog[tahap][i].nama);
    // Fase lanjutan ikut ditinjau, dan itu bukan hiasan: keempatnya menyala
    // sejak awal dan justru merekalah yang paling banyak menambah gambar —
    // "Seimbangkan jumlah kelas" bisa melipatgandakan kelas minoritas. Tanpa
    // baris ini langkah 6 diam soal keempatnya, sehingga satu-satunya cara
    // tahu balancer sedang menyala adalah kembali ke langkah 5 dan membukanya.
    // Yang tidak aktif TETAP disebut, sebagai "mati": senyap tentang sesuatu
    // yang dimatikan terbaca sama dengan senyap karena tidak punya fiturnya.
    // Yang mati disebut di barisnya sendiri, dengan kata "mati" yang benar-
    // benar tertulis — bukan sekadar dicoret. Coretan cuma pembeda visual:
    // teksnya terbaca sama persis saat dipindai cepat atau dibacakan pembaca
    // layar, jadi "Seimbangkan jumlah kelas" yang dicoret gampang terbaca
    // sebagai menyala, yaitu kebalikan dari yang sebenarnya.
    const FASE = [['wz-f-crop', 'Crop & zoom'],
                  ['wz-f-skala', T('Seimbangkan ukuran objek')],
                  ['wz-f-kelas', T('Seimbangkan jumlah kelas')],
                  ['wz-f-neg', T('Pulihkan porsi sampel negatif')]];
    const nyala = FASE.filter(([id]) => el(id).checked).map(([, n]) => n);
    const mati = FASE.filter(([id]) => !el(id).checked).map(([, n]) => n);
    const fase = (nyala.join(', ') || T('semuanya dimatikan'))
      + (mati.length
        ? `<span class="wz-fase-mati">mati: ${mati.join(', ')}</span>` : '');
    // Baris Kelas: fakta persis dari pilihan di langkah 2, supaya pratinjau
    // menyebut kelas apa yang benar-benar masuk versi dan mana yang jadi latar.
    // Jumlah yang bertahan dihitung dari pilihannya sendiri (dibuang & digabung
    // sama-sama menghilangkan satu kelas), jadi selalu tepat.
    const daftarK = (sumber && sumber.daftar_kelas) || [];
    const uk = resep.pra.ubah_kelas || {};
    const petaK = uk.peta || {};
    const namaK = uk.nama || {};
    const latarK = daftarK.filter((k) => petaK[k.i] === null);
    const gabungK = daftarK.filter((k) => typeof petaK[k.i] === 'number');
    const renameK = daftarK.filter((k) => namaK[k.i] !== undefined);
    let kelasTinjau = '';
    if (daftarK.length) {
      const sisa = daftarK.length - latarK.length - gabungK.length;
      const det = [];
      if (latarK.length) det.push(`${latarK.map((k) => k.nama).join(', ')}${T(' &rarr; latar')}`);
      if (gabungK.length) det.push(`${gabungK.length} digabung`);
      if (renameK.length) det.push(T('%(a1)s diganti nama', {a1: renameK.length}));
      const teks = det.length ? T('%(a1)s dari %(a2)s kelas · %(a3)s', {a1: sisa, a2: daftarK.length, a3: det.join(' · ')})
                              : T('%(a1)s kelas, semua dipakai', {a1: daftarK.length});
      kelasTinjau = `<div><span>${T('Kelas')}</span><b>${teks}</b></div>`;
    }
    // Baris Latar: tinjauan langkah 6 harus menyebutnya, karena ia mengubah
    // isi gambar keluaran dan tidak kelihatan dari daftar fase mana pun.
    const pakaiLatar = el('wz-f-latar') ? el('wz-f-latar').checked : true;
    const latarTinjau = `<div><span>${T('Foto latar')}</span><b>${pakaiLatar
      ? T('ruang detektor')
      : T('tidak dipakai · crop/zoom dan seimbangkan ukuran ikut mati')}</b></div>`;
    t.innerHTML =
      kelasTinjau +
      latarTinjau +
      `<div><span>${T('Preprocessing')}</span><b>${daftar('pra').join(', ') || '-'}</b></div>` +
      `<div><span>${T('Augmentasi')}</span><b>${daftar('aug').join(', ') || T('dimatikan')}</b></div>` +
      `<div><span>${T('Salinan per gambar')}</span><b>${el('wz-salin').value}</b></div>` +
      `<div><span>${T('Fase lanjutan')}</span><b class="wz-fase-tinjau">${fase}</b></div>` +
      `<div><span>${T('Pembagian')}</span><b>${rasioTeks().replace(/,/g, ' / ')}</b></div>`;
    const kf = el('wz-kelas-final');
    if (kf) {
      kf.hidden = false;
      kf.innerHTML = T('<div class="wz-kf-judul">Kelas final (hasil)</div>')
        + '<div class="wz-kf-chips"><span class="halus">' + T('menyiapkan…') + '</span></div>';
    }
    el('wz-perkira').textContent = T('menghitung perkiraan…');
    const r = await kirimResep('/api/versi/estimasi');
    if (!r || !r.ok) { el('wz-perkira').textContent = (r && r.error) || 'gagal'; return; }
    // Daftar kelas FINAL dari server (sesudah buang/gabung/ganti nama), persis
    // isi data.yaml -- supaya user tahu kelas apa saja yang fiks masuk model,
    // dengan id (indeks) yang sama dengan yang dilatih.
    if (kf) {
      const kfEsc = (s) => String(s).replace(/[&<>"]/g, (c) =>
        ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
      const lst = r.kelas_final || [];
      if (lst.length) {
        kf.hidden = false;
        kf.innerHTML =
          `<div class="wz-kf-judul">${T('Kelas final (hasil) &middot; %(a1)s kelas masuk model',
              {a1: `<b>${lst.length}</b>`})}</div>`
          + '<div class="wz-kf-chips">'
          + lst.map((n, i) => `<span class="wz-kf-chip"><i>${i}</i>${kfEsc(n)}</span>`).join('')
          + '</div>';
      } else {
        kf.hidden = true;
      }
    }
    // Sumber kebenarannya server, bukan ingatan klien: sesi bisa saja sudah
    // punya rencana dari kunjungan sebelumnya di tab yang sama.
    if (belahMode() === 'bocor') {
      adaRencana = !!r.berencana;
      if (!adaRencana) { rencanaRasio = null; rencanaBaru = 0; }
      segarkanBelah();
    }
    // Sama seperti panel ekspor: rasio yang tidak terbaca tetap dipakai
    // sebagai bawaan, tetapi dikatakan di sebelah angka yang terpengaruh.
    const keluhan = r.rasio_pesan
      ? `<span class="split-warn">${r.rasio_pesan}</span><br>` : '';
    // Rasio yang diminta itu janji. Kalau pembagian gambar SUMBER tidak
    // mendekatinya, itu dikatakan di sini beserta sebabnya yang sebenarnya,
    // sebelum versinya dibangun -- bukan ditemukan sesudah 25 menit menulis
    // berkas, dan bukan diterangkan dengan augmentasi yang tidak
    // menyentuhnya.
    const rb = r.rasio_banding || null;
    const bandingMinta = rb && rb.pesan
      ? `<span class="split-warn">${rb.pesan}</span><br>` : '';
    // Tiga fase penambah menumpang pipeline augmentasi. Kalau seluruh
    // transform dimatikan di langkah 5, ketiganya tidak menghasilkan apa pun
    // — sementara sakelarnya di sana tetap tampak menyala dan tidak
    // menceritakan itu kepada siapa pun.
    const matiAug = r.ada_aug === false
      ? T('<span class="split-warn">Semua transform augmentasi dimatikan, jadi ')
        + T('Salinan per gambar, Seimbangkan jumlah kelas, dan Pulihkan porsi ')
        + T('sampel negatif ikut tidak berjalan.</span><br>') : '';
    el('wz-perkira').innerHTML = keluhan + bandingMinta + matiAug +
      `<b>${r.n.toLocaleString(LOCALE)}</b> ${T('gambar diperkirakan')} ` +
      T('(%(a1)s sumber + %(a2)s hasil), sekitar %(a3)s di disk. ',
        {a1: r.n_sumber.toLocaleString(LOCALE), a2: r.tambahan.toLocaleString(LOCALE),
         a3: `<b>${mb(r.byte)}</b>`}) +
      `${T('Disk sistem tersedia sekarang:')} <b>${mb(r.disk_kosong)}</b> ${T('kosong.')}` +
      (r.cukup ? '' : `<span class="split-warn"> ${T('Ruang tidak cukup untuk')} ` +
        `${T('versi ini (perlu sisa cadangan di atas ukuran versinya).')}</span>`) +
      `<span class="halus">${T('Perkiraan, bukan janji: berapa hasil augmentasi')} ` +
      `${T('yang ditolak penjaga keterbacaan baru diketahui saat dijalankan.')}</span>`;
    el('wz-buat').disabled = !r.cukup;
  }

  el('wz-buat').onclick = async () => {
    const tombol = el('wz-buat');
    if (tombol.disabled) return;
    // Panel kemajuan dibuka SEBELUM jawabannya ditunggu. /api/versi/mulai
    // memuat seluruh bahan, membelah train/valid/test, dan menghitung
    // ringkasannya sebelum menjawab: pada dataset puluhan ribu gambar itu
    // 30-40 detik. Selama itu tombolnya dulu tetap hijau dan tidak bergerak,
    // jadi orang menekannya berkali-kali -- dan setiap tekanan memulai satu
    // pembuatan versi lagi ke nomor yang sama. Tombol yang langsung mati plus
    // panel yang langsung muncul adalah separuh perbaikannya; separuh yang
    // lain ada di sisi server (buatversi.mulai_sekali dan pesan_nomor).
    tombol.disabled = true;
    const siap = () => {
      wz.querySelector('.wz-langkah').hidden = false;
      el('wz-kerja').hidden = true;
      tombol.disabled = false;
    };
    wz.querySelector('.wz-langkah').hidden = true;
    el('wz-kerja').hidden = false;
    el('wz-kerja-judul').textContent = T('Menyiapkan versi baru…');
    el('wz-fill').style.width = '0%';
    el('wz-persen').textContent = '0%';
    el('wz-fase').textContent = T('Menyiapkan: memuat bahan dan membelah ')
      + T('train/valid/test. Pada dataset besar ini bisa sampai satu menit.');
    const c = encodeURIComponent(el('wz-catatan').value || '');
    const r = await fetch(
      `/api/versi/mulai?split=${encodeURIComponent(rasioTeks())}&catatan=${c}`
      + `&belah=${encodeURIComponent(belahMode())}`,
      { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ resep: kumpulkanResep() }) })
      .then((x) => x.json()).catch(() => null);
    if (!r || !r.ok) { siap(); alert((r && r.error) || T('gagal memulai')); return; }
    el('wz-nama').value = 'v' + r.nomor;
    el('wz-kerja-judul').textContent = `${T('Membuat v')}${r.nomor}…`;
    pantauKerja();
  };

  function pantauKerja() {
    const jam = setInterval(async () => {
      const k = await fetch('/api/versi/kemajuan').then((r) => r.json()).catch(() => null);
      if (!k) return;
      const p = Math.max(0, Math.min(100, k.persen || 0));
      el('wz-fill').style.width = p + '%';
      el('wz-persen').textContent = p.toFixed(0) + '%';
      el('wz-fase').textContent =
        (k.fase_nama || '') + (k.fase_ke ? ` (${k.fase_ke}/${k.fase_dari})` : '')
        + (k.dipulangkan
           ? ` \u00b7 ${k.dipulangkan}${T(' dikembalikan ke Anotasi')}` : '');
      if (k.selesai) { clearInterval(jam); location.reload(); }
      if (k.batal) { clearInterval(jam); location.reload(); }
      if (k.galat) {
        clearInterval(jam);
        el('wz-fase').textContent = T('Gagal: ') + k.galat;
      }
    }, 700);
  }
  el('wz-batal').onclick = () => {
    if (confirm(T('Hentikan pembuatan versi? Hasil setengah jadi dibuang.'))) {
      fetch('/api/versi/batal', { method: 'POST' });
    }
  };

  // ------------------------------------------- foto latar ruang detektor
  //
  // Pelat projek DITAMBAHKAN ke pelat bawaan, tidak menggantikannya, dan
  // angkanya disebutkan supaya orang tahu berapa yang sebenarnya dipakai.
  // Pratinjaunya sengaja menampilkan PELAT JADI, bukan foto yang tadi
  // diunggah: yang perlu dinilai mata adalah hasil olahannya — bantalan
  // terbuang, warna dinetralkan, terang divariasikan — dan kalau yang
  // ditunjukkan fotonya sendiri, kekeliruan di ketiga langkah itu tidak
  // Sakelar induk "Pakai foto latar ruang detektor": satu tempat yang
  // menyetel checkbox, penampakan panelnya, dan resepnya sekaligus — supaya
  // ketiganya tidak bisa berbeda satu sama lain.
  function setLatar(on) {
    const cb = el('wz-f-latar');
    if (cb) cb.checked = !!on;
    const isi = el('wz-latar-isi');
    if (isi) isi.hidden = !on;
    resep.latar = !!on;
    resep.latar_bawaan = !!on;
    catatanLatar();
  }

  // Dua fase ini MENEMPEL objek ke pelat ruang detektor, jadi tanpa pelat
  // keluarannya objek kecil di tengah bidang satu warna. Peringatan tertulis
  // saja tidak cukup: dicoba sekali, dan coca-cola v2 tetap jadi dengan
  // sekitar 52.000 dari 265.401 gambar berlatar polos. Jadi keduanya dimatikan
  // DAN dikunci selama latarnya mati, dengan sebabnya tertulis di sebelahnya.
  // Sisi server menolak hal yang sama (lihat Pekerjaan.latar_mati), supaya
  // resep lama atau permintaan langsung tidak bisa menembusnya.
  const FASE_BUTUH_PELAT = [
    ['wz-f-crop', 'Crop & zoom'],
    ['wz-f-skala', T('Seimbangkan ukuran objek')],
  ];
  // Keadaan terakhir sebelum dikunci, supaya menyalakan latarnya lagi
  // mengembalikan pilihan orang, bukan memaksa semuanya menyala.
  const faseSimpan = {};

  function catatanLatar() {
    const ket = el('wz-latar-ket');
    const pakai = el('wz-f-latar') ? el('wz-f-latar').checked : true;
    FASE_BUTUH_PELAT.forEach(([id]) => {
      const cb = el(id);
      if (!cb) return;
      const baris = cb.closest('label');
      if (!pakai) {
        if (!cb.disabled) faseSimpan[id] = cb.checked;
        cb.checked = false;
        cb.disabled = true;
      } else if (cb.disabled) {
        cb.disabled = false;
        cb.checked = faseSimpan[id] !== undefined ? faseSimpan[id] : true;
      }
      if (baris) baris.classList.toggle('sk-kunci', !pakai);
    });
    if (!ket) return;
    ket.hidden = pakai;
    if (!pakai) {
      ket.innerHTML = T('<b>Crop &amp; zoom</b> dan <b>Seimbangkan ukuran objek</b> ')
        + T('ikut mati, dan tidak bisa dinyalakan selama ini mati. Keduanya bekerja ')
        + T('dengan menempel objek ke foto ruang detektor; tanpa foto itu, ')
        + T('keluarannya objek kecil di tengah bidang satu warna. Latar polos ')
        + T('sebanyak itu gampang dihafal model dan tidak mengajarkan apa pun ')
        + T('tentang ruangan sungguhan.');
    }
  }

  // Bawaan sakelarnya: NYALA cuma kalau projek ini sudah punya foto ruang
  // detektornya sendiri. Projek yang belum pernah mengunggah satu pun tidak
  // boleh diam-diam kemasukan 9 pelat ruang RVM bawaan aplikasi — itu yang
  // terjadi di coca-cola, yang pelatnya nol tapi crop/zoom tetap menempel
  // objeknya ke ruang detektor. Disetel SEKALI; pilihan orang dan pilihan
  // preset sesudahnya tidak ditimpa.
  let latarDisetel = false;

  // pernah terlihat.
  async function gambarLatar() {
    const wadah = el('lt-daftar');
    const info = el('lt-info');
    if (!wadah) return;
    const r = await fetch('/api/latar').then((x) => x.json()).catch(() => null);
    if (!r || !r.ok) {
      wadah.innerHTML = '';
      info.textContent = (r && r.error) || T('gagal membaca foto latar');
      return;
    }
    wadah.innerHTML = r.foto.map((f) => `
      <figure class="lt-kartu">
        <img src="/api/latar/pratinjau?nama=${encodeURIComponent(f.nama)}&t=${Date.now()}"
             alt="${T('Pelat latar dari %(berkas)s', {berkas: f.nama})}">
        <figcaption><span class="lt-mode-cap">${
          f.mode === 'asli' ? T('warna asli') : T('dinetralkan')}</span>
          <button class="lt-buang" type="button" data-nama="${f.nama}"
            title="${T("Hapus foto latar ini")}">&times;</button></figcaption>
      </figure>`).join('');
    const sisa = r.maks - r.foto.length;
    el('lt-berkas').disabled = sisa <= 0;
    document.querySelector('.lt-pilih').classList.toggle('lt-penuh', sisa <= 0);
    info.textContent = r.foto.length
      ? T('%(a1)s pelat dari %(a2)s foto, dipakai bersama ', {a1: r.n_pelat, a2: r.foto.length})
        + `${r.n_bawaan}${T(' pelat default')}`
        + (sisa > 0 ? T(' · bisa tambah %(a1)s lagi', {a1: sisa}) : T(' · sudah penuh'))
      : T('Belum ada. Selama sakelarnya nyala, augmentasi memakai ')
        + `${r.n_bawaan}${T(' pelat default aplikasi.')}`;
    if (!latarDisetel) {
      latarDisetel = true;
      setLatar(r.foto.length > 0);
    }
    wadah.querySelectorAll('.lt-buang').forEach((b) => {
      b.onclick = async () => {
        if (!confirm(T('Hapus foto latar %(a1)s? Pelat yang dibuat ', {a1: b.dataset.nama})
                     + T('darinya ikut hilang.'))) return;
        await fetch(`/api/latar/buang?nama=${encodeURIComponent(b.dataset.nama)}`,
                    { method: 'POST' });
        gambarLatar();
      };
    });
  }

  // Keterangan mode ditulis di sini, bukan di templat, supaya ia berubah
  // mengikuti pilihan yang sedang aktif. Dua kalimat yang menjelaskan
  // AKIBATNYA, bukan cara kerjanya: yang perlu diputuskan orang adalah mana
  // yang cocok untuk ruangannya.
  const KET_MODE = {
    netral: T('Warna lampu pada foto dibuang, lalu tiap pelat diberi sedikit ')
      + T('variasi suhu warna. Pilih ini kalau lampu ruangan berganti-ganti ')
      + T('warna. Augmentasi akan menambahkan warna lampunya sendiri, dan ')
      + T('warna yang terlanjur terekam di foto akan bertumpuk dengannya.'),
    asli: T('Warna foto tidak disentuh sama sekali; yang berubah hanya ')
      + T('terang-gelapnya. Pilih ini kalau lampu ruangan memang selalu satu ')
      + T('warna itu dan pelatnya perlu persis seperti aslinya.'),
  };
  function modeLatar() {
    const r = document.querySelector('#lt-mode input:checked');
    return r ? r.value : 'netral';
  }
  if (el('lt-mode')) {
    const perbarui = () => {
      el('lt-ket').textContent = KET_MODE[modeLatar()];
      el('lt-mode').querySelectorAll('.seg-opt').forEach((o) => {
        o.toggleAttribute('data-on', o.querySelector('input').checked);
      });
    };
    el('lt-mode').addEventListener('change', perbarui);
    perbarui();
  }

  if (el('lt-berkas')) {
    el('lt-berkas').onchange = async (ev) => {
      const berkas = [...ev.target.files];
      ev.target.value = '';
      const info = el('lt-info');
      for (const f of berkas) {
        info.textContent = T('mengunggah %(a1)s…', {a1: f.name});
        const r = await fetch(
          `/api/latar?name=${encodeURIComponent(f.name)}`
          + `&mode=${encodeURIComponent(modeLatar())}`,
          { method: 'PUT', body: f }).then((x) => x.json()).catch(() => null);
        // Berhenti di kegagalan pertama, dengan sebabnya: melanjutkan diam-diam
        // membuat orang mengira semuanya masuk padahal batasnya sudah kena.
        if (!r || !r.ok) {
          info.textContent = (r && r.error) || T('gagal mengunggah');
          break;
        }
      }
      gambarLatar();
    };
    gambarLatar();
    const sw = el('wz-f-latar');
    if (sw) sw.onchange = () => { latarDisetel = true; setLatar(sw.checked); };
    FASE_BUTUH_PELAT.forEach(([id]) => {
      const c = el(id);
      // Pilihan orang selagi sakelarnya nyala adalah yang dipulihkan nanti.
      if (c) c.addEventListener('change', () => {
        if (!c.disabled) faseSimpan[id] = c.checked;
      });
    });
  }

  // Kalau halaman dibuka saat masih ada pekerjaan berjalan, susul saja.
  // muatSumber() tidak jalan di jalur ini, jadi Nama versi + judul diisi dari
  // nomor yang sudah dicatat pekerjaannya — kalau tidak, keduanya kosong.
  fetch('/api/versi/kemajuan').then((r) => r.json()).then((k) => {
    if (k && k.jalan) {
      wz.hidden = false;
      el('vs-mulai').hidden = true;
      wz.querySelector('.wz-langkah').hidden = true;
      el('wz-kerja').hidden = false;
      if (k.nomor) {
        el('wz-nama').value = 'v' + k.nomor;
        el('wz-kerja-judul').textContent = `${T('Membuat v')}${k.nomor}…`;
      } else {
        // Nomornya baru dicatat sesudah persiapan beres, jadi halaman yang
        // dibuka di tengah persiapan belum punya nomor untuk disebut.
        el('wz-kerja-judul').textContent = T('Menyiapkan versi baru…');
      }
      pantauKerja();
    }
  }).catch(() => {});
})();
