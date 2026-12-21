"""Batch di projek tujuan harus bernama sama dengan yang tertulis di kartunya.

Dilaporkan 11 Desember 2026. Kartu "HI-29Sept-11Nov" (1.700 gambar) dikirim
dari sirsak-general ke coca-cola, keterangannya berhasil, tetapi di projek
tujuan tak ada apa pun bernama itu. Gambarnya ada semua; yang tak ada namanya.

Log prod menyebutkan sendiri apa yang terjadi:

    kirim gambar -> 'coca-cola': 1,700 disalin, 0 sudah-ada, 0 dilewati,
    label 1,693 ikut / 0 lewat (batch 'dari-sirsak-general')

SEBABNYA judul job punya TIGA lapis, dan rute kirim cuma membaca lapis
pertama. Yang disimpan di t["judul"] kosong untuk hampir semua job (di
sirsak-general: 9 dari 13); judul yang terbaca orang di kartu datang dari
lapis kedua, yaitu nama unggahan yang paling banyak menyumbang isi job itu.
Jadi kartunya bertuliskan "HI-29Sept-11Nov" sementara rutenya melihat string
kosong lalu memakai cadangannya, "dari-sirsak-general".

Aturannya kini tinggal di satu tempat (tugas.judul_job) dan dipakai papan
maupun rute kirim.

Hal KEDUA yang ikut dijaga di sini, dan ini bukan bug melainkan harapan yang
keliru: gambar kiriman memang mendarat di kolom "Belum ditugaskan", bukan
"Dikerjakan". Gambar dari projek lain itu baru bagi tujuannya, dan membuat
job di sana berarti menugaskan pekerjaan kepada orang yang mungkin tak punya
akses ke projek itu. Yang salah bukan perilakunya melainkan diamnya: pesan
"berhasil" tak menyebut nama batch maupun kolomnya, jadi orang menutup pesan
itu lalu mencari di kolom yang salah dengan nama yang salah.
"""
from __future__ import annotations

import json
import pathlib

import cv2
import numpy as np

from conftest import PW_PAUL, masuk

JS = (pathlib.Path(__file__).resolve().parents[1]
      / "app" / "static" / "anotasi.js").read_text()


def _projek(d, n, awalan):
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for i in range(n):
        ip = d / f"{awalan}-{i:02d}.jpg"
        cv2.imwrite(str(ip), np.full((40, 60, 3), 30 + i * 10, np.uint8))
        ip.with_suffix(".json").write_text(json.dumps({
            "version": "0.4.36", "flags": {},
            "shapes": [{"label": "botol", "shape_type": "polygon",
                        "points": [[2, 2], [50, 2], [50, 30], [2, 30]]}],
            "imagePath": ip.name, "imageData": None,
            "imageHeight": 40, "imageWidth": 60}))
        out.append(str(ip))
    return out


# ------------------------------------------------------------- aturan judul

def test_judul_job_tiga_lapis():
    from app.services import tugas

    t_simpan = {"judul": "ditulis manusia", "dibuat": "2026-12-01 10:00"}
    assert tugas.judul_job(t_simpan, ["a"], {"a": "batch-x"}) == "ditulis manusia"

    t_kosong = {"judul": "", "dibuat": "2026-12-01 10:00"}
    assert tugas.judul_job(t_kosong, ["a", "b", "c"],
                           {"a": "batch-x", "b": "batch-y", "c": "batch-y"}) \
        == "batch-y", "lapis kedua: unggahan penyumbang terbanyak"

    assert tugas.judul_job(t_kosong, ["a"], {}) == "Dibagi 2026-12-01"


def test_papan_dan_rute_kirim_memakai_aturan_yang_sama():
    """Dua salinan aturan ini sudah pernah menyimpang, dan akibatnya baru
    terlihat sesudah 1.700 gambar berpindah."""
    src = pathlib.Path("app/routers/tugas.py").read_text()
    i = src.index("batch_nama = ")
    assert "judul_job(" in src[i:i + 400], \
        "rute kirim kembali membaca judul mentah, bukan judul yang terbaca orang"
    pap = pathlib.Path("app/services/tugas.py").read_text()
    assert pap.count("def judul_job(") == 1


