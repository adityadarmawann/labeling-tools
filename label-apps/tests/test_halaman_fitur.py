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

Yang dijaga di bawah adalah keputusannya, bukan pikselnya: urutan kolom,
keberadaan kontrolnya, dan satu hal teknis yang gampang terlewat, yaitu
tombol Beranda harus DI LUAR #chapnav.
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


def test_ada_tombol_beranda_yang_berlabel():
    s = _isi()
    m = re.search(r'<a class="chap-back"[^>]*>(.*?)</a>', s, re.S)
    assert m, "tombol kembali ke beranda tak ada"
    tag = m.group(0)
    assert 'href="/landing"' in tag
    # WCAG 2.5.3: teks yang terlihat harus termuat di nama yang terbaca
    # pembaca layar, kalau tidak perintah suara "klik Beranda" gagal.
    nama = re.search(r'aria-label="([^"]+)"', tag).group(1)
    terlihat = re.sub(r"<[^>]+>", "", m.group(1)).strip()
    assert terlihat == "Beranda", terlihat
    assert terlihat.lower() in nama.lower(), (
        f"teks terlihat {terlihat!r} tak termuat di aria-label {nama!r}")


def test_tombol_beranda_di_luar_chapnav():
    """Yang paling gampang terlewat, dan akibatnya tak kelihatan di tes biasa.

    Scroll-spy memanggil querySelectorAll('#chapnav a') lalu
    scrollIntoView({inline:'center'}) pada yang aktif. Tombol Beranda yang
    berada DI DALAM nav itu akan dihitung sebagai bab, lalu tergeser keluar
    dari layar begitu orang menggulir, yaitu persis saat ia paling dibutuhkan.
    """
    s = _isi()
    nav = re.search(r'<nav class="chap" id="chapnav".*?</nav>', s, re.S)
    assert nav, "#chapnav tak ketemu"
    assert "chap-back" not in nav.group(0), \
        "tombol Beranda ada di dalam #chapnav; ia akan tergulir keluar layar"
    assert len(re.findall(r"<a ", nav.group(0))) == 6, \
        "jumlah bab di strip berubah; scroll-spy dan tesnya ikut perlu ditinjau"
    assert s.index('class="chap-back"') < s.index('id="chapnav"'), \
        "tombol Beranda bukan yang pertama di barisnya"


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
