"""
Ambang kembaran dikalibrasi per PASANGAN, tapi dipakai atas seluruh train.

MASALAHNYA

`kalibrasi_ambang` mengukur seberapa jauh dua foto berbeda biasanya terpisah,
lalu memilih ambang dari situ. Tahap pemindahan kemudian memakai ambang itu
sebagai uji tetangga terdekat: tiap gambar valid dibandingkan dengan SELURUH
gambar train. Dua hal yang jauh berbeda, dan perbedaannya tidak pernah
dihitung.

Terukur pada projek coca-cola. Pada ambang 41 bit dari 256:

    kembaran sungguhan tertangkap  :  0,5%
    foto berbeda salah tertangkap  :  2,2%

2,2% terlihat kecil. Tetapi tiap gambar valid diuji terhadap sekitar 28.000
gambar train, jadi peluangnya menemukan SESUATU di bawah ambang menjadi
1 - (1 - 0,022) ** 28.000, yaitu kepastian. Hasilnya 4.912 dari 5.127 gambar
valid dipindahkan ke train, valid tinggal 1,0% dari 10% yang diminta, dan
tidak satu pun di antaranya benar-benar kembaran. Diperiksa langsung: dari
230.392 pasangan yang ditandai kembaran, NOL berasal dari foto asal yang sama.

Alasan lama untuk tetap memindahkan ditulis di `kalibrasi_ambang`: "foto
berbeda yang salah tertangkap cuma pindah ke train, tidak ada yang hilang."
Benar untuk SATU gambar. Kalau yang salah tertangkap hampir semuanya, yang
hilang valid-nya sendiri.
"""
import cv2
import numpy as np
import pytest

from app.services import split


# ------------------------------------------------------------------
# matematikanya
# ------------------------------------------------------------------

def test_laju_kecil_kali_banyak_perbandingan_jadi_kepastian():
    """Angka inilah yang dulu tidak pernah dihitung."""
    assert split.porsi_salah_pindah(0.022, 28_000) > 0.99


def test_laju_yang_sama_tak_berbahaya_pada_dataset_kecil():
    """Bukan lajunya yang menentukan, melainkan laju KALI jumlah acuan."""
    assert split.porsi_salah_pindah(0.022, 10) < 0.25


def test_laju_nol_tidak_pernah_memblokir():
    assert split.porsi_salah_pindah(0.0, 1_000_000) == 0.0


def test_tanpa_pengukuran_tidak_menyimpulkan_apa_pun():
    """None berarti belum terukur, dan itu bukan alasan memblokir."""
    assert split.porsi_salah_pindah(None, 1000) is None
    assert split.porsi_salah_pindah(0.5, 0) is None


def test_laju_penuh_tidak_meledak():
    assert split.porsi_salah_pindah(1.0, 1000) == 1.0


def test_tidak_mendasar_nol_pada_n_besar():
    """Dihitung di ruang log; (1-p)**n langsung jadi 0.0 dan kehilangan beda."""
    a = split.porsi_salah_pindah(1e-9, 1000)
    assert 0.0 < a < 1e-5


# ------------------------------------------------------------------
# kalibrasi melaporkan lajunya
# ------------------------------------------------------------------

def _tulis(tmp_path, nama, pola):
    p = tmp_path / nama
    cv2.imwrite(str(p), pola)
    return {"img": p, "shapes": [{"label": "botol"}]}


def _dataset_seragam(tmp_path, n_sesi=30, per_sesi=5):
    """Foto yang latarnya SAMA dan objeknya kecil: persis ruang RVM.

    Inilah bentuk dataset yang membuat dHash gagal membedakan, dan ia harus
    dibuat dari pola yang benar-benar mirip, bukan diakali.
    """
    rng = np.random.default_rng(11)
    latar = np.full((48, 64, 3), 120, dtype=np.uint8)
    items = []
    for s in range(n_sesi):
        pola = latar.copy()
        # Satu bercak kecil yang berpindah sedikit: objeknya berbeda, tapi
        # struktur kasar gambarnya nyaris identik.
        y, x = 20 + s % 5, 25 + (s * 3) % 10
        pola[y:y + 3, x:x + 3] = rng.integers(0, 255, (3, 3, 3), dtype=np.uint8)
        for k in range(per_sesi):
            items.append(_tulis(
                tmp_path,
                f"IMG_202606{1 + s // 24:02d}_{s % 24:02d}{k:02d}00.jpg", pola))
    return items


