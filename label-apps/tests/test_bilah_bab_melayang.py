"""
Bilah bab yang melayang tak boleh ditembus isi halaman.

KENAPA ADA TES INI. Pemakai menggulir /cara dan melihat gelembung langkah
(01, 02, 03) tergambar MENEMBUS bilah bab yang melayang, menimpa pil
"Peta tujuh langkah" dan kawan-kawannya.

Sebabnya bukan angka z-index bilahnya yang kurang tinggi, melainkan tempat
tinggalnya. Bilah itu hidup di dalam hero, dan hero memasang z-index pada
pembungkusnya. Satu z-index di situ membuat SELURUH hero jadi satu konteks
penumpukan: z-index 55 milik bilah hanya berlaku DI DALAM hero, sedangkan
terhadap halaman ia tetap setinggi hero, yaitu 1. Isi halaman yang juga
ber-z-index 1 dan datang belakangan di DOM otomatis menang.

Yang dijaga di bawah: lapisan halaman publik tetap rata, dan rantai induk
bilah itu tidak boleh menumbuhkan konteks penumpukan baru, baik lewat
z-index maupun lewat transform, filter, opacity, dan kawan-kawannya, yang
sekalian akan mematahkan position:fixed.
"""
from __future__ import annotations

import re
from pathlib import Path

AKAR = Path(__file__).resolve().parents[1]
TEMPLAT = AKAR / "app" / "templates"
GAYA = (AKAR / "app" / "static" / "publik.css").read_text(encoding="utf-8")
HALAMAN = ("landing.html", "fitur.html", "cara.html", "tentang.html")

# Rantai induk bilah bab, dari hero sampai pembungkus terdekat.
RANTAI = (".page-head", ".page-head .wrap", ".head-grid", ".head-copy",
          ".chap-slot", ".chap-bar", ".chap-wrap")
# Properti yang melahirkan konteks penumpukan baru pada elemen berposisi.
PEMBUAT_KONTEKS = ("z-index", "transform", "filter", "backdrop-filter",
                   "perspective", "will-change", "opacity", "isolation",
                   "contain", "mix-blend-mode")


def _badan(css: str, selektor: str) -> str | None:
    m = re.search(r"(?:^|\})\s*" + re.escape(selektor) + r"\s*\{([^}]*)\}",
                  css, re.M)
    return m.group(1) if m else None


def _semua_z(css: str) -> list[tuple[str, int]]:
    out = []
    for sel, badan in re.findall(r"(?:^|\})\s*([^{}@/][^{}]*?)\{([^}]*)\}", css, re.M):
        for nilai in re.findall(r"z-index:\s*(-?\d+)", badan):
            out.append((sel.strip(), int(nilai)))
    return out


def test_rantai_induk_bilah_tak_bikin_konteks_penumpukan():
    """Satu properti saja di rantai ini mengurung bilahnya kembali."""
    for sel in RANTAI:
        badan = _badan(GAYA, sel)
        if badan is None:
            continue
        for prop in PEMBUAT_KONTEKS:
            assert not re.search(rf"(?:^|;)\s*{re.escape(prop)}\s*:", badan), \
                (f"{sel} memasang {prop}; itu mengurung bilah bab di dalam hero "
                 f"dan isi halaman akan menembusnya lagi")


def test_bilah_melayang_di_atas_seluruh_isi_halaman():
    """Angkanya harus menang terhadap SEMUA z-index halaman publik."""
    bar = _badan(GAYA, ".chap-slot.melayang .chap-bar")
    assert bar, "aturan bilah melayang hilang"
    z_bar = int(re.search(r"z-index:\s*(\d+)", bar).group(1))

    lain = []
    for sel, z in _semua_z(GAYA):
        if "melayang" in sel or "nav-shell" in sel:
            continue
        lain.append((sel, z))
    for nama in HALAMAN:
        gaya_hal = re.search(r"<style>(.*?)</style>",
                             (TEMPLAT / nama).read_text(encoding="utf-8"), re.S)
        if gaya_hal:
            lain += [(f"{nama} {s}", z) for s, z in _semua_z(gaya_hal.group(1))]

    tertinggi = max(lain, key=lambda t: t[1])
    assert tertinggi[1] < z_bar, \
        f"{tertinggi[0]} ber-z-index {tertinggi[1]}, menembus bilah bab ({z_bar})"


def test_navbar_tetap_paling_atas():
    """Bilah bab menempel DI BAWAH navbar, jadi navbar harus tetap menang."""
    z_nav = int(re.search(r"z-index:\s*(\d+)", _badan(GAYA, ".nav-shell")).group(1))
    z_bar = int(re.search(r"z-index:\s*(\d+)",
                          _badan(GAYA, ".chap-slot.melayang .chap-bar")).group(1))
    assert z_bar < z_nav, f"bilah bab ({z_bar}) menimpa navbar ({z_nav})"


def test_bilah_melayang_punya_latar_tak_tembus_pandang():
    """Kalaupun lapisannya benar, bilah tanpa latar tetap terbaca bertumpuk
    dengan isi yang lewat di belakangnya."""
    bar = _badan(GAYA, ".chap-slot.melayang .chap-bar")
    assert "background:" in bar, "bilah melayang tanpa latar"
    m = re.search(r"var\(--ground\)\s*(\d+)%", bar)
    assert m and int(m.group(1)) >= 85, \
        f"latar bilah terlalu tembus pandang: {bar.strip()[:80]}"
