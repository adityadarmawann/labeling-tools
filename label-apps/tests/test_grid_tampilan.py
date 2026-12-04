"""Dua cacat tampilan di halaman grid dan job, dilaporkan 3 Desember 2026.

1. Bilah paginasi MENGAMBANG di tengah daftar, dengan baris gambar di atas
   DAN di bawahnya. Terlihat di halaman job berisi 690 gambar.

   Sebabnya .hal memakai position:sticky dengan bottom:0. Itu menempelkan
   bilahnya ke dasar JENDELA selama wadahnya lebih tinggi daripada layar,
   bukan ke dasar daftarnya. Halaman grid sudah membereskannya sendiri lewat
   body.grid-tetap yang menimpanya jadi static, tetapi halaman job tidak
   memakai kelas itu sehingga aturan dasarnya yang berlaku. Komentar di CSS
   bahkan sudah menyebut sebabnya persis, hanya saja obatnya cuma dipasang
   di satu halaman.

2. Cincin "terpilih" di kartu grid TERPOTONG sisi atasnya; kiri, kanan, dan
   bawahnya utuh.

   Cincinnya box-shadow 2px di LUAR kotak thumbnail, dan wadah bergulirnya
   (overflow-y:auto) memotong apa pun yang melewati tepinya. Wadah itu punya
   padding-bawah tetapi tidak punya padding-atas, jadi baris pertama kena.
"""
from __future__ import annotations

import pathlib
import re

CSS = (pathlib.Path(__file__).resolve().parents[1]
       / "app" / "static" / "app.css").read_text()
TPL = pathlib.Path(__file__).resolve().parents[1] / "app" / "templates"


def _aturan(pemilih: str) -> str:
    """Isi satu blok aturan CSS, dicari dari pemilihnya."""
    i = CSS.index(pemilih + "{")
    return CSS[i:CSS.index("}", i)]


# ------------------------------------------------- bilah paginasi mengambang

def test_pager_tak_lengket():
    blok = _aturan(".hal")
    assert "position:static" in blok
    assert "sticky" not in blok


def test_halaman_job_memang_tak_punya_grid_tetap():
    """Dasar bugnya: obat lamanya bersyarat kelas yang hanya dipunyai satu
    halaman. Kalau suatu saat job ikut memakainya, uji ini yang ditinjau."""
    job = (TPL / "job.html").read_text()
    index = (TPL / "index.html").read_text()
    # Sampai endblock, bukan sampai "{%" pertama: isinya sendiri memuat
    # {% if %}, dan berhenti di situ memberi potongan kosong.
    pola = r"block bodyclass %}(.*?){%\s*endblock"
    b_job = re.search(pola, job, re.S).group(1)
    b_idx = re.search(pola, index, re.S).group(1)
    assert "grid-tetap" not in b_job
    assert "grid-tetap" in b_idx


def test_kedua_halaman_memakai_pager_yang_sama():
    """Kalau cuma satu yang memakainya, perbaikan di aturan dasar tak cukup."""
    for nama in ("job.html", "index.html"):
        assert 'class="hal"' in (TPL / nama).read_text(), nama


# ------------------------------------------------- cincin terpilih terpotong

def test_cincin_terpilih_digambar_di_luar_kotak():
    """Dasar bugnya yang kedua: box-shadow tanpa `inset` meluber keluar, dan
    apa pun yang meluber bisa dipotong wadah bergulir."""
    i = CSS.index(".card.kartu-terpilih .kartu-gbr{")
    blok = CSS[i:CSS.index("}", i)]
    assert "box-shadow:0 0 0 2px" in blok
    assert "inset" not in blok


def test_wadah_bergulir_punya_ruang_di_atas_dan_bawah():
    blok = _aturan("body.grid-tetap .grid-gulung")
    assert "overflow-y:auto" in blok
    atas = re.search(r"padding-top:(\d+)px", blok)
    bawah = re.search(r"padding-bottom:(\d+)px", blok)
    assert atas and bawah, blok
    assert int(atas.group(1)) >= 2, "cincin 2px butuh ruang minimal selebar itu"
    assert int(bawah.group(1)) >= 2


# ------------------------------------- halaman job: dua penggulir bersarang

def test_job_dikunci_setinggi_layar():
    """Lanjutan gejala pertama. Pagernya memang tak lagi mengambang, tetapi
    lalu terdorong ke LUAR layar: harus menggulir halaman dulu untuk
    mencapainya.

    Sebabnya dua penggulir bersarang untuk satu daftar. .sisi-isi menggulir
    halamannya (overflow-y:auto) DAN .jb-kisi menggulir kisinya sendiri
    (max-height 62vh). Pager duduk di bawah kisi, jadi tinggi totalnya
    melebihi layar.
    """
    job = (TPL / "job.html").read_text()
    b = re.search(r"block bodyclass %}(.*?){%\s*endblock", job, re.S).group(1)
    assert "jb-tetap" in b

    for pemilih, harus in (
        ("body.jb-tetap .sisi-isi", ["overflow:hidden", "flex-direction:column"]),
        ("body.jb-tetap .jb-tata", ["flex:1 1 auto", "min-height:0"]),
        ("body.jb-tetap .jb-utama", ["flex-direction:column", "min-height:0"]),
        ("body.jb-tetap .jb-kisi", ["flex:1 1 auto", "max-height:none"]),
        ("body.jb-tetap .hal", ["flex:0 0 auto"]),
    ):
        blok = _aturan(pemilih)
        for x in harus:
            assert x in blok, f"{pemilih} kehilangan {x}"


