"""
Backend training: SERVER REMOTE lewat SSH (offload ke GPU mesin lain sendiri).

ANNOTATE tetap di mesin INI. Yang pindah hanya EKSEKUSI training: dataset versi
dikirim ke server GPU lain lewat rsync, YOLO (Ultralytics) jalan di GPU-nya,
lalu results.csv + bobot ditarik balik ke .latih/L<n>/ secara berkala.

Kontrak subproses sama dengan latih_jalan / latih_kaggle:
    python -m app.services.latih_server <ds> <nomor>
subproses ini terlepas dari server, menulis results.csv + weights/best.pt ke
.latih/L<n>/ (yang DIBACA status()/baca_hasil_csv untuk kemajuan di UI) dan
memperbarui `keadaan`. Ia TIDAK memegang flock GPU lokal (GPU-nya di remote),
jadi boleh jalan berbarengan dengan training lokal/Kaggle -- seperti Kaggle.

Keamanan: host + kunci privat disetel lewat env (settings.remote_*), TAK di
repo. Kunci dipakai apa adanya; tak ada password yang disimpan.
"""
from __future__ import annotations

import contextlib
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from . import buatversi, latih, sehat
from ..config import get_settings
from ..log import catat
from ..env import env

# Modul ini terutama dipakai sebagai CLI dan melapor lewat print(), tapi
# batalkan_remote() dipanggil dari permintaan web: di situ print tidak punya
# tempat yang bisa dibaca lagi, jadi ia melapor lewat log.
log = catat("labelapp.latih_server")

# Jeda antar-pengambilan hasil dari remote. Inilah yang menentukan seberapa
# BASI angka di kartu: halaman training menyegarkan dirinya tiap 4 detik, jadi
# apa pun yang lebih lambat dari jeda ini tidak akan pernah terlihat lebih
# cepat. Satu poll = 3 rsync + 2 perintah SSH ke jaringan lokal (RTT 0,2 ms),
# dan rsync tidak memindahkan apa pun kalau berkasnya tak berubah, jadi 15
# detik tidak membebani remote maupun GPU-nya.
POLL = max(1, int(float(env("LATIH_POLL_DETIK") or 15)))
# GPU remote dipegang flock selama training. Dulu `-w 5`: training KEDUA mati
# dalam 5 detik, bukan mengantre. Kini menunggu lama supaya giliran kedua jalan
# sendiri sesudah yang pertama kelar.
TUNGGU_LOCK = 6 * 3600
# Batas jam dinding satu run. BAWAANNYA TIDAK ADA (0).
#
# Dulu 72 jam, dengan alasan "tanpa ini sebuah run bisa menggantung jalan
# selamanya kalau remote berhenti tanpa jejak". Alasan itu masuk akal, tapi
# obatnya salah sasaran: jam dinding bukan ukuran macet, ia ukuran BESAR. Satu
# training segmentasi coca-cola v2 (265.401 gambar, 16.543 batch per epoch,
# 2 it/s di RTX 3060) perlu 2,3 jam per epoch; 400 epoch = 38 hari. Batas 72
# jam akan memutuskan penariknya di sekitar epoch 31, pada run yang sehat dan
# berjalan persis seperti seharusnya.
#
# "Berhenti tanpa jejak" sekarang ditangkap langsung oleh dua pemeriksaan yang
# memang mengukur hal itu: `kill -0` atas PID remote, dan batas diam di bawah.
# Pemeriksaan PID itu baru benar-benar jalan sejak _perintah_exit diperbaiki --
# sebelumnya cabangnya tak pernah tercapai, jadi batas jam inilah satu-satunya
# yang bekerja. Itu pula sebabnya ia dulu terasa perlu.
BATAS_JAM = float(env("LATIH_BATAS_JAM") or 0)
# Batas DIAM: log remote tidak bertambah DAN tidak ada epoch baru selama ini.
# Ini yang benar-benar berarti "macet". Log training bertambah tiap beberapa
# detik (bilah kemajuan per batch), jadi log yang diam berjam-jam adalah
# tanda yang tegas, bukan tebakan dari lamanya run.
BATAS_DIAM_JAM = float(env("LATIH_BATAS_DIAM_JAM") or 12)
# Jendela log yang ditarik saat MENYAMBUNG ke run yang train.log-nya sudah
# telanjur besar. Untuk run yang dimulai dari sini nilainya tak terpakai: log
# remote mulai dari kosong dan disusul byte demi byte, jadi salinannya utuh.
LOG_EKOR_AWAL = 2 * 1024 * 1024
# Kode keluar khas wrapper remote (dipisah dari kode keluar Python 0/1).
EXIT_LOCK = "99"   # flock habis waktu: GPU remote dipakai training lain
EXIT_CD = "97"     # folder run remote tak bisa dibuka
EXIT_TAKLUNCUR = "98"  # proses tak pernah muncul (dipakai poller, bukan remote)


def _lama(detik: int) -> str:
    """Durasi untuk pesan manusia: jam kalau >= 1 jam, selainnya detik. Mencegah
    pesan "menunggu 0 jam" kalau TUNGGU_LOCK dikecilkan (mis. saat uji)."""
    return f"{detik // 3600} jam" if detik >= 3600 else f"{detik} detik"
CONNECT_TIMEOUT = 25


def _sekarang() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# --------------------------------------------------------------- SSH / rsync
def _ssh_opts(key: str) -> list[str]:
    return ["-i", key, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"ConnectTimeout={CONNECT_TIMEOUT}"]


def _ssh(key: str, host: str, cmd: str, timeout: int = 90,
         masukan: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["ssh", *_ssh_opts(key), host, cmd],
                          input=masukan, capture_output=True, text=True,
                          timeout=timeout)


def _ssh_ok(key: str, host: str, cmd: str, timeout: int = 90) -> str:
    r = _ssh(key, host, cmd, timeout)
    if r.returncode != 0:
        raise RuntimeError(f"ssh gagal ({r.returncode}): {(r.stderr or r.stdout)[:200]}")
    return r.stdout.strip()


def _ssh_cek(key: str, host: str, cmd: str, timeout: int = 40) -> tuple[bool, str]:
    """SSH untuk POLLING: (koneksi_sukses, stdout). TAK PERNAH melempar.

    Gangguan jaringan transien (timeout/putus) selama training berjam-jam TIDAK
    boleh dibaca sebagai 'proses remote mati' -- satu kedipan SSH dulu membuat
    poll menyimpulkan mati, membatalkan training yang sebenarnya jalan, lalu
    menghapus run dir-nya. Di sini kegagalan koneksi dikembalikan sebagai
    (False, "") supaya pemanggil bisa membedakannya dari 'proses benar-benar
    tak ada' (True, "0")."""
    try:
        r = subprocess.run(["ssh", *_ssh_opts(key), host, cmd],
                           capture_output=True, text=True, timeout=timeout)
    except Exception:                                # TimeoutExpired, OSError, dll
        return False, ""
    return r.returncode == 0, r.stdout.strip()


