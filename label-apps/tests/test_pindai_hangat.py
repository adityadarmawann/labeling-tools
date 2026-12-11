"""Pemindaian ulang tak boleh membeli apa yang sudah ada di memori.

Terukur pada darma/coca-cola (29.907 gambar, 57.264 berkas), satu pemindaian
ulang dipecah per bagian:

    baca cache pindai 48,2 MB      4,46 dtk
    sigs_pindai() terpisah         0,98 dtk
    scan(peta) inkremental         3,50 dtk
    tulis cache pindai             3,15 dtk
    sidik_disk                     0,17 dtk
                                  ---------
                                  12,26 dtk

Dua bagian teratas membayar untuk sesuatu yang sudah dipegang. `items` di
memori ADALAH hasil pindai, dan tanda tangan isinya dihitung di sepanjang
pemindaian. Membaca ulang 48 MB dari disk dan men-stat 57 ribu berkas sekali
lagi cuma mengembalikan jawaban yang sama, dan selama itu orang menunggu.

Yang membuat ini aman: tanda tangan yang basi tidak pernah berarti data yang
salah. Tanda tangan yang tak cocok membuat gambarnya DIBACA ULANG dari disk.
Jadi kesalahan apa pun di peta tanda tangan berujung pada kerja berlebih,
bukan pada isi yang salah -- dan itu diuji di bawah, bukan cuma dinyatakan.
"""
from __future__ import annotations

import cv2
import numpy as np

from conftest import buat_dataset


def test_pindai_ulang_tak_membaca_cache_disk_saat_projek_sudah_termuat(
        lingkungan, monkeypatch):
    import app.session as sm
    from app.config import get_settings

    sm.buang_pindai_menganggur(umur=0.0)
    src = buat_dataset(lingkungan["ruang"] / "hangat", 12, 6)
    s = sm.Session("paul", get_settings())
    s.load(src)

    dibaca = {"n": 0}
    asli = sm.baca_cache_pindai

    def dihitung(*a, **k):
        dibaca["n"] += 1
        return asli(*a, **k)

    monkeypatch.setattr(sm, "baca_cache_pindai", dihitung)

    cv2.imwrite(str(src / "dari-luar.jpg"), np.full((60, 80, 3), 9, np.uint8))
    s.periksa_disk()

    assert len(s.items) == 13, "gambar barunya harus terlihat"
    assert dibaca["n"] == 0, (
        f"cache disk dibaca {dibaca['n']} kali padahal daftarnya ada di memori")


def test_proses_baru_tetap_memakai_cache_disk(lingkungan, monkeypatch):
    """Gunanya cache itu satu: pemindaian pertama sesudah proses dimulai
    ulang. Jalur hangat tak boleh mematikannya."""
    import app.session as sm
    from app.config import get_settings

    sm.buang_pindai_menganggur(umur=0.0)
    src = buat_dataset(lingkungan["ruang"] / "dingin", 12, 6)
    monkeypatch.setattr(sm, "_CACHE_PINDAI_MIN", 1)
    s = sm.Session("paul", get_settings())
    s.load(src)                              # menulis cache
    assert sm.tunggu_cache_pindai(), "tulisan cache latar tak selesai"

    sm.buang_pindai_menganggur(umur=0.0)     # proses "dimulai ulang"
    dibaca = {"n": 0}
    asli = sm.baca_cache_pindai

    def dihitung(*a, **k):
        dibaca["n"] += 1
        return asli(*a, **k)

    monkeypatch.setattr(sm, "baca_cache_pindai", dihitung)
    lain = sm.Session("anggi", get_settings())
    lain.load(src)

    assert dibaca["n"] >= 1, "cache disk tak dipakai saat memori kosong"
    assert len(lain.items) == 12


def test_tanda_tangan_basi_berujung_kerja_berlebih_bukan_data_salah(
        lingkungan):
    """Peta tanda tangan dirusak dengan sengaja. Hasilnya harus tetap benar."""
    import app.session as sm
    from app.config import get_settings

    sm.buang_pindai_menganggur(umur=0.0)
    src = buat_dataset(lingkungan["ruang"] / "basi", 10, 5)
    s = sm.Session("paul", get_settings())
    s.load(src)

    # Satu gambar disunting DI LUAR aplikasi, lalu tanda tangannya dipalsukan
    # supaya tampak tak berubah.
    sasaran = sorted(src.glob("*.jpg"))[0]
    sasaran.with_suffix(".json").write_text(
        '{"version":"0.4.36","flags":{},"shapes":[{"label":"tutup",'
        '"shape_type":"polygon","points":[[1,1],[9,1],[9,9],[1,9]]}],'
        f'"imagePath":"{sasaran.name}","imageData":null,'
        '"imageHeight":60,"imageWidth":80}')
    s._p.sigs = {}                           # peta tanda tangan hilang total

    s.reload()
    it = next(x for x in s.items if x["img"].name == sasaran.name)
    assert [b["label"] for b in it["shapes"]] == ["tutup"], \
        "isi dari disk harus menang atas apa pun yang ada di peta tanda tangan"


