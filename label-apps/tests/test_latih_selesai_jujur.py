"""
Run yang mati di tengah jalan tidak boleh dilaporkan "selesai".

APA YANG TERJADI

`status()` dulu memakai adanya `weights/best.pt` sebagai bukti bahwa run
LOKAL sudah tuntas, dengan alasan tertulis "di sana best.pt baru muncul saat
training tuntas". Alasan itu keliru: ultralytics menulis best.pt sejak
epoch-epoch awal dan memperbaruinya tiap kali mAP naik.

Terukur pada coca-cola L5 "coca-cola-v2-paul". Mesin paul reboot pada
14 Desember 2026 pukul 09:35, run itu baru 36 dari 350 epoch, dan ia
ditandai "selesai" karena best.pt-nya ada, padahal best.pt itu bertanggal
33 menit sesudah run dimulai. Dengan patience 70, berhenti wajar di epoch 36
juga mustahil. Jadi model 36 epoch tersaji sebagai hasil akhir dan tidak ada
apa pun di layar yang menandakan sebaliknya.

KENAPA BUKAN CACAH EPOCH YANG DIPAKAI

Karena berhenti sebelum target itu sah. frisian-flag L1 meminta 300 epoch,
berhenti di 194 karena patience, dan itu selesai yang benar. Yang menentukan
pernyataan orkestratornya sendiri: `detik_total`, yang ditulis dalam
panggilan `perbarui` yang SAMA dengan keadaan="selesai".
"""
import json
from datetime import datetime
from pathlib import Path

import pytest

from app.services import latih


def _buat(tmp_path: Path, nomor: int = 1, **tambahan) -> Path:
    """Satu record training yang statusnya masih 'jalan' dengan pid mati."""
    ds = tmp_path / "projek"
    d = latih.dir_latih(ds, nomor)
    (d / "weights").mkdir(parents=True, exist_ok=True)
    isi = {"nomor": nomor, "nama": f"uji-{nomor}", "versi": 1,
           "keadaan": "jalan", "backend": "lokal", "tugas": "detect",
           "par": {"epochs": 350}, "kelas": ["a"],
           "pid": 999_999_999,            # pasti tidak hidup
           "mulai_pada": datetime.now().strftime("%Y-%m-%d %H:%M")}
    isi.update(tambahan)
    latih.tulis(ds, nomor, isi) if hasattr(latih, "tulis") else None
    if not hasattr(latih, "tulis"):
        (d.parent / f"L{nomor}.json").write_text(json.dumps(isi))
    return ds


def _keadaan(ds, nomor=1) -> str:
    return latih.status(ds, nomor).get("keadaan")


# ------------------------------------------------------------------
# inti perbaikan
# ------------------------------------------------------------------

def test_best_pt_saja_bukan_bukti_selesai(tmp_path):
    """Persis bentuk kegagalan L5: best.pt ada, run baru 36 dari 350 epoch."""
    ds = _buat(tmp_path)
    d = latih.dir_latih(ds, 1)
    (d / "weights" / "best.pt").write_bytes(b"bobot")
    (d / "results.csv").write_text("epoch\n" + "\n".join(str(i) for i in range(36)))
    assert _keadaan(ds) == "hilang", \
        "run yang mati di tengah dilaporkan selesai; modelnya diambil sbg final"


def test_detik_total_adalah_bukti_selesai(tmp_path):
    """Ditulis orkestrator dalam panggilan yang sama dengan keadaan selesai."""
    ds = _buat(tmp_path, detik_total=137195.4)
    (latih.dir_latih(ds, 1) / "weights" / "best.pt").write_bytes(b"bobot")
    assert _keadaan(ds) == "selesai"


def test_baris_selesai_di_log_juga_diterima(tmp_path):
    """Cadangan untuk run yang tuntas tapi tulisan record terakhirnya tidak
    sempat mendarat. Baris ini dicetak orkestrator sesudah training kembali
    dengan selamat, jadi ia pernyataannya sendiri."""
    ds = _buat(tmp_path)
    d = latih.dir_latih(ds, 1)
    (d.parent / f"{d.name}.log").write_text(
        "  epoch 194/300  mAP50 0.995\n\n  SELESAI dalam 137195 detik\n")
    assert _keadaan(ds) == "selesai"


def test_log_berisi_epoch_saja_bukan_selesai(tmp_path):
    """Log yang cuma berisi epoch berarti ia terpotong, bukan tuntas."""
    ds = _buat(tmp_path)
    d = latih.dir_latih(ds, 1)
    (d / "weights" / "best.pt").write_bytes(b"bobot")
    (d.parent / f"{d.name}.log").write_text(
        "\n".join(f"  epoch {i}/350  mAP50 0.37" for i in range(36)))
    assert _keadaan(ds) == "hilang"


# ------------------------------------------------------------------
# jangan sampai perbaikan ini merusak yang sudah benar
# ------------------------------------------------------------------

def test_offload_tetap_hilang(tmp_path):
    """Backend server/kaggle menarik best.pt PARSIAL tiap poll, jadi
    keberadaannya memang tak pernah jadi bukti. Itu sudah benar sebelum ini."""
    for backend in ("server", "kaggle"):
        ds = _buat(tmp_path / backend, backend=backend)
        (latih.dir_latih(ds, 1) / "weights" / "best.pt").write_bytes(b"x")
        assert _keadaan(ds) == "hilang", backend


def test_berhenti_karena_patience_tetap_selesai(tmp_path):
    """frisian-flag L1: diminta 300 epoch, berhenti di 194 karena patience,
    dan itu SELESAI yang sah. Cacah epoch tidak boleh dipakai sbg ukuran."""
    ds = _buat(tmp_path, detik_total=137195.4, par={"epochs": 300})
    d = latih.dir_latih(ds, 1)
    (d / "results.csv").write_text("epoch\n" + "\n".join(str(i) for i in range(194)))
    assert _keadaan(ds) == "selesai"


def test_yang_masih_hidup_tidak_disentuh(tmp_path, monkeypatch):
    """pid masih hidup = jangan simpulkan apa pun.

    `hidup()` di-patch, bukan dipakai apa adanya: ia sengaja juga mencocokkan
    cmdline supaya PID daur-ulang tidak terbaca hidup, jadi pid proses pytest
    sendiri justru terbaca MATI.
    """
    ds = _buat(tmp_path)
    monkeypatch.setattr(latih, "hidup", lambda pid: True)
    (latih.dir_latih(ds, 1) / "weights" / "best.pt").write_bytes(b"x")
    assert _keadaan(ds) == "jalan"


def test_log_raksasa_tidak_dibaca_seluruhnya(tmp_path):
    """Log training bisa puluhan MB. Yang dibaca cuma ekornya."""
    ds = _buat(tmp_path)
    d = latih.dir_latih(ds, 1)
    (d.parent / f"{d.name}.log").write_text(
        "  SELESAI dalam 1 detik\n" + ("  epoch pengisi\n" * 200_000))
    # Baris SELESAI ada di AWAL, jadi ekor 4 KB tidak memuatnya: harus hilang.
    assert _keadaan(ds) == "hilang"
