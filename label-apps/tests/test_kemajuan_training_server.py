"""Kemajuan training backend SERVER harus sampai ke UI, termasuk sebelum epoch.

LATAR BELAKANG. Menjelang tahap training di server clvision: "pastikan setiap
progressnya bisa masuk UI annotate, sinkron dan tidak terputus karena kemaren
kemaren sering terputus."

MASALAHNYA bukan pelaporan epoch -- itu sudah berjalan lewat results.csv yang
ditarik tiap 20 detik. Yang tidak terlaporkan adalah babak-babak SEBELUM epoch
pertama ada, dan justru babak itulah yang paling lama di backend ini:

    mengirim dataset puluhan ribu gambar lewat rsync
    menunggu giliran GPU remote, yang dipegang flock sampai 6 jam
    memuat model dan menelusuri dataset di sana

Selama semua itu results.csv belum ada sama sekali. Kartu di UI menunjukkan
"jalan" dengan bilah 0% yang tak bergerak -- dan dari layar, itu tidak bisa
dibedakan dari training yang putus. Ditanya berkali-kali justru karena TAMPAK
putus, padahal sedang bekerja.

DUA HAL yang dijaga di sini:

1. `tahap` -- kalimat pendek tentang apa yang sedang dikerjakan, dalam bahasa
   orang yang menunggu hasil, bukan istilah dalam (rsync, flock).
2. `terdengar` -- denyut yang ditulis tiap poll berhasil. Inilah yang
   memisahkan "sedang bekerja tetapi belum ada epoch" dari "penariknya sudah
   mati". Tanpa denyut, keduanya tampak sama persis.
"""
from __future__ import annotations

import pathlib

from app.services import latih, latih_server

JS = (pathlib.Path(__file__).resolve().parents[1]
      / "app" / "static" / "latih.js").read_text()


# ------------------------------------------------------- tahap dari keadaan

def test_tahap_menunggu_giliran_gpu_saat_log_remote_belum_ada(tmp_path):
    """flock menahan SEBELUM python jalan, dan keluarannya baru masuk
    train.log sesudah lock didapat. Log yang masih kosong berarti gilirannya
    belum datang."""
    assert "menunggu giliran GPU" in latih_server._tahap_dari_remote(tmp_path, 0)


def test_tahap_menyiapkan_saat_log_sudah_ada_tapi_epoch_nol(tmp_path):
    (tmp_path / "remote.log").write_text("Ultralytics 8.x ... scanning labels")
    t = latih_server._tahap_dari_remote(tmp_path, 0)
    assert "menyiapkan" in t and "GPU" not in t


def test_tahap_kosong_begitu_epoch_jalan(tmp_path):
    """Sesudah ada epoch, bilah kemajuannya sendiri yang bicara; kalimat tahap
    yang tetap menempel di situ cuma jadi kebisingan."""
    (tmp_path / "remote.log").write_text("x")
    assert latih_server._tahap_dari_remote(tmp_path, 3) == ""


# ------------------------------------------------------- tercatat & terbaca

def test_tahap_dan_denyut_tercatat_lalu_terbaca_status(tmp_path):
    ds = tmp_path / "proj"
    (ds / ".latih").mkdir(parents=True)
    rek = ds / ".latih" / "L1.json"
    rek.write_text('{"nomor": 1, "keadaan": "jalan", "pid": 999999999}')

    latih_server._tahap(ds, 1, "mengirim dataset v3 ke clvision RTX 3060")
    isi = latih.status(ds, 1)
    assert isi["tahap"] == "mengirim dataset v3 ke clvision RTX 3060"
    assert isi["terdengar"], "denyut tak tercatat"


def test_tahap_gagal_mencatat_tak_menggagalkan_training(tmp_path, monkeypatch):
    """Catatan tahap itu keterangan, bukan pekerjaan. Kalau ia melempar dan
    training ikut mati, yang ditambahkan untuk menenangkan orang justru jadi
    sebab baru kegagalan."""
    def meledak(*a, **k):
        raise OSError("disk penuh")
    monkeypatch.setattr(latih, "perbarui", meledak)
    latih_server._tahap(tmp_path, 1, "apa saja")      # tak boleh melempar


def test_status_selalu_punya_medan_itu(tmp_path):
    """UI membacanya tiap 4 detik; medan yang kadang hilang bikin kartu
    melempar di tengah render."""
    ds = tmp_path / "p2"
    (ds / ".latih").mkdir(parents=True)
    (ds / ".latih" / "L1.json").write_text('{"nomor": 1, "keadaan": "selesai"}')
    isi = latih.status(ds, 1)
    assert isi["tahap"] == "" and isi["terdengar"] == ""


# ------------------------------------------------------------------ sisi UI

def test_kartu_menampilkan_tahap():
    assert "function barisTahap(" in JS
    assert "${barisTahap(t)}" in JS, "baris tahap tak dipasang di kartu"


def test_diam_lama_disebut_terakhir_terdengar():
    i = JS.index("function barisTahap(")
    blok = JS[i:i + 1200]
    assert "terakhir terdengar" in blok
    assert "180" in blok, "ambang diam hilang"


def test_diam_hanya_berarti_sebelum_ada_epoch():
    """Begitu epoch mengalir, pencacah epoch itulah tanda hidupnya. Denyut
    yang menua di antara dua epoch panjang bukan kabar buruk, dan menyebutnya
    "terakhir terdengar dua jam lalu" pada training yang sehat justru membuat
    orang membatalkan pekerjaan yang baik-baik saja."""
    i = JS.index("function barisTahap(")
    blok = JS[i:i + 1200]
    assert "!t.epoch && umur != null" in blok


def test_tahap_tidak_disebut_untuk_training_yang_sudah_usai():
    i = JS.index("function barisTahap(")
    blok = JS[i:i + 400]
    assert "['antre', 'jalan'].includes(t.keadaan)" in blok


def test_bilah_bergerak_selama_ada_tahap():
    """Bilah 0% yang diam adalah inti keluhannya. Selama ada tahap, bilahnya
    memakai gaya 'bekerja' (meluncur) supaya terlihat hidup tanpa mengarang
    angka persen yang belum ada."""
    assert "ep1 || t.tahap ? ' tr-bar-kerja'" in JS
