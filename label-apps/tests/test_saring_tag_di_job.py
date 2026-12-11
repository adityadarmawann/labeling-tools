"""Halaman job bisa disaring per tag dan per unggahan, seperti kisi Dataset.

LATAR BELAKANG. Ditanyakan 11 Desember 2026: "belum ada fitur filter
berdasarkan tag ya seperti di tab dataset?" Memang belum. Halaman job satu-
satunya kisi tanpa keduanya, padahal justru di sinilah orang bekerja per
unggahan: "kerjakan batch HI-29Sept dulu" tak bisa dijawab tanpa menyaringnya.

Yang dijaga berkas ini bukan cuma saringannya ada, melainkan SEJALAN. Saringan
yang hanya bekerja di grid tetapi tidak terbawa ke kanvas adalah bentuk bug
yang sudah dua kali terjadi di aplikasi ini, dan dua-duanya baru ketahuan dari
nomor "x / y" yang salah di kanvas.
"""
from __future__ import annotations

import json
import re
from urllib.parse import unquote

import cv2
import numpy as np

from conftest import PW_PAUL, masuk


def _buat(d, n):
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for i in range(n):
        ip = d / f"g{i:03d}.jpg"
        cv2.imwrite(str(ip), np.full((40, 60, 3), 30 + i * 5, np.uint8))
        ip.with_suffix(".json").write_text(json.dumps({
            "version": "0.4.36", "flags": {},
            "shapes": [{"label": "botol", "shape_type": "polygon",
                        "points": [[2, 2], [50, 2], [50, 30], [2, 30]]}],
            "imagePath": ip.name, "imageData": None,
            "imageHeight": 40, "imageWidth": 60}))
        out.append(str(ip))
    return out


def _siap(lingkungan, klien, nama):
    """9 gambar: 4 batch-a (2 ber-tag 'rusak'), 5 batch-b."""
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / nama
    g = _buat(d, 9)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    klien.post("/api/tag/pasang", json={"paths": g[:4], "batch": "batch-a"})
    klien.post("/api/tag/pasang", json={"paths": g[4:], "batch": "batch-b"})
    klien.post("/api/tag/pasang", json={"paths": g[:2], "tambah": ["rusak"]})
    tid = klien.post("/api/tugas/bagi",
                     json={"pelabel": "paul", "gambar": g}).json()["id"]
    return d, g, tid


def _kisi(klien, d, tid, qs=""):
    html = klien.get(f"/tugas/{tid}?ds={d.name}" + (f"&{qs}" if qs else "")).text
    return html, [unquote(x) for x in re.findall(r'/label\?path=([^"&]+)', html)]


def test_menu_tag_muncul_dengan_hitungannya(lingkungan, klien):
    d, g, tid = _siap(lingkungan, klien, "tagmenu")
    html, _ = _kisi(klien, d, tid)
    assert 'id="jb-menu-tag"' in html, "menu tag tak dirender"
    assert "batch-a" in html and "batch-b" in html
    assert "rusak" in html
    # Hitungannya dari JOB INI, bukan dari seluruh projek.
    assert re.search(r'value="batch-a"[^>]*>\s*<span class="cb"></span><span>batch-a</span><b>4</b>',
                     html) or ">batch-a</span><b>4</b>" in html, \
        "hitungan unggahan tak sesuai isi job"


def test_saring_unggahan_terbawa_ke_kanvas(lingkungan, klien):
    d, g, tid = _siap(lingkungan, klien, "tagbatch")
    _, kartu = _kisi(klien, d, tid, "bt=batch-a")
    assert len(kartu) == 4, f"kisi menampilkan {len(kartu)} kartu"
    for n, jalur in enumerate(kartu, 1):
        j = klien.get(f"/api/label-data?path={jalur}&job={tid}&bt=batch-a").json()
        assert j["posisi"] == [n, 4], f"{jalur}: {j['posisi']}"


def test_saring_tag_terbawa_ke_kanvas(lingkungan, klien):
    d, g, tid = _siap(lingkungan, klien, "tagtag")
    _, kartu = _kisi(klien, d, tid, "tg=rusak")
    assert len(kartu) == 2, f"kisi menampilkan {len(kartu)} kartu"
    for n, jalur in enumerate(kartu, 1):
        j = klien.get(f"/api/label-data?path={jalur}&job={tid}&tg=rusak").json()
        assert j["posisi"] == [n, 2]


def test_tag_dan_saringan_lain_bergabung(lingkungan, klien):
    d, g, tid = _siap(lingkungan, klien, "taggabung")
    _, kartu = _kisi(klien, d, tid, "bt=batch-a&tg=rusak")
    assert len(kartu) == 2
    _, urut = _kisi(klien, d, tid, "bt=batch-a&s=nama-turun")
    assert len(urut) == 4
    for n, jalur in enumerate(urut, 1):
        j = klien.get(
            f"/api/label-data?path={jalur}&job={tid}&bt=batch-a&s=nama-turun").json()
        assert j["posisi"] == [n, 4]


def test_pindah_tab_dan_halaman_tak_membuang_tag(lingkungan, klien):
    """Tautan tab dan paginasi memakai makro jt(); saringan yang tertinggal di
    sana membuat memilih tab diam-diam membuang tag yang sedang dipakai."""
    d, g, tid = _siap(lingkungan, klien, "tagtab")
    html, _ = _kisi(klien, d, tid, "bt=batch-a")
    tautan = re.findall(r'href="(/tugas/[^"]+)"', html)
    tab = [t for t in tautan if "saring=" in t]
    assert tab, "tautan tab tak ditemukan"
    for t in tab:
        assert "bt=batch-a" in t.replace("&amp;", "&"), \
            f"tautan tab membuang saringan unggahan: {t}"


def test_form_lain_menitipkan_tag(lingkungan, klien):
    """Form cari, per halaman, dan loncat halaman harus menitipkan tg/bt."""
    d, g, tid = _siap(lingkungan, klien, "tagform")
    html, _ = _kisi(klien, d, tid, "bt=batch-a&tg=rusak")
    for form in re.findall(r'<form[^>]*>.*?</form>', html, re.S):
        if 'name="tg"' in form and 'type="checkbox"' in form:
            continue                      # form tag itu sendiri
        if 'name="q"' in form or 'name="per"' in form or 'name="hal"' in form:
            assert 'name="bt"' in form, f"form tak menitipkan bt: {form[:90]}"


def test_kunci_snapshot_memuat_tag_dan_unggahan():
    """Tanpa ini, mengganti tag tidak membatalkan snapshot navigasi dan kanvas
    terus menyusuri daftar tag sebelumnya."""
    from app.routers.annotate import _kunci_nav
    dasar = _kunci_nav("j1", "semua", "semua", (), False)
    assert _kunci_nav("j1", "semua", "semua", (), False, tag=("rusak",)) != dasar
    assert _kunci_nav("j1", "semua", "semua", (), False, batch="batch-a") != dasar
