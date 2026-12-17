"""
Penanda "sedang menulis cache" tidak boleh tersangkut menyala.

MASALAHNYA, dan ini sudah terjadi di produksi. Penulisan cache pindai
dititipkan ke satu utas latar, dan projek yang sedang ditulis ditandai di
`_sedang_tulis` supaya titipan berikutnya tidak menumpuk antrean. Penanda itu
dulu hanya dilepas kalau tak ada titipan tertunda, dengan anggapan utas yang
sama masih akan mengerjakannya.

Anggapan itu benar saat utasnya keluar normal, dan SALAH saat ia keluar karena
galat: utasnya pergi, penandanya tertinggal menyala, dan sejak itu setiap
`jadwalkan_cache_pindai()` untuk projek itu berhenti di
`if kunci in _sedang_tulis: return`. Cache projek itu tidak pernah ditulis lagi
seumur hidup proses.

Akibatnya terukur di prod 17 Desember 2026: dua berkas `.tmp` tertinggal
terpotong (72 KB dan 2,0 MB), dan membuka projek memakan 48,89 detik SETIAP
KALI karena 32.105 berkas dipindai ulang dari nol. py-spy memperlihatkan
utas "cache-pindai_0" hidup tetapi MENGANGGUR, yang membuktikan antreannya
memang kosong sementara penandanya masih menyala.
"""
from __future__ import annotations

import pytest

from app import session as S


@pytest.fixture
def bersih():
    """Keadaan global modul dikembalikan, supaya tes lain tak terpengaruh."""
    tertunda = dict(S._tertunda_cache)
    sedang = set(S._sedang_tulis)
    kolam = S._kolam_tulis_cache
    S._tertunda_cache.clear()
    S._sedang_tulis.clear()
    yield
    S._tertunda_cache.clear()
    S._tertunda_cache.update(tertunda)
    S._sedang_tulis.clear()
    S._sedang_tulis.update(sedang)
    S._kolam_tulis_cache = kolam


class KolamPalsu:
    """Pengganti ThreadPoolExecutor yang hanya mencatat apa yang disulut."""

    def __init__(self):
        self.disubmit = []

    def submit(self, fn, kunci):
        self.disubmit.append(kunci)


def _titipan():
    return (None, "/tmp/projek-uji", [], {}, None, None)


def test_penanda_dilepas_saat_tak_ada_titipan(monkeypatch, bersih):
    """Jalur normal: selesai menulis, antrean kosong, penanda dilepas."""
    kunci = "/tmp/projek-uji"
    monkeypatch.setattr(S, "tulis_cache_pindai", lambda *a, **k: None)
    S._tertunda_cache[kunci] = _titipan()
    S._sedang_tulis.add(kunci)

    S._kerjakan_tulis_cache(kunci)

    assert kunci not in S._sedang_tulis, \
        "penanda harus lepas supaya penulisan berikutnya bisa dijadwalkan"


def test_penanda_tak_tersangkut_saat_penulis_mati(monkeypatch, bersih):
    """INTI UJI INI. Penulis mati oleh galat yang tak tertangkap, SEMENTARA
    ada titipan baru. Dulu penandanya tertinggal menyala dan projek itu tak
    pernah di-cache lagi."""
    kunci = "/tmp/projek-uji"
    kolam = KolamPalsu()
    monkeypatch.setattr(S, "_kolam_tulis_cache", kolam)

    def mati(*a, **k):
        # Titipan baru datang saat penulisan sedang berlangsung. Inilah
        # keadaan yang membuat `finally` lama menolak melepas penandanya.
        S._tertunda_cache[kunci] = _titipan()
        raise KeyboardInterrupt("penulis mati di tengah jalan")

    monkeypatch.setattr(S, "tulis_cache_pindai", mati)
    S._tertunda_cache[kunci] = _titipan()
    S._sedang_tulis.add(kunci)

    with pytest.raises(KeyboardInterrupt):
        S._kerjakan_tulis_cache(kunci)

    # Pekerjaannya TIDAK boleh hilang diam-diam: utasnya disulut ulang.
    assert kolam.disubmit == [kunci], \
        "titipan yang tertunda harus disulut ulang, bukan ditinggalkan"


def test_penanda_dilepas_kalau_menyulut_ulang_gagal(monkeypatch, bersih):
    """Kolam yang rusak tidak boleh membuat ulang macet yang sama."""
    kunci = "/tmp/projek-uji"

    class KolamRusak:
        def submit(self, fn, k):
            raise RuntimeError("kolam sudah ditutup")

    monkeypatch.setattr(S, "_kolam_tulis_cache", KolamRusak())

    def mati(*a, **k):
        S._tertunda_cache[kunci] = _titipan()
        raise KeyboardInterrupt("penulis mati")

    monkeypatch.setattr(S, "tulis_cache_pindai", mati)
    S._tertunda_cache[kunci] = _titipan()
    S._sedang_tulis.add(kunci)

    with pytest.raises(KeyboardInterrupt):
        S._kerjakan_tulis_cache(kunci)

    assert kunci not in S._sedang_tulis, \
        "kalau tak bisa disulut ulang, penandanya WAJIB lepas"
