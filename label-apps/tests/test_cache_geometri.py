"""
Geometri dipisahkan dari cache, dan harus kembali UTUH.

MASALAHNYA. Membuka projek besar membongkar seluruh cache pindai, dan 97
persen isinya adalah titik-titik bentuk (`pts` dan `pts_asli`). Diukur pada
cache darma/coca-cola yang sungguhan, 35.874 gambar dan 89.637 bentuk:

    utuh                  61,8 MB   dibongkar 5,99 dtk
    buang pts saja        34,8 MB   dibongkar 5,94 dtk
    buang pts + pts_asli   1,5 MB   dibongkar 0,22 dtk

Membuang `pts` saja nyaris tak menolong walau ukurannya separuh: ongkos
pickle ditentukan JUMLAH OBJEK, bukan byte.

Kisi tidak membutuhkan geometri sama sekali -- ia hanya memakai nama kelas
dan jumlah bentuk -- jadi geometrinya disimpan terpisah di berkas yang sama
dan baru dibaca saat ada yang benar-benar memerlukannya.

YANG DIJAGA UJI INI adalah satu hal: apa yang keluar harus sama persis
dengan apa yang masuk. Geometri yang hilang diam-diam berarti ekspor tanpa
label, dan itu baru ketahuan berminggu-minggu kemudian.
"""
from __future__ import annotations

import numpy as np
import pytest

from app import session as S


def _bentuk(n: int) -> dict:
    titik = [[float(n + i), float(n * 2 + i)] for i in range(4)]
    return {
        "label": f"kelas_{n % 3}", "type": "polygon", "idx": n,
        "group_id": None, "flags": {},
        "pts": np.array(titik, np.float32),
        "pts_asli": titik,
    }


def _item(n: int) -> dict:
    return {"rp": f"images/g{n}.jpg", "W": 100, "H": 80, "issues": [],
            "perlu_dicek": False,
            "shapes": [_bentuk(n * 10 + k) for k in range(n % 3)]}


def _sama(a: dict, b: dict) -> bool:
    """Dua bentuk sama, termasuk geometrinya."""
    if sorted(a) != sorted(b):
        return False
    for k in a:
        if k == "pts":
            if not np.array_equal(np.asarray(a[k]), np.asarray(b[k])):
                return False
        elif a[k] != b[k]:
            return False
    return True


def test_pemisahan_tidak_menyentuh_item_asli():
    """_lepas_geometri dipanggil di utas penulis cache, sementara item yang
    sama sedang dipakai melabeli. Ia TIDAK boleh mengubah apa pun."""
    asli = [_item(i) for i in range(5)]
    salinan = [[dict(s) for s in it["shapes"]] for it in asli]

    S._lepas_geometri(asli)

    for it, sh_lama in zip(asli, salinan):
        for s, lama in zip(it["shapes"], sh_lama):
            assert _sama(s, lama), "item asli ikut terpangkas"


def test_geometri_kembali_utuh():
    """Inti ujinya: bulak-balik lewat pemisahan harus mengembalikan yang sama
    persis, termasuk ndarray `pts` dan list `pts_asli`."""
    asli = [_item(i) for i in range(12)]
    harapan = [[dict(s) for s in it["shapes"]] for it in asli]

    ramping, geo = S._lepas_geometri(asli)

    # Bagian ramping memang tak bergeometri.
    for it in ramping:
        for s in it["shapes"]:
            assert "pts" not in s and "pts_asli" not in s

    assert S._pasang_geometri(ramping, geo) is True
    for it, sh_harap in zip(ramping, harapan):
        assert len(it["shapes"]) == len(sh_harap)
        for s, h in zip(it["shapes"], sh_harap):
            assert _sama(s, h), f"bentuk berubah: {s} != {h}"


def test_kisi_tetap_bisa_bekerja_tanpa_geometri():
    """Kisi memakai nama kelas dan jumlah bentuk. Keduanya harus tetap ada di
    bagian ramping, kalau tidak seluruh gunanya hilang."""
    ramping, _ = S._lepas_geometri([_item(i) for i in range(6)])
    for it in ramping:
        for s in it["shapes"]:
            assert s["label"] and s["type"]
        assert isinstance(len(it["shapes"]), int)


@pytest.mark.parametrize("rusak", ["kurang_item", "kurang_bentuk", "kosong"])
def test_geometri_tak_cocok_DITOLAK(rusak):
    """Cache yang tak sinkron harus ditolak seluruhnya.

    Memasang titik milik gambar lain jauh lebih buruk daripada memindai
    ulang: hasilnya anotasi yang salah tanpa satu pun tanda bahwa ada yang
    keliru.
    """
    items = [_item(i) for i in range(5)]
    ramping, geo = S._lepas_geometri(items)
    if rusak == "kurang_item":
        geo = geo[:-1]
    elif rusak == "kurang_bentuk":
        for g in geo:
            if g:
                g.pop()
                break
        else:
            pytest.skip("tak ada bentuk untuk dibuang")
    else:
        geo = None

    assert S._pasang_geometri(ramping, geo) is False, \
        "geometri yang tak cocok dengan itemnya harus ditolak"


def test_versi_cache_dinaikkan():
    """Cache versi 3 memuat geometri di dalam itemnya. Memakainya apa adanya
    akan membuat bentuk tampak tak bergeometri padahal ada."""
    assert S._CACHE_PINDAI_VER >= 4
