"""
Pemotong label ke bingkai.

Dipakai Static Crop dan Resize mode "isi", dua jalur yang memang memotong
piksel sehingga labelnya bisa benar-benar keluar bingkai.

Ditemukan saat membangun operasi Buang bantalan: poligon yang punya juluran
berluas nol -- sangat lazim pada mask hasil AI labeler -- dibuang SELURUHNYA
walau bagian poligonnya utuh dan masih membawa 100% luas aslinya. shapely
make_valid memecahnya jadi [Polygon, LineString], dan pemeriksaan jenisnya
dulu cuma mengenal MultiPolygon. Terukur pada 200 gambar berlabel per projek:
12 dari 224 objek sirsak-general (5,4%), 19 dari 356 coca-cola (5,3%), 1 dari
255 frisian-flag. Pecahnya datang dari bentuk poligonnya sendiri, bukan dari
potongannya, jadi angka itu berlaku untuk kedua jalur di atas.

Satu lubang lagi ketahuan di jalan yang sama: ambang jumlah titik ikut
menghitung titik penutup yang digandakan, sementara yang dibandingkan
dengannya sudah dibuang duplikatnya. Lihat bagian AMBANG JUMLAH TITIK.

Audit asal-usulnya: keenam leluhur skripnya (v12, v13, v14, v15, v16, paragon)
punya cabang GeometryCollection, dan commit ANNOTATE yang pertama membuat
fungsi ini sudah tidak punya. Jadi ia tidak pernah dibuang, melainkan tidak
pernah ikut tersalin.
"""
import numpy as np
import pytest

from app.services import olah


def ratakan(titik):
    return [v for xy in titik for v in xy]


# Delapan titik, bukan empat: ada ambang jumlah titik terpisah di
# _potong_ke_bingkai (MIN_POLY_POINTS, dibatasi jumlah titik aslinya), dan
# bentuk uji bertitik sedikit akan gugur di sana sehingga yang terukur bukan
# lagi perkara juluran.
KOTAK = [(0.2, 0.2), (0.5, 0.2), (0.8, 0.2), (0.8, 0.5),
         (0.8, 0.8), (0.5, 0.8), (0.2, 0.8), (0.2, 0.5)]
BERJULURAN = KOTAK[:6] + [(0.35, 0.95), (0.5, 0.8)] + KOTAK[6:]


def test_poligon_berjuluran_tidak_dibuang():
    """Juluran berluas nol tidak mengubah satu pun piksel objeknya, jadi ia
    tak boleh menentukan objeknya ikut atau tidak."""
    keluar = olah.saring_label([(0, ratakan(BERJULURAN))])
    assert len(keluar) == 1, "objek lenyap gara-gara juluran berluas nol"
    (_, poli), = keluar
    assert olah.luas_poligon(poli) == pytest.approx(
        olah.luas_poligon(ratakan(KOTAK)), abs=1e-9)


def test_poligon_berjuluran_memang_pecah_di_shapely():
    """Penjaga untuk penjaganya. Kalau suatu hari shapely tidak lagi
    memecahnya, uji di atas lulus tanpa menguji apa pun."""
    from shapely.geometry import Polygon
    from shapely.validation import make_valid
    g = make_valid(Polygon(BERJULURAN))
    assert g.geom_type == "GeometryCollection"
    assert sorted(x.geom_type for x in g.geoms) == ["LineString", "Polygon"]


def test_poligon_biasa_tetap_lolos_apa_adanya():
    keluar = olah.saring_label([(0, ratakan(KOTAK))])
    assert len(keluar) == 1
    (_, poli), = keluar
    assert olah.luas_poligon(poli) == pytest.approx(
        olah.luas_poligon(ratakan(KOTAK)), abs=1e-9)


def test_yang_benar_benar_di_luar_bingkai_tetap_dibuang():
    """Tambalan GeometryCollection tidak boleh berubah jadi 'apa pun
    diloloskan': kotak di luar kotak potong memang harus hilang."""
    jauh = [(1.4, 1.4), (1.9, 1.4), (1.9, 1.9), (1.4, 1.9)]
    assert olah.saring_label([(0, ratakan(jauh))]) == []


def test_sisa_yang_terlalu_tipis_tetap_dibuang():
    """Ambang MIN_AREA_RATIO masih berlaku: objek yang tinggal sepotong kecil
    di tepi lebih menyesatkan daripada tidak ada."""
    lebar = [(-5.0, 0.4), (1.0, 0.4), (1.0, 0.6), (-5.0, 0.6)]
    sisa = olah.saring_label([(0, ratakan(lebar))])
    assert sisa == [], "potongan di bawah ambang luas ikut lolos"


