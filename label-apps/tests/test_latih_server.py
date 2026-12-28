"""
Backend training SERVER (offload SSH ke GPU mesin lain).

Jalur SSH/rsync sungguhan tak bisa diuji di suite (butuh server remote). Yang
dijaga di sini bagian MURNI yang menentukan kebenaran: data.yaml remote ditulis
tak-ambigu (path absolut + pose dipertahankan), augmentasi pose aman, bobot
lokal dikenali supaya dikirim, kesiapan backend, dan dispatch memilih modul yang
benar + TIDAK merebut flock GPU lokal.
"""
from __future__ import annotations

from types import SimpleNamespace

from app.services import latih, latih_server


def _yaml(p, isi):
    p.write_text(isi)
    return p


# ---------------------------------------------------------- data.yaml remote
def test_data_yaml_remote_path_absolut_dan_subpath(tmp_path):
    y = _yaml(tmp_path / "data.yaml",
              "train: ../train/images\nval: ../valid/images\n"
              "test: ../test/images\nnc: 2\nnames: ['a','b']\n")
    import yaml as _y
    out = _y.safe_load(latih_server._data_yaml_remote(y, "/home/clvision/run/ds"))
    assert out["path"] == "/home/clvision/run/ds"
    assert out["train"] == "train/images" and out["val"] == "valid/images"
    assert out["nc"] == 2 and out["names"] == ["a", "b"]
    assert "../" not in out["train"]              # tak ada lagi jalur ambigu


def test_data_yaml_remote_pertahankan_pose(tmp_path):
    y = _yaml(tmp_path / "data.yaml",
              "train: ../train/images\nval: ../valid/images\nnc: 1\n"
              "names: ['court']\nkpt_shape: [30, 3]\nflip_idx: [0, 1, 2]\n")
    import yaml as _y
    out = _y.safe_load(latih_server._data_yaml_remote(y, "/r/ds"))
    assert out["kpt_shape"] == [30, 3] and out["flip_idx"] == [0, 1, 2]


# ---------------------------------------------------------- pose augmentasi
def test_sesuaikan_par_pose_flip_dan_mosaic(tmp_path):
    # flip_idx identitas -> fliplr DIPAKSA 0 (mirror tanpa tukar identitas = salah).
    y = _yaml(tmp_path / "d.yaml", "nc: 1\nnames: ['x']\nflip_idx: [0, 1, 2]\n")
    par = latih_server._sesuaikan_par_pose(
        {"fliplr": 0.5, "flipud": 0.3, "mosaic": 1.0, "epochs": 5}, y)
    assert par["flipud"] == 0.0 and par["fliplr"] == 0.0
    assert par["mosaic"] == 0.5 and par["epochs"] == 5     # cap mosaic, sisanya utuh


def test_sesuaikan_par_pose_mirror_sungguhan_fliplr_hidup(tmp_path):
    # flip_idx bukan identitas (ada pasangan cermin) -> fliplr dibiarkan.
    y = _yaml(tmp_path / "d.yaml", "nc: 1\nnames: ['x']\nflip_idx: [1, 0, 2]\n")
    par = latih_server._sesuaikan_par_pose({"fliplr": 0.5, "mosaic": 0.2}, y)
    assert par["fliplr"] == 0.5 and par["flipud"] == 0.0 and par["mosaic"] == 0.2


# ---------------------------------------------------------- bobot lokal
def test_bobot_lokal_berkas_dikirim_nama_diunduh(tmp_path):
    f = tmp_path / "custom.pt"
    f.write_bytes(b"x")
    assert latih_server._bobot_lokal(str(f)) == f           # berkas lokal -> dikirim
    assert latih_server._bobot_lokal("yolo11n.pt") is None  # nama -> remote unduh


