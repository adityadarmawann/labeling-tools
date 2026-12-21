"""
Dataset yang belum selesai diproses Kaggle TIDAK boleh dipakai.

APA YANG TERJADI SUNGGUHAN

Kaggle memproses unggahan secara asinkron: `datasets create` balik begitu
byte-nya terkirim, lalu Kaggle masih membongkar dan mengindeks isinya. Selama
itu dataset belum bisa dilampirkan ke kernel, dan yang terjadi BUKAN penolakan
push. Kaggle menerima kernelnya lalu mengosongkan daftar sumber datanya, jadi
kernel menyala tanpa dataset apa pun.

Terukur pada coca-cola L2 "logo-v1", 12 Desember 2026. Kernel
`babangboboboy/annotate-coca-cola-l2-leg0` tercatat dengan
`dataset_sources: ['']` dan mati di `AssertionError: data.yaml tak ketemu di
/kaggle/input`; kernel yang berhasil pada projek lain menyimpan slug aslinya,
`['darmaditya/annotate-frisian-flag-v6']`. Datasetnya 7,7 GB dan baru selesai
diproses belasan jam kemudian.

Tiga cacat yang membuatnya bisa terjadi sekaligus tak bisa pulih sendiri:

1. Penantian "ready" cuma 40 x 6 detik = 4 menit, lalu JATUH TEMBUS tanpa
   mengeluh. Empat menit untuk paket 7,7 GB.
2. Ledger tetap ditulis sesudah penantian yang gagal itu.
3. Jalur reuse cuma memeriksa `rc == 0` dari `datasets status`, padahal rc 0
   juga berarti "ada tapi masih diproses". Jadi dua percubaan ulang berikutnya
   tidak memeriksa apa pun dan mendorong kernel yang sama rusaknya. Itulah
   sebabnya ketiganya gagal dengan galat yang sama persis.
"""
import json
from pathlib import Path

import pytest

from app.services import latih_kaggle as k


AKUN = {"user": "u", "token": "t"}


@pytest.fixture(autouse=True)
def _tanpa_tidur(monkeypatch):
    monkeypatch.setattr(k, "_tidur", lambda d: None)


def _versi(tmp_path: Path, byte: int = 1024) -> Path:
    d = tmp_path / "versi"
    (d / "train" / "images").mkdir(parents=True)
    (d / "data.yaml").write_text("nc: 1\n")
    (d / "train" / "images" / "a.jpg").write_bytes(b"x" * byte)
    return d


def _ledger_punya(basis: Path) -> dict:
    return (k._baca_ledger(basis).get("dataset") or {})


# ------------------------------------------------------------------
# anggaran menunggu ikut ukuran paket
# ------------------------------------------------------------------

def test_anggaran_menunggu_ikut_ukuran(tmp_path):
    kecil = k._anggaran_siap(_versi(tmp_path / "a", 1024))
    besar = k._anggaran_siap(_versi(tmp_path / "b", 40 * 1024 ** 2))
    assert besar > kecil, "paket besar harus diberi waktu lebih"
    assert kecil >= k.TUNGGU_SIAP_DASAR


def test_anggaran_7gb_jauh_di_atas_empat_menit(tmp_path):
    """Angka yang menggagalkan logo-v1: 4 menit untuk 7,7 GB."""
    d = _versi(tmp_path, 1024)
    anggaran = int(k.TUNGGU_SIAP_DASAR + 7.7 * k.TUNGGU_SIAP_PER_GB)
    assert min(anggaran, k.TUNGGU_SIAP_MAKS) > 40 * 6 * 10


def test_anggaran_dijepit_atas(tmp_path):
    assert k._anggaran_siap(_versi(tmp_path, 1024)) <= k.TUNGGU_SIAP_MAKS


# ------------------------------------------------------------------
# 'ready' dibaca dari teks status, bukan dari rc
# ------------------------------------------------------------------

def test_rc_nol_tanpa_kata_ready_bukan_siap(monkeypatch):
    """rc 0 juga keluar untuk dataset yang ADA tapi masih diproses."""
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (0, "processing"))
    assert k._siap_dataset(AKUN, "u/ds", batas=30) is False


def test_status_error_tidak_ditunggu_sampai_habis(monkeypatch):
    panggil = []
    monkeypatch.setattr(k, "_kg",
                        lambda *a, **kw: (panggil.append(1), (0, "error"))[1])
    assert k._siap_dataset(AKUN, "u/ds", batas=99999) is False
    assert len(panggil) == 1, "status error jangan ditunggu, ia tak akan berubah"


def test_ready_diterima(monkeypatch):
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (0, "ready"))
    assert k._siap_dataset(AKUN, "u/ds", batas=30) is True


