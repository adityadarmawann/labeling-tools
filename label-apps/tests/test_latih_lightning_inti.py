"""
Inti backend Lightning AI: konfigurasi, paket dataset, pembacaan status.

Pelajaran dari jalur Kaggle dibawa ke sini SEJAK AWAL, bukan ditambal
belakangan. Jalur itu sempat membakar 11 jam 31 menit kuota GPU untuk NOL
bobot karena empat hal: melatih langsung dari mount jaringan (5,3 berkas/detik
untuk 183.338 gambar), mengulang kegagalan yang pasti berulang, menghitung
waktu mengantre sebagai pemakaian, dan menampilkan peringatan CLI sebagai
sebab gagal. Uji di bawah menjaga keempatnya.
"""
import tarfile
from pathlib import Path

import pytest

from app.services import latih_lightning as L


# ------------------------------------------------------------------
# siap: tiap yang kurang disebut sendiri-sendiri
# ------------------------------------------------------------------

def test_siap_menyebut_apa_yang_kurang(monkeypatch):
    monkeypatch.delenv(L.KUNCI_ENV, raising=False)
    monkeypatch.delenv(L.TEAMSPACE_ENV, raising=False)
    ok, kata = L.siap()
    assert ok is False and "LIGHTNING_API_KEY" in kata

    monkeypatch.setenv(L.KUNCI_ENV, "lit_sa_xxx")
    ok, kata = L.siap()
    assert ok is False and "LIGHTNING_TEAMSPACE" in kata


def test_siap_tidak_mengaku_siap_tanpa_paket(monkeypatch):
    """Kunci lengkap tapi lightning-sdk belum terpasang: itu bukan siap."""
    monkeypatch.setenv(L.KUNCI_ENV, "lit_sa_xxx")
    monkeypatch.setenv(L.TEAMSPACE_ENV, "org/ts")
    import builtins
    asli = builtins.__import__

    def tolak(nama, *a, **kw):
        if nama == "lightning_sdk":
            raise ImportError("tidak ada")
        return asli(nama, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", tolak)
    ok, kata = L.siap()
    assert ok is False and "lightning-sdk" in kata


def test_modul_bisa_diimpor_tanpa_sdk():
    """SDK diimpor MALAS. Kalau tidak, modul ini tak bisa diuji di venv CPU
    yang memang tidak memasang lightning-sdk."""
    import ast
    pohon = ast.parse(Path(L.__file__).read_text(encoding="utf-8"))
    tingkat_atas = []
    for n in pohon.body:                       # hanya simpul TINGKAT MODUL
        if isinstance(n, ast.Import):
            tingkat_atas += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            tingkat_atas.append(n.module or "")
    assert not [m for m in tingkat_atas if m.startswith("lightning")], \
        f"SDK diimpor di tingkat modul: {tingkat_atas}"
    # Dan ini buktinya bekerja: berkas uji ini mengimpor modulnya di venv CPU
    # yang memang tidak memasang lightning-sdk.
    assert L.siap is not None


# ------------------------------------------------------------------
# nama
# ------------------------------------------------------------------

def test_nama_aman_dan_stabil():
    assert L.nama_job("/x/coca-cola", 2, 0) == "higolab-coca-cola-l2-leg0"
    assert L.nama_arkip("/x/coca-cola", 5) == "higolab-coca-cola-v5.tar"
    # karakter aneh dibersihkan, tidak menghasilkan strip beruntun
    assert L._slug("Projek  Baru!!/v1") == "projek-baru-v1"


# ------------------------------------------------------------------
# paket: SATU berkas, bukan ratusan ribu
# ------------------------------------------------------------------

def _versi(tmp_path: Path, n: int = 30) -> Path:
    d = tmp_path / "v5"
    (d / "train" / "images").mkdir(parents=True)
    (d / "train" / "labels").mkdir(parents=True)
    (d / "data.yaml").write_text("nc: 1\nnames: ['a']\n")
    for i in range(n):
        (d / "train" / "images" / f"g{i}.jpg").write_bytes(b"x" * 128)
        (d / "train" / "labels" / f"g{i}.txt").write_text("0 .5 .5 .1 .1\n")
    return d


def test_paket_jadi_satu_berkas_berisi_semuanya(tmp_path):
    arkip = L.paketkan(_versi(tmp_path), tmp_path / "out" / "ds.tar")
    assert arkip.is_file()
    with tarfile.open(arkip) as t:
        nama = t.getnames()
    assert "ds/data.yaml" in nama
    assert sum(1 for n in nama if n.endswith(".jpg")) == 30
    assert sum(1 for n in nama if n.endswith(".txt")) == 30


def test_paket_tidak_dimampatkan(tmp_path):
    """Isinya JPEG yang sudah termampat: gzip cuma menambah waktu CPU di dua
    ujung tanpa mengecilkan apa pun yang berarti."""
    arkip = L.paketkan(_versi(tmp_path), tmp_path / "ds.tar")
    with open(arkip, "rb") as f:
        assert f.read(2) != b"\x1f\x8b", "ter-gzip padahal tidak perlu"


# ------------------------------------------------------------------
# status: yang tak dikenal TIDAK dianggap sukses
# ------------------------------------------------------------------

@pytest.mark.parametrize("status,harap", [
    ("Completed", "complete"),
    ("Failed", "error"),
    ("Stopped", "error"),
    ("Deleted", "error"),
    ("Pending", "antre"),
    ("NotCreated", "antre"),
    ("Running", "jalan"),
    ("Stopping", "jalan"),
    ("KeadaanBaruDariSDK", "jalan"),
    ("", "jalan"),
])
def test_pemetaan_status(status, harap):
    assert L.hasil_dari_status(status) == harap


def test_status_tak_dikenal_tidak_pernah_sukses():
    """Kalau SDK menambah nilai baru, ia tidak boleh diam-diam terbaca sukses
    dan membuat orkestrator mengira ada bobot untuk ditarik."""
    assert L.hasil_dari_status("SomethingNew") != "complete"


def test_hanya_running_yang_dihitung_memakai_gpu():
    """Mengantre tidak ditagih. Menghitungnya sebagai pemakaian membuat jatah
    tampak habis padahal belum: itu sudah terjadi di jalur Kaggle, di mana
    ledger mencatat 20,03 jam sedangkan Kaggle menghitung 11,51."""
    assert L.sedang_jalan("Running") is True
    for s in ("Pending", "Completed", "Failed", "Stopping", ""):
        assert L.sedang_jalan(s) is False


# ------------------------------------------------------------------
# sebab gagal diambil dari log, bukan dari teks status
# ------------------------------------------------------------------

LOG_NYATA = """Epoch 1/300 starting
  File "/teamspace/jobs/x/latih.py", line 73, in <module>
    assert ys, "data.yaml tak ketemu"
/usr/lib/python3/dist-packages/x.py:12: UserWarning: sesuatu
AssertionError: data.yaml tak ketemu
"""


def test_sebab_diambil_dari_baris_pengecualian():
    assert L.sebab_dari_log(LOG_NYATA) == "AssertionError: data.yaml tak ketemu"


def test_peringatan_dan_bingkai_traceback_tidak_ikut():
    s = L.sebab_dari_log(LOG_NYATA)
    assert "UserWarning" not in s and "File " not in s


def test_log_kosong_tidak_mengarang():
    assert L.sebab_dari_log("") == ""
    assert L.sebab_dari_log(None) == ""
