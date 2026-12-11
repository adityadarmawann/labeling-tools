"""Menu titik tiga di kartu papan Anotasi tak boleh tertimpa kartu di bawahnya.

Dilaporkan 11 Desember 2026: menu dibuka di kartu kolom Dataset, lalu "Ganti
judul", "Kirim ke projek lain", dan "Bubarkan tugas" terlihat samar tetapi
tidak bisa diklik.

SEBABNYA satu baris yang kelihatan tak berbahaya: `.an-kartu.an-selesai`
memakai opacity:.9. Opacity di bawah 1 membuat elemennya jadi KONTEKS
PENUMPUKAN sendiri, dan begitu itu terjadi, z-index:40 milik .menu-isi
berhenti berlaku terhadap halaman -- ia hanya berlaku di dalam kartunya.
Kartu berikutnya, yang lebih belakang di DOM dan juga konteks penumpukan
sendiri, karena itu digambar sesudahnya, jadi di atasnya. Kartu penimpa itu
90% buram, dan itulah sebabnya menunya masih terbaca samar alih-alih hilang
sama sekali -- yang membuat gejalanya tampak seperti "tombol mati", bukan
seperti masalah tata letak.

Diperiksa ulang dengan peramban sungguhan (Chrome headless) pada salinan
app.css: sebelum perbaikan tiga butir terakhir tertutup, sesudahnya menu utuh.
"""
from __future__ import annotations

import pathlib
import re

CSS = (pathlib.Path(__file__).resolve().parents[1]
       / "app" / "static" / "app.css").read_text()


def _blok(sel: str) -> str:
    """Isi aturan CSS untuk selektor persis `sel`."""
    m = re.search(re.escape(sel) + r"\s*\{([^}]*)\}", CSS)
    assert m, f"selektor {sel} hilang dari app.css"
    return m.group(1)


def test_kartu_dengan_menu_terbuka_dinaikkan():
    isi = _blok(".an-kartu:has(.an-menu[data-buka])")
    assert "position:relative" in isi.replace(" ", ""), \
        "tanpa position, z-index tak berlaku pada elemen non-posisi"
    z = re.search(r"z-index:\s*(\d+)", isi)
    assert z, "z-index hilang"
    assert int(z.group(1)) >= 2, "harus di atas kepala kolom yang sticky (z-index:1)"


def test_hanya_saat_menunya_terbuka():
    """Menaikkan SEMUA kartu akan membuat kartu paling bawah menutupi menu
    kartu di atasnya, persis kebalikan dari yang diperbaiki."""
    assert ".an-kartu{" in CSS.replace(" ", "")
    isi = _blok(".an-kartu")
    assert "z-index" not in isi, "kartu biasa tak boleh punya z-index tetap"


def test_sebab_aslinya_masih_ada_dan_tetap_dijaga():
    """Kalau suatu saat opacity-nya dibuang, aturan di atas boleh ikut dibuang.
    Selama ia masih ada, aturan itu wajib ada bersamanya."""
    isi = _blok(".an-kartu.an-selesai")
    if "opacity" in isi:
        assert ".an-kartu:has(.an-menu[data-buka])" in CSS, (
            "opacity:.9 masih membuat konteks penumpukan, tetapi penawarnya "
            "hilang -- menunya akan tertimpa lagi")


def test_tak_ada_wadah_menu_lain_yang_berkonteks_penumpukan():
    """Jebakan yang sama di tempat lain akan memberi gejala yang sama persis.

    Yang dicari wadah KARTU yang memakai opacity/transform/filter: elemen daun
    (chip mati, ikon samar) tak pernah memuat menu, jadi tak termasuk.
    """
    curiga = []
    for m in re.finditer(r"\n(\.[A-Za-z0-9_.-]*kartu[A-Za-z0-9_.-]*)\s*\{([^}]*)\}",
                         CSS):
        sel, isi = m.group(1), m.group(2)
        if re.search(r"(^|;)\s*(opacity:\s*0?\.\d|transform:|filter:|"
                     r"backdrop-filter:|will-change:)", isi):
            curiga.append(sel)
    tahu = {
        # Sudah ada penawarnya: .an-kartu:has(.an-menu[data-buka]).
        ".an-kartu.an-selesai": "opacity:.9, penawarnya ada di atas",
        # Daun, bukan wadah: sebuah <label> yang isinya cuma kotak centang
        # (index.html). Tak pernah memuat menu, jadi konteks penumpukannya
        # tak pernah mengurung apa pun.
        ".kartu-pilih": "daun, hanya kotak centang",
    }
    baru_ = sorted(set(curiga) - set(tahu))
    assert not baru_, (
        f"wadah kartu baru jadi konteks penumpukan tanpa penawar: {baru_}. "
        "Kalau ia memuat menu, menunya akan tertimpa kartu di bawahnya; "
        "kalau ia daun, tambahkan ke daftar di atas beserta alasannya.")
