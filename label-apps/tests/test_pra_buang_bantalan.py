"""
Bantalan polos yang sudah terpanggang di tepi foto sumber.

Terukur pada sumber apa adanya, 250-300 gambar per projek: 93,7% gambar
sirsak-general, 97,6% coca-cola dan 92,4% frisian-flag membawa pita PUTIH
aras abu 255, median 25,0% luas piksel. Itu bekas letterbox Roboflow, dan
warna itu tak pernah ada di ruang detektor.

Yang dijaga berkas ini empat janji:

  1. Pitanya benar-benar dipotong, dan labelnya ikut pindah ke ruang hasil
     potongan, bukan tertinggal di koordinat lama.
  2. Tidak ada piksel BERLABEL yang pernah ikut terbuang. Terukur ada anotasi
     yang menjorok beberapa piksel ke dalam pita (0,41% objek sirsak-general,
     1,36% coca-cola), dan memangkasnya berarti merusak data.
  3. Gambar yang memang tak berbantalan, dan foto yang memang polos
     seluruhnya, tidak disentuh sama sekali.
  4. Bawaan katalognya MATI, supaya resep lama yang tidak menyimpan entri
     untuk operasi ini dibangun ulang persis seperti dulu.
"""
import re
from pathlib import Path

import numpy as np
import pytest

from app.services import latar, olah

PUTIH = 255


def bergambar(h, w, benih=3):
    """Isi berderau, jadi tak ada baris atau kolomnya yang terbaca seragam."""
    rng = np.random.default_rng(benih)
    return rng.integers(60, 200, (h, w, 3), dtype=np.uint8)


def berbantalan(atas=80, bawah=80, sisi=640):
    """640x640 dengan isi 640x480 di tengah, sisanya putih polos.

    Inilah bentuk persis yang keluar dari Roboflow: foto 4:3 ditempel ke
    tengah kanvas persegi.
    """
    im = np.full((sisi, sisi, 3), PUTIH, np.uint8)
    im[atas:sisi - bawah] = bergambar(sisi - atas - bawah, sisi)
    return im


def kotak(x1, y1, x2, y2, sisi=640):
    """Satu kotak dalam piksel -> poligon ternormalkan, searah."""
    return [x1 / sisi, y1 / sisi, x2 / sisi, y1 / sisi,
            x2 / sisi, y2 / sisi, x1 / sisi, y2 / sisi]


def jalankan(img, label, **par):
    """Hanya buang_bantalan. Resize bawaannya MENYALA, dan membiarkannya
    menyala berarti setiap bentuk keluaran di bawah ini jadi 640x640 dan tak
    ada satu pun yang mengukur operasi yang sedang diuji."""
    return olah.terapkan_pra(img, label, {"pra": {
        "buang_bantalan": {"aktif": True, **par},
        "resize": {"aktif": False}}})


# ============================================================
# 1. PITANYA DIPOTONG, LABELNYA IKUT PINDAH
# ============================================================

def test_pita_putih_roboflow_dipotong():
    keluar, _ = jalankan(berbantalan(), [])
    assert keluar.shape[:2] == (480, 640), "pita 80 baris atas-bawah tak hilang"
    assert keluar.max() < PUTIH or keluar.std() > 3, "yang tersisa masih polos"


def test_label_pindah_ke_ruang_hasil_potongan():
    """Kalau labelnya tidak ikut dipindahkan, objeknya bergeser 80 piksel ke
    bawah terhadap gambarnya dan seluruh versi jadi salah diam-diam."""
    label = [(0, kotak(100, 200, 300, 400))]
    keluar, baru = jalankan(berbantalan(), label)
    nh, nw = keluar.shape[:2]
    assert len(baru) == 1
    (_, poli), = baru
    xs, ys = poli[0::2], poli[1::2]
    # Kembali ke piksel: posisinya terhadap ISI gambar harus tetap sama.
    assert min(xs) * nw == 100 and max(xs) * nw == 300
    assert min(ys) * nh == 200 - 80 and max(ys) * nh == 400 - 80


# ============================================================
# 2. PIKSEL BERLABEL TIDAK PERNAH IKUT TERBUANG
# ============================================================

