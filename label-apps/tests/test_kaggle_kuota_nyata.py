"""
Sisa kuota GPU dibaca dari Kaggle, bukan ditebak ANNOTATE sendiri.

APA YANG SALAH SEBELUMNYA

Ledger ANNOTATE menjumlahkan lama tiap leg yang pernah dijalankannya, lalu
menguranginya dari 28 jam. Itu bukan kuota Kaggle, dan selisihnya besar.
Terukur 14 Desember 2026 dengan `kaggle quota`:

    akun               Kaggle   ledger ANNOTATE   kelebihan
    adityadarmawannn   11,51j   20,03j           +8,52j
    babangboboboy       0,01j    3,86j           +3,85j

babangboboboy cuma terpakai 36 DETIK (kernelnya mati di detik 14,65), tapi
ledger menagihnya 3,86 jam. Jadi tebakan yang meleset bukan sekadar angka
salah di layar: `_pilih_akun` memensiunkan akun yang sebenarnya masih penuh.

Kaggle menyediakan angkanya lewat `kaggle quota`, jadi itulah yang dipakai.
Ledger tetap jadi cadangan: kehilangan akses ke angka kuota tidak boleh
membuat training berhenti sama sekali.
"""
import json

import pytest

from app.services import latih_kaggle as k


# Keluaran APA ADANYA dari `kaggle quota --format json` (akun adityadarmawannn).
NYATA = json.dumps([
    {"resource": "GPU", "used": "11.51h", "remaining": "18.49h",
     "total": "30.00h", "refreshAt": "2026-12-19T00:00:00"},
    {"resource": "TPU", "used": "0.00h", "remaining": "20.00h",
     "total": "20.00h", "refreshAt": "2026-12-19T00:00:00"},
])

AKUN = {"user": "adityadarmawannn", "token": "t"}


@pytest.fixture(autouse=True)
def _cache_bersih():
    k._CACHE_KUOTA.clear()
    yield
    k._CACHE_KUOTA.clear()


# ------------------------------------------------------------------
# membaca angkanya
# ------------------------------------------------------------------

def test_jam_dibaca_dari_teks_kaggle():
    assert k._jam("11.51h") == 11.51
    assert k._jam("30.00h") == 30.0
    assert k._jam(None) is None and k._jam("abc") is None


def test_kuota_dibaca_dari_keluaran_sungguhan(monkeypatch):
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (0, NYATA))
    q = k.kuota_gpu(AKUN)
    assert q["pakai"] == 11.51 and q["sisa"] == 18.49 and q["total"] == 30.0
    assert q["refresh"] == "2026-12-19T00:00:00"


def test_baris_TPU_tidak_tertukar_dengan_GPU(monkeypatch):
    """Keluarannya memuat dua sumber daya; mengambil yang pertama saja bisa
    keliru kalau urutannya berubah."""
    terbalik = json.dumps(list(reversed(json.loads(NYATA))))
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (0, terbalik))
    assert k.kuota_gpu(AKUN)["sisa"] == 18.49


# ------------------------------------------------------------------
# tidak terbaca BUKAN berarti kuotanya nol
# ------------------------------------------------------------------

@pytest.mark.parametrize("jawab", [
    (1, "403 Forbidden"),                       # token/izin
    (0, ""),                                    # CLI lama tanpa perintah quota
    (0, "bukan json"),
    (0, json.dumps([{"resource": "TPU", "remaining": "20.00h"}])),  # tanpa GPU
])
def test_tak_terbaca_mengembalikan_None(monkeypatch, jawab):
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: jawab)
    assert k.kuota_gpu(AKUN) is None


def test_cache_menahan_panggilan_kedua(monkeypatch):
    """UI memanggil ini tiap muat halaman; tanpa cache tiap akun menambah
    satu panggilan jaringan."""
    n = [0]

    def fake(*a, **kw):
        n[0] += 1
        return 0, NYATA
    monkeypatch.setattr(k, "_kg", fake)
    k.kuota_gpu(AKUN); k.kuota_gpu(AKUN); k.kuota_gpu(AKUN)
    assert n[0] == 1
    k.kuota_gpu(AKUN, paksa=True)
    assert n[0] == 2


# ------------------------------------------------------------------
# yang menentukan pemilihan akun: angka NYATA
# ------------------------------------------------------------------

def _ledger_pakai(tmp_path, user, jam):
    k._catat_pakai(tmp_path, user, jam)


def test_akun_yang_ledgernya_keliru_tetap_dipakai(tmp_path, monkeypatch):
    """Kasus babangboboboy: ledger bilang 3,86 jam terpakai, Kaggle bilang
    0,01 jam. Akun itu harus tetap dipilih."""
    _ledger_pakai(tmp_path, "b", 3.86)
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (0, json.dumps(
        [{"resource": "GPU", "used": "0.01h", "remaining": "29.99h",
          "total": "30.00h"}])))
    assert k._pilih_akun(tmp_path, [{"user": "b", "token": "t"}])["user"] == "b"


def test_angka_nyata_yang_mepet_membuat_akun_dilewati(tmp_path, monkeypatch):
    """Sebaliknya juga harus benar: ledger bersih, tapi Kaggle bilang sisa
    tinggal sedikit, maka akunnya TIDAK dipakai."""
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (0, json.dumps(
        [{"resource": "GPU", "used": "29.00h", "remaining": "1.00h",
          "total": "30.00h"}])))
    assert k._pilih_akun(tmp_path, [{"user": "b", "token": "t"}]) is None


def test_kuota_tak_terbaca_jatuh_ke_ledger(tmp_path, monkeypatch):
    """Kehilangan akses ke angka kuota tidak boleh menghentikan training."""
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (1, "jaringan mati"))
    assert k._pilih_akun(tmp_path, [{"user": "b", "token": "t"}])["user"] == "b"
    # ...dan ledger tetap berlaku sebagai rem saat itu.
    _ledger_pakai(tmp_path, "b", k.KUOTA_MINGGU_JAM)
    assert k._pilih_akun(tmp_path, [{"user": "b", "token": "t"}]) is None


# ------------------------------------------------------------------
# layar harus menyebut ASAL angkanya
# ------------------------------------------------------------------

def test_baris_menyebut_sumber_kaggle(tmp_path, monkeypatch):
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (0, NYATA))
    b = k._baris_kuota({"user": "a", "token": "t"}, {}, tmp_path)
    assert b["sumber"] == "kaggle"
    assert b["sisa_jam"] == 18.49 and b["pakai_jam"] == 11.51
    assert b["kuota_jam"] == 30.0


def test_baris_menyebut_sumber_perkiraan(tmp_path, monkeypatch):
    """Dua angka yang tampil mirip tapi artinya berbeda jauh harus bisa
    dibedakan di layar."""
    monkeypatch.setattr(k, "_kg", lambda *a, **kw: (1, "gagal"))
    _ledger_pakai(tmp_path, "a", 5.0)
    b = k._baris_kuota({"user": "a", "token": "t"},
                       k._baca_ledger(tmp_path), tmp_path)
    assert b["sumber"] == "perkiraan"
    assert b["pakai_jam"] == 5.0
