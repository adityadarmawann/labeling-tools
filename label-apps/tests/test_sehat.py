"""
Keadaan mesin harus TEREKAM selagi training berjalan, di SEMUA backend, bukan
ditebak sesudahnya.

KEJADIANNYA

1. sirsak-general-v17, 23-27 Desember 2026, backend SERVER (clvision). Berhenti
   di epoch 81 dari 400. run/EXIT tak pernah ditulis, PID remote hilang, folder
   remote sudah dihapus oleh `finally`, dan L4.log bersih dari kata "error"
   maupun "out of memory". Jejak yang tersisa cuma laju per-batch yang melambat
   dari 0,26 ke 3,40 detik per iterasi dalam 40 menit.
2. 14 Desember 2026, training LOKAL. Kernel membunuh proses ber-RSS 10,6 GB jam
   09:32:31 dan SELURUH server paul tak bisa diakses.
3. paragon di KAGGLE: 11 jam 31 menit kuota GPU terbakar tanpa menghasilkan
   satu bobot pun.

SEBABNYA

Yang direkam selama ini hanya keluaran TRAINING. Keadaan MESINNYA tidak pernah
direkam, jadi "apakah RAM-nya habis pada jam itu" tak punya jawaban di ketiga
tempat tadi. Penghitung swap/OOM bisa dibaca sesudahnya, tetapi angkanya
KUMULATIF SEJAK BOOT: tanpa dua sampel berstempel waktu untuk dikurangkan, ia
tak membuktikan apa pun tentang jam-jam itu.

Uji di sini memakai potret mesin yang SEDANG SEKARAT, bukan mesin sehat: alat
ukur yang cuma pernah dicoba pada keadaan baik tidak diketahui bisa membaca
keadaan buruk atau tidak, padahal keadaan buruk itulah satu-satunya alasan ia
dibuat.
"""
import pathlib
import subprocess
import time

import pytest

from app.services import (latih, latih_aksi, latih_aksi_jalan, latih_jalan,
                          latih_kaggle, latih_server, sehat)

# Potret mesin yang sedang sekarat: RAM tersedia tinggal 180 MB dari 31 GB,
# swap penuh 100%, kernel sudah membunuh 3 proses, dan seluruh proses terhenti
# menunggu memori 1.240 detik sejak boot. Bentuknya disalin dari keluaran
# sungguhan `free -m` / /proc/vmstat / nvidia-smi.
SEKARAT = """## waktu
2026-12-27 05:56:24 +0700
## boot
2026-12-20 10:51:56
## beban
38.21 24.03 12.88 9/1402 2006998
## memori
               total        used        free      shared  buff/cache   available
Mem:           31998       30914         204         112         880         180
Swap:           2047        2047           0
## penghitung
pswpin 1988214
pswpout 2241685
pgmajfault 31252422
oom_kill 3
## tekanan_memori
some avg10=99.80 avg60=98.12 avg300=71.09 total=1310882133
full avg10=98.44 avg60=96.70 avg300=68.55 total=1240551004
## tekanan_io
some avg10=97.11 avg60=95.02 avg300=70.33 total=1480119833
full avg10=95.00 avg60=93.11 avg300=68.01 total=1441203900
## tekanan_cpu
some avg10=55.10 avg60=44.00 avg300=30.12 total=710561593
full avg10=0.00 avg60=0.00 avg300=0.00 total=0
## gpu
0, NVIDIA GeForce RTX 3060, 4 %, 7901 MiB, 12288 MiB, 81, 44.12 W
## gpu_proses
2006043, 7788 MiB
## disk
Filesystem      Size  Used Avail Use% Mounted on
/dev/nvme0n1p2  938G  932G  412M 100% /
## proses
2006043 3-20:47:24 24518144 3.2 D
"""

# Mesin yang sudah PULIH: persis keadaan clvision saat diperiksa 27 Desember
# sore, berjam-jam sesudah trainingnya mati. Dibaca sendirian, potret ini
# membuat mesinnya tampak tak pernah bermasalah.
PULIH = """## waktu
2026-12-27 18:30:02 +0700
## beban
0.08 0.06 0.01 1/402 2107998
## memori
               total        used        free      shared  buff/cache   available
Mem:           31998        2100       28400         100        1498       29100
Swap:           2047           0        2047
## penghitung
pswpin 1988214
pswpout 2241685
pgmajfault 31252422
oom_kill 3
## gpu
0, NVIDIA GeForce RTX 3060, 0 %, 422 MiB, 12288 MiB, 36, 21.00 W
## disk
Filesystem      Size  Used Avail Use% Mounted on
/dev/nvme0n1p2  938G  885G   53G 95% /
## proses
"""