def _rsync(key: str, src: str, dst: str, timeout: int = 7200) -> subprocess.CompletedProcess:
    e = "ssh " + " ".join(_ssh_opts(key))
    return subprocess.run(["rsync", "-az", "--partial", "-e", e, src, dst],
                          capture_output=True, text=True, timeout=timeout)


def _ssh_byte(key: str, host: str, cmd: str,
              timeout: int = 180) -> tuple[bool, bytes]:
    """SSH yang mengembalikan BYTE mentah, bukan teks. TAK PERNAH melempar.

    Log ultralytics memuat kode kendali kursor dan huruf kotak; kalau ia
    didekode jadi teks, satu urutan multi-byte yang terpotong di batas
    pengambilan akan diganti U+FFFD dan panjangnya BERUBAH. Offset byte yang
    dipakai penarik di bawah lalu meleset dan tak pernah pulih. Maka di sini
    bytenya tidak disentuh sama sekali.
    """
    try:
        r = subprocess.run(["ssh", *_ssh_opts(key), host, cmd],
                           capture_output=True, timeout=timeout)
    except Exception:                                # noqa: BLE001
        return False, b""
    return r.returncode == 0, r.stdout


def _perintah_log(rroot: str, mulai: int, ekor: int = LOG_EKOR_AWAL) -> str:
    """Perintah yang melaporkan ukuran train.log lalu mengeluarkan byte barunya.

    `mulai` negatif berarti "belum tahu sampai mana": remote sendiri yang
    memilih titik awalnya, paling banyak `ekor` byte dari ujung, dan
    melaporkannya lewat baris AWAL supaya pemanggil bisa melanjutkan dari situ.
    """
    f = f"{rroot}/train.log"
    return (f'f={f}; s=$(stat -c %s "$f" 2>/dev/null || echo 0); '
            f'echo "UKURAN $s"; a={int(mulai)}; '
            f'if [ "$a" -lt 0 ]; then a=$((s - {int(ekor)})); '
            '[ "$a" -lt 0 ] && a=0; fi; '
            'echo "AWAL $a"; '
            'if [ "$s" -gt "$a" ]; then tail -c +$((a + 1)) "$f"; fi')


def _tarik_log(key: str, host: str, rroot: str, dl: Path,
               mulai: int) -> int:
    """Tambahkan byte BARU train.log remote ke salinan lokal. Kembalikan offset
    berikutnya (tetap `mulai` kalau tak ada yang bisa ditarik).

    KENAPA BUKAN RSYNC

    Dulu baris ini `rsync` atas train.log UTUH, tiap 15 detik. Algoritma delta
    rsync membaca berkasnya PENUH di kedua sisi untuk menghitung checksum blok,
    jadi log yang tumbuh sampai 217 MB (sirsak-general-v17, 23-27 Desember
    2026) dibaca ulang sekitar 23.000 kali: dalam hitungan kasar 2,5 TB
    pembacaan disk di mesin yang sedang training, dan sebanyak itu pula di
    mesin ini. Bukan cuma boros: ia mengusir cache halaman di mesin remote,
    dan justru major page fault itulah yang terekam memperlambat v17 sampai 13
    kali sebelum mati.

    Yang dibutuhkan sebenarnya cuma ekornya, dan log training tidak pernah
    ditulis ulang di tengah -- ia hanya bertambah. Jadi di sini yang diminta
    hanya byte sesudah offset yang sudah dipegang, satu perintah SSH, tanpa
    satu pun byte lama dibaca lagi.

    Salinan lokalnya tetap MENUMPUK apa adanya, sebab tiga pemakainya
    (_sidik_log untuk batas diam, maju_remote untuk kemajuan dalam epoch, dan
    _ekor_log_remote untuk sebab kegagalan) membacanya dari berkas itu, dan
    sesudah folder remote dihapus salinan inilah satu-satunya yang tersisa.
    """
    p = dl / "remote.log"
    ok, keluaran = _ssh_byte(key, host, _perintah_log(rroot, mulai))
    if not ok:
        return mulai                                 # gangguan SSH: coba lagi nanti
    kepala = keluaran.split(b"\n", 2)
    if len(kepala) < 3 or not kepala[0].startswith(b"UKURAN ") \
            or not kepala[1].startswith(b"AWAL "):
        return mulai                                 # jawaban tak dikenal: jangan rusak salinannya
    try:
        ukuran = int(kepala[0].split()[1])
        awal = int(kepala[1].split()[1])
    except (IndexError, ValueError):
        return mulai
    if mulai >= 0 and ukuran < mulai:
        # Log remote MENGECIL. Satu-satunya cara itu terjadi adalah train.log
        # yang dibuat ulang (run diluncurkan lagi di folder yang sama).
        # Offset lama tak berlaku, dan menempelkan byte baru ke salinan lama
        # akan menghasilkan log yang tak pernah ada.
        with contextlib.suppress(OSError):
            p.write_bytes(b"")
        return -1
    isi = kepala[2]
    if isi:
        try:
            with p.open("ab") as f:
                f.write(isi)
        except OSError:
            return mulai
    elif not p.exists():
        # Log remote belum ada isinya (giliran GPU belum datang). Berkas kosong
        # dibuat supaya _tahap_dari_remote bisa membedakannya dari gagal tarik.
        with contextlib.suppress(OSError):
            p.write_bytes(b"")
    return awal + len(isi)


def _tulis_remote(key: str, host: str, path: str, isi: str) -> None:
    # Tulis berkas di remote lewat `cat > path` (isi lewat stdin, tak lewat argv).
    r = _ssh(key, host, f"cat > {path}", timeout=60, masukan=isi)
    if r.returncode != 0:
        raise RuntimeError(f"gagal menulis {path} di remote: {r.stderr[:200]}")


# --------------------------------------------------------------- dataset
def _data_yaml_remote(lokal_yaml: Path, ds_abs: str) -> str:
    """data.yaml BERSIH untuk remote: `path` absolut + subpath apa adanya.

    data.yaml versi memakai jalur relatif (../train/images) yang resolusinya
    bergantung konteks; di remote kita tulis ulang eksplisit supaya tak ambigu.
    nc/names/kpt_shape/flip_idx dipertahankan (pose butuh dua yang terakhir)."""
    import yaml as _yaml
    asal = _yaml.safe_load(lokal_yaml.read_text()) or {}
    out = {"path": ds_abs, "train": "train/images", "val": "valid/images",
           "test": "test/images", "nc": asal.get("nc"), "names": asal.get("names")}
    for k in ("kpt_shape", "flip_idx"):
        if asal.get(k) is not None:
            out[k] = asal[k]
    return _yaml.safe_dump(out, sort_keys=False, allow_unicode=True)


def _bobot_lokal(bobot: str) -> Path | None:
    """Kalau bobot awal itu BERKAS lokal (bukan nama pra-latih yang diunduh),
    kembalikan path-nya supaya ikut dikirim ke remote. None = nama, remote unduh."""
    p = Path(bobot)
    if p.is_file():
        return p
    for d in latih.dir_bobot():
        c = d / bobot
        if c.is_file():
            return c
    return None


