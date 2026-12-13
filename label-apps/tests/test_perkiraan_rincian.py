"""
Perkiraan jumlah gambar harus bisa ditelusuri sampai fasenya.

MASALAHNYA

`perkirakan` mengembalikan satu angka total. Kalau angka itu meleset, fase
mana yang salah hitung cuma bisa diduga. Terukur pada coca-cola: perkiraan
v2 meleset 5,0% sedangkan v3 meleset 26,5% dengan resep yang bentuknya sama,
dan tanpa rincian tidak ada cara memeriksa di mana selisihnya.

Dengan rincian, selisih itu bisa ditunjuk: fase aug tepat (+0,9 sampai
+4,0%), yang melebar fase balans_skala (+78,9% di v3) dan balans_kelas.
Sebabnya penjaga keterbacaan di dalam _varian_skala, yang menolak sapuan
pada objek sekecil logo, dan itu memang tidak bisa diketahui tanpa
menjalankannya.
"""
import cv2
import numpy as np

from app.services import buatversi


class _Nama(str):
    @property
    def name(self) -> str:
        return str(self)


def _butir(nama, *label, W=640, H=640):
    sh = [{"label": x, "points": [[10, 10], [300, 10], [300, 300], [10, 300]],
           "shape_type": "polygon"} for x in label]
    return {"img": _Nama(nama), "shapes": sh, "W": W, "H": H}


def _resep(**fase):
    semua = {"aug": True, "crop_zoom": {"aktif": False},
             "balans_skala": {"aktif": False},
             "balans_kelas": {"aktif": False},
             "porsi_negatif": {"aktif": False}}
    semua.update(fase)
    return {"pra": {}, "fase": semua, "volume": {"per_gambar": 1},
            "aug": {"flip": {"aktif": True}}}


def test_rincian_menjumlah_tepat_jadi_tambahan():
    """Rincian bukan hiasan: jumlahnya harus angka yang dipakai."""
    items = [_butir(f"f{i}.jpg", "a") for i in range(10)]
    peta = {f"f{i}.jpg": "train" for i in range(10)}
    e = buatversi.perkirakan(items, {}, _resep(), peta)
    assert sum(e["rincian"].values()) == e["tambahan"]
    assert e["n"] == e["n_sumber"] + e["tambahan"]


def test_rincian_menamai_fase_yang_menyalakan_angkanya():
    items = [_butir(f"f{i}.jpg", "a") for i in range(10)]
    peta = {f"f{i}.jpg": "train" for i in range(10)}
    mati = buatversi.perkirakan(items, {}, _resep(), peta)
    assert "balans_skala" not in mati["rincian"]
    nyala = buatversi.perkirakan(
        items, {}, _resep(balans_skala={"aktif": True, "sapu_kecil": 2,
                                        "sapu_besar": 1}), peta)
    assert nyala["rincian"]["balans_skala"] == 30
    assert nyala["tambahan"] - mati["tambahan"] == 30


def test_fase_yang_tidak_menambah_tidak_muncul_di_rincian():
    """Nol tidak ditulis: daftar fase yang semuanya nol tidak menerangkan apa pun."""
    items = [_butir(f"f{i}.jpg", "a") for i in range(4)]
    peta = {f"f{i}.jpg": "train" for i in range(4)}
    e = buatversi.perkirakan(items, {}, _resep(), peta)
    assert all(v > 0 for v in e["rincian"].values())


def test_ambang_luas_katalog_skala_punya_nama():
    """Fase dan perkiraannya harus bisa merujuk angka yang sama.

    Selama 0.004 cuma tertanam di tengah pengulangan, tidak ada yang bisa
    memeriksa apakah perkiraan memakai ambang yang sama dengan fasenya.
    """
    assert buatversi.MIN_LUAS_SKALA == 0.004