# ===================================================== perintahnya tak merusak
def test_potret_tidak_boleh_menyentuh_apa_pun():
    """Pemeriksa tidak boleh bisa merusak run yang diperiksanya.

    Perintahnya dikirim ke mesin yang sedang menjalankan training berhari-hari;
    satu kata yang salah di sini lebih mahal daripada tidak punya potret sama
    sekali.
    """
    for c in (sehat.perintah("~/annotate-train/L4-6dcc79", pid_file="/r/run/PID"),
              sehat.perintah_pid("/kaggle/working", 2006043)):
        for kata in (" rm ", "rm -", "kill ", "pkill", "mv ", "truncate", "dd ",
                     "chmod", "chown", "tee ", ">>", "systemctl", "reboot"):
            assert kata not in c, f"perintah potret memuat {kata!r}"
        # Satu-satunya ">" yang boleh ada adalah pengalihan galat ke /dev/null.
        assert c.count(">") == c.count("2>/dev/null"), c


def test_potret_membaca_memori_swap_gpu_dan_penghitung_oom():
    c = sehat.perintah("/r", pid_file="/r/run/PID")
    for bagian in ("free -m", "/proc/loadavg", "/proc/vmstat", "nvidia-smi",
                   "/proc/pressure/memory", "/proc/pressure/io", "df -h",
                   "uptime -s", "/r/run/PID"):
        assert bagian in c, bagian


def test_boot_ikut_direkam_karena_penghitungnya_kumulatif():
    """Penghitung /proc/vmstat kembali nol saat reboot. Tanpa stempel boot,
    selisih terhadap sampel sebelumnya jadi omong kosong tanpa ada yang tahu."""
    assert "uptime -s" in sehat.perintah(".")
    assert sehat.ringkas(SEKARAT)["boot"] == "2026-12-20 10:51:56"


def test_potret_jalan_sungguhan_di_mesin_ini():
    """Bukan cuma string: perintahnya harus benar-benar sah sebagai sh."""
    ok, out = sehat.sh(sehat.perintah_pid(".", 1))
    assert ok
    r = sehat.ringkas(out)
    for kunci in ("ram_total_mb", "ram_tersedia_mb", "beban", "disk_sisa",
                  "proses_keadaan", "boot"):
        assert kunci in r, (kunci, sorted(r))
    assert r["ram_total_mb"] > 0


def test_mesin_tanpa_perintahnya_tetap_memberi_bagian_lainnya():
    """Tiap bagian berdiri sendiri: satu perintah yang tak ada di mesin itu
    tidak boleh menghapus bagian-bagian yang sebenarnya terbaca."""
    c = sehat.perintah("/tmp", pid_file="/tmp/none")
    r = subprocess.run(["/bin/sh", "-c", c], capture_output=True, text=True,
                       timeout=60, env={"PATH": "/nonexistent"})
    assert r.returncode == 0, r.stderr
    b = sehat.pisah(r.stdout)
    assert set(b) >= {"waktu", "memori", "gpu", "disk", "proses"}


# ========================================================= membaca yang sekarat
def test_potret_mesin_sekarat_terbaca_angka_per_angka():
    r = sehat.ringkas(SEKARAT)
    assert r["saat_mesin"] == "2026-12-27 05:56:24 +0700"
    assert r["beban"] == 38.21
    assert r["ram_total_mb"] == 31998
    # "available", bukan "free": 204 MB free dengan 880 MB cache tetap berarti
    # yang benar-benar bisa dipakai cuma 180 MB.
    assert r["ram_tersedia_mb"] == 180
    assert r["swap_pakai_mb"] == 2047 and r["swap_total_mb"] == 2047
    assert r["oom_kill"] == 3
    assert r["pswpout"] == 2241685
    assert r["tekanan_memori_detik"] == 1240.6
    assert r["tekanan_io_detik"] == 1441.2
    assert r["gpu_vram_mb"] == 7901 and r["gpu_suhu"] == 81
    assert r["disk_sisa"] == "412M" and r["disk_pakai"] == "100%"
    # 24.518.144 KB = 23,4 GiB di satu proses, pada mesin 31 GB.
    assert r["proses_rss_mb"] == 23943.5
    # D = uninterruptible sleep, yakni terhenti menunggu I/O. Inilah yang
    # membedakan "sedang melambat" dari "sedang menunggu disk".
    assert r["proses_keadaan"] == "D"


