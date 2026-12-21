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
    # Yang dijaga maksudnya, bukan jumlahnya: tiap urusan dipasang sebagai
    # callback SENDIRI. Dulu di sini dipatok "tepat 2", lalu penjaga RAM
    # ditambahkan sebagai callback ketiga dan uji ini memerah padahal
    # perubahannya justru sesuai maksud aslinya.
    for nama in ("_lapor_epoch", "_tahap_bersih", "_jaga_ram"):
        assert f'add_callback("on_fit_epoch_end", {nama})' in SRC, nama
    assert SRC.count('add_callback("on_fit_epoch_end"') >= 3


def test_penjaga_ram_berhenti_rapi_bukan_dibunuh():
    """Pemakaian memori training merayap naik berjam-jam sementara orang masih
    memakai ANNOTATE. Pada 14 Desember 2026 kombinasi itu memicu `global_oom`
    jam 09:32:31: proses ber-RSS 10,6 GB dibunuh kernel dan SELURUH server
    tidak bisa diakses. Berhenti sendiri menyisakan bobot; dibunuh tidak."""
    i = SRC.index("def _jaga_ram(")
    blok = SRC[i:i + 700]
    assert "ram_kritis" in blok, "tidak memeriksa RAM yang sebenarnya"
    assert "trainer.stop = True" in blok, "tidak berhenti rapi"
    assert "except Exception" in blok, "kegagalan penjaga tak boleh menyeret training"


def test_worker_dipilih_dari_ram():
    """8 worker pada 83 ribu gambar berarti sekitar 8 GB hanya untuk label.
    Itulah setelan yang jalan saat server hang."""
    assert "workers_muat" in SRC
    i = SRC.index("workers_muat")
    assert 'par["workers"]' in SRC[i - 400:i + 400]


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
