"""
Kemajuan backend Server harus terbaca SEJAK EPOCH PERTAMA.

MASALAHNYA

Satu-satunya sumber kemajuan selama ini results.csv, dan ultralytics baru
menulis satu baris di situ ketika sebuah epoch SELESAI. Untuk coca-cola v2
(265.401 gambar, 16.543 batch per epoch, 2,0 it/s di RTX 3060) satu epoch
2,3 jam. Selama 2,3 jam itu kartu di UI menunjukkan "epoch 0", bilah 0%, dan
tahap "menyiapkan model dan membaca dataset di server" -- padahal modelnya
sudah lama jalan dan sedang mengiterasi batch ke-1105.

Dari layar, itu tidak bisa dibedakan dari training yang menggantung. Dan
memang berkali-kali disangka begitu.

Datanya sebenarnya sudah ada di sisi ini: train.log remote ditarik tiap poll
(20 detik) dan tiap barisnya menyebut epoch keberapa, batch keberapa dari
berapa, dan lajunya. Yang kurang cuma membacanya.

Baris contoh di bawah disalin APA ADANYA dari
~/annotate-train/L1-a4afb1/train.log di clvision, 12 Desember 2026, termasuk
kode escape ANSI-nya -- karena kode itulah yang membuat percobaan pertama
pola ini gagal mencocokkan apa pun.
"""
from pathlib import Path

import pytest

from app.services import latih_server as ls

# Disalin apa adanya, termasuk "\x1b[K" di awal dan "\r" pemisah pembaruan.
BARIS_LATIH = (
    "\x1b[K      1/400      4.92G      1.001       1.35      9.438    0.01747"
    "      1.066         12        640: 6% ╸──────────"
    " 1105/16543 2.0it/s 9:18<2:09:21"
)
BARIS_LATIH2 = BARIS_LATIH.replace("1105/16543", "3176/16543").replace("6%", "19%")
# Baris validasi akhir epoch: TIDAK punya kolom memori GPU di posisi itu, jadi
# ia tak boleh tertangkap -- kalau tertangkap, angka epoch bisa turun.
BARIS_VALIDASI = (
    "\x1b[K                 Class     Images  Instances      Box(P          R"
    "      mAP50  mAP50-95): 50% ━━── 3/6 4.1it/s 0:01<0:01"
)


def _tulis(tmp_path, *baris) -> Path:
    (tmp_path / "remote.log").write_text("\n".join(baris), encoding="utf-8")
    return tmp_path


def test_membaca_epoch_dan_batch_dari_baris_sungguhan(tmp_path):
    dl = _tulis(tmp_path, "Starting training...", BARIS_LATIH)
    m = ls.maju_remote(dl)
    assert m == {"epoch": 1, "epochs": 400, "batch": 1105,
                 "batch_total": 16543, "laju": 2.0, "persen": 6.7}, m


def test_memakai_pembaruan_terakhir(tmp_path):
    dl = _tulis(tmp_path, BARIS_LATIH, BARIS_LATIH2)
    assert ls.maju_remote(dl)["batch"] == 3176

    # Pembaruan dalam satu baris dipisah \r, bukan \n. Yang terakhir yang sah.
    (tmp_path / "remote.log").write_text(
        BARIS_LATIH + "\r" + BARIS_LATIH2, encoding="utf-8")
    assert ls.maju_remote(dl)["batch"] == 3176


def test_baris_validasi_tidak_tertangkap(tmp_path):
    """Kalau tertangkap, epoch terbaca 3 dari 6 dan angkanya mundur."""
    dl = _tulis(tmp_path, BARIS_LATIH2, BARIS_VALIDASI)
    m = ls.maju_remote(dl)
    assert m["epoch"] == 1 and m["batch"] == 3176, m


def test_log_tanpa_baris_kemajuan(tmp_path):
    assert ls.maju_remote(_tulis(tmp_path, "Ultralytics 8.4.0", "AMP checks")) is None
    assert ls.maju_remote(tmp_path / "tak-ada") is None


def test_hanya_ekor_berkas_yang_dibaca(tmp_path):
    """Log satu run bisa ratusan MB; membacanya utuh tiap 20 detik tak masuk akal."""
    besar = "x" * 400_000
    dl = _tulis(tmp_path, besar, BARIS_LATIH)
    assert ls.maju_remote(dl, ekor_byte=2000)["batch"] == 1105
    # Baris lama yang berada di LUAR ekor tidak boleh ikut terbaca.
    (tmp_path / "remote.log").write_text(
        BARIS_LATIH + "\n" + besar, encoding="utf-8")
    assert ls.maju_remote(dl, ekor_byte=2000) is None