def test_bagian_yang_tak_ada_tidak_dilaporkan_sebagai_nol():
    """Nol palsu dibaca orang sebagai hasil pengukuran.

    Mesin tanpa GPU, tanpa /proc/pressure, atau tanpa proses yang berjalan
    harus menghasilkan kunci yang TIDAK ADA, bukan angka nol yang kelak dikutip
    sebagai "tekanan memorinya nol".
    """
    r = sehat.ringkas(PULIH)
    assert "tekanan_memori_detik" not in r
    assert "proses_rss_mb" not in r
    assert "proses_keadaan" not in r
    assert "boot" not in r
    assert sehat.ringkas("") == {}
    assert sehat.ringkas("## memori\n(tak terbaca)") == {}


# ==================================================================== ekstrem
def test_ekstrem_mengingat_titik_terburuk_bukan_keadaan_terakhir():
    """Mesin yang sudah pulih tidak boleh menghapus bukti saat ia sekarat.

    Inilah inti persoalan v17: setiap pemeriksaan dilakukan BERJAM-JAM sesudah
    kejadian, saat mesinnya sudah lega kembali.
    """
    e = sehat.ekstrem({}, sehat.ringkas(SEKARAT), "2026-12-27 05:56")
    e = sehat.ekstrem(e, sehat.ringkas(PULIH), "2026-12-27 18:30")
    assert e["ram_tersedia_mb"] == {"nilai": 180, "saat": "2026-12-27 05:56"}
    assert e["swap_pakai_mb"] == {"nilai": 2047, "saat": "2026-12-27 05:56"}
    assert e["gpu_suhu"] == {"nilai": 81.0, "saat": "2026-12-27 05:56"}
    assert e["beban"]["nilai"] == 38.21


def test_ekstrem_memakai_arah_yang_benar_per_kunci():
    """RAM tersisa makin KECIL makin buruk; swap makin BESAR makin buruk."""
    a = {"ram_tersedia_mb": 500, "swap_pakai_mb": 10}
    b = {"ram_tersedia_mb": 9000, "swap_pakai_mb": 2000}
    e = sehat.ekstrem(sehat.ekstrem({}, a, "a"), b, "b")
    assert e["ram_tersedia_mb"] == {"nilai": 500, "saat": "a"}
    assert e["swap_pakai_mb"] == {"nilai": 2000, "saat": "b"}


def test_ekstrem_tidak_rusak_oleh_catatan_lama_tanpa_bentuk_ini():
    e = sehat.ekstrem({"ram_tersedia_mb": 123}, {"ram_tersedia_mb": 400}, "s")
    assert e["ram_tersedia_mb"] == {"nilai": 400, "saat": "s"}


# ================================================================= log kernel
def test_log_kernel_tertutup_tidak_dilaporkan_sebagai_tanpa_oom():
    """Kosong karena tak ada dan kosong karena tak boleh dibaca adalah dua hal
    berbeda, dan cuma satu dari keduanya membebaskan OOM dari kecurigaan.

    Kekeliruan ini sudah pernah terjadi saat membedah v17: `journalctl | grep
    oom` tidak memberi satu baris pun dan itu sempat dilaporkan sebagai "tidak
    ada OOM", padahal akunnya memang tak pernah boleh melihat pesan kernel.
    """
    t = sehat.jejak_kernel(lambda c: (
        True, "## dmesg\n## journal\n## dmesg_restrict\n1"))
    assert "TIDAK TERBACA" in t
    assert "dmesg_restrict=1" in t
    assert "BUKAN bukti tidak ada OOM" in t


def test_log_kernel_berisi_oom_diteruskan_apa_adanya():
    baris = "Out of memory: Killed process 2006043 (python3) total-vm:..."
    t = sehat.jejak_kernel(lambda c: (True, f"## dmesg\n{baris}\n## journal\n{baris}"))
    assert baris in t
    assert "TIDAK TERBACA" not in t


def test_log_kernel_saat_mesin_hilang_dicatat_sebagai_tak_terjangkau():
    assert "tak terjangkau" in sehat.jejak_kernel(lambda c: (False, ""))


