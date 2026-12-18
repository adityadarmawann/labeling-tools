"""
Membuka projek besar: terasa cepat, dan terlihat sedang berjalan.

LATAR BELAKANG. Membuka darma/coca-cola terasa berat dan lama, dan dua hal
berbeda menyebabkannya.

PERTAMA, waktu yang terbuang. Hasil pindai disimpan ter-gzip ke disk, dan
nomor versinya disimpan DI DALAM berkas itu. Akibatnya cache versi lama baru
ketahuan basi SESUDAH seluruh berkasnya dibongkar: 59 MB, terukur 5,50 detik,
lalu hasilnya dibuang dan folder dipindai ulang dari nol. Lima setengah detik
itu dibayar TIAP KALI projek dibuka. Versinya kini ikut di NAMA berkas,
sehingga cache versi lama sekadar tidak ditemukan dan harganya nol (terukur
5,50 detik menjadi 0,00).

KEDUA, waktu yang tidak terlihat. Sesudah /setsrc menjawab, peramban masih
harus berpindah ke /?ds=..., dan selama perpindahan itu layar LAMA tetap
terpampang utuh tanpa tanda apa pun. Orang menyimpulkan kliknya tidak
termakan lalu mengklik lagi. Panel Progres yang sudah ada tidak menolong:
ia kecil, di sudut, dan tidak menghalangi klik lain.

Uji ini menjaga keduanya, dan sekalian menjaga dua hal yang MEMANG SUDAH ADA
supaya tidak hilang diam-diam: kompresi gzip dan pemuatan gambar yang malas.
"""
import pathlib
import re

AKAR = pathlib.Path(__file__).resolve().parents[1]
JS = (AKAR / "app" / "static" / "app.js").read_text(encoding="utf-8")
CSS = (AKAR / "app" / "static" / "app.css").read_text(encoding="utf-8")
SESSION = (AKAR / "app" / "session.py").read_text(encoding="utf-8")
MAIN = (AKAR / "app" / "main.py").read_text(encoding="utf-8")


# ------------------------------------------------------------------
# 1. Cache pindai: versi lama tidak boleh dibayar dulu baru ditolak
# ------------------------------------------------------------------

def test_versi_cache_ikut_di_nama_berkas():
    """Kalau versinya cuma di dalam berkas, menolaknya berarti membongkar
    59 MB lebih dulu. Di nama berkas, menolaknya gratis."""
    m = re.search(r"def _berkas_cache_pindai.*?(?=\ndef )", SESSION, re.S)
    assert m, "fungsi _berkas_cache_pindai tidak ketemu"
    badan = m.group(0)
    assert "_CACHE_PINDAI_VER" in badan, \
        "nama berkas cache harus membawa nomor versinya"


def test_versi_di_dalam_berkas_tetap_diperiksa():
    """Nama berkas itu jalur cepatnya, bukan penggantinya. Berkas yang rusak
    atau ditulis versi lain tetap harus ditolak, bukan dipakai apa adanya."""
    assert 'd.get("v") != _CACHE_PINDAI_VER' in SESSION


def test_tmp_yatim_disapu():
    """Penulisan yang mati di tengah jalan meninggalkan .tmp yang tak akan
    terpakai lagi. Disk server ini sudah 99 persen penuh, jadi sampah yang
    menumpuk diam-diam bukan hal sepele."""
    m = re.search(r"def _pangkas_cache_pindai.*?(?=\nclass )", SESSION, re.S)
    assert m, "fungsi _pangkas_cache_pindai tidak ketemu"
    assert '"*.gz.tmp"' in m.group(0)


# ------------------------------------------------------------------
# 2. Tirai: orang harus tahu bahwa kliknya termakan
# ------------------------------------------------------------------

def test_tirai_dipasang_sebelum_permintaan():
    """Dipasang SESUDAH /setsrc menjawab berarti terlambat: bagian yang
    paling lama justru perpindahan halamannya."""
    i_tirai = JS.find("TiraiBuka.tampil(nama)")
    i_kirim = JS.find("kirim('/setsrc'")
    assert i_tirai > 0 and i_kirim > 0, "tirai atau panggilan setsrc hilang"
    assert i_tirai < i_kirim, "tirai harus muncul sebelum /setsrc dipanggil"


