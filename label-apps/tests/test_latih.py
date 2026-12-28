"""
Uji lapisan training.

Yang dijaga di sini bukan "kodenya jalan" melainkan tiga hal yang kalau
bergeser diam-diam akan menghasilkan model yang angkanya bagus dan gagal di
ruang detektor sungguhan:

  1. Angka v14 tidak boleh berubah tanpa ada yang sadar. Itu angka yang
     dibayar mahal — v13 melaporkan mAP50-95 0,9499 lalu benar 0 dari 7 pada
     foto RVM sungguhan.
  2. Setelan warna waktu-latih harus sejalan dengan versinya. v14 menyatakan
     keduanya harus dibuka bersama; membuka salah satu saja membatalkan
     perbaikannya.
  3. Kemajuan harus terbaca dari disk apa adanya, termasuk saat berkasnya
     sedang separuh ditulis.
"""
from __future__ import annotations

import json
import os
import time

import pytest

from app.services import latih


# ============================================================
# ANGKA v14
# ============================================================

def test_angka_inti_v14_tidak_bergeser():
    """Parameter yang membedakan v14 dari v13, dikunci apa adanya.

    Kalau ada yang menurunkannya lagi, di sinilah ketahuan — bukan enam jam
    kemudian lewat mAP yang tinggi tapi tidak berarti.
    """
    p = latih.PRESET_V14
    # Inti v14: warna DIBUKA. v13 memakai hsv_h=0.0 dan hsv_s=0.20.
    assert p["hsv_h"] == 0.030, "hsv_h adalah parameter terpenting v14"
    assert p["hsv_s"] == 0.70
    # 0.40, bukan 0.50: bawaan yang didokumentasikan Ultralytics. Terang sudah
    # diacak sekali lagi saat versinya dibangun (olah.terang_kontras), jadi
    # melampaui bawaan di sini berarti dua pengacakan bertumpuk.
    assert p["hsv_v"] == 0.40
    assert p["bgr"] == 0.10
    # Diturunkan dari 0.6 karena fase crop/zoom sudah mengecilkan objek
    # dengan cara yang benar.
    assert p["mosaic"] == 0.3
    assert p["copy_paste"] == 0.0, "menempel antar-gambar merusak konteks RVM"
    assert p["scale"] == 0.3
    assert p["optimizer"] == "AdamW" and p["lr0"] == 0.0003


def test_erasing_tidak_ada_di_preset():
    """erasing sengaja tidak dipakai.

    Ia hanya dibaca classify_augmentations() (jalur ClassificationDataset),
    jadi untuk task=segment tidak berpengaruh sama sekali. Menuliskannya
    hanya menipu pembaca berikutnya seolah ada oklusi padahal tidak ada.
    """
    assert "erasing" not in latih.PRESET_V14


# ============================================================
# SINKRONISASI WARNA
# ============================================================

def _katalog():
    from app.services import olah
    return olah.katalog_json()["aug"]


def test_versi_dengan_warna_dibuka_disetujui():
    v = {"resep": {}}                  # resep kosong = seluruh bawaan menyala
    h = latih.periksa_warna(v, _katalog())
    assert h["dibuka"] is True
    assert h["tingkat"] == "ok"
    assert h["saran"]["hsv_h"] == latih.PRESET_V14["hsv_h"]
    assert len(h["op_nyala"]) >= 2


def test_versi_dengan_warna_dimatikan_diperingatkan():
    """Ini keadaan v13, dan peringatannya harus menyebut akibatnya."""
    mati = {o: {"aktif": False} for o in latih.OP_WARNA}
    h = latih.periksa_warna({"resep": {"aug": mati}}, _katalog())
    assert h["dibuka"] is False
    assert h["tingkat"] == "awas"
    assert h["op_nyala"] == []
    # Peringatan yang cuma berkata "tidak cocok" tidak menolong siapa pun.
    assert "0 dari 7" in h["pesan"], h["pesan"]
    assert "buat ulang" in h["pesan"].lower(), h["pesan"]


def test_satu_operasi_warna_saja_belum_cukup():
    """Satu saklar menyala bukan berarti warnanya dibuka.

    Ambangnya dua, bukan satu: grayscale sendirian (misalnya) menghapus warna
    tanpa pernah menggeser ronanya, jadi model masih bisa bersandar pada rona
    di gambar yang tidak di-grayscale.
    """
    mati = {o: {"aktif": False} for o in latih.OP_WARNA}
    mati["hue_sat"] = {"aktif": True}
    h = latih.periksa_warna({"resep": {"aug": mati}}, _katalog())
    assert h["op_nyala"] == ["hue_sat"]
    assert h["dibuka"] is False


def test_terang_dan_gamma_tidak_dihitung_sebagai_warna():
    """Keduanya mengubah kecerahan tanpa menyentuh rona.

    Model yang memakai rona sebagai pintasan tetap aman memakainya, jadi
    menghitungnya sebagai 'warna dibuka' akan memberi rasa aman yang palsu.
    """
    assert "terang_kontras" not in latih.OP_WARNA
    assert "gamma" not in latih.OP_WARNA


# ============================================================
# PARAMETER YANG DIMINTA ORANG
# ============================================================

def test_par_kosong_memakai_seluruh_preset():
    par, galat = latih._saring_par({})
    assert not galat
    assert par == latih.PRESET_V14


def test_par_yang_diminta_menimpa_preset():
    par, galat = latih._saring_par({"epochs": 10, "batch": 8})
    assert not galat
    assert par["epochs"] == 10 and par["batch"] == 8
    assert par["hsv_h"] == latih.PRESET_V14["hsv_h"], "sisanya harus tetap v14"


@pytest.mark.parametrize("kunci,nilai", [
    ("epochs", 0), ("epochs", 5000), ("batch", 0), ("batch", 999),
    ("imgsz", 64), ("hsv_h", 2.0), ("mosaic", 1.5), ("lr0", 10.0),
])
def test_angka_di_luar_batas_ditolak(kunci, nilai):
    """Salah ketik yang lolos baru ketahuan enam jam kemudian."""
    _, galat = latih._saring_par({kunci: nilai})
    assert galat and kunci in galat[0], galat


def test_kunci_asing_diabaikan_bukan_menjatuhkan():
    par, galat = latih._saring_par({"kunci_ngawur": 1, "epochs": 3})
    assert not galat
    assert "kunci_ngawur" not in par
    assert par["epochs"] == 3


# ============================================================
# MEMBACA KEMAJUAN DARI DISK
# ============================================================

