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
