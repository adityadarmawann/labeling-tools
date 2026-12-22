/*
 * Papan anotasi: menu kelola per kartu.
 *
 * "Tugaskan ulang" memakai dialog: ketik username ANNOTATE/email -> Periksa ->
 * kalau akunnya ada tinggal tugaskan (anggota) atau jadikan pelabel dulu (bukan
 * anggota); kalau belum ada, buatkan undangan link lewat email. Tidak menebar
 * seluruh daftar akun/email tim. Catatan & judul tetap prompt(): teks bebas.
 */
(() => {
  const isi = document.getElementById('an-isi');
  if (!isi) return;
  // Mengundang/menambah ORANG BARU ke projek hanya hak pemilik (boleh_kelola);
  // Editor (boleh_bagi saja) tetap bisa memindah tugas antar ANGGOTA yang sudah
  // ada. Tanpa flag ini dialog menawarkan "jadikan pelabel"/"buat undangan"
  // yang rutenya pasti ditolak owner-only -- menyesatkan di tengah alur.
  const KELOLA = isi.dataset.kelola === '1';

  // ---- pesan yang bertahan melewati location.reload()
  /* Kartu batch yang gambarnya sudah tidak ada cuma hilang kalau halamannya
     dimuat ulang, tetapi memuat ulang menghapus toast biasa sebelum sempat
     terbaca. Pesannya dititipkan ke sessionStorage (per-tab) lalu
     ditampilkan sesudah halaman barunya siap. */
  const KUNCI_PESAN = 'labelapp_pesan_papan';
  function toastSesudahMuat(m) {
    try { sessionStorage.setItem(KUNCI_PESAN, String(m || '')); }
    catch (e) { toast(m); }          // mode privat: tampilkan seadanya
  }
  (() => {
    let m = '';
    try {
      m = sessionStorage.getItem(KUNCI_PESAN) || '';
      if (m) sessionStorage.removeItem(KUNCI_PESAN);
    } catch (e) { return; }
    if (m) toast(m);
  })();

  // ---- buka/tutup menu
  for (const b of document.querySelectorAll('.an-titik')) {
    b.onclick = (ev) => {
      ev.stopPropagation();
      const m = b.closest('.an-menu');
      const buka = m.hasAttribute('data-buka');
      // Menu lain ditutup lebih dulu: dua menu terbuka sekaligus membuat
      // tindakan yang diklik jadi ambigu bagi yang melihatnya.
      document.querySelectorAll('.an-menu[data-buka]')
        .forEach(x => x.removeAttribute('data-buka'));
      if (!buka) m.setAttribute('data-buka', '');
    };
  }
  document.addEventListener('click', () => {
    document.querySelectorAll('.an-menu[data-buka]')
      .forEach(x => x.removeAttribute('data-buka'));
  });
  for (const m of document.querySelectorAll('.an-menu .menu-isi')) {
    m.addEventListener('click', ev => ev.stopPropagation());
  }

  // ---- masukkan borongan yang sudah dianotasi tetapi belum ditugaskan
  for (const b of document.querySelectorAll('.an-siap')) {
    b.onclick = async () => {
      const batch = b.dataset.siap || '';
      // Tombol "Masukkan semua" (an-siap-semua) = seluruh batch; tombol kartu =
      // HANYA batch itu (termasuk "" = tanpa nama unggahan).
      const semua = b.classList.contains('an-siap-semua');
      const n = (b.textContent.match(/\d+/) || [''])[0];
      // Ditanyakan lebih dulu karena akibatnya tidak terlihat di halaman ini:
      // gambarnya pindah ke Dataset, dan sejak itu ikut terekspor.
      if (!confirm(T('Masukkan %(a1)s gambar yang sudah dianotasi ke dataset?\n\n', {a1: n})
                   + T('Gambarnya pindah ke halaman Dataset dan ikut terekspor. ')
                   + T('Bisa dikeluarkan lagi lewat halaman tugasnya.'))) return;
      b.disabled = true;
      const j = await send('/api/tugas/dataset-siap', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ batch, semua }),
      });
      if (!j.ok) { toast(j.error); b.disabled = false; return; }
      toast(T('%(a1)s gambar masuk dataset', {a1: j.ditambah}));
      location.reload();
    };
  }

  /* Buang hasil auto-label yang belum diverifikasi, sebatch atau sejob.
     Dipisahkan dari "Hapus batch": yang itu membuang GAMBARNYA, yang ini cuma
     anotasi yang ditulis AI dan gambarnya tetap di tempatnya, siap dicoba
     lagi dengan resep yang berbeda. */
  for (const b of document.querySelectorAll('.an-buang-ai')) {
    b.onclick = async () => {
      const n = b.dataset.n || '';
      const nama = b.dataset.nama || 'ini';
      if (!confirm(T('Buang %(a1)s hasil AI dari "%(a2)s"?\n\n', {a1: n, a2: nama})
                   + T('Gambarnya TIDAK dihapus, hanya anotasi yang ditulis AI ')
                   + T('dan belum kamu verifikasi. Yang sudah kamu simpan ')
                   + T('sendiri tidak ikut terbuang.\n\n')
                   + T('Berkasnya dipindahkan, bukan dihapus, jadi masih bisa ')
                   + T('dikembalikan dari folder penyimpanannya.'))) return;
      b.disabled = true;
      const ds = (document.getElementById('an-isi') || {}).dataset
        ? document.getElementById('an-isi').dataset.ds || '' : '';
      const badan = { ds };
      if (b.dataset.buangJob) badan.job = b.dataset.buangJob;
      else badan.batch = b.dataset.buangBatch || '';
      const j = await send('/api/tugas/buang-ai', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(badan),
      });
      if (!j.ok) { toastSesudahMuat(j.error); location.reload(); return; }
      toastSesudahMuat(T('%(a1)s anotasi AI dibuang (%(a2)s objek)',
        {a1: j.dibuang, a2: j.bentuk})
        + (j.dilindungi ? T(' · %(a1)s dilindungi karena sudah kamu sentuh', {a1: j.dilindungi}) : '')
        + (j.folder ? T(' · tersimpan di %(a1)s', {a1: j.folder}) : ''));
      location.reload();
    };
  }

  for (const b of document.querySelectorAll('.an-hapus-batch')) {
    b.onclick = async () => {
      const batch = b.dataset.hapusBatch || '';
      const n = b.dataset.n || '';
      const nama = b.dataset.nama || T('batch ini');
      // Ke tempat sampah, bisa dipulihkan — tetapi tetap ditanya: ia membuang
      // SELURUH batch sekaligus, dan akibatnya tidak langsung terlihat di papan.
      if (!confirm(T('Hapus %(a1)s gambar dari batch "%(a2)s"?\n\n', {a1: n, a2: nama})
                   + T('Berkasnya pindah ke tempat sampah projek dan bisa ')
                   + T('dipulihkan. Gambar yang ditugaskan ke orang LAIN atau sudah ')
                   + T('masuk dataset dilindungi (tidak ikut terhapus).'))) return;
      b.disabled = true;
      // `ds` ikut dikirim supaya penghapusan tetap jalan walau sesi server
      // kehilangan projek yang terbuka (mis. tepat sesudah deploy/restart).
      const ds = (document.getElementById('an-isi') || {}).dataset
        ? document.getElementById('an-isi').dataset.ds || '' : '';
      const j = await send('/api/tugas/hapus-batch', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ batch, ds }),
      });
      if (!j.ok) {
        // Gagal di sini hampir selalu berarti papan yang terbuka sudah tidak
        // sesuai keadaan server: gambarnya baru saja dibuang, ditugaskan ke
        // orang lain, atau masuk dataset. Dulu halamannya TIDAK dimuat ulang
        // saat gagal, jadi kartu yang gambarnya sudah tak ada menetap di layar
        // dan setiap klik berikutnya mengulang galat yang sama tanpa akhir --
        // batchnya tampak tak bisa dihapus padahal sudah terhapus sejak klik
        // pertama.
        toastSesudahMuat(j.error);
        location.reload();
        return;
      }
      toastSesudahMuat(T('%(a1)s gambar dibuang ke tempat sampah', {a1: j.dibuang})
            + (j.dilindungi ? T(' · %(a1)s dilindungi (orang lain/dataset)', {a1: j.dilindungi}) : ''));
      location.reload();
    };
  }

  async function kirim(url, pesan) {
    const j = await post(url);
    if (!j.ok) { toast(j.error); return false; }
    toast(pesan);
    location.reload();
    return true;
  }

  // ---- tindakan
  for (const b of document.querySelectorAll('.menu-aksi[data-aksi]')) {
    b.onclick = async () => {
      const id = b.dataset.id;
      const kartu = b.closest('.an-kartu');
      const q = (s) => '/api/tugas/ubah?id=' + encodeURIComponent(id) + s;

      if (b.dataset.aksi === 'pelabel') {
        // Popup daftar akun (bisa dicari), bukan prompt() isian manual.
        return bukaTugaskan(id, kartu.dataset.pelabel || '');
      }

      if (b.dataset.aksi === 'prelabel') {
        return bukaPrelabel(id);
      }

      if (b.dataset.aksi === 'autolabel') {
        return bukaAutolabel({ tid: id });
      }

      if (b.dataset.aksi === 'catatan') {
        const el = kartu.querySelector('.an-catatan');
        const v = prompt(T('Catatan untuk pelabelnya:'), el ? el.textContent.trim() : '');
        if (v === null) return;
        return kirim(q('&catatan=' + encodeURIComponent(v)), T('Catatan disimpan'));
      }

      if (b.dataset.aksi === 'judul') {
        const el = kartu.querySelector('.an-kartu-judul');
        const v = prompt(T('Judul tugas ini:'), el ? el.textContent.trim() : '');
        if (v === null) return;
        return kirim(q('&judul=' + encodeURIComponent(v)), T('Judul diganti'));
      }

      if (b.dataset.aksi === 'bubar') {
        const siapa = kartu.dataset.pelabel || T('orang ini');
        // Membubarkan TIDAK menghapus label yang sudah dibuat. Dikatakan di
        // pertanyaannya, karena "yakin?" tanpa akibat yang jelas membuat orang
        // menebak.
        if (!confirm(T('Bubarkan tugas %(a1)s?\n\n', {a1: siapa})
                     + T('Label yang sudah dibuat tetap ada. Gambarnya kembali ke ')
                     + T('kolom "Belum ditugaskan" dan bisa dibagikan lagi.'))) return;
        return kirim('/api/tugas/bubarkan?id=' + encodeURIComponent(id),
                     T('Tugas dibubarkan'));
      }

      if (b.dataset.aksi === 'kirim') {
        return kirimKeProjek(id, b.dataset.judul || '');
      }
    };
  }

  // ---- kirim gambar satu job ke projek lain milik sendiri (disalin).
  // Sumbernya tak berubah; gambar mendarat di "Belum ditugaskan" tujuan sbg batch
  // senama judul job, siap dianotasi di sana. Anotasinya ikut kalau dipilih.
  async function kirimKeProjek(id, judul) {
    const dsNama = isi.dataset.ds || '';
    const d = await send('/api/projek/daftar');
    const lain = ((d && d.projek) || []).filter((x) => x && x.nama && x.nama !== dsNama);
    if (!lain.length) { toast(T('Belum ada projek lain untuk dikirimi')); return; }
    const pil = await pilihProjek({
      judul: T('Kirim gambar "%(a1)s" ke projek lain', {a1: judul}),
      keterangan: T('Gambarnya DISALIN. Job ini di sini tidak berubah, dan ')
        + T('gambar yang sudah ada di tujuan tidak ditimpa. Di projek tujuan, ')
        + T('gambarnya mendarat di kolom "Belum ditugaskan" sebagai satu batch ')
        + T('bernama sama dengan judul job ini, belum ditugaskan ke siapa pun.'),
      daftar: lain,
      aksi: T('Kirim ke sini'),
      labelKet: T('Anotasi hanya ikut untuk gambar yang benar-benar baru di ')
        + T('tujuan, supaya label orang lain di sana tak tertimpa.'),
    });
    if (!pil) return;
    toast(T('Menyalin gambar ke ') + pil.tujuan + '…');
    const j = await send('/api/tugas/kirim-ke-projek', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ job: id, tujuan: pil.tujuan, ds: dsNama,
                             label: !!pil.label }),
    });
    if (!j || !j.ok) { toast((j && j.error) || T('gagal mengirim')); return; }
    // Nama batch dan kolomnya ikut disebut. Tanpa keduanya pesan ini benar
    // tetapi tidak menolong: orang menutupnya, membuka projek tujuan, lalu
    // mencari kartu di kolom "Dikerjakan" dengan nama job yang ia kirim, dan
    // tidak menemukan apa pun. Gambarnya ada, di kolom lain, dengan nama yang
    // tidak ia duga.
    toast(T('%(a1)s gambar disalin ke %(a2)s', {a1: j.disalin, a2: j.tujuan})
          + (j.batch ? T(' sebagai batch "%(a1)s" di kolom Belum ditugaskan', {a1: j.batch}) : '')
          + (j.label ? T(' · %(a1)s label ikut', {a1: j.label_ikut}) : '')
          + (j.tag_ikut ? T(' · %(a1)s gambar bertag ikut', {a1: j.tag_ikut}) : '')
          + (j.sudah_ada ? T(' · %(a1)s sudah ada di sana', {a1: j.sudah_ada}) : ''));
  }

  // ---- dialog "Tugaskan ulang": periksa username/email lalu tugaskan/undang --
  const tgDlg = document.getElementById('tg-dlg');
  let tgId = '';
  let tgKini = '';
  const tgEsc = (s) => String(s).replace(/[&<>"]/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const tgPesan = (html) => { const b = document.getElementById('tg-hasil'); if (b) b.innerHTML = html; };
  function tgTutup() { if (tgDlg) tgDlg.hidden = true; }

  function bukaTugaskan(id, kini) {
    if (!tgDlg) return;
    tgId = id; tgKini = kini || '';
    tgDlg.hidden = false;
    const q = document.getElementById('tg-q');
    if (q) q.value = '';
    tgPesan('');
    if (q) setTimeout(() => q.focus(), 30);
  }

  async function tgPeriksa() {
    const q = (document.getElementById('tg-q').value || '').trim();
    if (!q) { toast(T('Isi username ANNOTATE atau email dulu')); return; }
    tgPesan('<p class="halus" style="padding:12px 20px">' + T('memeriksa…') + '</p>');
    const j = await send('/api/tugas/periksa-akun?q=' + encodeURIComponent(q));
    if (!j || !j.ok) {
      tgPesan('<p class="halus" style="padding:12px 20px">'
        + tgEsc((j && j.error) || T('gagal memeriksa')) + '</p>');
      return;
    }
    if (j.ada) tgRenderKetemu(j);
    else tgRenderTakAda(j, q);
  }

  // Akun ADA: tombol tugaskan (anggota) / jadikan pelabel + tugaskan (bukan).
  function tgRenderKetemu(a) {
    const kini = a.akun === tgKini;
    const badge = a.peran
      ? `<span class="tg-badge">${tgEsc(a.peran)}</span>`
      : T('<span class="tg-badge tg-badge-luar">bukan anggota</span>');
    // Bukan anggota + bukan pemilik projek: menambahkannya butuh hak kelola
    // yang tak dimiliki Editor. Tawarkan penjelasan, bukan tombol yang gagal.
    const tombol = kini
      ? T('<span class="halus">Tugas ini sudah di akun tersebut.</span>')
      : (!a.anggota && !KELOLA)
        ? T('<span class="halus">Hanya pemilik projek yang bisa menambahkan orang ')
          + T('baru. Minta pemilik menambahkannya dulu, lalu tugaskan ke sini.</span>')
        : `<button class="wz-tbl wz-tbl-pri" type="button" id="tg-ok">${
          a.anggota ? T('Tugaskan ke sini') : T('Jadikan pelabel &amp; tugaskan')}</button>`;
    tgPesan(`<div class="tg-kartu"><div class="tg-nama"><b>${tgEsc(a.nama)}</b> `
      + `<span class="halus">@${tgEsc(a.akun)}</span></div>${badge}</div>`
      + `<div class="tg-aksi">${tombol}</div>`);
    const ok = document.getElementById('tg-ok');
    if (ok) ok.onclick = () => tgTugaskan(a);
  }

  async function tgTugaskan(a) {
    const ok = document.getElementById('tg-ok');
    if (ok) ok.disabled = true;
    if (!a.anggota) {   // beri akses dulu; menugaskan saja tak memberi akses
      const u = await send('/api/tugas/undang?akun=' + encodeURIComponent(a.akun)
        + '&peran=pelabel&akses=semua', { method: 'POST' });
      if (!u || !u.ok) { toast((u && u.error) || T('gagal menambahkan anggota')); if (ok) ok.disabled = false; return; }
    }
    tgTutup();
    kirim('/api/tugas/ubah?id=' + encodeURIComponent(tgId)
      + '&pelabel=' + encodeURIComponent(a.akun),
      T('Tugas dipindahkan ke ') + (a.nama || a.akun));
  }

  // Akun TAK ADA: kalau yang diketik email -> buat undangan (link); kalau
  // username -> minta email.
  function tgRenderTakAda(j, q) {
    if (!j.email) {
      tgPesan(`<div class="tg-kartu"><div><b>"${tgEsc(q)}"</b> ${T('tidak ditemukan.')}</div></div>`
        + T('<p class="halus" style="padding:4px 20px">Itu bukan username terdaftar. ')
        + T('Untuk mengundang orang baru, masukkan <b>email</b>-nya.</p>'));
      return;
    }
    if (!KELOLA) {
      // Orang baru = undangan, dan itu hak pemilik projek. Editor diberi tahu,
      // bukan ditawari tombol undang yang pasti ditolak owner-only.
      tgPesan(`<div class="tg-kartu"><div>Email <b>${tgEsc(j.email)}</b> ${T('belum punya akun.')}</div></div>`
        + T('<p class="halus" style="padding:4px 20px">Hanya pemilik projek yang bisa ')
        + T('mengundang orang baru. Minta pemilik mengundangnya, lalu tugaskan ke sini.</p>'));
      return;
    }
    tgPesan(`<div class="tg-kartu"><div>Email <b>${tgEsc(j.email)}</b> ${T('belum punya akun.')}</div></div>`
      + T('<div class="tg-aksi"><button class="wz-tbl wz-tbl-pri" type="button" id="tg-undang">Buat undangan</button></div>')
      + T('<p class="halus" style="padding:0 20px 8px">Dibuatkan link undangan untuk ')
      + T('dibagikan. Setelah dia bergabung, tugaskan lagi tugas ini.</p>'));
    const b = document.getElementById('tg-undang');
    if (b) b.onclick = async () => {
      b.disabled = true;
      const r = await send('/api/tugas/undang-email?email=' + encodeURIComponent(j.email)
        + '&peran=pelabel&akses=semua', { method: 'POST' });
      if (!r || !r.ok) { toast((r && r.error) || T('gagal membuat undangan')); b.disabled = false; return; }
      if (r.sudah_terdaftar) {   // ternyata sudah punya akun -> langsung tugaskan
        tgTutup();
        kirim('/api/tugas/ubah?id=' + encodeURIComponent(tgId)
          + '&pelabel=' + encodeURIComponent(r.akun), T('Tugas dipindahkan ke ') + r.akun);
        return;
      }
      const kepala = r.terkirim
        ? `${T('Undangan sudah DIKIRIM ke')} <b>${tgEsc(j.email)}</b>${T('. Link cadangan:')}`
        : `${T('Link undangan dibuat untuk')} <b>${tgEsc(j.email)}</b>${T('. Email belum')} `
          + T('terkirim otomatis, jadi bagikan link ini:');
      tgPesan(`<div class="tg-kartu"><div>${kepala}</div></div>`
        + `<div class="tg-aksi"><input class="op-cari" id="tg-link" readonly value="${tgEsc(r.tautan)}">`
        + '<button class="wz-tbl wz-tbl-sek" type="button" id="tg-salin">' + T('Salin') + '</button></div>');
      const inp = document.getElementById('tg-link');
      if (inp) inp.onfocus = () => inp.select();
      const s = document.getElementById('tg-salin');
      if (s) s.onclick = async () => {
        try { await navigator.clipboard.writeText(r.tautan); toast(T('Link disalin')); }
        catch (e) { if (inp) { inp.focus(); inp.select(); } toast(T('Tekan Ctrl+C untuk menyalin')); }
      };
    };
  }

  if (tgDlg) {
    tgDlg.querySelectorAll('[data-tg-tutup]').forEach((x) => { x.onclick = tgTutup; });
    const pb = document.getElementById('tg-periksa');
    if (pb) pb.onclick = tgPeriksa;
    const q = document.getElementById('tg-q');
    if (q) q.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') { ev.preventDefault(); tgPeriksa(); }
    });
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape' && !tgDlg.hidden) tgTutup();
    });
  }

  // ---- dialog "Pre-label dengan AI": model terlatih memprediksi gambar yang
  // BELUM teranotasi pada satu tugas, hasilnya tinggal diverifikasi. --------
  const plDlg = document.getElementById('pl-dlg');
  let plTid = '';
  let plTimer = null;
  const plEsc = (s) => String(s).replace(/[&<>"]/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const plEl = (id) => document.getElementById(id);

  function plHenti() { if (plTimer) { clearInterval(plTimer); plTimer = null; } }
  function plTutup() { plHenti(); if (plDlg) plDlg.hidden = true; }

  async function bukaPrelabel(id) {
    if (!plDlg) return;
    plTid = id;
    plHenti();
    plDlg.hidden = false;
    plEl('pl-maju').innerHTML = '';
    plEl('pl-batal').hidden = true;
    const mulai = plEl('pl-mulai');
    mulai.disabled = true; mulai.textContent = T('Memuat model…');
    const sel = plEl('pl-model'); sel.innerHTML = '';
    const j = await send('/api/prelabel/model');
    if (!j || !j.ok || !j.model || !j.model.length) {
      sel.innerHTML = T('<option value="">(belum ada model terlatih)</option>');
      plEl('pl-maju').innerHTML = '<p class="halus" style="padding:12px 16px">'
        + T('Belum ada model terlatih di projek ini. Latih dulu lewat tab ')
        + T('Training (dari gambar yang sudah dilabeli), lalu kembali ke sini.</p>');
      mulai.textContent = T('Mulai');
      return;
    }
    sel.innerHTML = j.model.map((m) => '<option value="' + m.nomor + '">'
      + T('Latihan L') + m.nomor + (m.versi != null ? T(' (versi v') + m.versi + ')' : '')
      + ' — ' + ((m.kelas || []).length) + T(' kelas</option>')).join('');
    mulai.textContent = T('Mulai'); mulai.disabled = false;
  }

  /*
   * Rincian "dilewati". Satu angka gabungan tak memberi petunjuk apa-apa:
   * gambar yang modelnya memang tak menemukan apa pun berarti ganti
   * prompt/model, sedangkan gambar yang tak boleh ditulis berarti minta akses.
   * Dua tindakan yang sama sekali berbeda, dan dulu dilaporkan dengan kalimat
   * yang sama persis.
   */
  function rincianLewat(m) {
    const n = m.dilewati || 0;
    if (!n) return '';
    const bagian = [];
    if (m.kosong) bagian.push(m.kosong + T(' tanpa objek ditemukan'));
    if (m.ditolak) bagian.push(m.ditolak + T(' tanpa izin tulis'));
    return ', ' + n + ' dilewati'
      + (bagian.length ? ' (' + bagian.join(', ') + ')' : '');
  }

  function plPantau() {
    plHenti();
    const box = plEl('pl-maju');
    plTimer = setInterval(async () => {
      const j = await send('/api/prelabel/kemajuan');
      const m = (j && j.maju) || {};
      if (m.galat) {
        box.innerHTML = '<p class="bad" style="padding:12px 16px">'
          + plEsc(m.galat) + '</p>'; plSelesai(); return;
      }
      if (m.dibatalkan) {
        box.innerHTML = T('<p class="halus" style="padding:12px 16px">Dibatalkan.</p>');
        plSelesai(); return;
      }
      if (m.selesai) {
        box.innerHTML = '<div style="padding:12px 16px"><p><b>' + T('Selesai.') + '</b> '
          + (m.diproses || 0) + T(' gambar diisi, ') + (m.objek || 0) + T(' objek')
          + rincianLewat(m) + '.</p>'
          + '<button class="wz-tbl wz-tbl-pri" type="button" onclick="location.reload()">'
          + T('Muat ulang untuk melihat</button></div>');
        plSelesai(); return;
      }
      const pct = m.persen || 0;
      box.innerHTML = '<div style="padding:12px 16px"><p class="halus">'
        + plEsc(m.fase_nama || 'Memproses') + ' — ' + pct + '%'
        + (m.total ? (' (' + (m.diproses || 0) + '/' + m.total + ')') : '')
        + '</p><div class="pl-bar"><i style="width:' + pct + '%"></i></div></div>';
    }, 1000);
  }

  function plSelesai() {
    plHenti();
    plEl('pl-batal').hidden = true;
    const mulai = plEl('pl-mulai');
    if (mulai) mulai.disabled = false;
  }

  if (plDlg) {
    plEl('pl-mulai').addEventListener('click', async () => {
      const nomor = plEl('pl-model').value;
      if (!nomor) { toast(T('Pilih model dulu')); return; }
      const batas = parseInt(plEl('pl-batas').value || '1000', 10);
      const conf = parseFloat(plEl('pl-conf').value || '0.25');
      plEl('pl-mulai').disabled = true;
      const j = await send('/api/prelabel/mulai', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tid: plTid, nomor: parseInt(nomor, 10), batas, conf }),
      });
      if (!j || !j.ok) {
        toast((j && j.error) || T('gagal memulai'));
        plEl('pl-mulai').disabled = false; return;
      }
      plEl('pl-batal').hidden = false;
      plPantau();
    });
    plEl('pl-batal').addEventListener('click', async () => {
      await send('/api/prelabel/batal', { method: 'POST' });
      toast(T('Membatalkan…'));
    });
    for (const x of plDlg.querySelectorAll('[data-pl-tutup]')) {
      x.addEventListener('click', plTutup);
    }
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape' && !plDlg.hidden) plTutup();
    });
  }

  // ---- Auto-label tanpa latih (zero-shot YOLO-World / SAM 3) --------------
  const azDlg = document.getElementById('az-dlg');
  let azScope = null;       // {tid: id} untuk satu job, atau {batch: nama} sebatch
  let azTimer = null;
  const azEl = (id) => document.getElementById(id);
  const azEsc = (s) => String(s).replace(/[&<>"]/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  function azHenti() { if (azTimer) { clearInterval(azTimer); azTimer = null; } }
  function azTutup() { azHenti(); if (azDlg) azDlg.hidden = true; }
  function azSelesai() {
    azHenti();
    azEl('az-batal').hidden = true;
    const mulai = azEl('az-mulai');
    if (mulai) mulai.disabled = false;
  }

  // Tiap centang sumber -> blok konfigurasinya.
  const AZ_KO = { 'az-s-terlatih': 'az-terlatih',
                  'az-s-eksternal': 'az-ko-eksternal',
                  'az-s-zeroshot': 'az-ko-zeroshot',
                  'az-s-gdino': 'az-ko-gdino' };
  /* Yang dimatikan KENDALINYA, bukan bloknya.
   *
   * Dulu blok yang tak dicentang diberi kelas .mati yang memasang
   * pointer-events:none, dan kolom nama objek tinggal di dalam blok
   * Zero-shot. Jadi mematikan Zero-shot membuat kolom itu tak bisa diketik
   * sama sekali, padahal GroundingDINO membacanya -- resep "recall tinggi"
   * mustahil disetel. Kolomnya kini naik ke tingkat kelompok, dan yang
   * diredupkan cuma isi blok sumbernya sendiri.
   *
   * Sekalian: kedua <select> model LEPAS dari disabled. Keduanya ditulis
   * disabled di markup dan tak pernah dinyalakan, jadi memilih latihan mana
   * atau model .pt mana yang dipakai memang tidak pernah bisa. */
  function azToggle(cbId) {
    const blok = azEl(AZ_KO[cbId]);
    const nyala = azEl(cbId).checked;
    blok.classList.toggle('mati', !nyala);
    const kendali = blok.matches('select,input')
      ? [blok] : [...blok.querySelectorAll('select,input,button')];
    for (const k of kendali) {
      if (k.type !== 'file') k.disabled = !nyala;
    }
  }

  function azIsiInfo(j, resetCek) {
    azEl('az-model').innerHTML = (j.teks || []).map((m) => {
      // Catatan menang atas keterangan unduhan: model yang tak mengunduh apa
      // pun bisa tetap berbiaya, dan biaya itu yang perlu dibaca di sini.
      const unduh = m.catatan ? ' — ' + m.catatan
        : (m.terunduh ? '' : T(' — unduh ~') + (m.unduh_mb || '?') + T(' MB sekali'));
      const bentuk = m.bentuk === 'polygon' ? 'poligon' : 'kotak';
      return '<option value="' + azEsc(m.model) + '"'
        + (m.model === j.model_bawaan ? ' selected' : '') + '>'
        + azEsc(m.nama || m.model) + ' (' + bentuk + ')' + azEsc(unduh) + '</option>';
    }).join('');
    const ter = j.terlatih || [];
    azEl('az-terlatih').innerHTML = ter.length
      ? ter.map((m) => '<option value="' + m.nomor + '" data-kelas="'
          + ((m.kelas || []).length) + '">Latihan L' + m.nomor
          + (m.versi != null ? ' (v' + m.versi + ')' : '') + ' — '
          + ((m.kelas || []).length) + T(' kelas</option>')).join('')
      : T('<option value="">(belum ada model terlatih)</option>');
    const ext = j.eksternal || [];
    azEl('az-eksternal').innerHTML = ext.length
      ? ext.map((m) => '<option value="' + azEsc(m.nama) + '">' + azEsc(m.nama)
          + (m.task ? ' (' + azEsc(m.task) + ')' : '') + '</option>').join('')
      : T('<option value="">(belum ada model diunggah)</option>');
    if (!azEl('az-prompt').value) {
      azEl('az-prompt').value = (j.prompt_bawaan || []).join(', ');
    }
    // Kelas yang sudah ada di projek, supaya nama kelas hasil bisa DIPILIH.
    // Mengetik dari nol tiap kali bukan cuma lambat: satu huruf berbeda
    // melahirkan kelas kembar yang baru ketahuan jauh di kemudian hari.
    const dl = azEl('az-kelas-daftar');
    if (dl) {
      dl.innerHTML = (j.kelas || [])
        .map((k) => '<option value="' + azEsc(k) + '"></option>').join('');
      azEl('az-kelas-ket').textContent = (j.kelas || []).length
        ? T('Pilih salah satu dari ') + (j.kelas || []).length + T(' kelas projek, ')
          + T('atau ketik nama baru. Dikosongkan berarti memakai nama dari model ')
          + T('atau dari nama objek yang dicari.')
        : T('Projek ini belum punya kelas, jadi ketik sendiri namanya. ')
          + T('Dikosongkan berarti memakai nama dari model atau dari nama objek ')
          + T('yang dicari.');
    }
    // GroundingDINO hanya ditawarkan kalau paketnya ada (server GPU).
    const gd = !!j.groundingdino_siap;
    azEl('az-src-gdino-lbl').hidden = !gd;
    azEl('az-ko-gdino').hidden = !gd;
    if (resetCek) {
      // Bawaan masuk akal: zero-shot nyala; model terlatih nyala kalau ada.
      azEl('az-s-zeroshot').checked = true;
      azEl('az-s-terlatih').checked = ter.length > 0;
      azEl('az-s-eksternal').checked = false;
      azEl('az-s-gdino').checked = false;      // opt-in (lebih noisy)
      for (const id of Object.keys(AZ_KO)) azToggle(id);
    }
  }

  /* Keterangan lingkup: selain "belum", hasilnya DITAMBAHKAN ke yang sudah
     ada, bukan menggantinya. Itu satu-satunya hal yang bisa mengejutkan dari
     pilihan ini, jadi disebut di sebelahnya, bukan di dokumentasi. */
  let azCacah = null;        // {sasaran: {total, boleh}} dari /info

  const azAngka = (n) => Number(n).toLocaleString(LOCALE);

  /* Berapa gambar yang akan dikerjakan, untuk pilihan "Kerjakan" yang sedang
     dipilih. Tanpa angka ini "berhenti setelah 1000 gambar" cuma tebakan
     tanpa jangkar, dan satu-satunya cara tahu lingkupnya kosong adalah
     menjalankannya dulu lalu membaca "0 diproses". */
  function azKetSasaran() {
    const v = azEl('az-sasaran').value;
    const ket = azEl('az-sasaran-ket');
    const c = azCacah && azCacah[v];
    const tambah = v === 'belum' ? ''
      : T(' Bentuk baru ditambahkan ke yang sudah ada, bukan menggantinya.');
    if (!c) { ket.textContent = tambah.trim(); azMulaiSiap(); return; }
    let t = azAngka(c.total) + T(' gambar');
    // Gambar yang tak boleh ditulis akun ini tetap masuk lingkup lalu
    // dilewati saat jalan. Disebut di sini, bukan baru muncul di hasil.
    if (c.boleh < c.total) {
      t += ', ' + azAngka(c.total - c.boleh) + T(' di antaranya tak bisa kamu tulis');
    }
    ket.textContent = t + tambah;
    azMulaiSiap();
  }

  /* Mulai hanya menyala kalau permintaannya memang akan lolos di server:
     ada gambarnya, dan ada sumbernya. Alasannya ditaruh di sebelah tombol,
     bukan di toast yang baru muncul sesudah ditekan. */
  function azMulaiSiap() {
    const mulai = azEl('az-mulai');
    if (!mulai || mulai.textContent === 'Memuat…') return;
    const v = azEl('az-sasaran').value;
    const c = azCacah && azCacah[v];
    const adaSumber = ['az-s-terlatih', 'az-s-eksternal', 'az-s-zeroshot',
                       'az-s-gdino'].some((id) => azEl(id).checked);
    let sebab = '';
    if (c && c.boleh === 0) {
      sebab = c.total === 0
        ? T('Tidak ada gambar yang cocok. Ganti pilihan "Kerjakan".')
        : T('Semua gambar di lingkup ini tidak bisa kamu tulis.');
    } else if (!adaSumber) {
      sebab = T('Pilih dulu satu sumber.');
    }
    azEl('az-sebab').textContent = sebab;
    mulai.disabled = !!sebab;
  }

  for (const id of ['az-s-terlatih', 'az-s-eksternal', 'az-s-zeroshot',
                    'az-s-gdino']) {
    const el = azEl(id);
    if (el) el.addEventListener('change', azMulaiSiap);
  }
  for (const id of ['az-kelas-nama', 'az-bentuk', 'az-terlatih',
                    'az-s-terlatih', 'az-s-gdino', 'az-prompt',
                    'az-s-zeroshot']) {
    const el = azEl(id);
    if (el) el.addEventListener('change', azAwas);
    if (el && el.tagName === 'INPUT' && el.type === 'text') {
      el.addEventListener('input', azAwas);
    }
  }
  if (azEl('az-sasaran')) azEl('az-sasaran').addEventListener('change', azKetSasaran);

  async function bukaAutolabel(scope) {
    if (!azDlg) return;
    azScope = scope;          // {tid} atau {batch}
    azHenti();
    azDlg.hidden = false;
    azPanduan(false);          // selalu mulai dari setelan, bukan panduan basi
    azEl('az-maju').innerHTML = '';
    azEl('az-batal').hidden = true;
    azEl('az-unggah-status').textContent = '';
    const mulai = azEl('az-mulai');
    mulai.disabled = true; mulai.textContent = T('Memuat…');
    // Lingkup ikut dikirim: cacahnya harus cacah gambar JOB/BATCH ini,
    // bukan seluruh projek.
    const q = new URLSearchParams();
    if (azScope && azScope.tid) q.set('tid', azScope.tid);
    if (azScope && azScope.batch != null) q.set('batch', azScope.batch);
    const j = await send('/api/autolabel/info'
      + (q.toString() ? '?' + q.toString() : ''));
    if (!j || !j.ok) {
      azEl('az-maju').innerHTML = '<p class="bad" style="padding:12px 16px">'
        + azEsc((j && j.error) || T('gagal memuat')) + '</p>';
      mulai.textContent = T('Mulai'); return;
    }
    azCacah = (j.cacah && Object.keys(j.cacah).length) ? j.cacah : null;
    azIsiInfo(j, true);
    mulai.textContent = T('Mulai');
    /* Dua keadaan membuat dialog ini tak bisa dipakai sama sekali, dan dulu
       dua-duanya baru ketahuan SESUDAH Mulai ditekan: orang menyetel sumber,
       ambang dan nama kelas lebih dulu, lalu dijawab satu baris merah.
       Projek kerangka bahkan tak pernah disebut di antarmuka sama sekali --
       penolakannya hanya hidup di dalam pekerja. */
    if (azHalang(j)) { mulai.disabled = true; return; }
    azKetSasaran();      // mengisi cacah lalu menilai tombol Mulai
    azAwas();
  }

  /* Panduan. Menggantikan isian supaya bisa dibaca tanpa terpotong kotak
     setelan, dan tombol Mulai ikut dimatikan selama dibaca: menekan Mulai
     dari balik panduan berarti menjalankan setelan yang sedang tak terlihat. */
  let azTerhalang = false;

  function azPanduan(buka) {
    const pan = azEl('az-panduan');
    const tbl = azEl('az-bantu');
    if (!pan || !tbl) return;
    pan.hidden = !buka;
    tbl.setAttribute('aria-expanded', buka ? 'true' : 'false');
    // Saat terhalang (projek kerangka / training jalan), isian memang sudah
    // disembunyikan azHalang; jangan dimunculkan kembali saat panduan ditutup.
    azEl('az-atur').hidden = buka || azTerhalang;
    const mulai = azEl('az-mulai');
    if (buka) { mulai.disabled = true; } else if (!azTerhalang) { azMulaiSiap(); }
    if (buka) pan.scrollTop = 0;
  }

  if (azEl('az-bantu')) {
    azEl('az-bantu').addEventListener('click', () => {
      azPanduan(azEl('az-panduan').hidden);
    });
  }
  if (azEl('az-panduan-tutup')) {
    azEl('az-panduan-tutup').addEventListener('click', () => azPanduan(false));
  }

  /* Pesan yang MENGGANTI seluruh isian. Mengembalikan true kalau dialog ini
     memang tak bisa dipakai sekarang. */
  function azHalang(j) {
    const kotak = azEl('az-halang');
    const atur = azEl('az-atur');
    let html = '';
    if (j.jenis === 'kerangka') {
      html = T('<b>Projek kerangka (pose) belum bisa auto-label gabungan.</b> ')
        + T('Pakai "Pre-label dengan AI", yang memakai model pose projek ini.');
    } else if (j.training_aktif) {
      html = T('<b>Training sedang berjalan di server ini</b>, jadi auto-label ')
        + T('dinonaktifkan sampai selesai. Anotasi manual tetap bisa.');
    }
    kotak.innerHTML = html;
    kotak.hidden = !html;
    azTerhalang = !!html;
    atur.hidden = azTerhalang || !azEl('az-panduan').hidden;
    return azTerhalang;
  }

  /* Peringatan yang hanya muncul saat pasangan pilihannya memang bikin
     kejutan. Keduanya dulu terjadi diam-diam. */
  function azAwas() {
    const nama = (azEl('az-kelas-nama').value || '').trim();
    const nKelas = parseInt(azEl('az-terlatih').selectedOptions.length
      ? (azEl('az-terlatih').selectedOptions[0].dataset.kelas || '0') : '0', 10);
    const pakaiTerlatih = azEl('az-s-terlatih').checked;
    const wKelas = azEl('az-awas-kelas');
    // Satu nama dipakai untuk SEMUA objek dari SEMUA sumber. Pada model
    // berkelas banyak itu melenyapkan taksonominya tanpa sepatah kata pun.
    if (nama && pakaiTerlatih && nKelas > 1) {
      wKelas.textContent = T('Semua objek dari semua sumber akan diberi nama "')
        + nama + '", termasuk ' + nKelas + T(' kelas milik model terlatih.');
      wKelas.hidden = false;
    } else { wKelas.hidden = true; }

    // Beberapa nama objek dalam satu jalan. Kotaknya tetap benar, tetapi
    // kelasnya tersebar acak: diukur di projek paragon, 40 dari 40 objek
    // dapat kelas yang salah meski kedua produknya jelas berbeda bentuknya.
    // Satu nama per jalan membuat semuanya dapat kelas yang sama, dan yang
    // perlu dibetulkan tangan tinggal yang minoritas.
    const wPrompt = azEl('az-awas-prompt');
    const pakaiTeks = azEl('az-s-zeroshot').checked || azEl('az-s-gdino').checked;
    const nNama = (azEl('az-prompt').value || '').split(',')
      .map((x) => x.trim()).filter(Boolean).length;
    if (pakaiTeks && nNama > 1) {
      wPrompt.textContent = T('Ada ') + nNama + T(' nama objek di satu jalan. ')
        + T('Kotaknya tetap benar, tetapi kelasnya tidak bisa dipercaya: model ')
        + T('teks kerap keliru memilih di antara beberapa nama sekaligus, ')
        + T('bahkan untuk benda yang jelas berbeda. Isi satu nama saja, lalu ')
        + T('jalankan lagi untuk nama berikutnya.');
      wPrompt.hidden = false;
    } else { wPrompt.hidden = true; }

    const wBentuk = azEl('az-awas-bentuk');
    const bentuk = azEl('az-bentuk').value;
    if (bentuk === 'kotak' && azEl('az-s-gdino').checked) {
      wBentuk.textContent = T('Dengan bentuk "kotak", SAM tidak dijalankan, jadi ')
        + T('hasil GroundingDINO tetap kotak.');
      wBentuk.hidden = false;
    } else { wBentuk.hidden = true; }
  }

  function azPantau() {
    azHenti();
    const box = azEl('az-maju');
    azTimer = setInterval(async () => {
      const j = await send('/api/autolabel/kemajuan');
      const m = (j && j.maju) || {};
      if (m.galat) {
        box.innerHTML = '<p class="bad" style="padding:12px 16px">'
          + azEsc(m.galat) + '</p>'; azSelesai(); return;
      }
      if (m.dibatalkan) {
        box.innerHTML = T('<p class="halus" style="padding:12px 16px">Dibatalkan.</p>');
        azSelesai(); return;
      }
      if (m.selesai) {
        box.innerHTML = '<div style="padding:12px 16px"><p><b>' + T('Selesai.') + '</b> '
          + (m.diproses || 0) + T(' gambar diisi, ') + (m.objek || 0) + T(' objek')
          + rincianLewat(m) + '.</p>'
          + '<button class="wz-tbl wz-tbl-pri" type="button" onclick="location.reload()">'
          + T('Muat ulang untuk melihat</button></div>');
        azSelesai(); return;
      }
      const pct = m.persen || 0;
      box.innerHTML = '<div style="padding:12px 16px"><p class="halus">'
        + azEsc(m.fase_nama || 'Memproses') + ' — ' + pct + '%'
        + (m.total ? (' (' + (m.diproses || 0) + '/' + m.total + ')') : '')
        + '</p><div class="pl-bar"><i style="width:' + pct + '%"></i></div></div>';
    }, 1000);
  }

  if (azDlg) {
    // Centang sumber -> redupkan/terangkan konfigurasinya.
    for (const id of Object.keys(AZ_KO)) {
      azEl(id).addEventListener('change', () => azToggle(id));
    }

    // Unggah .pt: PUT berkas, lalu segarkan daftar model diunggah + pilih.
    azEl('az-file').addEventListener('change', async () => {
      const f = azEl('az-file').files[0];
      if (!f) return;
      const st = azEl('az-unggah-status');
      st.textContent = T('Mengunggah ') + f.name + '…';
      try {
        const r = await fetch('/api/autolabel/model-unggah?nama='
                              + encodeURIComponent(f.name), { method: 'PUT', body: f });
        const j = await r.json();
        if (!j || !j.ok) { st.textContent = T('Gagal: ') + ((j && j.error) || ''); return; }
        st.textContent = T('Terunggah: ') + j.nama;
        const info = await send('/api/autolabel/info');
        if (info && info.ok) {
          azIsiInfo(info, false);
          azEl('az-s-eksternal').checked = true; azToggle('az-s-eksternal');
          azEl('az-eksternal').value = j.nama;
        }
      } catch (e) { st.textContent = T('Gagal unggah'); }
      azEl('az-file').value = '';
    });

    azEl('az-mulai').addEventListener('click', async () => {
      const sumber = [];
      // Nama kelas hasil: satu nilai untuk SATU jalan, bukan per sumber.
      // Satu jalan auto-label mengerjakan satu sasaran ("objeknya", lalu
      // "logonya"), jadi semua sumber yang dicentang sedang mencari benda
      // yang sama dan harus menuliskan nama kelas yang sama.
      const kelasNama = (azEl('az-kelas-nama').value || '').trim();
      // Ambang model .pt TERPISAH dari ambang zero-shot, dan benar-benar
      // dikirim: dulu kedua sumber model tidak mengirim conf sama sekali,
      // jadi nilainya selalu jatuh ke 0,25 bawaan server apa pun isinya.
      const confModel = parseFloat(azEl('az-conf-model').value || '0.25');
      if (azEl('az-s-terlatih').checked && azEl('az-terlatih').value) {
        sumber.push({ jenis: 'terlatih',
                      nomor: parseInt(azEl('az-terlatih').value, 10),
                      conf: confModel, kelas_nama: kelasNama });
      }
      if (azEl('az-s-eksternal').checked && azEl('az-eksternal').value) {
        sumber.push({ jenis: 'eksternal', nama: azEl('az-eksternal').value,
                      conf: confModel, kelas_nama: kelasNama });
      }
      if (azEl('az-s-zeroshot').checked) {
        const prompt = azEl('az-prompt').value.trim();
        if (!prompt) { toast(T('Isi objek zero-shot, atau matikan sumbernya')); return; }
        sumber.push({ jenis: 'zeroshot', model: azEl('az-model').value,
                      prompt, conf: parseFloat(azEl('az-conf').value || '0.1'),
                      kelas_nama: kelasNama });
      }
      if (azEl('az-s-gdino').checked) {
        // Nama objeknya sama dengan Zero-shot (satu kolom milik kelompok ini);
        // kosong -> kelas projek. Ambangnya SENDIRI: dulu ia diam-diam memakai
        // ambang zero-shot (0,1), bukan 0,25 yang diasumsikan server, dan
        // itulah sebabnya sumber ini terasa penuh derau.
        sumber.push({ jenis: 'groundingdino', prompt: azEl('az-prompt').value.trim(),
                      conf: parseFloat(azEl('az-conf-gdino').value || '0.25'),
                      kelas_nama: kelasNama });
      }
      if (!sumber.length) { toast(T('Pilih minimal satu sumber')); return; }
      const batas = parseInt(azEl('az-batas').value || '1000', 10);
      const iou = parseFloat(azEl('az-iou').value || '0.6');
      const sasaran = azEl('az-sasaran').value || 'belum';
      const bentuk = azEl('az-bentuk').value || '';
      azEl('az-mulai').disabled = true;
      const j = await send('/api/autolabel/mulai', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...azScope, sumber, batas, iou, sasaran,
                               bentuk }),
      });
      if (!j || !j.ok) {
        azEl('az-maju').innerHTML = '<p class="bad" style="padding:12px 16px">'
          + azEsc((j && j.error) || T('gagal memulai')) + '</p>';
        azEl('az-mulai').disabled = false; return;
      }
      azEl('az-batal').hidden = false;
      azPantau();
    });
    azEl('az-batal').addEventListener('click', async () => {
      await send('/api/autolabel/batal', { method: 'POST' });
      toast(T('Membatalkan…'));
    });
    for (const x of azDlg.querySelectorAll('[data-az-tutup]')) {
      x.addEventListener('click', azTutup);
    }
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape' && !azDlg.hidden) azTutup();
    });
    // Tombol terlihat: di kartu job (per job) dan kartu batch (sebatch, tak
    // perlu bagi tugas dulu). data-autolabel-batch boleh "" (unggahan tanpa nama).
    for (const b of document.querySelectorAll('[data-autolabel-job]')) {
      b.addEventListener('click', () => bukaAutolabel({ tid: b.dataset.autolabelJob }));
    }
    for (const b of document.querySelectorAll('[data-autolabel-batch]')) {
      b.addEventListener('click', () => bukaAutolabel({ batch: b.dataset.autolabelBatch }));
    }
  }
})();

