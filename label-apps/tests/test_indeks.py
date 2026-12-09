"""Indeks metadata projek: faktanya disimpan, bukan diturunkan ulang.

Membuka projek kini menelusuri folder lalu membaca tiap berkas anotasi.
Diukur di prod 9 Desember 2026, darma/coca-cola (29.907 gambar):

    buka projek      13,67 dtk, dan daftarnya 866 MB di memori
    bangun indeks     0,49 dtk, berkasnya 5,7 MB di disk
    hitung ringkasan 18,1 ms dari daftar di memori, 2,5 ms dari indeks

Ongkos cara lama tumbuh LURUS dengan jumlah gambar, dan tak ada jumlah RAM
atau GPU yang mengubah sifat itu: yang dikerjakan syscall dan baca berkas.

TAHAP INI HANYA MENULIS. Indeksnya belum dibaca satu halaman pun. Yang
diuji di sini satu hal: ia menghasilkan angka yang SAMA PERSIS dengan
pemindai, supaya tahap berikutnya boleh bersandar padanya.
"""
from __future__ import annotations

import sqlite3

import pytest

from app.services import indeks, scanner


@pytest.fixture
def projek(tmp_path):
    """Projek berisi gambar sungguhan, plus ruang unggahan di sebelahnya."""
    from conftest import buat_dataset
    ruang = tmp_path / "ruang"
    ruang.mkdir()
    d = ruang / "p"
    buat_dataset(d, 6, 4)                 # 6 gambar, 4 berlabel
    return ruang, d


def _pindai(d):
    items, _ = scanner.scan(d)
    return items


# ------------------------------------------------------------ letak berkas

def test_indeks_di_luar_folder_projek(projek):
    """Bukan selera, melainkan syarat.

    sidik_disk menghitung jumlah berkas, mtime terbaru, dan total byte folder
    projek untuk memutuskan apakah cache pindai masih sah. Indeks yang
    disimpan DI DALAM projek mengubah ketiganya tiap kali ditulis, sehingga
    projeknya tampak berubah terus, cachenya ditolak terus, dan pemindaian
    penuh terjadi setiap kali -- persis yang hendak dihapus.
    """
    ruang, d = projek
    p = indeks.berkas(ruang, d)
    indeks.tulis(ruang, d, _pindai(d))
    assert p.exists()
    assert d not in p.parents, f"indeks mendarat di dalam projek: {p}"
    assert p.parent.name == "_scan-cache"


def test_menulis_indeks_tak_mengubah_tanda_tangan_projek(projek):
    """Buktinya langsung, bukan lewat letak berkasnya saja."""
    from app.session import sidik_disk
    ruang, d = projek
    sebelum = sidik_disk(d)
    indeks.tulis(ruang, d, _pindai(d))
    assert sidik_disk(d) == sebelum


# ------------------------------------------------------------ kesetiaan isi

def test_angkanya_sama_persis_dengan_pemindai(projek):
    """Syarat supaya tahap berikutnya boleh bersandar padanya."""
    ruang, d = projek
    items = _pindai(d)
    indeks.tulis(ruang, d, items)

    dari_indeks = indeks.ringkas(ruang, d)
    dari_pindai = {
        "n": len(items),
        "belum": sum(1 for it in items if scanner.severity(it) == "stop"),
        "dicek": sum(1 for it in items if it.get("perlu_dicek")),
        "objek": sum(len(it.get("shapes") or []) for it in items),
    }
    assert dari_indeks == dari_pindai


def test_jalur_disimpan_relatif_bukan_mutlak(projek):
    """Projek bisa dipindah atau di-rsync ke mesin lain; jalur mutlak membuat
    indeksnya ikut basi tanpa ada yang bisa menjelaskan kenapa."""
    ruang, d = projek
    indeks.tulis(ruang, d, _pindai(d))
    k = sqlite3.connect(indeks.berkas(ruang, d))
    try:
        jalur = [r[0] for r in k.execute("SELECT jalur FROM gambar")]
    finally:
        k.close()
    assert jalur, "indeksnya kosong"
    for j in jalur:
        assert not j.startswith("/"), j
        assert str(d) not in j, j


def test_kelas_tiap_gambar_tercatat(projek):
    ruang, d = projek
    items = _pindai(d)
    indeks.tulis(ruang, d, items)
    k = sqlite3.connect(indeks.berkas(ruang, d))
    try:
        baris = dict(k.execute("SELECT jalur, kelas FROM gambar"))
    finally:
        k.close()
    for it in items:
        harap = sorted({str(s.get("label") or "")
                        for s in (it.get("shapes") or [])} - {""})
        assert baris[it["img"].name] == "\n".join(harap)


# ------------------------------------------------------------ perilaku tulis

def test_menulis_ulang_mengganti_bukan_menggandakan(projek):
    ruang, d = projek
    items = _pindai(d)
    assert indeks.tulis(ruang, d, items) == len(items)
    assert indeks.tulis(ruang, d, items) == len(items)
    assert indeks.ringkas(ruang, d)["n"] == len(items)


def test_versi_beda_dibangun_ulang_bukan_dibaca_salah(projek):
    ruang, d = projek
    indeks.tulis(ruang, d, _pindai(d))
    k = sqlite3.connect(indeks.berkas(ruang, d))
    with k:
        k.execute("UPDATE meta SET nilai='0' WHERE kunci='versi'")
    k.close()
    # Membukanya lagi harus membuang isi lama, bukan memakainya.
    assert indeks.ringkas(ruang, d)["n"] == 0


def test_wal_supaya_pembaca_tak_memblokir_penulis(projek):
    """Satu orang menyimpan anotasi tak boleh menghentikan sembilan orang
    yang sedang menggulir grid."""
    ruang, d = projek
    k = indeks.buka(ruang, d)
    try:
        assert k.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    finally:
        k.close()


def test_tanda_tangan_folder_ikut_disimpan(projek):
    """Dipakai tahap berikutnya untuk tahu apakah indeksnya masih sepadan
    dengan isi disk."""
    ruang, d = projek
    from app.session import sidik_disk
    sig = sidik_disk(d)
    indeks.tulis(ruang, d, _pindai(d), sidik=sig)
    assert indeks.sidik_tersimpan(ruang, d) == tuple(sig)
