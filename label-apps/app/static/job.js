/*
 * Rincian job: memilih gambar, lalu memindahkannya ke dataset.
 *
 * Melabeli dan menyatakan selesai sengaja dua tindakan terpisah. Yang pertama
 * dilakukan berkali-kali sambil ragu; yang kedua sekali dan berakibat, karena
 * isi dataset itulah yang nanti di-splitting, diberi versi, dan diekspor.
 *
 * Saringan (tab, kelas) dan paginasi dikerjakan DI SERVER — lihat job.html dan
 * routers/tugas.py. Halaman ini dulu merender seluruh isi job sekali jalan
 * lalu menyaringnya di peramban; pada job 11.409 gambar itu berarti HTML 15,8
 * MB dan sebelas ribu permintaan thumbnail sekaligus. Yang tersisa di sini
 * cuma memilih kartu di halaman yang sedang tampil dan menekan aksinya.
 */
(() => {
  const $ = (id) => document.getElementById(id);
  const isi = $('jb-isi');
  if (!isi || !$('jb-kisi')) return;

  const BOLEH = isi.dataset.boleh === '1';
  // "Keluarkan dari dataset" & "Hapus dari projek" = pengelolaan media, hanya
  // pemilik/Editor (boleh_unggah). Pelabel job ini boleh menandai/memasukkan,
  // tapi tidak mengeluarkan/menghapus -- jadi dua tombol itu disembunyikan,
  // bukan dibiarkan muncul lalu ditolak rutenya.
  const BOLEH_UNGGAH = isi.dataset.unggah === '1';
  // Hanya kartu di halaman yang sedang tampil. Tidak ada lagi yang tersembunyi
  // oleh saringan: yang tidak cocok saringan tidak dikirim server sama sekali.
  const ubin = [...document.querySelectorAll('.jb-ubin')];

  // Menu kelas: buka/tutup saja. Isinya form GET yang disubmit tombol
  // "Terapkan" — penyaringannya di server, jadi di sini tidak ada lagi logika
  // sembunyi-tampilkan.
  // Dua menu dengan perilaku yang sama persis: kelas, dan tag/unggahan.
  // Satu badan untuk keduanya, bukan dua salinan -- salinan kedua adalah cara
  // paling mudah membuat Escape bekerja di satu menu dan tidak di menu lain.
  for (const [idMenu, idTombol] of [['jb-menu-kelas', 'jb-kelas-tombol'],
                                    ['jb-menu-tag', 'jb-tag-tombol']]) (() => {
    const menu = $(idMenu);
    if (!menu) return;
    const tombol = $(idTombol);
    if (!tombol) return;
    // aria-expanded DIPERBARUI. Templatnya menjanjikan atribut itu sejak dulu
    // tetapi nilainya tak pernah berubah, jadi pembaca layar selalu diberi
    // tahu menunya tertutup termasuk saat terbuka -- lebih buruk daripada
    // tidak mencantumkannya sama sekali. Escape menutup dan mengembalikan
    // fokus ke tombolnya.
    const setel = (buka) => {
      menu.toggleAttribute('data-buka', buka);
      tombol.setAttribute('aria-expanded', buka ? 'true' : 'false');
    };
    tombol.onclick = (ev) => {
      ev.stopPropagation(); setel(!menu.hasAttribute('data-buka'));
    };
    menu.addEventListener('keydown', (ev) => {
      if (ev.key !== 'Escape') return;
      ev.stopPropagation(); setel(false); tombol.focus();
    });
    menu.addEventListener('click', (ev) => ev.stopPropagation());
    document.addEventListener('click', () => menu.removeAttribute('data-buka'));
  })();

  if (!BOLEH) return;

  // Sembunyikan tombol pengelolaan media untuk yang bukan pemilik/Editor.
  if (!BOLEH_UNGGAH) {
    const k = $('jb-keluarkan'); if (k) k.hidden = true;
    const h = $('jb-hapus'); if (h) h.hidden = true;
  }

  const terpilih = () => ubin.filter(
    u => u.querySelector('.jb-pilih') && u.querySelector('.jb-pilih').checked);

  function perbarui() {
    const n = terpilih().length;
    $('jb-terpilih').textContent = n ? `${n} dipilih` : T('0 dipilih');
    // Tombolnya menyebut angkanya. "Tambahkan ke dataset" tanpa jumlah membuat
    // orang menghitung sendiri centangnya sebelum berani menekan.
    $('jb-masukkan').textContent = n
      ? T('Tambahkan %(a1)s ke dataset', {a1: n})
                                     : T('Tambahkan ke dataset');
    $('jb-masukkan').disabled = !n;
    $('jb-keluarkan').disabled = !n || !BOLEH_UNGGAH;
    $('jb-latar').textContent = n ? T('Tandai %(a1)s latar', {a1: n})
                                 : T('Tandai latar');
    $('jb-latar').disabled = !n;
    $('jb-batal-latar').disabled = !n;
    $('jb-hapus').textContent = n ? T('Hapus %(a1)s dari projek', {a1: n}) : T('Hapus dari projek');
    $('jb-hapus').disabled = !n || !BOLEH_UNGGAH;
    const semua = $('jb-centang-semua');
    semua.checked = n > 0 && n === ubin.length;
    semua.indeterminate = n > 0 && n < ubin.length;
  }

  for (const u of ubin) {
    const c = u.querySelector('.jb-pilih');
    if (c) c.addEventListener('change', perbarui);
  }

  $('jb-centang-semua').addEventListener('change', (e) => {
    for (const u of ubin) {
      const c = u.querySelector('.jb-pilih');
      if (c) c.checked = e.target.checked;
    }
    perbarui();
  });

  // Shift+klik memilih seluruh rentang, sama seperti grid dataset. Seluruh
  // ubin di sini adalah label (.jb-gambar), jadi Shift+klik di gambarnya pun
  // ikut. pilihRentang global didefinisikan di app.js yang dimuat lebih dulu.
  pilihRentang($('jb-kisi'), '.jb-pilih', perbarui);

  async function pindahkan(keluarkan) {
    const dipilih = terpilih();
    if (!dipilih.length) return;

    // Gambar yang BELUM dianotasi tidak boleh masuk dataset — bukan ditanyakan
    // lalu tetap dikirim, tetapi disingkirkan dari yang dikirim. `data-label`
    // '1' berarti sudah dianotasi TERMASUK latar (gambar tanpa objek yang
    // memang sah); yang tersisih hanya yang benar-benar belum dikerjakan.
    // Server menjaga hal yang sama; penyaringan di sini supaya orang tahu lebih
    // dulu berapa yang dilewati, bukan mendapati angkanya berubah diam-diam.
    let kirim = dipilih;
    if (!keluarkan) {
      const polos = dipilih.filter(u => u.dataset.label !== '1');
      if (polos.length) {
        kirim = dipilih.filter(u => u.dataset.label === '1');
        if (!kirim.length) {
          alert(T('%(a1)s gambar yang dipilih belum dianotasi.\n\n', {a1: polos.length})
            + T('Hanya gambar yang sudah dianotasi, berlabel atau ditandai ')
            + T('latar, yang bisa masuk dataset. Anotasi dulu, atau tandai latar ')
            + T('kalau memang tanpa objek.'));
          return;
        }
        if (!confirm(T('%(a1)s dari %(a2)s gambar belum ', {a1: polos.length, a2: dipilih.length})
            + T('dianotasi dan akan dilewati.\n\nMasukkan %(a1)s gambar ', {a1: kirim.length})
            + T('yang sudah dianotasi ke dataset?'))) return;
      }
    }

    const tombol = keluarkan ? $('jb-keluarkan') : $('jb-masukkan');
    tombol.disabled = true;
    const pr = Progres.mulai(
      keluarkan ? T('Mengeluarkan %(a1)s gambar dari dataset', {a1: kirim.length})
                : T('Memasukkan %(a1)s gambar ke dataset', {a1: kirim.length}),
      { di: $('jb-jalur') });
    pr.taktentu('menyimpan');
    let j;
    try {
      j = await send('/api/tugas/dataset', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        // lepas_tugas:false -- gambarnya TINGGAL di job ini. Yang dilepas
        // cuma keanggotaan dataset, jadi ia kembali terhitung "siap ke
        // dataset" di kartu batch yang sama. Dulu penugasannya ikut lepas,
        // dan gambarnya keluar dari kartu batch induknya lalu jatuh ke
        // "Belum ditugaskan" seolah tak pernah ada yang mengerjakannya.
        // Yang memang bermaksud melepas keduanya adalah tombol "Kembalikan
        // ke Anotasi" di grid Dataset, dan ia mengatakannya di konfirmasi.
        body: JSON.stringify({ gambar: kirim.map(u => u.dataset.path),
                               keluarkan: !!keluarkan, lepas_tugas: false }),
      });
    } catch (e) { pr.gagal(T('Gagal menghubungi server')); tombol.disabled = false; return; }
    if (!j.ok) { pr.gagal(j.error); tombol.disabled = false; return; }

    pr.selesai(keluarkan
      ? T('%(a1)s gambar keluar dari dataset, kembali siap ke dataset', {a1: j.dikeluarkan})
      : T('%(a1)s gambar masuk dataset', {a1: j.ditambah}));
    setTimeout(() => location.reload(), 800);
  }

  /*
   * Hapus dari projek: pindahkan gambar terpilih ke tempat sampah projek.
   *
   * Bisa dipulihkan, bukan hilang — tetapi tetap destruktif: berkasnya pindah
   * dari folder yang dipindai, jadi ia lenyap dari grid, job, dan dataset
   * seketika. Karena itu ditanyakan dulu, dengan angkanya, dan tombolnya
   * berwarna bahaya.
   */
  async function hapus() {
    const dipilih = terpilih();
    if (!dipilih.length) return;
    if (!confirm(
        T('Hapus %(a1)s gambar dari projek?\n\n', {a1: dipilih.length})
        + T('Gambar dan anotasinya dipindah ke tempat sampah projek. Bisa ')
        + T('dipulihkan dari sana, tetapi hilang dari grid, tugas, dan dataset.'))) return;

    $('jb-hapus').disabled = true;
    const pr = Progres.mulai(T('Menghapus %(a1)s gambar dari projek', {a1: dipilih.length}),
                             { di: $('jb-jalur') });
    pr.taktentu(T('memindahkan ke sampah'));
    let j;
    try {
      j = await send('/api/tugas/hapus-gambar', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ gambar: dipilih.map(u => u.dataset.path) }),
      });
    } catch (e) { pr.gagal(T('Gagal menghubungi server')); $('jb-hapus').disabled = false; return; }
    if (!j.ok) { pr.gagal(j.error); $('jb-hapus').disabled = false; return; }

    pr.selesai(T('%(a1)s gambar dipindah ke sampah', {a1: j.dibuang})
               + (j.ditolak ? ` · ${j.ditolak}${T(' ditolak (bukan jatah sendiri)')}` : ''));
    setTimeout(() => location.reload(), 800);
  }

  /*
   * Tandai latar: nyatakan gambar terpilih tidak berisi objek apa pun.
   *
   * Contoh negatif, dan ia ikut terekspor sebagai berkas label kosong. Karena
   * itu ia MENULIS anotasi, dan servernya memeriksa tiap gambar satu per satu
   * dengan penjaga yang sama seperti menyimpan bentuk.
   */
  async function latar(lepas) {
    const dipilih = terpilih();
    if (!dipilih.length) return;

    // Gambar yang sudah berisi objek DITOLAK server, bukan dikosongkan
    // (annotations.mark_background). Dikatakan apa adanya di sini: "akan
    // membuang objeknya" akan membuat orang membatalkan tindakan yang
    // sebenarnya aman, dan diam soal itu membuat mereka mengira gagal.
    const berisi = lepas ? []
      : dipilih.filter(u => u.dataset.label === '1' && u.dataset.bg !== '1');
    if (berisi.length && !confirm(
        T('%(a1)s dari %(a2)s gambar yang dipilih sudah ', {a1: berisi.length, a2: dipilih.length})
        + T('berisi objek, dan itu akan dilewati. Objeknya tidak dihapus.\n\n')
        + T('Tandai %(a1)s', {a1: dipilih.length - berisi.length})
        + T(' sisanya sebagai latar?'))) return;

    const tombol = lepas ? $('jb-batal-latar') : $('jb-latar');
    tombol.disabled = true;
    const pr = Progres.mulai(
      lepas ? T('Melepas tanda latar dari %(a1)s gambar', {a1: dipilih.length})
            : T('Menandai %(a1)s gambar sebagai latar', {a1: dipilih.length}),
      { di: $('jb-jalur') });
    pr.taktentu('menyimpan');
    let j;
    try {
      j = await send('/api/latar', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ gambar: dipilih.map(u => u.dataset.path),
                               lepas: !!lepas }),
      });
    } catch (e) { pr.gagal(T('Gagal menghubungi server')); tombol.disabled = false; return; }
    if (!j.ok) { pr.gagal(j.error); tombol.disabled = false; return; }

    // Yang ditolak disebutkan, tidak ditelan. Satu daftar bisa memuat gambar
    // milik pelabel lain, dan diam soal itu membuat orang mengira semuanya
    // berhasil.
    pr.selesai(T('%(a1)s gambar %(a2)s latar', {a1: j.n, a2: lepas ? T('lepas dari') : T('ditandai')})
               + (j.ditolak ? ` · ${j.ditolak}${T(' ditolak (bukan jatah sendiri)')}` : ''));
    setTimeout(() => location.reload(), 800);
  }

  $('jb-masukkan').onclick = () => pindahkan(false);
  $('jb-keluarkan').onclick = () => pindahkan(true);
  $('jb-latar').onclick = () => latar(false);
  $('jb-batal-latar').onclick = () => latar(true);
  $('jb-hapus').onclick = hapus;
  perbarui();
})();

/* Pemilih urutan: ganti pilihan langsung memuat ulang dengan `s` baru, sambil
   mempertahankan seluruh saringan yang sedang berlaku. Dibangun dari URL
   halaman ini sendiri, bukan dari daftar kunci kedua yang bisa tertinggal. */
(function () {
  const sel = document.querySelector('[data-jb-urut]');
  if (!sel) return;
  sel.addEventListener('change', () => {
    const u = new URL(location.href);
    if (sel.value && sel.value !== 'nama') u.searchParams.set('s', sel.value);
    else u.searchParams.delete('s');
    u.searchParams.delete('hal');      // urutan baru -> mulai dari halaman 1
    location.href = u.toString();
  });
})();
