"""Kisi bisa disaring per FLAG gambar, sejajar dengan tag dan unggahan.

LATAR BELAKANG. Ditanyakan 12 Desember 2026: "flag ga bisa di filter ya?
harusnya bisa." Memang belum bisa.

Flag dan tag mudah tertukar, dan bedanya nyata:

    tag    dipasang dari KISI, tinggal di .tag.json milik projek
    flag   dipasang dari KANVAS (panel FLAGS), tinggal di berkas anotasi
           gambar itu sendiri, yaitu labelme `flags`

Flag memang dipakai. Disampel 1.500 berkas anotasi per projek di prod:
sirsak-general 72 bergflag (terbanyak `ilustrasi`), coca-cola 66 (terbanyak
`botol-polos`), frisian-flag 0.

KENAPA BELUM BISA. Flag tidak pernah ikut ke item hasil pindai: ia dibaca
langsung dari .json saat kanvas membuka satu gambar. Menyaring kisi dengan
cara itu berarti membuka ulang puluhan ribu berkas tiap render.

Presedennya sudah ada di berkas yang sama: `perlu_dicek` dulu ditambahkan ke
read_json persis dengan alasan itu, dan catatannya masih tertulis di sana --
"supaya scan bisa menaruhnya di item TANPA membaca .json kedua kali, sehingga
hitungan/filter/badge grid jadi gratis dan ikut cache". Flag mengikuti jalur
yang sama.

HANYA YANG MENYALA yang disimpan. labelme menuliskan SELURUH flag bawaan ke
tiap berkas, termasuk yang bernilai false; menyimpan yang false membuat tiap
gambar tampak memiliki semua flag, dan saringannya berhenti berarti apa-apa.
"""
from __future__ import annotations

import json

import cv2
import numpy as np

from app.services import konteks_kisi as kk
from app.services import scanner
from conftest import PW_PAUL, masuk


def _gbr(d, nama, flags=None, label="botol"):
    d.mkdir(parents=True, exist_ok=True)
    ip = d / nama
    cv2.imwrite(str(ip), np.full((40, 60, 3), 120, np.uint8))
    ip.with_suffix(".json").write_text(json.dumps({
        "version": "0.4.36", "flags": flags or {},
        "shapes": [{"label": label, "shape_type": "polygon",
                    "points": [[2, 2], [50, 2], [50, 30], [2, 30]]}],
        "imagePath": ip.name, "imageData": None,
        "imageHeight": 40, "imageWidth": 60}))
    return ip


# ------------------------------------------------------------- sisi pemindai

def test_read_json_mengembalikan_flag_yang_menyala(tmp_path):
    ip = _gbr(tmp_path, "a.jpg", {"ilustrasi": True, "buram": False})
    sh, W, H, pd, fl = scanner.read_json(ip.with_suffix(".json"))
    assert fl == ["ilustrasi"], fl


def test_flag_mati_tidak_disimpan(tmp_path):
    """labelme menulis semua flag bawaan termasuk yang false. Menyimpannya
    membuat tiap gambar tampak punya semua flag."""
    ip = _gbr(tmp_path, "b.jpg", {"ilustrasi": False, "buram": False})
    assert scanner.read_json(ip.with_suffix(".json"))[4] == []


def test_item_hasil_pindai_membawa_flag(tmp_path):
    d = tmp_path / "p"
    _gbr(d, "a.jpg", {"ilustrasi": True})
    _gbr(d, "b.jpg")
    items, _ = scanner.scan(d)
    per = {it["img"].name: it.get("flag") for it in items}
    assert per == {"a.jpg": ["ilustrasi"], "b.jpg": []}, per


def test_gambar_tanpa_anotasi_tetap_punya_kuncinya(tmp_path):
    """Bentuk item harus seragam; `None` di satu cabang bikin pemanggil
    mengecek dua hal yang sama."""
    d = tmp_path / "q"
    _gbr(d, "a.jpg", {"ilustrasi": True})
    ip = d / "polos.jpg"
    cv2.imwrite(str(ip), np.full((40, 60, 3), 90, np.uint8))
    items, _ = scanner.scan(d)
    per = {it["img"].name: it.get("flag") for it in items}
    assert per["polos.jpg"] == []


def test_versi_cache_dinaikkan():
    """Cache lama tak punya kunci `flag`. Memakainya apa adanya membuat
    saringan flag menjawab "tak ada" -- salah yang paling buruk bentuknya,
    sebab ia tampak seperti jawaban yang benar."""
    import app.session as sm
    assert sm._CACHE_PINDAI_VER >= 3


# -------------------------------------------------------------- sisi saringan

def test_baca_dan_kunci_lingkup_memuat_flag():
    from starlette.datastructures import QueryParams
    p = kk.baca(QueryParams("fl=ilustrasi&fl=buram"))
    assert p["flag"] == ["ilustrasi", "buram"]
    assert kk.ada_saring_tampilan(p) is True
    assert "fl=ilustrasi" in kk.ke_query(p)
    dasar = kk.baca(QueryParams(""))
    assert kk.kunci_lingkup(p) != kk.kunci_lingkup(dasar), \
        "mengganti flag tak membatalkan snapshot navigasi"


