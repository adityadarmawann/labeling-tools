"""
Beranda: padat, bukan kaya.

KENAPA ADA TES INI. Pemakai melihat beranda dan bilang "terlalu ramai penuh,
kurang clear, terlalu besar besar semua bikin padat banget". Yang membuatnya
begitu bisa dihitung, dan ketiganya diputuskan ulang:

1. Hero memikul tujuh benda sekaligus: label, judul tiga baris berukuran
   3,75rem, paragraf, dua tombol, baris keterangan jenis media, pratinjau
   aplikasi berisi sembilan kartu, dan TIGA kartu melayang di atasnya. Yang
   di kanan atas bahkan menempel ke navbar.
2. Baris keterangan jenis media mengulang isi baris angka tepat di bawahnya,
   yang sudah menyebut "2 jenis media".
3. Empat angka di baris ringkasan sebesar judul bagian, jadi baris yang
   perannya cuma keterangan ikut berteriak sekeras hero.

Yang dijaga di bawah adalah keputusannya, bukan pikselnya.
"""
from __future__ import annotations

import re
from pathlib import Path

AKAR = Path(__file__).resolve().parents[1]
BERANDA = AKAR / "app" / "templates" / "landing.html"
GAYA_BERSAMA = AKAR / "app" / "static" / "publik.css"


def _isi() -> str:
    return BERANDA.read_text(encoding="utf-8")


def test_satu_kartu_melayang_saja():
    """Tiga kartu melayang berebut perhatian dengan isi jendela di bawahnya,
    dan yang di kanan atas menabrak navbar. Sisakan satu, yaitu klaim yang
    tidak dipunyai alat lain."""
    s = _isi()
    jumlah = s.count('<div class="callout ')
    assert jumlah == 1, f"ada {jumlah} kartu melayang di hero, sisakan satu"
    assert "co-2" not in s and "co-3" not in s, "posisi kartu lama masih tersisa"


def test_kartu_melayang_tak_menabrak_navbar():
    """Kartu yang dipatok di tepi ATAS panggung selalu berakhir di bawah
    navbar yang lengket. Tempatnya di tepi bawah."""
    s = _isi()
    m = re.search(r"\.co-1\{([^}]*)\}", s)
    assert m, "aturan kartu melayang hilang"
    assert "top:" not in m.group(1), f"kartu melayang dipatok dari atas: {m.group(1)}"
    assert "bottom:" in m.group(1), f"kartu melayang tak dipatok dari bawah: {m.group(1)}"


def test_pratinjau_jendela_tak_sembilan_kartu():
    """Sembilan kartu berlabel di pratinjau membuat mata tak tahu harus ke
    mana. Enam sudah cukup untuk menunjukkan ini grid gambar terlabeli."""
    # Dihitung dari sumbernya, dan angkanya kini lewat saringan |angka
    # supaya pemisah desimalnya mengikuti bahasa halaman. Yang dicari karena
    # itu bentuk pemanggilannya, bukan angka jadi.
    skor = re.findall(r'class="mono t-mut">\{\{ "0,\d\d"\|angka \}\}<', _isi())
    assert len(skor) <= 6, f"pratinjau hero memuat {len(skor)} kartu, terlalu ramai"
    assert len(skor) >= 4, "pratinjau jadi terlalu kosong untuk menunjukkan grid"


def test_jenis_media_tak_ditulis_dua_kali():
    """Baris keterangan di hero mengulang baris angka tepat di bawahnya."""
    s = _isi()
    assert "hero-legend" not in s, "baris keterangan hero masih ada"
    assert "Gambar: deteksi, segmentasi, pose" not in s, \
        "keterangan jenis media masih diulang di hero"
    assert "jenis media" in s, "ringkasan jenis media hilang, bukan dirampingkan"


def test_angka_ringkasan_tak_seukuran_judul():
    """Perannya keterangan, bukan judul kedua."""
    m = re.search(r"\.stat \.n\{[^}]*font-size:([\d.]+)rem", _isi())
    assert m, "aturan angka ringkasan hilang"
    assert float(m.group(1)) <= 1.5, \
        f"angka ringkasan {m.group(1)}rem, masih bersaing dengan judul"


def test_skala_judul_bersama_diturunkan():
    """Seluruh halaman publik ikut diturunkan satu tingkat, bukan beranda saja,
    supaya keempatnya tetap satu keluarga."""
    css = GAYA_BERSAMA.read_text(encoding="utf-8")
    for lama in ("clamp(2.125rem,3vw,2.875rem)", "clamp(2.5rem,5vw,3.5rem)"):
        assert lama not in css, f"skala judul lama masih dipakai: {lama}"
