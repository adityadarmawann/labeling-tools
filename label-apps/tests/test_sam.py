"""
Uji kesetaraan MobileSAM dengan AnyLabeling.

Nilai acuan di sini diperoleh dari perbandingan langsung terhadap
SegmentAnythingONNX milik AnyLabeling pada mesin ini: IoU mask 1.0000 dengan
nol piksel berbeda, untuk prompt kotak, prompt titik, dan titik negatif, pada
tiga rasio gambar berbeda.

Empat hal di bawah pernah salah dan masing-masing mengubah hasil labeling.
Uji ini yang menjaganya:

1. Skala koordinat prompt harus min(1024/W, 684/H), bukan 1024/sisi-terpanjang.
   Salah di sini membuat mask prompt titik pada gambar 640x488 meluber ke
   hampir seluruh gambar — IoU 0.017 terhadap hasil desktop.
2. Titik pengisi [0,0] berlabel -1 selalu ditambahkan, termasuk untuk prompt
   kotak. Tanpa itu prompt kotak menyimpang (IoU 0.949).
3. orig_im_size diisi ukuran kanvas (684,1024), bukan ukuran gambar asli.
   Salah di sini menggeser mask 14 px di sumbu Y.
4. epsilon approxPolyDP 0.001, sama seperti segment_anything.py.
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest

from conftest import ROOT

pytestmark = pytest.mark.skipif(
    not (list((ROOT.parent / "models").glob("*encoder*.onnx"))
         and list((ROOT.parent / "models").glob("*decoder*.onnx"))),
    reason="berkas ONNX MobileSAM tidak ada di models/")


@pytest.fixture
def lingkaran(tmp_path):
    """Gambar 640x400 dengan lingkaran di (430,150) r=70 -> bbox (360,80,500,220)."""
    im = np.full((400, 640, 3), 30, np.uint8)
    cv2.circle(im, (430, 150), 70, (40, 40, 220), -1)
    p = tmp_path / "lingkaran.jpg"
    cv2.imwrite(str(p), im)
    return p


def test_setelan_sesuai_anylabeling():
    from app.services import autolabel as al
    assert al.SAM_INPUT == (684, 1024), "ukuran kanvas encoder AnyLabeling"
    assert al.EPSILON_ANYLABELING == 0.001, "epsilon approxPolyDP AnyLabeling"
    assert al.MODEL_DEFAULT == "sam3:latest", "default diubah ke SAM 3 (lebih tahan pada kasus sulit)"
    assert al.MODEL_DEFAULT in al.MODEL_DIIZINKAN


def test_skala_prompt_dari_matriks_warp(lingkaran):
    """Skala koordinat harus sama dengan skala warp, bukan 1024/sisi-terpanjang."""
    from app.services import autolabel as al
    sesi = al._mobilesam()
    _, matriks, hw = sesi.embed(cv2.imread(str(lingkaran)))
    H, W = hw
    assert matriks[0][0] == pytest.approx(min(1024 / W, 684 / H))
    # untuk 640x400 keduanya kebetulan sama; yang penting rumusnya benar
    im = np.zeros((488, 640, 3), np.uint8)
    p2 = lingkaran.parent / "lain.jpg"
    cv2.imwrite(str(p2), im)
    _, m2, hw2 = sesi.embed(cv2.imread(str(p2)))
    assert m2[0][0] == pytest.approx(684 / 488)
    assert m2[0][0] != pytest.approx(1024 / 640)


def test_kotak_dan_titik_menghasilkan_bbox_acuan(lingkaran):
    """Nilai acuan dari perbandingan langsung dengan AnyLabeling."""
    from app.services import autolabel as al
    al.kosongkan_cache()
    kotak = al.dari_kotak(lingkaran, 345, 65, 515, 235, model="mobilesam")
    titik = al.dari_titik(lingkaran, [[430, 150]], model="mobilesam")
    for nama, u in (("kotak", kotak), ("titik", titik)):
        assert u.bbox == (361, 81, 499, 219), f"{nama}: {u.bbox}"
        assert len(u.points) > 40, f"{nama}: poligon terlalu kasar, epsilon berubah?"


def test_mask_seukuran_gambar_dan_di_dalam_batas(lingkaran):
    from app.services import autolabel as al
    al.kosongkan_cache()
    u = al.dari_titik(lingkaran, [[430, 150]], model="mobilesam")
    xs = [p[0] for p in u.points]
    ys = [p[1] for p in u.points]
    assert 0 <= min(xs) and max(xs) <= 640
    assert 0 <= min(ys) and max(ys) <= 400


def test_titik_negatif_memangkas_mask(lingkaran):
    """Titik berlabel 0 harus mengecilkan mask, bukan menambah."""
    from app.services import autolabel as al
    al.kosongkan_cache()
    a = al.dari_titik(lingkaran, [[430, 150]], model="mobilesam")
    b = al.dari_titik(lingkaran, [[430, 150], [430, 205]], [1, 0], model="mobilesam")
    luas = lambda u: (u.bbox[2] - u.bbox[0]) * (u.bbox[3] - u.bbox[1])
    assert luas(b) <= luas(a)


# ============================================================
# MODEL osam DIPAKSA DI CPU
# ============================================================
#
# SAM 3, YOLO-World, EfficientSAM dan SAM 2 berjalan lewat osam, yang memilih
# CUDA sendiri begitu onnxruntime-gpu terpasang. Di kartu 8 GB itu MENJATUHKAN
# prompt teks sama sekali:
#
#   Failed to allocate memory for requested buffer of size 1719926784
#
# SAM 3 membawa 3,4 GB bobot dan menuntut satu buffer 1,64 GB di tengah jalan.
# Diuji pada gambar 480x640 maupun 720x1280 dengan permintaan alokasi yang
# sama persis — model ini menormalkan masukannya, jadi mengecilkan foto tidak
# menolong. Di CPU ia berjalan sampai selesai.
#
# Fallback bawaan osam tidak menolong: ia hanya menangkap kegagalan PEMBUATAN
# SESI, sedangkan di sini sesinya terbentuk mulus dan yang gagal inferensinya.

def test_osam_dipaksa_memakai_cpu():
    """Penyedia osam harus CPU, berapa pun saklar olahnya.

    Khusus osam 0.5, satu-satunya versi yang pemilih perangkatnya harus
    ditambal. Di 0.12 perangkat dipilih lewat argumen klien dan modul yang
    ditambal di sini sudah tidak ada; perilaku di sana diuji terpisah di
    test_osam_jalur_baru.py.
    """
    from app.services import autolabel as al
    from app.services import osam_api

    if al.OSAM_GPU:
        pytest.skip("LABELAPP_OSAM_GPU sengaja dinyalakan")
    pytest.importorskip("osam")
    if osam_api.baru():
        pytest.skip("osam 0.12 tak punya pembuat sesi untuk ditambal")
    import osam.types._model as m

    al._siapkan_osam()
    dipakai = {}

    def palsu(path, providers=None):
        dipakai["providers"] = providers
        raise RuntimeError("tidak perlu benar-benar memuat model")

    asli_ort = m.onnxruntime.InferenceSession
    m.onnxruntime.InferenceSession = palsu
    try:
        with pytest.raises(Exception):
            m._load_inference_session(type("B", (), {"path": "x.onnx"})())
    finally:
        m.onnxruntime.InferenceSession = asli_ort
    assert dipakai.get("providers") == ["CPUExecutionProvider"], dipakai


def test_paksaan_osam_tidak_menyentuh_mobilesam(monkeypatch):
    """MobileSAM punya sesinya sendiri dan TETAP boleh memakai GPU.

    Keduanya sama-sama onnxruntime, jadi perbaikan yang dipasang terlalu lebar
    — mematikan CUDA untuk seluruh proses, misalnya lewat CUDA_VISIBLE_DEVICES
    — akan ikut menyeret MobileSAM (dan torch) ke CPU tanpa ada yang sadar.
    """
    from app.services import autolabel as al, olah_gpu

    # Uji ini soal provider CUDA, bukan soal penanda training; netralkan penanda
    # supaya tak terpengaruh training nyata / test lain yang kebetulan paralel.
    monkeypatch.setattr(al.gpu_sinyal, "latih_aktif", lambda: False)
    # VRAM TIDAK dipalsukan di sini, berbeda dengan uji perutean di bawah.
    #
    # Uji ini benar-benar MEMBUAT sesi onnxruntime dan memeriksa provider apa
    # yang didapat MobileSAM. Memalsukan sisa VRAM hanya membuatnya lolos
    # gerbang lalu gagal lebih dalam, di onnxruntime, dengan pesan yang jauh
    # lebih sulit dibaca. Pernah terjadi 17 Desember 2026.
    #
    # Kalau kartunya memang tidak punya ruang, yang jujur adalah MELEWATI:
    # tak ada yang bisa dibuktikan tentang provider CUDA di kartu yang penuh.
    bebas = al.gpu_sinyal.vram_bebas_mib()
    if bebas is not None and bebas < 1500:
        pytest.skip(f"VRAM bebas cuma {bebas} MiB; sesi CUDA tak bisa dibuat")
    monkeypatch.setattr(al, "_sesi_mobilesam", None, raising=False)

    al._siapkan_osam()
    if olah_gpu.MODE != "gpu":
        pytest.skip("jalur CPU, tidak ada yang perlu dijaga")
    import onnxruntime as ort

    if "CUDAExecutionProvider" not in ort.get_available_providers():
        pytest.skip("onnxruntime tanpa CUDA")
    sam = al._mobilesam()
    assert sam.provider == "CUDAExecutionProvider", (
        f"MobileSAM ikut terseret ke {sam.provider}")


def test_gdino_tersedia_dan_prompt_kosong():
    from pathlib import Path
    from app.services import autolabel as al
    assert isinstance(al.gdino_tersedia(), bool)       # tak crash walau paket tak ada
    # Prompt kosong ditolak SEBELUM model dimuat (tak butuh GPU/transformers).
    with pytest.raises(al.TidakAdaObjek):
        al.dari_groundingdino(Path("x.jpg"), [])


def test_osam_routing_per_model_dan_sesak_cpu(monkeypatch):
    """Routing per-model osam berdasar VRAM bebas: sam2/efficientsam/YOLO-World
    boleh GPU saat ada ~4,7 GB bebas; SAM 3 (puncak ~6,8 GB) hanya saat GPU
    nyaris kosong (~7,2 GB bebas); dan saat VRAM sesak (training/pembuatan versi
    memakai GPU) semua jatuh ke CPU supaya fungsi utama tak OOM.

    Angka SAM 3 di sini milik osam 0.5, yang bobotnya float32, jadi versinya
    dipatok. Di 0.12 bobotnya float16 dan puncaknya ~2,8 GB sehingga ia ikut
    ambang umum; itu diuji di test_gpu_sinyal.py."""
    import sys
    import types

    from app.services import autolabel as al
    from app.services import olah_gpu

    if al.OSAM_GPU:
        pytest.skip("LABELAPP_OSAM_GPU sengaja dinyalakan (paksa semua GPU)")

    # Uji ini soal ambang VRAM & ukuran model; netralkan penanda training supaya
    # hasilnya tak bergantung ada-tidaknya training nyata saat suite berjalan.
    monkeypatch.setattr(al.gpu_sinyal, "latih_aktif", lambda: False)
    # VRAM bebas dipalsukan: uji ini soal LOGIKA perutean, bukan soal
    # kartu yang sedang dipakai. Tanpa baris ini ia ditolak gerbang
    # VRAM sungguhan begitu ada training berjalan, dan gerbang
    # deploy jadi tersandera beban yang tak ada hubungannya.
    # Dipasang PER UJI, bukan global: uji yang benar-benar
    # melakukan inferensi harus tetap melihat kartu apa adanya.
    monkeypatch.setattr(al.gpu_sinyal, "vram_bebas_mib", lambda: 6000)
    monkeypatch.setattr(olah_gpu, "MODE", "gpu", raising=False)
    monkeypatch.setattr(al.osam_api, "baru", lambda: False)
    fake = types.SimpleNamespace(cuda=types.SimpleNamespace(
        is_available=lambda: True,
        mem_get_info=lambda: (6_000_000_000, 8_000_000_000)))   # 6 GB bebas
    monkeypatch.setitem(sys.modules, "torch", fake)

    assert al._boleh_gpu_osam("sam2:small") is True
    assert al._boleh_gpu_osam("efficientsam:10m") is True
    assert al._boleh_gpu_osam("yoloworld:latest") is True     # kini GPU (~1,85 GB)
    assert al._boleh_gpu_osam("sam3:latest") is False         # butuh ~7,2 GB, cuma 6

    fake.cuda.mem_get_info = lambda: (7_500_000_000, 8_000_000_000)  # nyaris kosong
    assert al._boleh_gpu_osam("sam3:latest") is True          # SAM 3 pun naik GPU

    fake.cuda.mem_get_info = lambda: (1_000_000_000, 8_000_000_000)   # GPU sesak
    assert al._boleh_gpu_osam("sam2:small") is False          # -> CPU, tak rebutan
    assert al._boleh_gpu_osam("yoloworld:latest") is False

    monkeypatch.setattr(olah_gpu, "MODE", "cpu", raising=False)
    assert al._boleh_gpu_osam("sam2:small") is False          # olah=cpu -> CPU
