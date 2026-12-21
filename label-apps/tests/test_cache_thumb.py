"""
Thumbnail boleh disimpan lama di peramban, tanpa pernah menampilkan yang basi.

MASALAHNYA. URL thumbnail dulu `/thumb?path=...&s=320` dan tidak pernah
berubah, walau gambar atau anotasinya disunting. Satu-satunya cara aman untuk
URL yang abadi seperti itu adalah `Cache-Control: private, no-cache`, yang
menyuruh peramban BERTANYA ULANG tiap kali sebelum memakai salinannya.

Benar, tetapi mahal: satu halaman grid memuat ratusan thumbnail, jadi tiap
kali halaman dibuka ada ratusan perjalanan bolak-balik walau tak ada satu pun
gambar yang berubah. ANNOTATE sudah dipakai banyak orang, dan di sanalah ia
terasa berat.

Sekarang URL-nya membawa kunci isi (`&v=`). Kuncinya berubah tepat ketika
thumbnail-nya berubah, jadi URL lama tak akan pernah diminta lagi dan yang
sekarang boleh disimpan setahun. Yang basi tidak mungkin tampil, sebab yang
basi punya URL yang berbeda.
"""
from __future__ import annotations

import pathlib

AKAR = pathlib.Path(__file__).resolve().parents[1]


def _tpl(nama: str) -> str:
    return (AKAR / "app" / "templates" / nama).read_text(encoding="utf-8")


# ------------------------------------------------------------------
# URL di templat membawa kuncinya
# ------------------------------------------------------------------

def test_semua_grid_membawa_kunci_isi():
    """Templat yang lupa `&v=` akan diam-diam kembali ke perilaku lambat,
    dan tak ada yang akan menyadarinya sebab halamannya tetap benar."""
    for nama in ("index.html", "job.html", "bagi.html", "view.html"):
        isi = _tpl(nama)
        for baris in isi.splitlines():
            if "/thumb?path=" in baris:
                assert "thumbv" in baris, (
                    f"{nama}: URL /thumb tanpa &v= -> peramban akan bertanya "
                    f"ulang untuk tiap gambar.\n  {baris.strip()[:120]}")


# ------------------------------------------------------------------
# Rute: dua perilaku, ditentukan ada-tidaknya kunci
# ------------------------------------------------------------------

def test_tanpa_kunci_tetap_berhati_hati():
    """Halaman lama yang sudah terlanjur ada di peramban, dan jalur mana pun
    yang belum memakai `v`, TIDAK boleh ikut di-cache lama."""
    src = (AKAR / "app" / "routers" / "review.py").read_text(encoding="utf-8")
    assert '"private, no-cache"' in src, \
        "perilaku aman untuk URL tanpa kunci harus tetap ada"


def test_dengan_kunci_disimpan_lama_dan_immutable():
    src = (AKAR / "app" / "routers" / "review.py").read_text(encoding="utf-8")
    assert "max-age=31536000" in src and "immutable" in src, \
        "URL beralamat-isi harus boleh disimpan lama"
    # Bersyarat, bukan selalu: URL tanpa kunci harus tetap jatuh ke no-cache.
    i = src.find("max-age=31536000")
    assert "if v" in src[i:i + 120], \
        "cache panjang harus BERSYARAT pada adanya v, bukan dipasang selalu"


def test_rute_menerima_parameter_v():
    src = (AKAR / "app" / "routers" / "review.py").read_text(encoding="utf-8")
    i = src.find("async def thumb(")
    assert i > 0
    assert "v: str" in src[i:i + 300], \
        "rute harus menerima v, kalau tidak FastAPI menolak URL-nya"


# ------------------------------------------------------------------
# Kuncinya benar-benar berubah saat isinya berubah
# ------------------------------------------------------------------

def test_kunci_berubah_saat_anotasi_berubah(tmp_path):
    """Inilah yang membuat cache setahun aman. Kalau kunci ini TIDAK berubah
    saat anotasi disunting, orang akan terus melihat mask lamanya."""
    from app.services import render

    img = tmp_path / "a.jpg"
    img.write_bytes(b"x" * 10)
    ann = tmp_path / "a.json"
    ann.write_text('{"shapes": []}')
    it = {"img": img, "ann": ann, "W": 10, "H": 10, "shapes": []}

    k1 = render.kunci_cache_thumb(it)
    assert k1, "kunci tidak boleh kosong"

    # Anotasi disunting: ukurannya berubah, jadi kuncinya wajib ikut berubah.
    ann.write_text('{"shapes": [{"label": "a", "points": [[1, 1]]}]}')
    k2 = render.kunci_cache_thumb(it)
    assert k2 != k1, ("anotasi berubah tetapi kuncinya sama; peramban akan "
                      "menahan thumbnail lama sampai setahun")


def test_kunci_tetap_sama_kalau_tak_ada_yang_berubah(tmp_path):
    """Kebalikannya juga harus dijaga: kunci yang berubah tanpa sebab
    membuang seluruh manfaatnya."""
    from app.services import render

    img = tmp_path / "b.jpg"
    img.write_bytes(b"y" * 10)
    ann = tmp_path / "b.json"
    ann.write_text("{}")
    it = {"img": img, "ann": ann, "W": 10, "H": 10, "shapes": []}

    assert render.kunci_cache_thumb(it) == render.kunci_cache_thumb(it)


def test_kunci_aman_dipakai_di_url(tmp_path):
    """Kunci yang mengandung spasi, '&', atau '/' akan merusak URL-nya."""
    from app.services import render

    img = tmp_path / "c.jpg"
    img.write_bytes(b"z")
    ann = tmp_path / "c.json"
    ann.write_text("{}")
    k = render.kunci_cache_thumb({"img": img, "ann": ann, "W": 1, "H": 1,
                                  "shapes": []})
    assert k and not set(k) & set(' &?/#="\\'), f"kunci tak aman di URL: {k!r}"
