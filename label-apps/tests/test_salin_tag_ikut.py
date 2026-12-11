"""Tag per gambar ikut pindah saat gambar dikirim ke projek lain.

LATAR BELAKANG. Ditanyakan 11 Desember 2026: "kalo kirim ke projek lain, tag
nya ga ikut ke salin juga ya? cuma kelas label aja?" Memang begitu. Yang
ditulis di tujuan hanya nama batch:

    if kunci_baru and batch:
        tag.pasang(tujuan, kunci_baru, batch=batch)

KENAPA TAG PANTAS IKUT sementara yang lain tidak. Status "sudah masuk
dataset", penugasan ke pelabel, dan tanda verifikasi memang sengaja tidak
dibawa: ketiganya keadaan PEKERJAAN di projek asal, dan di tujuan gambarnya
memang baru. Tag bukan itu. Ia keterangan tentang gambarnya sendiri
("penyok", "berair"), diketik orang yang mengirimnya, dan tidak bisa
disimpulkan ulang dari berkas apa pun -- hilang berarti hilang.

Karena itu tag ikut TANPA SYARAT, tidak terikat centang label: label adalah
hasil pekerjaan pelabelan, tag bukan.

AMAN DI TUJUAN, dan itu yang membuatnya tak perlu dibatasi seperti anotasi:
tag.pasang MENAMBAH, bukan menimpa, dan yang ditempeli cuma gambar yang
benar-benar baru mendarat -- bukan gambar yang kebetulan sudah ada di sana
milik orang lain.
"""
from __future__ import annotations

import json

import cv2
import numpy as np

from app.services import projek as svc
from app.services import tag


def _gbr(d, nama, nilai=120):
    d.mkdir(parents=True, exist_ok=True)
    p = d / nama
    cv2.imwrite(str(p), np.full((40, 60, 3), nilai, np.uint8))
    return p


def _tag_di(ds, nama_berkas):
    data = tag.baca(ds)
    for k, v in (data.get("gambar") or {}).items():
        if k.endswith(nama_berkas):
            return sorted(v.get("tag") or []), str(v.get("batch") or "")
    return None, None


def test_tag_ikut_tanpa_centang_label(tmp_path):
    a, b = tmp_path / "asal", tmp_path / "tujuan"
    b.mkdir(parents=True, exist_ok=True)
    ip = _gbr(a, "g0.jpg")
    tag.pasang(a, [tag.kunci_gambar(a, ip)], tambah=["penyok", "berair"])

    r = svc.salin_gambar_ke_projek(b, [ip], "batch-x", sumber=a)
    assert r["disalin"] == 1
    assert r["tag_ikut"] == 1, r

    tg, bt = _tag_di(b, "g0.jpg")
    assert tg == ["berair", "penyok"], tg
    assert bt == "batch-x", "nama batch ikut hilang"


def test_tanpa_sumber_perilakunya_seperti_dulu(tmp_path):
    """Pemanggil lama yang tak menyebut sumber tak boleh berubah artinya."""
    a, b = tmp_path / "a2", tmp_path / "b2"
    b.mkdir(parents=True, exist_ok=True)
    ip = _gbr(a, "g0.jpg")
    tag.pasang(a, [tag.kunci_gambar(a, ip)], tambah=["penyok"])
    r = svc.salin_gambar_ke_projek(b, [ip], "x")
    assert r["tag_ikut"] == 0
    assert _tag_di(b, "g0.jpg")[0] == []


def test_gambar_tanpa_tag_tak_jadi_bertag(tmp_path):
    a, b = tmp_path / "a3", tmp_path / "b3"
    b.mkdir(parents=True, exist_ok=True)
    p1, p2 = _gbr(a, "g0.jpg"), _gbr(a, "g1.jpg", 200)
    tag.pasang(a, [tag.kunci_gambar(a, p1)], tambah=["penyok"])
    r = svc.salin_gambar_ke_projek(b, [p1, p2], "x", sumber=a)
    assert r["tag_ikut"] == 1, r
    assert _tag_di(b, "g0.jpg")[0] == ["penyok"]
    assert _tag_di(b, "g1.jpg")[0] == []


def test_tag_tujuan_yang_sudah_ada_tak_tertimpa(tmp_path):
    """Menambah, bukan menimpa."""
    a, b = tmp_path / "a4", tmp_path / "b4"
    lama = _gbr(b, "punya.jpg")
    tag.pasang(b, [tag.kunci_gambar(b, lama)], tambah=["milik-tujuan"])
    ip = _gbr(a, "baru.jpg")
    tag.pasang(a, [tag.kunci_gambar(a, ip)], tambah=["dari-asal"])

    svc.salin_gambar_ke_projek(b, [ip], "x", sumber=a)
    assert _tag_di(b, "punya.jpg")[0] == ["milik-tujuan"], \
        "tag gambar yang sudah ada di tujuan ikut tersentuh"
    assert _tag_di(b, "baru.jpg")[0] == ["dari-asal"]


def test_gambar_yang_sudah_ada_di_tujuan_tak_ditempeli(tmp_path):
    """Aturan yang sama dengan anotasi: yang sudah ada di sana bisa milik
    orang lain, dan menempelkan tag projek ini ke sana adalah keputusan yang
    tak pernah diminta."""
    a, b = tmp_path / "a5", tmp_path / "b5"
    ip = _gbr(a, "sama.jpg")
    b.mkdir(parents=True, exist_ok=True)
    (b / "sama.jpg").write_bytes(ip.read_bytes())      # identik -> "sudah-ada"
    tag.pasang(a, [tag.kunci_gambar(a, ip)], tambah=["dari-asal"])

    r = svc.salin_gambar_ke_projek(b, [ip], "x", sumber=a)
    assert r["sudah_ada"] == 1 and r["disalin"] == 0, r
    assert r["tag_ikut"] == 0
    assert _tag_di(b, "sama.jpg")[0] in ([], None)


def test_banyak_gambar_satu_tulis_per_kumpulan_tag(tmp_path, monkeypatch):
    """Satu kiriman bisa 1.700 gambar, dan tag.pasang menulis berkas tag
    sekali per panggilan. Menulisnya per gambar berarti ribuan tulis untuk
    satu perintah."""
    a, b = tmp_path / "a6", tmp_path / "b6"
    b.mkdir(parents=True, exist_ok=True)
    ips = [_gbr(a, f"g{i}.jpg", 50 + i * 7) for i in range(6)]
    kun = [tag.kunci_gambar(a, p) for p in ips]
    tag.pasang(a, kun[:3], tambah=["setA"])
    tag.pasang(a, kun[3:], tambah=["setB"])

    n = {"panggil": 0}
    asli = tag.pasang

    def dihitung(*ar, **kw):
        n["panggil"] += 1
        return asli(*ar, **kw)

    import app.services.tag as _t
    monkeypatch.setattr(_t, "pasang", dihitung)

    r = svc.salin_gambar_ke_projek(b, ips, "x", sumber=a)
    assert r["tag_ikut"] == 6
    # 1 untuk nama batch + 1 per kumpulan tag yang berbeda (dua di sini).
    assert n["panggil"] <= 3, n["panggil"]
