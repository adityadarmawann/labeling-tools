"""
Log remote ditarik per BYTE BARU, bukan disalin utuh tiap 15 detik.

KEJADIANNYA

sirsak-general-v17, 23-27 Desember 2026. train.log di clvision tumbuh sampai
217 MB, dan poller menariknya dengan `rsync` tiap POLL (15 detik). Algoritma
delta rsync membaca berkasnya PENUH di kedua sisi untuk menghitung checksum
blok, jadi selama empat hari log itu dibaca ulang sekitar 23.000 kali: dalam
hitungan kasar 2,5 TB pembacaan disk di mesin yang sedang training, dan
sebanyak itu pula di mesin ini.

Bukan cuma boros. Pembacaan sebanyak itu mengusir cache halaman di mesin
remote, dan rekaman kesehatan menunjukkan 31,25 juta major page fault selama
run itu, yang memperlambatnya 13 kali sebelum mati.

YANG DIUJI DI SINI

Perintah shell-nya dijalankan SUNGGUHAN lewat /bin/sh atas berkas yang
benar-benar bertumbuh, bukan ditiru. Yang dijaga: salinan lokalnya tetap
BYTE-PER-BYTE sama dengan sumbernya (log ultralytics memuat kode kendali
kursor dan huruf kotak UTF-8, dan satu urutan multi-byte yang terpotong di
batas pengambilan cukup untuk merusak seluruh offset sesudahnya), dan tak
satu byte lama pun ditarik dua kali.
"""
import os
import pathlib
import subprocess
import time

import pytest

from app.services import latih_server as ls

# Potongan log ultralytics yang sebenarnya: kode kendali kursor (\x1b[K),
# pembaruan bilah dalam satu baris (\r), dan huruf kotak UTF-8 tiga byte.
BARIS = ("\x1b[K      1/400      4.92G      1.001      0.900      640: "
         "  6% \u2579\u2500\u2500\u2500\u2500 1105/16543 2.0it/s 9:18<2:09:21\r").encode()


@pytest.fixture()
def remote(tmp_path):
    """Folder 'remote' berisi train.log, dengan pelari yang menjalankan
    perintahnya lewat shell sungguhan."""
    rroot = tmp_path / "rrun"
    rroot.mkdir()
    dl = tmp_path / "L1"
    dl.mkdir()
    log = rroot / "train.log"
    panggil = []

    def pelari(key, host, cmd, timeout=180):
        import subprocess
        panggil.append(cmd)
        r = subprocess.run(["/bin/sh", "-c", cmd], capture_output=True,
                           timeout=60)
        return r.returncode == 0, r.stdout

    return rroot, dl, log, pelari, panggil


def _tarik(monkeypatch, remote, mulai):
    rroot, dl, _log, pelari, _p = remote
    monkeypatch.setattr(ls, "_ssh_byte", pelari)
    return ls._tarik_log("k", "u@h", str(rroot), dl, mulai)


# ------------------------------------------------------- perintahnya aman
def test_perintah_log_hanya_membaca():
    """Perintah ini dikirim ke mesin yang sedang training berhari-hari."""
    c = ls._perintah_log("~/annotate-train/L4-6dcc79", 0)
    for kata in (" rm ", "rm -", "truncate", "kill ", "mv ", "dd ", "tee ",
                 "chmod", ">>"):
        assert kata not in c, f"perintah tarik log memuat {kata!r}"
    # Satu-satunya ">" yang boleh ada: pengalihan galat stat ke /dev/null.
    assert c.count(">") == c.count("2>/dev/null")


def test_poll_tidak_lagi_rsync_log_utuh():
    """Penjaga regresi: kembalinya satu baris rsync ini menghidupkan lagi 2,5
    TB pembacaan disk di mesin yang sedang training."""
    src = pathlib.Path(ls.__file__).read_text()
    assert 'f"{host}:{rroot}/train.log"' not in src
    assert "_tarik_log(key, host, rroot, dl, log_off)" in src


def test_ssh_byte_tidak_pernah_mendekode_keluarannya(monkeypatch):
    """Seluruh uji lain memalsukan _ssh_byte, jadi tanpa uji ini badannya
    sendiri tak pernah dijalankan sekali pun.

    Kalau ia dibiarkan mendekode jadi teks, satu urutan multi-byte yang
    terpotong di batas pengambilan diganti U+FFFD, panjang bytenya berubah, dan
    seluruh offset sesudahnya meleset tanpa pernah pulih.
    """
    dipakai = {}

    def palsu(argv, **kw):
        dipakai.update(kw)
        return subprocess.CompletedProcess(argv, 0, b"\xff\xfe mentah", b"")
    monkeypatch.setattr(ls.subprocess, "run", palsu)
    ok, out = ls._ssh_byte("k", "u@h", "x")
    assert ok is True
    assert isinstance(out, bytes) and out == b"\xff\xfe mentah"
    assert not dipakai.get("text"), "keluaran log didekode jadi teks"
    assert "errors" not in dipakai and "encoding" not in dipakai


