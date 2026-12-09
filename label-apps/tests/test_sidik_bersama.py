"""Tanda tangan folder tak perlu dihitung ulang tiga kali per detik.

Terukur di prod 1 Desember 2026, projek darma/coca-cola (24.827 gambar,
44.679 berkas):

    satu penelusuran          110 ms
    GET /api/label-data       2.058 kali dalam 10 menit = 3,4 per detik

Sebagian besar bukan orang yang menekan panah. Itu extension yang melabeli
satu batch lewat API: ia memuat label-data tiap gambar, menyimpannya, lalu
memuat gambar berikutnya. Simpanannya sendiri menaikkan penanda perubahan,
sehingga pemuatan berikutnya selalu menelusuri ulang seluruh folder. Sekitar
37% satu inti habis menjawab pertanyaan yang jawabannya belum berubah, dan
ongkos itu ikut ditanggung orang yang melabeli manual di projek yang sama.

Yang dibagikan HANYA tanda tangan milik segarkan(). periksa_disk() tetap
menelusuri tepat pada detik itu, sebab dialah satu-satunya yang menangkap
berkas yang ditulis DI LUAR aplikasi, dan jaminan itu tidak boleh ditawar.
"""
from __future__ import annotations

import inspect
import time

from app import session as sesi


def _projek(tmp_path):
    d = tmp_path / "p"
    d.mkdir()
    (d / "a.jpg").write_bytes(b"x")
    return d


def test_dipakai_bersama_dalam_jendela_pendek(tmp_path, monkeypatch):
    d = _projek(tmp_path)
    sesi._sidik_memo.clear()
    n = []
    asli = sesi.sidik_disk
    monkeypatch.setattr(sesi, "sidik_disk", lambda s: n.append(1) or asli(s))
    a = sesi.sidik_disk_segar(d)
    b = sesi.sidik_disk_segar(d)
    c = sesi.sidik_disk_segar(d)
    assert a == b == c
    assert len(n) == 1, "folder ditelusuri lebih dari sekali dalam satu jendela"


def test_dihitung_lagi_sesudah_jendelanya_lewat(tmp_path, monkeypatch):
    d = _projek(tmp_path)
    sesi._sidik_memo.clear()
    n = []
    asli = sesi.sidik_disk
    monkeypatch.setattr(sesi, "sidik_disk", lambda s: n.append(1) or asli(s))
    sesi.sidik_disk_segar(d, umur=0.0)
    sesi.sidik_disk_segar(d, umur=0.0)
    assert len(n) == 2


def test_jawabannya_boleh_lebih_tua_tak_boleh_lebih_baru(tmp_path):
    """Arah kesalahannya disengaja, dan sama dengan alasan segarkan()
    mengambil tanda tangan SEBELUM memproses perubahan: yang lebih tua paling
    banter memicu satu pemindaian berlebih, yang lebih baru membuat perubahan
    dianggap sudah tercakup padahal belum."""
    d = _projek(tmp_path)
    sesi._sidik_memo.clear()
    lama = sesi.sidik_disk_segar(d)
    time.sleep(0.01)
    (d / "b.jpg").write_bytes(b"yy")
    assert sesi.sidik_disk_segar(d) == lama          # di dalam jendela
    assert sesi.sidik_disk_segar(d, umur=0.0) != lama  # di luar jendela


def test_periksa_disk_tak_ikut_berbagi():
    """Inti jaminannya. periksa_disk menangkap berkas yang ditulis proses
    lain -- frame ekstraksi, AnyLabeling desktop, rsync -- dan papan Anotasi
    bergantung padanya untuk tidak tampak kosong. Lihat
    test_video_unggah.test_papan_tangkap_frame_ditulis_langsung_ke_disk."""
    src = inspect.getsource(sesi.Session.periksa_disk)
    assert "sidik_disk(self.src)" in src
    assert "sidik_disk_segar" not in src


def test_pemindaian_penuh_memakai_tanda_tangan_tepat():
    """Pemindaian memakainya sebagai KUNCI cache pindai, jadi ia harus
    menggambarkan folder saat dipindai, bukan sedetik sebelumnya.

    Badannya pindah dari load() ke _muat_sungguhan() saat pemindaian
    dijadikan satu-utas (lihat test_pindai_bersama); yang diuji tetap jalur
    yang benar-benar memindai.
    """
    src = inspect.getsource(sesi.Session._muat_sungguhan)
    assert "sidik_disk(self.src)" in src
    assert "sidik_disk_segar" not in src
    # Dan load() sendiri tak boleh menyelinap memakai yang dipakai bersama.
    assert "sidik_disk_segar" not in inspect.getsource(sesi.Session.load)


def test_segarkan_yang_berbagi():
    src = inspect.getsource(sesi.Session.segarkan)
    assert "sidik_disk_segar(self.src)" in src