# ------------------------------------------------------------------
# unggah: gagal siap = gagal, dan JANGAN dicatat di ledger
# ------------------------------------------------------------------

def test_dataset_tak_pernah_siap_menggagalkan_training(tmp_path, monkeypatch):
    """Kernel tanpa dataset pasti gagal. Lebih baik berhenti di sini daripada
    membakar antrean GPU lalu mengeluh soal data.yaml."""
    monkeypatch.setattr(k, "_kg", lambda args, *a, **kw:
                        (1, "404") if args[:2] == ["datasets", "status"]
                        else (0, "ok"))
    with pytest.raises(RuntimeError, match="belum selesai memproses"):
        k._unggah_dataset(tmp_path, _versi(tmp_path), AKUN, "ds", "judul")


def test_ledger_tidak_ditulis_kalau_tak_pernah_siap(tmp_path, monkeypatch):
    """Inilah yang membuat percubaan ulang tak bisa menolong: sekali tercatat,
    reuse mengembalikannya tanpa memeriksa apa pun."""
    monkeypatch.setattr(k, "_kg", lambda args, *a, **kw:
                        (1, "404") if args[:2] == ["datasets", "status"]
                        else (0, "ok"))
    with pytest.raises(RuntimeError):
        k._unggah_dataset(tmp_path, _versi(tmp_path), AKUN, "ds", "judul")
    assert _ledger_punya(tmp_path) == {}, "dataset yang tak siap tercatat siap"


def test_dataset_siap_dicatat_dan_dikembalikan(tmp_path, monkeypatch):
    def fake(args, *a, **kw):
        if args[:2] == ["datasets", "status"]:
            return 0, "ready"
        return 0, "ok"
    monkeypatch.setattr(k, "_kg", fake)
    dsid = k._unggah_dataset(tmp_path, _versi(tmp_path), AKUN, "ds", "judul")
    assert dsid == "u/ds"
    assert _ledger_punya(tmp_path) == {"u:ds": "u/ds"}


def test_reuse_memeriksa_ulang_kesiapan(tmp_path, monkeypatch):
    """Entri ledger bukan surat jalan: kesiapannya diperiksa lagi."""
    led = k._baca_ledger(tmp_path)
    led.setdefault("dataset", {})["u:ds"] = "u/ds"
    k._tulis_ledger(tmp_path, led)

    unggah = []

    def fake(args, *a, **kw):
        if args[:2] == ["datasets", "status"]:
            return 0, "processing"          # ada, tapi belum siap
        if args[1] in ("create", "version"):
            unggah.append(args[1])
        return 0, "ok"
    monkeypatch.setattr(k, "_kg", fake)
    with pytest.raises(RuntimeError, match="belum selesai memproses"):
        k._unggah_dataset(tmp_path, _versi(tmp_path), AKUN, "ds", "judul")
    assert unggah, "reuse jalan terus tanpa memeriksa kesiapan"


# ------------------------------------------------------------------
# sesudah push: kernel benar-benar membawa datasetnya
# ------------------------------------------------------------------

def _fake_pull(isi):
    """_kg palsu yang menyajikan kernel-metadata.json berisi `isi`."""
    def fake(args, *a, **kw):
        if args[:2] == ["kernels", "pull"]:
            if isi is None:
                return 1, "gagal"
            d = Path(args[args.index("-p") + 1])
            (d / "kernel-metadata.json").write_text(json.dumps(isi))
        return 0, "ok"
    return fake


def test_kernel_tanpa_dataset_digagalkan(monkeypatch):
    """Persis bentuk kegagalan logo-v1: dataset_sources [''] ."""
    monkeypatch.setattr(k, "_kg", _fake_pull({"dataset_sources": [""]}))
    with pytest.raises(RuntimeError, match="TIDAK melampirkan dataset"):
        k._pastikan_sumber_terpasang(AKUN, "u/kern", ["u/ds"])


def test_kernel_dengan_dataset_lolos(monkeypatch):
    monkeypatch.setattr(k, "_kg", _fake_pull({"dataset_sources": ["u/ds", "u/cred"]}))
    k._pastikan_sumber_terpasang(AKUN, "u/kern", ["u/ds"])


def test_yang_tak_terperiksa_tidak_dituduh(monkeypatch):
    """Tarikan metadata yang gagal bukan bukti kernelnya rusak. Penjagaan yang
    menuduh tanpa bukti akan menggagalkan training yang sebenarnya sehat."""
    monkeypatch.setattr(k, "_kg", _fake_pull(None))
    k._pastikan_sumber_terpasang(AKUN, "u/kern", ["u/ds"])
    monkeypatch.setattr(k, "_kg", _fake_pull({"id": "u/kern"}))
    k._pastikan_sumber_terpasang(AKUN, "u/kern", ["u/ds"])


