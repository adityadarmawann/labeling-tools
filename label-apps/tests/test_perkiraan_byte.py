"""
Ukuran disk yang diperkirakan harus hasil pengukuran, bukan konstanta.

MASALAHNYA

Perkiraannya `total * 70_000 * (sisi / 640) ** 2`: satu angka tetap untuk
semua projek. Ongkos kekeliruannya ditanggung orang yang disuruh menyiapkan
ruang disk, dan di projek coca-cola angkanya melampaui kenyataan 61,5% pada
v2 (nyata 43.344 byte/gambar) dan 53,4% pada v3 (nyata 45.640). Sebabnya isi
fotonya sepi: satu objek di latar rata, jauh lebih mudah dikompresi daripada
foto yang melahirkan angka 70 KB itu.

Sekarang sejumlah kecil gambar sumber benar-benar dibaca, diubah ke ukuran
keluaran, dan dikodekan pada mutu yang sama dengan jalur build.
"""
import cv2
import numpy as np
import pytest

from app.services import buatversi


def _tulis(d, nama, sisi=1280, ramai=False):
    if ramai:
        r = np.random.default_rng(7)
        im = r.integers(0, 256, (sisi, sisi, 3), dtype=np.uint8)
    else:
        im = np.full((sisi, sisi, 3), 200, dtype=np.uint8)
        cv2.rectangle(im, (sisi // 4, sisi // 4), (sisi // 2, sisi // 2),
                      (20, 30, 190), -1)
    p = d / nama
    cv2.imwrite(str(p), im)
    return {"img": p}


def test_mengukur_bukan_mengkonstankan(tmp_path):
    """Foto sepi dan foto ramai tidak boleh ditaksir sama besar."""
    sepi = [_tulis(tmp_path, f"sepi{i}.jpg") for i in range(6)]
    ramai = [_tulis(tmp_path, f"ramai{i}.jpg", ramai=True) for i in range(6)]
    b_sepi = buatversi._byte_per_gambar(sepi, (640, 640), 640)
    b_ramai = buatversi._byte_per_gambar(ramai, (640, 640), 640)
    assert b_ramai > b_sepi * 3


def test_memakai_mutu_dan_ukuran_yang_sama_dengan_build(tmp_path):
    """Taksirannya harus sedekat itu dengan berkas yang sungguh ditulis."""
    items = [_tulis(tmp_path, f"f{i}.jpg") for i in range(4)]
    taksir = buatversi._byte_per_gambar(items, (640, 640), 640)
    im = cv2.resize(cv2.imread(str(items[0]["img"])), (640, 640),
                    interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", im,
                           [int(cv2.IMWRITE_JPEG_QUALITY), buatversi.MUTU_JPEG])
    assert ok
    assert taksir == pytest.approx(buf.size, rel=0.05)


def test_ukuran_keluaran_lain_mengubah_taksiran(tmp_path):
    items = [_tulis(tmp_path, f"f{i}.jpg") for i in range(4)]
    b640 = buatversi._byte_per_gambar(items, (640, 640), 640)
    b320 = buatversi._byte_per_gambar(items, (320, 320), 320)
    assert b320 < b640


def test_berkas_tak_terbaca_jatuh_ke_patokan_terukur(tmp_path):
    """Patokannya pun hasil pengukuran, bukan konstanta lama 70 KB."""
    rusak = tmp_path / "rusak.jpg"
    rusak.write_bytes(b"ini bukan jpeg")
    b = buatversi._byte_per_gambar([{"img": rusak}], (640, 640), 640)
    assert b == buatversi.BYTE_PATOKAN
    assert buatversi.BYTE_PATOKAN < 70_000


def test_daftar_kosong_tidak_meledak():
    b = buatversi._byte_per_gambar([], (640, 640), 640)
    assert b > 0


def test_contoh_diambil_merata_bukan_dari_depan(tmp_path):
    """Dataset sering tersusun per batch.

    Kalau contohnya 24 berkas pertama, satu batch pembuka yang tidak mewakili
    apa pun menentukan taksiran seluruh versi.
    """
    items = ([_tulis(tmp_path, f"a{i}.jpg") for i in range(40)]
             + [_tulis(tmp_path, f"b{i}.jpg", ramai=True) for i in range(40)])
    b = buatversi._byte_per_gambar(items, (640, 640), 640, contoh=8)
    depan = buatversi._byte_per_gambar(items[:8], (640, 640), 640, contoh=8)
    assert b > depan * 2
