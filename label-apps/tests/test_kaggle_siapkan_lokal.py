"""
Dataset disalin ke disk lokal dulu, dan penyiapan yang mustahil dihentikan awal.

KENAPA

/kaggle/input itu filesystem jaringan read-only, dan biayanya LATENSI per
berkas. Ultralytics memindai tiap gambar+label satu per satu dengan kolam utas
sebesar jumlah CPU (di Kaggle cuma 4), jadi pada dataset berisi ratusan ribu
berkas kecil pemindaiannya merangkak.

Terukur pada coca-cola L2 "logo-v1": 183.338 gambar latih dipindai 5,3
berkas/detik, baru 69% sesudah 6 jam 57 menit, epoch pertama tidak pernah
tercapai. Tiga percubaan menghabiskan 11 jam 31 menit kuota GPU untuk NOL
bobot, dengan GPU menganggur sepanjang waktu itu.

CARA UJI INI BEKERJA

`_salin_ke_lokal` hidup di dalam skrip yang dikirim ke kernel Kaggle, jadi ia
tidak bisa diimpor. Uji ini MENGAMBIL sumber fungsi itu dari skrip yang
benar-benar dihasilkan `skrip_latih`, lalu menjalankannya dengan dua jalur
mutlaknya diarahkan ke folder sementara. Yang diuji logikanya sendiri -- jalan
berkas, kolam utas, proyeksi, abort -- tanpa menyalinnya ke berkas uji, supaya
ia tidak bisa menyimpang dari yang dikirim ke Kaggle.
"""
import re
import shutil as _shutil
import time
from pathlib import Path

import pytest

from app.services import latih_kaggle as k


def _ambil_fungsi(nama: str, src: str) -> str:
    """Potong satu definisi fungsi tingkat-atas dari sumber skrip."""
    baris = src.splitlines()
    mulai = next(i for i, b in enumerate(baris) if b.startswith(f"def {nama}("))
    akhir = len(baris)
    for i in range(mulai + 1, len(baris)):
        b = baris[i]
        if b and not b[0].isspace():
            akhir = i
            break
    return "\n".join(baris[mulai:akhir])


def _muat(tmp_path: Path, copyfile=None):
    """Siapkan `_salin_ke_lokal` dengan /kaggle/* dialihkan ke tmp_path."""
    skrip = k.skrip_latih("detect", "yolo11n.pt", {"epochs": 1}, run="r",
                          batas_jam=11.0, resume=False, prog_id="")
    kode = _ambil_fungsi("_salin_ke_lokal", skrip)
    assert "ThreadPoolExecutor" in kode and "proyeksi" in kode, kode[:200]
    masuk = tmp_path / "input"
    kerja = tmp_path / "working"
    kerja.mkdir(parents=True, exist_ok=True)
    kode = (kode.replace('"/kaggle/input"', repr(str(masuk)))
                .replace('"/kaggle/working/ds-lokal"', repr(str(kerja / "ds-lokal")))
                .replace('"/kaggle/working"', repr(str(kerja))))
    import os as _os

    salin_satu = copyfile or _shutil.copyfile

    class _Sh:
        # Nama di ruas kanan tidak boleh sama dengan atribut kelasnya: di dalam
        # badan kelas, Python menganggapnya milik kelas itu, bukan lingkup luar.
        disk_usage = staticmethod(_shutil.disk_usage)
        copyfile = staticmethod(salin_satu)

    ruang = {"os": _os, "shutil": _Sh, "time": time, "print": lambda *a, **kw: None}
    exec(compile(kode, "<skrip-kernel>", "exec"), ruang)
    return ruang["_salin_ke_lokal"], masuk, kerja / "ds-lokal"


def _isi(akar: Path, n: int):
    for s in ("train/images", "train/labels"):
        (akar / s).mkdir(parents=True, exist_ok=True)
    (akar / "data.yaml").write_text("nc: 1\n")
    for i in range(n):
        (akar / "train/images" / f"g{i}.jpg").write_bytes(b"x" * 64)
        (akar / "train/labels" / f"g{i}.txt").write_text("0 .5 .5 .1 .1\n")


# ------------------------------------------------------------------
# menyalin
# ------------------------------------------------------------------

def test_semua_berkas_tersalin_dan_jalurnya_pindah(tmp_path):
    salin, masuk, tujuan = _muat(tmp_path)
    _isi(masuk, 40)
    hasil = salin(str(masuk), sisa_detik=3600)
    assert hasil == str(tujuan)
    asli = sorted(p.relative_to(masuk).as_posix() for p in masuk.rglob("*") if p.is_file())
    baru = sorted(p.relative_to(tujuan).as_posix() for p in tujuan.rglob("*") if p.is_file())
    assert asli == baru and len(asli) == 81          # 40 gbr + 40 label + yaml


def test_yang_sudah_di_disk_lokal_tidak_disalin_lagi(tmp_path):
    """Jalur hasil unzip sudah di /kaggle/working: jangan dikerjakan dua kali."""
    salin, masuk, tujuan = _muat(tmp_path)
    assert salin("/kaggle/working/ds", sisa_detik=1) == "/kaggle/working/ds"


def test_folder_kosong_tidak_bikin_jalur_palsu(tmp_path):
    salin, masuk, tujuan = _muat(tmp_path)
    masuk.mkdir(parents=True, exist_ok=True)
    assert salin(str(masuk), sisa_detik=10) == str(masuk)