# =============================================================== kapan direkam
@pytest.mark.parametrize("sejak,epoch_baru,harap", [
    (10, True, False),      # epoch pendek beruntun tak boleh membanjiri mesin
    (59.9, True, False),
    (60, True, True),       # epoch baru: direkam begitu lantai terlewati
    (600, False, False),    # tanpa epoch baru: tunggu giliran per jam
    (3599, False, False),
    (3600, False, True),
    (0, False, False),
])
def test_potret_diambil_tiap_epoch_dan_tiap_jam(sejak, epoch_baru, harap):
    assert sehat.saatnya(sejak, epoch_baru) is harap


def test_jeda_potret_bawaan_satu_jam():
    assert sehat.SEHAT_MENIT == 60
    assert sehat.SEHAT_JEDA_MIN == 60


def test_pemantau_berkala_merekam_lalu_berhenti_saat_disuruh():
    """Callback epoch saja buta terhadap epoch yang berjam-jam (coca-cola v2:
    2,3 jam per epoch; SlowFast 7.013 langkah pada batch 2)."""
    kena = []
    henti = sehat.mulai_pemantau(kena.append, jeda=0.1)
    for _ in range(60):
        if kena:
            break
        time.sleep(0.1)
    assert kena == ["berkala"] or kena[:1] == ["berkala"]
    henti()
    n = len(kena)
    time.sleep(0.5)
    assert len(kena) == n, "pemantau tetap jalan sesudah disuruh berhenti"


# ============================================================== menulis berkas
def _rekam(monkeypatch, tmp_path, keluaran, ok=True, kernel=False, **kw):
    tercatat = {}
    e = sehat.rekam(lambda c: (ok, keluaran), tmp_path, "ds", 4, "epoch 81", {},
                    kernel=kernel, perbarui=lambda ds, n, **v: tercatat.update(v),
                    **kw)
    return (tmp_path / "sehat.log").read_text(), tercatat, e


def test_potret_ditulis_ke_sehat_log_dan_ke_record(monkeypatch, tmp_path):
    teks, tercatat, e = _rekam(monkeypatch, tmp_path, SEKARAT)
    assert "epoch 81" in teks
    assert "oom_kill 3" in teks                  # keluaran mentah ikut disimpan
    assert tercatat["sehat"]["ram_tersedia_mb"] == 180
    assert tercatat["sehat"]["sebab"] == "epoch 81"
    assert e["swap_pakai_mb"]["nilai"] == 2047
    # Sisa disk MESIN INI ikut direkam: bobot ditarik ke sini tiap poll, dan
    # disk lokal yang penuh menggagalkan run yang mesin trainingnya sehat.
    assert tercatat["sehat"]["disk_lokal_sisa_gb"] > 0


def test_potret_menumpuk_tidak_menimpa_yang_sebelumnya(monkeypatch, tmp_path):
    """Satu sampel tidak berguna; yang menjawab pertanyaan adalah selisih
    antara dua sampel berstempel waktu."""
    _rekam(monkeypatch, tmp_path, PULIH)
    teks, _, _ = _rekam(monkeypatch, tmp_path, SEKARAT)
    assert teks.count("=====") == 4              # dua blok, masing-masing dua
    assert "28400" in teks and "30914" in teks   # keduanya masih ada


def test_mesin_tak_terjangkau_direkam_sebagai_tak_terjangkau(monkeypatch, tmp_path):
    teks, tercatat, _ = _rekam(monkeypatch, tmp_path, "", ok=False)
    assert "tidak menjawab" in teks
    assert tercatat["sehat"]["terjangkau"] is False


def test_log_kernel_dibaca_hanya_saat_diminta(monkeypatch, tmp_path):
    teks, _, _ = _rekam(monkeypatch, tmp_path, SEKARAT, kernel=True)
    assert "## kernel" in teks
    teks2, _, _ = _rekam(monkeypatch, tmp_path, SEKARAT, kernel=False)
    assert "## kernel" not in teks2.split("=====")[-1]


def test_nama_mesin_ikut_dicatat(monkeypatch, tmp_path):
    teks, tercatat, _ = _rekam(monkeypatch, tmp_path, PULIH, mesin="remote clv")
    assert "remote clv" in teks.splitlines()[0]
    assert tercatat["sehat"]["mesin"] == "remote clv"


