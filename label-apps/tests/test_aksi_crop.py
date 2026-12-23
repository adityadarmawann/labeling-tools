"""
Uji KOTAK POTONG per klip (crop) di labeler klip.

Kotaknya DICATAT, bukan langsung dipotongkan: `.klip.json` menyimpan
[x, y, w, h] dalam piksel video asli, dan pemotongan sungguhan baru terjadi
saat versi dibangun — atau saat orang menekan "Terapkan ke berkasnya sekarang",
yang menyalin aslinya ke `_asli/` lebih dulu.

Yang dijaga di sini:
  (a) penyimpanan menjepit angka dari peramban dan tahu cara menghapus kotak,
  (b) kotaknya sampai ke UI lewat muatan keterangan yang sama dengan label,
  (c) rutenya memakai penjaga RBAC yang sama dengan rute label (tak ada pintu
      belakang: orang yang tak boleh melabeli klip juga tak boleh memotongnya),
  (d) potongan `crop=` ffmpeg tak pernah keluar dari frame,
  (e) `_asli/` terhitung folder internal, jadi cadangannya tak terbaca sebagai
      data projek.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

from app.config import FOLDER_INTERNAL
from app.services import klip_olah, klip_tag
from tests.conftest import PW_PAUL, masuk
from tests.test_aksi_label import _buat_video_aksi, _klip

REL = "klip/b1/shoot_a_0001.mp4"


def _siap(klien, lingkungan, nama, kelas=("shoot", "pass")) -> Path:
    _buat_video_aksi(klien, nama, kelas=kelas)
    proj = lingkungan["ruang"] / nama
    _klip(proj, REL)
    return proj


# ============================================ simpanan: klip_tag.set_crop
def test_set_crop_menyimpan_dan_menghapus(tmp_path):
    klip_tag.set_crop(tmp_path, REL, (10, 20, 100, 80))
    assert klip_tag.baca(tmp_path)["klip"][REL]["crop"] == [10, 20, 100, 80]

    # None = hapus kotaknya. Catatan klipnya ikut lenyap kalau memang tak
    # menyimpan apa-apa lagi — bukan catatan kosong yang menumpuk.
    klip_tag.set_crop(tmp_path, REL, None)
    assert REL not in klip_tag.baca(tmp_path)["klip"]


def test_set_crop_tak_menyentuh_label_yang_sudah_ada(tmp_path):
    """Memotong bukan melabeli: labelnya harus selamat, dan sebaliknya."""
    klip_tag.set_label(tmp_path, REL, "shoot", batch="b1")
    klip_tag.set_crop(tmp_path, REL, (1, 2, 30, 40))
    rec = klip_tag.baca(tmp_path)["klip"][REL]
    assert rec["label"] == "shoot" and rec["batch"] == "b1"
    assert rec["crop"] == [1, 2, 30, 40]

    klip_tag.set_crop(tmp_path, REL, None)
    rec = klip_tag.baca(tmp_path)["klip"][REL]
    assert rec["label"] == "shoot", "menghapus kotak ikut menghapus label"
    assert "crop" not in rec


def test_set_crop_menjepit_angka_dari_peramban(tmp_path):
    """Angka negatif dan lebar nol datang dari peramban, bukan dari orang jahat
    saja: drag ke luar kanvas menghasilkannya sendiri."""
    klip_tag.set_crop(tmp_path, REL, (-5, -9, 40, 30))
    assert klip_tag.baca(tmp_path)["klip"][REL]["crop"] == [0, 0, 40, 30]

    # Lebar/tinggi nol bukan kotak, jadi sama dengan menghapus.
    klip_tag.set_crop(tmp_path, REL, (0, 0, 0, 30))
    assert "crop" not in (klip_tag.baca(tmp_path)["klip"].get(REL) or {})

    assert klip_tag.set_crop(tmp_path, REL, ("a", "b", "c", "d"))["ok"] is False


# ======================================================= potongan ffmpeg
def test_vf_crop_tak_pernah_keluar_frame():
    """Dimensi ganjil dibulatkan KE BAWAH.

    Ke atas berarti kotak yang pas menyentuh tepi frame bertambah satu piksel
    dan keluar dari gambar; ffmpeg baru menolaknya di tengah pembangunan versi,
    jauh dari orang yang menggambar kotaknya."""
    assert klip_olah.vf_crop([3, 5, 101, 51]) == "crop=100:50:3:5"
    assert klip_olah.vf_crop([0, 0, 640, 480]) == "crop=640:480:0:0"
    # Tak ada kotak = tak ada potongan sama sekali (bukan crop=0:0).
    assert klip_olah.vf_crop(None) == ""
    assert klip_olah.vf_crop([0, 0, 0, 10]) == ""
    assert klip_olah.vf_crop(["x", 0, 10, 10]) == ""


def test_asli_terhitung_folder_internal():
    """Cadangan "Terapkan potong" ADA di dalam projek tapi bukan datanya.

    Tanpa ini, setiap klip yang dipotong terbaca dua kali: sekali sebagai klip
    dan sekali sebagai cadangannya."""
    from app.config import ASLI_KLIP
    assert ASLI_KLIP in FOLDER_INTERNAL


# ============================================== rute POST /api/aksi/crop
def test_rute_crop_menyimpan_lalu_muncul_di_keterangan(klien, lingkungan):
    masuk(klien, "paul", PW_PAUL)
    proj = _siap(klien, lingkungan, "crop-simpan")

    r = klien.post(f"/api/aksi/crop?ds=crop-simpan&klip={quote(REL)}"
                   "&x=12&y=8&w=200&h=150")
    assert r.status_code == 200 and r.json()["ok"], r.text[:200]
    assert klip_tag.baca(proj)["klip"][REL]["crop"] == [12, 8, 200, 150]

    # Labeler membaca kotaknya lewat muatan yang sama dengan labelnya, jadi
    # satu permintaan cukup untuk menggambar ulang kotak saat klip dibuka.
    ket = klien.get("/api/aksi/keterangan?ds=crop-simpan&per=6").json()
    satu = [k for k in ket["klips"] if k["rel"] == REL][0]
    assert satu["crop"] == [12, 8, 200, 150]

    r = klien.post(f"/api/aksi/crop?ds=crop-simpan&klip={quote(REL)}&hapus=1")
    assert r.json()["ok"]
    ket = klien.get("/api/aksi/keterangan?ds=crop-simpan&per=6").json()
    assert [k for k in ket["klips"] if k["rel"] == REL][0]["crop"] is None


def test_rute_crop_menolak_klip_asing(klien, lingkungan):
    """Nama klip datang dari URL; ia tak boleh menunjuk ke luar projek."""
    masuk(klien, "paul", PW_PAUL)
    _siap(klien, lingkungan, "crop-asing")
    for jahat in ("../../etc/passwd", "klip/tak/ada.mp4"):
        r = klien.post(f"/api/aksi/crop?ds=crop-asing&klip={quote(jahat)}"
                       "&x=0&y=0&w=10&h=10")
        assert r.status_code != 200 or not r.json().get("ok"), jahat


def test_terapkan_crop_tanpa_kotak_ditolak_dengan_kalimat(klien, lingkungan):
    """Menekan Terapkan tanpa kotak tak boleh menyentuh berkas apa pun."""
    masuk(klien, "paul", PW_PAUL)
    proj = _siap(klien, lingkungan, "crop-terap-kosong")
    r = klien.post(f"/api/aksi/crop/terapkan?ds=crop-terap-kosong"
                   f"&klip={quote(REL)}")
    assert r.status_code == 200 and r.json()["ok"] is False
    assert "kotak" in r.json()["error"]
    assert not (proj / "_asli").exists(), "cadangan dibuat tanpa ada yang dipotong"


# ============================================== pembangun versi memakainya
def test_build_versi_memotong_sebelum_letterbox(tmp_path, monkeypatch):
    """Urutan vf penting: yang di-letterbox ke WxH harus BAGIAN yang dipilih.

    Kalau crop dikenakan sesudah skala, yang masuk dataset adalah potongan dari
    gambar yang sudah diperkecil — bukan yang dilihat pelabel."""
    jejak = {}

    def _palsu(cmd, timeout=120):
        jejak["vf"] = cmd[cmd.index("-vf") + 1]
        Path(cmd[-1]).write_bytes(b"x")
        return True

    monkeypatch.setattr(klip_olah, "_jalankan", _palsu)
    ob = klip_olah.Pekerjaan.__new__(klip_olah.Pekerjaan)
    ob.W, ob.H, ob.fps = 224, 224, 15
    ob.ffmpeg, ob.enc, ob.opts = "ffmpeg", "libx264", []
    src, dst = tmp_path / "a.mp4", tmp_path / "b.mp4"
    src.write_bytes(b"x")

    assert ob._standar(src, dst, [10, 20, 100, 80])
    vf = jejak["vf"]
    assert vf.startswith("crop=100:80:10:20,"), vf
    assert "scale=" in vf.split(",", 1)[1], "letterbox hilang gara-gara crop"

    assert ob._standar(src, dst, None)
    assert "crop=" not in jejak["vf"], "klip tanpa kotak ikut dipotong"


# ============================================ poster kisi ikut terpotong
def _poster_cmd(monkeypatch, tmp_path, crop):
    """Jalankan klip.poster dengan ffmpeg palsu; kembalikan perintahnya."""
    from app.services import klip
    jejak = {}

    def _run(cmd, **kw):
        jejak["cmd"] = cmd
        Path(cmd[-1]).write_bytes(b"\xff\xd8\xff")      # JPEG tiruan
        class R:
            returncode = 0
        return R()

    monkeypatch.setattr(klip, "detect_ffmpeg",
                        lambda: ("ffmpeg", "ffprobe", "libx264", []))
    monkeypatch.setattr(klip.subprocess, "run", _run)
    src = tmp_path / "a.mp4"
    src.write_bytes(b"x")
    out = klip.poster(src, tmp_path / "cache", 240, 0.0, crop)
    return jejak["cmd"], out


def test_poster_memotong_sebelum_mengecilkan(monkeypatch, tmp_path):
    """Kartu kisi harus menampilkan bagian yang BENAR-BENAR masuk dataset.

    Urutannya penting dengan alasan yang sama seperti di pembangun versi:
    memotong SESUDAH diperkecil memotong gambar yang sudah bukan ukuran
    aslinya, jadi kotak piksel-video tidak lagi menunjuk bagian yang sama."""
    cmd, out = _poster_cmd(monkeypatch, tmp_path, [10, 20, 100, 80])
    vf = cmd[cmd.index("-vf") + 1]
    assert vf.startswith("crop=100:80:10:20,"), vf
    assert "scale=240" in vf
    assert out and out.is_file()


def test_poster_tanpa_kotak_tak_dipotong(monkeypatch, tmp_path):
    cmd, _ = _poster_cmd(monkeypatch, tmp_path, None)
    assert "crop=" not in cmd[cmd.index("-vf") + 1]


def test_poster_dua_kotak_dua_berkas_cache(monkeypatch, tmp_path):
    """Kotaknya ikut kunci cache.

    Tanpa ini, klip yang kotaknya diubah tetap memakai poster lama selamanya
    (nama berkasnya sama), dan kisi menampilkan potongan yang sudah tak
    berlaku -- gejala yang mustahil ditelusuri ke caching."""
    _, a = _poster_cmd(monkeypatch, tmp_path, [0, 0, 100, 80])
    _, b = _poster_cmd(monkeypatch, tmp_path, [0, 0, 50, 40])
    _, c = _poster_cmd(monkeypatch, tmp_path, None)
    assert a.name != b.name != c.name and a.name != c.name
