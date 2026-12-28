"""
Jangan mulai epoch yang tidak akan muat sebelum batas sesi Kaggle.

ATURAN KAGGLE. Satu sesi maksimal 12 jam dan dibunuh di situ; kuota mingguan
30 jam. ANNOTATE mendorong kernel dengan `--timeout` 11,5 jam dan menyuruh
training berhenti rapi di 11 jam, supaya tersisa setengah jam untuk validasi
akhir, menyimpan best.pt/last.pt, dan membiarkan Kaggle meng-commit
keluarannya.

CACATNYA. Pemeriksaan lama cuma membandingkan waktu berjalan dengan 11 jam,
di akhir tiap epoch. Epoch yang berakhir di jam ke-10:55 lolos, lalu epoch
BARU dimulai. Kalau satu epoch makan 40 menit, ia berakhir di jam ke-11:35,
melewati batas keras, kernel dibunuh SEBELUM sempat menyimpan, dan bobot leg
itu hilang.

PERBAIKANNYA. Syaratnya bukan "belum lewat 11 jam" melainkan "masih cukup
untuk SATU EPOCH LAGI", memakai lama epoch yang baru saja terukur. Tidak ada
margin karangan: sisa antara 11 jam dan batas keras itulah cadangan menyimpan.

Uji ini mengambil callback dari skrip yang BENAR-BENAR dihasilkan, supaya ia
tidak bisa menyimpang dari yang dikirim ke Kaggle.
"""
import pytest

from app.services import latih_kaggle as k


class _Trainer:
    stop = False


def _muat(batas_jam=11.0):
    """Jalankan definisi callback dari skrip kernel, dengan jam palsu."""
    skrip = k.skrip_latih("detect", "y.pt", {"epochs": 300}, run="r",
                          batas_jam=batas_jam, resume=False, prog_id="")
    baris = skrip.splitlines()

    def potong(nama, wajib=True):
        """Ambil satu definisi fungsi. `wajib=False` -> no-op kalau tak ada,
        supaya uji ini bisa dijalankan atas KODE LAMA juga dan selisih
        perilakunya terbukti, bukan sekadar gagal karena namanya belum ada."""
        i = next((j for j, b in enumerate(baris)
                  if b.startswith(f"def {nama}(")), None)
        if i is None:
            if wajib:
                raise AssertionError(f"{nama} tidak ada di skrip kernel")
            return f"def {nama}(trainer):\n    pass"
        akhir = len(baris)
        for j in range(i + 1, len(baris)):
            if baris[j] and not baris[j][0].isspace():
                akhir = j
                break
        return "\n".join(baris[i:akhir])

    jam = {"t": 0.0}
    catat = []
    ruang = {
        "time": type("T", (), {"time": staticmethod(lambda: jam["t"])}),
        "_terbitkan": lambda *a, **kw: None,
        # Potret kesehatan dipalsukan dengan alasan yang sama seperti
        # _terbitkan: yang diuji di berkas ini batas waktu sesi, bukan rekaman
        # keadaan mesin (itu di test_sehat.py).
        "_potret": lambda *a, **kw: None,
        "_SEHAT_T": [0.0],
        "BATAS_DETIK": batas_jam * 3600.0,
        "t0": 0.0,
        "_ep_mulai": [0.0],
        "print": lambda *a, **kw: catat.append(" ".join(str(x) for x in a)),
    }
    exec(compile(potong("_awal_epoch", wajib=False) + "\n"
                 + potong("_tiap_epoch"),
                 "<kernel>", "exec"), ruang)
    return ruang, jam, catat


def _epoch(ruang, jam, mulai_detik, lama_detik):
    """Satu epoch: mulai di `mulai_detik`, selesai `lama_detik` kemudian."""
    t = _Trainer()
    jam["t"] = mulai_detik
    ruang["_awal_epoch"](t)
    jam["t"] = mulai_detik + lama_detik
    ruang["_tiap_epoch"](t)
    return t.stop


# ------------------------------------------------------------------

def test_epoch_yang_tidak_muat_tidak_dimulai():
    """Kasus yang dulu kehilangan bobot: epoch 40 menit, berakhir di jam
    ke-10:55. Waktu berjalan masih di bawah 11 jam, tapi epoch berikutnya
    pasti melewati batas keras."""
    ruang, jam, catat = _muat()
    berhenti = _epoch(ruang, jam, mulai_detik=10.25 * 3600, lama_detik=40 * 60)
    assert berhenti is True, "epoch berikutnya akan dibunuh sebelum menyimpan"


def test_masih_cukup_maka_lanjut():
    """Jangan sampai perbaikan ini memotong training yang masih punya waktu."""
    ruang, jam, catat = _muat()
    berhenti = _epoch(ruang, jam, mulai_detik=5.0 * 3600, lama_detik=20 * 60)
    assert berhenti is False


def test_pas_di_batas_tetap_berhenti():
    ruang, jam, catat = _muat()
    assert _epoch(ruang, jam, mulai_detik=10.9 * 3600, lama_detik=10 * 60) is True


def test_lewat_batas_berhenti():
    ruang, jam, catat = _muat()
    assert _epoch(ruang, jam, mulai_detik=11.0 * 3600, lama_detik=60) is True


def test_epoch_cepat_boleh_sampai_mepet():
    """Epoch 2 menit di jam ke-10:50 masih muat, dan memang harus dilanjutkan:
    menghentikannya lebih awal membuang jatah yang sudah dibayar."""
    ruang, jam, catat = _muat()
    assert _epoch(ruang, jam, mulai_detik=10.8 * 3600, lama_detik=2 * 60) is False


def test_alasan_berhenti_menyebut_angkanya():
    """Keputusan yang tidak menyebut angkanya tidak bisa diperiksa orang."""
    ruang, jam, catat = _muat()
    _epoch(ruang, jam, mulai_detik=10.25 * 3600, lama_detik=40 * 60)
    pesan = " ".join(catat)
    assert "sisa" in pesan and "epoch" in pesan and "mnt" in pesan, pesan


def test_batas_diukur_sejak_kernel_menyala():
    """Menyiapkan dataset memakan jatah yang sama; Kaggle membunuh kernel
    terhitung sejak ia menyala."""
    skrip = k.skrip_latih("detect", "y.pt", {"epochs": 1}, run="r",
                          batas_jam=11.0, resume=False, prog_id="")
    assert "t0 = T_MULAI" in skrip


def test_cadangan_menyimpan_ada_di_antara_dua_batas():
    """11 jam berhenti rapi, 11,5 jam batas keras push, 12 jam batas Kaggle."""
    assert k.BATAS_JAM == 11.0
    assert k.TIMEOUT_KERNEL == int(k.BATAS_JAM * 3600 + 1800)
    assert k.TIMEOUT_KERNEL / 3600 < 12.0, "melewati batas keras Kaggle"
