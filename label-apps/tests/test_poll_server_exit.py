"""
Perintah poll backend Server tidak boleh memakai status keluarnya untuk
mengabarkan hal lain selain kesehatan koneksi.

KEJADIANNYA

L1 projek coca-cola, 12 Desember 2026. Mulai 17:03, menyerah 17:16 dengan
"remote clvision@103.182.240.30 tak terjangkau 30x berturut (~10 menit)".
Jaringannya sehat: ping 0,2 ms, dan 12 koneksi SSH berturut sesudahnya semua
berhasil. Prosesnya pun masih HIDUP di remote (PID 3995368, berkas EXIT belum
ada), dengan log remote menunjukkan epoch 1 batch 1105 dari 16543.

SEBABNYA

_ssh_cek membaca `returncode != 0` sebagai "koneksi gagal". Perintah yang
dipakai tiap poll adalah `cat <run>/EXIT 2>/dev/null`, dan `cat` atas berkas
yang belum ada keluar dengan 1. Selama training berjalan normal, EXIT memang
belum ada. Jadi SETIAP poll dihitung gagal, penghitungnya tak pernah direset,
dan 30 poll kemudian (30 x 20 detik = 10 menit) penariknya menyerah.

Akibatnya setiap training backend Server yang lebih lama dari ~10 menit selalu
dilaporkan gagal. Uji e2e sebelumnya tidak menangkapnya karena run ujinya
selesai di bawah 10 menit, jadi EXIT sudah ada sebelum poll ke-30 -- persis
jenis kasus yang hanya ketahuan kalau yang diuji adalah keadaan BURUK, bukan
keadaan yang cepat berhasil.
"""
import subprocess
from pathlib import Path

import pytest

from app.services import latih_server as ls


def _jalankan(cmd: str) -> tuple[int, str]:
    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True,
                       timeout=30)
    return r.returncode, r.stdout.strip()


@pytest.fixture()
def rroot(tmp_path):
    (tmp_path / "run").mkdir()
    return str(tmp_path)


def test_baca_exit_tak_pernah_mengabarkan_koneksi_gagal(rroot):
    """EXIT belum ada = training masih jalan, BUKAN remote tak terjangkau."""
    rc, out = _jalankan(ls._perintah_exit(rroot))
    assert rc == 0, "EXIT yang belum ada terbaca sebagai koneksi gagal"
    assert out == "", out

    (Path(rroot) / "run" / "EXIT").write_text("0\n")
    rc, out = _jalankan(ls._perintah_exit(rroot))
    assert rc == 0 and out == "0", (rc, out)

    (Path(rroot) / "run" / "EXIT").write_text("99\n")
    rc, out = _jalankan(ls._perintah_exit(rroot))
    assert rc == 0 and out == "99", (rc, out)


def test_cek_hidup_tak_pernah_mengabarkan_koneksi_gagal(rroot):
    """Tiga jawaban yang mungkin, semuanya dengan status keluar 0."""
    rc, out = _jalankan(ls._perintah_hidup(rroot))
    assert (rc, out) == (0, "belum"), (rc, out)

    import os
    (Path(rroot) / "run" / "PID").write_text(f"{os.getpid()}\n")
    rc, out = _jalankan(ls._perintah_hidup(rroot))
    assert (rc, out) == (0, "1"), (rc, out)

    # PID yang pasti tidak ada. 2**22 di atas pid_max bawaan Linux.
    (Path(rroot) / "run" / "PID").write_text("4194303\n")
    rc, out = _jalankan(ls._perintah_hidup(rroot))
    assert (rc, out) == (0, "0"), (rc, out)


def test_poll_memakai_perintah_yang_aman(rroot):
    """Loop poll tidak boleh memanggil _ssh_cek dengan perintah lain.

    Penjaga terhadap kembalinya bug yang sama lewat perintah baru: satu
    `grep` lupa diubah sudah cukup untuk membuat setiap training panjang
    dilaporkan gagal lagi.
    """
    src = Path("app/services/latih_server.py").read_text(encoding="utf-8")
    loop = src.split("belum_pid = 0")[1].split("# Tarik hasil final.")[0]
    panggil = [b.split(")")[0] for b in loop.split("_ssh_cek(key, host, ")[1:]]
    assert panggil, "loop poll tak memanggil _ssh_cek sama sekali"
    for p in panggil:
        assert p.startswith("_perintah_"), (
            f"perintah poll mentah: {p!r}. Status keluarnya akan terbaca "
            "sebagai kabar koneksi.")