def _sesuaikan_par_pose(par: dict, lokal_yaml: Path) -> dict:
    """Cermin latih_jalan: augmentasi aman-pose (flipud mati; fliplr mati kalau
    flip_idx identitas/kosong; mosaic dibatasi)."""
    par = dict(par)
    par["flipud"] = 0.0
    try:
        import yaml as _yaml
        fi = (_yaml.safe_load(lokal_yaml.read_text()) or {}).get("flip_idx") or []
        if not fi or fi == list(range(len(fi))):
            par["fliplr"] = 0.0
    except Exception:                       # noqa: BLE001
        par["fliplr"] = 0.0
    if par.get("mosaic", 0.0) > 0.5:
        par["mosaic"] = 0.5
    return par


# --------------------------------------------------------------- remote script
def _skrip_latih(data_abs: str, bobot: str, tugas: str, par: dict,
                 run_parent: str) -> str:
    """Skrip Ultralytics MANDIRI (tanpa ANNOTATE) yang jalan di remote: train ke
    {run_parent}/run/ (results.csv + weights/), lalu tulis EXIT dgn kode-nya."""
    return (
        "import sys, traceback\n"
        "from ultralytics import YOLO\n"
        # repr() -> literal PYTHON (True/False/None). json.dumps memancarkan
        # true/false/null gaya JSON yang di skrip Python jadi NameError di baris
        # ini -- crash sebelum try/except, tanpa EXIT, hingga run tampak "hilang".
        f"PAR = {par!r}\n"
        "try:\n"
        f"    YOLO({bobot!r}).train(data={data_abs!r}, task={tugas!r},\n"
        f"        project={run_parent!r}, name='run', exist_ok=True, device=0, **PAR)\n"
        "    code = 0\n"
        "except Exception:\n"
        "    traceback.print_exc(); code = 1\n"
        f"open({run_parent!r} + '/run/EXIT','w').write(str(code))\n"
        "sys.exit(code)\n"
    )


def _skrip_jalan(rroot: str, lock: str, py: str) -> str:
    """Pembungkus shell yang MENJAMIN berkas EXIT selalu tertulis.

    Dulu EXIT hanya ditulis dari dalam try/except skrip Python, jadi tiga
    kegagalan paling sering TIDAK menghasilkan EXIT sama sekali: flock habis
    waktu (python tak pernah jalan), gagal import di baris pertama, dan
    SIGKILL/OOM. Poller lalu menunggu EXIT yang tak akan pernah ada.

    Wrapper ini juga mencatat PID-nya sendiri ($$) supaya poller bisa memeriksa
    `kill -0` -- pengganti `pgrep -f` yang keliru ikut mencocokkan shell
    pemeriksanya sendiri sehingga SELALU menjawab "hidup".
    """
    return (
        "#!/bin/sh\n"
        f"cd {rroot} || exit {EXIT_CD}\n"
        "mkdir -p run\n"
        "echo $$ > run/PID\n"
        f"flock -w {TUNGGU_LOCK} -E {EXIT_LOCK} {lock} {py} train.py"
        " > train.log 2>&1\n"
        "rc=$?\n"
        f'if [ "$rc" = {EXIT_LOCK} ]; then\n'
        '  echo "GPU di mesin remote dipakai training lain; sudah menunggu'
        f' {_lama(TUNGGU_LOCK)} lalu menyerah." >> train.log\n'
        "fi\n"
        'echo "$rc" > run/EXIT\n'
    )


def _perintah_exit(rroot: str) -> str:
    """Baca run/EXIT. `|| true` BUKAN hiasan.

    _ssh_cek membaca status keluar sebagai kabar KONEKSI: bukan-nol berarti
    "remote tak terjangkau". Sementara `cat` atas berkas yang belum ada keluar
    dengan 1. Selama training berjalan normal, run/EXIT memang belum ada --
    jadi SETIAP poll terbaca sebagai koneksi gagal, dan sesudah MAKS_SSH_GAGAL
    poll (~10 menit, lihat MAKS_SSH_GAGAL) penariknya menyerah dengan "remote tak
    terjangkau 30x berturut", padahal jaringannya sehat dan training di remote
    masih jalan.

    Terjadi sungguhan: L1 coca-cola 12 Desember 2026, menyerah 17:16 setelah
    mulai 17:03, sementara prosesnya masih hidup di clvision dan log remotenya
    menunjukkan epoch 1 batch 1105/16543. Uji e2e tidak menangkapnya karena
    run uji selesai di bawah 10 menit, jadi EXIT muncul sebelum poll ke-30.

    Dengan `|| true` perintahnya selalu keluar 0 saat koneksinya hidup, dan
    255 hanya kalau ssh sendiri yang gagal -- yang memang satu-satunya hal
    yang boleh dihitung sebagai remote tak terjangkau.
    """
    return f"cat {rroot}/run/EXIT 2>/dev/null || true"


# Liveness remote: baca PID yang ditulis wrapper lalu `kill -0`. TIDAK memakai
# pgrep -- polanya memuat path run sehingga shell yang menjalankan pgrep itu
# sendiri ikut cocok dan jawabannya selalu "hidup" (terbukti di clvision:
# proses sudah dibunuh, pgrep tetap menjawab 1).
def _perintah_hidup(rroot: str) -> str:
    return (f'p=$(cat {rroot}/run/PID 2>/dev/null); '
            'if [ -z "$p" ]; then echo belum; '
            'elif kill -0 "$p" 2>/dev/null; then echo 1; '
            'else echo 0; fi')


