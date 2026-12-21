"""Tong sampah di labeler membuang GAMBAR, bukan objek terpilih.

LATAR BELAKANG. Dilaporkan 11 Desember 2026: "fitur hapus di halaman labeler
ini harusnya hapus image dari batch, kalo sekarang malah hapus objek yang
dipilih."

Tombol itu memang jalan KETIGA untuk menghapus objek -- tombol Del dan menu
klik kanan sudah menyediakannya -- jadi mengubahnya tidak membuat siapa pun
kehilangan jalan. Yang tidak ada sama sekali adalah tindakan tingkat GAMBAR:
pelabel menemukan foto yang jelas tak terpakai, dan satu-satunya cara
membuangnya adalah keluar ke grid, mencarinya lagi di antara belasan ribu
kartu, mencentangnya, lalu menekan "Hapus dari projek".

Tong sampah juga arti yang lazim di CVAT maupun Roboflow: objek dihapus
dengan Del, media dibuang dengan ikon ini.

YANG DIJAGA DI SINI, selain tombolnya berpindah arti:

1. Izinnya dibaca dari fungsi yang SAMA dengan rutenya. Tombol dengan penjaga
   sendiri selalu berakhir sama: ia tampil untuk orang yang rutenya tolak,
   dan satu-satunya kabar yang ia terima adalah pesan galat sesudah
   menekannya. Halaman job pernah kena persis itu dengan tombol "Latar".
2. Buangnya ke tempat sampah projek, bukan unlink. Satu klik keliru di sini
   berarti jam kerja pelabelan hilang.
3. Objek tetap bisa dihapus lewat Del dan menu klik kanan.
"""
from __future__ import annotations

import json
import pathlib
import re

import cv2
import numpy as np

from conftest import PW_ANGGI, PW_PAUL, masuk

JS = (pathlib.Path(__file__).resolve().parents[1]
      / "app" / "static" / "label.js").read_text()
HTML = (pathlib.Path(__file__).resolve().parents[1]
        / "app" / "templates" / "label.html").read_text()


def _projek(d, n=3):
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for i in range(n):
        ip = d / f"g{i:03d}.jpg"
        cv2.imwrite(str(ip), np.full((40, 60, 3), 30 + i * 30, np.uint8))
        ip.with_suffix(".json").write_text(json.dumps({
            "version": "0.4.36", "flags": {},
            "shapes": [{"label": "botol", "shape_type": "polygon",
                        "points": [[2, 2], [50, 2], [50, 30], [2, 30]]}],
            "imagePath": ip.name, "imageData": None,
            "imageHeight": 40, "imageWidth": 60}))
        out.append(str(ip))
    return out


# ------------------------------------------------------------- tombol & teks

def test_tombol_hapus_objek_diganti_tombol_buang_gambar():
    assert 'id="btn-del"' not in HTML, "tombol hapus objek masih di bar atas"
    assert 'id="btn-buang"' in HTML
    i = HTML.index('id="btn-buang"')
    assert "tempat sampah" in HTML[i:i + 200], \
        "judulnya tak menyebut ke mana gambarnya pergi"


def test_objek_tetap_bisa_dihapus_dengan_del_dan_klik_kanan():
    """Kalau dua jalan ini ikut hilang, yang diperbaiki malah jadi regresi."""
    assert "ev.key === 'Delete') hapusTerpilih()" in JS
    assert "hapusTerpilih, true]" in JS, "menu klik kanan kehilangan Hapus objek"


def test_konfirmasi_menyebut_nama_berkas():
    """"Buang gambar ini?" tanpa nama tak bisa dijawab orang yang baru saja
    berpindah gambar dengan panah."""
    i = JS.index("async function buangGambarIni")
    blok = JS[i:i + 1200]
    assert "confirm(" in blok
    # Namanya kini lewat pengganti bernama supaya urutan katanya boleh
    # berbeda antar bahasa; yang dijaga tetap sama: namanya ikut disebut.
    assert "D.nama" in blok and "%(a1)s" in blok
    assert "dipulihkan" in blok, "orang tak diberi tahu bahwa ini bisa dibatalkan"


def test_tak_menanyakan_simpan_untuk_gambar_yang_sudah_dibuang():
    i = JS.index("async function buangGambarIni")
    blok = JS[i:i + 1400]
    assert "S.kotor = false" in blok


# -------------------------------------------------------------------- izin

def test_tombol_hanya_untuk_yang_boleh_membuang(lingkungan, klien):
    """Penjaga templat harus sama dengan penjaga rutenya."""
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / "buang"
    g = _projek(d)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    html = klien.get(f"/label?path={g[0]}&ds={d.name}").text
    assert 'id="btn-buang"' in html, "pemilik tak melihat tombolnya"
    assert '"boleh_buang": true' in html.replace(" ", " ")


def test_penjaga_templat_memakai_fungsi_yang_sama_dengan_rute():
    rute = (pathlib.Path(__file__).resolve().parents[1]
            / "app" / "routers" / "annotate.py").read_text()
    i = rute.index("boleh_buang =")
    assert "boleh_unggah" in rute[i:i + 120], \
        "halaman memakai penjaga sendiri, bukan penjaga rutenya"
    tugas = (pathlib.Path(__file__).resolve().parents[1]
             / "app" / "routers" / "tugas.py").read_text()
    j = tugas.index('@router.post("/api/tugas/hapus-gambar")')
    assert "boleh_unggah" in tugas[j:j + 1400]


# ------------------------------------------------------------- ujung ke ujung

def test_membuang_gambar_memindahkannya_ke_sampah(lingkungan, klien):
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / "buang2"
    g = _projek(d, 3)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True

    j = klien.post("/api/tugas/hapus-gambar", json={"gambar": [g[1]]}).json()
    assert j.get("ok") is True, j

    assert not pathlib.Path(g[1]).exists(), "berkasnya masih di tempat semula"
    sampah = list((d / "_sampah-gambar").rglob("*.jpg"))
    assert [p.name for p in sampah] == ["g001.jpg"], \
        f"tak ada di tempat sampah: {sampah}"
    # Anotasinya ikut, supaya memulihkannya berarti memulihkan pekerjaannya.
    assert list((d / "_sampah-gambar").rglob("*.json")), "anotasinya tertinggal"

    # Dan hilang dari kanvas: 3 gambar jadi 2.
    data = klien.get(f"/api/label-data?path={g[0]}&ds={d.name}").json()
    assert data["posisi"][1] == 2, data["posisi"]


def test_pelabel_biasa_ditolak(lingkungan, klien, aplikasi):
    """Labeler yang cuma melabeli tidak membuang gambar orang."""
    from conftest import klien_baru

    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / "buang3"
    g = _projek(d, 2)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    klien.post("/api/tugas/bagi", json={"pelabel": "anggi", "gambar": g})

    k2 = klien_baru(aplikasi, "anggi", PW_ANGGI)
    k2.post(f"/setsrc?path={d}")
    r = k2.post("/api/tugas/hapus-gambar", json={"gambar": [g[0]]}).json()
    assert r.get("ok") is False, "pelabel biasa berhasil membuang gambar"
    assert pathlib.Path(g[0]).exists()
