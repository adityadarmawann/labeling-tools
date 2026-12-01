"""Pindah gambar tidak boleh ikut mengantre di belakang SAM.

Dilaporkan dari pemakaian, 1 Desember 2026, saat tiga pelabel bekerja di
projek darma/coca-cola (12.986 gambar): "perpindahan dari image ke kiri atau
ke kanan cenderung lama". Ditanyakan juga, tepat: kenapa model segmentasi
berpengaruh pada perpindahan gambar, padahal keduanya pekerjaan yang berbeda.

Jalurnya memang terpisah, tetapi bertemu di dua tempat:

1. Kanvas memanggil /api/sam/panaskan SETIAP gambar tampil, bukan hanya saat
   diklik. Menyusuri dengan panah berarti menitipkan satu encode penuh per
   gambar yang dilewati, dan pada sam3:latest satu encode 1,29 dtk (sam2:small
   0,17 dtk). Antreannya tumbuh lebih cepat daripada habisnya.

2. Seluruh pekerjaan SAM diserialkan satu kunci global, dan dulu dijalankan
   lewat asyncio.to_thread -- kolam utas BAWAAN yang dipakai seluruh aplikasi,
   16 utas di mesin ini. Utas yang menunggu giliran SAM duduk di kolam itu
   tanpa mengerjakan apa pun, sehingga /api/label-data (pindah gambar) ikut
   menunggu utas kosong.

Tiga perbaikannya diuji di sini: pemanasan mengalah, SAM punya kolam sendiri,
dan pemanasan ditunda supaya gambar yang sekadar dilewati tidak ikut dipanaskan.
"""
from __future__ import annotations

import asyncio
import pathlib
import threading
import time

import pytest

from app.services import autolabel

JS = (pathlib.Path(__file__).resolve().parents[1]
      / "app" / "static" / "label.js").read_text()
RUTE = (pathlib.Path(__file__).resolve().parents[1]
        / "app" / "routers" / "annotate.py").read_text()


@pytest.fixture(autouse=True)
def _bersih():
    autolabel._cache.clear()
    autolabel._panas.clear()
    yield
    autolabel._cache.clear()
    autolabel._panas.clear()


# -------------------------------------------------- pemanasan mengalah

def test_pemanasan_mengalah_kalau_mesinnya_dipakai(tmp_path):
    """Inti perbaikannya: pemanasan tidak pernah menambah antrean.

    Mobilesam dipakai, bukan model bawaan: ia selalu ada di kedua venv, dan
    uji ini soal KUNCI-nya, bukan soal modelnya.
    """
    ip = tmp_path / "a.jpg"
    ip.write_bytes(b"x" * 64)
    autolabel._KUNCI.acquire()
    try:
        t0 = time.monotonic()
        hasil = autolabel.panaskan(ip, "mobilesam")
        lama = time.monotonic() - t0
    finally:
        autolabel._KUNCI.release()
    assert hasil is False, "pemanasan harus menyerah, bukan memaksa"
    assert lama < 0.5, f"pemanasan memblokir {lama:.2f} dtk, mestinya langsung"


def test_segmentasi_sungguhan_tetap_menunggu_gilirannya():
    """Yang ditunggu orang di depan kanvas TIDAK boleh ikut menyerah.

    Kalau klik sungguhan ikut memakai tunggu=False, ia akan gagal diam-diam
    setiap kali ada orang lain yang sedang memakai mesinnya.
    """
    import inspect
    tanda = inspect.signature(autolabel._segment)
    assert tanda.parameters["tunggu"].default is True


def test_sibuk_bukan_galat_yang_ditampilkan():
    """Sibuk itu keadaan normal, bukan kerusakan: ia turunan Exception
    tersendiri supaya tidak tertukar dengan 'model tak dikenal'."""
    assert issubclass(autolabel.Sibuk, Exception)
    assert not issubclass(autolabel.Sibuk, autolabel.TidakAdaObjek)


# -------------------------------------------------- kolam utas terpisah

def test_sam_punya_kolam_utas_sendiri():
    # Nama utas dibaca DI DALAM kolam, bukan di luar.
    async def jalan():
        return await autolabel.di_kolam(lambda: threading.current_thread().name)

    nama = asyncio.run(jalan())
    assert nama.startswith("sam"), f"pekerjaan SAM jalan di utas {nama!r}"


def test_kolam_sam_tak_mungkin_menghabiskan_kolam_bawaan():
    """Berapa pun antrean SAM, pekerjaan lain tetap dapat utas."""
    assert autolabel._KOLAM._max_workers <= 4


def test_rute_sam_tak_lagi_memakai_kolam_bawaan():
    """Penjaga regresi: satu to_thread yang lolos mengembalikan gandengannya."""
    assert "to_thread(autolabel" not in RUTE
    for fn in ("dari_kotak", "dari_titik", "panaskan", "dari_teks"):
        assert f"di_kolam(autolabel.{fn}" in RUTE, fn


# -------------------------------------------------- pemanasan ditunda

def test_pemanasan_ditunda_bukan_dikirim_tiap_gambar():
    i = JS.index("function panaskanSam(")
    blok = JS[i:i + 300]
    assert "clearTimeout(_panasWaktu)" in blok
    assert "setTimeout(_panaskanSekarang, JEDA_PANAS)" in blok
    assert "const JEDA_PANAS = 350;" in JS


# -------------------------------------------------- simpan diserialkan

def test_simpan_diserialkan():
    """Dua simpanan bersamaan membawa `dasar` yang sama, dan yang kedua lalu
    dinilai server sebagai menimpa tulisan orang lain. Itulah asal peringatan
    "berubah di disk" yang muncul pada satu tab tanpa ada orang kedua."""
    assert "let _simpanJalan = null;" in JS
    i = JS.index("async function simpan(diam = false) {")
    blok = JS[i:JS.index("async function _simpanSekali(")]
    assert "await sebelumnya" in blok, "yang kedua harus menunggu yang pertama"
    assert "_simpanJalan = jalan" in blok
    assert "return _simpanSekali(diam)" in blok


def test_jawaban_simpan_tak_menyentuh_gambar_lain():
    """Jawaban bisa tiba sesudah orangnya pindah gambar (tombol kembali
    peramban tidak menunggu simpanan). Cap waktu gambar tadi tak boleh
    mendarat di gambar yang sekarang."""
    i = JS.index("async function _simpanSekali(")
    blok = JS[i:i + 4000]
    assert "const jalur = D.path;" in blok
    assert "const masihDisini = (D.path === jalur);" in blok
    assert "if (!masihDisini) return;" in blok
    # Konflik milik gambar lain tak boleh memuat ulang halaman yang sekarang.
    j = blok.index("if (j && j.konflik)")
    assert "if (!masihDisini)" in blok[j:j + 400]
