"""
Skrip yang dijalankan job Lightning, dan penyerapan hasilnya.

Keduanya diuji TANPA jaringan: `skrip_latih` murni, dan `serap_hasil` bekerja
pada folder biasa. Yang dijaga di sini tiga hal yang di jalur Kaggle baru
ketahuan sesudah membakar 11 jam kuota GPU.
"""
import ast
import re
from pathlib import Path

from app.services import latih_lightning as L


def _skrip(**kw):
    bahan = dict(tugas="detect", bobot="/x/y.pt", par={"epochs": 300},
                 run="run-l6", arkip="/teamspace/ds.tar",
                 hasil="/teamspace/hasil", batas_jam=11.0)
    bahan.update(kw)
    tugas = bahan.pop("tugas"); bobot = bahan.pop("bobot"); par = bahan.pop("par")
    return L.skrip_latih(tugas, bobot, par, **bahan)


# ------------------------------------------------------------------
# skripnya harus sah, dan tidak boleh menyisakan token
# ------------------------------------------------------------------

def test_skrip_sah_dan_tanpa_token_tertinggal():
    sk = _skrip()
    ast.parse(sk)
    assert not re.findall(r"__[A-Z_]{3,}__", sk), "token templat tertinggal"


def test_par_masuk_apa_adanya():
    sk = _skrip(par={"epochs": 250, "imgsz": 640, "hsv_h": 0.0})
    assert '"epochs": 250' in sk and '"hsv_h": 0.0' in sk


# ------------------------------------------------------------------
# 1. satu arkip dibongkar ke disk lokal, bukan dibaca dari mount
# ------------------------------------------------------------------

def test_arkip_dibongkar_ke_disk_lokal():
    """Sebab utama kegagalan Kaggle: Ultralytics memindai 183.338 berkas
    langsung dari mount jaringan, 5,3 berkas/detik, epoch pertama tak pernah
    tercapai."""
    sk = _skrip()
    assert "tarfile.open(ARKIP)" in sk
    i = sk.index("KERJA = ")
    assert "/tmp/" in sk[i:i + 40], "dibongkar ke tempat yang bukan disk lokal"
    # dan data.yaml dicari DI DALAM hasil bongkaran, bukan di mount
    assert "glob.glob(KERJA" in sk


# ------------------------------------------------------------------
# 2. jangan mulai epoch yang tidak muat
# ------------------------------------------------------------------

def test_epoch_yang_tidak_muat_tidak_dimulai():
    sk = _skrip()
    assert "sisa < lama" in sk
    assert "on_train_epoch_start" in sk, "lama epoch tak pernah diukur"


def test_batas_dihitung_sejak_job_menyala():
    """Membongkar arkip memakan jatah yang sama."""
    sk = _skrip()
    assert "T_MULAI = time.time()" in sk
    i = sk.index("T_MULAI = time.time()")
    assert "pip install" not in sk[:i], "jam mulai dipasang sesudah pemasangan"


# ------------------------------------------------------------------
# 3. hasil disalin TIAP epoch, bukan cuma di akhir
# ------------------------------------------------------------------

def test_hasil_disalin_tiap_epoch():
    """Job yang mati mendadak paling banyak kehilangan satu epoch."""
    sk = _skrip()
    i = sk.index("def _tiap_epoch")
    assert "_salin_hasil()" in sk[i:i + 200]
    # dan sekali lagi sesudah training berhenti
    j = sk.index("model.train(")
    assert "_salin_hasil()" in sk[j:j + 400]


# ------------------------------------------------------------------
# serap_hasil: cari menurut NAMA, bukan jalur yang ditebak
# ------------------------------------------------------------------

def test_serap_mencari_rekursif(tmp_path):
    """Tata letak artefak Lightning belum terverifikasi; menebaknya berarti
    menaruh seluruh rantai penyelamatan bobot di atas asumsi."""
    unduh = tmp_path / "unduh" / "mesin-0" / "hasil"
    unduh.mkdir(parents=True)
    (unduh / "results.csv").write_text("epoch\n1\n2\n3\n")
    (unduh / "best.pt").write_bytes(b"B")
    (unduh / "last.pt").write_bytes(b"L")
    dl = tmp_path / "L6"
    ep = L.serap_hasil(tmp_path / "unduh", dl)
    assert ep == 3
    assert (dl / "weights" / "best.pt").read_bytes() == b"B"
    assert (dl / "weights" / "last.pt").read_bytes() == b"L"
    assert (dl / "results.csv").exists()


def test_serap_tanpa_apa_apa_tidak_melempar(tmp_path):
    """Leg yang gagal sebelum epoch pertama memang tak meninggalkan apa-apa;
    itu bukan alasan menggagalkan penyerapan dengan galat."""
    assert L.serap_hasil(tmp_path / "kosong", tmp_path / "L6") == 0


def test_serap_hanya_bobot_tanpa_results(tmp_path):
    unduh = tmp_path / "u"; unduh.mkdir()
    (unduh / "last.pt").write_bytes(b"L")
    dl = tmp_path / "L6"
    assert L.serap_hasil(unduh, dl) == 0
    assert (dl / "weights" / "last.pt").exists()