def test_ssh_byte_menelan_galatnya_sendiri(monkeypatch):
    monkeypatch.setattr(ls.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("putus")))
    assert ls._ssh_byte("k", "u@h", "x") == (False, b"")


# -------------------------------------------------- menumpuk apa adanya
def test_salinan_lokal_byte_per_byte_sama_dengan_sumbernya(monkeypatch, remote):
    """Log tumbuh tiga kali; salinannya harus identik, bukan sekadar mirip."""
    _rroot, dl, log, _pel, _p = remote
    log.write_bytes(BARIS)
    off = _tarik(monkeypatch, remote, -1)
    assert (dl / "remote.log").read_bytes() == log.read_bytes()
    for tambah in (BARIS * 3, BARIS * 7):
        with log.open("ab") as f:
            f.write(tambah)
        off = _tarik(monkeypatch, remote, off)
        assert (dl / "remote.log").read_bytes() == log.read_bytes()
    assert off == log.stat().st_size


def test_huruf_multibyte_yang_terpotong_tidak_merusak_offset(monkeypatch, remote):
    """Huruf kotak UTF-8 tiga byte sengaja dibelah oleh batas pengambilan.

    Kalau bytenya sempat didekode jadi teks, byte yang terbelah diganti U+FFFD,
    panjangnya berubah, dan seluruh offset sesudahnya meleset tanpa pernah
    pulih.
    """
    _rroot, dl, log, _pel, _p = remote
    huruf = "\u2500".encode()                          # 3 byte
    assert len(huruf) == 3
    log.write_bytes(b"awal" + huruf[:1])               # berhenti di tengah huruf
    off = _tarik(monkeypatch, remote, -1)
    with log.open("ab") as f:
        f.write(huruf[1:] + b"lanjut")
    off = _tarik(monkeypatch, remote, off)
    assert (dl / "remote.log").read_bytes() == log.read_bytes()
    assert b"awal" + huruf + b"lanjut" == log.read_bytes()


def test_tak_satu_byte_lama_pun_ditarik_dua_kali(monkeypatch, remote):
    """Inti perbaikannya. Yang dihitung di sini muatan yang BENAR-BENAR
    dipindahkan, bukan niat penulisnya."""
    _rroot, dl, log, pelari, _p = remote
    dipindah = []

    def hitung(key, host, cmd, timeout=180):
        ok, out = pelari(key, host, cmd, timeout)
        # Dua baris kepala (UKURAN, AWAL) tidak dihitung sebagai muatan.
        dipindah.append(max(0, len(out) - len(b"".join(out.split(b"\n", 2)[:2])) - 2))
        return ok, out
    monkeypatch.setattr(ls, "_ssh_byte", hitung)

    log.write_bytes(BARIS * 100)
    off = ls._tarik_log("k", "u@h", str(_rroot), dl, -1)
    awal = log.stat().st_size
    for _ in range(20):                                # 20 poll tanpa pertumbuhan
        off = ls._tarik_log("k", "u@h", str(_rroot), dl, off)
    with log.open("ab") as f:
        f.write(BARIS)
    off = ls._tarik_log("k", "u@h", str(_rroot), dl, off)

    assert (dl / "remote.log").read_bytes() == log.read_bytes()
    # Yang dipindahkan: isi awal sekali, lalu HANYA satu baris baru.
    assert sum(dipindah) == awal + len(BARIS), dipindah
    assert sum(dipindah[1:21]) == 0, "poll tanpa pertumbuhan tetap memindahkan byte"


def test_menyambung_run_lama_hanya_mengambil_ekornya(monkeypatch, remote):
    """Saat MENYAMBUNG, log remote bisa sudah ratusan MB. Menariknya utuh ke
    memori proses ini sama buruknya dengan rsync yang digantikan."""
    _rroot, dl, log, _pel, _p = remote
    besar = b"x" * (ls.LOG_EKOR_AWAL + 5000)
    log.write_bytes(besar)
    off = _tarik(monkeypatch, remote, -1)
    salinan = (dl / "remote.log").read_bytes()
    assert len(salinan) == ls.LOG_EKOR_AWAL
    assert off == log.stat().st_size
    # Yang datang sesudahnya harus menyambung MULUS, bukan menimpa atau bolong.
    with log.open("ab") as f:
        f.write(b"EKOR-BARU")
    off = _tarik(monkeypatch, remote, off)
    assert (dl / "remote.log").read_bytes() == salinan + b"EKOR-BARU"