# ---------------------------------------------------------- skrip remote
def test_skrip_latih_mandiri_dan_device_gpu():
    # par NYATA dari UI memuat boolean (cos_lr/rect/plots/...). Dulu di-embed
    # lewat json.dumps -> true/false/null (JSON), yang di skrip PYTHON jadi
    # NameError saat baris PAR dieksekusi di remote -> training "hilang" seketika.
    par = {"epochs": 3, "imgsz": 640, "cos_lr": True, "rect": False, "plots": True}
    s = latih_server._skrip_latih("/r/ds/data.yaml", "yolo11n.pt", "detect",
                                  par, "/r")
    assert "from ultralytics import YOLO" in s
    assert "device=0" in s and "task='detect'" in s
    assert "/r/ds/data.yaml" in s
    assert "/run/EXIT" in s                                 # penanda selesai
    assert "import app" not in s and "annotate" not in s.lower()  # MANDIRI
    # REGRESI inti: baris PAR HARUS Python sah saat DIJALANKAN. ast.parse tak
    # cukup -- `true` itu nama sah secara sintaks, galatnya baru muncul saat exec.
    baris_par = next(ln for ln in s.splitlines() if ln.startswith("PAR = "))
    ns: dict = {}
    exec(baris_par, ns)                                     # 'true' -> NameError
    assert ns["PAR"]["cos_lr"] is True and ns["PAR"]["rect"] is False
    assert ns["PAR"]["epochs"] == 3


# ---------------------------------------------------------- skrip RF-DETR
def test_skrip_rfdetr_mandiri_valid_dan_cfg():
    s = latih_server._skrip_rfdetr(
        "/r/L9/ds", "medium",
        {"epochs": 2, "batch_size": 2, "resolution": 600, "lr": 1e-4,
         "early_stopping": True},
        "/home/clvision/annotate-train/L9-abc")
    # Skrip HARUS Python sah (MANDIRI, tanpa ANNOTATE).
    compile(s, "<rfdetr>", "exec")
    assert "import rfdetr" in s and "RFDETRMedium" in s and "m.train(" in s
    assert "import app" not in s                     # MANDIRI: tak impor ANNOTATE
    # Konfigurasi disuntik sebagai JSON -> parse & cek nilai yang menentukan.
    baris = next(ln for ln in s.splitlines() if ln.startswith("CFG_JSON = "))
    ns: dict = {}
    exec(baris, ns)
    import json
    cfg = json.loads(ns["CFG_JSON"])
    assert cfg["cls"] == "RFDETRMedium"
    assert cfg["res"] == 616                        # 600 -> kelipatan 56 terdekat
    assert cfg["coco"] == "/r/L9/ds" and cfg["run"].endswith("/run")
    assert cfg["par"]["epochs"] == 2 and cfg["par"]["batch_size"] == 2
    assert cfg["par"]["early_stopping"] is True
    # Keluaran tersusun seperti jalur YOLO supaya poller sama.
    assert '"/weights/best.pt"' in s and '"/EXIT"' in s and "results.csv" in s


def test_skrip_rfdetr_model_tak_dikenal_jatuh_ke_nano():
    s = latih_server._skrip_rfdetr("/r/ds", "ngawur", {}, "/r/L1")
    assert "RFDETRNano" in s


# ---------------------------------------------------------- kesiapan backend
def test_siap_server_rfdetr_butuh_env_rfdetr(tmp_path):
    key = tmp_path / "k"
    key.write_text("PRIVKEY")
    # Host+kunci OK tapi remote_py_rfdetr kosong -> server HANYA YOLO.
    ok, alasan = latih.siap_server_rfdetr(
        SimpleNamespace(remote_ssh="u@h", remote_key=str(key), remote_py_rfdetr=""))
    assert ok is False and "RF-DETR" in alasan
    # Diisi -> siap.
    ok, _ = latih.siap_server_rfdetr(SimpleNamespace(
        remote_ssh="u@h", remote_key=str(key), remote_py_rfdetr="~/annotate-rfdetr/bin/python"))
    assert ok is True
    # Host belum disetel -> tetap tidak siap walau py diisi.
    ok, _ = latih.siap_server_rfdetr(SimpleNamespace(
        remote_ssh="", remote_key=str(key), remote_py_rfdetr="x"))
    assert ok is False


