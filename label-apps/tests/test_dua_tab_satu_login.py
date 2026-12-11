"""Satu login harus bisa membuka beberapa tab, tiap tab projeknya sendiri.

LATAR BELAKANG. Dilaporkan 11 Desember 2026: lencana "sedang dibuka" muncul
lagi di kartu projek, "alhasil dalam 1 browser ga bisa beberapa tab".

Lencananya sendiri TIDAK mengunci apa pun: ia cuma menandai projek yang
terbuka di tampilan yang melayani permintaan itu, dan /setsrc tak pernah
menolak projek yang sudah terbuka di tempat lain. Yang benar-benar membuat
tab saling menggeser ada di tempat lain.

Satu login boleh membuka beberapa projek sekaligus, satu per tab, dan yang
memilih di antaranya adalah ?ds= pada URL. URL yang TIDAK menyebutnya
dilayani "tampilan yang terakhir dipakai" -- dan terakhir itu milik seluruh
login, bukan milik satu tab. Itu memang disengaja supaya jalur lama yang
belum membawa ds tak putus.

MASALAHNYA satu baris di jalur yang paling sering dilewati: sesudah /setsrc
berhasil, peramban dikirim ke "/" TANPA ds. Dengan satu tab itu tak pernah
terlihat, sebab tampilan yang paling baru bergerak memang milik tab itu.
Dengan dua tab, tab yang satu mendapati projeknya berganti jadi projek tab
sebelah begitu ia mengeklik apa pun yang tak membawa ds.

Terukur sebelum perbaikan: buka A di tab 1, buka B di tab 2, lalu GET / di
tab 1 menjawab B.
"""
from __future__ import annotations

import pathlib
import re

from conftest import PW_PAUL, buat_dataset, masuk

JS = (pathlib.Path(__file__).resolve().parents[1]
      / "app" / "static" / "app.js").read_text()


def _proj(html: str) -> str:
    m = re.findall(r'ds=([A-Za-z0-9_.-]+)', html)
    if m:
        return m[0]
    return "PEMILIH" if 'class="pcard' in html else "?"


def test_dua_projek_dua_tampilan(lingkungan, klien):
    masuk(klien, "paul", PW_PAUL)
    a = buat_dataset(lingkungan["ruang"] / "tabA", 4, 2)
    b = buat_dataset(lingkungan["ruang"] / "tabB", 3, 1)
    assert klien.post(f"/setsrc?path={a}").json()["ok"] is True
    assert klien.post(f"/setsrc?path={b}").json()["ok"] is True

    # Masing-masing tab, selama URL-nya menyebut projeknya, tetap di tempatnya.
    assert _proj(klien.get("/?ds=tabA").text) == "tabA"
    assert _proj(klien.get("/?ds=tabB").text) == "tabB"
    assert _proj(klien.get("/?ds=tabA").text) == "tabA", \
        "tab pertama tergeser oleh tab kedua"


def test_setsrc_menjawab_nama_projeknya(lingkungan, klien):
    """Peramban hanya memegang path server sesudah /setsrc, dan path bukan
    bentuk yang dipakai ?ds=. Tanpa nama di jawabannya, tab yang baru membuka
    projek tak punya cara menyebutkan projeknya di URL berikutnya."""
    masuk(klien, "paul", PW_PAUL)
    a = buat_dataset(lingkungan["ruang"] / "namaA", 3, 1)
    j = klien.post(f"/setsrc?path={a}").json()
    assert j["ok"] is True
    assert j["nama"] == "namaA", j


def test_js_pindah_halaman_sambil_menyebut_projeknya():
    """Inilah baris yang membuat tab saling menggeser."""
    i = JS.index("async function setsrc(")
    blok = JS[i:i + 1600]
    assert "'/?ds=' + encodeURIComponent(j.nama)" in blok, \
        "setsrc kembali melempar ke '/' tanpa ds"
    # Dan jalur kartu projek di pemilih.
    j = JS.index("kirim('/setsrc', {path: p}")
    assert "'/?ds=' + encodeURIComponent(nm)" in JS[j:j + 500]


def test_unggah_juga_menyebutkannya():
    ug = (pathlib.Path(__file__).resolve().parents[1]
          / "app" / "static" / "unggah.js").read_text()
    i = ug.index("/pickdir")
    assert "'/?ds=' + encodeURIComponent(j.nama)" in ug[i:i + 700]


def test_lencana_sedang_dibuka_tidak_mengunci_apa_pun(lingkungan, klien):
    """Lencananya keterangan, bukan kunci: projek yang sudah terbuka tetap
    boleh dibuka lagi, dan itu yang membuat beberapa tab mungkin."""
    masuk(klien, "paul", PW_PAUL)
    a = buat_dataset(lingkungan["ruang"] / "lagi", 3, 1)
    assert klien.post(f"/setsrc?path={a}").json()["ok"] is True
    # Dibuka KEDUA kalinya: tak boleh ditolak.
    r = klien.post(f"/setsrc?path={a}").json()
    assert r["ok"] is True, r

    d = klien.get("/api/projek/daftar?ds=lagi").json()
    buka = [k["nama"] for k in (d.get("projek") or []) if k.get("dibuka")]
    assert buka == ["lagi"], buka
    # Dan dilihat dari tampilan projek LAIN, ia tidak ditandai terbuka:
    # lencana itu menjawab "projek tab ini", bukan "dikunci orang lain".
    b = buat_dataset(lingkungan["ruang"] / "lain", 2, 1)
    klien.post(f"/setsrc?path={b}")
    d2 = klien.get("/api/projek/daftar?ds=lain").json()
    buka2 = [k["nama"] for k in (d2.get("projek") or []) if k.get("dibuka")]
    assert buka2 == ["lain"], buka2