# ------------------------------------------------- batas run: besar vs macet
#
# Dulu ada batas jam dinding 72 jam, dengan alasan "tanpa ini sebuah run bisa
# menggantung jalan selamanya kalau remote berhenti tanpa jejak". Alasannya
# benar, obatnya salah sasaran: jam dinding mengukur BESAR, bukan macet.
#
# Training segmentasi coca-cola v2 (265.401 gambar, 16.543 batch per epoch,
# 2,0 it/s di RTX 3060) perlu 2,3 jam per epoch. Dengan epochs 400 itu 38 hari,
# jadi batas 72 jam memutuskan penariknya di sekitar epoch 31 pada run yang
# sehat dan berjalan persis seperti seharusnya.

def test_tanpa_batas_jam_dinding_secara_bawaan():
    assert ls.BATAS_JAM == 0, (
        "batas jam dinding hidup lagi: run besar yang sehat akan diputus")


def test_batas_jam_bisa_dinyalakan_lewat_env(monkeypatch):
    import importlib
    monkeypatch.setenv("LABELAPP_LATIH_BATAS_JAM", "48")
    monkeypatch.setenv("LABELAPP_LATIH_BATAS_DIAM_JAM", "3")
    m = importlib.reload(ls)
    try:
        assert m.BATAS_JAM == 48.0
        assert m.BATAS_DIAM_JAM == 3.0
    finally:
        monkeypatch.undo()
        importlib.reload(ls)


def test_batas_diam_punya_bawaan_yang_hidup():
    """Pengganti batas jam harus benar-benar ada, bukan dihapus begitu saja."""
    assert ls.BATAS_DIAM_JAM > 0
    assert ls.BATAS_DIAM_JAM >= 6, "terlalu pendek untuk validasi akhir epoch"


def test_sidik_log_menandai_pergerakan(tmp_path):
    import time as _t
    assert ls._sidik_log(tmp_path) is None, "log belum ada harus None"
    p = tmp_path / "remote.log"
    p.write_text("batch 1\n")
    a = ls._sidik_log(tmp_path)
    assert a is not None
    # Tidak berubah selama berkasnya tidak tersentuh.
    assert ls._sidik_log(tmp_path) == a
    # Bertambah isinya -> sidiknya berbeda, jadi poll itu terhitung bergerak.
    _t.sleep(0.01)
    with p.open("a") as f:
        f.write("batch 2\n")
    assert ls._sidik_log(tmp_path) != a


def test_batas_diam_diuji_sesudah_pergerakan_dicatat():
    """Urutannya penting: poll yang bergerak tak boleh terhitung diam.

    Kalau batasnya diuji lebih dulu, satu poll yang datang tepat sesudah batas
    lewat akan menggagalkan run yang sebenarnya baru saja bergerak.
    """
    src = Path("app/services/latih_server.py").read_text(encoding="utf-8")
    loop = src.split("belum_pid = 0")[1].split("# Tarik hasil final.")[0]
    assert loop.index("gerak_terakhir = time.time()") < loop.index("if BATAS_DIAM_JAM")
    # Batas jam dinding hanya berlaku kalau dinyalakan.
    assert "if BATAS_JAM and" in loop, "batas jam diuji tanpa memeriksa 0 dulu"


# --------------------------------------------------- jeda poll dan toleransi
def test_poll_bawaan_paling_lambat_15_detik():
    """Kebaruan angka di kartu ditentukan jeda ini; halaman sendiri 4 detik."""
    assert ls.POLL <= 15, ls.POLL


def test_toleransi_putus_dihitung_dalam_satuan_waktu(monkeypatch):
    """Mempercepat POLL tidak boleh ikut memperpendek toleransi jaringan.

    Dulu angkanya tetap "30 poll" dengan catatan "= 10 menit": menurunkan POLL
    dari 20 ke 15 detik memotong toleransinya jadi 7,5 menit tanpa ada yang
    memutuskannya, dan satu gangguan jaringan lebih mudah membuat penarik
    menyerah atas training yang sebenarnya sehat.
    """
    src = Path(ls.__file__).read_text()
    for nama, detik in (("MAKS_SSH_GAGAL", 600), ("MAKS_BELUM_PID", 120)):
        baris = [l.strip() for l in src.splitlines()
                 if l.strip().startswith(nama + " =")]
        assert len(baris) == 1, (nama, baris)
        assert str(detik) in baris[0] and "POLL" in baris[0], baris[0]