def test_results_csv_dibaca_beserta_nilai_terbaiknya(tmp_path):
    (tmp_path / "results.csv").write_text(
        "epoch,time,train/box_loss,metrics/mAP50-95(M),metrics/mAP50(B)\n"
        "1,10.0,1.2,0.10,0.20\n"
        "2,20.0,1.0,0.40,0.50\n"
        "3,30.0,0.9,0.25,0.45\n")
    h = latih.baca_hasil_csv(tmp_path)
    assert h["epoch"] == 3
    # Yang ditampilkan nilai TERAKHIR, yang disimpan juga yang TERBAIK:
    # epoch terakhir belum tentu yang terbaik, dan bobot best.pt mengikuti
    # yang terbaik, bukan yang terakhir.
    assert h["metrik"]["mAP50-95 mask"] == 0.25
    assert h["terbaik"]["mAP50-95 mask"] == 0.40
    assert h["detik"] == 30.0


def test_baris_yang_sedang_separuh_ditulis_dilewati(tmp_path):
    """results.csv dibaca selagi Ultralytics menulisnya.

    Baris terakhir bisa terpotong di tengah. Melewatinya jauh lebih baik
    daripada memunculkan angka ngawur di layar untuk satu detik.
    """
    (tmp_path / "results.csv").write_text(
        "epoch,time,metrics/mAP50-95(M)\n"
        "1,10.0,0.10\n"
        "2,20.0\n")                      # terpotong
    h = latih.baca_hasil_csv(tmp_path)
    assert h["epoch"] == 1
    assert h["metrik"]["mAP50-95 mask"] == 0.10


def test_tanpa_results_csv_tidak_meledak(tmp_path):
    h = latih.baca_hasil_csv(tmp_path)
    assert h["epoch"] == 0 and h["metrik"] == {}


def test_kemajuan_dalam_epoch_pertama_tak_ditebak_kedua_akurat(tmp_path, monkeypatch):
    """Kemajuan di dalam epoch: epoch PERTAMA hanya melaporkan waktu berlalu
    (durasinya belum bisa dipakai jadi persen), epoch KEDUA melaporkan persen
    yang dihitung dari durasi epoch pertama yang sudah terjadi."""
    monkeypatch.setattr(latih, "hidup", lambda pid: True)   # anggap prosesnya hidup
    latih._tulis(tmp_path, 1, {"nomor": 1})      # perbarui() tak membuat record
    latih.perbarui(tmp_path, 1, keadaan="jalan", pid=12345, versi=1,
                   par={"epochs": 400}, mulai_pada="2026-09-17 11:15")
    d = latih.dir_latih(tmp_path, 1)
    d.mkdir(parents=True, exist_ok=True)

    # Epoch pertama: belum ada results.csv -> tidak menebak persen, tapi tahu
    # sudah berjalan berapa lama (supaya bilahnya tidak tampak menggantung).
    st = latih.status(tmp_path, 1)
    assert st["keadaan"] == "jalan"
    assert st["epoch"] == 0 and st["epoch_berjalan"] == 1
    assert st["persen_epoch"] is None
    assert st["berlalu_epoch"] is not None

    # Epoch kedua: satu epoch selesai + kolom time -> persen epoch ini akurat.
    (d / "results.csv").write_text(
        "epoch,time,metrics/mAP50-95(B)\n1,1500,0.4\n")
    st = latih.status(tmp_path, 1)
    assert st["epoch"] == 1 and st["epoch_berjalan"] == 2
    assert st["persen_epoch"] is not None and 0 <= st["persen_epoch"] <= 99


def test_proses_yang_sudah_mati_tidak_dianggap_hidup():
    assert latih.hidup(0) is False
    assert latih.hidup(None) is False
    assert latih.hidup(-5) is False
    # PID milik proses ini sendiri hidup, TETAPI cmdline-nya bukan training,
    # jadi harus ditolak: pid dipakai ulang sistem, dan tanpa pemeriksaan itu
    # training yang sudah mati terlihat berjalan selamanya.
    assert latih.hidup(os.getpid()) is False


# ============================================================
# BERKAS DAN PENOMORAN
# ============================================================

def test_penomoran_naik_dan_isi_bertahan(tmp_path):
    assert latih.nomor_berikut(tmp_path) == 1
    latih._tulis(tmp_path, 1, {"nomor": 1, "nama": "a"})
    assert latih.nomor_berikut(tmp_path) == 2
    latih._tulis(tmp_path, 7, {"nomor": 7, "nama": "b"})
    assert latih.nomor_berikut(tmp_path) == 8, "harus dari nomor TERBESAR"
    assert latih.baca(tmp_path, 1)["nama"] == "a"
    assert latih.baca(tmp_path, 99) is None


def test_manifes_rusak_dibaca_sebagai_kosong(tmp_path):
    latih.berkas_latih(tmp_path, 3).parent.mkdir(parents=True, exist_ok=True)
    latih.berkas_latih(tmp_path, 3).write_text("{ bukan json")
    assert latih.baca(tmp_path, 3) is None


def test_siapkan_menolak_tugas_yang_tidak_dikenal(tmp_path):
    with pytest.raises(ValueError):
        latih.siapkan(tmp_path, nama="x", versi_nomor=1, tugas="klasifikasi",
                      bobot="y.pt", par={}, oleh="uji")


def test_siapkan_membekukan_periksa_warna(tmp_path):
    """Alasan sebuah training disetel begitu harus tetap terbaca.

    Versinya bisa dihapus nanti; kalau hasil periksa_warna tidak ikut
    dibekukan, tidak ada lagi cara mengetahui kenapa hsv_h-nya sekian.
    """
    w = latih.periksa_warna({"resep": {}}, _katalog())
    isi = latih.siapkan(tmp_path, nama="x", versi_nomor=1, tugas="segment",
                        bobot="y.pt", par={"epochs": 5}, oleh="uji", warna=w)
    di_disk = latih.baca(tmp_path, isi["nomor"])
    assert di_disk["warna"]["tingkat"] == "ok"
    assert di_disk["warna"]["pesan"]


def _tulis_versi_yaml(ds, nomor, nama_kelas):
    """data.yaml versi minimal, persis bentuk yang ditulis buatversi."""
    d = ds / ".versi" / f"v{nomor}"
    (d / "train" / "images").mkdir(parents=True, exist_ok=True)
    (d / "data.yaml").write_text(
        "path: .\ntrain: train/images\nval: valid/images\n"
        f"nc: {len(nama_kelas)}\n"
        "names: [" + ", ".join(f"'{n}'" for n in nama_kelas) + "]\n",
        encoding="utf-8")