def test_sumber_kosong_tak_diperiksa(monkeypatch):
    def jangan(*a, **kw):
        raise AssertionError("tak perlu menarik metadata kalau tak minta apa-apa")
    monkeypatch.setattr(k, "_kg", jangan)
    k._pastikan_sumber_terpasang(AKUN, "u/kern", [])
    k._pastikan_sumber_terpasang(AKUN, "u/kern", [""])


# ------------------------------------------------------------------
# PESAN GALAT MENUNJUK SEBAB, BUKAN KE PERINGATAN YANG TAK TERKAIT
# ------------------------------------------------------------------
#
# `kernels status` cuma mengembalikan "KernelWorkerStatus.ERROR", dan teks
# CLI-nya diawali peringatan yang tak ada hubungannya sama sekali. Pesan gagal
# lama memotong 200 karakter TERAKHIR dari teks itu, jadi yang sampai ke layar
# persis dua hal yang tidak menjelaskan apa pun. Sebab aslinya duduk di log
# kernel, yang sudah diunduh dan tersimpan di .latih/L<n>/.

# Cuplikan APA ADANYA dari log kernel coca-cola L2 "logo-v1" yang gagal.
LOG_NYATA = """[{"stream_name":"stdout","time":0.82,"data":"== pasang ultralytics ==\\n"}
,{"stream_name":"stdout","time":12.27,"data":"CUDA_TERSEDIA True N_GPU 2\\n"}
,{"stream_name":"stderr","time":14.65,"data":"Traceback (most recent call last):\\n"}
,{"stream_name":"stderr","time":14.65,"data":"  File \\"/kaggle/src/script.py\\", line 73, in <module>\\n"}
,{"stream_name":"stderr","time":14.65,"data":"    assert ys, \\"data.yaml tak ketemu di /kaggle/input\\"\\n"}
,{"stream_name":"stderr","time":14.65,"data":"AssertionError: data.yaml tak ketemu di /kaggle/input\\n"}
,{"stream_name":"stderr","time":18.83,"data":"/usr/local/lib/python3.13/dist-packages/mistune.py:435: SyntaxWarning: invalid escape sequence\\n"}
,{"stream_name":"stderr","time":19.84,"data":"[NbConvertApp] Converting notebook __script__.ipynb to html\\n"}
,{"stream_name":"stderr","time":20.76,"data":"[NbConvertApp] Writing 302999 bytes to __results__.html\\n"}
]"""


def test_sebab_diambil_dari_log_kernel_sungguhan(tmp_path):
    """Yang harus muncul: AssertionError-nya. Bukan NbConvertApp, bukan
    SyntaxWarning, dan bukan soal versi `kaggle` yang usang."""
    (tmp_path / "annotate-coca-cola-l2-leg0.log").write_text(LOG_NYATA)
    assert k.sebab_dari_log(tmp_path) == \
        "AssertionError: data.yaml tak ketemu di /kaggle/input"


def test_gema_sumber_peringatan_tidak_ikut(tmp_path):
    """Baris SESUDAH sebuah peringatan adalah gema kode sumbernya, dan ia tak
    membawa penanda apa pun. Pada log sungguhan inilah yang bocor lebih dulu:
    `cells[i][c] = re.sub(...)` dari SyntaxWarning mistune."""
    (tmp_path / "a.log").write_text(json.dumps([
        {"stream_name": "stderr", "data": "AssertionError: yang benar\n"},
        {"stream_name": "stderr", "data": "mistune.py:435: SyntaxWarning: x\n"},
        {"stream_name": "stderr", "data": "  cells[i][c] = re.sub('x', '|', c)\n"},
    ]))
    assert k.sebab_dari_log(tmp_path) == "AssertionError: yang benar"


def test_tanpa_log_tidak_mengarang(tmp_path):
    """Kalau log tak ada atau tak terbaca, kembalikan kosong supaya pemanggil
    jatuh ke teks status. Menebak sebab lebih buruk daripada diam."""
    assert k.sebab_dari_log(tmp_path) == ""
    (tmp_path / "rusak.log").write_text("{bukan json")
    assert k.sebab_dari_log(tmp_path) == ""


def test_log_tanpa_stderr_kembalikan_kosong(tmp_path):
    (tmp_path / "a.log").write_text(json.dumps(
        [{"stream_name": "stdout", "data": "semua baik\n"}]))
    assert k.sebab_dari_log(tmp_path) == ""
