/* Dua bahasa untuk sisi peramban.
 *
 * Sebagian besar kalimat aplikasi ini ditulis JavaScript, bukan Jinja: pesan
 * galat, teks tombol yang berubah saat diklik, konfirmasi sebelum menghapus,
 * dan seluruh isi kanvas anotasi. Kalau yang diterjemahkan cuma templat,
 * halamannya jadi setengah Inggris begitu pemakai menyentuh apa pun.
 *
 * Kuncinya sama persis dengan di Jinja: KALIMAT INDONESIANYA. Jadi satu
 * kalimat yang muncul di templat dan di JavaScript cukup ditata sekali.
 *
 *   T("Simpan")                      -> "Save"
 *   T("Belum ada gambar")            -> "Belum ada gambar" (belum ditata)
 *   T("%d gambar dipilih", {d: 12})  -> "12 images selected"
 */
(function () {
  var katalog = {};
  var simpul = document.getElementById('katalog-bahasa');
  if (simpul) {
    try { katalog = JSON.parse(simpul.textContent || '{}') || {}; } catch (e) { katalog = {}; }
  }
  var kode = document.documentElement.getAttribute('lang') || 'id';

  /* Pengganti bernama, supaya urutan angka dan kata boleh berbeda antar
     bahasa. "%(n)s gambar" bisa jadi "%(n)s images" atau, di bahasa lain,
     menaruh angkanya di belakang tanpa mengubah kodenya. */
  function isi(teks, nilai) {
    if (!nilai) return teks;
    return teks.replace(/%\(([a-zA-Z_][a-zA-Z0-9_]*)\)s/g, function (utuh, kunci) {
      return Object.prototype.hasOwnProperty.call(nilai, kunci) ? String(nilai[kunci]) : utuh;
    });
  }

  window.BAHASA = kode;
  /* Pemisah ribuan dan desimal mengikuti bahasa halaman, sama seperti filter
     `angka` di sisi Jinja. Bukan pekerjaan katalog melainkan pemformatan:
     1.284 dan 1,284 adalah angka yang sama ditulis dua cara, dan menaruh tiap
     angka di katalog berarti menata ulang ribuan baris berisi digit saja.
     Dipakai sebagai argumen toLocaleString, jadi tiap pemanggilnya tetap bisa
     menambahkan pilihan pembulatannya sendiri. */
  window.LOCALE = kode === 'id' ? 'id-ID' : 'en-GB';
  window.KATALOG_BAHASA = katalog;
  window.T = function (teks, nilai) {
    return isi(katalog[teks] || teks, nilai);
  };
})();