def test_config_remote_py_rfdetr_dari_env(monkeypatch):
    from app import config
    config.get_settings.cache_clear()
    monkeypatch.setenv("ANNOTATE_REMOTE_PY_RFDETR", "~/annotate-rfdetr/bin/python")
    try:
        assert config.get_settings().remote_py_rfdetr == "~/annotate-rfdetr/bin/python"
    finally:
        config.get_settings.cache_clear()


def test_ssh_cek_tak_melempar_dan_bedakan_gagal_vs_mati(monkeypatch):
    # REGRESI: gangguan SSH transien selama training berjam-jam TAK boleh dibaca
    # 'proses mati'. _ssh_cek -> (koneksi_sukses, out); hanya (True, "0") yang
    # boleh disimpulkan MATI. Kegagalan koneksi -> (False, "") (transien).
    import subprocess as sp
    # (a) timeout/putus -> (False, "") TANPA melempar
    monkeypatch.setattr(sp, "run",
                        lambda *a, **k: (_ for _ in ()).throw(sp.TimeoutExpired("ssh", 1)))
    assert latih_server._ssh_cek("k", "u@h", "pgrep x") == (False, "")
    # (b) SSH gagal (returncode 255) -> (False, ...) -> jangan disimpulkan mati
    monkeypatch.setattr(sp, "run",
                        lambda *a, **k: sp.CompletedProcess(a, 255, "", "ssh: connect timeout"))
    ok, _ = latih_server._ssh_cek("k", "u@h", "pgrep x")
    assert ok is False
    # (c) SSH sukses + pgrep '0' -> (True, "0"): BARU boleh disimpulkan mati
    monkeypatch.setattr(sp, "run", lambda *a, **k: sp.CompletedProcess(a, 0, "0\n", ""))
    assert latih_server._ssh_cek("k", "u@h", "pgrep x") == (True, "0")
    # (d) SSH sukses + '1' -> hidup
    monkeypatch.setattr(sp, "run", lambda *a, **k: sp.CompletedProcess(a, 0, "1\n", ""))
    assert latih_server._ssh_cek("k", "u@h", "pgrep x") == (True, "1")


def test_siap_server_butuh_host_dan_kunci(tmp_path):
    key = tmp_path / "k"
    key.write_text("PRIVKEY")
    assert latih.siap_server(SimpleNamespace(remote_ssh="", remote_key=str(key)))[0] is False
    assert latih.siap_server(
        SimpleNamespace(remote_ssh="u@h", remote_key=str(tmp_path / "hilang")))[0] is False
    ok, alasan = latih.siap_server(SimpleNamespace(remote_ssh="u@h", remote_key=str(key)))
    assert ok is True and alasan == ""


def test_config_remote_dari_env(monkeypatch):
    from app import config
    config.get_settings.cache_clear()
    monkeypatch.setenv("ANNOTATE_REMOTE_SSH", "clvision@103.182.240.30")
    monkeypatch.setenv("ANNOTATE_REMOTE_NAMA", "clvision RTX3060")
    try:
        s = config.get_settings()
        assert s.remote_ssh == "clvision@103.182.240.30"
        assert s.remote_nama == "clvision RTX3060"
        assert s.remote_py == "python3"            # bawaan
    finally:
        config.get_settings.cache_clear()


# ---------------------------------------------------------- dispatch
def test_hidup_mengenali_proses_latih_server():
    # REGRESI: latih_server dulu LUPA di whitelist hidup() -> orkestrator clvision
    # yang HIDUP terbaca mati -> status() tandai "hilang" -> UI "Terputus" walau
    # training jalan 99% di remote. hidup() cocokkan substring modul di cmdline.
    import subprocess
    import sys
    import time

    p = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(10)",
                          "app.services.latih_server"])
    try:
        time.sleep(0.4)
        assert latih.hidup(p.pid) is True          # worker sah -> hidup
    finally:
        p.terminate(); p.wait(timeout=5)
    # Proses lain (pid hidup tapi bukan worker training) tetap False.
    q = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(10)",
                          "app.services.bukan_worker"])
    try:
        time.sleep(0.4)
        assert latih.hidup(q.pid) is False
    finally:
        q.terminate(); q.wait(timeout=5)
    assert latih.hidup(0) is False and latih.hidup("x") is False


