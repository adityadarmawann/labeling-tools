"""Tombol Ekspor berdiri di tempat yang menjelaskan apa yang diekspor.

LATAR BELAKANG. Ditanyakan 12 Desember 2026: "di tab versi samping kanan
ANNOTATE kenapa tiba tiba ada button ekspor?" lalu "kalo kondisi sekarang
bingung apa yang mau di export".

Tombolnya tidak baru -- ia di header halaman Versi sejak 8 September 2026 --
tetapi tempatnya memang menyesatkan. Di bar atas, bersebelahan dengan logo
aplikasi, ia terbaca sebagai aksi APLIKASI. Dan pada projek yang belum punya
versi, halamannya kosong sehingga ia jadi satu-satunya tombol di layar, tanpa
satu pun petunjuk tentang apa yang akan terunduh.

TIGA HAL yang dijaga berkas ini:

1. TEMPAT. Tombolnya berdiri di dalam halaman, di baris yang sama dengan
   "Buat versi baru", di atas daftar versi projek ini -- jadi lingkupnya
   terbaca dari tempatnya.

2. LINGKUP TERTULIS. Menunya menyebut dataset apa dan berapa isinya SEBELUM
   daftar formatnya, dan dirender server supaya sudah benar saat menu pertama
   dibuka. Catatan yang sudah ada (unduh-pakai) diisi JS dan hanya bicara soal
   pembagian split; ia tak pernah menyebut dataset apa pun. Disebut pula bahwa
   ekspor TIDAK mengikuti saringan tampilan: orang yang baru menyaring kisi
   wajar menyangka sebaliknya.

3. SIAPA YANG MELIHATNYA. /ekspor hanya menuntut sesi, jadi tombolnya tak
   boleh terkurung di blok pemilik. Mengurungnya akan diam-diam mencabut
   ekspor dari pelabel yang selama ini boleh.
"""
from __future__ import annotations

import pathlib
import re

from conftest import PW_PAUL, buat_dataset, masuk

VERSI = (pathlib.Path(__file__).resolve().parents[1]
         / "app" / "templates" / "versi.html").read_text()
EKSPOR = (pathlib.Path(__file__).resolve().parents[1]
          / "app" / "templates" / "_ekspor.html").read_text()


def test_tak_lagi_di_bar_atas_sebelah_logo():
    kepala = VERSI.split("</header>", 1)[0]
    assert "_ekspor.html" not in kepala, \
        "menu Ekspor masih dirender di bar atas, bersebelahan dengan logo"


def test_berdiri_di_baris_aksi_halaman():
    i = VERSI.index('class="vs-kepala"')
    blok = VERSI[i:i + 600]
    assert "_ekspor.html" in blok
    assert "vs-mulai" in blok, "tak lagi satu baris dengan Buat versi baru"


def test_tidak_terkurung_di_blok_pemilik():
    """Dibaca dari INDENTASI, bukan dari jarak karakter: yang dijaga letaknya
    terhadap `{% if boleh_kelola %}`, dan jarak berubah tiap kali isinya
    disunting."""
    i = VERSI.index('class="vs-kepala"')
    sebelum = VERSI[:i]
    # Blok pemilik yang terakhir dibuka sebelum baris ini harus sudah ditutup.
    buka = sebelum.count("{% if boleh_kelola %}")
    tutup = sebelum.count("{% endif %}")
    assert buka == 0 or tutup >= buka, \
        "baris aksi berada di dalam `{% if boleh_kelola %}`"


def test_tombolnya_menyebut_objeknya():
    assert "Ekspor dataset" in EKSPOR
    assert ">Ekspor ▾<" not in EKSPOR, "label lama tanpa objek masih ada"


def test_menu_menyebut_lingkup_sebelum_daftar_format():
    i = EKSPOR.index("ekspor-lingkup")
    j = EKSPOR.index("Unduh sebagai")
    assert i < j, "lingkup disebut sesudah daftar format"
    assert "Tidak mengikuti saringan" in EKSPOR


def test_halaman_versi_merender_lingkupnya(lingkungan, klien):
    masuk(klien, "paul", PW_PAUL)
    d = buat_dataset(lingkungan["ruang"] / "ekspor-ket", 5, 2)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    html = klien.get(f"/versi?ds={d.name}").text
    assert "Ekspor dataset" in html
    assert "Seluruh isi dataset" in html
    assert "ekspor-ket" in html, "nama datasetnya tak disebut"
    # dan ia memang di luar header
    kepala = html.split("</header>", 1)[0]
    assert "menu-ekspor" not in kepala


def test_grid_tetap_punyanya_untuk_dataset_path_server():
    """Dataset yang dibuka lewat path server tak punya halaman Versi sama
    sekali -- /versi mengalihkannya ke daftar projek. Menghapus menu dari grid
    berarti dataset bersama tak bisa diekspor lagi."""
    idx = (pathlib.Path(__file__).resolve().parents[1]
           / "app" / "templates" / "index.html").read_text()
    i = idx.index('{% include "_ekspor.html" %}')
    sebelum = idx[:i]
    assert sebelum.count("{%- if not pr %}") >= 1, \
        "penjaga 'hanya saat tanpa projek' hilang dari grid"
