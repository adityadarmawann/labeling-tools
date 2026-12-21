"""
Menekan Hentikan pada training backend Server harus menghentikannya di REMOTE.

MASALAHNYA

`latih.batalkan` hanya mematikan PENARIK lokal. Backend Kaggle punya
pasangannya (`latih_kaggle.batalkan_remote`) supaya kuota GPU berhenti
terpakai, tetapi jalur Server luput. Akibatnya pembatalan tampak berhasil di
layar sementara GPU di mesin remote terus terpakai sampai run-nya selesai
sendiri. Untuk coca-cola v2 itu 38 hari, dan selama itu run server berikutnya
hanya akan menunggu kunci GPU lalu gagal sesudah TUNGGU_LOCK (6 jam).

Luputnya tidak kelihatan dari layar sebab GPU yang terpakai bukan milik mesin
ini.

Kenapa tidak cukup mengandalkan `finally` di penarik: penarik dihentikan
dengan SIGTERM, dan SIGTERM mengakhiri proses tanpa menjalankan `finally`.
Blok itu pun hanya menghapus folder remote, tidak pernah mematikan prosesnya.
"""
from pathlib import Path

from app.services import latih_server as ls


class _St:
    remote_key = "~/.ssh/annotate_remote"


REK = {"backend": "server",
       "remote_run": {"host": "clvision@10.0.0.1", "dir": "~/annotate-train/L1-abc",
                      "run_id": "abc", "mulai": "2026-12-12 17:03"}}


class _Jawab:
    def __init__(self, rc=0, out="DIHENTIKAN\n", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def test_mematikan_grup_proses_lalu_membuang_folder(monkeypatch):
    dicatat = {}

    def palsu(key, host, cmd, timeout=90, masukan=None):
        dicatat.update(key=key, host=host, cmd=cmd, timeout=timeout)
        return _Jawab()

    monkeypatch.setattr(ls, "_ssh", palsu)
    ok, pesan = ls.batalkan_remote(_St(), REK)
    assert ok, pesan
    cmd = dicatat["cmd"]
    assert dicatat["host"] == "clvision@10.0.0.1"
    # Tanda minus = GRUP proses. Mematikan induknya saja meninggalkan worker
    # DataLoader menggantung, dan mereka tetap memegang VRAM.
    assert 'kill -TERM -"$p"' in cmd, cmd
    assert 'kill -KILL -"$p"' in cmd, cmd
    # TERM dulu, KILL belakangan, supaya ultralytics sempat menutup berkasnya.
    assert cmd.index("-TERM") < cmd.index("-KILL"), cmd
    assert "run/PID" in cmd, cmd
    assert "rm -rf ~/annotate-train/L1-abc" in cmd, cmd
    # Kunci SSH harus sudah dimekarkan; "~" tidak dimengerti oleh ssh -i.
    assert not dicatat["key"].startswith("~"), dicatat["key"]


def test_tak_pernah_melempar_walau_ssh_gagal(monkeypatch):
    def meledak(*a, **k):
        raise OSError("jaringan putus")

    monkeypatch.setattr(ls, "_ssh", meledak)
    ok, pesan = ls.batalkan_remote(_St(), REK)
    assert ok is False and "jaringan putus" in pesan


def test_remote_menolak_dilaporkan_bukan_dianggap_berhasil(monkeypatch):
    monkeypatch.setattr(ls, "_ssh",
                        lambda *a, **k: _Jawab(rc=255, out="", err="izin ditolak"))
    ok, pesan = ls.batalkan_remote(_St(), REK)
    assert ok is False and "izin ditolak" in pesan


def test_keluaran_tanpa_penanda_tidak_dianggap_berhasil(monkeypatch):
    """rc 0 saja tidak cukup: `ssh host 'cmd'` bisa 0 walau perintahnya tak jalan."""
    monkeypatch.setattr(ls, "_ssh", lambda *a, **k: _Jawab(rc=0, out=""))
    assert ls.batalkan_remote(_St(), REK)[0] is False


def test_tanpa_catatan_run_tidak_mengirim_ssh(monkeypatch):
    monkeypatch.setattr(ls, "_ssh", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("tidak boleh mengirim ssh")))
    for rek in ({}, {"remote_run": {}}, {"remote_run": {"host": "h"}},
                {"remote_run": {"dir": "/t"}}):
        assert ls.batalkan_remote(_St(), rek)[0] is False


def test_tanpa_kunci_ssh_tidak_mengirim_ssh(monkeypatch):
    monkeypatch.setattr(ls, "_ssh", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("tidak boleh mengirim ssh")))

    class Kosong:
        remote_key = ""

    assert ls.batalkan_remote(Kosong(), REK)[0] is False


def test_rute_batal_memanggil_jalur_server():
    """Penjaga: jalur server harus benar-benar tersambung ke rutenya."""
    src = Path(__file__).resolve().parents[1] / "app" / "routers" / "latih.py"
    isi = src.read_text()
    assert "svc_server.batalkan_remote" in isi
    # Jalur kaggle tidak boleh ikut hilang saat menambahkan yang ini.
    assert "svc_kaggle.batalkan_remote" in isi