def test_status_offload_pid_mati_bukan_selesai_palsu(tmp_path, monkeypatch):
    # REGRESI: backend offload (server/kaggle) menarik best.pt PARSIAL tiap poll.
    # Dulu status() lihat best.pt ada + pid mati -> "selesai" PALSU walau remote
    # putus di tengah / proses dibaca mati. Kini offload -> "hilang".
    #
    # DIPERBAIKI 14 Desember 2026: uji ini DULU menegaskan "hanya lokal yang
    # boleh menyimpulkan selesai dari best.pt". Kalimat itu keliru, dan
    # kekeliruannya terbukti di prod. Ultralytics menulis best.pt sejak
    # epoch-epoch awal, bukan saat training tuntas. Pada coca-cola L5
    # "coca-cola-v2-paul" mesin paul reboot di tengah training; run itu baru 36
    # dari 350 epoch, best.pt-nya bertanggal 33 menit sesudah run dimulai, dan
    # ia ditandai "selesai" justru karena best.pt-nya ada. Model 36 epoch
    # tersaji sebagai hasil akhir.
    #
    # Jadi sekarang best.pt BUKAN bukti selesai untuk backend mana pun,
    # termasuk lokal. Yang jadi bukti pernyataan orkestratornya sendiri:
    # detik_total, yang ditulis dalam panggilan perbarui() yang SAMA dengan
    # keadaan="selesai". Lihat tests/test_latih_selesai_jujur.py.
    from app.services import latih as L
    monkeypatch.setattr(L, "beritahu_hasil", lambda *a, **k: None, raising=False)

    def _mk(backend):
        ds = tmp_path / backend
        (L.dir_latih(ds, 1) / "weights").mkdir(parents=True)
        (L.dir_latih(ds, 1) / "weights" / "best.pt").write_bytes(b"x")
        # perbarui() TAK PERNAH membuat record (anti-hantu), jadi disemai dulu.
        L._tulis(ds, 1, {"nomor": 1})
        L.perbarui(ds, 1, versi=1, backend=backend,
                   keadaan="jalan", pid=999_999_999, par={"epochs": 1})
        return ds

    L.status(_mk("server"), 1)
    assert L.baca(tmp_path / "server", 1)["keadaan"] == "hilang"
    L.status(_mk("kaggle"), 1)
    assert L.baca(tmp_path / "kaggle", 1)["keadaan"] == "hilang"
    # Lokal + best.pt + TANPA detik_total = run yang mati di tengah jalan.
    L.status(_mk("lokal"), 1)
    assert L.baca(tmp_path / "lokal", 1)["keadaan"] == "hilang"

    # Lokal yang orkestratornya BENAR-BENAR menyatakan selesai tetap selesai,
    # supaya perbaikan ini tidak menukar satu laporan palsu dengan yang lain.
    ds = _mk("tuntas")
    L.perbarui(ds, 1, keadaan="jalan", detik_total=137195.4)
    L.status(ds, 1)
    assert L.baca(ds, 1)["keadaan"] == "selesai"


def test_siapkan_terima_backend_server(tmp_path, monkeypatch):
    # siapkan membekukan backend "server" (bukan dibanting ke "lokal").
    import app.services.latih as L

    monkeypatch.setattr(L, "periksa_warna", lambda *a, **k: {}, raising=False)
    d = tmp_path / "proj"
    (d / ".versi" / "v1").mkdir(parents=True)
    (d / ".versi" / "v1" / "data.yaml").write_text("nc: 1\nnames: ['x']\n")
    isi = L.siapkan(d, nama="t", versi_nomor=1, tugas="detect", bobot="yolo11n.pt",
                    par={"epochs": 1}, oleh="paul", backend="server", arsitektur="yolo")
    assert isi["backend"] == "server"


# ============================================================
# DIAGNOSIS: LOG REMOTE & PEMBERSIHAN YANG AMAN
# ============================================================
# Kegagalan nyata di prod (basket L5, court-badminton L3): training berjalan
# berjam-jam di clvision lalu ditandai "gagal" dengan pesan KOSONG. Sebabnya
# log remote hanya dibaca lewat `ssh tail` SESUDAH gagal -- justru saat SSH
# paling mungkin mati -- dan folder remote langsung dihapus sesudahnya, jadi
# diagnosisnya hilang selamanya.