def test_tirai_ditutup_saat_gagal():
    """Kalau gagal dan tirainya tetap menutup layar, orang terjebak menatap
    sesuatu yang tak akan pernah berubah."""
    assert "TiraiBuka.sembunyi()" in JS


def test_tirai_punya_jalan_keluar():
    """Ia menutup SELURUH layar, jadi wajib ada cara menutupnya sendiri
    kalau sesuatu tersangkut."""
    assert "Escape" in JS[JS.find("const TiraiBuka"):JS.find("const Progres")]


def test_tirai_terbaca_pembaca_layar():
    blok = JS[JS.find("const TiraiBuka"):JS.find("const Progres")]
    assert "aria-live" in blok and "role" in blok


def test_tirai_menutup_seluruh_layar_dan_menghalangi_klik():
    assert ".bk-tirai{" in CSS
    blok = CSS[CSS.find(".bk-tirai{"):CSS.find(".bk-kotak{")]
    assert "position:fixed" in blok and "inset:0" in blok


def test_tirai_menghormati_gerak_yang_dikurangi():
    """Animasi tak-tentu yang berputar selamanya memicu pusing bagi sebagian
    orang. Keadaan 'sedang berjalan' tetap harus tersampaikan, jadi diganti
    bentuk diam, bukan dihilangkan."""
    blok = CSS[CSS.find(".bk-tirai{"):]
    i = blok.find("prefers-reduced-motion")
    assert i > 0, "tirai tidak menghormati prefers-reduced-motion"
    assert "conic-gradient" in blok[i:i + 400], \
        "cincinnya harus diganti bentuk diam, bukan dihilangkan"


def _blok_pendengar() -> str:
    i = JS.find("a[href]")
    return JS[max(0, i - 900):i + 500]


def test_semua_navigasi_ikut_bertirai():
    """Daftar putih per-tautan selalu ketinggalan satu halaman.

    Mulanya hanya "/?ds=..." yang ikut, dan tab Training (href "/latih?ds=")
    diam saja saat ditekan -- persis masalah yang tirai ini dibuat untuk
    menyelesaikan. Jadi aturannya dibalik: semuanya ikut kecuali yang memang
    tidak memindahkan halaman ini.
    """
    assert "a[href]" in JS, "pendengar tirai harus menangkap semua tautan"
    b = _blok_pendengar()
    assert "startsWith('/')" in b or 'startsWith("/")' in b, \
        "hanya alamat kita sendiri yang boleh bertirai"


def test_unduhan_tidak_bertirai():
    """Unduhan tidak meninggalkan halaman ini, jadi tirainya tak akan pernah
    tertutup oleh halaman baru. Tombol Unduh best.pt persis begitu."""
    assert "download" in _blok_pendengar()


def test_tab_baru_tidak_bertirai():
    """Ctrl/Cmd/Shift, klik tengah, dan target=_blank sama-sama membiarkan
    halaman ini di tempatnya."""
    b = _blok_pendengar()
    for k in ("ctrlKey", "metaKey", "shiftKey", "button === 1", "a.target"):
        assert k in b, f"pengecualian {k} hilang -> tirai bisa menggantung"


def test_jangkar_dan_alamat_luar_tidak_bertirai():
    """'#', 'javascript:', dan alamat luar tak memindahkan halaman ini."""
    b = _blok_pendengar()
    assert "startsWith('//')" in b or 'startsWith("//")' in b, \
        "alamat luar harus dikecualikan"


# ------------------------------------------------------------------
# 3. Yang sudah ada, dijaga supaya tidak hilang
# ------------------------------------------------------------------

def test_gzip_masih_terpasang():
    """Daftar berkas projek 11 ribu gambar itu HTML 1,4 MB yang ter-gzip
    jadi sekitar 70 KB."""
    assert "GZipMiddleware" in MAIN
    assert "minimum_size" in MAIN


def test_gambar_kisi_dimuat_malas():
    """Tanpa ini, membuka satu halaman kisi berarti mengunduh ratusan
    gambar kecil sekaligus."""
    tpl = AKAR / "app" / "templates"
    for nama in ("index.html", "job.html"):
        isi = (tpl / nama).read_text(encoding="utf-8")
        assert 'loading="lazy"' in isi, f"{nama} kehilangan loading=lazy"
    assert JS.count('loading="lazy"') >= 2, \
        "sampul kartu projek harus tetap dimuat malas"