# --------------------------------------------------------- remote RF-DETR
# Badan skrip RF-DETR MANDIRI (tanpa ANNOTATE) -- statis; konfigurasi per-run
# disuntik lewat baris `CFG_JSON = '...'` di atasnya oleh _skrip_rfdetr. Raw
# string: `\n` tetap dua karakter, jadi string literal di skrip remote benar.
# Mencerminkan latih_rfdetr lokal: callback PTL menulis results.csv tiap epoch
# + menyalin checkpoint terbaik -> poll menarik kemajuan LIVE & bobot walau
# training berhenti di tengah. Keluaran disusun seperti jalur YOLO
# ({run}/results.csv + {run}/weights/best.pt + {run}/EXIT) supaya poller sama.
_RFDETR_BODY = r'''
import sys, time, glob, os, shutil, traceback, json
import rfdetr
CFG = json.loads(CFG_JSON)
RUN = CFG["run"]; OUT = RUN + "/out"
os.makedirs(RUN + "/weights", exist_ok=True); os.makedirs(OUT, exist_ok=True)

def _best():
    for pat in ("checkpoint_best_total.pth", "checkpoint_best_ema.pth",
                "checkpoint_best_regular.pth", "*best*.pth", "*.pth"):
        g = sorted(glob.glob(OUT + "/**/" + pat, recursive=True), key=len)
        if g:
            return g[0]
    return None

def _sync(rows):
    try:
        with open(RUN + "/results.csv", "w") as f:
            f.write("epoch,time,metrics/mAP50-95(B)\n")
            for e, d, mp in rows:
                f.write("%d,%s,%s\n" % (e, round(d, 1), "" if mp is None else mp))
    except OSError:
        pass
    b = _best()
    if b:
        try:
            shutil.copy2(b, RUN + "/weights/best.pt")
        except OSError:
            pass

import pytorch_lightning as pl
from pytorch_lightning.callbacks import Callback

class _P(Callback):
    def on_fit_start(self, t, m):
        self._t0 = time.time(); self._rows = []
    def on_train_epoch_end(self, t, m):
        ep = int(t.current_epoch) + 1
        det = time.time() - getattr(self, "_t0", time.time())
        mp = None
        for k, v in (t.callback_metrics or {}).items():
            if "map" in str(k).lower():
                try:
                    mp = float(v)
                except Exception:
                    pass
        self._rows = getattr(self, "_rows", [])
        self._rows.append((ep, det, mp))
        _sync(self._rows)

_oi = pl.Trainer.__init__
def _ni(self, *a, **k):
    cb = list(k.get("callbacks") or []); cb.append(_P()); k["callbacks"] = cb
    return _oi(self, *a, **k)
pl.Trainer.__init__ = _ni

code = 0
try:
    Model = getattr(rfdetr, CFG["cls"])
    m = Model(resolution=int(CFG["res"]))
    m.train(dataset_dir=CFG["coco"], output_dir=OUT, **CFG["par"])
    b = _best()
    if b:
        shutil.copy2(b, RUN + "/weights/best.pt")
    last = (sorted(glob.glob(OUT + "/**/checkpoint.pth", recursive=True))
            or sorted(glob.glob(OUT + "/**/*last*.pth", recursive=True)))
    if last:
        shutil.copy2(last[0], RUN + "/weights/last.pt")
    if not os.path.exists(RUN + "/results.csv"):
        _sync([(CFG["par"]["epochs"], 0.0, None)])
except Exception:
    traceback.print_exc(); code = 1
open(RUN + "/EXIT", "w").write(str(code))
sys.exit(code)
'''


def _skrip_rfdetr(coco_abs: str, model: str, par: dict, run_parent: str) -> str:
    """Skrip RF-DETR MANDIRI untuk remote. Konfigurasi (kelas model, resolusi
    dijepit kelipatan 56, path COCO + run, hiperparameter) disuntik sebagai JSON;
    badannya statis (_RFDETR_BODY)."""
    import json as _json

    kelas = {"nano": "RFDETRNano", "small": "RFDETRSmall",
             "medium": "RFDETRMedium", "large": "RFDETRLarge"}
    res = max(56, int(round(float(par.get("resolution") or 560) / 56.0)) * 56)
    cfg = {
        "cls": kelas.get(model, "RFDETRNano"),
        "res": res,
        "coco": coco_abs,
        "run": run_parent + "/run",
        "par": {
            "epochs": int(par.get("epochs") or 100),
            "batch_size": int(par.get("batch_size") or 4),
            "grad_accum_steps": int(par.get("grad_accum_steps") or 4),
            "lr": float(par.get("lr") or 1e-4),
            "lr_encoder": float(par.get("lr_encoder") or 1.5e-4),
            "warmup_epochs": float(par.get("warmup_epochs") or 0.0),
            "early_stopping": bool(par.get("early_stopping") or False),
        },
    }
    return "CFG_JSON = " + repr(_json.dumps(cfg)) + "\n" + _RFDETR_BODY


def _sidik_log(dl: Path) -> tuple[int, int] | None:
    """(ukuran, mtime) salinan lokal log remote, atau None kalau belum ada.

    Dipakai batas diam. Log training bertambah tiap beberapa detik selama
    trainingnya hidup, jadi sidik yang tidak berubah berjam-jam adalah tanda
    macet yang tegas -- tidak seperti lamanya run, yang pada dataset besar
    hanya menandakan datanya banyak.
    """
    try:
        st = (dl / "remote.log").stat()
    except OSError:
        return None
    return (st.st_size, int(st.st_mtime))


def _ekor_log_remote(dl: Path, baris: int = 25) -> str:
    """Ekor salinan LOKAL log remote (.latih/L<n>/remote.log). Salinan ini
    ditarik tiap poll, jadi sebab kegagalan tetap terbaca walau remote sudah
    tak terjangkau dan foldernya sudah hilang."""
    p = dl / "remote.log"
    try:
        return "\n".join(p.read_text(errors="replace").splitlines()[-baris:])
    except OSError:
        return ""


# ------------------------------------------------- rekaman kesehatan remote
# Logikanya ada di services/sehat.py, dipakai bersama backend LOKAL dan KAGGLE
# supaya catatan ketiganya bisa dibandingkan langsung dan tak ada tiga versi
# yang pelan-pelan berbeda. Yang khas backend ini cuma PELARI-nya: perintah
# potret dijalankan lewat SSH, dan `_ssh_cek` dipakai (bukan `_ssh`) karena ia
# tak pernah melempar -- pemeriksa keadaan tak boleh menjatuhkan training yang
# diperiksanya hanya karena jaringannya sedang berkedip.


def _rekam_sehat(key: str, host: str, rroot: str, dl: Path, ds, nomor: int,
                 sebab: str, eks: dict | None, kernel: bool = False) -> dict:
    return sehat.rekam(lambda c: _ssh_cek(key, host, c, timeout=60),
                       dl, ds, nomor, sebab, eks, akar=rroot,
                       pid_file=f"{rroot}/run/PID", kernel=kernel,
                       mesin=f"remote {host}")


# --------------------------------------------------------------- main
# Baris kemajuan ultralytics di train.log remote, mis.
#   "      1/400      4.92G      1.001  ...  640: 6% ╸──── 1105/16543 2.0it/s 9:18<2:09:21"
# Diikat ke dua jangkar yang hanya dimiliki baris LATIH: "<epoch>/<total>"
# disusul kolom memori GPU ("4.92G"), dan "<batch>/<total> <laju>it/s". Baris
# validasi akhir epoch tidak punya kolom memori di posisi itu, jadi ia tidak
# ikut tertangkap dan tak bisa menurunkan angka epoch.
# Log ultralytics memakai warna dan kode kendali kursor; tanpa dibersihkan,
# barisnya diawali "\x1b[K" dan jangkar awal-baris tidak pernah cocok.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_POLA_EPOCH = re.compile(r"^\s*(\d+)/(\d+)\s+[\d.]+G\s")
_POLA_BATCH = re.compile(r"(\d+)/(\d+)\s+([\d.]+)it/s")