def test_tanda_tangan_disegarkan_saat_satu_gambar_dibaca_ulang(lingkungan):
    """muat_ulang_item dipakai jalur melabeli, jalur yang paling sering
    lewat. Kalau tanda tangannya tak ikut disegarkan, pemindaian berikutnya
    membaca ulang gambar itu lagi tanpa perlu."""
    import app.session as sm
    from app.config import get_settings
    from app.services import scanner

    sm.buang_pindai_menganggur(umur=0.0)
    src = buat_dataset(lingkungan["ruang"] / "segar", 8, 4)
    s = sm.Session("paul", get_settings())
    s.load(src)

    it = s.items[0]
    jalur = str(it["img"].resolve())
    it["img"].with_suffix(".json").write_text(
        '{"version":"0.4.36","flags":{},"shapes":[],'
        f'"imagePath":"{it["img"].name}","imageData":null,'
        '"imageHeight":60,"imageWidth":80}')
    s.muat_ulang_item(it)

    assert s._p.sigs.get(jalur) == scanner.sig_item(it), \
        "tanda tangan tak ikut disegarkan sesudah gambar dibaca ulang"


# ============================================================
# TULISAN CACHE DI LATAR
# ============================================================

def test_pindai_tak_menunggu_cache_ditulis(lingkungan, monkeypatch):
    """Menulis cache 3,15 detik, dan tak ada permintaan yang butuh hasilnya.

    Gunanya cache cuma satu: pemindaian pertama sesudah proses dimulai ulang.
    Membayarnya di jalur permintaan berarti membuat orang menunggu tiga detik
    demi keuntungan yang baru dipetik entah kapan nanti.
    """
    import time

    import app.session as sm
    from app.config import get_settings

    sm.buang_pindai_menganggur(umur=0.0)
    monkeypatch.setattr(sm, "_CACHE_PINDAI_MIN", 1)
    src = buat_dataset(lingkungan["ruang"] / "latar", 10, 5)

    asli = sm.tulis_cache_pindai

    def lambat(*a, **k):
        time.sleep(1.0)                 # berdiri untuk 3,15 dtk di prod
        return asli(*a, **k)

    monkeypatch.setattr(sm, "tulis_cache_pindai", lambat)

    s = sm.Session("paul", get_settings())
    t = time.monotonic()
    s.load(src)
    lama = time.monotonic() - t

    assert lama < 0.5, f"load() menunggu {lama:.2f} dtk tulisan cache selesai"
    assert sm.tunggu_cache_pindai(), "tulisan latarnya tak pernah selesai"
    assert sm._berkas_cache_pindai(get_settings(), src.resolve()).exists()


def test_tulisan_bertumpuk_dikoalisikan(lingkungan, monkeypatch):
    """Projek yang sedang dilabeli dipindai ulang berkali-kali. Antreannya tak
    boleh menumpuk jadi puluhan tulisan 48 MB."""
    import time

    import app.session as sm
    from app.config import get_settings

    sm.buang_pindai_menganggur(umur=0.0)
    monkeypatch.setattr(sm, "_CACHE_PINDAI_MIN", 1)
    src = buat_dataset(lingkungan["ruang"] / "koalisi", 10, 5)

    cacah = {"n": 0}
    asli = sm.tulis_cache_pindai

    def dihitung(*a, **k):
        cacah["n"] += 1
        time.sleep(0.4)
        return asli(*a, **k)

    monkeypatch.setattr(sm, "tulis_cache_pindai", dihitung)

    s = sm.Session("paul", get_settings())
    for _ in range(8):
        s.load(src)
    assert sm.tunggu_cache_pindai()

    # Satu sedang berjalan + satu yang terakhir menunggu = paling banyak dua.
    # Delapan berarti antreannya tidak dikoalisikan sama sekali.
    assert cacah["n"] <= 3, f"{cacah['n']} tulisan cache untuk 8 pemindaian"


def test_gagal_menulis_cache_tak_menggagalkan_pemindaian(lingkungan,
                                                          monkeypatch):
    """Cache itu percepatan, bukan sumber kebenaran."""
    import app.session as sm
    from app.config import get_settings

    sm.buang_pindai_menganggur(umur=0.0)
    monkeypatch.setattr(sm, "_CACHE_PINDAI_MIN", 1)
    src = buat_dataset(lingkungan["ruang"] / "rusak", 10, 5)

    def meledak(*a, **k):
        raise OSError("disk penuh")

    monkeypatch.setattr(sm, "tulis_cache_pindai", meledak)
    s = sm.Session("paul", get_settings())
    assert len(s.load(src)) == 10
    assert sm.tunggu_cache_pindai(), "utas latar tersangkut sesudah galat"
