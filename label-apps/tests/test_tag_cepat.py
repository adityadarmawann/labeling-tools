"""Berkas tag tak perlu di-parse ulang di tiap render halaman.

tag.baca() mem-parse JSON penuh tiap dipanggil. Di prod, darma/coca-cola
punya berkas tag 3,45 MB, dan halaman Anotasi memanggilnya di SETIAP render,
dibayar setiap orang:

    tag.baca        23,5 ms   (55,1 ms saat mesinnya sibuk)
    tag.baca_cepat   0,0 ms

Simpanannya berkunci (mtime, ukuran) berkas, jadi ia MEMBATALKAN DIRINYA
SENDIRI. Itu bukan kemewahan melainkan syarat: pembatalan manual harus
dipasang di tiap jalur yang menulis, dan satu jalur yang terlupa berarti
nama batch yang salah bertahan sampai server dimulai ulang.
"""
from __future__ import annotations

import inspect
import json

from app.services import tag


def _ds(tmp_path):
    d = tmp_path / "p"
    d.mkdir()
    return d


def test_isinya_sama_dengan_baca(tmp_path):
    d = _ds(tmp_path)
    tag.pasang(d, ["a.jpg", "b.jpg"], batch="pagi")
    assert tag.baca_cepat(d)["gambar"] == tag.baca(d)["gambar"]


def test_panggilan_kedua_tak_parse_ulang(tmp_path):
    d = _ds(tmp_path)
    tag.pasang(d, ["a.jpg"], batch="pagi")
    assert tag.baca_cepat(d) is tag.baca_cepat(d)


def test_membatalkan_dirinya_saat_berkasnya_berubah(tmp_path):
    """Inti keamanannya. Tanpa ini, nama batch yang salah bertahan sampai
    server dimulai ulang."""
    d = _ds(tmp_path)
    tag.pasang(d, ["a.jpg"], batch="pagi")
    assert tag.baca_cepat(d)["gambar"]["a.jpg"]["batch"] == "pagi"
    tag.pasang(d, ["a.jpg"], batch="sore")
    assert tag.baca_cepat(d)["gambar"]["a.jpg"]["batch"] == "sore"


def test_berkas_belum_ada_tak_meledak(tmp_path):
    assert tag.baca_cepat(_ds(tmp_path))["gambar"] == {}


def test_berkas_rusak_tak_meledak(tmp_path):
    d = _ds(tmp_path)
    tag.pasang(d, ["a.jpg"], batch="pagi")
    (d / ".tag.json").write_text("{bukan json")
    assert tag.baca_cepat(d)["gambar"] == {}


def test_jalur_yang_MENULIS_tak_memakai_simpanan(tmp_path):
    """Yang dikembalikan baca_cepat dipakai bersama. Mengubahnya berarti
    mengubah apa yang dilihat pemanggil lain, dan kalau penulisannya lalu
    gagal, simpanannya memegang keadaan yang tak pernah ada di disk."""
    for fn in (tag.pasang, tag.rapikan):
        src = inspect.getsource(fn)
        assert "baca_cepat" not in src, fn.__name__
        assert "baca(ds)" in src, fn.__name__


def test_dua_projek_tak_tertukar(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(); b.mkdir()
    tag.pasang(a, ["x.jpg"], batch="A")
    tag.pasang(b, ["x.jpg"], batch="B")
    assert tag.baca_cepat(a)["gambar"]["x.jpg"]["batch"] == "A"
    assert tag.baca_cepat(b)["gambar"]["x.jpg"]["batch"] == "B"


def test_simpanan_dibatasi(tmp_path):
    """Tiap entri sebesar berkas tagnya; tanpa batas, membuka banyak projek
    menahan semuanya."""
    assert tag.MAKS_CACHE <= 16
    for i in range(tag.MAKS_CACHE + 4):
        d = tmp_path / f"p{i}"
        d.mkdir()
        tag.pasang(d, ["x.jpg"], batch=f"b{i}")
        tag.baca_cepat(d)
    assert len(tag._cache) <= tag.MAKS_CACHE


def test_tulis_membuang_entri_simpanan(tmp_path):
    """Lapis kedua, diuji sebagai KONTRAK, bukan lewat tabrakan mtime.

    Alasannya: granularitas mtime sistem berkas bisa lebih kasar daripada
    jarak dua penulisan, sehingga dua tulis beruntun yang ukurannya
    kebetulan sama menghasilkan (mtime, ukuran) IDENTIK dan pembacanya
    menyajikan nama batch yang sudah diganti. Terbukti saat dikerjakan:
    pasang "pagi" lalu "sore" dibaca kembali sebagai "pagi". Karena itu
    _tulis membuang entrinya sendiri, tak menunggu mtime.
    """
    d = _ds(tmp_path)
    tag.pasang(d, ["a.jpg"], batch="pagi")
    tag.baca_cepat(d)
    kunci = str(d / ".tag.json")
    assert kunci in tag._cache

    tag._tulis(d, tag.baca(d))
    assert kunci not in tag._cache, "_tulis wajib membuang entrinya sendiri"


def test_ganti_batch_beruntun_terbaca_benar(tmp_path):
    """Gejala yang dijaga, dari sisi pemakainya."""
    d = _ds(tmp_path)
    for b in ("pagi", "sore", "pagi", "malam"):
        tag.pasang(d, ["a.jpg"], batch=b)
        assert tag.baca_cepat(d)["gambar"]["a.jpg"]["batch"] == b


def test_pencacah_tulis_selalu_naik(tmp_path):
    """Tanda yang PASTI berubah, untuk pemakai yang menyimpan petanya sendiri.

    (mtime, ukuran) tidak cukup: mengganti nama batch "pagi" jadi "sore" tak
    mengubah ukuran, dan granularitas mtime bisa lebih kasar daripada jarak
    dua penulisan. Tanpa pencacah ini, papan Anotasi menampilkan nama batch
    LAMA sesudah diganti -- ditangkap uji saat dikerjakan, bukan ditebak.
    """
    d = _ds(tmp_path)
    assert tag.versi_tulis(d) == 0
    tag.pasang(d, ["a.jpg"], batch="pagi")
    v1 = tag.versi_tulis(d)
    assert v1 > 0
    tag.pasang(d, ["a.jpg"], batch="sore")       # ukuran SAMA
    assert tag.versi_tulis(d) > v1


def test_pencacah_terpisah_per_projek(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(); b.mkdir()
    tag.pasang(a, ["x.jpg"], batch="A")
    assert tag.versi_tulis(b) == 0
