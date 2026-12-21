"""
Hasil pindai yang menganggur dilepas, dan yang masih dibuka TIDAK.

MASALAHNYA. buang_pindai_menganggur() sudah ada sejak lama, lengkap dengan
docstring yang menjelaskan kenapa `dipakai` perlu. Yang tak pernah ada adalah
pemanggilnya: di seluruh app/ tak satu pun, hanya tes yang memanggilnya. Jadi
hasil pindai sebuah projek masuk ke memori proses dan tak pernah keluar lagi.

Komentar di atas UMUR_PINDAI sendiri sudah mencatat akibatnya: satu projek
29.907 gambar itu 866 MB, dan di prod itu menumpuk jadi 10,6 GB dalam lima
hari lalu menghabiskan swap. Terukur lagi 21 Desember 2026: 2.025 MB sesudah
38 menit jalan.

Ini kelas kesalahan yang sama dengan pastikan_geometri kemarin -- jaring yang
ditulis tapi tak dipasang -- jadi yang dijaga di sini bukan cuma perilakunya,
melainkan bahwa pemanggilnya memang ADA.

YANG TAK BOLEH IKUT RUSAK adalah kecepatan buka projek. Karena itu projek
yang masih dipegang sebuah tampilan tak pernah dilepas, betapapun lama ia
menganggur: yang dilepas hanyalah projek yang sudah dilepas juga oleh
MAKS_TAMPILAN, yaitu yang hari ini pun sudah tak punya pemilik.
"""
from __future__ import annotations

import re
from pathlib import Path

from app import session as S
from conftest import PW_PAUL, masuk

AKAR = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------ pemanggilnya ada

def test_penyapu_punya_pemanggil_sungguhan():
    pola = re.compile(r"buang_pindai_menganggur\b")
    pemanggil = []
    for p in (AKAR / "app").rglob("*.py"):
        teks = p.read_text(encoding="utf-8")
        teks = re.sub(r'""".*?"""', "", teks, flags=re.S)
        teks = re.sub(r"#.*", "", teks)
        if p.name == "session.py":
            teks = teks.replace("def buang_pindai_menganggur", "")
        if pola.search(teks):
            pemanggil.append(p.name)
    assert pemanggil, (
        "tak ada pemanggil buang_pindai_menganggur di app/ -- penyapunya "
        "tertulis tapi tak terpasang, dan memori naik terus sampai swap habis")


def test_penyapu_memberi_daftar_yang_sedang_dibuka():
    """Tanpa `dipakai`, penyapu melepas projek yang masih ditatap orang, dan
    permintaan berikutnya memindai ulang 12 detik. Itu membuat obatnya lebih
    buruk daripada penyakitnya."""
    teks = (AKAR / "app" / "main.py").read_text(encoding="utf-8")
    teks = re.sub(r'""".*?"""', "", teks, flags=re.S)
    teks = re.sub(r"#.*", "", teks)
    # Baris impornya ikut cocok dengan pola di bawah, jadi SEMUA kecocokan
    # diperiksa dan cukup satu yang benar-benar membawa daftarnya.
    cocok = [m.group(0) for m in
             re.finditer(r"buang_pindai_menganggur[^)]*\)", teks, re.S)]
    assert cocok, "pemanggilannya tak ketemu di main.py"
    assert any("srcs_terbuka" in c for c in cocok), (
        f"penyapu dipanggil tanpa daftar projek yang sedang dibuka: {cocok!r}")


def test_penyapu_bisa_dimatikan():
    teks = (AKAR / "app" / "main.py").read_text(encoding="utf-8")
    assert "UMUR_PINDAI > 0" in teks, \
        "tak ada cara mematikan penyapu tanpa mengubah kode"


# ------------------------------------------------------------- perilakunya

def test_yang_dibuka_tak_pernah_dilepas(klien, lingkungan):
    """Inti jaminannya: projek yang masih dipegang tampilan tetap di memori,
    jadi buka berikutnya tetap seketika."""
    import json

    import cv2
    import numpy as np
    d = lingkungan["roots"] / "sapu"
    d.mkdir(parents=True, exist_ok=True)
    ip = d / "a.jpg"
    cv2.imwrite(str(ip), np.full((40, 40, 3), 60, np.uint8))
    ip.with_suffix(".json").write_text(json.dumps({
        "version": "0.4.36", "flags": {}, "shapes": [],
        "imagePath": ip.name, "imageData": None,
        "imageHeight": 40, "imageWidth": 40}))

    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    kunci = str(d.resolve())
    assert kunci in S.store.srcs_terbuka(), \
        "projek yang baru dibuka tak terbaca sebagai sedang dibuka"

    # Menganggur selama apa pun, selama masih dibuka ia tak boleh dilepas.
    #
    # Yang diperiksa adalah projek INI, bukan "penyapunya tidak membuang apa
    # pun". Syarat yang lebih keras itu lolos saat berkas ini dijalankan
    # sendirian dan merah saat suite penuh: tes lain meninggalkan pindai
    # yatim di memori, dan penyapu memang BERTUGAS membuangnya. Merahnya
    # bukan tanda cacat, melainkan tanda tesnya mengukur hal yang salah.
    dibuang = S.buang_pindai_menganggur(umur=0.0,
                                        dipakai=S.store.srcs_terbuka())
    assert kunci not in dibuang, \
        f"projek yang sedang dibuka ikut dilepas: {dibuang!r}"
    assert S.pindai_bersama(d).items, "isinya ikut hilang"


def test_yang_tak_dipegang_siapa_pun_dilepas(lingkungan):
    """Dan sebaliknya: yang sudah tak punya pemilik memang harus keluar dari
    memori, kalau tidak penyapunya tak menyapu apa pun."""
    d = lingkungan["roots"] / "yatim"
    d.mkdir(parents=True, exist_ok=True)
    p = S.pindai_bersama(d)
    p.items = [{"rp": "a.jpg"}]

    hilang = S.buang_pindai_menganggur(umur=0.0, dipakai=S.store.srcs_terbuka())
    assert str(d.resolve()) in hilang, \
        "projek tanpa pemilik tetap ditahan di memori"
