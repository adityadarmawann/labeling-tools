"""
Jam GPU Kaggle tidak boleh dibakar untuk kegagalan yang sudah pasti berulang.

APA YANG TERJADI

coca-cola L2 "logo-v1", 12-13 Desember 2026. Tiap percubaan menghabiskan
berjam-jam memindai 183.338 label dari `/kaggle/input` (5,3 berkas/detik,
baru 69% sesudah 6 jam 57 menit), tidak pernah mencapai epoch pertama, lalu
dianggap "mungkin sesaat" dan DIULANG. Tiga percubaan menghabiskan 11 jam 31
menit kuota GPU dan menghasilkan NOL bobot.

Dua cacat yang membuatnya mungkin:

1. Coba-ulang tidak membedakan gagal CEPAT (blip infra, memang sesaat, murah
   diulang) dari gagal SESUDAH berjam-jam berjalan (sistematis, ulangan cuma
   membakar jam GPU lagi untuk hasil yang sama).
2. Ledger kuota mencatat SELURUH umur kernel, termasuk waktu mengantre yang
   tidak ditagih Kaggle. Akibatnya akun dipensiunkan lebih cepat dari
   seharusnya: ledger mencatat 20,03 jam untuk adityadarmawannn padahal
   Kaggle sendiri cuma menghitung 11 jam 31 menit.
"""
import json
from pathlib import Path

import pytest

from app.services import latih
from app.services import latih_kaggle as k


# ======================================================================
# A. Ledger hanya menghitung waktu kernel benar-benar RUNNING
# ======================================================================

def test_antre_bukan_jalan():
    assert k._sedang_jalan('status "KernelWorkerStatus.RUNNING"') is True
    assert k._sedang_jalan('status "KernelWorkerStatus.QUEUED"') is False
    assert k._sedang_jalan('status "KernelWorkerStatus.ERROR"') is False
    assert k._sedang_jalan("") is False


class _Jam:
    """Jam palsu: `_tidur` memajukannya, jadi selang poll bisa diukur pasti."""
    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t


@pytest.fixture
def jam(monkeypatch):
    j = _Jam()
    monkeypatch.setattr(k, "time", j)
    monkeypatch.setattr(k, "_tidur", lambda d: setattr(j, "t", j.t + d))
    return j


def test_waktu_antre_tidak_dihitung(jam, monkeypatch):
    """Tiga poll mengantre, dua poll berjalan, lalu selesai. Yang boleh
    tercatat hanya dua selang yang berjalan."""
    urut = ['status "KernelWorkerStatus.QUEUED"'] * 3 \
        + ['status "KernelWorkerStatus.RUNNING"'] * 2 \
        + ['status "KernelWorkerStatus.COMPLETE"']
    sisa = list(urut)
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (0, sisa.pop(0)))
    ukur = {}
    hasil, _ = k._poll_kernel({"user": "u", "token": "t"}, "u/kern",
                              lambda s: None, ukur)
    assert hasil == "complete"
    # Selang poll 20 detik; dua selang berakhir di keadaan running.
    assert ukur["detik_jalan"] == pytest.approx(40.0), ukur


def test_kernel_yang_tak_pernah_jalan_tak_ditagih(jam, monkeypatch):
    """Kernel yang mengantre lalu langsung ERROR: nol jam, bukan berjam-jam."""
    sisa = ['status "KernelWorkerStatus.QUEUED"'] * 5 \
        + ['status "KernelWorkerStatus.ERROR"']
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (0, sisa.pop(0)))
    ukur = {}
    k._poll_kernel({"user": "u", "token": "t"}, "u/kern", lambda s: None, ukur)
    assert ukur["detik_jalan"] == 0.0


def test_ukur_boleh_tidak_diberikan(jam, monkeypatch):
    """Pemanggil lama yang tidak peduli pengukuran tidak boleh pecah."""
    sisa = ['status "KernelWorkerStatus.COMPLETE"']
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (0, sisa.pop(0)))
    assert k._poll_kernel({"user": "u", "token": "t"}, "u/kern",
                          lambda s: None)[0] == "complete"


# ======================================================================
# B. Leg yang berjalan lama lalu nol epoch TIDAK diulang
# ======================================================================

class _Kg:
    """Kaggle palsu seminimal mungkin untuk menjalankan main() jalur YOLO.

    Kernel dilaporkan RUNNING sekali lalu ERROR, dan keluarannya kosong, jadi
    leg-nya gagal tanpa satu epoch pun -- persis bentuk kegagalan logo-v1.
    """
    def __init__(self):
        self.push = 0
        self.status = []
        self.sumber = []          # dibaca dari metadata yang BENAR-BENAR didorong

    def __call__(self, a, token="", timeout=0, masuk=None, inp=None):
        if a[:2] == ["datasets", "status"]:
            return 0, "ready"
        if a[:2] == ["datasets", "create"] or a[:2] == ["datasets", "version"]:
            return 0, "ok"
        if a[:2] == ["datasets", "delete"]:
            return 0, "ok"
        if a[:2] == ["datasets", "download"]:
            return 1, "kosong"
        if a[:2] == ["kernels", "push"]:
            self.push += 1
            meta = Path(a[a.index("-p") + 1]) / "kernel-metadata.json"
            self.sumber = list(json.loads(meta.read_text())["dataset_sources"])
            self.status = ['status "KernelWorkerStatus.RUNNING"',
                           'status "KernelWorkerStatus.ERROR"']
            return 0, "ok"
        if a[:2] == ["kernels", "pull"]:
            # Kaggle yang sehat mengembalikan sumber yang tadi didorong.
            d = Path(a[a.index("-p") + 1])
            (d / "kernel-metadata.json").write_text(
                json.dumps({"dataset_sources": self.sumber}))
            return 0, "ok"
        if a[:2] == ["kernels", "status"]:
            return 0, (self.status.pop(0) if self.status
                       else 'status "KernelWorkerStatus.ERROR"')
        if a[:2] == ["kernels", "output"]:
            return 1, "output tidak tersedia"      # nol epoch
        return 0, ""