def test_pemantauan_tak_pernah_menggagalkan_training_yang_dipantaunya(tmp_path):
    """Potret yang gagal harus hilang diam-diam. Training berhari-hari tidak
    boleh mati gara-gara pemeriksa keadaannya sendiri."""
    def meledak(_c):
        raise RuntimeError("ssh meledak")
    lama = {"ram_tersedia_mb": {"nilai": 9, "saat": "dulu"}}
    assert sehat.rekam(meledak, tmp_path, "ds", 4, "x", lama,
                       perbarui=lambda *a, **k: None) == lama


def test_record_yang_sudah_dihapus_tidak_menggagalkan_potret(tmp_path):
    def meledak(*a, **k):
        raise RuntimeError("record hilang")
    e = sehat.rekam(lambda c: (True, PULIH), tmp_path, "ds", 4, "x", {},
                    perbarui=meledak)
    assert e["swap_pakai_mb"]["nilai"] == 0
    assert (tmp_path / "sehat.log").is_file()


# ================================================== backend SERVER (clvision)
def test_server_potret_terakhir_diambil_sebelum_folder_remote_dihapus():
    """Urutan di `finally` adalah seluruh nilai fitur ini untuk backend Server.

    Pada v17 folder remote sudah terhapus sebelum ada yang sempat bertanya
    apa-apa kepada mesinnya; sesudah `rm -rf` tidak ada lagi yang bisa
    ditanyakan, dan justru run yang GAGAL yang paling perlu menjawab.
    """
    src = pathlib.Path(latih_server.__file__).read_text()
    blok = src.split("    finally:")[1]
    assert blok.index("_rekam_sehat(") < blok.index('_ssh(key, host, f"rm -rf'), \
        "potret terakhir diambil SESUDAH folder remote dihapus"
    assert "kernel=(rc != 0)" in blok      # log kernel cuma saat berakhir buruk


def test_server_potret_terakhir_diambil_juga_saat_gagal_sebelum_poll():
    """`finally` memakai sehat_ekstrem dan rc, jadi keduanya harus sudah ada
    sebelum `try` -- kegagalan saat mengirim dataset pun berhak atas potret."""
    src = pathlib.Path(latih_server.__file__).read_text()
    kepala = src.split("    bersihkan_remote = True")[1].split("    try:")[0]
    for nama in ("sehat_terakhir", "sehat_ekstrem", "rc = 1"):
        assert nama in kepala, nama


def test_server_memotret_lewat_ssh_yang_tak_melempar(monkeypatch, tmp_path):
    """_ssh_cek, bukan _ssh: satu kedipan jaringan tak boleh menjatuhkan
    training yang sedang diperiksa."""
    dipakai = {}
    monkeypatch.setattr(latih_server, "_ssh_cek",
                        lambda k, h, c, timeout=0: dipakai.setdefault("cmd", c)
                        and None or (True, SEKARAT))
    monkeypatch.setattr(latih, "perbarui", lambda *a, **k: None)
    e = latih_server._rekam_sehat("k", "u@h", "/r", tmp_path, "ds", 4, "x", {})
    assert "/r/run/PID" in dipakai["cmd"]
    assert e["ram_tersedia_mb"]["nilai"] == 180


def test_server_memakai_pemicu_bersama_di_loop_poll():
    src = pathlib.Path(latih_server.__file__).read_text()
    assert "sehat.saatnya(time.time() - sehat_terakhir, epoch_baru)" in src


# ================================================= backend LOKAL (server paul)
def test_lokal_memotret_dengan_pid_sendiri_dan_record_gambar(monkeypatch, tmp_path):
    kena = {}

    def palsu(jalan, dl, ds, nomor, sebab, eks, **kw):
        kena.update(kw, dl=dl, sebab=sebab)
        return {"x": 1}
    monkeypatch.setattr(sehat, "rekam", palsu)
    monkeypatch.setattr(latih, "dir_latih", lambda ds, n: tmp_path)
    latih_jalan._potret("ds", 4, "epoch 7")
    assert kena["sebab"] == "epoch 7"
    assert kena["pid"] > 0                        # proses training ini sendiri
    assert kena["mesin"] == "lokal"
    assert kena.get("perbarui") is None           # record GAMBAR (latih.perbarui)
    assert latih_jalan._SEHAT["eks"] == {"x": 1}


