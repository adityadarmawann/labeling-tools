"""Backend LOKAL juga melaporkan apa yang dikerjakannya sebelum epoch pertama.

LATAR BELAKANG. Sesudah backend server diaudit, dua backend sisanya diperiksa
dengan ukuran yang sama: apakah tiap babak sampai ke UI, dan apakah bisa pulih
saat penggeraknya mati.

KAGGLE sudah beres dan tidak disentuh. Ia punya pelaporan sendiri (`lapor` ->
kaggle.pesan, dirender barisKaggle) untuk unggah dataset, antrean kernel, dan
kuota menipis; dan runnya bisa disambung lagi lewat /api/latih/sambung-kaggle.

LOKAL punya satu celah. Antrean GPU sudah terlihat sebagai keadaan "antre"
tersendiri, tetapi tidak menyebut SEBAB antrenya, dan babak antara "jalan" dan
epoch pertama -- memuat model lalu menelusuri serta memeriksa seluruh label
dataset -- tak terlaporkan sama sekali. Pada versi puluhan ribu gambar itu
beberapa menit dengan bilah diam di 0%.

Tidak perlu "sambung ulang" di sini, dan itu bukan kelalaian: training lokal
berjalan DI PROSES INI, jadi prosesnya mati berarti trainingnya memang
berhenti. "Hilang" di situ adalah kabar yang jujur.
"""
from __future__ import annotations

import pathlib

SRC = (pathlib.Path(__file__).resolve().parents[1]
       / "app" / "services" / "latih_jalan.py").read_text()
JS = (pathlib.Path(__file__).resolve().parents[1]
      / "app" / "static" / "latih.js").read_text()


def test_antre_menyebut_sebabnya():
    i = SRC.index('keadaan="antre"')
    assert "menunggu training lain selesai memakai GPU" in SRC[i:i + 220]


def test_babak_sebelum_epoch_dilaporkan():
    i = SRC.index('keadaan="jalan"')
    blok = SRC[i:i + 300]
    assert "tahap=" in blok
    assert "memeriksa label" in blok


def test_tahap_dikosongkan_begitu_epoch_pertama_selesai():
    """Kalimat tahap yang menempel sesudah ada epoch cuma jadi kebisingan:
    bilah kemajuannya sendiri yang bicara."""
    assert "def _tahap_bersih(" in SRC
    assert 'model.add_callback("on_fit_epoch_end", _tahap_bersih)' in SRC


def test_pembersih_tahap_terpisah_dari_pelapor_epoch():
    """Dipasang sebagai callback sendiri supaya kegagalan di salah satunya
    tak menyeret yang lain, dan tugasnya terbaca dari namanya."""
    i = SRC.index("def _tahap_bersih(")
    assert "try:" in SRC[i:i + 400], "kegagalannya harus ditelan"
    assert SRC.count('add_callback("on_fit_epoch_end"') == 2


def test_kaggle_tak_disentuh_dan_tetap_punya_pelaporannya():
    kg = (pathlib.Path(__file__).resolve().parents[1]
          / "app" / "services" / "latih_kaggle.py").read_text()
    assert 'pesan="menyiapkan' in kg or "pesan=" in kg
    assert "function barisKaggle(" in JS
    assert "k.pesan" in JS


def test_kaggle_bisa_disambung_lokal_tidak_perlu():
    rute = (pathlib.Path(__file__).resolve().parents[1]
            / "app" / "routers" / "latih.py").read_text()
    assert "/api/latih/sambung-kaggle" in rute
    assert "/api/latih/sambung-server" in rute
    # Tidak ada sambung untuk lokal, dan itu memang benar: training lokal
    # berjalan di proses itu sendiri, jadi prosesnya mati = trainingnya mati.
    assert "/api/latih/sambung-lokal" not in rute