/* ------------------------------------------------------ format anotasi
 * Setelan projek, bukan tampilan: ia menentukan bentuk mana yang dianggap
 * tidak sesuai, dan bentuk tak sesuai dikembalikan ke kolom "Belum
 * ditugaskan" saat versi dibuat. Karena itu halamannya dimuat ulang sesudah
 * disimpan -- temuan "perlu dicek" di seluruh papan ikut berubah, dan daftar
 * yang masih menunjukkan keadaan lama lebih menyesatkan daripada menunggu
 * sebentar.
 */
(() => {
  const sel = document.getElementById('an-jenis');
  if (!sel) return;
  sel.onchange = async () => {
    const pesan = document.getElementById('an-jenis-pesan');
    sel.disabled = true;
    if (pesan) pesan.textContent = T('menyimpan…');
    try {
      const r = await fetch(
        `/api/tugas/jenis?ds=${encodeURIComponent(sel.dataset.ds)}`
        + `&jenis=${encodeURIComponent(sel.value)}`, { method: 'POST' })
        .then((x) => x.json());
      if (!r || !r.ok) throw new Error((r && r.error) || T('gagal menyimpan'));
      location.reload();
    } catch (e) {
      sel.disabled = false;
      if (pesan) pesan.textContent = String(e.message || e);
    }
  };
})();
