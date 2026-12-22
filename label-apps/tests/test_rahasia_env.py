"""env/rahasia.env tidak ikut git, jadi nama variabel di dalamnya tidak bisa
diperiksa dengan membaca repositori. Yang bisa dijaga: start.sh memuatnya
dengan DUA awalan, supaya berkas lama bernama LABELAPP_ tetap terbaca.

Sejarahnya: penggantian nama LABELAPP_ -> ANNOTATE_ membuat start.sh hanya
menyaring awalan baru, sementara berkas rahasia di server masih memakai nama
lama. Cadangan nama lama di app/env.py membaca ENVIRONMENT, dan start.sh tak
pernah memasukkan nama lama ke sana, jadi jaring pengaman itu tidak pernah
menangkap apa pun. Akibatnya backend Server (SSH) raib dari pilihan training,
SMTP dan kumpulan akun Kaggle ikut senyap, tanpa satu pun pesan galat.
"""
import pathlib
import re
import subprocess

AKAR = pathlib.Path(__file__).resolve().parents[1]
START = (AKAR / "start.sh").read_text()


def _blok_rahasia():
    """Potong blok pemuat env/rahasia.env dari start.sh apa adanya.

    Diuji sebagai kode sungguhan, bukan tiruan: yang menentukan nasib prod
    adalah baris-baris ini, bukan versi yang ditulis ulang di tes.
    """
    awal = START.index("if [[ -f env/rahasia.env ]]; then")
    akhir = START.index("\nfi\n", awal) + len("\nfi\n")
    return START[awal:akhir]


def _muat(isi, lingkungan=""):
    """Jalankan blok itu di folder sementara, kembalikan ANNOTATE_* yang jadi."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        d = pathlib.Path(tmp)
        (d / "env").mkdir()
        (d / "env" / "rahasia.env").write_text(isi)
        skrip = f"set -a\n{_blok_rahasia()}set +a\nenv | grep ^ANNOTATE_ || true\n"
        hasil = subprocess.run(
            ["bash", "-c", lingkungan + skrip],
            cwd=d, capture_output=True, text=True, check=True,
        )
    return dict(
        baris.split("=", 1) for baris in hasil.stdout.splitlines() if "=" in baris
    )


def test_nama_lama_labelapp_tetap_terbaca():
    hasil = _muat("LABELAPP_REMOTE_SSH=paul@clvision\nLABELAPP_SMTP_HOST=smtp.contoh\n")
    assert hasil.get("ANNOTATE_REMOTE_SSH") == "paul@clvision"
    assert hasil.get("ANNOTATE_SMTP_HOST") == "smtp.contoh"


def test_nama_baru_annotate_tetap_terbaca():
    hasil = _muat("ANNOTATE_REMOTE_SSH=paul@clvision\n")
    assert hasil.get("ANNOTATE_REMOTE_SSH") == "paul@clvision"


def test_nama_baru_menang_atas_nama_lama():
    """Berkas yang sedang dipindahkan bisa memuat keduanya sekaligus. Yang baru
    harus menang berapa pun urutannya di dalam berkas, sama seperti app/env.py.
    """
    for isi in (
        "LABELAPP_REMOTE_SSH=lama\nANNOTATE_REMOTE_SSH=baru\n",
        "ANNOTATE_REMOTE_SSH=baru\nLABELAPP_REMOTE_SSH=lama\n",
    ):
        assert _muat(isi).get("ANNOTATE_REMOTE_SSH") == "baru"


def test_environment_yang_sudah_ada_tidak_ditimpa():
    """ANNOTATE_REMOTE_SSH=x ./start.sh prod harus tetap berlaku."""
    hasil = _muat(
        "LABELAPP_REMOTE_SSH=dari-berkas\n",
        lingkungan="export ANNOTATE_REMOTE_SSH=dari-environment\n",
    )
    assert hasil.get("ANNOTATE_REMOTE_SSH") == "dari-environment"


def test_baris_lain_tidak_ikut_terbawa():
    hasil = _muat("# komentar\nPATH=/jangan/sentuh\nLABELAPP_SMTP_PORT=587\n")
    assert hasil.get("ANNOTATE_SMTP_PORT") == "587"
    assert "/jangan/sentuh" not in hasil.get("PATH", "")
    assert not [k for k in hasil if k.startswith("ANNOTATE_#")]


def test_start_sh_menyaring_dua_awalan():
    """Penjaga teks, supaya penulisan ulang blok ini tidak diam-diam membuang
    nama lama lagi."""
    blok = _blok_rahasia()
    assert "ANNOTATE_" in blok and "LABELAPP_" in blok
    assert re.search(r"for\s+awalan\s+in\s+ANNOTATE_\s+LABELAPP_", blok)