def test_lokal_memotret_di_tiap_jalan_keluar():
    """Selesai, batal, dan gagal masing-masing berhak atas potret terakhir;
    yang gagal saja yang ikut menarik log kernel."""
    src = pathlib.Path(latih_jalan.__file__).read_text()
    for sebab in ('"mulai"', '"berakhir selesai"', '"berakhir batal"'):
        assert f'_potret(ds, nomor, {sebab})' in src, sebab
    assert '_potret(ds, nomor, "berakhir gagal", kernel=True)' in src
    assert 'model.add_callback("on_fit_epoch_end", _potret_epoch)' in src
    assert "sehat.mulai_pemantau(" in src


def test_lokal_pemantau_dihentikan_di_finally():
    """Thread daemon tak menahan proses, tetapi membiarkannya menulis sesudah
    run berakhir membuat sehat.log berisi blok yang bukan milik run mana pun."""
    src = pathlib.Path(latih_jalan.__file__).read_text()
    assert "henti_pantau()" in src.split("    finally:")[-1]


# =================================================== backend LOKAL VIDEO (aksi)
def test_video_menulis_ke_record_video_bukan_record_gambar(monkeypatch, tmp_path):
    """Record training video hidup di berkas yang BERBEDA. Menulis ke yang
    salah berarti catatannya mendarat di run gambar yang kebetulan senomor."""
    kena = {}

    def palsu(jalan, dl, ds, nomor, sebab, eks, **kw):
        kena.update(kw)
        return {}
    monkeypatch.setattr(sehat, "rekam", palsu)
    monkeypatch.setattr(latih_aksi, "dir_latih", lambda ds, n: tmp_path)
    latih_aksi_jalan._potret("ds", 4, "epoch 1")
    assert kena["perbarui"] is latih_aksi.perbarui
    assert kena["mesin"] == "lokal (video)"


def test_video_memotret_tiap_epoch_dan_berkala():
    src = pathlib.Path(latih_aksi_jalan.__file__).read_text()
    assert "sehat.saatnya(time.time() - _SEHAT[\"t\"], True)" in src
    assert "sehat.mulai_pemantau(" in src
    assert "henti_pantau()" in src.split("    finally:")[-1]
    for sebab in ('"mulai"', '"berakhir selesai"', '"berakhir batal"'):
        assert f'_potret(ds, nomor, {sebab})' in src, sebab
    assert '_potret(ds, nomor, "berakhir gagal", kernel=True)' in src


def test_video_mencatat_csv_dulu_baru_memotret():
    """Angka epoch harus sudah mendarat di results.csv sebelum apa pun yang
    lebih lambat dikerjakan; kartu di UI membaca csv itu."""
    src = pathlib.Path(latih_aksi_jalan.__file__).read_text()
    # [-1]: _buat_pencatat punya `def catat` dengan tanda tangan yang sama;
    # yang diperiksa di sini pembungkusnya di main(), yang datang belakangan.
    blok = src.split("    def catat(epoch: int, **nilai) -> None:")[-1]
    blok = blok.split("    try:")[0]
    assert blok.index("catat_csv(epoch") < blok.index("_potret(")


# ========================================================== backend KAGGLE
def test_kaggle_menyuntik_perintah_potret_yang_sama():
    """Satu sumber kebenaran: perintah yang ditanam ke notebook harus persis
    perintah yang dipakai backend lain, bukan salinan yang pelan-pelan beda."""
    sk = latih_kaggle.skrip_latih("segment", "yolo26n-seg.pt", {"epochs": 5},
                                  run="run", batas_jam=11.0, resume=False,
                                  prog_id="u/s")
    assert "__POTRET_CMD__" not in sk
    assert sehat.perintah("/kaggle/working") in sk


def test_kaggle_skrip_notebook_tetap_sah_sebagai_python():
    import ast
    sk = latih_kaggle.skrip_latih("detect", "yolo26n.pt", {"epochs": 3},
                                  run="run", batas_jam=11.0, resume=True,
                                  prog_id="u/s")
    ast.parse(sk)                                  # melempar kalau rusak