def test_label_yang_menjorok_ke_pita_tidak_ikut_terpotong():
    """Anotasi yang digambar beberapa piksel ke dalam bantalan memang ada di
    dataset nyata. Batas potongnya dilebarkan, bukan labelnya dipangkas."""
    label = [(0, kotak(100, 70, 300, 400))]          # 70 < 80, menjorok 10 px
    keluar, baru = jalankan(berbantalan(), label)
    nh = keluar.shape[0]
    assert nh == 640 - 70 - 80, "batas atas tidak dilebarkan ke label"
    (_, poli), = baru
    ys = poli[1::2]
    assert min(ys) == 0.0, "tepi atas label terpangkas"
    assert max(ys) * nh == 400 - 70


def test_tak_ada_objek_yang_hilang_karena_dipotong():
    """Satu objek hilang jauh lebih mahal daripada sisa bantalan beberapa
    baris: kelas yang sampelnya sedikit bisa kehabisan sampel di valid."""
    label = [(0, kotak(10, 5, 60, 75)),              # nyaris seluruhnya di pita
             (1, kotak(300, 300, 400, 400))]
    _, baru = jalankan(berbantalan(), label)
    assert sorted(c for c, _ in baru) == [0, 1]


# ============================================================
# 3. YANG TAK BERBANTALAN TIDAK DISENTUH
# ============================================================

def test_gambar_tanpa_bantalan_keluar_byte_identik():
    img = bergambar(480, 640)
    label = [(0, kotak(100, 200, 300, 400))]
    keluar, baru = jalankan(img, label)
    assert np.array_equal(keluar, img)
    assert baru == label


def test_foto_yang_memang_polos_dikembalikan_utuh():
    """Tanpa penjaga ini, foto polos dipotong jadi seiris selebar 32 piksel."""
    img = np.full((200, 200, 3), 250, np.uint8)
    keluar, _ = jalankan(img, [])
    assert keluar.shape == img.shape


def test_pita_hitam_video_juga_terbaca():
    """Projek basket membawa pita HITAM, bukan putih: 4,8% bingkai, 0,2% luas.
    Ambangnya dua arah, jadi keduanya tertangani satu operasi."""
    im = np.zeros((1080, 1920, 3), np.uint8)
    im[4:1076] = bergambar(1072, 1920)
    keluar, _ = jalankan(im, [])
    assert keluar.shape[:2] == (1072, 1920)


# ============================================================
# 4. RESEP LAMA TERULANG PERSIS SEPERTI DULU
# ============================================================

def test_bawaan_katalognya_mati():
    """terapkan_pra membaca operasi TANPA entri sebagai 'ikut bawaan katalog'.
    Bawaan yang menyala akan mengubah hasil tiap versi lama yang dibangun
    ulang, padahal resepnya tak pernah meminta operasi ini."""
    assert olah.KATALOG_PRA["buang_bantalan"]["bawaan_aktif"] is False
    img = berbantalan()
    keluar, _ = olah.terapkan_pra(img, [], {"pra": {"resize": {"aktif": False}}})
    assert np.array_equal(keluar, img), "resep lama ikut terpotong"


def test_wizard_menyalakannya_untuk_versi_baru():
    """Bawaan katalog yang mati menjaga versi lama, tetapi kalau wizard juga
    tidak menyalakannya maka 93-98% gambar RVM tetap berbantalan dan
    perbaikannya cuma jadi sakelar yang tak ada yang tahu harus dicari."""
    js = Path("app/static/versi.js").read_text(encoding="utf-8")
    assert re.search(r"pra:\s*\{\s*buang_bantalan:\s*\{\s*aktif:\s*true", js), \
        "resep awal wizard tidak lagi menyalakan buang_bantalan"


# ============================================================
# URUTAN DAN HASIL AKHIR
# ============================================================

def test_urutannya_sesudah_static_crop_dan_sebelum_clahe():
    u = olah.URUT_PRA
    assert u.index("potong_tetap") < u.index("buang_bantalan")
    assert u.index("buang_bantalan") < u.index("auto_kontras")
    assert u.index("buang_bantalan") < u.index("resize")


