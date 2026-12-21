"""
Uji ASAP: benar-benar MENJALANKAN training lokal, bukan membaca sumbernya.

KENAPA INI ADA
--------------
14 Desember 2026, dua cacat lolos seluruh suite yang hijau dan baru ketahuan
ketika dijalankan sungguhan:

1. `from . import gpu_sinyal` di dalam main() membuat nama itu jadi variabel
   LOKAL untuk seluruh fungsi, sehingga pemakaian di baris 112 mati dengan
   UnboundLocalError. Training lokal gagal SEBELUM mulai, dan sampai ke prod.
2. Penjaga VRAM menghitung memori training dua kali, sehingga klik SAM
   ditolak 36 kali pada keadaan yang justru sehat.

Keduanya lolos karena setiap uji di sekitarnya memeriksa SUMBER sebagai teks
("apakah _jaga_ram memanggil ram_kritis", "apakah workers_muat dipakai").
Pemeriksaan teks lulus sempurna atas kode yang pasti meledak saat dijalankan.

Uji ini sengaja mahal sedikit: ia menyalakan subproses training sungguhan
lewat jalur yang sama dengan ANNOTATE, melatih satu epoch pada dataset mungil,
lalu memeriksa hasilnya. Satu kali itu kebetulan; dua kali itu celah.

TIDAK MENGGANGGU PROD. Subprosesnya diberi TMPDIR sendiri, jadi penanda GPU
yang dipakai gpu_sinyal ditulis di folder uji dan tidak pernah menyentuh
penanda milik server yang sedang melayani orang.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

AKAR = Path(__file__).resolve().parents[1]

torch = pytest.importorskip("torch", reason="jalur training butuh .venv-gpu")
if not torch.cuda.is_available():                       # pragma: no cover
    pytest.skip("training lokal menuntut CUDA", allow_module_level=True)

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")
yaml = pytest.importorskip("yaml")


def _dataset(akar: Path, n: int = 8) -> None:
    """Dataset buatan sendiri: tidak menyentuh data user sama sekali."""
    rng = np.random.default_rng(7)
    for bagian in ("train", "valid"):
        (akar / bagian / "images").mkdir(parents=True)
        (akar / bagian / "labels").mkdir(parents=True)
        for i in range(n):
            im = rng.integers(0, 255, (96, 96, 3), dtype=np.uint8)
            cv2.imwrite(str(akar / bagian / "images" / f"g{i}.jpg"), im)
            (akar / bagian / "labels" / f"g{i}.txt").write_text(
                "0 0.5 0.5 0.3 0.3\n")
    (akar / "data.yaml").write_text(yaml.safe_dump(
        {"path": str(akar), "train": "train/images", "val": "valid/images",
         "nc": 1, "names": ["uji"]}, sort_keys=False))


def test_training_lokal_benar_benar_jalan_sampai_selesai(tmp_path):
    sys.path.insert(0, str(AKAR))
    from app.services import latih

    ds = tmp_path / "projek"
    _dataset(ds / ".versi" / "v1")
    latih._tulis(ds, 1, {
        "nomor": 1, "nama": "asap", "versi": 1, "tugas": "detect",
        "bobot": "yolo11n.pt", "backend": "lokal", "arsitektur": "yolo",
        "keadaan": "antre",
        "par": {"epochs": 1, "imgsz": 96, "batch": 2, "workers": 1,
                "plots": False, "val": False},
    })

    env = dict(os.environ)
    # Penanda GPU gpu_sinyal memakai tempfile.gettempdir(); diarahkan ke folder
    # uji supaya server sungguhan yang sedang melayani orang tidak terpengaruh.
    env["TMPDIR"] = str(tmp_path / "tmp")
    os.makedirs(env["TMPDIR"], exist_ok=True)
    env["PYTHONPATH"] = str(AKAR)
    env["YOLO_VERBOSE"] = "False"

    # cwd di tmp_path, BUKAN di folder aplikasi: ultralytics mengunduh
    # bobot awal ke direktori kerja, dan pelindung di conftest.py (benar)
    # menolak uji yang mengotori folder aplikasi.
    p = subprocess.run(
        [sys.executable, "-m", "app.services.latih_jalan", str(ds), "1"],
        capture_output=True, text=True, timeout=900, env=env, cwd=str(tmp_path))
    keluaran = (p.stdout or "") + (p.stderr or "")

    assert "UnboundLocalError" not in keluaran, keluaran[-1500:]
    assert "Traceback" not in keluaran, keluaran[-1500:]
    assert p.returncode == 0, f"rc={p.returncode}\n{keluaran[-1500:]}"

    isi = latih.baca(ds, 1) or {}
    assert isi.get("keadaan") == "selesai", isi.get("keadaan")
    bobot = ds / ".latih" / "L1" / "weights"
    assert (bobot / "last.pt").is_file(), "last.pt tidak terbentuk"
    assert (bobot / "best.pt").is_file(), "best.pt tidak terbentuk"


def test_penanda_gpu_dilepas_sesudah_selesai(tmp_path):
    """Penanda yang tertinggal membuat `sam_boleh_gpu` menyisakan VRAM untuk
    training yang sudah lama selesai."""
    sys.path.insert(0, str(AKAR))
    from app.services import latih

    ds = tmp_path / "projek"
    _dataset(ds / ".versi" / "v1")
    latih._tulis(ds, 1, {
        "nomor": 1, "nama": "asap", "versi": 1, "tugas": "detect",
        "bobot": "yolo11n.pt", "backend": "lokal", "arsitektur": "yolo",
        "keadaan": "antre",
        "par": {"epochs": 1, "imgsz": 96, "batch": 2, "workers": 1,
                "plots": False, "val": False},
    })
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    env = dict(os.environ)
    env["TMPDIR"] = str(tmp)
    env["PYTHONPATH"] = str(AKAR)
    env["YOLO_VERBOSE"] = "False"
    subprocess.run([sys.executable, "-m", "app.services.latih_jalan",
                    str(ds), "1"], capture_output=True, text=True,
                   timeout=900, env=env, cwd=str(tmp_path))
    sisa = list(tmp.glob("labelapp-latih-gpu-aktif*"))
    assert not sisa, f"penanda tertinggal: {sisa}"