def maju_remote(dl: Path, ekor_byte: int = 60000) -> dict | None:
    """Kemajuan DI DALAM epoch yang sedang berjalan, dibaca dari salinan lokal
    log remote.

    KENAPA ADA

    Satu-satunya sumber kemajuan selama ini results.csv, dan ultralytics baru
    menulis satu baris di situ ketika sebuah epoch SELESAI. Pada dataset besar
    itu berarti kartu di UI diam di "epoch 0" selama satu epoch penuh: untuk
    coca-cola v2 (16.543 batch, 2 it/s) 2,3 jam tanpa satu pun angka bergerak,
    dan tahapnya tertulis "menyiapkan model dan membaca dataset" padahal
    modelnya sudah lama jalan. Dari layar itu tak bisa dibedakan dari training
    yang menggantung -- dan memang berkali-kali disangka begitu.

    Datanya sebenarnya sudah ada di sini: train.log remote ditarik tiap poll,
    dan tiap barisnya menyebut epoch keberapa, batch keberapa dari berapa, dan
    lajunya. Yang kurang cuma membacanya.

    Hanya EKOR berkas yang dibaca: log satu run bisa ratusan MB, dan yang
    dibutuhkan selalu baris terakhir.
    """
    try:
        with (dl / "remote.log").open("rb") as f:
            try:
                f.seek(-ekor_byte, os.SEEK_END)
            except OSError:
                f.seek(0)
            teks = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    # \r memisahkan pembaruan bilah dalam satu baris; keduanya diperlakukan
    # sebagai pemisah supaya pembaruan terakhir ikut terbaca.
    for baris in reversed(_ANSI.sub("", teks).replace("\r", "\n").splitlines()):
        m = _POLA_EPOCH.match(baris)
        if not m:
            continue
        b = _POLA_BATCH.search(baris)
        if not b:
            continue
        ep, ep_tot = int(m.group(1)), int(m.group(2))
        bt, bt_tot = int(b.group(1)), int(b.group(2))
        if ep <= 0 or bt_tot <= 0 or bt > bt_tot:
            continue
        return {"epoch": ep, "epochs": ep_tot, "batch": bt,
                "batch_total": bt_tot, "laju": float(b.group(3)),
                "persen": round(bt / bt_tot * 100, 1)}
    return None


def _tahap(ds, nomor: int, teks: str, maju: dict | None = None) -> None:
    """Catat TAHAP yang sedang dikerjakan, supaya UI tak diam begitu saja.

    Backend ini punya babak-babak panjang yang terjadi SEBELUM epoch pertama:
    mengirim dataset puluhan ribu gambar lewat rsync, lalu menunggu giliran
    GPU remote yang bisa dipegang training lain sampai berjam-jam. Selama itu
    results.csv belum ada sama sekali, jadi kartu di UI menunjukkan "jalan"
    dengan bilah 0% yang tak bergerak -- dari layar, itu tak bisa dibedakan
    dari training yang putus. Ditanya berkali-kali justru karena tampak putus,
    padahal sedang bekerja.

    Teksnya pendek dan menyebut APA yang sedang terjadi, bukan istilah dalam
    (rsync, flock), sebab yang membacanya orang yang menunggu hasil.
    """
    try:
        latih.perbarui(ds, nomor, tahap=teks, terdengar=_sekarang(),
                       maju_remote=maju)
    except Exception:                                   # noqa: BLE001
        pass                                            # catatan tahap tak boleh menggagalkan training


def _tahap_dari_remote(dl: Path, ep: int) -> str:
    """Tahap yang disimpulkan dari apa yang SUDAH ada di folder run lokal.

    Urutannya mengikuti apa yang benar-benar terjadi di remote:
    flock menahan SEBELUM python jalan dan keluarannya baru dialihkan ke
    train.log sesudah lock didapat, jadi train.log yang masih kosong berarti
    gilirannya belum datang. Begitu ada isinya tetapi epoch masih nol, yang
    berjalan pemuatan model dan penelusuran dataset.
    """
    if ep > 0:
        return ""                                       # epoch sudah jalan: bilahnya sendiri yang bicara
    if maju_remote(dl):
        return ""                                       # epoch pertama jalan: bilahnya yang bicara
    log = dl / "remote.log"
    try:
        ada_isi = log.is_file() and log.stat().st_size > 0
    except OSError:
        ada_isi = False
    if not ada_isi:
        return "menunggu giliran GPU di server (dipakai training lain)"
    return "menyiapkan model dan membaca dataset di server"


def lokasi_remote(isi: dict, st, rdir: str, nomor: int,
                  sambung: bool) -> tuple[str, str, str]:
    """(host, rroot, run_id) untuk run ini. Melempar kalau tak bisa disambung.

    Menyambung berarti MENEMPEL ke run yang SUDAH berjalan di remote, bukan
    memulai yang baru: hostnya diambil dari catatan run, bukan dari setelan
    sekarang, sebab setelan bisa sudah menunjuk mesin lain sementara training
    yang kita cari ada di mesin yang lama.
    """
    if not sambung:
        run_id = f"L{nomor}-{secrets.token_hex(3)}"
        return st.remote_ssh.strip(), f"{rdir}/{run_id}", run_id
    rr = isi.get("remote_run") or {}
    host, rroot = str(rr.get("host") or ""), str(rr.get("dir") or "")
    if not host or not rroot:
        raise RuntimeError(
            "catatan training ini tak menyebut lokasi run di server, jadi tak "
            "ada yang bisa disambung. Jalankan training baru.")
    return host, rroot, str(rr.get("run_id") or "")


def batalkan_remote(settings, rek: dict) -> tuple[bool, str]:
    """Best-effort: hentikan training di REMOTE lalu buang folder run-nya.

    KENAPA INI ADA
    --------------
    `latih.batalkan` hanya mematikan PENARIK lokal. Untuk backend Kaggle ada
    pasangannya (`latih_kaggle.batalkan_remote`) supaya kuota GPU berhenti
    terpakai; jalur Server luput. Akibatnya menekan Hentikan pada training
    server tampak berhasil di layar sementara GPU di mesin remote terus
    terpakai sampai run-nya selesai sendiri. Untuk coca-cola v2 itu 38 hari,
    dan selama itu run server berikutnya hanya akan menunggu kunci GPU lalu
    gagal sesudah TUNGGU_LOCK.

    Kenapa tidak cukup mengandalkan `finally` di penarik: penarik dihentikan
    dengan SIGTERM, dan SIGTERM mengakhiri proses tanpa menjalankan `finally`.
    Blok itu pun hanya menghapus folder, tidak pernah mematikan prosesnya.

    Yang dimatikan SELURUH GRUP proses, bukan satu PID. Pembungkus remote
    dijalankan lewat `setsid` dan mencatat `$$`, jadi ia pemimpin grup;
    mematikan grupnya ikut mengakhiri `flock`, `train.py`, dan worker
    DataLoader-nya. Mematikan induknya saja meninggalkan worker menggantung
    yang tetap memegang VRAM.

    TIDAK PERNAH melempar: pembatalan lokal tetap berlaku walau langkah ini
    gagal, dan kegagalannya dilaporkan sebagai pesan, bukan galat.
    """
    rr = (rek or {}).get("remote_run") or {}
    host, rroot = rr.get("host"), rr.get("dir")
    if not host or not rroot:
        return False, "tak ada catatan run remote untuk dihentikan"
    kunci = getattr(settings, "remote_key", "") or ""
    if not kunci:
        return False, "kunci SSH remote tidak diatur"
    key = str(Path(kunci).expanduser())
    # TERM dulu supaya ultralytics bisa menutup berkasnya, baru KILL. Tanda
    # minus di depan PID berarti GRUP; kalau grupnya sudah tidak ada, PID
    # tunggalnya dicoba sebagai cadangan.
    cmd = (f'p=$(cat {rroot}/run/PID 2>/dev/null); '
           'if [ -n "$p" ]; then '
           '  kill -TERM -"$p" 2>/dev/null || kill -TERM "$p" 2>/dev/null; '
           '  sleep 3; '
           '  kill -KILL -"$p" 2>/dev/null || kill -KILL "$p" 2>/dev/null; '
           'fi; '
           f'rm -rf {rroot}; echo DIHENTIKAN')
    try:
        r = _ssh(key, host, cmd, timeout=120)
    except Exception as e:                           # noqa: BLE001
        return False, f"ssh ke {host} gagal: {e}"[:200]
    if r.returncode != 0 or "DIHENTIKAN" not in (r.stdout or ""):
        return False, (f"remote {host} menolak: "
                       f"{(r.stderr or r.stdout or '').strip()[:160]}")
    log.info("remote %s: training dihentikan dan %s dibuang", host, rroot)
    return True, f"training di {host} dihentikan dan {rroot} dibuang"