# ------------------------------------------------------------------
# abort dini: dibandingkan dengan SISA JATAH, bukan angka karangan
# ------------------------------------------------------------------

def _lambat(detik):
    def copyfile(a, b):
        time.sleep(detik)
        _shutil.copyfile(a, b)
    return copyfile


def test_berhenti_awal_kalau_mustahil_sempat(tmp_path):
    """Yang penting bukan sekadar melempar, melainkan melempar SEBELUM
    menyalin semuanya. Itulah bedanya dengan membakar 7 jam."""
    salin, masuk, tujuan = _muat(tmp_path, copyfile=_lambat(0.004))
    _isi(masuk, 60)                                  # 121 berkas
    with pytest.raises(RuntimeError, match="Dihentikan sekarang"):
        salin(str(masuk), sisa_detik=0.001, utas=1, cicip=5)
    tersalin = sum(1 for p in tujuan.rglob("*") if p.is_file())
    assert tersalin < 121, f"{tersalin} berkas: terlanjur menyalin semuanya"


def test_penyiapan_lama_TIDAK_dihentikan_kalau_masih_sempat(tmp_path):
    """Peringatan user: dataset besar memang perlu waktu lama. Selama proyeksi
    masih muat di sisa jatah, ia harus diteruskan, berapa pun lamanya."""
    salin, masuk, tujuan = _muat(tmp_path, copyfile=_lambat(0.004))
    _isi(masuk, 60)
    hasil = salin(str(masuk), sisa_detik=3600, utas=1, cicip=5)
    assert hasil == str(tujuan)
    assert sum(1 for p in tujuan.rglob("*") if p.is_file()) == 121


def test_pesan_abort_menyebut_angka_yang_dipakai_memutuskan(tmp_path):
    """Keputusan yang tidak menyebut angkanya tidak bisa diperiksa orang."""
    salin, masuk, tujuan = _muat(tmp_path, copyfile=_lambat(0.004))
    _isi(masuk, 30)
    with pytest.raises(RuntimeError) as e:
        salin(str(masuk), sisa_detik=0.001, utas=1, cicip=5)
    p = str(e.value)
    assert "jam" in p and "berkas/detik" in p and "sisa jatah" in p


# ------------------------------------------------------------------
# jatah waktu dihitung sejak KERNEL menyala
# ------------------------------------------------------------------

def test_batas_training_dihitung_sejak_kernel_menyala():
    """Kaggle membunuh kernel terhitung sejak ia menyala, jadi menyiapkan
    dataset ikut memakan jatah. Kalau jam training dimulai ulang sesudah
    penyiapan, penghentian rapinya terlambat dan bobot akhir hilang."""
    skrip = k.skrip_latih("detect", "yolo11n.pt", {"epochs": 1}, run="r",
                          batas_jam=11.0, resume=False, prog_id="")
    assert "T_MULAI = time.time()" in skrip
    assert "t0 = T_MULAI" in skrip
    assert "t0 = time.time()" not in skrip, "jam training dimulai ulang lagi"
    # Sisa jatah yang dikirim ke penyiapan memang sisa, bukan jatah penuh.
    assert "_salin_ke_lokal(SRC, BATAS_DETIK - (time.time() - T_MULAI))" in skrip


# ------------------------------------------------------------------
# kedua jalur memakai penyiapan yang SAMA
# ------------------------------------------------------------------

def test_rfdetr_juga_menyiapkan_ke_disk_lokal():
    """RF-DETR dulu melatih langsung dari /kaggle/input juga. Dataset COCO
    punya satu berkas gambar per sampel persis seperti YOLO, jadi hambatan
    latensinya sama."""
    sk = k.skrip_rfdetr("nano", {"epochs": 1}, run="r", resume=False,
                        batas_jam=11.0, multigpu=False)
    assert "_salin_ke_lokal" in sk
    assert "DS = _salin_ke_lokal(DS, BATAS_DETIK - (time.time() - T_MULAI))" in sk
    assert "self._t0 = T_MULAI" in sk, "jam stop RF-DETR masih mulai saat fit"


def test_dua_jalur_memakai_sumber_penyiapan_yang_SAMA():
    """Disuntik dari satu konstanta, bukan disalin dua kali. Dua salinan akan
    menyimpang, dan yang satu diperbaiki sementara yang lain tidak."""
    y = k.skrip_latih("detect", "yolo11n.pt", {"epochs": 1}, run="r",
                      batas_jam=11.0, resume=False, prog_id="")
    r = k.skrip_rfdetr("nano", {"epochs": 1}, run="r", resume=False,
                       batas_jam=11.0, multigpu=False)
    fy = _ambil_fungsi("_salin_ke_lokal", y)
    fr = _ambil_fungsi("_salin_ke_lokal", r)
    assert fy == fr and fy.strip(), "sumber penyiapan kedua jalur berbeda"
    assert k._SNIPPET_SIAPKAN.count("def _salin_ke_lokal(") == 1


def test_tidak_ada_token_templat_yang_tertinggal():
    """Token yang lupa diganti akan jadi NameError di tengah kernel, sesudah
    jam GPU terpakai."""
    import re
    for sk in (k.skrip_latih("detect", "yolo11n.pt", {"epochs": 1}, run="r",
                             batas_jam=11.0, resume=False, prog_id=""),
               k.skrip_rfdetr("nano", {"epochs": 1}, run="r", resume=False,
                              batas_jam=11.0, multigpu=False)):
        sisa = [t for t in re.findall(r"__[A-Z_]{3,}__", sk)]
        assert not sisa, sisa
