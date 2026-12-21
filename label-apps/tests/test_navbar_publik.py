"""
Navbar halaman publik: satu peta yang sama di setiap halaman.

KENAPA ADA TES INI. Tiap halaman publik dulu menulis navbarnya sendiri, dan
keduanya langsung melenceng. Yang dilihat pemakai:

1. Jumlah tombolnya beda. Beranda punya tiga (Fitur, Jenis projek, Alur
   kerja), halaman fitur punya empat (Beranda, Fitur, Alur kerja, Peran tim).
2. "Beranda" hanya ada di halaman fitur. Di beranda sendiri ia lenyap, jadi
   pemakai tak pernah tahu apakah tombol itu memang ada atau tidak.
3. Isinya campur aduk. Sebagian tombol pindah halaman, sebagian lagi hanya
   menggulir ke bagian bawah halaman yang sedang dibuka, dan tampilannya
   sama persis. "Jenis projek" cuma berarti di beranda, "Peran tim" cuma di
   halaman fitur, jadi petanya berubah tiap pindah halaman.

Keputusannya: navbar adalah peta HALAMAN, bukan daftar isi satu halaman.
Isinya ditulis sekali di _nav_publik.html dan dipakai semua halaman publik,
sehingga tidak bisa lagi melenceng sendiri-sendiri. Bagian yang digulir di
dalam satu halaman punya tempatnya sendiri, yaitu strip bab di halaman itu.
"""
from __future__ import annotations

import re
from pathlib import Path

AKAR = Path(__file__).resolve().parents[1]
TEMPLAT = AKAR / "app" / "templates"
PARTIAL = TEMPLAT / "_nav_publik.html"
HALAMAN_PUBLIK = ("/landing", "/fitur", "/cara", "/tentang")


def _navbar(teks: str) -> list[tuple[str, str, bool]]:
    """(href, label, sedang dibuka) untuk tiap tombol di navbar."""
    m = re.search(r'<div class="nav-links">(.*?)</div>', teks, re.S)
    assert m, "navbar tak ketemu di halaman ini"
    keluar = []
    for h, sisa, isi in re.findall(
            r'<a[^>]*href="([^"]+)"([^>]*)>(.*?)</a>', m.group(1), re.S):
        keluar.append((h, re.sub(r"<[^>]+>", "", isi).strip(),
                       "aria-current" in sisa))
    return keluar


def test_navbar_ditulis_sekali_saja():
    """Sumber kemelencengannya: navbar disalin di tiap templat.

    Selama tiap halaman memegang salinannya sendiri, perbaikan di satu
    halaman tidak pernah sampai ke halaman lain, dan itu persis yang terjadi.
    """
    pemilik = [p.name for p in sorted(TEMPLAT.glob("*.html"))
               if 'class="nav-links"' in p.read_text(encoding="utf-8")]
    assert pemilik == [PARTIAL.name], \
        f"navbar publik ditulis di lebih dari satu tempat: {pemilik}"
    kerangka = (TEMPLAT / "_publik.html").read_text(encoding="utf-8")
    assert '{% include "_nav_publik.html" %}' in kerangka, \
        "kerangka publik tidak memasang navbar bersama"
    for nama in ("landing.html", "fitur.html", "cara.html", "tentang.html"):
        isi = (TEMPLAT / nama).read_text(encoding="utf-8")
        assert '{% extends "_publik.html" %}' in isi, \
            f"{nama} tidak memakai kerangka bersama, navbarnya bisa melenceng"


def test_tombolnya_sama_di_semua_halaman_publik(klien):
    """Peta yang berubah tiap pindah halaman bukan peta."""
    peta = {}
    for jalur in HALAMAN_PUBLIK:
        r = klien.get(jalur)
        assert r.status_code == 200, f"{jalur} -> {r.status_code}"
        peta[jalur] = [(h, label) for h, label, _ in _navbar(r.text)]
    nilai = list(peta.values())
    assert all(v == nilai[0] for v in nilai), f"navbar beda antar halaman: {peta}"
    assert nilai[0] == [("/landing", "Beranda"), ("/fitur", "Fitur"),
                        ("/cara", "Cara penggunaan"), ("/tentang", "Tentang")], nilai[0]


def test_navbar_hanya_berisi_tujuan_pindah_halaman(klien):
    """Tombol yang cuma menggulir ke bawah tidak boleh menyamar jadi halaman.

    Itulah yang membuat jumlah tombolnya beda-beda: bagian dalam halaman
    hanya ada di halaman yang memilikinya.
    """
    for jalur in HALAMAN_PUBLIK:
        for href, label, _ in _navbar(klien.get(jalur).text):
            assert "#" not in href, \
                f"{jalur}: tombol '{label}' menggulir di dalam halaman, bukan pindah"
            assert href.startswith("/"), f"{jalur}: href aneh untuk '{label}': {href}"


def test_halaman_yang_sedang_dibuka_ditandai(klien):
    """Navbar harus menjawab 'saya sedang di mana', bukan cuma 'ada apa saja'."""
    for jalur in HALAMAN_PUBLIK:
        tombol = _navbar(klien.get(jalur).text)
        aktif = [h for h, _, nyala in tombol if nyala]
        assert aktif == [jalur], f"{jalur}: yang bertanda {aktif}"


def test_navbar_tak_ikut_hilang_di_ponsel():
    """Tak ada tombol yang boleh disembunyikan, karena semuanya pindah halaman.

    Dulu beranda menyembunyikan SELURUH navbar di bawah 760px, dan di ponsel
    satu-satunya jalan yang tersisa adalah lambang tanpa label. Empat tujuan
    memang tak muat sebaris dengan lambang dan tombol masuk, jadi barisnya
    turun jadi baris sendiri, bukan dihilangkan.
    """
    css = (AKAR / "app" / "static" / "publik.css").read_text(encoding="utf-8")
    assert not re.search(r"\.nav-links\s*(a[^{]*)?\{[^}]*display:none", css), \
        "masih ada tombol navbar yang disembunyikan di layar sempit"
    assert re.search(r"\.nav-links\{order:3;width:100%", css), \
        "barisan tujuan tidak turun jadi baris sendiri di ponsel"
