"""
Strip bab menempel ke navbar, bukan mengambang di bawahnya.

KENAPA ADA TES INI. Dua laporan pemakai berturut-turut tentang benda yang
sama:

1. Digulir di /cara, gelembung langkah 01 sampai 07 tergambar MENEMBUS strip
   bab. Sebabnya bukan angka z-index strip itu yang kurang tinggi, melainkan
   tempat tinggalnya: ia hidup di dalam hero, dan hero memasang z-index pada
   pembungkusnya, sehingga nomor strip itu cuma berlaku di dalam hero.
2. Sesudah lapisannya benar: "jadi mengambang gitu ya? kenapa ga ditempel ke
   navbar aja wadahnya". Strip itu jadi bilah tersendiri di bawah navbar, dan
   di antara keduanya ada celah tempat isi halaman lewat. Dua benda terapung
   yang tak jelas hubungannya.

Keputusannya: begitu tergulir lewat navbar, strip yang SAMA pindah masuk ke
pil navbar sebagai baris kedua. Satu wadah, bukan dua. Lapisannya ikut
navbar, jadi perkara nomor penumpukan selesai dengan sendirinya.
"""
from __future__ import annotations

import re
from pathlib import Path

AKAR = Path(__file__).resolve().parents[1]
TEMPLAT = AKAR / "app" / "templates"
GAYA = (AKAR / "app" / "static" / "publik.css").read_text(encoding="utf-8")
NAVBAR = (TEMPLAT / "_nav_publik.html").read_text(encoding="utf-8")
KERANGKA = (TEMPLAT / "_publik.html").read_text(encoding="utf-8")
HERO = (TEMPLAT / "_hero_publik.html").read_text(encoding="utf-8")

# Rantai induk strip bab selagi masih di hero. Properti berikut melahirkan
# konteks penumpukan baru, dan sebagiannya sekalian mematahkan position:fixed.
RANTAI = (".page-head", ".page-head .wrap", ".head-grid", ".head-copy", ".chap-slot")
PEMBUAT_KONTEKS = ("z-index", "transform", "filter", "backdrop-filter",
                   "perspective", "will-change", "opacity", "isolation",
                   "contain", "mix-blend-mode")


def _badan(css: str, selektor: str) -> str | None:
    m = re.search(r"(?:^|\})\s*" + re.escape(selektor) + r"\s*\{([^}]*)\}", css, re.M)
    return m.group(1) if m else None


def test_navbar_menyediakan_rumah_bagi_strip_bab():
    """Rumahnya harus DI DALAM pil navbar, bukan sesudahnya."""
    i_nav = NAVBAR.index("<nav class=\"nav\"")
    i_tutup = NAVBAR.index("</nav>", i_nav)
    i_rumah = NAVBAR.index('id="navbab"')
    assert i_nav < i_rumah < i_tutup, \
        "rumah strip bab berada di luar pil navbar, nanti mengambang lagi"


def test_strip_yang_sama_dipindahkan_bukan_digandakan(klien):
    """Dua salinan berarti dua scroll-spy dan dua kali tab bagi papan ketik."""
    assert "rumahBab.appendChild(bab)" in KERANGKA, "strip bab tak dipindahkan"
    assert "slot.appendChild(bab)" in KERANGKA, "strip bab tak pernah dikembalikan"
    assert "innerHTML" not in KERANGKA, "strip bab disalin, bukan dipindahkan"
    for jalur in ("/fitur", "/cara", "/tentang"):
        s = klien.get(jalur).text
        assert s.count('id="chapnav"') == 1, f"{jalur} memuat strip bab lebih dari satu"


def test_tak_ada_lagi_bilah_terpisah_yang_mengambang():
    """Bilah tersendiri di bawah navbar selalu menyisakan celah di antaranya."""
    assert "chap-bar" not in GAYA and "chap-bar" not in HERO, \
        "pembungkus bilah mengambang masih ada"
    assert "melayang" not in HERO, "keadaan mengambang masih dipasang di hero"
    for sel in (".chap", ".chap-slot", ".nav-bab"):
        badan = _badan(GAYA, sel)
        if badan:
            assert "position:fixed" not in badan, \
                f"{sel} masih dipatok ke layar, bukan menempel ke navbar"


def test_tinggi_navbar_dikunci_supaya_halaman_tak_tersentak():
    """Pil yang tumbuh jadi dua baris akan mendorong seluruh halaman turun,
    dan pembaca tersentak persis saat barisnya menempel. Tempat navbar di
    aliran halaman dikunci pada keadaan tanpa baris bab."""
    nav = _badan(GAYA, ".nav-shell")
    assert nav and "height:var(--tinggi-nav-rata" in nav, \
        "tinggi tempat navbar tidak dikunci"
    assert "--tinggi-nav-rata" in KERANGKA, "tinggi rata tak pernah diukur"
    assert re.search(r"slot\.style\.minHeight\s*=\s*Math\.round", KERANGKA), \
        "tinggi tempat strip di hero tak dikunci sebelum isinya pindah"


def test_strip_bab_ikut_lapisan_navbar():
    """Karena berada DI DALAM navbar, ia tak bisa lagi ditembus isi halaman.

    Satu-satunya cara merusaknya kembali adalah menumbuhkan konteks penumpukan
    di rantai induknya selagi masih di hero, jadi itulah yang dijaga.
    """
    for sel in RANTAI:
        badan = _badan(GAYA, sel)
        if badan is None:
            continue
        for prop in PEMBUAT_KONTEKS:
            assert not re.search(rf"(?:^|;)\s*{re.escape(prop)}\s*:", badan), \
                f"{sel} memasang {prop}; isi halaman bisa menembus strip bab lagi"


def test_halaman_tanpa_strip_bab_tak_berubah(klien):
    """Beranda tak punya strip bab, jadi navbarnya harus tetap satu baris."""
    s = klien.get("/landing").text
    assert 'id="navbab"' in s, "rumah strip bab hilang dari navbar bersama"
    assert 'id="chapnav"' not in s, "beranda ikut menumbuhkan strip bab"
    kosong = re.search(r'<div class="nav-bab" id="navbab"></div>', s)
    assert kosong, "rumah strip bab di beranda tidak kosong"
    assert ".nav-bab{display:none" in GAYA.replace(" ", ""), \
        "rumah kosong tetap memakan ruang di navbar"


def test_di_ponsel_strip_bab_tak_ikut_menempel():
    """Navbar ponsel sudah dua baris sendiri. Ditambah baris bab, ia memakan
    sepertiga layar terus-menerus dan yang tersisa untuk dibaca tinggal
    sedikit. Di lebar itu strip bab cukup ikut tergulir bersama hero."""
    assert re.search(r"window\.innerWidth\s*<=\s*760\s*\)\s*\{\s*lepas\(\)", KERANGKA), \
        "strip bab tetap menempel ke navbar di lebar ponsel"
