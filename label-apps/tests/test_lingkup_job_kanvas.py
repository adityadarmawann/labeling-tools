"""Kanvas harus menyusuri persis yang ditampilkan kisi halaman job.

Pasangan dari test_lingkup_kisi_kanvas.py, untuk grid kedua yang punya
saringan. Diperiksa pada data prod job t10e745f4 (sirsak-general, 1.217
gambar) dengan membandingkan BERKAS PER BERKAS daftar yang ditampilkan
halaman job dan daftar yang disusuri kanvas, untuk 18 kombinasi: lima tahap
alur kerja, tiga keadaan dataset, delapan urutan, cari, latar, kelas tunggal
dan ganda, serta campurannya.

Satu dari 18 berbeda, dan sebabnya satu baris:

    kelas_pilih = [k for k in dict.fromkeys(kelas_q) if k in kelas_hitung]

Kelas yang tidak dipakai di job ini DIBUANG dari saringan. Akibatnya saringan
diam-diam tidak berlaku: halaman menampilkan SELURUH isi job seolah tak ada
saringan sama sekali, sementara kanvas -- yang tak pernah membuangnya --
menyusuri nol gambar. Terukur: 1.217 di grid, 0 di kanvas, untuk saringan
yang sama persis.

Kisi Dataset sudah lama memakai aturan sebaliknya, dan alasannya tertulis di
sana: "Membuangnya membuat saringan diam-diam tidak berlaku dan grid
menampilkan semuanya, terlihat seperti saringan yang bekerja padahal tidak."
Halaman job kini mengikuti aturan yang sama.
"""
from __future__ import annotations

import json
import re
from urllib.parse import unquote

import cv2
import numpy as np

from conftest import PW_PAUL, masuk


def _buat(d, spek):
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for i, kelas in enumerate(spek):
        ip = d / f"g{i:03d}.jpg"
        cv2.imwrite(str(ip), np.full((40, 60, 3), 30 + i, np.uint8))
        if kelas is not None:
            ip.with_suffix(".json").write_text(json.dumps({
                "version": "0.4.36", "flags": {},
                "shapes": [{"label": kelas, "shape_type": "polygon",
                            "points": [[2, 2], [50, 2], [50, 30], [2, 30]]}],
                "imagePath": ip.name, "imageData": None,
                "imageHeight": 40, "imageWidth": 60}))
        out.append(str(ip))
    return out


def _job(lingkungan, klien, nama):
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / nama
    spek = ["botol", "kaleng", "botol", None, "kaleng", "botol"]
    semua = _buat(d, spek)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    tid = klien.post("/api/tugas/bagi",
                     json={"pelabel": "paul", "gambar": semua}).json()["id"]
    return d, semua, tid


def _kisi(klien, d, tid, qs=""):
    html = klien.get(f"/tugas/{tid}?ds={d.name}" + (f"&{qs}" if qs else "")).text
    return [unquote(x) for x in re.findall(r'/label\?path=([^"&]+)', html)]


def _posisi(klien, jalur, tid, qs=""):
    j = klien.get(f"/api/label-data?path={jalur}&job={tid}"
                  + (f"&{qs}" if qs else "")).json()
    assert j.get("ok") is not False, j
    return j["posisi"]


def test_saringan_kelas_di_job_terbawa_ke_kanvas(lingkungan, klien):
    d, semua, tid = _job(lingkungan, klien, "jobkelas")
    kartu = _kisi(klien, d, tid, "c=botol")
    assert len(kartu) == 3, f"kisi job menampilkan {len(kartu)} kartu"
    assert _posisi(klien, kartu[0], tid, "c=botol") == [1, 3]


def test_kelas_yang_tak_ada_di_job_tetap_menyaring(lingkungan, klien):
    """Nol hasil yang jujur, bukan seluruh isi job yang menyesatkan."""
    d, semua, tid = _job(lingkungan, klien, "jobasing")
    kartu = _kisi(klien, d, tid, "c=kelas-yang-tak-ada")
    assert kartu == [], (
        f"kisi job menampilkan {len(kartu)} kartu untuk kelas yang tak ada; "
        "saringannya diam-diam tidak berlaku")


def test_tahap_alur_kerja_terbawa_ke_kanvas(lingkungan, klien):
    d, semua, tid = _job(lingkungan, klien, "jobtahap")
    kartu = _kisi(klien, d, tid, "saring=belum")
    assert len(kartu) == 1, f"satu gambar tak berlabel, dapat {len(kartu)}"
    assert _posisi(klien, kartu[0], tid, "saring=belum") == [1, 1]


def test_urutan_terbawa_ke_kanvas(lingkungan, klien):
    d, semua, tid = _job(lingkungan, klien, "joburut")
    kartu = _kisi(klien, d, tid, "s=nama-turun")
    assert len(kartu) == 6
    for n, jalur in enumerate(kartu, 1):
        assert _posisi(klien, jalur, tid, "s=nama-turun") == [n, 6], jalur


def test_seluruh_kisi_cocok_untuk_tiap_saringan(lingkungan, klien):
    """Bukan cuma gambar pertama: panah menyusuri semuanya."""
    d, semua, tid = _job(lingkungan, klien, "jobsemua")
    for qs in ("", "saring=sudah", "saring=belum", "c=botol", "c=kaleng",
               "s=nama-turun", "dsf=belum", "c=botol&s=nama-turun"):
        kartu = _kisi(klien, d, tid, qs)
        for n, jalur in enumerate(kartu, 1):
            assert _posisi(klien, jalur, tid, qs) == [n, len(kartu)], \
                f"saringan {qs!r}: kisi ke-{n} dari {len(kartu)}"
