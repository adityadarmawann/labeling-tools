"""Dialog panduan: bagian berisi prosa saja harus ikut terlihat.

Mesin penyaring dialog ini dulu hanya menghitung pasangan <dt>/<dd>, lalu
menyembunyikan setiap bagian yang hitungannya nol. Selama semua panduan
berbentuk daftar pintasan, cacatnya tak kelihatan. Begitu panduan klip Versi
dan Training ditulis sebagai paragraf, seluruh dialognya jadi kosong: isinya
ada di halaman, tetapi tak pernah tampil.
"""
from __future__ import annotations

import pathlib
import re

AKAR = pathlib.Path(__file__).resolve().parents[1]
JS = (AKAR / "app" / "static" / "app.js").read_text()
PANDUAN = sorted((AKAR / "app" / "templates").glob("_panduan_*.html"))


def test_paragraf_ikut_dihitung_sebagai_satuan_yang_bisa_dicari():
    """Yang dijaga: nasib sebuah bagian tidak lagi bergantung pada <dt>."""
    assert ":scope > p" in JS, "paragraf berdiri sendiri tak ikut disaring"
    # hitungannya satu, dipakai bersama oleh dt/dd dan paragraf
    assert JS.count("cocokDiBagian++") == 2


def test_judul_bagian_boleh_tak_ada_tanpa_meledak():
    """querySelector('h4') bisa null; dulu .textContent-nya langsung dibaca."""
    assert "sec.querySelector('h4').textContent" not in JS
    assert "h4 ? h4.textContent : ''" in JS


def test_tiap_bagian_panduan_punya_isi_yang_bisa_dicari():
    """Penjaga isi, bukan mesin: bagian tanpa <dt> maupun <p> tak akan pernah
    muncul, apa pun yang diketik di kotak cari."""
    assert PANDUAN, "tak ada berkas panduan yang diperiksa"
    for berkas in PANDUAN:
        teks = berkas.read_text()
        for i, bagian in enumerate(re.findall(r"<section>(.*?)</section>",
                                              teks, re.S), 1):
            # <p> di dalam <dd> tidak dihitung: nasibnya ikut dd itu
            luar = re.sub(r"<dd>.*?</dd>", "", bagian, flags=re.S)
            punya = bagian.count("<dt>") + luar.count("<p>")
            assert punya, f"{berkas.name} bagian {i} tanpa isi yang bisa dicari"