def test_ekor_log_remote_baca_salinan_lokal(tmp_path):
    dl = tmp_path / "L1"
    dl.mkdir()
    (dl / "remote.log").write_text("baris1\nbaris2\ntraceback: CUDA out of memory\n")
    ekor = latih_server._ekor_log_remote(dl)
    assert "CUDA out of memory" in ekor
    # Tak ada salinan -> string kosong, bukan meledak.
    assert latih_server._ekor_log_remote(tmp_path / "kosong") == ""


def test_ekor_log_menyatukan_log_lokal_dan_remote(tmp_path):
    from app.services import latih as L
    d = L._dir(tmp_path)
    d.mkdir(parents=True, exist_ok=True)
    (d / "L1.log").write_text("  epoch 3  · 12m\n")
    dl = L.dir_latih(tmp_path, 1)
    dl.mkdir(parents=True, exist_ok=True)
    (dl / "remote.log").write_text("ultralytics: RuntimeError CUDA OOM\n")
    out = L.ekor_log(tmp_path, 1)
    assert "epoch 3" in out                      # log orkestrator
    assert "CUDA OOM" in out                     # keluaran asli dari remote
    assert "mesin remote" in out                 # ada pemisah yang jelas


def test_poll_tarik_log_remote_tiap_putaran():
    """train.log remote ditarik di dalam loop poll, bukan hanya saat gagal.

    Saat gagal, SSH justru yang paling mungkin mati, dan sesudahnya folder
    remote dihapus: tanpa salinan yang sudah ditarik lebih dulu, diagnosisnya
    hilang selamanya.

    Penarikannya kini lewat _tarik_log (byte barunya saja, bukan rsync berkas
    utuh tiap 15 detik), jadi nama berkasnya ada di dalam fungsi itu. Yang
    diperiksa di sini TETAP properti yang sama: ada di loop poll, membaca
    train.log remote, dan menulis ke remote.log lokal.
    """
    isi = open(latih_server.__file__).read()
    blok = isi[isi.index("while True:"):isi.index("# Tarik hasil final.")]
    assert "_tarik_log(key, host, rroot, dl, log_off)" in blok, \
        "log remote tak ditarik selama poll"
    fn = isi[isi.index("def _tarik_log("):isi.index("def _tulis_remote(")]
    assert '"remote.log"' in fn
    assert "train.log" in isi[isi.index("def _perintah_log("):isi.index("def _tarik_log(")]
    # Dan offsetnya memang disimpan antar-putaran, bukan dihitung ulang dari nol.
    assert "log_off = -1" in isi


def test_menyerah_karena_tak_terjangkau_tak_menghapus_folder_remote():
    """Saat poller menyerah (host tak terjangkau), training bisa MASIH jalan di
    remote -- foldernya tak boleh dihapus."""
    isi = open(latih_server.__file__).read()
    assert "bersihkan_remote = False" in isi
    i_raise = isi.index("{ssh_gagal}x berturut")      # pesan menyerah
    i_flag = isi.rindex("bersihkan_remote = False", 0, i_raise)
    assert i_raise - i_flag < 500, "flag tak diset tepat sebelum menyerah"
    assert "if bersihkan_remote:" in isi, "finally tak menghormati flag"


def test_identitas_run_remote_dicatat_dan_diteruskan(tmp_path):
    """Tanpa catatan ini, begitu poller menyerah tak ada jejak DI MANA training
    berada -- padahal folder remote sengaja dibiarkan utuh."""
    isi = open(latih_server.__file__).read()
    # Dicatat saat training diluncurkan ...
    i_jalan = isi.index('keadaan="jalan"')
    assert "remote_run" in isi[i_jalan:i_jalan + 400], "remote_run tak dicatat saat mulai"
    # ... dan dikosongkan saat selesai bersih (tak ada yang menggantung).
    i_selesai = isi.index('keadaan="selesai"')
    assert "remote_run=None" in isi[i_selesai:i_selesai + 300]

    # status() meneruskannya ke UI.
    latih._tulis(tmp_path, 1, {"nomor": 1, "backend": "server", "keadaan": "gagal",
                               "remote_run": {"host": "h", "dir": "~/x/L1-ab"}})
    st = latih.status(tmp_path, 1)
    assert st["remote_run"]["dir"] == "~/x/L1-ab"