def test_kaggle_memotret_sejak_kernel_menyala_dan_saat_berakhir():
    """11 jam 31 menit kuota pernah terbakar TANPA satu epoch pun. Potret yang
    cuma dipicu epoch tidak akan merekam apa pun pada run seperti itu."""
    sk = latih_kaggle.skrip_latih("detect", "yolo26n.pt", {}, run="run",
                                  batas_jam=11.0, resume=False, prog_id="u/s")
    assert '_potret("kernel menyala")' in sk
    assert '_potret("berakhir selesai")' in sk
    assert '_potret("berakhir gagal")' in sk
    # BaseException: kernel yang dihentikan keras pun ikut tercatat.
    assert "except BaseException:" in sk
    assert "threading.Thread(target=_pantau" in sk


def test_kaggle_menerbitkan_catatan_sehat_sejak_sebelum_ada_epoch():
    """Keluaran kernel yang sedang BERJALAN tak bisa dibuka dari luar, jadi
    dataset progres satu-satunya jalan keluar bagi catatan ini."""
    sk = latih_kaggle.skrip_latih("detect", "yolo26n.pt", {}, run="run",
                                  batas_jam=11.0, resume=False, prog_id="u/s")
    blok = sk.split("def _terbitkan(force=False):")[1].split("def ")[0]
    assert "_sehat.log" in blok
    assert blok.index("_sehat.log") < blok.index("if not os.listdir(st)")


def test_kaggle_serap_hanya_bagian_baru_bukan_salin_ulang(tmp_path):
    """Berkas di kernel menumpuk dan ditarik ulang tiap menit; menyalinnya
    bulat-bulat akan menggandakan blok yang sama puluhan kali dalam satu run."""
    src = tmp_path / "kernel.log"
    dl = tmp_path / "L1"
    dl.mkdir()
    src.write_text("blok-1\n")
    latih_kaggle._serap_sehat(src, dl, "u/s-leg1")
    latih_kaggle._serap_sehat(src, dl, "u/s-leg1")      # tak ada yang baru
    assert (dl / "sehat.log").read_text() == "blok-1\n"
    src.write_text("blok-1\nblok-2\n")
    latih_kaggle._serap_sehat(src, dl, "u/s-leg1")
    assert (dl / "sehat.log").read_text() == "blok-1\nblok-2\n"


def test_kaggle_leg_berikutnya_mulai_dari_nol_lagi(tmp_path):
    """Kernel leg baru menulis berkas baru dari kosong; kunci per-leg mencegah
    bagian awalnya ikut terpotong karena offset leg sebelumnya."""
    src = tmp_path / "k.log"
    dl = tmp_path / "L1"
    dl.mkdir()
    src.write_text("aaaaaaaaaaaaaaaa\n")
    latih_kaggle._serap_sehat(src, dl, "leg1-khusus-uji")
    src.write_text("bbb\n")
    latih_kaggle._serap_sehat(src, dl, "leg2-khusus-uji")
    assert (dl / "sehat.log").read_text() == "aaaaaaaaaaaaaaaa\nbbb\n"


def test_kaggle_leg_yang_diulang_tidak_terpotong_offset_lama(tmp_path):
    """Dataset progres dihapus sebelum leg diulang, jadi kernel menulis dari
    kosong lagi. Offset lama akan memotong justru bagian AWAL catatan baru --
    bagian paling berharga pada run yang gagal sebelum epoch pertama."""
    src = tmp_path / "k.log"
    dl = tmp_path / "L2"
    dl.mkdir()
    src.write_text("panjang-sekali-sekali\n")
    latih_kaggle._serap_sehat(src, dl, "leg-ulang")
    src.write_text("pendek\n")                    # kernel baru, berkas mengecil
    latih_kaggle._serap_sehat(src, dl, "leg-ulang")
    assert (dl / "sehat.log").read_text().endswith("pendek\n")
    assert "panjang-sekali-sekali" in (dl / "sehat.log").read_text()


def test_kaggle_serap_progres_mengambil_catatan_sehat():
    src = pathlib.Path(latih_kaggle.__file__).read_text()
    blok = src.split("def _serap_progres(")[1]
    assert '_serap_sehat(sp, dl, prog_id)' in blok


# ============================================== mati mendadak (semua backend)
def test_mati_mendadak_memicu_potret_dengan_log_kernel(monkeypatch, tmp_path):
    """Run yang mati tanpa kabar tak sempat memotret dirinya sendiri; status()
    yang menandainya "hilang" adalah kesempatan terakhir, dan OOM-killer
    tertuduh utamanya."""
    kena = {}

    def palsu(jalan, dl, ds, nomor, sebab, eks, **kw):
        kena.update(kw, sebab=sebab, dl=dl)
        return {}
    monkeypatch.setattr(sehat, "rekam", palsu)
    monkeypatch.setattr(latih, "baca", lambda ds, n: {"sehat_ekstrem": {"a": 1}})
    latih._potret_mati("ds", 4, tmp_path)
    assert kena["kernel"] is True
    assert "hilang" in kena["sebab"]
    assert kena["dl"] == tmp_path