def test_tahap_diam_begitu_epoch_pertama_jalan(tmp_path):
    """Tahap "menyiapkan model" tak boleh bertahan selama epoch pertama."""
    dl = _tulis(tmp_path, "memuat model")
    assert "menyiapkan model" in ls._tahap_dari_remote(dl, 0)
    _tulis(tmp_path, "memuat model", BARIS_LATIH)
    assert ls._tahap_dari_remote(dl, 0) == "", (
        "tahap masih mengaku menyiapkan model padahal batch sudah berjalan")


# ---------------------------------------------- sampai ke kartu di layar
import json
import os

from app.services import latih


@pytest.fixture(autouse=True)
def _poller_hidup(monkeypatch):
    """status() menandai run "hilang" kalau PID-nya tak hidup, dan PID pytest
    sendiri memang bukan proses training. Tanpa ini ketiga uji di bawah lolos
    secara hampa: seluruh blok kemajuan dilewati."""
    monkeypatch.setattr(latih, "hidup", lambda pid: True)


def _rekam(tmp_path, maju=None, keadaan="jalan", epochs=400) -> tuple:
    ds = tmp_path / "projek"
    (ds / ".latih").mkdir(parents=True)
    rek = {"nomor": 1, "nama": "uji", "versi": 1, "backend": "server",
           "keadaan": keadaan, "pid": os.getpid(), "par": {"epochs": epochs},
           "dibuat": "2026-12-12 17:03", "mulai_pada": "2026-12-12 17:03"}
    if maju is not None:
        rek["maju_remote"] = maju
    (ds / ".latih" / "L1.json").write_text(json.dumps(rek))
    latih.dir_latih(ds, 1).mkdir(parents=True, exist_ok=True)
    return ds, latih.dir_latih(ds, 1)


def test_kartu_menunjukkan_persen_sejak_epoch_pertama(tmp_path):
    """Inti perbaikannya: bilah bergerak tanpa menunggu epoch pertama selesai.

    results.csv sengaja TIDAK dibuat -- itulah keadaan selama epoch pertama,
    dan keadaan itu yang dulu membuat kartunya diam 2,3 jam.
    """
    ds, _dl = _rekam(tmp_path, {"epoch": 1, "epochs": 400, "batch": 3176,
                                "batch_total": 16543, "laju": 2.0,
                                "persen": 19.2})
    st = latih.status(ds, 1)
    assert st["epoch_berjalan"] == 1
    assert st["persen_epoch"] == 19.2, st["persen_epoch"]
    # Sisa dihitung dari batch yang belum dikerjakan + epoch penuh sesudahnya.
    sisa_harap = ((16543 - 3176) + 399 * 16543) / 2.0
    assert abs(st["sisa"] - sisa_harap) < 1.0, (st["sisa"], sisa_harap)
    assert st["maju_remote"]["batch"] == 3176


def test_tanpa_maju_remote_perilakunya_tak_berubah(tmp_path):
    """Backend lain dan training lama tidak boleh terpengaruh."""
    ds, _dl = _rekam(tmp_path)
    st = latih.status(ds, 1)
    assert st["persen_epoch"] is None
    assert st["maju_remote"] == {}
    assert st["berlalu_epoch"] is not None, "bilah 'sedang bekerja' hilang"


def test_maju_remote_basi_diabaikan(tmp_path):
    """Kalau results.csv sudah melewati angka di log, csv yang menang.

    Log ditarik tiap 20 detik; tepat sesudah sebuah epoch selesai, baris
    terakhirnya masih menyebut epoch yang BARU SAJA kelar. Memakainya akan
    membuat nomor epoch di kartu mundur satu.
    """
    ds, dl = _rekam(tmp_path, {"epoch": 2, "epochs": 400, "batch": 16543,
                               "batch_total": 16543, "laju": 2.0,
                               "persen": 100.0})
    (dl / "results.csv").write_text(
        "epoch,time,train/box_loss\n1,8271,1.0\n2,16542,0.9\n")
    st = latih.status(ds, 1)
    assert st["epoch"] == 2
    assert st["epoch_berjalan"] == 3, st["epoch_berjalan"]
    assert st["persen_epoch"] != 100.0, "angka epoch yang sudah kelar dipakai lagi"


def test_menyambung_menghitung_terpakai_dari_mulai_sungguhan():
    """t0 saat menyambung harus diundur ke saat training di remote mulai.

    Tanpa ini run yang sudah 30 jam berjalan dilaporkan baru beberapa menit,
    dan "Perkiraan sisa" ikut salah -- padahal angka itulah yang dipakai orang
    untuk memutuskan menunggu atau menghentikan.
    """
    src = Path("app/services/latih_server.py").read_text(encoding="utf-8")
    # Jangkar lewat komentarnya: "t0 = time.time()" juga muncul di dalam
    # skrip remote yang ditanam sebagai string, dan split polos mengambil yang
    # itu -- ujinya lalu memeriksa potongan kode yang salah.
    assert src.count("# Saat MENYAMBUNG, t0 diundur") == 1
    blok = (src.split("# Saat MENYAMBUNG, t0 diundur")[1]
               .split("bersihkan_remote = True")[0])
    assert "if sambung:" in blok
    assert 'remote_run") or {}).get("mulai")' in blok
    assert "strptime" in blok
    # Dan kegagalan membaca stempel tidak boleh menjatuhkan penariknya.
    assert "except (TypeError, ValueError)" in blok


