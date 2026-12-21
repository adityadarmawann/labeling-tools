"""
Halaman /fitur: ilustrasi di kiri, teks di kanan, dan satu jalan pulang yang
benar-benar terlihat.

KENAPA ADA TES INI. Halaman ini tak pernah dijaga tes apa pun, dan dua
kesalahannya baru ketahuan dari tangkapan layar pemakai:

1. Tak ada satu pun kontrol berlabel untuk kembali ke beranda. Link ke
   /landing sebenarnya ADA EMPAT (lambang di nav, remah navigasi, tombol di
   dasar halaman, lambang di kaki halaman), dan tak satu pun berlabel sebagai
   jalan keluar. Di bawah 760px `.nav-links` disembunyikan dan tak ada menu
   pengganti, jadi di ponsel satu-satunya jalan pulang yang tetap terlihat
   adalah lambang tanpa label.
2. Hero-nya satu kolom, sementara beranda dua kolom dengan ilustrasi di
   kanan. Keduanya halaman publik yang sama keluarganya, dan pasangan yang
   tidak dicerminkan terbaca sebagai kelalaian, bukan pilihan.

3. Paragraf hero berakhir dengan kalimat "Enam area kerjanya:", tetapi
   keenam area itu dulu berada di bilah terpisah jauh di bawah hero dan rata
   kiri halaman, sementara paragrafnya rata kiri KOLOM KANAN. Kalimat
   pengantar dan daftarnya jadi terbaca sebagai dua hal yang tak berhubungan.

Yang dijaga di bawah adalah keputusannya, bukan pikselnya: urutan kolom,
Beranda berada di navbar bersama tautan lain (bukan di strip bab, yang itu
daftar isi halaman ini), ia tidak ikut hilang di lebar ponsel, dan daftar bab
menempel pada paragraf yang memperkenalkannya tanpa kehilangan perannya
sebagai penunjuk jalan sepanjang halaman.
"""
from __future__ import annotations

import re
from pathlib import Path

AKAR = Path(__file__).resolve().parents[1]
BERKAS = AKAR / "app" / "templates" / "fitur.html"


def _isi() -> str:
    return BERKAS.read_text(encoding="utf-8")


def test_halaman_fitur_terbuka_tanpa_login(klien):
    """Halaman pemasaran, jadi ia harus bisa dibuka orang yang belum punya akun."""
    r = klien.get("/fitur")
    assert r.status_code == 200, r.status_code
    assert "Fitur lengkap" in r.text


def test_ilustrasi_di_kiri_teks_di_kanan():
    """Cermin dari beranda yang teks di kiri dan ilustrasi di kanan.

    Diperiksa lewat URUTAN DOM, bukan CSS: itulah yang menentukan urutan baca
    dan urutan fokus, dan itu pula yang tetap benar kalau kelas CSS-nya suatu
    saat diganti nama.
    """
    s = _isi()
    for kelas in ("head-grid", "head-art", "head-copy"):
        assert f'class="{kelas}"' in s or f'class="wrap {kelas}"' in s, \
            f"kerangka hero dua kolom hilang: {kelas}"
    assert s.index('class="head-art"') < s.index('class="head-copy"'), \
        "teks mendahului ilustrasi; di halaman ini ilustrasinya yang di kiri"


def test_tiga_teks_hero_utuh():
    """Yang diubah tata letaknya, bukan kalimatnya."""
    s = _isi()
    assert ">Fitur lengkap<" in s
    assert '<span class="hl">One way</span> from label to model.' in s
    assert ("ANNOTATE menyatukan anotasi, kerja tim, dataset, versi, "
            "training, dan ekspor dalam satu projek, untuk gambar maupun "
            "video. Enam area kerjanya:") in re.sub(r"\s+", " ", s)


