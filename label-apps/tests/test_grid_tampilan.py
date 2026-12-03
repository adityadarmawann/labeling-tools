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