# ------------------------------------------------- "Terpakai" di kartu jalan
# Soal yang sama, kolom yang lain. "Terpakai" dibaca dari kolom `time`
# results.csv, jadi selama epoch pertama ia nol: kartu coca-cola v2 menulis
# "Terpakai 0m" tepat di sebelah "Perkiraan sisa 918j 22m", padahal
# trainingnya sudah setengah hari berjalan.

from datetime import datetime, timedelta


def _geser_mulai(ds, *, lalu_jam=None, remote_lalu_jam=None):
    """Tulis ulang waktu mulai di record, relatif terhadap sekarang."""
    p = latih.berkas_latih(ds, 1)
    rek = json.loads(p.read_text())
    fmt = "%Y-%m-%d %H:%M"
    if lalu_jam is not None:
        rek["mulai_pada"] = (datetime.now()
                             - timedelta(hours=lalu_jam)).strftime(fmt)
    if remote_lalu_jam is not None:
        rek["remote_run"] = {
            "host": "u@h", "dir": "/t", "run_id": "x",
            "mulai": (datetime.now()
                      - timedelta(hours=remote_lalu_jam)).strftime(fmt)}
    p.write_text(json.dumps(rek))


def test_terpakai_dari_waktu_dinding_selama_epoch_pertama(tmp_path):
    ds, _dl = _rekam(tmp_path, {"epoch": 1, "epochs": 400, "batch": 3176,
                                "batch_total": 16543, "laju": 2.0,
                                "persen": 19.2})
    _geser_mulai(ds, lalu_jam=11)
    st = latih.status(ds, 1)
    assert abs(st["detik"] - 11 * 3600) < 120, st["detik"]


def test_terpakai_memakai_mulai_remote_bukan_mulai_penarik(tmp_path):
    """Sesudah disambung ulang, yang benar adalah kapan REMOTE mulai.

    Penariknya baru dijalankan berjam-jam kemudian, dan menghitung dari situ
    membuat "Terpakai" jauh lebih kecil daripada yang sebenarnya.
    """
    ds, _dl = _rekam(tmp_path, {"epoch": 1, "epochs": 400, "batch": 4954,
                                "batch_total": 16543, "laju": 2.0,
                                "persen": 29.9})
    _geser_mulai(ds, lalu_jam=1, remote_lalu_jam=11)
    st = latih.status(ds, 1)
    assert abs(st["detik"] - 11 * 3600) < 120, st["detik"]


def test_terpakai_tidak_pernah_dipakai_menaksir_sisa(tmp_path):
    """Angka waktu dinding tidak boleh menyusup ke taksiran.

    Taksiran sisa hanya sah dari epoch yang betul-betul terjadi (atau dari
    laju batch yang terukur). Kalau waktu dinding ikut dibagi jumlah epoch,
    waktu antre dan waktu unggah dataset ikut terhitung sebagai waktu latih.
    """
    ds, _dl = _rekam(tmp_path)          # tanpa maju_remote, tanpa results.csv
    _geser_mulai(ds, lalu_jam=11)
    st = latih.status(ds, 1)
    assert abs(st["detik"] - 11 * 3600) < 120, st["detik"]
    assert st["sisa"] == 0.0, st["sisa"]


def test_results_csv_tetap_menang_untuk_terpakai(tmp_path):
    ds, dl = _rekam(tmp_path)
    (dl / "results.csv").write_text(
        "epoch,time,metrics/mAP50(B)\n1,900.0,0.5\n2,1800.0,0.6\n")
    _geser_mulai(ds, lalu_jam=11)
    st = latih.status(ds, 1)
    assert st["detik"] == 1800.0, st["detik"]


def test_run_yang_sudah_berhenti_tidak_diberi_waktu_dinding(tmp_path):
    """Run selesai/gagal tanpa results.csv tetap "belum ada angka".

    Di situ waktu dinding sejak mulai bukan "waktu terpakai", sebab run-nya
    bisa sudah berhenti sejak lama.
    """
    ds, _dl = _rekam(tmp_path, keadaan="gagal")
    _geser_mulai(ds, lalu_jam=11)
    assert latih.status(ds, 1)["detik"] == 0.0


def test_galat_basi_dibersihkan_saat_run_kembali_jalan():
    """Pesan gagal lama tidak boleh jadi sebab kegagalan yang berikutnya."""
    src = Path(ls.__file__).read_text()
    potong = src.split('keadaan="jalan"')
    assert len(potong) == 2, "tempat keadaan 'jalan' diset berubah"
    assert 'galat=""' in potong[1][:160], potong[1][:160]
