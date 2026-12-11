"""Nomor "x / y" di kanvas harus cocok dengan urutan kisi job.

Dilaporkan 11 Desember 2026 dengan dua tangkapan layar: job t10e745f4
(sirsak-general, 1.217 gambar, urutan "Nama berkas (A->Z)"), diklik gambar
PERTAMA di kisi, kanvas terbuka bertuliskan "642 / 1217". Gambarnya benar,
nomornya yang bohong -- dan panah kiri/kanan sesudahnya menyusuri urutan yang
bukan urutan di layar, jadi "berikutnya" melompat ke gambar yang tidak
bertetangga.

SEBABNYA dua kunci nama untuk satu halaman:

    kisi job     isi.sort(key=...["img"].name)           PEKA huruf besar-kecil
    kanvas       konteks_kisi.urutkan -> name.lower()    TIDAK peka

Di ASCII huruf besar mendahului huruf kecil ("N" 78 < "b" 98), jadi
"detection_NOT_DETECTED_..." berdiri paling depan di kisi tetapi di
tengah-tengah di snapshot navigasi kanvas. Diukur pada data prod: posisi 1 di
kisi, posisi 642 di snapshot.

Yang lebih halus: rute job SUDAH memanggil konteks_kisi.urutkan, tetapi hanya
kalau urutannya BUKAN bawaan -- dengan anggapan isi.sort sudah menghasilkan
urutan yang sama untuk urutan bawaan. Catatan di sebelahnya bahkan
memperingatkan bahaya dua daftar urutan yang berbeda. Perangkapnya justru di
jalur yang dilewati.
"""
from __future__ import annotations

import json

import cv2
import numpy as np

from conftest import PW_PAUL, masuk


def _projek_campur_huruf(d):
    """Nama berkas yang urutannya BERBEDA antara peka dan tak peka huruf."""
    d.mkdir(parents=True, exist_ok=True)
    nama = ["detection_NOT_DETECTED_01.jpg", "detection_botol_01.jpg",
            "detection_NOT_DETECTED_02.jpg", "detection_botol_02.jpg",
            "Zebra_01.jpg", "apel_01.jpg"]
    for i, n in enumerate(nama):
        ip = d / n
        cv2.imwrite(str(ip), np.full((40, 60, 3), 40 + i * 20, np.uint8))
        ip.with_suffix(".json").write_text(json.dumps({
            "version": "0.4.36", "flags": {},
            "shapes": [{"label": "botol", "shape_type": "polygon",
                        "points": [[2, 2], [50, 2], [50, 30], [2, 30]]}],
            "imagePath": ip.name, "imageData": None,
            "imageHeight": 40, "imageWidth": 60}))
    return d, nama


def test_nama_ujinya_memang_membedakan_dua_kunci():
    """Kalau tidak, ujinya lulus tanpa menguji apa pun."""
    nama = ["detection_NOT_DETECTED_01.jpg", "detection_botol_01.jpg",
            "Zebra_01.jpg", "apel_01.jpg"]
    assert sorted(nama) != sorted(nama, key=str.lower)


def test_gambar_pertama_di_kisi_adalah_nomor_satu_di_kanvas(lingkungan, klien):
    masuk(klien, "paul", PW_PAUL)
    d, _ = _projek_campur_huruf(lingkungan["ruang"] / "urutjob")
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True

    gambar = [str(p) for p in sorted(d.glob("*.jpg"))]
    tid = klien.post("/api/tugas/bagi",
                     json={"pelabel": "paul", "gambar": gambar}).json()["id"]

    # Urutan yang BENAR-BENAR dirender kisi job, dibaca dari HTML-nya.
    # `ds` ikut, persis seperti tautan di UI: tampilan projek disimpan per tab,
    # jadi tanpa itu halamannya terbuka tetapi isinya kosong.
    html = klien.get(f"/tugas/{tid}?ds={d.name}").text
    import re
    di_kisi = re.findall(r'/label\?path=([^"&]+)', html)
    assert len(di_kisi) == len(gambar), f"{len(di_kisi)} ubin, {len(gambar)} gambar"

    from urllib.parse import unquote
    pertama = unquote(di_kisi[0])

    j = klien.get(f"/api/label-data?path={pertama}&job={tid}").json()
    assert j.get("ok") is not False, j
    assert j["posisi"] == [1, len(gambar)], (
        f"gambar pertama di kisi dilaporkan di posisi {j['posisi']} oleh kanvas")


def test_seluruh_urutan_kisi_sama_dengan_urutan_kanvas(lingkungan, klien):
    """Bukan cuma yang pertama: panah kiri/kanan menyusuri SELURUH daftar."""
    masuk(klien, "paul", PW_PAUL)
    d, _ = _projek_campur_huruf(lingkungan["ruang"] / "urutjob2")
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    gambar = [str(p) for p in sorted(d.glob("*.jpg"))]
    tid = klien.post("/api/tugas/bagi",
                     json={"pelabel": "paul", "gambar": gambar}).json()["id"]

    import re
    from urllib.parse import unquote
    html = klien.get(f"/tugas/{tid}?ds={d.name}").text
    di_kisi = [unquote(x) for x in re.findall(r'/label\?path=([^"&]+)', html)]
    assert len(di_kisi) == len(gambar), f"{len(di_kisi)} ubin, {len(gambar)} gambar"

    for n, jalur in enumerate(di_kisi, 1):
        j = klien.get(f"/api/label-data?path={jalur}&job={tid}").json()
        assert j["posisi"] == [n, len(di_kisi)], (
            f"{jalur.rsplit('/', 1)[-1]}: kisi ke-{n}, kanvas {j['posisi']}")


def test_satu_fungsi_pengurut_untuk_halaman_job(lingkungan):
    """Penjaga sumber: urutkan() tak boleh lagi dilewati untuk urutan bawaan.

    Inilah bentuk kesalahannya, dan ia akan kembali diam-diam kalau penjaganya
    cuma menguji hasil pada satu kumpulan nama tertentu.
    """
    import pathlib
    import re
    src = pathlib.Path("app/routers/tugas.py").read_text()
    i = src.index("urut = urut_q if urut_q in konteks_kisi.URUT")
    blok = src[i:i + 1400]
    assert "konteks_kisi.urutkan(" in blok, "halaman job berhenti memakai urutkan()"
    pakai = blok.index("konteks_kisi.urutkan(")
    penjaga = re.search(r"if urut != konteks_kisi\.URUT_BAWAAN:", blok[:pakai])
    assert penjaga is None, (
        "urutkan() kembali dilewati untuk urutan bawaan -- itu menghidupkan "
        "lagi dua kunci nama yang berbeda di satu halaman")