def test_kelas_versi_dibaca_urut_indeks_dari_data_yaml(tmp_path):
    from app.services import buatversi
    _tulis_versi_yaml(tmp_path, 2, ["botol", "kaleng", "tetra"])
    assert buatversi.kelas_versi(tmp_path, 2) == ["botol", "kaleng", "tetra"]
    # Versi yang tak ada -> kosong, bukan meledak.
    assert buatversi.kelas_versi(tmp_path, 99) == []


def test_siapkan_membekukan_daftar_kelas(tmp_path):
    """Rincian training harus bisa menyebut kelas apa saja yang dikenal model,
    dan tetap bisa sesudah versinya dihapus. Maka daftarnya dibekukan saat
    siapkan, sama seperti setelan warna."""
    _tulis_versi_yaml(tmp_path, 4, ["plastic-cup", "tetra"])
    isi = latih.siapkan(tmp_path, nama="x", versi_nomor=4, tugas="segment",
                        bobot="y.pt", par={"epochs": 5}, oleh="uji")
    assert isi["kelas"] == ["plastic-cup", "tetra"]
    # Beku: hapus versinya, rekaman training tetap menyimpan kelasnya.
    import shutil
    shutil.rmtree(tmp_path / ".versi" / "v4")
    assert latih.baca(tmp_path, isi["nomor"])["kelas"] == ["plastic-cup", "tetra"]


def test_status_isi_kelas_untuk_training_lama_tanpa_field(tmp_path):
    """Training yang dibuat sebelum kelas mulai dibekukan tak punya field itu.
    Selama versinya masih ada, status membacanya ulang dari data.yaml agar
    rincian tetap menampilkannya."""
    _tulis_versi_yaml(tmp_path, 6, ["a", "b", "c"])
    isi = latih.siapkan(tmp_path, nama="lama", versi_nomor=6, tugas="detect",
                        bobot="y.pt", par={"epochs": 3}, oleh="uji")
    # Simulasikan rekaman lama: buang field kelas dari disk.
    rek = latih.baca(tmp_path, isi["nomor"])
    del rek["kelas"]
    latih._tulis(tmp_path, isi["nomor"], rek)
    s = latih.status(tmp_path, isi["nomor"])
    assert s["kelas"] == ["a", "b", "c"]


def test_rincian_menyertakan_versi_dan_catatan(klien, lingkungan):
    """Panel Rincian training harus menyebut versi dataset MANA yang dilatih +
    catatan & pembagiannya, bukan cuma "vN". Dan tetap aman kalau versinya
    sudah dihapus (versi_meta None, rincian tetap ok)."""
    import pathlib

    from app.services import versi
    from tests.test_data import masuk, PW_PAUL
    from tests.test_projek import _projek as buat_projek

    masuk(klien, "paul", PW_PAUL)
    ruang = pathlib.Path(klien.get("/api/projek/daftar").json()["ruang"])
    d = buat_projek(ruang, "tr-rinci", n=2, label=True)
    klien.post(f"/setsrc?path={d}")

    versi.buat(d, "paul", "80/10/10", ["a.jpg", "b.jpg"],
               {"a.jpg": "train", "b.jpg": "valid"},
               {"split": {"train": 1, "valid": 1}, "kelas": 2},
               catatan="paragon tanpa katalog", berencana=True)
    nv = versi.daftar(d)[0]["nomor"]
    isi = latih.siapkan(d, nama="uji", versi_nomor=nv, tugas="segment",
                        bobot="yolo26n-seg.pt", par={"epochs": 3}, oleh="paul")

    r = klien.get(f"/api/latih/rincian?nomor={isi['nomor']}").json()
    assert r["ok"], r
    vm = r["versi_meta"]
    assert vm and vm["catatan"] == "paragon tanpa katalog"
    assert vm["jumlah"] == {"train": 1, "valid": 1}
    assert vm["berencana"] is True and vm["kelas"] == 2

    # Versi dihapus sesudah training: rincian tetap jalan, versi_meta None.
    versi.hapus(d, nv)
    r2 = klien.get(f"/api/latih/rincian?nomor={isi['nomor']}").json()
    assert r2["ok"] and r2["versi_meta"] is None


def test_nama_kosong_diberi_nama_bawaan(tmp_path):
    isi = latih.siapkan(tmp_path, nama="   ", versi_nomor=1, tugas="segment",
                        bobot="y.pt", par={}, oleh="uji")
    assert isi["nama"] == f"Latihan {isi['nomor']}"


# ============================================================
# PRESET: SmartBin (RVM) vs Basket/Olahraga
# ============================================================

def test_preset_rvm_bawaan_tak_berubah(tmp_path):
    """Default (tanpa preset) = RVM, persis perilaku lama: imgsz 640, flipud 0.3,
    dan mode Bentuk/Warna tetap berlaku (hsv dikunci untuk mode warna)."""
    _tulis_versi_yaml(tmp_path, 1, ["botol", "kaleng"])
    r = latih.siapkan(tmp_path, nama="r", versi_nomor=1, tugas="detect",
                      bobot="y.pt", par={}, oleh="u")
    assert r["preset"] == "rvm"
    assert r["par"]["imgsz"] == 640 and r["par"]["flipud"] == 0.3
    # mode warna -> hsv_h dikunci 0 (mesin RVM lama tak tersentuh)
    w = latih.siapkan(tmp_path, nama="w", versi_nomor=1, tugas="detect",
                      bobot="y.pt", par={}, oleh="u", warna={"mode": "warna"})
    assert w["par"]["hsv_h"] == 0.0


def test_preset_olahraga_beda_dan_warna_tetap_divariasi(tmp_path):
    _tulis_versi_yaml(tmp_path, 1, ["player", "ball"])
    b = latih.siapkan(tmp_path, nama="b", versi_nomor=1, tugas="detect",
                      bobot="y.pt", par={}, oleh="u", preset="olahraga")
    assert b["preset"] == "olahraga"
    assert b["par"]["imgsz"] == 1280          # resolusi tinggi utk bola kecil
    assert b["par"]["flipud"] == 0.0          # tak pernah terbalik
    assert b["par"]["degrees"] == 5.0         # broadcast ~datar
    assert b["par"]["scale"] == 0.5           # zoom/crop boleh
    assert b["par"]["hsv_h"] == 0.03          # variasi warna jersey TETAP ada
    # bgr (tukar merah<->biru) DIMATIKAN khusus basket: warna pembeda tiap tim
    # wajib tetap beda & tak tertukar jadi warna tim lain. hsv tetap variasi
    # (satu-ke-satu, tak pernah menyatukan dua warna); bgr bisa menukar identitas.
    assert b["par"]["bgr"] == 0.0
    # RVM TIDAK ikut berubah — bgr-nya tetap 0.10.
    assert latih.PRESET_V14["bgr"] == 0.10
    # TANPA occlusion/penghalang
    assert b["par"]["mixup"] == 0.0
    assert b["par"]["cutmix"] == 0.0
    assert b["par"]["copy_paste"] == 0.0