def main() -> int:
    ds, nomor = Path(sys.argv[1]), int(sys.argv[2])
    # Mode SAMBUNG: penarik lokal mati (mesin dimulai ulang, proses terbunuh,
    # atau jaringan putus lebih dari sepuluh menit) sementara training di
    # remote JALAN TERUS. Tanpa mode ini run itu tertulis "hilang" selamanya
    # dan hasilnya hanya bisa diambil manual lewat SSH, padahal lokasinya
    # sudah tercatat rapi di `remote_run`.
    sambung = "--sambung" in sys.argv[3:]
    isi = latih.baca(ds, nomor)
    if isi is None:
        return 1
    st = get_settings()
    key = str(Path(st.remote_key).expanduser())
    py = st.remote_py or "python3"
    rdir = (st.remote_dir or "~/annotate-train").rstrip("/")

    dl = latih.dir_latih(ds, nomor)
    dl.mkdir(parents=True, exist_ok=True)
    (dl / "weights").mkdir(exist_ok=True)
    ds_dir = buatversi.dir_versi(ds, int(isi["versi"]))
    lokal_yaml = ds_dir / "data.yaml"
    if not lokal_yaml.is_file():
        latih.perbarui(ds, nomor, keadaan="gagal",
                       galat=f"versi v{isi['versi']} tak punya data.yaml")
        return 1

    try:
        host, rroot, run_id = lokasi_remote(isi, st, rdir, nomor, sambung)
    except RuntimeError as e:
        latih.perbarui(ds, nomor, keadaan="gagal", galat=str(e)[:260])
        return 1
    t0 = time.time()
    # Saat MENYAMBUNG, t0 diundur ke saat training di remote BENAR-BENAR mulai.
    # Tanpa ini "Terpakai" dan detik_total dihitung sejak penariknya disambung,
    # jadi run yang sudah 30 jam berjalan dilaporkan baru beberapa menit --
    # angka yang salah di situ lebih buruk daripada tidak ada angka, sebab ia
    # dipakai orang untuk menaksir sisa waktu.
    if sambung:
        _m = (isi.get("remote_run") or {}).get("mulai") or isi.get("mulai_pada")
        try:
            t0 = datetime.strptime(str(_m), "%Y-%m-%d %H:%M").timestamp()
        except (TypeError, ValueError):
            pass                                  # catatan lama tanpa stempel
    # Run dir remote HANYA boleh dihapus kalau kita TAHU training di sana sudah
    # berhenti. Kalau kita menyerah karena host tak terjangkau, training bisa
    # MASIH berjalan -- menghapus foldernya saat itu justru membunuhnya.
    bersihkan_remote = True
    # Dipakai juga oleh `finally`, jadi harus sudah ada SEBELUM try: kegagalan
    # di tahap pengiriman dataset pun berhak atas satu potret terakhir.
    sehat_terakhir = 0.0
    sehat_ekstrem: dict = {}
    rc = 1
    # Identitas run di REMOTE ikut dicatat. Tanpa ini, begitu poller lokal
    # menyerah (jaringan putus) tak ada satu pun catatan di mana training itu
    # berada -- padahal ia bisa MASIH berjalan di sana. Dengan ini folder remote
    # bisa diperiksa/disambung lagi, dan pesan gagal bisa menyebut lokasinya.
    # Saat MENYAMBUNG, `mulai_pada` tidak disentuh: training sudah berjalan
    # sejak tadi di remote, dan menuliskannya ulang membuat "Terpakai" di
    # kartu menghitung dari saat penariknya disambung, bukan dari saat
    # trainingnya mulai. Angka yang salah di situ lebih buruk daripada tidak
    # ada angka, sebab ia dipakai menaksir sisa waktu.
    awal = {} if sambung else {"mulai_pada": _sekarang()}
    # `galat=""`: saat MENYAMBUNG, record masih menyimpan pesan gagal dari
    # percobaan sebelumnya. Kartu tidak menampilkannya selama keadaannya
    # "jalan", tetapi begitu run ini nanti berakhir tidak wajar, pesan LAMA
    # itulah yang muncul sebagai sebabnya -- keterangan yang salah justru di
    # saat orang paling membutuhkannya benar.
    latih.perbarui(ds, nomor, keadaan="jalan", pid=os.getpid(), galat="", **awal,
                   remote_run={"host": host, "dir": rroot, "run_id": run_id,
                               "mulai": (isi.get("remote_run") or {}).get("mulai")
                               or _sekarang()})
    print(f"  backend: SERVER ({st.remote_nama}) via {host}"
          + (f"  [sambung {rroot}]" if sambung else ""), flush=True)
    _tahap(ds, nomor, ("menyambung kembali ke training yang berjalan di "
                       f"{st.remote_nama}") if sambung
           else f"menghubungi {st.remote_nama}")
    try:
        # Blok PERSIAPAN dilewati saat menyambung: folder run di remote sudah
        # ada, datasetnya sudah terkirim, dan trainingnya sudah berjalan di
        # sana. Mengirim ulang dataset puluhan ribu gambar ke run yang sedang
        # dipakai bukan cuma pemborosan -- ia menimpa data yang sedang dibaca.
        if not sambung:
            # Praperiksa koneksi + ruang kerja remote.
            home = _ssh_ok(key, host, "echo $HOME")
            _ssh_ok(key, host, f"mkdir -p {rroot}/run {rdir}")
            ds_abs = f"{home}/{rroot[2:]}/ds" if rroot.startswith("~/") else f"{rroot}/ds"

            arsitektur = (isi.get("arsitektur") or "yolo").strip().lower()
            run_parent = ds_abs.rsplit("/", 1)[0]       # = <home>/<rroot>

            if arsitektur == "rfdetr":
                # RF-DETR: dataset dikirim dalam FORMAT COCO (bukan YOLO), dan skrip
                # memakai interpreter remote KHUSUS rfdetr (venv terpisah di remote,
                # supaya torch/deps-nya tak mengusik env YOLO/ultralytics remote).
                from . import ekspor_coco
                py = (st.remote_py_rfdetr or "").strip() or py
                _tahap(ds, nomor, f"menyiapkan dataset COCO lalu mengirim ke {st.remote_nama}")
                print(f"  ekspor versi {ds_dir.name} ke COCO lalu kirim "
                      f"-> {host}:{rroot}/ds/ …", flush=True)
                with tempfile.TemporaryDirectory() as tmp:
                    coco_lokal = Path(tmp) / "coco"
                    ekspor_coco.versi_ke_coco(ds_dir, coco_lokal)
                    r = _rsync(key, str(coco_lokal) + "/", f"{host}:{rroot}/ds/")
                    if r.returncode != 0:
                        raise RuntimeError(f"rsync COCO gagal: {r.stderr[:200]}")
                _tulis_remote(key, host, f"{rroot}/train.py",
                              _skrip_rfdetr(ds_abs, isi.get("rfdetr_model") or "nano",
                                            dict(isi.get("par") or {}), run_parent))
            else:
                # YOLO: kirim pohon versi + data.yaml bersih + bobot, skrip ultralytics.
                _tahap(ds, nomor, f"mengirim dataset {ds_dir.name} ke {st.remote_nama}")
                print(f"  kirim dataset {ds_dir.name} -> {host}:{rroot}/ds/ …",
                      flush=True)
                r = _rsync(key, str(ds_dir) + "/", f"{host}:{rroot}/ds/")
                if r.returncode != 0:
                    raise RuntimeError(f"rsync dataset gagal: {r.stderr[:200]}")
                # Bobot awal: berkas lokal dikirim; nama pra-latih diunduh remote sendiri.
                bl = _bobot_lokal(isi["bobot"])
                if bl is not None:
                    _rsync(key, str(bl), f"{host}:{rroot}/bobot.pt")
                    bobot_remote = f"{run_parent}/bobot.pt"
                else:
                    bobot_remote = isi["bobot"]
                par = dict(isi.get("par") or {})
                if isi["tugas"] == "pose":
                    par = _sesuaikan_par_pose(par, lokal_yaml)
                _tulis_remote(key, host, f"{rroot}/ds/data.yaml",
                              _data_yaml_remote(lokal_yaml, ds_abs))
                _tulis_remote(key, host, f"{rroot}/train.py",
                              _skrip_latih(f"{ds_abs}/data.yaml", bobot_remote,
                                           isi["tugas"], par, run_parent))

            # flock menahan selama training -> satu training per GPU remote (serial).
            # Dijalankan lewat wrapper jalan.sh supaya EXIT dan PID selalu ada.
            _tulis_remote(key, host, f"{rroot}/jalan.sh",
                          _skrip_jalan(rroot, f"{rdir}/.gpu.lock", py))
            luncur = (f"cd {rroot} && mkdir -p run && "
                      "(setsid sh jalan.sh >/dev/null 2>&1 </dev/null &) "
                      "; echo LAUNCHED")
            _ssh_ok(key, host, luncur, timeout=60)
        print(f"  training berjalan di {st.remote_nama} (poll tiap {POLL}s) …", flush=True)
        _tahap(ds, nomor, f"menunggu giliran GPU di {st.remote_nama}")

        # Poll: tarik hasil + deteksi selesai (berkas EXIT) / mati. TAHAN gangguan
        # SSH transien: selama run berjam-jam (ratusan-ribuan poll) satu kedipan
        # jaringan TAK boleh dibaca 'proses mati' lalu membatalkan + menghapus
        # training yang sebenarnya masih jalan. 'Mati' hanya disimpulkan kalau SSH
        # SUKSES dan cek PID (kill -0) benar-benar menjawab 0. Kegagalan koneksi beruntun
        # (host benar-benar tak terjangkau) baru menyerah setelah MAKS_SSH_GAGAL.
        ep_lama = -1
        exit_s = ""
        ssh_gagal = 0
        # Sidik log remote + saat terakhir ada pergerakan, untuk batas diam.
        sidik_log = None
        # -1 = belum tahu sampai byte ke berapa log remote sudah ditarik.
        # Untuk run baru remote menjawab 0 (log masih kosong), jadi salinannya
        # utuh sejak baris pertama; saat MENYAMBUNG ia menjawab ujung dikurangi
        # LOG_EKOR_AWAL.
        log_off = -1
        ep_diam = -1
        gerak_terakhir = time.time()
        # Toleransi dihitung dalam SATUAN WAKTU, bukan jumlah poll: dulu
        # angkanya 30 poll dengan catatan "= ~10 menit", dan begitu POLL
        # dipercepat jadi 15 detik, toleransi yang sama ikut menyusut jadi 7,5
        # menit tanpa ada yang memutuskannya. Menyerah TIDAK merusak apa pun
        # (folder run di remote dibiarkan), jadi 10 menit boleh longgar.
        MAKS_SSH_GAGAL = max(2, round(600 / POLL))
        # Wrapper menulis run/PID dalam sekejap; 2 menit adalah kelonggaran
        # jauh di atas cukup. Sesudah itu, PID yang tetap tak ada berarti
        # peluncuran remote memang gagal -- bukan ditunggu selamanya.
        MAKS_BELUM_PID = max(2, round(120 / POLL))
        belum_pid = 0
        while True:
            time.sleep(POLL)
            _rsync(key, f"{host}:{rroot}/run/results.csv", str(dl / "results.csv"))
            _rsync(key, f"{host}:{rroot}/run/weights/", str(dl / "weights") + "/")
            # Log remote ditarik TIAP POLL, bukan cuma saat gagal. Dulu log cuma
            # dibaca lewat `ssh tail` SESUDAH gagal -- padahal saat gagal itulah
            # SSH paling mungkin mati, dan sesudahnya folder remote dihapus,
            # jadi diagnosisnya hilang selamanya. Dengan salinan lokal ini,
            # sebab kegagalan SELALU tersimpan (termasuk pesan flock "GPU remote
            # sedang dipakai" yang ikut masuk train.log).
            #
            # Yang ditarik hanya byte BARUNYA, bukan berkas utuh; alasan
            # lengkapnya di _tarik_log.
            log_off = _tarik_log(key, host, rroot, dl, log_off)
            n = int((latih.baca_hasil_csv(dl) or {}).get("epoch") or 0)
            epoch_baru = n != ep_lama
            if epoch_baru:
                ep_lama = n
                print(f"  epoch {n}  · {int(time.time()-t0)//60}m", flush=True)
            # DENYUT, ditulis tiap poll yang berhasil. Inilah yang membedakan
            # "sedang bekerja tetapi belum ada epoch" dari "penariknya sudah
            # mati": yang pertama tetap berdenyut, yang kedua berhenti. Tanpa
            # denyut, keduanya tampak sama persis di layar.
            _tahap(ds, nomor, _tahap_dari_remote(dl, n), maju_remote(dl))
            # POTRET keadaan mesin remote: tiap epoch baru dan tiap SEHAT_MENIT.
            # Poll pertama selalu kebagian (sehat_terakhir = 0), jadi selalu ada
            # satu sampel AWAL untuk dibandingkan dengan sampel terakhir nanti.
            if sehat.saatnya(time.time() - sehat_terakhir, epoch_baru):
                sehat_terakhir = time.time()
                sehat_ekstrem = _rekam_sehat(
                    key, host, rroot, dl, ds, nomor,
                    f"epoch {n}" if epoch_baru else "berkala", sehat_ekstrem)
            ok, out = _ssh_cek(key, host, _perintah_exit(rroot))
            if ok and out != "":
                exit_s = out                      # skrip remote menulis kode selesai
                break
            # Pergerakan = log remote bertambah ATAU epoch bertambah. Dicatat
            # dulu, baru batasnya diuji, supaya poll yang bergerak tidak bisa
            # terhitung diam.
            sidik_baru = _sidik_log(dl)
            if sidik_baru != sidik_log or n != ep_diam:
                sidik_log, ep_diam = sidik_baru, n
                gerak_terakhir = time.time()
            diam = time.time() - gerak_terakhir
            if BATAS_DIAM_JAM and diam > BATAS_DIAM_JAM * 3600:
                bersihkan_remote = False
                raise RuntimeError(
                    f"log training di remote tidak bertambah selama "
                    f"{int(diam // 3600)} jam dan tidak ada epoch baru, jadi "
                    f"run-nya dianggap macet. Folder {rroot} dibiarkan utuh "
                    "supaya bobotnya bisa diambil.")
            if BATAS_JAM and time.time() - t0 > BATAS_JAM * 3600:
                bersihkan_remote = False
                raise RuntimeError(
                    f"run melewati batas {BATAS_JAM} jam tanpa selesai. Folder "
                    f"{rroot} dibiarkan utuh supaya bobotnya bisa diambil.")
            ok2, hidup = (False, "")
            if ok:                                # EXIT belum ada -> cek proses
                ok2, hidup = _ssh_cek(key, host, _perintah_hidup(rroot))
            if ok and ok2:
                ssh_gagal = 0                     # koneksi sehat, jawaban tegas
                if hidup == "belum":              # wrapper belum menulis PID
                    belum_pid += 1
                    if belum_pid >= MAKS_BELUM_PID:
                        exit_s = EXIT_TAKLUNCUR
                        break
                elif hidup != "1":
                    exit_s = "1"                  # proses hilang tanpa EXIT (OOM/kill)
                    break
            else:
                ssh_gagal += 1                    # koneksi/perintah gagal: TRANSIEN
                if ssh_gagal >= MAKS_SSH_GAGAL:
                    # Training di remote kemungkinan MASIH hidup -> jangan sentuh
                    # foldernya (dulu `finally` menghapusnya begitu jaringan pulih,
                    # membunuh training yang sebenarnya masih berjalan).
                    bersihkan_remote = False
                    raise RuntimeError(
                        f"remote {host} tak terjangkau {ssh_gagal}x berturut "
                        f"(~{ssh_gagal * POLL // 60} menit). Training mungkin MASIH "
                        f"berjalan di sana dan TIDAK dibatalkan. Folder {rroot} "
                        "sengaja dibiarkan utuh supaya hasilnya bisa diambil lagi.")

        # Tarik hasil final.
        _rsync(key, f"{host}:{rroot}/run/results.csv", str(dl / "results.csv"))
        _rsync(key, f"{host}:{rroot}/run/weights/", str(dl / "weights") + "/")
        best = dl / "weights" / "best.pt"
        if exit_s == "0" and best.is_file():
            _tahap(ds, nomor, "menarik bobot dari server")
            latih.perbarui(ds, nomor, keadaan="selesai", selesai_pada=_sekarang(),
                           tahap="", maju_remote=None,
                           detik_total=round(time.time() - t0, 1), remote_run=None)
            print(f"  SELESAI · bobot: {best}", flush=True)
            rc = 0
        else:
            # Sebab kegagalan dibaca dari SALINAN LOKAL log remote (ditarik tiap
            # poll) -- selalu ada, bahkan saat SSH sudah mati. ssh tail hanya
            # dipakai sebagai pelengkap kalau salinan lokalnya kosong.
            ekor = _ekor_log_remote(dl)
            if not ekor:
                _ok, ekor = _ssh_cek(key, host, f"tail -n 25 {rroot}/train.log 2>/dev/null")
            ep = int((latih.baca_hasil_csv(dl) or {}).get("epoch") or 0)
            punya = (dl / "weights" / "best.pt").is_file()
            # Jujur soal apa yang SEBENARNYA terjadi: berapa epoch sempat jalan
            # dan apakah bobotnya ada. "gagal" tanpa keterangan membuat orang
            # mengira kerjanya hilang padahal bobotnya ada di folder.
            konteks = f"berhenti setelah {ep} epoch" if ep else "berhenti sebelum epoch pertama"
            if punya:
                konteks += "; bobot terakhir (best.pt) TERSIMPAN dan bisa dipakai"
            pesan = (ekor.strip()[-240:] if ekor.strip() else
                     "log remote kosong/tak terbaca")
            # Kode keluar khas dari wrapper remote diterjemahkan jadi sebab yang
            # bisa ditindaklanjuti, bukan "training remote gagal" tanpa isi.
            if exit_s == EXIT_LOCK:
                konteks = (f"GPU di {st.remote_nama} dipakai training lain selama "
                           f"lebih dari {_lama(TUNGGU_LOCK)}")
                pesan = "jalankan ulang setelah training di mesin itu selesai"
            elif exit_s == EXIT_TAKLUNCUR:
                konteks = "proses training tak pernah muncul di mesin remote"
                pesan = ("peluncuran gagal, cek python/ultralytics di "
                         f"{st.remote_nama}. " + pesan)
            elif exit_s == EXIT_CD:
                konteks = f"folder kerja {rroot} tak bisa dibuka di remote"
            latih.perbarui(ds, nomor, keadaan="gagal",
                           galat=f"training remote gagal, {konteks}. {pesan}")
            print(f"  GAGAL di remote ({konteks}):\n" + (ekor or "(log kosong)"),
                  flush=True)
            print(f"  keadaan mesin remote terekam di {dl / 'sehat.log'}",
                  flush=True)
            rc = 1
    except Exception as e:                           # noqa: BLE001
        import traceback
        traceback.print_exc()
        latih.perbarui(ds, nomor, keadaan="gagal", galat=str(e)[:260])
        rc = 1
    finally:
        # POTRET TERAKHIR, sebelum folder remote disentuh. Inilah satu-satunya
        # kesempatan yang tersisa: sesudah `rm -rf` di bawah tak ada lagi yang
        # bisa ditanya, dan justru run yang GAGAL yang paling perlu menjawab.
        # Log kernel ikut dibaca hanya saat gagal -- di situ OOM jadi tertuduh.
        _rekam_sehat(key, host, rroot, dl, ds, nomor, f"berakhir rc={rc}",
                     sehat_ekstrem, kernel=(rc != 0))
        if bersihkan_remote:
            try:
                _ssh(key, host, f"rm -rf {rroot}", timeout=60)   # bersihkan remote
            except Exception:                        # noqa: BLE001
                pass
        else:
            print(f"  folder remote {rroot} DIBIARKAN (training mungkin masih "
                  "berjalan di sana)", flush=True)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
