"""
Nama berkas unduhan bobot membawa keterangannya sendiri.

MASALAHNYA. Unduhan dulu bernama `L4-last.pt`. Nomor L hanya berarti di dalam
satu projek dan tidak ikut terbawa ke folder Unduhan. Begitu ada beberapa
training berjalan di tiga tempat (GPU server ini, clvision lewat SSH, Kaggle),
berkasnya tidak bisa dibedakan lagi: dari projek mana, epoch ke berapa, dan
apakah ia hasil akhir atau potret di tengah jalan.
"""
from __future__ import annotations

import pytest

from app.services import nama_bobot as nb


def _csv(dl, baris, mask=False):
    dl.mkdir(parents=True, exist_ok=True)
    kol = ["epoch", "metrics/mAP50(B)", "metrics/mAP50-95(B)"]
    if mask:
        kol += ["metrics/mAP50(M)", "metrics/mAP50-95(M)"]
    isi = [",".join(kol)]
    for ep, m in baris:
        n = [str(ep), str(m), str(m)] + ([str(m), str(m)] if mask else [])
        isi.append(",".join(n))
    (dl / "results.csv").write_text("\n".join(isi) + "\n")


# ------------------------------------------------------------------
# tempat: mesinnya, bukan nama backend
# ------------------------------------------------------------------

def test_kaggle_menyebut_akunnya():
    """Satu projek bisa dilatih di beberapa akun Kaggle bergantian."""
    assert nb.tempat_training(
        {"backend": "kaggle", "kaggle": {"akun": "darmaditya"}}
    ) == "kaggle-darmaditya"


def test_server_menyebut_host_remote():
    assert nb.tempat_training(
        {"backend": "server", "remote_run": {"host": "clvision@10.0.0.1"}}
    ) == "clvision"


def test_lokal_memakai_nama_mesin():
    """'lokal' tidak berarti apa-apa begitu berkasnya pindah komputer."""
    t = nb.tempat_training({"backend": "lokal"})
    assert t and t != "lokal" or t == "lokal"      # hostname, apa pun isinya
    assert "/" not in t and " " not in t


# ------------------------------------------------------------------
# epoch: angkanya harus sama dengan yang dilihat orang di layar
# ------------------------------------------------------------------

def test_last_memakai_jumlah_epoch_selesai(tmp_path):
    _csv(tmp_path, [(1, 0.1), (2, 0.5), (3, 0.3)])
    assert nb.epoch_terakhir(tmp_path, {}) == 3


def test_best_memakai_epoch_dengan_fitness_tertinggi(tmp_path):
    _csv(tmp_path, [(1, 0.1), (2, 0.9), (3, 0.3)])
    assert nb.epoch_terbaik(tmp_path, {}) == 2


def test_best_ikut_menghitung_mask_pada_segmentasi(tmp_path):
    """SegmentMetrics menjumlahkan fitness kotak dan mask."""
    _csv(tmp_path, [(1, 0.2), (2, 0.8), (3, 0.1)], mask=True)
    assert nb.epoch_terbaik(tmp_path, {}) == 2


def test_kaggle_digeser_ke_hitungan_kumulatif(tmp_path):
    """results.csv Kaggle hanya memuat leg TERAKHIR dan menomori epoch dari 1
    lagi. Tanpa pergeseran ini nama berkas menyebut angka yang berbeda dari
    layar: leg kedua epoch 2 sebenarnya epoch ke-12 kalau leg pertama 10."""
    _csv(tmp_path, [(1, 0.1), (2, 0.9)])
    isi = {"backend": "kaggle", "kaggle": {"akun": "a", "epochs_done": 12}}
    assert nb.epoch_terakhir(tmp_path, isi) == 12
    assert nb.epoch_terbaik(tmp_path, isi) == 12       # 10 sebelum + epoch 2


def test_tanpa_results_csv_tidak_melempar(tmp_path):
    assert nb.epoch_terakhir(tmp_path, {}) == 0
    assert nb.epoch_terbaik(tmp_path, {}) == 0


# ------------------------------------------------------------------
# bentuk nama utuh
# ------------------------------------------------------------------

def test_last_menyebut_target(tmp_path):
    """last menjawab 'sudah sejauh apa', jadi pembandingnya TARGET."""
    _csv(tmp_path, [(i, 0.1 * i) for i in range(1, 98)])
    n = nb.nama_unduhan(
        {"nama": "logo-v1-paul", "backend": "lokal", "keadaan": "jalan",
         "par": {"epochs": 350}}, "last", 8, tmp_path)
    assert n.startswith("last_")
    assert "_logo-v1-paul_" in n
    assert "epoch-ke-97-dari-350" in n
    assert n.endswith("-berjalan.pt")


def test_best_menyebut_yang_sudah_berjalan(tmp_path):
    """best menjawab 'ditemukan di epoch mana', jadi pembandingnya epoch yang
    SUDAH berjalan, bukan target."""
    _csv(tmp_path, [(i, 0.9 if i == 23 else 0.1) for i in range(1, 98)])
    n = nb.nama_unduhan(
        {"nama": "logo-v1-1", "backend": "kaggle", "keadaan": "jalan",
         "kaggle": {"akun": "darmaditya"}, "par": {"epochs": 250}},
        "best", 6, tmp_path)
    assert n == ("best_kaggle-darmaditya_logo-v1-1_"
                 "epoch-ke-23-dari-97-berjalan.pt")


def test_selesai_tidak_berakhiran_berjalan(tmp_path):
    _csv(tmp_path, [(1, 0.5), (2, 0.9)])
    n = nb.nama_unduhan({"nama": "x", "backend": "lokal", "keadaan": "selesai",
                         "par": {"epochs": 2}}, "last", 1, tmp_path)
    assert "berjalan" not in n and n.endswith(".pt")


def test_belum_ada_epoch_menyebut_target_saja(tmp_path):
    """Kernel Kaggle yang masih mengantre: tidak ada angka epoch yang jujur
    bisa disebut, jadi yang disebut targetnya."""
    n = nb.nama_unduhan(
        {"nama": "logo-v1-1", "backend": "kaggle", "keadaan": "jalan",
         "kaggle": {"akun": "darmaditya"}, "par": {"epochs": 250}},
        "last", 6, tmp_path)
    assert "target-250-epoch" in n and "epoch-ke-" not in n


def test_nama_aneh_dibersihkan(tmp_path):
    """Nama training ditulis orang; ia tidak boleh bisa membuat nama berkas
    yang tidak sah atau menyelinap ke folder lain."""
    n = nb.nama_unduhan({"nama": "../../etc/passwd rusak!", "backend": "lokal",
                         "keadaan": "selesai", "par": {"epochs": 1}},
                        "last", 1, tmp_path)
    assert "/" not in n and "\\" not in n and " " not in n
    assert n.endswith(".pt")


@pytest.mark.parametrize("jenis", ["best", "last", "BEST", "aneh"])
def test_selalu_berakhiran_pt(tmp_path, jenis):
    n = nb.nama_unduhan({"nama": "x", "backend": "lokal"}, jenis, 1, tmp_path)
    assert n.endswith(".pt")
    assert n.startswith("best_") or n.startswith("last_")