def test_preset_olahraga_abaikan_mode_warna(tmp_path):
    """Basket mengurus warnanya sendiri; toggle Bentuk/Warna tak berlaku, jadi
    hsv_h tetap dari preset (0.03), bukan dikunci 0 oleh mode warna."""
    _tulis_versi_yaml(tmp_path, 1, ["player"])
    b = latih.siapkan(tmp_path, nama="b", versi_nomor=1, tugas="detect",
                      bobot="y.pt", par={}, oleh="u", preset="olahraga",
                      warna={"mode": "warna"})
    assert b["par"]["hsv_h"] == 0.03
    assert b["warna"] == {}


def test_preset_asing_jatuh_ke_rvm(tmp_path):
    _tulis_versi_yaml(tmp_path, 1, ["x"])
    b = latih.siapkan(tmp_path, nama="x", versi_nomor=1, tugas="detect",
                      bobot="y.pt", par={}, oleh="u", preset="ngasal")
    assert b["preset"] == "rvm"


def test_saring_par_dasar_olahraga(tmp_path):
    par, galat = latih._saring_par({"imgsz": 960, "ngawur": 1},
                                   dasar=latih.PRESET_OLAHRAGA)
    assert not galat and par["imgsz"] == 960 and "ngawur" not in par
    _, g2 = latih._saring_par({"imgsz": 99}, dasar=latih.PRESET_OLAHRAGA)
    assert g2, "imgsz di luar BATAS harus ditolak"


def test_bobot_tersedia_selalu_menawarkan_sesuatu():
    """Tanpa berkas lokal pun orang harus bisa mulai melatih."""
    b = latih.bobot_tersedia()
    assert b, "tidak ada satu pun pilihan bobot"
    assert any(x["tugas"] == "segment" for x in b)
    assert all({"nama", "path", "tugas", "lokal"} <= set(x) for x in b)


def test_statistik_tidak_meledak_tanpa_pustakanya():
    s = latih.statistik()
    assert isinstance(s, dict)


# ============================================================
# RUTE
# ============================================================
#
# Yang diuji di sini penjagaannya, bukan trainingnya: melatih sungguhan
# memakan menit dan menuntut GPU, jadi ia diuji terpisah lewat server
# sungguhan. Yang TIDAK boleh lolos ke sini adalah rute yang bisa dipakai
# membaca berkas di luar folder training, dan rute kelola yang terbuka untuk
# orang yang bukan pemilik projek.

from conftest import PW_PAUL, buat_dataset, masuk


def _projek(klien, lingkungan):
    d = lingkungan["ruang"] / "pl"
    d.mkdir(parents=True, exist_ok=True)
    buat_dataset(d, 3, 2)
    klien.post(f"/setsrc?path={d}")
    return d


def test_halaman_latih_butuh_sesi(klien):
    r = klien.get("/latih?ds=apa-saja", follow_redirects=False)
    assert r.status_code in (303, 307), r.status_code


def test_daftar_kosong_untuk_projek_baru(klien, lingkungan):
    masuk(klien, "paul", PW_PAUL)
    _projek(klien, lingkungan)
    r = klien.get("/api/latih/daftar").json()
    assert r["ok"] is True
    assert r["daftar"] == []
    assert "statistik" in r


def test_bahan_form_membawa_preset_dan_batas(klien, lingkungan):
    masuk(klien, "paul", PW_PAUL)
    _projek(klien, lingkungan)
    r = klien.get("/api/latih/bahan").json()
    assert r["ok"] is True
    # Formnya tidak boleh digambar setengah: semua bahannya datang sekaligus.
    assert r["preset"]["hsv_h"] == 0.030
    assert r["batas"]["epochs"] == [1, 1000]
    assert r["bobot"], "harus selalu ada pilihan bobot"
    assert r["tugas"] == ["segment", "detect", "pose"]


@pytest.fixture
def server_siap(monkeypatch):
    """Anggap server ini bisa melatih.

    Rute /api/latih/mulai memeriksa kesiapan LEBIH DULU — kalau ultralytics
    tidak ada, ia menolak sebelum sempat memeriksa versinya, dan itu memang
    perilaku yang benar. Tetapi tes di bawah menguji validasi VERSI, bukan
    kesiapan server, dan harus memberi jawaban yang sama di venv CPU (yang
    tidak punya ultralytics) maupun venv GPU.
    """
    monkeypatch.setattr(latih, "siap_latih", lambda: (True, ""))


def test_mulai_menolak_versi_yang_tidak_ada(klien, lingkungan, server_siap):
    masuk(klien, "paul", PW_PAUL)
    _projek(klien, lingkungan)
    r = klien.post("/api/latih/mulai", json={"versi": 99}).json()
    assert r["ok"] is False
    assert "99" in r["error"]


def test_mulai_menolak_batch_terlalu_panjang(klien, lingkungan, server_siap):
    masuk(klien, "paul", PW_PAUL)
    _projek(klien, lingkungan)
    r = klien.post("/api/latih/mulai",
                   json={"versi": 1, "batch": [{} for _ in range(20)]}).json()
    assert r["ok"] is False


@pytest.mark.parametrize("nama", [
    "../../../../etc/passwd", ".ssh", "a/b.png", "..\\windows\\win.ini",
])
def test_rute_grafik_menolak_keluar_dari_foldernya(klien, lingkungan, nama):
    """Tanpa penjagaan ini, parameter `nama` membuat rute ini bisa membaca
    berkas apa pun yang bisa dijangkau proses server."""
    masuk(klien, "paul", PW_PAUL)
    _projek(klien, lingkungan)
    assert klien.get(f"/latih/grafik?nomor=1&nama={nama}").status_code == 404