def test_label_js_meneruskan_fl():
    """Kunci yang tertinggal di label.js membuat panah PERTAMA benar lalu
    panah kedua diam-diam kembali menyusuri seluruh projek."""
    import pathlib
    js = (pathlib.Path(__file__).resolve().parents[1]
          / "app" / "static" / "label.js").read_text()
    blok = js.split("const KONTEKS", 1)[1].split("})();", 1)[0]
    for k in kk.KUNCI_URL:
        assert f"'{k}'" in blok, f"label.js tak meneruskan {k!r}"


# ------------------------------------------------------------- ujung ke ujung

def test_kisi_tersaring_dan_kanvas_sepakat(lingkungan, klien):
    import re
    from urllib.parse import unquote

    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / "flagging"
    for i in range(6):
        _gbr(d, f"g{i}.jpg", {"ilustrasi": True} if i % 2 == 0 else {})
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    semua = [str(p) for p in sorted(d.glob("*.jpg"))]
    klien.post("/api/tugas/dataset", json={"gambar": semua})

    html = klien.get(f"/?ds={d.name}&fl=ilustrasi").text
    kartu = [unquote(x) for x in re.findall(r'/label\?path=([^"&]+)', html)]
    assert len(kartu) == 3, f"kisi menampilkan {len(kartu)} kartu"

    j = klien.get(f"/api/label-data?path={kartu[0]}&ds={d.name}"
                  f"&fl=ilustrasi").json()
    assert j["posisi"] == [1, 3], j["posisi"]


def test_menu_menampilkan_hitungan_flag(lingkungan, klien):
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / "flagmenu"
    for i in range(5):
        _gbr(d, f"g{i}.jpg", {"ilustrasi": True} if i < 2 else {"buram": True})
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    klien.post("/api/tugas/dataset",
               json={"gambar": [str(p) for p in sorted(d.glob("*.jpg"))]})
    html = klien.get(f"/?ds={d.name}").text
    assert "Punya salah satu flag" in html
    assert 'name="fl" value="ilustrasi"' in html
    assert 'name="fl" value="buram"' in html


def test_menyalakan_flag_di_kanvas_langsung_terbaca_kisi(lingkungan, klien):
    """muat_ulang_item harus menyegarkan flagnya. Tanpa itu, menyalakan flag
    di kanvas tak mengubah apa pun di kisi sampai projek dipindai ulang."""
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / "flagsimpan"
    ip = _gbr(d, "a.jpg")
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    klien.post("/api/tugas/dataset", json={"gambar": [str(ip)]})
    assert "Punya salah satu flag" not in klien.get(f"/?ds={d.name}").text

    r = klien.post("/api/simpan", json={
        "path": str(ip), "shapes": [], "flags": {"ilustrasi": True}}).json()
    assert r.get("ok") is not False, r
    html = klien.get(f"/?ds={d.name}").text
    assert 'name="fl" value="ilustrasi"' in html, \
        "flag yang baru disimpan tak terbaca kisi"


# ------------------------------------------- halaman job (tab Anotasi) juga

def _job(lingkungan, klien, nama):
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / nama
    for i in range(6):
        _gbr(d, f"g{i}.jpg", {"ilustrasi": True} if i % 2 == 0 else {})
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    g = [str(p) for p in sorted(d.glob("*.jpg"))]
    tid = klien.post("/api/tugas/bagi",
                     json={"pelabel": "paul", "gambar": g}).json()["id"]
    return d, tid


def test_halaman_job_bisa_disaring_flag(lingkungan, klien):
    """Halaman job baru saja dapat saringan tag; meninggalkan flag di luar
    berarti pertanyaan yang sama muncul lagi minggu depan."""
    import re
    from urllib.parse import unquote

    d, tid = _job(lingkungan, klien, "jobflag")
    html = klien.get(f"/tugas/{tid}?ds={d.name}").text
    assert "Punya salah satu flag" in html
    assert 'name="fl" value="ilustrasi"' in html

    html = klien.get(f"/tugas/{tid}?ds={d.name}&fl=ilustrasi").text
    kartu = [unquote(x) for x in re.findall(r'/label\?path=([^"&]+)', html)]
    assert len(kartu) == 3, f"kisi job menampilkan {len(kartu)} kartu"
    for n, jalur in enumerate(kartu, 1):
        j = klien.get(f"/api/label-data?path={jalur}&job={tid}"
                      f"&fl=ilustrasi").json()
        assert j["posisi"] == [n, 3], (jalur, j["posisi"])


def test_tautan_tab_job_tak_membuang_flag(lingkungan, klien):
    import re
    d, tid = _job(lingkungan, klien, "jobflagtab")
    html = klien.get(f"/tugas/{tid}?ds={d.name}&fl=ilustrasi").text
    tab = [t for t in re.findall(r'href="(/tugas/[^"]+)"', html) if "saring=" in t]
    assert tab, "tautan tab tak ditemukan"
    for t in tab:
        assert "fl=ilustrasi" in t.replace("&amp;", "&"), t


def test_kunci_snapshot_job_memuat_flag():
    from app.routers.annotate import _kunci_nav
    dasar = _kunci_nav("j1", "semua", "semua", (), False)
    assert _kunci_nav("j1", "semua", "semua", (), False,
                      flag=("ilustrasi",)) != dasar