def test_kisi_job_tak_lagi_menebak_tingginya_dari_layar():
    """62vh itu tebakan; tingginya kini ditentukan kolomnya."""
    assert "max-height:min(62vh,640px)" in CSS, "batas lamanya masih dipakai di <=1000px"
    assert "max-height:none" in _aturan("body.jb-tetap .jb-kisi")


def test_sidebar_job_tak_lagi_sticky_saat_dikunci():
    """position:sticky tak berarti apa-apa di wadah yang tidak menggulir, dan
    sidebar yang lebih tinggi daripada layar butuh penggulirnya sendiri."""
    blok = _aturan("body.jb-tetap .jb-samping")
    assert "position:static" in blok
    assert "overflow-y:auto" in blok


def test_layar_kecil_dan_pendek_dikecualikan():
    """Lebar: sepola dengan grid-tetap dan an-tetap, di layar sempit tata
    letaknya menumpuk.

    Tinggi: kuncian ini membuat halaman luar berhenti menggulir, jadi di
    layar yang terlalu pendek kisinya menyusut nyaris nol dan tak ada jalan
    menggulir untuk melihatnya. Penjaga tinggi tidak ada di kedua pola
    sebelumnya; di sini perlu justru karena pagernya ikut dikunci.
    """
    i = CSS.index("body.jb-tetap .sisi-isi")
    j = CSS[:i].rindex("@media")
    kueri = CSS[j:CSS.index("{", j)]
    assert "min-width:1001px" in kueri, kueri
    assert "min-height:620px" in kueri, kueri


def test_tak_ada_tinggi_tetap_dalam_piksel():
    """Tingginya harus mengikuti layar perangkat, bukan angka yang ditebak.
    Aplikasi ini pernah memakai calc(100vh - 52px) padahal kepalanya terukur
    61px, dan itu yang digantikan flexbox."""
    blok = CSS[CSS.index("body.jb-tetap .sisi-isi"):]
    blok = blok[:blok.index("\n}\n")]
    assert "calc(" not in blok
    assert not re.search(r"height:\s*\d+px", blok), blok
    # Akarnya memakai dvh, bukan vh: 100vh di peramban ponsel lebih tinggi
    # daripada layar yang benar-benar terlihat.
    assert "body.berprojek{height:100dvh" in CSS


def test_rantai_tinggi_job_utuh():
    """Rantai regangannya harus UTUH; satu mata rantai hilang dan halamannya
    rusak dengan dua cara yang berlawanan.

    Tinggi mengalir dari body.berprojek (100dvh) turun ke .jb-kisi. Tiap
    tingkat harus (a) diberi tinggi oleh induknya dan (b) meneruskannya ke
    bawah dengan min-height:0, sebab bawaan min-height:auto pada item flex
    menolak menyusut lebih kecil daripada isinya.

    Dua kegagalannya:

      regangan hilang  -> .jb-utama setinggi ISINYA, kisi memanjang penuh,
                          melewati .sisi-isi yang overflow:hidden, dan TAK
                          ADA yang bisa digulir sama sekali. Terjadi sungguhan
                          saat .jb-tata dibiarkan dengan align-items:flex-start
                          bawaannya.
      min-height:0     -> hilang, kisi menolak menyusut dan pagernya kembali
                          terdorong ke luar layar.
    """
    rantai = [
        # (pemilih, yang wajib ada, kenapa)
        ("body.jb-tetap .sisi-isi",
         ["overflow:hidden", "display:flex", "flex-direction:column"],
         "kolom paling luar"),
        ("body.jb-tetap .jb-tata",
         ["flex:1 1 auto", "min-height:0", "align-items:stretch"],
         "mengambil sisa tinggi DAN meregangkan anaknya"),
        ("body.jb-tetap .jb-utama",
         ["display:flex", "flex-direction:column", "min-height:0"],
         "meneruskan tinggi ke kisi"),
        ("body.jb-tetap .jb-kisi",
         ["flex:1 1 auto", "min-height:0", "max-height:none"],
         "yang akhirnya menggulir"),
        ("body.jb-tetap .hal",
         ["flex:0 0 auto"],
         "pager tak ikut memanjang"),
    ]
    for pemilih, wajib, kenapa in rantai:
        blok = _aturan(pemilih)
        for x in wajib:
            assert x in blok, f"{pemilih} kehilangan {x} ({kenapa})"


def test_sidebar_job_menolak_regangan():
    """Isinya pendek; diregangkan setinggi layar ia jadi kotak kosong panjang."""
    assert "align-self:flex-start" in _aturan("body.jb-tetap .jb-samping")


def test_bawaan_jb_tata_memang_flex_start():
    """Dasar kenapa regangannya harus dinyatakan: bawaannya justru kebalikan.
    Kalau suatu saat bawaannya berubah jadi stretch, aturan di jb-tetap boleh
    disederhanakan -- dan uji ini yang memberitahu."""
    assert "align-items:flex-start" in _aturan(".jb-tata")