# ------------------------------------------------------ keadaan tak biasa
def test_log_remote_yang_mengecil_memulai_salinannya_dari_awal(monkeypatch, remote):
    """train.log yang dibuat ulang (run diluncurkan lagi di folder yang sama)
    membuat offset lama tak berlaku. Menempelkan byte baru ke salinan lama akan
    menghasilkan log yang tak pernah ada."""
    _rroot, dl, log, _pel, _p = remote
    log.write_bytes(b"run lama yang panjang sekali")
    off = _tarik(monkeypatch, remote, -1)
    log.write_bytes(b"run baru")                       # lebih pendek
    off = _tarik(monkeypatch, remote, off)
    assert off == -1
    assert (dl / "remote.log").read_bytes() == b""
    off = _tarik(monkeypatch, remote, off)             # poll berikutnya
    assert (dl / "remote.log").read_bytes() == b"run baru"


def test_gangguan_ssh_tidak_mengubah_apa_pun(monkeypatch, remote):
    """Satu kedipan jaringan tidak boleh merusak salinan yang sudah ada, sebab
    sesudah folder remote dihapus salinan inilah satu-satunya yang tersisa."""
    _rroot, dl, log, _pel, _p = remote
    log.write_bytes(BARIS)
    off = _tarik(monkeypatch, remote, -1)
    sebelum = (dl / "remote.log").read_bytes()
    monkeypatch.setattr(ls, "_ssh_byte", lambda *a, **k: (False, b""))
    assert ls._tarik_log("k", "u@h", str(_rroot), dl, off) == off
    assert (dl / "remote.log").read_bytes() == sebelum


def test_jawaban_tak_dikenal_tidak_merusak_salinan(monkeypatch, remote):
    _rroot, dl, log, _pel, _p = remote
    log.write_bytes(BARIS)
    off = _tarik(monkeypatch, remote, -1)
    sebelum = (dl / "remote.log").read_bytes()
    for jawaban in (
            b"bash: stat: not found\n",
            # Bentuk yang paling berbahaya: LOLOS dibaca sebagai angka, tetapi
            # bukan jawaban kita. Tanpa penjaga kepala, "AWALAN 3" terbaca
            # sebagai awal byte ke-3 dan muatannya ditempel di tempat yang salah.
            b"UKURAN 5\nAWALAN 3\nxxx",
            b"UKURAN 5\n",
            b"",
    ):
        monkeypatch.setattr(ls, "_ssh_byte", lambda *a, **k: (True, jawaban))
        assert ls._tarik_log("k", "u@h", str(_rroot), dl, off) == off, jawaban
        assert (dl / "remote.log").read_bytes() == sebelum, jawaban


def test_log_remote_belum_ada_tetap_membuat_berkas_kosong(monkeypatch, remote):
    """_tahap_dari_remote membedakan "giliran GPU belum datang" dari "sudah
    menyiapkan model" lewat ADA dan ISI berkas ini."""
    _rroot, dl, _log, _pel, _p = remote
    (_rroot / "train.log").unlink(missing_ok=True)
    off = _tarik(monkeypatch, remote, -1)
    p = dl / "remote.log"
    assert p.is_file() and p.stat().st_size == 0
    assert off == 0
    assert ls._tahap_dari_remote(dl, 0).startswith("menunggu giliran GPU")


def test_sidik_log_tetap_bergerak_mengikuti_tarikan(monkeypatch, remote):
    """Batas diam 12 jam bersandar pada sidik (ukuran, mtime) salinan lokal.
    Kalau penarik baru ini tak lagi menyentuh berkasnya saat log bertambah,
    run yang sehat akan dibunuh sebagai "macet"."""
    _rroot, dl, log, _pel, _p = remote
    log.write_bytes(BARIS)
    off = _tarik(monkeypatch, remote, -1)
    # mtime dimundurkan sejam: tanpa ini, menyentuh berkas di detik yang sama
    # menghasilkan sidik yang kebetulan sama, dan ujinya lulus karena waktu.
    lampau = time.time() - 3600
    os.utime(dl / "remote.log", (lampau, lampau))
    s1 = ls._sidik_log(dl)
    off = _tarik(monkeypatch, remote, off)             # tak ada pertumbuhan
    assert ls._sidik_log(dl) == s1, "berkas disentuh padahal log diam"
    with log.open("ab") as f:
        f.write(BARIS)
    _tarik(monkeypatch, remote, off)
    assert ls._sidik_log(dl) != s1, "sidik diam padahal log bertambah"


def test_maju_remote_terbaca_dari_salinan_yang_ditarik(monkeypatch, remote):
    """Kemajuan dalam epoch dibaca dari ekor salinan ini; kalau bytenya rusak,
    kartu di UI diam di epoch 0 selama berjam-jam."""
    _rroot, dl, log, _pel, _p = remote
    log.write_bytes(BARIS)
    _tarik(monkeypatch, remote, -1)
    m = ls.maju_remote(dl)
    assert m and m["epoch"] == 1 and m["epochs"] == 400
    assert m["batch"] == 1105 and m["batch_total"] == 16543
