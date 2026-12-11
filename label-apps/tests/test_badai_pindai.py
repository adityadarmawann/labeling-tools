"""Satu perubahan di disk tak boleh memicu satu pemindaian penuh PER SESI.

Kejadian nyata di prod, 10 Desember 2026 pukul 10:23 dan 10:25:

    10:23:49  GET /                 : 90.16 dtk
    10:23:49  GET /                 : 89.10 dtk
    10:23:49  GET /api/label-data   : 44.34 dtk
    10:23:49  GET /api/label-data   : 43.26 dtk
    10:23:49  POST /api/simpan      : 42.30 dtk
    10:25:23  GET /label            : 95.61 dtk
    10:25:23  GET /tugas/t90ace70a  : 95.79 dtk
    10:25:23  GET /                 : 94.00 dtk
    10:25:25  GET /                 : 97.80 dtk

Dua hal yang menentukan dalam potongan itu. Pertama, permintaan yang dimulai
pada detik yang berbeda SELESAI pada detik yang sama: mereka mengantre, bukan
bekerja. Kedua, yang mengantre milik projek yang berbeda-beda, jadi yang
tersumbat bukan satu projek melainkan seluruh aplikasi.

Sejak langkah 2, `Session.lock`, `items`, `cap`, dan `_sidik` dipegang BERSAMA
per projek (`PindaiProjek`). Itu memang yang menghemat memori. Tetapi
periksa_disk() dan segarkan() mengambil tanda tangan disk SEBELUM meminta
kunci, lalu memanggil load() SESUDAH mendapatkannya, tanpa memeriksa ulang
apakah orang di depan sudah memuat ulang persis isi yang sama. Akibatnya
delapan sesi di satu projek menghasilkan delapan pemindaian penuh berurutan,
masing-masing memegang kunci yang sama.

Harganya terukur di prod pada projek darma/coca-cola (29.907 gambar):

    baca cache pindai (48,2 MB .gz -> 154,5 MB pickle)   3,65 dtk
    tulis cache pindai                                   3,15 dtk

jadi sekali pemindaian ulang ~7 detik hanya untuk cachenya, sebelum menelusuri
disk dan membaca label. Delapan kali itu sudah melewati satu menit, dan karena
`asyncio.to_thread` hanya punya min(32, CPU+4) = 16 utas di mesin ini, utas
yang menunggu menghabiskan kolamnya sehingga projek LAIN pun ikut berhenti.
"""
from __future__ import annotations

import threading
import time

import cv2
import numpy as np

from conftest import buat_dataset

N_SESI = 8


def _sesi(lingkungan, n: int):
    from app.config import get_settings
    from app.session import Session
    st = get_settings()
    return [Session(f"paul{i}", st) for i in range(n)]


def test_satu_berkas_baru_memicu_satu_pemindaian_bukan_satu_per_sesi(
        lingkungan, monkeypatch):
    from app.services import scanner
    from app.session import buang_pindai_menganggur

    buang_pindai_menganggur(umur=0.0)
    src = buat_dataset(lingkungan["ruang"] / "badai", 12, 6)

    cacah = {"n": 0}
    asli = scanner.scan

    def dihitung(*a, **k):
        cacah["n"] += 1
        # Pemindaian nyata 8-15 dtk di projek prod; diperkecil supaya ujinya
        # cepat tetapi penumpukan antreannya tetap terjadi.
        time.sleep(0.2)
        return asli(*a, **k)

    monkeypatch.setattr(scanner, "scan", dihitung)

    sesi = _sesi(lingkungan, N_SESI)
    for s in sesi:
        s.load(src)
    cacah["n"] = 0

    # Satu gambar baru dari luar aplikasi: `cap` tak naik, jadi yang
    # menangkapnya hanya tanda tangan folder -- dan ia berubah untuk SEMUA
    # sesi sekaligus. Inilah bentuk kejadian di prod.
    cv2.imwrite(str(src / "dari-luar.jpg"), np.full((60, 80, 3), 9, np.uint8))

    mulai = time.monotonic()
    utas = [threading.Thread(target=s.periksa_disk) for s in sesi]
    for u in utas:
        u.start()
    for u in utas:
        u.join()
    lama = time.monotonic() - mulai

    # Semua sesi harus melihat gambar barunya.
    for s in sesi:
        assert len(s.items) == 13, f"{s.user} ketinggalan: {len(s.items)}"

    assert cacah["n"] == 1, (
        f"{cacah['n']} pemindaian penuh untuk SATU perubahan disk; "
        "penunggu di kunci bersama memindai ulang lagi alih-alih memakai "
        "hasil yang baru selesai")
    assert lama < N_SESI * 0.2, (
        f"{lama:.2f} dtk: antreannya berurutan, bukan satu kali kerja")


def test_cap_basi_tak_membuat_tiap_sesi_memuat_ulang(lingkungan, monkeypatch):
    """Jalur kedua dengan kesalahan yang sama: segarkan().

    `cap` diambil sebelum kunci diminta. Kalau riwayat perubahan tak bisa
    menjawab (`berubah_sejak` -> None), tiap sesi memanggil load() penuh
    sesudah menunggu, padahal sesi di depan sudah memuat ulang isi yang sama.
    """
    from app.services import scanner
    from app.session import buang_pindai_menganggur
    import app.session as sesi_mod

    buang_pindai_menganggur(umur=0.0)
    src = buat_dataset(lingkungan["ruang"] / "badai2", 12, 6)

    cacah = {"n": 0}
    asli = scanner.scan

    def dihitung(*a, **k):
        cacah["n"] += 1
        time.sleep(0.2)
        return asli(*a, **k)

    monkeypatch.setattr(scanner, "scan", dihitung)

    sesi = _sesi(lingkungan, N_SESI)
    for s in sesi:
        s.load(src)
    cacah["n"] = 0

    # Riwayat tak bisa menjawab: persis keadaan sesudah operasi borongan
    # (650 gambar masuk dataset) yang melampaui cincin riwayat.
    sesi_mod.tandai_berubah(src, src / "apa-saja.json")
    monkeypatch.setattr(sesi_mod, "berubah_sejak", lambda *a, **k: None)

    utas = [threading.Thread(target=s.segarkan) for s in sesi]
    for u in utas:
        u.start()
    for u in utas:
        u.join()

    assert cacah["n"] == 1, (
        f"{cacah['n']} pemindaian penuh dari segarkan() untuk satu perubahan")