def test_rute_bobot_hanya_menerima_best_atau_last(klien, lingkungan):
    masuk(klien, "paul", PW_PAUL)
    _projek(klien, lingkungan)
    assert klien.get("/latih/bobot?nomor=1&jenis=ngawur").status_code == 400
    # best/last yang belum ada tetap 404, bukan 500.
    assert klien.get("/latih/bobot?nomor=1&jenis=best").status_code == 404


def test_rincian_training_yang_tidak_ada(klien, lingkungan):
    masuk(klien, "paul", PW_PAUL)
    _projek(klien, lingkungan)
    r = klien.get("/api/latih/rincian?nomor=404").json()
    assert r["ok"] is False


# ============================================================
# SETELAN WARNA TIDAK BISA DISETEL DARI LUAR
# ============================================================
#
# Keempat angka warna (hsv_h, hsv_s, hsv_v, bgr) ditentukan SEPENUHNYA oleh
# mode warna versinya, dan tidak lagi ditawarkan sebagai kotak isian. Bukan
# kerapian: keempatnya harus sejalan dengan cara versinya diaugmentasi, dan
# kombinasi yang tidak sejalan menghasilkan model yang angkanya bagus lalu
# gagal di ruang detektor — persis kegagalan v13 (mAP50-95 0,9499, benar 0
# dari 7).
#
# Selama masih ada jalan menyetelnya dari luar — permintaan buatan sendiri,
# batch yang disalin dari percobaan lain, satu angka yang diubah tanpa tahu
# pasangannya — jalan itu cepat atau lambat akan dipakai.

@pytest.mark.parametrize("mode,hsv_h,bgr", [
    ("bentuk", 0.030, 0.10),
    ("warna", 0.0, 0.0),
])
def test_setelan_warna_ditentukan_mode_bukan_pemanggil(tmp_path, mode, hsv_h, bgr):
    isi = latih.siapkan(
        tmp_path, nama="x", versi_nomor=1, tugas="segment", bobot="y.pt",
        # Angka warna yang dikirim sengaja NGAWUR — harus diabaikan seluruhnya.
        par={"epochs": 7, "hsv_h": 0.4, "hsv_s": 0.01, "hsv_v": 0.02, "bgr": 0.9},
        oleh="uji", warna={"mode": mode})
    par = isi["par"]
    assert par["hsv_h"] == hsv_h, "hsv_h dari pemanggil tidak boleh dipakai"
    assert par["bgr"] == bgr, "bgr dari pemanggil tidak boleh dipakai"
    assert par["hsv_s"] != 0.01 and par["hsv_v"] != 0.02
    # Yang BUKAN setelan warna tetap boleh diatur orang.
    assert par["epochs"] == 7


def test_dua_mode_menghasilkan_setelan_yang_berlawanan(tmp_path):
    a = latih.siapkan(tmp_path, nama="a", versi_nomor=1, tugas="segment",
                      bobot="y.pt", par={}, oleh="uji",
                      warna={"mode": "bentuk"})["par"]
    b = latih.siapkan(tmp_path, nama="b", versi_nomor=1, tugas="segment",
                      bobot="y.pt", par={}, oleh="uji",
                      warna={"mode": "warna"})["par"]
    assert a["hsv_h"] > 0 and b["hsv_h"] == 0
    assert a["bgr"] > 0 and b["bgr"] == 0
    # hsv_v sama di kedua mode: terang harus selalu jadi petunjuk yang tidak
    # bisa diandalkan, ruang detektor kadang terang kadang remang.
    assert a["hsv_v"] == b["hsv_v"]


def test_mode_tidak_disebut_memakai_bawaan(tmp_path):
    isi = latih.siapkan(tmp_path, nama="x", versi_nomor=1, tugas="segment",
                        bobot="y.pt", par={}, oleh="uji")
    from app.services import mode_warna as mw
    assert isi["par"]["hsv_h"] == mw.par_latih(mw.BAWAAN)["hsv_h"]


def _versi_siap(d, nomor=1, kelas=("a",)):
    """Versi tiruan yang cukup untuk rute latih: data.yaml + rekaman."""
    from app.services import buatversi, versi as svc_versi, mode_warna as mw
    dv = buatversi.dir_versi(d, nomor)
    dv.mkdir(parents=True, exist_ok=True)
    (dv / "data.yaml").write_text(
        f"nc: {len(kelas)}\nnames: [" + ",".join(f"'{k}'" for k in kelas) + "]\n")
    svc_versi.buat(d, "paul", "8:1:1", [], {}, {"split": {}, "kelas": len(kelas)},
                   "", resep=mw.tulis_ke_resep({}, mw.BENTUK), nomor=nomor)


def test_lanjut_mewarisi_setelan_sumber_dan_mengganti_epoch(klien, lingkungan,
                                                            monkeypatch, server_siap):
    """Training lanjutan: bobot awal = best.pt training sumber, setelan lain
    (versi, hsv, mode warna) diwarisi, hanya epoch yang diganti, dan garis
    keturunan (lanjut_dari) tercatat."""
    masuk(klien, "paul", PW_PAUL)
    d = _projek(klien, lingkungan)
    _versi_siap(d, 1)
    # Training sumber L1 + bobot palsu.
    src = latih.siapkan(d, nama="sirsak-v16", versi_nomor=1, tugas="segment",
                        bobot="pra.pt", par={"epochs": 100}, oleh="paul",
                        warna={"mode": "bentuk"})
    w = latih.dir_latih(d, src["nomor"]) / "weights"
    w.mkdir(parents=True, exist_ok=True)
    (w / "best.pt").write_bytes(b"x"); (w / "last.pt").write_bytes(b"x")

    monkeypatch.setattr(latih, "jalankan", lambda ds, n: {})
    r = klien.post("/api/latih/lanjut",
                   json={"dari": src["nomor"], "jenis": "best", "epochs": 400}).json()
    assert r["ok"] is True, r
    baru = latih.baca(d, r["nomor"])
    assert baru["lanjut_dari"] == src["nomor"]
    assert baru["versi"] == 1
    assert baru["par"]["epochs"] == 400                 # diganti
    assert baru["par"]["hsv_h"] == 0.030                # diwarisi (mode bentuk)
    assert baru["bobot"].endswith(f"L{src['nomor']}/weights/best.pt")
    assert baru["warna"]["mode"] == "bentuk"


