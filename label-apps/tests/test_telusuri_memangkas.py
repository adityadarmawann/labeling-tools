"""Folder yang tak dipindai tidak boleh DITURUNI lebih dulu lalu dibuang.

Dihitung di prod 10 Desember 2026:

    projek                     semua berkas   di dalam .versi/
    frisian-flag                    475.085            408.135
    sirsak-general                  495.078            444.169
    basket-object-detection          90.841             33.567

src.rglob("*") menuruni semuanya, lalu tersembunyi() membuangnya satu per satu
dengan relative_to() untuk tiap berkas. Memindai frisian-flag karena itu
menelusuri 475 ribu entri DUA KALI (sekali untuk *.json, sekali untuk *) dan
membuang 86 persennya.

Yang membuatnya pelik: hasil versi dataset memang disimpan di .versi/vN/, dan
jumlahnya tumbuh tiap kali orang membuat versi. Artinya projek jadi makin
lambat dipindai justru karena DIPAKAI, bukan karena datanya bertambah. Itu
yang terlihat sebagai "GET /: 59.09 dtk" di log.

Terukur sesudah dipangkas di tingkat folder:

    frisian-flag     rglob 475.153 entri 0,98 dtk  ->  telusuri 66.892 berkas 0,08 dtk
    sirsak-general   rglob 495.149 entri 1,13 dtk  ->  telusuri 45.667 berkas 0,05 dtk
"""
from __future__ import annotations

import cv2
import numpy as np

from conftest import buat_dataset


def _projek_berversi(akar):
    """Projek kecil dengan .versi/ yang jauh lebih besar daripada isinya."""
    src = buat_dataset(akar / "berversi", 6, 3)
    for v in ("v1", "v2"):
        d = src / ".versi" / v / "train" / "images"
        d.mkdir(parents=True, exist_ok=True)
        for i in range(40):
            cv2.imwrite(str(d / f"h{i:03d}.jpg"),
                        np.full((20, 20, 3), 50, np.uint8))
        lab = src / ".versi" / v / "train" / "labels"
        lab.mkdir(parents=True, exist_ok=True)
        for i in range(40):
            (lab / f"h{i:03d}.txt").write_text("0 0.5 0.5 0.2 0.2\n")
        (src / ".versi" / v / "data.yaml").write_text("names: [botol]\n")
    buang = src / "_sampah-gambar"
    buang.mkdir(exist_ok=True)
    for i in range(5):
        cv2.imwrite(str(buang / f"b{i}.jpg"), np.full((20, 20, 3), 7, np.uint8))
    return src


def test_folder_tersembunyi_tidak_dituruni(lingkungan):
    from app.services import scanner

    src = _projek_berversi(lingkungan["ruang"])
    semua = {str(p) for p in src.rglob("*") if p.is_file()}
    hasil = {str(p) for p in scanner.telusuri(src)}

    assert len(semua) > 150, "projek ujinya harus punya banyak berkas tersembunyi"
    assert len(hasil) == 9, f"yang tersisa harus 6 gambar + 3 json, dapat {len(hasil)}"
    assert not any("/.versi/" in x for x in hasil), ".versi/ ikut ditelusuri"
    assert not any("_sampah-gambar" in x for x in hasil), \
        "folder internal ikut ditelusuri"


def test_aturannya_sama_dengan_tersembunyi(lingkungan):
    """Dua aturan untuk satu pertanyaan adalah cara paling halus untuk
    membuat cache pindai dianggap sah padahal isinya sudah lain: sidik_disk
    menjadi kunci cache, dan lingkupnya harus sama dengan yang dipindai."""
    from app.services import scanner

    src = _projek_berversi(lingkungan["ruang"])
    lewat_telusuri = {str(p) for p in scanner.telusuri(src)}
    lewat_saring = {str(p) for p in src.rglob("*")
                    if p.is_file() and not scanner.tersembunyi(p, src)}
    assert lewat_telusuri == lewat_saring


def test_sidik_disk_menghitung_yang_sama(lingkungan):
    from app.services import scanner
    from app.session import sidik_disk

    src = _projek_berversi(lingkungan["ruang"])
    n, _, byte = sidik_disk(src)
    berkas = list(scanner.telusuri(src))
    assert n == len(berkas), \
        f"sidik_disk menghitung {n} berkas, pemindai menelusuri {len(berkas)}"
    assert byte == sum(p.stat().st_size for p in berkas)


def test_pindai_tak_melihat_gambar_hasil_versi(lingkungan):
    """Ini yang dulu jadi syarat kebenaran, bukan kecepatan: satu versi yang
    pernah dibuat tak boleh terbaca sebagai puluhan ribu gambar baru."""
    import app.session as sm
    from app.config import get_settings

    sm.buang_pindai_menganggur(umur=0.0)
    src = _projek_berversi(lingkungan["ruang"])
    s = sm.Session("paul", get_settings())
    assert len(s.load(src)) == 6
    assert not any(".versi" in str(it["img"]) for it in s.items)


def test_count_images_juga_memangkas(lingkungan):
    """Pemilih projek memakai penghitung ini. Tanpa pemangkasan, projek
    berversi menampilkan jumlah gambar yang jauh lebih besar daripada isinya."""
    from app.services import scanner

    src = _projek_berversi(lingkungan["ruang"])
    n, lebih = scanner.count_images(src)
    assert n == 6, f"{n} gambar dihitung, isinya 6"
    assert not lebih