def test_kalibrasi_melaporkan_laju_salah(tmp_path):
    items = _dataset_seragam(tmp_path)
    H = {i: split.dhash(it["img"]) for i, it in enumerate(items)}
    H = {i: h for i, h in H.items() if h is not None}
    sesi = [split.kunci_sesi(it["img"].name) for it in items]
    _, kalib = split.kalibrasi_ambang(items, H, sesi)
    assert "laju_salah" in kalib
    assert kalib["laju_salah"] is None or 0.0 <= kalib["laju_salah"] <= 1.0


# ------------------------------------------------------------------
# akibatnya di perencana
# ------------------------------------------------------------------

def test_pemindahan_dilewati_kalau_ambangnya_tak_bisa_membedakan(tmp_path):
    """Valid tidak boleh terkuras oleh alat yang tidak bisa membedakan."""
    items = _dataset_seragam(tmp_path)
    r = split.rencanakan(items, (0.8, 0.1, 0.1))
    if r["kalibrasi"].get("dipakai_memindah") is not False:
        pytest.skip("pola uji ini ternyata masih terpisahkan dHash")
    assert sum(r["dipindah"].values()) == 0
    # Valid dan test harus SELAMAT, bukan tinggal satu-dua gambar.
    assert r["persen"]["valid"] > 5.0, r["persen"]
    assert r["persen"]["test"] > 5.0, r["persen"]
    pesan = " ".join(r["peringatan"])
    assert "DILEWATI" in pesan and "keliru" in pesan


def test_yang_dilewati_dikatakan_bukan_didiamkan(tmp_path):
    """Melonggarkan penjagaan tanpa mengatakannya lebih buruk daripada
    penjagaan yang rusak: tidak ada yang tahu harus memperbaiki apa."""
    items = _dataset_seragam(tmp_path)
    r = split.rencanakan(items, (0.8, 0.1, 0.1))
    if r["kalibrasi"].get("dipakai_memindah") is not False:
        pytest.skip("pola uji ini ternyata masih terpisahkan dHash")
    pesan = " ".join(r["peringatan"])
    # Harus menyebut apa yang masih menjaga, dan apa perbaikan sungguhannya.
    assert "pengelompokan sesi" in pesan
    assert "sudut" in pesan or "latar" in pesan


def test_dataset_yang_terpisahkan_tetap_dibersihkan(tmp_path):
    """Jangan sampai perbaikan ini mematikan perlindungan yang masih bekerja.

    Di sini tiap sesi punya potret acaknya sendiri, jadi foto berbeda memang
    berjauhan; sesi 20 dibuat kembar dengan sesi 0 di jam yang berbeda supaya
    hanya pemeriksaan isi gambar yang bisa menangkapnya.
    """
    rng = np.random.default_rng(5)
    items, dasar = [], None
    for s in range(40):
        pola = rng.integers(0, 255, (48, 64, 3), dtype=np.uint8)
        if s == 0:
            dasar = pola.copy()
        elif s == 20:
            pola = dasar.copy()
        for k in range(5):
            items.append(_tulis(
                tmp_path,
                f"IMG_202606{1 + s // 24:02d}_{s % 24:02d}{k:02d}00.jpg", pola))
    r = split.rencanakan(items, (0.8, 0.1, 0.1))
    assert r["kalibrasi"].get("dipakai_memindah") is True, r["kalibrasi"]
    assert sum(r["dipindah"].values()) > 0, \
        "perlindungan yang masih bekerja ikut dimatikan"
