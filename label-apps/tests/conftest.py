"""
Perlengkapan uji.

Aturan yang dipegang berkas ini: **pengujian tidak boleh menulis apa pun ke
dalam folder aplikasi.** Seluruh berkas akun, dataset, unggahan, dan thumbnail
dibuat di direktori sementara milik pytest, dan setelan diarahkan ke sana lewat
environment sebelum app.config dibaca.

Ini bukan kerapian belaka. Pernah terjadi: berkas akun uji tertinggal di folder
aplikasi, lalu skrip penyala melihatnya dan menjalankan server sungguhan yang
terbuka ke jaringan dengan password yang ada di catatan pengujian. Isolasi di
sini yang membuat kejadian itu tidak bisa terulang — dan
test_folder_aplikasi_tidak_tersentuh yang menjaganya tetap begitu.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Paket `tests` DIDAFTARKAN KE FOLDER INI sebelum satu pun modul tes dimuat.
#
# Tanpa ini, `from tests.test_data import ...` — dipakai belasan berkas di sini
# — bisa mendarat di paket ORANG LAIN. ultralytics mengapalkan paket bernama
# `tests` ke site-packages (berisi test suite-nya sendiri, terbawa tidak
# sengaja), dan paket biasa selalu menang atas namespace package seperti folder
# ini, berapa pun urutan sys.path-nya. Akibatnya seluruh suite di venv GPU
# gagal dikumpulkan dengan pesan "No module named 'tests.test_data'" — pesan
# yang tidak menunjuk ke mana pun.
#
# conftest.py dimuat pytest paling awal, jadi di sinilah tempatnya. Mendaftar
# sendiri jauh lebih baik daripada menghapus folder di site-packages: yang
# dihapus akan kembali pada pemasangan ulang berikutnya, dan tidak ada yang
# akan ingat kenapa.
if "tests" not in sys.modules:
    import types

    _paket = types.ModuleType("tests")
    _paket.__path__ = [str(Path(__file__).resolve().parent)]
    sys.modules["tests"] = _paket

# Tidak diperiksa saat memotret folder aplikasi: besar, berubah sendiri, dan
# bukan milik aplikasi.
#
# dev-data, logs, dan run wajib ada di sini. Ketiganya isi runtime, bukan kode,
# dan dev-data khususnya bisa memuat SELURUH dataset — sekali disinkronkan dari
# prod ia berisi puluhan ribu berkas. Penjaga ini berjalan dua kali untuk SETIAP
# tes, jadi memindainya membuat satu suite yang tadinya puluhan detik menjadi
# beberapa menit. Lebih buruk lagi, server dev yang menyala menulis thumbnail ke
# situ selagi tes berjalan, dan tes yang tidak bersalah pun gagal.
# .venv-gpu ikut diabaikan, dan itu BUKAN sekadar kerapian: penjaga di bawah
# memotret folder aplikasi untuk SETIAP tes, dan .venv-gpu berisi 6 GB pustaka
# CUDA. Tanpa baris ini satu jalannya suite melar dari 2 menit jadi lebih dari
# 7 -- terukur, dan penyebabnya tidak kelihatan sama sekali dari hasil tesnya:
# tesnya tetap lolos, cuma lambat luar biasa.
ABAIKAN = {".venv", ".venv-gpu", "__pycache__", ".pytest_cache", ".git",
           ".ruff_cache", "dev-data", "logs", "run"}


def _potret_folder_aplikasi() -> dict[str, tuple[int, int]]:
    """Nama, ukuran, dan waktu ubah setiap berkas di folder aplikasi."""
    out: dict[str, tuple[int, int]] = {}
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in ABAIKAN]
        for f in filenames:
            p = Path(dirpath) / f
            try:
                st = p.stat()
            except OSError:
                continue
            out[str(p.relative_to(ROOT))] = (st.st_size, st.st_mtime_ns)
    return out


@pytest.fixture(autouse=True)
def folder_aplikasi_tak_berubah():
    """
    Penjaga yang berlaku untuk SETIAP tes: folder aplikasi harus persis sama
    sebelum dan sesudah tes berjalan.

    Sengaja tidak menuntut folder ini kosong dari users.json — di pemakaian
    nyata berkas akun memang tinggal di sini. Yang dilarang adalah pengujian
    membuat, mengubah, atau menghapusnya. Itu yang pernah terjadi: berkas akun
    uji tertinggal di sini, lalu start.sh melihatnya dan menyalakan server
    sungguhan yang terbuka ke jaringan dengan password dari catatan pengujian.
    """
    sebelum = _potret_folder_aplikasi()
    yield
    sesudah = _potret_folder_aplikasi()
    baru = sorted(set(sesudah) - set(sebelum))
    hilang = sorted(set(sebelum) - set(sesudah))
    berubah = sorted(k for k in set(sebelum) & set(sesudah)
                     if sebelum[k] != sesudah[k])
    assert not (baru or hilang or berubah), (
        "tes ini menyentuh folder aplikasi — semua berkas uji harus dibuat di "
        f"tmp_path.\n  berkas baru   : {baru}\n  berkas hilang : {hilang}\n"
        f"  berkas berubah: {berubah}")

PW_PAUL = "sandi-uji-paul-1"
PW_ANGGI = "sandi-uji-anggi-1"


def buat_dataset(d: Path, n_img: int, n_ann: int) -> Path:
    """Dataset labelme kecil: n_img gambar, n_ann di antaranya punya anotasi."""
    d.mkdir(parents=True, exist_ok=True)
    for i in range(n_img):
        # Dibungkus modulo: tanpa itu numpy menolak di gambar ke-11 ke atas,
        # dan tes yang perlu dataset besar tidak bisa memakai pembantu ini.
        im = np.full((60, 80, 3), (40 + i * 20) % 256, np.uint8)
        cv2.circle(im, (30 + i * 5, 30), 15, (30, 200, 160), -1)
        ip = d / f"{d.name}-{i:02d}.jpg"
        cv2.imwrite(str(ip), im)
        if i < n_ann:
            ip.with_suffix(".json").write_text(json.dumps({
                "version": "0.4.36", "flags": {},
                "shapes": [{"label": "botol" if i % 2 == 0 else "kaleng",
                            "shape_type": "polygon",
                            "points": [[5, 5], [70, 5], [70, 50], [5, 50]]}],
                "imagePath": ip.name, "imageData": None,
                "imageHeight": 60, "imageWidth": 80,
            }))
    return d


@pytest.fixture(autouse=True)
def _penanda_gpu_terisolasi(tmp_path, monkeypatch):
    """Penanda "training sedang memegang GPU" ada di /tmp dengan nama tetap,
    dan dibaca SELURUH instalasi di mesin ini: prod, dev, dan suite ini.

    Pernah terjadi sungguhan: satu uji menjalankan jalur peluncuran training,
    penandanya tertulis dengan pid pytest, dan PROD membacanya lalu mengirim
    semua klik SAM ke CPU selama suite berjalan. Dari luar itu tampak sebagai
    "ANNOTATE mendadak lemot" tanpa sebab yang kelihatan.

    Dipasang di conftest, bukan di satu berkas uji, karena yang menulis bukan
    hanya uji yang memanggilnya langsung: kode aplikasi pun menulisnya.
    """
    from app.services import gpu_sinyal
    monkeypatch.setattr(gpu_sinyal, "_MARKER",
                        tmp_path / "labelapp-latih-gpu-aktif.json")


@pytest.fixture
def lingkungan(tmp_path, monkeypatch):
    """Setelan aplikasi yang seluruhnya menunjuk ke tmp_path."""
    from app.config import get_settings
    from app.security import hash_password

    users = tmp_path / "users.json"
    users.write_text(json.dumps({
        "paul": {"hash": hash_password(PW_PAUL), "nama": "Paul"},
        "anggi": {"hash": hash_password(PW_ANGGI), "nama": "Anggi"},
    }))

    roots = tmp_path / "roots"
    buat_dataset(roots / "ds-alpha", 4, 2)      # 2 berlabel, 2 belum
    buat_dataset(roots / "ds-beta", 3, 1)       # 1 berlabel, 2 belum

    for k, v in {
        "USERS_FILE": users,
        "DATASETS_ROOT": roots,
        # Ruang unggahan berada DI DALAM folder dataset bersama, persis
        # seperti produksi:
        #   DATASETS_ROOT = /home/paul/computer-vision/datasets
        #   UPLOADS_ROOT  = /home/paul/computer-vision/datasets/_unggahan
        # Dulu keduanya bersebelahan di sini, dan akibatnya penjagaan folder
        # yang gugur total di produksi tetap lolos delapan uji: yang diuji
        # bukan tata letak yang benar-benar dipakai.
        "UPLOADS_ROOT": roots / "_unggahan",
        "THUMB_ROOT": tmp_path / "thumb",
        "MAX_UPLOAD_MB": "1",
    }.items():
        monkeypatch.setenv("ANNOTATE_" + k, str(v))

    # get_settings di-cache per proses; bersihkan supaya tiap tes memakai
    # tmp_path miliknya sendiri, bukan milik tes sebelumnya.
    get_settings.cache_clear()
    # `ruang` = ruang kerja akun paul. Dataset yang HANYA dibaca boleh tinggal
    # di `roots` (folder bersama), tetapi yang akan ditambahi harus di sini:
    # tambah.boleh_ditambahi menolak folder di luar ruang kerja, dan sejak
    # /setsrc menjaga kepemilikan, folder di luar keduanya tidak bisa dibuka
    # sama sekali.
    ruang = roots / "_unggahan" / "paul"
    ruang.mkdir(parents=True, exist_ok=True)
    yield {"tmp": tmp_path, "users": users, "roots": roots, "ruang": ruang}
    get_settings.cache_clear()


@pytest.fixture
def aplikasi(lingkungan):
    from app.main import create_app
    from app.session import store

    store._data.clear()
    yield create_app()
    store._data.clear()


@pytest.fixture
def klien(aplikasi):
    """
    Klien dari jaringan. TestClient memakai host 'testclient', jadi
    is_local() bernilai False — persis seperti anggota tim yang mengakses
    dari laptopnya.
    """
    from fastapi.testclient import TestClient

    with TestClient(aplikasi) as c:
        yield c


@pytest.fixture
def klien_lokal(aplikasi):
    """Klien yang menyamar sebagai permintaan dari mesin server sendiri."""
    from fastapi.testclient import TestClient

    with TestClient(aplikasi, client=("127.0.0.1", 50000)) as c:
        yield c


def masuk(klien, nama: str, pw: str):
    r = klien.post("/login", data={"user": nama, "pw": pw}, follow_redirects=False)
    assert r.status_code == 303, r.text[:300]
    return klien


def klien_baru(aplikasi, nama: str, pw: str):
    """Klien terpisah dengan cookie sendiri, berbagi aplikasi yang sama.
    Dipakai untuk menguji dua akun yang aktif bersamaan."""
    from fastapi.testclient import TestClient

    return masuk(TestClient(aplikasi), nama, pw)


def pustaka_berat_saat_impor(impor: list[str], berat: list[str],
                             buat_app: bool = False) -> list[str]:
    """Pustaka berat di `berat` yang IKUT tertarik ke sys.modules saat modul di
    `impor` diimpor (opsional sekalian create_app()) — diukur di PROSES PYTHON
    BARU venv ini.

    Harus proses terpisah. Yang dijaga adalah impor-guard: pustaka berat
    (torch/transformers/pytorchvideo/av/matplotlib) WAJIB diimpor DI DALAM
    fungsi, bukan di tingkat modul — itulah yang membuat server CPU bisa memuat
    seluruh aplikasi tanpa pustaka itu terpasang. Memeriksanya di proses tes
    sendiri salah ukur: di venv GPU tes LAIN sudah menarik torch ke sys.modules,
    jadi `'torch' in sys.modules` menilai pencemaran suite, bukan sifat modul.
    Di proses bersih, yang terukur persis apakah MODUL ITU yang menariknya.
    """
    baris = ["import sys, importlib"]
    baris += [f"importlib.import_module({m!r})" for m in impor]
    if buat_app:
        baris.append("from app.main import create_app; create_app()")
    baris.append(f"print('\\n'.join(b for b in {berat!r} if b in sys.modules))")
    p = subprocess.run([sys.executable, "-c", "\n".join(baris)],
                       capture_output=True, text=True, cwd=str(ROOT))
    assert p.returncode == 0, f"subproses impor gagal:\n{p.stdout}\n{p.stderr}"
    return [b for b in p.stdout.splitlines() if b]
