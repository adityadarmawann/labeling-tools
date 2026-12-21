"""
Huruf, latar, dan lambang: tiga hal yang terlihat di SETIAP halaman.

Ketiganya diambil dari higo.id, induk aplikasi ini (ANNOTATE hidup di
annotate.higo.id), supaya alat ini tidak terlihat seperti keluarga lain:
huruf Inter yang sama, dan latar putih murni yang sama.

Yang dijaga di sini bukan selera, melainkan tiga kegagalan yang sudah pernah
atau hampir terjadi:

1. Lambang DOBEL. Persegi teal lama digambar CSS lewat `header h1::before`.
   Saat lambang sungguhan dipasang sebagai <img> di _merek.html, aturan lama
   tidak ikut dibuang, jadi dua lambang tampil berdampingan di ke-18 halaman
   sekaligus.
2. Huruf yang menumpang domain lain. higo.id menyajikan Inter lewat Next.js
   dengan nama ber-hash build; menunjuk ke sana membuat huruf ANNOTATE hilang
   diam-diam setiap higo.id dirilis ulang.
3. Berkas font tertelan .gitignore, persis seperti yang pernah terjadi pada
   lambang PNG. Berkasnya ada di disk, tesnya hijau, lalu lenyap saat deploy.
"""
import re
import subprocess
from pathlib import Path

import pytest

AKAR = Path(__file__).resolve().parents[1]
CSS = AKAR / "app" / "static" / "app.css"
FONT = AKAR / "app" / "static" / "fonts"


@pytest.fixture(scope="module")
def css() -> str:
    return CSS.read_text(encoding="utf-8")


def _tanpa_komentar(s: str) -> str:
    return re.sub(r"/\*.*?\*/", "", s, flags=re.S)


# ------------------------------------------------------------- lambang dobel

def test_tak_ada_lagi_lambang_yang_digambar_css(css):
    """Kalau ini gagal, setiap halaman menampilkan DUA lambang."""
    bersih = _tanpa_komentar(css)
    assert "header h1::before" not in bersih, (
        "`header h1::before` hidup lagi. Lambangnya sekarang <img> di "
        "_merek.html, jadi aturan ini menambahkan persegi KEDUA di sebelahnya, "
        "di semua halaman sekaligus.")


def test_lambang_tetap_terpasang_lewat_satu_templat():
    """Pasangan tes di atas: yang dibuang hanya yang lama, bukan lambangnya."""
    merek = (AKAR / "app" / "templates" / "_merek.html").read_text(encoding="utf-8")
    assert "<img" in merek and "logo-192.png" in merek
    pakai = [p.name for p in (AKAR / "app" / "templates").glob("*.html")
             if "_merek.html" in p.read_text(encoding="utf-8")]
    assert len(pakai) >= 15, f"hanya {len(pakai)} halaman memakai _merek.html"


# -------------------------------------------------------------------- huruf

def test_inter_dideklarasikan_dan_dipakai_badan(css):
    assert '@font-face' in css and 'font-family:"Inter"' in css
    badan = re.search(r"\nbody\{[^}]*\}", css).group(0)
    assert '"Inter"' in badan, "body belum memakai Inter"
    # Tumpukan cadangan wajib ada: kalau woff2-nya gagal dimuat, halaman tidak
    # boleh jatuh ke serif bawaan peramban.
    assert "ui-sans-serif" in badan and "sans-serif" in badan


def test_berkas_font_ada_dan_benar_woff2():
    berkas = sorted(FONT.glob("*.woff2"))
    assert berkas, f"tak ada berkas font di {FONT}"
    for p in berkas:
        # wOF2 = tanda tangan berkas woff2. Menjaga dari berkas yang namanya
        # benar tapi isinya bukan font (mis. HTML halaman galat yang terunduh).
        assert p.read_bytes()[:4] == b"wOF2", f"{p.name} bukan woff2 sungguhan"


