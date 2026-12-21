"""
Kerangka bersama empat halaman publik.

KENAPA ADA TES INI. Beranda dan halaman Fitur dulu masing-masing memuat
salinan lengkapnya sendiri: token tema, navbar, kerangka section, pita
ajakan, kaki halaman, sampai saklar temanya. Dua salinan saja sudah
melenceng dan selisihnya terlihat pemakai:

  .section         padding 96px di beranda, 88px di halaman fitur
  .section-head    margin bawah 48px lawan 44px
  .cta-band        satu memakai warna paku, satu memakai token, dan yang
                   memakai token jadi terang-di-atas-terang saat tema gelap

Halaman publik sekarang ada EMPAT (Beranda, Fitur, Cara penggunaan,
Tentang). Empat salinan tak mungkin dijaga dengan tangan, jadi semuanya
memakai satu kerangka (_publik.html) dan satu berkas gaya (publik.css).
Halaman hanya mengisi judul tab, gayanya sendiri, dan isinya.
"""
from __future__ import annotations

import re
from pathlib import Path

AKAR = Path(__file__).resolve().parents[1]
TEMPLAT = AKAR / "app" / "templates"
GAYA_BERSAMA = AKAR / "app" / "static" / "publik.css"
HALAMAN = {
    "/landing": "landing.html",
    "/fitur": "fitur.html",
    "/cara": "cara.html",
    "/tentang": "tentang.html",
}


def test_semua_halaman_publik_terbuka_tanpa_login(klien):
    for jalur in HALAMAN:
        r = klien.get(jalur)
        assert r.status_code == 200, f"{jalur} -> {r.status_code}"


def test_gaya_bersama_satu_berkas_dan_dipakai_semua(klien):
    assert GAYA_BERSAMA.exists(), "publik.css hilang"
    for jalur in HALAMAN:
        s = klien.get(jalur).text
        assert len(re.findall(r'href="/static/publik\.css', s)) == 1, \
            f"{jalur} tidak memuat publik.css tepat sekali"


def test_token_tema_tidak_disalin_ke_halaman():
    """Token warna hanya boleh hidup di satu tempat.

    Selama tiap halaman memegang salinannya, satu halaman bisa diperbaiki
    dan tiga lainnya tertinggal, dan itu persis yang sudah terjadi.
    """
    assert "--ground:" in GAYA_BERSAMA.read_text(encoding="utf-8")
    for nama in HALAMAN.values():
        isi = (TEMPLAT / nama).read_text(encoding="utf-8")
        assert "--ground:" not in isi, f"{nama} menyalin token tema"
        assert ":root{" not in isi, f"{nama} menyalin blok :root"


def test_perabot_halaman_sama_di_semua_halaman(klien):
    """Navbar, pita ajakan, kaki halaman, dan saklar tema ada di semuanya.

    Pemakai pindah halaman tanpa kehilangan satu pun kendali yang tadi
    dipakainya, termasuk saklar terang/gelap.
    """
    for jalur in HALAMAN:
        s = klien.get(jalur).text
        for penanda, apa in (('class="nav-links"', "navbar"),
                             ('class="cta-band"', "pita ajakan"),
                             ("<footer>", "kaki halaman"),
                             ('id="tema"', "saklar tema")):
            assert penanda in s, f"{jalur} kehilangan {apa}"


def test_tiap_halaman_punya_judul_tab_sendiri(klien):
    judul = {}
    for jalur in HALAMAN:
        m = re.search(r"<title>(.*?)</title>", klien.get(jalur).text, re.S)
        assert m, f"{jalur} tanpa judul tab"
        judul[jalur] = m.group(1).strip()
    assert len(set(judul.values())) == len(judul), \
        f"ada judul tab yang kembar, tab peramban jadi tak bisa dibedakan: {judul}"


def test_alur_tujuh_langkah_pindah_ke_cara(klien):
    """Alur tujuh langkah dulu cuma satu bagian di beranda, tanpa penjelasan.

    Ia jadi halaman sendiri supaya punya ruang untuk diceritakan, dan supaya
    beranda kembali jadi pengantar, bukan manual. Tidak boleh ada di dua
    tempat sekaligus.
    """
    assert "Buat projek" not in klien.get("/landing").text, \
        "alur tujuh langkah masih tertinggal di beranda"
    cara = klien.get("/cara").text
    assert "Buat projek" in cara, "alur tujuh langkah hilang, bukan pindah"
    assert len(re.findall(r'class="fstep', cara)) == 7, \
        "jumlah langkah berubah; teks pengantarnya menyebut tujuh"


def test_tanpa_strip_em_dash_di_halaman_publik():
    berkas = list(HALAMAN.values()) + [
        "_publik.html", "_nav_publik.html", "_hero_publik.html", "_ajakan.html"]
    for nama in berkas:
        assert "—" not in (TEMPLAT / nama).read_text(encoding="utf-8"), \
            f"em-dash di teks UI pada {nama}, pakai koma atau titik"