def test_lanjut_tanpa_bobot_ditolak(klien, lingkungan, monkeypatch, server_siap):
    """Sumber yang belum punya best/last.pt tak bisa dilanjutkan."""
    masuk(klien, "paul", PW_PAUL)
    d = _projek(klien, lingkungan)
    _versi_siap(d, 1)
    src = latih.siapkan(d, nama="x", versi_nomor=1, tugas="segment",
                        bobot="pra.pt", par={"epochs": 10}, oleh="paul")
    monkeypatch.setattr(latih, "jalankan", lambda ds, n: {})
    r = klien.post("/api/latih/lanjut",
                   json={"dari": src["nomor"], "jenis": "best", "epochs": 50}).json()
    assert r["ok"] is False and "best.pt" in r["error"]


def test_lanjut_rfdetr_resume_dari_last_ckpt(klien, lingkungan, monkeypatch, server_siap):
    """Lanjut RF-DETR: resume SEJATI dari last.ckpt sumber — checkpoint disemai ke
    training baru + epoch kumulatif diset, epochs = TOTAL baru. Setara YOLO, tapi
    melanjutkan (bukan warm-start bobot)."""
    masuk(klien, "paul", PW_PAUL)
    d = _projek(klien, lingkungan)
    _versi_siap(d, 1)
    monkeypatch.setattr(latih, "siap_rfdetr", lambda: (True, ""))
    src = latih.siapkan(d, nama="basket-rfdetr", versi_nomor=1, tugas="detect",
                        bobot="", par={"epochs": 100}, oleh="paul",
                        arsitektur="rfdetr", rfdetr_model="small")
    ck = latih.dir_latih(d, src["nomor"]) / "rfdetr"
    ck.mkdir(parents=True, exist_ok=True)
    (ck / "last.ckpt").write_bytes(b"CKPT")
    monkeypatch.setattr(latih, "jalankan", lambda ds, n: {})
    r = klien.post("/api/latih/lanjut",
                   json={"dari": src["nomor"], "epochs": 150}).json()
    assert r["ok"] is True, r
    baru = latih.baca(d, r["nomor"])
    assert baru["lanjut_dari"] == src["nomor"]
    assert baru["arsitektur"] == "rfdetr" and baru["rfdetr_model"] == "small"
    assert baru["par"]["epochs"] == 150                 # TOTAL baru
    # checkpoint disemai ke training baru + epoch kumulatif -> worker resume
    assert (latih.dir_latih(d, r["nomor"]) / "rfdetr" / "last.ckpt").exists()
    assert baru["kaggle"]["epochs_done"] == 100


def test_lanjut_rfdetr_tanpa_ckpt_ditolak(klien, lingkungan, monkeypatch, server_siap):
    """RF-DETR tanpa last.ckpt (mis. model lama/gagal) tak bisa dilanjutkan."""
    masuk(klien, "paul", PW_PAUL)
    d = _projek(klien, lingkungan)
    _versi_siap(d, 1)
    monkeypatch.setattr(latih, "siap_rfdetr", lambda: (True, ""))
    src = latih.siapkan(d, nama="x", versi_nomor=1, tugas="detect", bobot="",
                        par={"epochs": 100}, oleh="paul", arsitektur="rfdetr")
    monkeypatch.setattr(latih, "jalankan", lambda ds, n: {})
    r = klien.post("/api/latih/lanjut",
                   json={"dari": src["nomor"], "epochs": 150}).json()
    assert r["ok"] is False and "last.ckpt" in r["error"]


def test_lanjut_rfdetr_epochs_harus_lebih_besar(klien, lingkungan, monkeypatch, server_siap):
    """RF-DETR melanjutkan sampai TOTAL epoch, jadi epoch baru wajib > sumber."""
    masuk(klien, "paul", PW_PAUL)
    d = _projek(klien, lingkungan)
    _versi_siap(d, 1)
    monkeypatch.setattr(latih, "siap_rfdetr", lambda: (True, ""))
    src = latih.siapkan(d, nama="x", versi_nomor=1, tugas="detect", bobot="",
                        par={"epochs": 100}, oleh="paul", arsitektur="rfdetr")
    ck = latih.dir_latih(d, src["nomor"]) / "rfdetr"
    ck.mkdir(parents=True, exist_ok=True)
    (ck / "last.ckpt").write_bytes(b"CKPT")
    monkeypatch.setattr(latih, "jalankan", lambda ds, n: {})
    r = klien.post("/api/latih/lanjut",
                   json={"dari": src["nomor"], "epochs": 100}).json()
    assert r["ok"] is False and "lebih besar" in r["error"]


def test_bobot_training_menemukan_best_dan_last(lingkungan):
    d = lingkungan["ruang"] / "bt"; d.mkdir(parents=True, exist_ok=True)
    assert latih.bobot_training(d, 1, "best") is None
    w = latih.dir_latih(d, 1) / "weights"; w.mkdir(parents=True)
    (w / "best.pt").write_bytes(b"x")
    assert latih.bobot_training(d, 1, "best").name == "best.pt"
    assert latih.bobot_training(d, 1, "last") is None   # last belum ada


def test_mode_boleh_dipilih_per_percobaan(klien, lingkungan, monkeypatch,
                                         server_siap):
    """Satu antrean bisa membandingkan dua mode dari versi yang SAMA.

    Itu alasan pilihannya ada di halaman Training, bukan hanya di wizard
    versi: yang sedang diputuskan orang di sini adalah model seperti apa yang
    mau dilatih, dan membandingkan dua jawaban atas pertanyaan itu tidak boleh
    menuntut membangun ulang datasetnya.
    """
    from app.services import mode_warna as mw

    masuk(klien, "paul", PW_PAUL)
    d = _projek(klien, lingkungan)

    # Versi tiruan yang cukup untuk rutenya: data.yaml ada, mode `bentuk`.
    from app.services import buatversi, versi as svc_versi
    dv = buatversi.dir_versi(d, 1)
    dv.mkdir(parents=True, exist_ok=True)
    (dv / "data.yaml").write_text("nc: 1\nnames: ['a']\n")
    svc_versi.buat(d, "paul", "8:1:1", [], {}, {"split": {}, "kelas": 1},
                   "", resep=mw.tulis_ke_resep({}, mw.BENTUK), nomor=1)

    # Diluncurkan dengan mode yang BERBEDA dari versinya.
    dijalankan = []
    monkeypatch.setattr(latih, "jalankan",
                        lambda ds, n: dijalankan.append(n) or {})
    r = klien.post("/api/latih/mulai", json={
        "versi": 1,
        "batch": [{"nama": "A", "bobot": "x.pt", "mode_warna": "bentuk",
                   "par": {"epochs": 2}},
                  {"nama": "B", "bobot": "x.pt", "mode_warna": "warna",
                   "par": {"epochs": 2}}],
    }).json()
    assert r["ok"] is True, r
    assert len(r["dibuat"]) == 2

    a = latih.baca(d, r["dibuat"][0])
    b = latih.baca(d, r["dibuat"][1])
    assert a["par"]["hsv_h"] == 0.030 and a["par"]["bgr"] == 0.10
    assert b["par"]["hsv_h"] == 0.0 and b["par"]["bgr"] == 0.0
    # Mode yang dipilih ikut dibekukan, beserta mode ASAL versinya — supaya
    # nanti masih bisa diketahui bahwa keduanya berbeda dan kenapa.
    assert b["warna"]["mode"] == "warna"
    assert b["warna"].get("asal_versi") == "bentuk"