@pytest.fixture
def jalankan(tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    d = tmp_path / ".versi" / "v1"
    d.mkdir(parents=True)
    (d / "data.yaml").write_text("nc: 1\nnames: ['a']\n")
    monkeypatch.setattr("app.config.get_settings", lambda: NS(uploads_root=tmp_path))
    monkeypatch.setattr(k, "akun_pool", lambda s: [{"user": "u", "token": "t"}])
    monkeypatch.setattr(k, "_LIVE_PROGRES", False)

    def go(**patch):
        for nama, nilai in patch.items():
            monkeypatch.setattr(k, nama, nilai)
        latih._tulis(tmp_path, 1, {
            "nomor": 1, "versi": 1, "tugas": "detect", "bobot": "yolov8n.pt",
            "par": {"epochs": 10}, "keadaan": "antre", "backend": "kaggle",
            "arsitektur": "yolo", "kaggle": {}})
        kg = _Kg()
        monkeypatch.setattr(k, "_kg", kg)
        monkeypatch.setattr("sys.argv", ["latih_kaggle", str(tmp_path), "1"])
        rc = k.main()
        return rc, latih.baca(tmp_path, 1), kg

    return go


def test_leg_lama_nol_epoch_tidak_diulang(jalankan):
    """Satu dorongan kernel, bukan tiga. Inilah selisih 11 jam kuota."""
    # _tidur maju 20 detik tiap poll; ambang dibuat 1 detik supaya satu selang
    # running sudah terhitung "lama".
    rc, isi, kg = jalankan(_tidur=lambda d: None, MAKS_SIA_SIA_DETIK=0)
    assert rc == 1
    assert kg.push == 1, f"kernel didorong {kg.push}x, kuota terbakar sia-sia"
    assert "tanpa menyelesaikan satu epoch" in (isi.get("galat") or ""), isi.get("galat")


def test_gagal_cepat_tetap_diulang(jalankan):
    """Jangan sampai perbaikan ini mematikan coba-ulang yang memang berguna:
    blip infra gagal CEPAT dan sukses saat diulang."""
    rc, isi, kg = jalankan(_tidur=lambda d: None, MAKS_SIA_SIA_DETIK=10**9)
    assert rc == 1
    assert kg.push == k.MAKS_COBA_LEG, f"hanya {kg.push} dorongan"
    assert "gagal" in (isi.get("galat") or "").lower()


# ======================================================================
# C. Peringatan bawaan kaggle CLI tidak boleh menyamar jadi status
# ======================================================================
#
# `kernels status` SELALU diawali "Looks like you're using an outdated
# `kaggle` version", dan `lapor(out.strip()[:200])` menaruh potongan itu apa
# adanya ke rekaman. Layar lalu menampilkan peringatan versi di tempat yang
# seharusnya berbunyi RUNNING atau ERROR. Pada kegagalan logo-v1 pesan
# galatnya pun jadi peringatan itu, sedangkan sebab sungguhannya tidak
# kelihatan sama sekali.

KELUARAN_NYATA = (
    "Warning: Looks like you're using an outdated `kaggle` version "
    "(installed: 2.2.4), please consider upgrading to the latest version "
    "(2.2.5)\n"
    'darmaditya/annotate-coca-cola-l6-leg0 has status '
    '"KernelWorkerStatus.RUNNING"'
)


def test_peringatan_versi_dibuang_dari_keluaran():
    bersih = k._tanpa_bising(KELUARAN_NYATA)
    assert bersih == ('darmaditya/annotate-coca-cola-l6-leg0 has status '
                      '"KernelWorkerStatus.RUNNING"')
    assert "outdated" not in bersih


def test_yang_bukan_bising_tidak_disentuh():
    """Jangan sampai penyaring ini ikut memakan keterangan yang berguna."""
    for t in ("ready", "", "404 - Not Found",
              'has status "KernelWorkerStatus.ERROR" GPU quota exceeded'):
        assert k._tanpa_bising(t) == t.strip()


def test_status_masih_terbaca_sesudah_disaring():
    """Penyaringan tidak boleh merusak pembacaan status yang dipakai memutuskan."""
    assert k._sedang_jalan(k._tanpa_bising(KELUARAN_NYATA)) is True
    kuota = ("Warning: Looks like you're using an outdated `kaggle` version\n"
             'has status "KernelWorkerStatus.ERROR" GPU quota exceeded')
    assert k._galat_kuota(k._tanpa_bising(kuota)) is True