def test_status_memotret_saat_run_berpindah_ke_hilang():
    src = pathlib.Path(latih.__file__).read_text()
    blok = src.split('keadaan = "selesai" if selesai_wajar else "hilang"')[1][:900]
    assert 'if keadaan == "hilang":' in blok
    assert "_potret_mati" in blok
    # Di thread latar: dmesg/journalctl tak boleh memblok permintaan web.
    assert "daemon=True" in blok


def test_kaggle_kode_potret_benar_benar_jalan(tmp_path):
    """Kode di dalam notebook Kaggle tidak pernah dieksekusi di mesin ini, jadi
    lolos `ast.parse` saja tidak membuktikan ia BEKERJA. Di sini potongan itu
    dijalankan sungguhan, dengan tujuan tulisnya dialihkan ke folder uji.

    Yang diuji bukan jalur bahagia belaka: kalau potret di kernel diam-diam
    gagal, run Kaggle yang menghabiskan 11 jam kuota akan kembali tidak punya
    satu angka pun -- persis keadaan sebelum fitur ini ada.
    """
    sk = latih_kaggle.skrip_latih("detect", "yolo26n.pt", {}, run="run",
                                  batas_jam=11.0, resume=False, prog_id="u/s")
    awal = sk.index("_POTRET_CMD = ")
    cuplik = sk[awal:sk.index("_last_terbit = [0.0]")]
    tujuan = tmp_path / "_sehat.log"
    cuplik = cuplik.replace("/kaggle/working/_sehat.log", str(tujuan))
    # Perintahnya menunjuk /kaggle/working yang tak ada di mesin ini; `df`
    # jatuh ke cadangan `df -h .`, jadi potretnya tetap lengkap.
    # Modul yang di kernel sungguhan diimpor di baris pertama skrip. Bahwa
    # ketiganya BENAR-BENAR ada di sana diuji terpisah di bawah: tanpa salah
    # satunya, _potret menelan NameError-nya sendiri dan diam.
    import threading as _th
    ruang: dict = {"subprocess": subprocess, "time": time, "threading": _th}
    exec(compile(cuplik, "<kernel-kaggle>", "exec"), ruang)   # noqa: S102
    isi = tujuan.read_text()
    assert "kernel menyala · kaggle" in isi
    r = sehat.ringkas(isi)
    assert r["ram_total_mb"] > 0 and "boot" in r
    # Dipanggil lagi: menumpuk, tak menimpa.
    ruang["_potret"]("epoch 1")
    assert tujuan.read_text().count("· kaggle =====") == 2


def test_kaggle_skrip_mengimpor_yang_dibutuhkan_potret():
    """_potret menelan galatnya sendiri supaya tak menjatuhkan training. Itu
    berarti satu impor yang lupa ditambahkan membuatnya DIAM, bukan berisik:
    sebelum uji ini ada, `threading` memang sempat hilang dari baris impor."""
    sk = latih_kaggle.skrip_latih("detect", "yolo26n.pt", {}, run="run",
                                  batas_jam=11.0, resume=False, prog_id="u/s")
    impor = [b for b in sk.splitlines() if b.startswith("import os, sys")][0]
    for m in ("subprocess", "time", "threading"):
        assert m in impor, m


def test_kaggle_potret_didefinisikan_sebelum_dipakai():
    """Skrip kernel dijalankan dari atas ke bawah, satu berkas, tanpa impor.

    Nama yang dipakai sebelum didefinisikan baru ketahuan SETELAH kernel
    menyala dan jam GPU mulai terbakar -- dan _tiap_epoch memakai _potret serta
    _SEHAT_T. Urutannya diperiksa di sini, bukan dipercaya.
    """
    sk = latih_kaggle.skrip_latih("detect", "yolo26n.pt", {}, run="run",
                                  batas_jam=11.0, resume=False, prog_id="u/s")
    for nama in ("_POTRET_CMD = ", "_SEHAT_T = ", "def _potret("):
        assert sk.index(nama) < sk.index("def _tiap_epoch("), nama