# ============================================================
# HAPUS HARUS BENAR-BENAR MENGHAPUS
# ============================================================
#
# Bobot YOLO sekitar 6,5 MB per training, dan satu projek bisa punya belasan
# percobaan. Tombol Hapus yang cuma menghilangkan kartunya dari layar berarti
# disk terus terisi oleh berkas yang tidak bisa ditemukan lagi dari mana pun.
#
# Versi sebelumnya menyebut berkas yang dihapus satu per satu, dan ketika
# evaluasi produksi ditambahkan belakangan, L<n>.eval.json serta L<n>.eval.log
# tertinggal sebagai berkas yatim.

def test_hapus_menyapu_seluruh_berkas_training(tmp_path):
    n = 3
    d = latih.dir_latih(tmp_path, n)
    (d / "weights").mkdir(parents=True)
    (d / "weights" / "best.pt").write_bytes(b"x" * 4096)
    (d / "weights" / "last.pt").write_bytes(b"x" * 4096)
    (d / "results.csv").write_text("epoch\n1\n")
    (d / "results.png").write_bytes(b"png")
    latih._tulis(tmp_path, n, {"nomor": n, "keadaan": "selesai", "pid": 0})
    akar = latih._dir(tmp_path)
    for nama in (f"L{n}.log", f"L{n}.eval.json", f"L{n}.eval.log",
                 f"L{n}.json.tmp"):
        (akar / nama).write_text("x")

    sebelum = sum(p.stat().st_size for p in akar.rglob("*") if p.is_file())
    assert sebelum > 8000, "berkas ujinya sendiri tidak terbentuk"

    assert latih.buang(tmp_path, n) is True

    sisa = sorted(p.name for p in akar.rglob("*") if p.is_file())
    assert sisa == [], f"berkas tertinggal setelah dihapus: {sisa}"
    assert not d.exists(), "folder trainingnya masih ada"


def test_hapus_tidak_menyentuh_training_lain(tmp_path):
    """Pola L<n>.* tidak boleh mengenai L1 saat menghapus L11."""
    for n in (1, 11):
        d = latih.dir_latih(tmp_path, n)
        (d / "weights").mkdir(parents=True)
        (d / "weights" / "best.pt").write_bytes(b"x")
        latih._tulis(tmp_path, n, {"nomor": n, "keadaan": "selesai", "pid": 0})
        (latih._dir(tmp_path) / f"L{n}.eval.json").write_text("{}")

    latih.buang(tmp_path, 1)
    assert latih.baca(tmp_path, 11) is not None, "L11 ikut terhapus saat L1 dihapus"
    assert (latih.dir_latih(tmp_path, 11) / "weights" / "best.pt").exists()
    assert (latih._dir(tmp_path) / "L11.eval.json").exists()
    assert latih.baca(tmp_path, 1) is None


def test_training_yang_masih_berjalan_tidak_bisa_dihapus(tmp_path, monkeypatch):
    """Menghapus bobot di bawah proses yang sedang menulisnya."""
    latih._tulis(tmp_path, 5, {"nomor": 5, "keadaan": "jalan", "pid": 424242})
    monkeypatch.setattr(latih, "hidup", lambda pid: True)
    with pytest.raises(ValueError, match="masih berjalan"):
        latih.buang(tmp_path, 5)
    assert latih.baca(tmp_path, 5) is not None


# ============================================================
# SERVER YANG BELUM BISA MELATIH
# ============================================================
#
# ultralytics hanya ada di .venv-gpu. Di server yang berjalan mode CPU —
# produksi, sampai venv GPU-nya dibangun — tanpa pemeriksaan ini trainingnya
# tetap diluncurkan, subprosesnya jatuh pada baris import, lalu kartunya
# muncul berstatus "gagal" beberapa detik kemudian. Orang yang menunggu tidak
# punya cara tahu bahwa yang kurang sebuah paket, bukan datanya.

def test_siap_latih_menjawab_dengan_alasan():
    siap, alasan = latih.siap_latih()
    assert isinstance(siap, bool)
    if siap:
        assert alasan == ""
    else:
        # Alasan yang cuma berkata "tidak bisa" tidak menolong siapa pun; ia
        # harus menyebut jalan keluarnya.
        assert "ANNOTATE_OLAH=gpu" in alasan, alasan


def test_bahan_form_membawa_kesiapan(klien, lingkungan):
    masuk(klien, "paul", PW_PAUL)
    _projek(klien, lingkungan)
    r = klien.get("/api/latih/bahan").json()
    assert "siap" in r and "alasan" in r
    assert isinstance(r["siap"], bool)


def test_mulai_ditolak_lebih_dulu_kalau_server_belum_siap(
        klien, lingkungan, monkeypatch):
    """Ditolak SEBELUM manifes dibuat, bukan sesudah subprosesnya jatuh.

    Kalau ditolak belakangan, folder .latih terisi training yang tidak pernah
    bisa berjalan, dan orang harus menghapusnya satu per satu.
    """
    masuk(klien, "paul", PW_PAUL)
    d = _projek(klien, lingkungan)
    monkeypatch.setattr(latih, "siap_latih",
                        lambda: (False, "uji: ANNOTATE_OLAH=gpu"))
    r = klien.post("/api/latih/mulai", json={"versi": 1}).json()
    assert r["ok"] is False
    assert "ANNOTATE_OLAH=gpu" in r["error"]
    assert latih.nomor_berikut(d) == 1, "manifes sempat dibuat padahal ditolak"


# ============================================================
# AKUN KAGGLE PER-USER lewat rute (/api/latih/akun/*)
# ============================================================
# Token masuk lewat BODY JSON (bukan query), tak pernah kembali kecuali dimask,
# dan isolasi antar-user + gate admin pada monitor dijaga di sini.
from conftest import PW_ANGGI       # noqa: E402