def test_tepinya_jadi_warna_ruang_detektor_bukan_putih():
    """Inilah yang sebenarnya dibeli operasi ini. Dengan Resize mode fit
    skalanya tetap 1,0, jadi objeknya TIDAK bertambah besar; yang berubah
    adalah warna pita tepinya, dari putih aras abu 255 jadi warna ruang
    detektor. latar.py sudah mencatat akibat latar putih pada v13: objek yang
    sama di latar putih menaikkan akurasi 0/7 jadi 3/7."""
    img = berbantalan()
    resize = {"aktif": True, "lebar": 640, "tinggi": 640, "mode": "fit"}

    mati, _ = olah.terapkan_pra(img, [], {"pra": {"resize": resize}})
    assert mati[0].mean() > 250, "gambar ujinya harus berbantalan putih dulu"

    nyala, _ = olah.terapkan_pra(img, [], {"pra": {
        "buang_bantalan": {"aktif": True}, "resize": resize}})
    assert nyala.shape[:2] == (640, 640), "ukuran keluarannya berubah"
    target = np.asarray(olah.warna_latar(), np.float32)
    assert np.allclose(nyala[0].mean(0), target, atol=1.0), \
        "tepinya tidak memakai warna ruang detektor"
    assert nyala[0].mean() < 250, "tepinya masih putih"


def test_mode_fit_tidak_meregang_bentuk_objek():
    """Memotong tidak pernah meregang, dan mode fit menjaganya tetap begitu.

    Kotak 100x100 piksel di dalam isi gambar harus keluar tetap 100x100.
    Terukur pada versi yang sudah ada: 18 dari 23 memakai mode fit, termasuk
    SELURUH projek RVM, jadi inilah jalur yang sebenarnya dilewati data.
    """
    label = [(0, kotak(200, 200, 300, 300))]
    keluar, baru = olah.terapkan_pra(berbantalan(), label, {"pra": {
        "buang_bantalan": {"aktif": True},
        "resize": {"aktif": True, "lebar": 640, "tinggi": 640, "mode": "fit"}}})
    nh, nw = keluar.shape[:2]
    (_, poli), = baru
    xs, ys = poli[0::2], poli[1::2]
    lebar = (max(xs) - min(xs)) * nw
    tinggi = (max(ys) - min(ys)) * nh
    assert lebar == pytest.approx(100, abs=0.5)
    assert tinggi == pytest.approx(100, abs=0.5), "bentuknya teregang"


def test_mode_regang_memang_mengubah_bentuk_dan_itu_sebabnya_diperingatkan():
    """Penjaga untuk peringatannya di wizard.

    Mode regang menarik apa pun yang diberikan kepadanya jadi persegi. Sebelum
    bantalannya dibuang, 640x640 yang diregangkan ke 640x640 kebetulan tidak
    mengubah apa-apa; sesudahnya 640x480 yang diregangkan ke 640x640 membuat
    objeknya 33% lebih tinggi. Kalau suatu hari perilaku ini berubah,
    peringatan di wizard jadi omong kosong dan harus ikut dicabut.
    """
    label = [(0, kotak(200, 200, 300, 300))]
    regang = {"aktif": True, "lebar": 640, "tinggi": 640, "mode": "regang"}

    keluar, baru = olah.terapkan_pra(berbantalan(), label, {"pra": {
        "buang_bantalan": {"aktif": True}, "resize": regang}})
    nh, nw = keluar.shape[:2]
    (_, poli), = baru
    xs, ys = poli[0::2], poli[1::2]
    tinggi = (max(ys) - min(ys)) * nh
    assert tinggi == pytest.approx(100 * 640 / 480, abs=1.0), \
        "mode regang tidak lagi meregang: cabut peringatannya di versi.js"


def test_wizard_memperingatkan_gabungan_buang_bantalan_dan_regang():
    js = Path("app/static/versi.js").read_text(encoding="utf-8")
    assert "wz-pra-regang" in js, \
        "peringatan buang bantalan + mode regang hilang dari wizard"


def test_kotak_isi_dan_buang_bantalan_sepakat():
    """buang_bantalan dipakai pembuat pelat latar dan tidak boleh berubah
    perilakunya gara-gara pencarian batasnya dipisah ke kotak_isi."""
    im = berbantalan()
    k = latar.kotak_isi(im)
    assert k is not None
    x0, y0, x1, y1 = k
    dipotong_im, dipotong = latar.buang_bantalan(im)
    assert dipotong
    assert np.array_equal(dipotong_im, im[y0:y1 + 1, x0:x1 + 1])
    assert latar.kotak_isi(np.full((200, 200, 3), 250, np.uint8)) is None