def test_beranda_ada_di_navbar_bersama_tautan_lain():
    """Tempatnya di navbar, sebaris dengan Fitur, Alur kerja, dan Peran tim.

    Pernah dicoba ditaruh di strip bab, dan ditolak: strip itu daftar ISI
    halaman ini, sedangkan Beranda berpindah halaman. Mencampur keduanya
    membuat satu baris memikul dua maksud yang berbeda.
    """
    s = _isi()
    m = re.search(r'<div class="nav-links">(.*?)</div>', s, re.S)
    assert m, "nav-links tak ketemu"
    tautan = re.findall(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', m.group(1), re.S)
    peta = [(h, re.sub(r"<[^>]+>", "", t).strip()) for h, t in tautan]
    assert ("/landing", "Beranda") in peta, peta
    assert peta[0] == ("/landing", "Beranda"), \
        f"Beranda bukan yang pertama di navbar: {peta}"
    # Halaman ini sendiri yang menyandang aria-current, bukan Beranda.
    blok = m.group(1)
    bar = re.search(r'<a[^>]*href="/landing"[^>]*>', blok).group(0)
    assert "aria-current" not in bar, "Beranda menyandang aria-current"


def test_beranda_tak_ikut_hilang_di_ponsel():
    """Di bawah 760px nav-links dulu disembunyikan SELURUHNYA, dan tak ada
    menu pengganti di berkas ini sama sekali. Akibatnya di ponsel satu-satunya
    jalan pulang yang tetap terlihat adalah lambang tanpa label.

    Yang boleh hilang hanya tautan DALAM halaman; yang berpindah halaman
    harus bertahan.
    """
    s = _isi()
    assert "nav-pulang" in s, "penanda tautan yang bertahan di ponsel hilang"
    assert re.search(r"\.nav-links a:not\(\.nav-pulang\)\{display:none\}", s), \
        "aturan ponsel menyembunyikan seluruh nav-links, Beranda ikut hilang"
    assert not re.search(r"@media \(max-width:760px\)\{\.nav-links\{display:none\}", s), \
        "aturan lama yang menyembunyikan semuanya masih ada"


def test_strip_bab_hanya_berisi_bab():
    s = _isi()
    nav = re.search(r'<nav class="chap" id="chapnav".*?</nav>', s, re.S)
    assert nav, "#chapnav tak ketemu"
    assert "/landing" not in nav.group(0), \
        "ada tautan pindah halaman di dalam daftar isi halaman ini"
    assert len(re.findall(r"<a ", nav.group(0))) == 6, \
        "jumlah bab berubah; scroll-spy dan tesnya ikut perlu ditinjau"
    assert "chap-back" not in s, "sisa tombol Beranda di strip bab"


def test_remah_navigasi_sudah_dibuang():
    """Diganti tombol Beranda yang menempel. Dua-duanya berarti lima cara
    untuk satu hal, dan kata "Fitur" tiga kali dalam 120px."""
    s = _isi()
    assert "crumbs" not in s.lower(), "remah navigasi masih ada"


def test_ilustrasinya_memakai_lambang_yang_ada():
    s = _isi()
    m = re.search(r'class="plate"><img src="\{\{ statik\(\'([^\']+)\'\)', s)
    assert m, "ilustrasi hero tak memakai statik()"
    berkas = AKAR / "app" / "static" / m.group(1)
    assert berkas.exists(), f"lambang {m.group(1)} tak ada di app/static"


def test_tanpa_strip_em_dash():
    assert "—" not in _isi(), "em-dash di teks UI, pakai koma atau titik"


def test_daftar_bab_menempel_pada_paragraf_pengantarnya():
    """Kalimat "Enam area kerjanya:" harus langsung disusul keenam areanya.

    Dulu daftar itu berupa bilah tersendiri SESUDAH hero: rata kiri halaman,
    dan letaknya diseret turun oleh tinggi ilustrasi di kolom kiri. Pembaca
    melompat dari paragraf rata kanan ke daftar rata kiri yang jauh di bawah.
    Yang dijaga: daftarnya berada di dalam kolom teks hero, sesudah paragraf
    pengantarnya, dan tak ada paragraf atau judul lain menyela di antaranya.
    """
    s = _isi()
    i_copy = s.index('<div class="head-copy">')
    i_intro = s.index('<p class="intro">', i_copy)
    i_nav = s.index('<nav class="chap" id="chapnav"')
    i_bab1 = s.index("<!-- ============ 1")
    assert i_copy < i_intro < i_nav < i_bab1, \
        "daftar bab tidak lagi berada di kolom teks hero"
    antara = s[s.index("</p>", i_intro):i_nav]
    assert "chap-slot" in antara, "pembungkus daftar bab hilang"
    assert not re.search(r"<(p|h1|h2|section)\b", antara), \
        f"ada blok lain menyela pengantar dan daftarnya: {antara!r}"


def test_daftar_bab_tetap_penunjuk_jalan_saat_digulir():
    """Menempelkannya ke hero tak boleh menghapus gunanya.

    Begitu baris itu tergulir lewat navbar ia dilepas jadi bilah selebar
    halaman, jadi scroll-spy tetap kelihatan sampai bab terakhir. Tinggi
    tempatnya dikunci dulu supaya halaman tidak tersentak saat peralihan.
    """
    s = _isi()
    assert "chap-shell" not in s, "bilah bab terpisah di bawah hero hidup lagi"
    assert re.search(r"\.chap-slot\.melayang \.chap-bar\{position:fixed", s), \
        "keadaan melayang hilang; daftar bab ikut hilang begitu hero lewat"
    assert "getElementById('chapslot')" in s, "pemicu melayang tak ada"
    assert "classList.add('melayang')" in s and \
        "classList.remove('melayang')" in s, "peralihan melayang satu arah"
    assert "minHeight" in s, "tinggi tempatnya tak dikunci; halaman akan tersentak"