# ------------------------------------------------------------- ujung ke ujung

def test_batch_di_tujuan_bernama_sama_dengan_kartunya(lingkungan, klien):
    masuk(klien, "paul", PW_PAUL)
    ruang = lingkungan["ruang"]
    asal = _projek(ruang / "asal", 4, "foto")
    _projek(ruang / "tujuan", 2, "lain")

    assert klien.post(f"/setsrc?path={ruang / 'asal'}").json()["ok"] is True
    # Batch unggahan: inilah yang jadi judul kartu saat job tak berjudul.
    r = klien.post("/api/tag/pasang",
                   json={"paths": asal, "batch": "HI-29Sept-11Nov"}).json()
    assert r.get("ok") is not False, r

    tid = klien.post("/api/tugas/bagi",
                     json={"pelabel": "paul", "gambar": asal}).json()["id"]

    # Judul yang dilihat orang di papan.
    papan = klien.get(f"/anotasi?ds=asal").text
    assert "HI-29Sept-11Nov" in papan, "kartu tak menampilkan nama batchnya"

    j = klien.post("/api/tugas/kirim-ke-projek",
                   json={"job": tid, "tujuan": "tujuan", "ds": "asal",
                         "label": True}).json()
    assert j.get("ok") is True, j
    assert j["disalin"] == 4, j
    assert j["batch"] == "HI-29Sept-11Nov", (
        f"batch di tujuan bernama {j['batch']!r}, bukan seperti di kartunya")

    # Dan benar-benar tertulis di berkas tag projek tujuan.
    tag = json.loads((ruang / "tujuan" / ".tag.json").read_text())
    isi = tag.get("gambar") or tag
    nama = {str(v.get("batch") or "") for v in isi.values() if isinstance(v, dict)}
    assert "HI-29Sept-11Nov" in nama, nama


def test_judul_yang_ditulis_manusia_tetap_menang(lingkungan, klien):
    """Lapis pertama tidak boleh ikut tergeser oleh perbaikan ini."""
    masuk(klien, "paul", PW_PAUL)
    ruang = lingkungan["ruang"]
    asal = _projek(ruang / "asal2", 3, "foto")
    _projek(ruang / "tujuan2", 2, "lain")
    assert klien.post(f"/setsrc?path={ruang / 'asal2'}").json()["ok"] is True
    klien.post("/api/tag/pasang", json={"paths": asal, "batch": "unggahan-xyz"})
    tid = klien.post("/api/tugas/bagi",
                     json={"pelabel": "paul", "gambar": asal,
                           "judul": "Judul Pilihan Saya"}).json()["id"]
    j = klien.post("/api/tugas/kirim-ke-projek",
                   json={"job": tid, "tujuan": "tujuan2", "ds": "asal2"}).json()
    assert j.get("ok") is True, j
    assert j["batch"] == "Judul Pilihan Saya", j


# ------------------------------------------------------------------ pesannya

def test_pesan_menyebut_nama_batch_dan_kolomnya():
    """Pesan yang benar tetapi tak menolong sama buruknya dengan diam: orang
    menutupnya, lalu mencari di kolom yang salah dengan nama yang salah."""
    assert 'sebagai batch "%(a1)s"' in JS and "{a1: j.batch}" in JS
    assert "Belum ditugaskan" in JS


def test_dialognya_menyebutkan_itu_sebelum_dikonfirmasi():
    i = JS.find("Kirim gambar")
    blok = JS[i:i + 900]
    assert "Belum ditugaskan" in blok, \
        "orang baru tahu ke mana gambarnya mendarat SESUDAH menekan tombol"


def test_teks_yang_ditambahkan_tanpa_em_dash():
    """Aturan tetap untuk teks baru. Teks LAMA di berkas ini tidak diurus di
    sini: ia sudah ada sebelum perbaikan ini dan bukan bagian dari laporannya."""
    for potongan in ('sebagai batch', 'Belum ditugaskan', 'belum ditugaskan ke'):
        i = JS.find(potongan)
        assert i > 0, potongan
        assert "—" not in JS[max(0, i - 200):i + 200]