def test_multipolygon_masih_mengambil_bagian_terbesar():
    """Tambalannya tidak boleh menggeser perilaku MultiPolygon. Dua cakram
    yang bersinggungan di satu titik: make_valid memecahnya jadi lima bagian,
    dan yang diambil harus tetap yang terbesar."""
    from shapely.geometry import Polygon
    from shapely.validation import make_valid

    def cakram(cx, cy, r, n):
        return [(round(cx + r * np.cos(2 * np.pi * i / n), 6),
                 round(cy + r * np.sin(2 * np.pi * i / n), 6)) for i in range(n)]

    pts = (cakram(0.3, 0.3, 0.18, 12) + [(0.5, 0.5)]
           + cakram(0.72, 0.72, 0.18, 12) + [(0.5, 0.5), (0.5, 0.05)])
    g = make_valid(Polygon(pts))
    assert g.geom_type == "MultiPolygon", "bentuk ujinya tidak lagi terpecah"
    terbesar = max(q.area for q in g.geoms)

    keluar = olah.saring_label([(0, ratakan(pts))])
    assert len(keluar) == 1
    (_, poli), = keluar
    assert olah.luas_poligon(poli) == pytest.approx(terbesar, abs=1e-9)


# ============================================================
# AMBANG JUMLAH TITIK
# ============================================================

def test_cincin_yang_ditutup_sendiri_tidak_lagi_dibuang():
    """Ambangnya dibatasi jumlah titik ASLINYA supaya bentuk yang memang
    sederhana tidak dibuang gara-gara kesederhanaannya. Tetapi banyak anotasi
    menutup cincinnya dengan mengulang titik pertama di akhir, dan shapely
    membuang duplikat itu, jadi dulu ambangnya menghitung satu titik lebih
    banyak daripada yang dibandingkan dengannya. Akibatnya setiap bentuk
    bertutup dengan 8 titik mentah atau kurang gugur dengan sendirinya: persis
    bentuk yang aturan ini ditulis untuk dilindungi.

    Terukur, 7 dari 224 objek sirsak-general, dan satu gambar kehilangan 6 dari
    7 objeknya.
    """
    from shapely.geometry import Polygon
    from shapely.validation import make_valid

    segilima = [(0.5, 0.15), (0.85, 0.42), (0.72, 0.85), (0.28, 0.85),
                (0.15, 0.42)]
    tertutup = segilima + [segilima[0]]            # 6 titik mentah, 5 nyata
    g = make_valid(Polygon(tertutup))
    assert len(list(g.exterior.coords)) - 1 == len(segilima), \
        "shapely tidak lagi membuang titik penutup yang digandakan"

    assert olah.saring_label([(0, ratakan(segilima))]) != [], \
        "bentuk ujinya harus lolos dulu tanpa titik penutup"
    assert olah.saring_label([(0, ratakan(tertutup))]) != [], \
        "cincin bertutup masih dibuang gara-gara duplikat penutupnya"


def test_label_kotak_empat_titik_tetap_lolos():
    """Alasan aturan ini dibatasi jumlah titik aslinya sejak awal: baca_label
    mengubah tiap kotak jadi poligon 4 titik, dan ambang datar 8 akan
    melenyapkan SELURUH dataset deteksi tanpa satu pun pesan."""
    kotak4 = [(0.3, 0.3), (0.7, 0.3), (0.7, 0.7), (0.3, 0.7)]
    assert olah.saring_label([(0, ratakan(kotak4))]) != []
    assert olah.saring_label([(0, ratakan(kotak4 + [kotak4[0]]))]) != []


def test_menutup_cincin_tidak_pernah_mengubah_keputusannya():
    """Inti perbaikannya, dinyatakan sebagai satu kesetaraan.

    Bentuk yang sama boleh ditulis terbuka atau bertutup; keduanya bentuk yang
    sama, jadi vonisnya harus sama. Diuji pada beberapa ukuran sekaligus karena
    yang dulu rusak hanya yang titik mentahnya 8 atau kurang.
    """
    for n in (3, 4, 5, 6, 7, 8, 9, 12):
        sudut = [(0.5 + 0.3 * np.cos(2 * np.pi * i / n),
                  0.5 + 0.3 * np.sin(2 * np.pi * i / n)) for i in range(n)]
        terbuka = olah.saring_label([(0, ratakan(sudut))])
        bertutup = olah.saring_label([(0, ratakan(sudut + [sudut[0]]))])
        assert bool(terbuka) == bool(bertutup), \
            f"{n} titik: terbuka dan bertutup divonis berbeda"
        assert terbuka, f"{n} titik: bentuk cembung biasa malah dibuang"