# --------------------------------------------------- liveness & EXIT remote
def test_cek_hidup_tak_memakai_pgrep():
    """REGRESI (terbukti di clvision): `pgrep -f '<rroot>/train.py'` ikut
    mencocokkan shell yang MENJALANKAN pgrep itu sendiri -- cmdline-nya memuat
    polanya -- sehingga jawabannya SELALU "1". Proses remote yang sudah mati
    tetap dianggap hidup, dan poller menunggu EXIT yang tak akan pernah ada.
    Penggantinya memeriksa PID yang ditulis wrapper dengan `kill -0`."""
    c = latih_server._perintah_hidup("~/annotate-train/L9-abc")
    assert "pgrep" not in c
    assert "run/PID" in c and "kill -0" in c
    # tiga jawaban tegas yang dibedakan poller
    assert "echo belum" in c and "echo 1" in c and "echo 0" in c


def test_wrapper_selalu_menulis_exit():
    """EXIT dulu hanya ditulis dari dalam try/except skrip Python, jadi flock
    habis waktu, gagal import, dan SIGKILL/OOM tidak menghasilkan EXIT sama
    sekali. Wrapper shell menulisnya dari `$?` -> selalu ada."""
    s = latih_server._skrip_jalan("/r", "/r/.gpu.lock", "python3")
    assert "echo $$ > run/PID" in s
    assert "mkdir -p run" in s                      # EXIT butuh foldernya ada
    assert 'echo "$rc" > run/EXIT' in s
    # urutan: EXIT ditulis SESUDAH rc diambil, bukan di dalam cabang mana pun
    assert s.index("rc=$?") < s.index('echo "$rc" > run/EXIT')


def test_wrapper_mengantre_bukan_mati_dalam_5_detik():
    """`flock -w 5` membuat training KEDUA ke server mati dalam 5 detik. Kini
    menunggu lama (mengantre) dan kalau benar-benar menyerah memakai kode khas
    supaya sebabnya bisa dilaporkan, tidak tertukar dengan galat Python 1."""
    assert latih_server.TUNGGU_LOCK >= 3600
    s = latih_server._skrip_jalan("/r", "/r/.gpu.lock", "python3")
    assert f"flock -w {latih_server.TUNGGU_LOCK} -E {latih_server.EXIT_LOCK}" in s
    assert latih_server.EXIT_LOCK != "1"


def test_kode_keluar_khas_tak_bertabrakan():
    kode = {latih_server.EXIT_LOCK, latih_server.EXIT_CD,
            latih_server.EXIT_TAKLUNCUR}
    assert len(kode) == 3
    assert "0" not in kode and "1" not in kode      # jangan tertukar python


def test_lama_tak_bilang_nol_jam():
    assert latih_server._lama(6 * 3600) == "6 jam"
    assert latih_server._lama(3) == "3 detik"


def test_penjaga_run_macet_ada():
    """Run yang menggantung harus tetap bisa dikenali, TANPA batas jam dinding.

    Uji ini dulu menuntut BATAS_JAM >= 24. Tuntutan itu salah: batas jam
    dinding memutus penarik hasil run yang SEHAT hanya karena datanya banyak
    (coca-cola v2 butuh 38 hari, dan batas 72 jam memotongnya di epoch 31).
    Yang benar-benar dicari uji ini adalah ADANYA penjaga, dan penjaganya
    sekarang batas DIAM: log remote tak bertambah dan tak ada epoch baru.
    Batas jam dinding tetap tersedia lewat env, hanya tidak lagi menyala
    sendiri.
    """
    assert latih_server.BATAS_DIAM_JAM >= 1, "tak ada penjaga run macet"
    assert latih_server.BATAS_JAM == 0, "batas jam dinding menyala sendiri"
