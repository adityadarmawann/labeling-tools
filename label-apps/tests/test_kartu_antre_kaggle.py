"""Kartu training tidak boleh bilang "epoch berjalan" saat kernel MENGANTRE.

LATAR BELAKANG. Angka epoch di kartu `epochs_done + 1`, maksudnya "sedang
menuju epoch ini". Untuk training lokal itu benar: prosesnya memang sudah
mengiterasi. Untuk Kaggle tidak. Kernel bisa duduk berjam-jam di antrean
Kaggle sebelum menyentuh satu gambar pun, dan selama itu kartu menulis
"epoch 1 dari 250 - berjalan".

Terlihat pada L6 "logo-v1-1", 14 Desember 2026: layar ANNOTATE menulis epoch 1
berjalan, sementara halaman Kaggle berbunyi "Queued" dan `epochs_done` masih
0. User membuka Kaggle justru karena curiga, dan ia benar.

Perbaikan ini BERGANTUNG pada pembersihan keluaran kaggle CLI (`_tanpa_bising`):
tanpa itu medan `remote` berisi peringatan versi sepanjang ~140 karakter lalu
dipotong di 200, sehingga kata QUEUED-nya tidak pernah ikut tersimpan dan
pemeriksaan di bawah tidak akan pernah cocok.
"""
from __future__ import annotations

import pathlib
import re

JS = (pathlib.Path(__file__).resolve().parents[1]
      / "app" / "static" / "latih.js").read_text(encoding="utf-8")
PY = (pathlib.Path(__file__).resolve().parents[1]
      / "app" / "services" / "latih_kaggle.py").read_text(encoding="utf-8")


def test_kartu_punya_keadaan_antre_kaggle():
    assert "antreKaggle" in JS
    i = JS.index("const antreKaggle")
    blok = JS[i:i + 300]
    assert "'kaggle'" in blok, "tidak dibatasi ke backend kaggle"
    assert "queued" in blok.lower(), "tidak membaca status remote"


def test_hanya_berlaku_kalau_belum_ada_epoch():
    """Sesudah epoch pertama masuk, angka epoch memang benar lagi."""
    i = JS.index("const antreKaggle")
    assert "epochs_done > 0" in JS[i:i + 300]


def test_teks_antre_menyebut_mesinnya():
    """ANNOTATE melatih di tiga tempat (GPU server ini, clvision, Kaggle) dan
    dua di antaranya punya antreannya sendiri. "Mengantre" tanpa menyebut di
    mana membuat orang mencari masalah di mesin yang salah."""
    i = JS.index("dalam antrean GPU Kaggle")
    assert "belum melatih" in JS[i:i + 60]

    # Antrean GPU lokal juga harus menyebut mesinnya, supaya tidak tertukar.
    LJ = (pathlib.Path(__file__).resolve().parents[1]
          / "app" / "services" / "latih_jalan.py").read_text(encoding="utf-8")
    j = LJ.index('keadaan="antre"')
    blok = LJ[j:j + 300].replace("\n", " ")
    assert "server ini" in blok, blok[:200]


def test_teks_berjalan_diganti_saat_antre():
    i = JS.index("dalam antrean GPU Kaggle")
    blok = JS[max(0, i - 260):i + 160]
    assert ("T('epoch %(a1)s dari %(a2)s · berjalan', "
            "{a1: angka(epNo), a2: angka(t.epochs)})") in blok, \
        "cabang 'berjalan' tidak lagi bersebelahan dengan cabang antre"


def test_tidak_menebak_saat_status_tak_terbaca():
    """Status yang tidak terbaca tidak boleh membuat kartu menyimpulkan antre
    MAUPUN berjalan dengan yakin; yang dipakai cuma kalau Kaggle memang bilang
    queued."""
    i = JS.index("const antreKaggle")
    blok = JS[i:i + 300]
    assert re.search(r"/queued/i\.test", blok), blok


def test_bergantung_pada_pembersih_bising_cli():
    """Tanpa ini medan remote tidak pernah memuat kata QUEUED."""
    assert "_tanpa_bising" in PY
    assert "outdated `kaggle` version" in PY
    # dipanggil di mulut CLI, bukan di satu-dua pemanggil saja
    i = PY.index("def _kg(")
    assert "_tanpa_bising(" in PY[i:i + 900]
