"""
Halaman /fitur: ilustrasi di kiri, teks di kanan, dan daftar bab yang
menempel pada paragraf yang memperkenalkannya.

KENAPA ADA TES INI. Halaman ini tak pernah dijaga tes apa pun, dan
kesalahannya baru ketahuan dari tangkapan layar pemakai:

1. Hero-nya satu kolom, sementara beranda dua kolom dengan ilustrasi di
   kanan. Keduanya halaman publik yang sama keluarganya, dan pasangan yang
   tidak dicerminkan terbaca sebagai kelalaian, bukan pilihan.
2. Paragraf hero berakhir dengan kalimat "Enam area kerjanya:", tetapi
   keenam area itu dulu berada di bilah terpisah jauh di bawah hero dan rata
   kiri halaman, sementara paragrafnya rata kiri KOLOM KANAN. Kalimat
   pengantar dan daftarnya jadi terbaca sebagai dua hal yang tak berhubungan.

Diperiksa pada HALAMAN JADI, bukan pada berkas templatnya, karena kerangka
dan heronya kini berbagi berkas dengan halaman publik lain: yang penting
hasilnya benar, bukan di berkas mana markupnya ditulis.
"""
from __future__ import annotations

import re
from pathlib import Path

AKAR = Path(__file__).resolve().parents[1]
BERKAS = AKAR / "app" / "templates" / "fitur.html"


def _isi() -> str:
    """Templat halamannya sendiri, untuk hal yang memang keputusan templat."""
    return BERKAS.read_text(encoding="utf-8")


def test_halaman_fitur_terbuka_tanpa_login(klien):
    """Halaman pemasaran, jadi ia harus bisa dibuka orang yang belum punya akun."""
    r = klien.get("/fitur")
    assert r.status_code == 200, r.status_code
    assert "Fitur lengkap" in r.text


def test_ilustrasi_di_kiri_teks_di_kanan(klien):
    """Cermin dari beranda yang teks di kiri dan ilustrasi di kanan.

    Diperiksa lewat URUTAN DOM, bukan CSS: itulah yang menentukan urutan baca
    dan urutan fokus, dan itu pula yang tetap benar kalau kelas CSS-nya suatu
    saat diganti nama.
    """
    s = klien.get("/fitur").text
    for kelas in ("head-grid", "head-art", "head-copy"):
        assert f'class="{kelas}"' in s or f'class="wrap {kelas}"' in s, \
            f"kerangka hero dua kolom hilang: {kelas}"
    assert s.index('class="head-art"') < s.index('class="head-copy"'), \
        "teks mendahului ilustrasi; di halaman ini ilustrasinya yang di kiri"


def test_tiga_teks_hero_utuh(klien):
    """Yang diubah tata letaknya, bukan kalimatnya."""
    s = re.sub(r"\s+", " ", klien.get("/fitur").text)
    assert ">Fitur lengkap<" in s
    assert '<span class="hl">One way</span> from label to model.' in s
    assert ("ANNOTATE menyatukan anotasi, kerja tim, dataset, versi, "
            "training, dan ekspor dalam satu projek, untuk gambar maupun "
            "video. Enam area kerjanya:") in s


def test_memakai_kerangka_publik_bersama():
    """Halaman ini tidak boleh menumbuhkan navbar atau kerangkanya sendiri.

    Dua salinan kerangka saja sudah melenceng (padding section 96 lawan 88,
    dua perlakuan tema gelap yang berbeda untuk pita ajakan). Dengan empat
    halaman publik, satu-satunya cara menjaganya adalah satu kerangka.
    """
    s = _isi()
    assert '{% extends "_publik.html" %}' in s, "tidak memakai kerangka bersama"
    assert 'class="nav-links"' not in s, "navbar disalin lagi ke halaman ini"
    assert "<style>" in s, "blok gaya khas halaman ini hilang"
    assert ":root{" not in s, "token tema disalin lagi; tempatnya di publik.css"


def test_strip_bab_hanya_berisi_bab(klien):
    s = klien.get("/fitur").text
    nav = re.search(r'<nav class="chap" id="chapnav".*?</nav>', s, re.S)
    assert nav, "#chapnav tak ketemu"
    assert "/landing" not in nav.group(0), \
        "ada tautan pindah halaman di dalam daftar isi halaman ini"
    assert len(re.findall(r"<a ", nav.group(0))) == 6, \
        "jumlah bab berubah; scroll-spy dan tesnya ikut perlu ditinjau"
    # Tiap bab harus menunjuk bagian yang benar-benar ada di halaman ini.
    for sasaran in re.findall(r'href="#([^"]+)"', nav.group(0)):
        assert f'id="{sasaran}"' in s, f"bab '{sasaran}' menunjuk bagian yang tak ada"


def test_daftar_bab_menempel_pada_paragraf_pengantarnya(klien):
    """Kalimat "Enam area kerjanya:" harus langsung disusul keenam areanya.

    Dulu daftar itu berupa bilah tersendiri SESUDAH hero: rata kiri halaman,
    dan letaknya diseret turun oleh tinggi ilustrasi di kolom kiri. Pembaca
    melompat dari paragraf rata kanan ke daftar rata kiri yang jauh di bawah.
    """
    s = klien.get("/fitur").text
    i_copy = s.index('<div class="head-copy">')
    i_intro = s.index('<p class="intro">', i_copy)
    i_nav = s.index('<nav class="chap" id="chapnav"')
    i_bab1 = s.index('<section class="section" id="anotasi"')
    assert i_copy < i_intro < i_nav < i_bab1, \
        "daftar bab tidak lagi berada di kolom teks hero"
    antara = s[s.index("</p>", i_intro):i_nav]
    assert "chap-slot" in antara, "pembungkus daftar bab hilang"
    assert not re.search(r"<(p|h1|h2|section)\b", antara), \
        f"ada blok lain menyela pengantar dan daftarnya: {antara!r}"


def test_pelengkap_sudah_pindah_ke_tentang(klien):
    """Yang diceritakan "Pelengkap" bukan cara kerja, melainkan sifat
    aplikasinya: privasi, akun, tema, bahasa. Tempatnya di halaman Tentang,
    dan ia tidak boleh tertinggal di dua tempat sekaligus."""
    assert "Detail yang melengkapi alur kerja." not in klien.get("/fitur").text, \
        "Pelengkap masih ada di halaman Fitur"
    assert "Detail yang melengkapi alur kerja." in klien.get("/tentang").text, \
        "Pelengkap hilang, bukan pindah"


def test_ilustrasinya_memakai_lambang_yang_ada(klien):
    s = klien.get("/fitur").text
    m = re.search(r'class="plate"><img src="/static/([^?"]+)', s)
    assert m, "ilustrasi hero tak memakai lambang dari /static"
    assert (AKAR / "app" / "static" / m.group(1)).exists(), \
        f"lambang {m.group(1)} tak ada di app/static"


def test_tanpa_strip_em_dash():
    assert "—" not in _isi(), "em-dash di teks UI, pakai koma atau titik"