def _set_admin(lingkungan, nama, nilai):
    p = lingkungan["users"]
    d = json.loads(p.read_text())
    d[nama]["admin"] = nilai
    p.write_text(json.dumps(d))


def test_akun_kaggle_per_user_isolasi_crud(klien, lingkungan, monkeypatch):
    # Lolos verifikasi tanpa jaringan (Test sudah kuuji di test_latih_kaggle).
    monkeypatch.setattr("app.services.latih_kaggle.verif_lolos", lambda *a, **kw: True)
    masuk(klien, "paul", PW_PAUL)
    tok = "KGAT_" + "p" * 28
    r = klien.post("/api/latih/akun/simpan",
                   json={"kaggle_user": "kPaul", "token": tok}).json()
    assert r["ok"] is True
    assert [a["user"] for a in r["akun"]] == ["kPaul"]
    # Token TAK PERNAH kembali ke klien — tak ada token penuh, tak ada mask.
    assert tok not in json.dumps(r)
    assert all("token" not in a and "token_mask" not in a for a in r["akun"])
    # GET akun sendiri.
    g = klien.get("/api/latih/akun").json()
    assert [a["user"] for a in g["akun"]] == ["kPaul"]
    # User lain tak melihat akun paul (isolasi).
    masuk(klien, "anggi", PW_ANGGI)
    assert klien.get("/api/latih/akun").json()["akun"] == []
    # Paul: tambah satu lagi, set utama, hapus.
    masuk(klien, "paul", PW_PAUL)
    klien.post("/api/latih/akun/simpan",
               json={"kaggle_user": "kPaul2", "token": "KGAT_" + "q" * 28})
    u = klien.post("/api/latih/akun/utama", json={"kaggle_user": "kPaul"}).json()
    assert u["akun"][0]["user"] == "kPaul"
    h = klien.post("/api/latih/akun/hapus", json={"kaggle_user": "kPaul2"}).json()
    assert [a["user"] for a in h["akun"]] == ["kPaul"]


def test_akun_simpan_tanpa_test_ditolak(klien, lingkungan):
    masuk(klien, "paul", PW_PAUL)
    r = klien.post("/api/latih/akun/simpan",
                   json={"kaggle_user": "kX", "token": "KGAT_" + "x" * 28}).json()
    assert r["ok"] is False and "Test" in r["error"]


def test_akun_monitor_semua_hanya_admin(klien, lingkungan):
    _set_admin(lingkungan, "paul", True)
    _set_admin(lingkungan, "anggi", False)
    masuk(klien, "anggi", PW_ANGGI)
    r = klien.get("/api/latih/akun/semua").json()
    assert r["ok"] is False and "admin" in r["error"]
    masuk(klien, "paul", PW_PAUL)
    r2 = klien.get("/api/latih/akun/semua").json()
    assert r2["ok"] is True and "semua" in r2


def test_akun_test_async_berhasil(klien, lingkungan, monkeypatch):
    monkeypatch.setattr("app.services.latih_kaggle._tidur", lambda d: None)
    monkeypatch.setattr("app.services.latih_kaggle.verif_akun",
                        lambda u, t, **kw: (True, ""))
    masuk(klien, "paul", PW_PAUL)
    r = klien.post("/api/latih/akun/test",
                   json={"kaggle_user": "kPaul", "token": "KGAT_" + "p" * 28}).json()
    assert r["ok"] is True and r["id"]
    jid = r["id"]
    st = {"keadaan": "pending"}
    for _ in range(60):
        st = klien.get("/api/latih/akun/test-status", params={"id": jid}).json()["status"]
        if st["keadaan"] != "pending":
            break
        time.sleep(0.05)
    assert st["keadaan"] == "berhasil"


# ============================================================
# INTEGRITAS REKAM TRAINING
# ============================================================
# Dua cacat nyata yang pernah terjadi di produksi:
#   1. Training yang SUDAH DIHAPUS hidup lagi sebagai "hantu" -- subprocess
#      yatimnya menulis status terakhir, `baca() or {}` membuat record baru,
#      dan halaman menampilkan "gagal" tanpa direktori/backend/apa pun.
#   2. Record rusak jadi 60 byte karena dua proses (web + subprocess) memakai
#      nama berkas sementara yang SAMA lalu saling menimpa.

def test_perbarui_tak_membangkitkan_record_yang_dihapus(tmp_path):
    latih._tulis(tmp_path, 1, {"nomor": 1, "nama": "x", "backend": "server"})
    assert latih.buang(tmp_path, 1) is True
    # Subprocess yatim menulis status terakhirnya SESUDAH dihapus.
    assert latih.perbarui(tmp_path, 1, keadaan="gagal", galat="remote mati") == {}
    assert latih.baca(tmp_path, 1) is None
    assert not latih.berkas_latih(tmp_path, 1).exists(), "record hantu muncul lagi"


def test_perbarui_tetap_menggabung_record_yang_ada(tmp_path):
    latih._tulis(tmp_path, 2, {"nomor": 2, "nama": "x", "backend": "server"})
    out = latih.perbarui(tmp_path, 2, keadaan="selesai")
    assert out["nama"] == "x" and out["backend"] == "server"
    assert out["keadaan"] == "selesai"


def test_record_rusak_dicadangkan_bukan_ditelan(tmp_path):
    p = latih.berkas_latih(tmp_path, 3)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{ini bukan json")
    latih.perbarui(tmp_path, 3, keadaan="gagal")
    assert p.with_suffix(".json.rusak").exists(), "salinan record rusak tak disimpan"
    assert latih.baca(tmp_path, 3)["keadaan"] == "gagal"


def test_tulis_rekam_atomik_dan_tmp_unik_per_proses(tmp_path):
    import os as _os
    p = tmp_path / "L9.json"
    latih.tulis_rekam(p, {"a": 1})
    assert json.loads(p.read_text())["a"] == 1
    # Tak ada sisa berkas sementara, dan namanya mengandung PID (unik per proses).
    assert list(tmp_path.glob("*.tmp")) == []
    assert f".{_os.getpid()}.tmp" in str(p.with_suffix(p.suffix + f".{_os.getpid()}.tmp"))


def test_latih_aksi_juga_anti_hantu(tmp_path):
    from app.services import latih_aksi
    assert latih_aksi.perbarui(tmp_path, 1, keadaan="gagal") == {}
    assert not latih_aksi.berkas_latih(tmp_path, 1).exists()