def test_setiap_url_font_di_css_menunjuk_berkas_yang_ada(css):
    """Tanpa ini, salah ketik nama berkas hanya terlihat sebagai huruf yang
    diam-diam kembali ke bawaan sistem; tak ada galat di mana pun."""
    url = re.findall(r'url\("([^"]+\.woff2)"\)', css)
    assert url, "tak ada url woff2 di app.css"
    for u in url:
        p = (CSS.parent / u).resolve()
        assert p.is_file(), f"{u} disebut app.css tapi berkasnya tak ada"


def test_font_tidak_ditarik_dari_domain_lain(css):
    """Termasuk dari higo.id sendiri.

    URL font higo.id memuat hash build (/_next/static/media/<hash>-s.woff2)
    yang berganti tiap rilis mereka, jadi menunjuk ke sana berarti huruf di
    sini mati pada rilis berikutnya tanpa ada yang mengubah apa pun.
    """
    # Komentar dibuang dulu: penjelasan KENAPA font tak ditarik dari luar
    # tentu menyebut nama-nama itu, dan tanpa ini tes menuduh komentarnya
    # sendiri.
    bersih = _tanpa_komentar(css)
    for jahat in ("fonts.googleapis.com", "fonts.gstatic.com",
                  "higo.id/_next", "_next/static/media"):
        assert jahat not in bersih, f"app.css menarik font dari luar: {jahat}"


def test_berkas_font_benar_benar_DILACAK_git():
    """.gitignore pernah menelan lambang PNG dengan cara yang persis sama:
    berkasnya ada di disk, tes hijau, lalu tak pernah ikut ter-commit.

    git check-ignore TIDAK cukup -- ia melewati berkas yang sudah ter-index.
    Yang menjawab sebenarnya cuma ls-files.
    """
    for p in sorted(FONT.glob("*.woff2")):
        r = subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(p.relative_to(AKAR))],
            cwd=AKAR, capture_output=True, text=True)
        assert r.returncode == 0, (
            f"{p.name} ada di disk tapi tidak dilacak git; ia tak akan ikut "
            f"deploy dan hurufnya diam-diam kembali ke bawaan sistem")


# -------------------------------------------------------------------- latar

def test_latar_terang_putih_murni(css):
    akar = re.search(r"\n:root\{(.*?)\n\}", css, re.S).group(1)
    akar = _tanpa_komentar(akar)
    g = re.search(r"--ground:\s*([^;]+);", akar).group(1).strip()
    assert g.lower() == "#ffffff", (
        f"--ground = {g}, bukan putih. Latar ber-rona biru di sebelah panel "
        f"yang putih murni terbaca kusam; higo.id tak memberi warna latar sama "
        f"sekali pada body.")


def test_tema_gelap_tidak_ikut_diputihkan(css):
    """Perubahan latar terang tak boleh merembet: putih di tema gelap berarti
    teks terang di atas latar terang, alias halaman tak terbaca."""
    blok = re.search(r'@media \(prefers-color-scheme:dark\)\{(.*?)\n\}', css, re.S)
    assert blok, "blok tema gelap hilang"
    g = re.search(r"--ground:\s*([^;]+);", blok.group(1)).group(1).strip()
    assert g.lower() != "#ffffff", "tema gelap ikut jadi putih"


def test_panel_tetap_terpisah_dari_latar_lewat_border(css):
    """Dasar kenapa latar boleh diputihkan.

    Dengan --ground dan --panel sama-sama putih, yang memisahkan panel dari
    halaman TINGGAL border. Tes ini memastikan alasan itu masih berlaku:
    aturan berlatar --panel yang tanpa border/bayangan harus tetap sedikit,
    dan kalau bertambah banyak, keputusan memutihkan latar harus ditinjau.
    """
    bersih = _tanpa_komentar(css)
    blok = re.findall(r"([^{}]+)\{([^{}]*)\}", bersih)
    pakai = [isi for _s, isi in blok if "var(--panel)" in isi]
    telanjang = [isi for isi in pakai
                 if not any(k in isi for k in ("border", "box-shadow", "outline"))]
    assert len(pakai) > 20, "struktur CSS berubah; tes ini perlu ditinjau"
    assert len(telanjang) <= 8, (
        f"{len(telanjang)} aturan berlatar --panel tak punya border maupun "
        f"bayangan. Dengan latar putih, panel seperti itu tak terlihat batasnya "
        f"sama sekali.")
