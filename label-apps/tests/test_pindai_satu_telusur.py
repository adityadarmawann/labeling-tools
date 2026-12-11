"""Pemindai labelme menelusuri folder SEKALI, dan hasilnya tak boleh berubah.

Sebelumnya folder ditelusuri dua kali -- sekali mencari *.json, sekali mencari
gambar yang belum punya anotasi -- lalu untuk SETIAP berkas anotasi, gambar
pasangannya dicari dengan sampai dua belas exists(): tiap akhiran yang dikenal,
huruf kecil lalu huruf besar. Terukur pada darma/coca-cola (29.907 gambar):

    dua kali sorted() atas objek Path          2,75 dtk
    resolve() 57.274 kali di _scan_labelme     1,70 dtk
    ditambah exists() berlapis per anotasi

Semuanya menjawab pertanyaan yang sudah terjawab oleh telusurnya sendiri.

Berkas ini menjaga yang TIDAK boleh berubah, sebab di sinilah salah sedikit
berarti gambar hilang dari pandangan tanpa pesan apa pun. Dibandingkan juga
terhadap pemindai prod pada projek sungguhan: coca-cola 29.907 item,
frisian-flag 27.331 item, court-badminton 8.073 item, ketiganya identik
berkas per berkas.
"""
from __future__ import annotations

import json

import cv2
import numpy as np

from conftest import buat_dataset


def _gbr(p, nilai=120):
    p.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(p), np.full((40, 60, 3), nilai, np.uint8))
    return p


def _ann(ip, label="botol"):
    jp = ip.with_suffix(".json")
    jp.write_text(json.dumps({
        "version": "0.4.36", "flags": {},
        "shapes": [{"label": label, "shape_type": "polygon",
                    "points": [[2, 2], [50, 2], [50, 30], [2, 30]]}],
        "imagePath": ip.name, "imageData": None,
        "imageHeight": 40, "imageWidth": 60}))
    return jp


def test_akhiran_huruf_besar_ikut_terbaca(tmp_path):
    from app.services import scanner

    d = tmp_path / "besar"
    ip = _gbr(d / "a.JPG")
    _ann(ip)
    items, _ = scanner.scan(d)
    assert len(items) == 1
    assert items[0]["img"].name == "a.JPG"
    assert len(items[0]["shapes"]) == 1


def test_satu_nama_dua_akhiran_keduanya_jadi_item(tmp_path):
    """Satu folder boleh memuat a.jpg DAN a.png. Anotasi a.json berpasangan
    dengan salah satunya saja, menurut urutan akhiran; yang satu lagi tetap
    gambar tanpa anotasi dan tetap harus muncul."""
    from app.services import scanner

    d = tmp_path / "kembar"
    _gbr(d / "a.jpg")
    _gbr(d / "a.png", 200)
    _ann(d / "a.jpg")

    items, _ = scanner.scan(d)
    nama = sorted(it["img"].name for it in items)
    assert nama == ["a.jpg", "a.png"], nama
    per = {it["img"].name: it for it in items}
    assert len(per["a.jpg"]["shapes"]) == 1, ".jpg lebih dulu dalam urutan"
    assert per["a.png"]["issues"] == ["belum dilabeli"]


def test_anotasi_tanpa_gambar_dilewati(tmp_path):
    from app.services import scanner

    d = tmp_path / "yatim"
    _gbr(d / "ada.jpg")
    _ann(d / "ada.jpg")
    (d / "hantu.json").write_text(json.dumps({
        "version": "0.4.36", "flags": {}, "shapes": [],
        "imagePath": "hantu.jpg", "imageData": None,
        "imageHeight": 40, "imageWidth": 60}))

    items, _ = scanner.scan(d)
    assert [it["img"].name for it in items] == ["ada.jpg"]


def test_anotasi_rusak_menandai_gambarnya(tmp_path):
    """Bukan "belum dilabeli": orangnya perlu tahu berkasnya rusak, bukan
    disuruh melabeli ulang sesuatu yang sudah ia labeli."""
    from app.services import scanner

    d = tmp_path / "rusak"
    _gbr(d / "r.jpg")
    (d / "r.json").write_text("{ bukan json yang sah")

    items, _ = scanner.scan(d)
    assert len(items) == 1
    assert items[0]["issues"] == ["berkas anotasi rusak"]


def test_subfolder_ikut_ditelusuri(tmp_path):
    from app.services import scanner

    d = tmp_path / "sarang"
    _gbr(d / "atas.jpg")
    _ann(d / "atas.jpg")
    _gbr(d / "dalam" / "bawah.jpg")
    _ann(d / "dalam" / "bawah.jpg")

    items, _ = scanner.scan(d)
    assert sorted(it["img"].name for it in items) == ["atas.jpg", "bawah.jpg"]
    assert all(len(it["shapes"]) == 1 for it in items)


def test_gambar_rusak_tak_jadi_item(tmp_path):
    from app.services import scanner

    d = tmp_path / "header"
    d.mkdir(parents=True, exist_ok=True)
    _gbr(d / "baik.jpg")
    (d / "buruk.jpg").write_bytes(b"ini bukan gambar")

    items, _ = scanner.scan(d)
    assert [it["img"].name for it in items] == ["baik.jpg"]


def test_urutan_tak_berubah(tmp_path):
    from app.services import scanner

    d = tmp_path / "urut"
    for n in ("c", "a", "b"):
        _gbr(d / f"{n}.jpg")
    _ann(d / "b.jpg")

    items, _ = scanner.scan(d)
    assert [it["img"].name for it in items] == ["a.jpg", "b.jpg", "c.jpg"]


def test_hasil_sama_dengan_dan_tanpa_peta(lingkungan):
    """Inti keamanan jalur inkremental, diperiksa lagi sesudah penulisan ulang:
    pindai dengan peta harus sama persis dengan pindai penuh."""
    from app.services import scanner

    src = buat_dataset(lingkungan["ruang"] / "sama", 14, 7)
    _gbr(src / "tambahan.PNG", 90)
    _ann(src / "tambahan.PNG", "kaleng")

    penuh, nm1 = scanner.scan(src)
    sigs = {}
    scanner.scan(src, sigs_keluar=sigs)
    peta = {scanner.rp(it): (sigs.get(scanner.rp(it)), it) for it in penuh}
    pakai_peta, nm2 = scanner.scan(src, peta=peta)

    def sidik(items):
        return [(str(it["img"]), len(it["shapes"]), it["W"], it["H"],
                 tuple(it.get("issues") or []))
                for it in items]

    assert sidik(penuh) == sidik(pakai_peta)
    assert nm1 == nm2
