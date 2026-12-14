"""
Backend training KEEMPAT: Lightning AI (GPU awan, SDK Python).

KENAPA ADA, DAN APA YANG BUKAN
------------------------------
HIGOLAB sudah punya tiga tempat melatih: GPU server ini, GPU mesin lain lewat
SSH, dan Kaggle. Kaggle tier gratisnya paling murah hati yang ada (30
jam/minggu, sesi 12 jam) tetapi kuotanya habis, dan saat habis tidak ada ke
mana-mana.

BACA INI SEBELUM MENGANGGAPNYA CADANGAN GRATIS. Lightning AI BUKAN pengganti
gratis Kaggle. Dibaca dari halaman harga resminya (lightning.ai/pricing, 14
Desember 2026): paket Free seharga $0 memberi SATU Studio CPU yang harus
di-restart tiap 4 jam, dan akses GPU-nya bayar sesuai pemakaian, ditagih per
detik. Tidak ada jam GPU gratis di paket itu. Pro $50/bulan (240 kredit per
tahun), Teams $140/bulan.

Angka "80 jam GPU gratis" yang beredar di artikel pihak ketiga tidak ada di
halaman resminya; yang mendekati itu program akademik yang butuh verifikasi
kampus. Jadi backend ini berguna kalau memang berlangganan atau punya kredit,
BUKAN sebagai tempat lari saat kuota Kaggle habis.

PELAJARAN DARI KAGGLE YANG DIBAWA KE SINI SEJAK AWAL
----------------------------------------------------
Jalur Kaggle sempat membakar 11 jam 31 menit kuota GPU untuk NOL bobot. Empat
sebabnya ditangani di sini sejak baris pertama, bukan ditambal belakangan:

1. SATU ARKIP, BUKAN RATUSAN RIBU BERKAS. Di Kaggle, melatih langsung dari
   mount jaringan membuat Ultralytics memindai label 5,3 berkas/detik: 183.338
   gambar berarti ~10 jam hanya untuk memindai, dan epoch pertama tidak pernah
   tercapai. Di sini versi dikirim sebagai SATU berkas .tar lalu dibongkar ke
   disk lokal job. Satu unggahan besar jauh lebih cepat daripada 131.880
   unggahan kecil, dan pembacaannya pun lokal.

2. BERHENTI SEBELUM BATAS, DAN JANGAN MULAI EPOCH YANG TIDAK MUAT. Syaratnya
   bukan "belum lewat batas" melainkan "masih cukup untuk satu epoch lagi",
   memakai lama epoch yang baru saja terukur.

3. GAGAL LAMA TANPA EPOCH TIDAK DIULANG. Kegagalan sesudah berjam-jam berjalan
   bukan hal sesaat; mengulangnya cuma membakar jam GPU lagi.

4. SEBAB GAGAL DIAMBIL DARI LOG JOB, bukan dari teks status. Di Kaggle pesan
   yang sampai ke user adalah peringatan versi CLI yang tidak ada hubungannya,
   dan itu memakan waktunya sehari penuh.

SATU SENTUHAN JARINGAN
----------------------
Semua panggilan ke Lightning lewat kelas `Awan`. Tes memalsukan KELAS ITU,
bukan di bawahnya, persis seperti `_kg` di jalur Kaggle. SDK-nya diimpor
MALAS (di dalam metode), supaya modul ini bisa diimpor dan diuji di venv yang
tidak memasang lightning-sdk sama sekali.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tarfile
import time
from pathlib import Path

# ============================================================
# KONFIGURASI
# ============================================================
# Kunci service-account Lightning (berawalan "lit_sa_"). Dibaca dari env supaya
# TIDAK pernah masuk git maupun catatan job.
KUNCI_ENV = "LIGHTNING_API_KEY"
# Teamspace tujuan, bentuknya "<pemilik>/<teamspace>".
TEAMSPACE_ENV = "LIGHTNING_TEAMSPACE"

# Mesin yang diminta. L4 dipilih sebagai bawaan: lebih cepat daripada T4 dan
# masih termasuk perangkat murah di tier gratis.
MESIN = os.environ.get("LABELAPP_LIGHTNING_MESIN", "L4") or "L4"
# Studio tempat dataset ditaruh dan job dijalankan.
STUDIO = os.environ.get("LABELAPP_LIGHTNING_STUDIO", "higolab") or "higolab"
# Berhenti rapi sesudah sekian jam. Lightning tidak memotong sesi sekeras
# Kaggle, tetapi kredit gratis habis diam-diam kalau job dibiarkan berlari,
# jadi batas ini tetap ada.
BATAS_JAM = float(os.environ.get("LABELAPP_LIGHTNING_BATAS_JAM", "11") or 11)
# Leg yang BERJALAN lebih lama dari ini lalu tetap nol epoch tidak diulang.
MAKS_SIA_SIA_DETIK = int(
    os.environ.get("LABELAPP_LIGHTNING_MAKS_SIA_SIA", "1800") or 1800)
MAKS_COBA_LEG = max(1, int(os.environ.get("LABELAPP_LIGHTNING_COBA", "3") or 3))
# Jeda poll status job.
JEDA_POLL = float(os.environ.get("LABELAPP_LIGHTNING_JEDA", "20") or 20)


def siap(settings=None) -> tuple[bool, str]:
    """Backend Lightning siap dipakai? Hanya memeriksa KONFIGURASI -- murah,
    aman dipanggil tiap muat halaman. Sambungan sungguhan diuji saat Jalankan;
    kalau kunci ditolak, training ditandai gagal dengan pesan jelas, bukan
    menggantung halaman form."""
    if not (os.environ.get(KUNCI_ENV) or "").strip():
        return False, "kunci Lightning (LIGHTNING_API_KEY) belum disetel"
    if not (os.environ.get(TEAMSPACE_ENV) or "").strip():
        return False, "teamspace Lightning (LIGHTNING_TEAMSPACE) belum disetel"
    try:
        import lightning_sdk  # noqa: F401
    except Exception:                                    # noqa: BLE001
        return False, "paket lightning-sdk belum terpasang"
    return True, ""


def _slug(t: str) -> str:
    """Nama yang aman dipakai Lightning: huruf kecil, angka, strip."""
    s = re.sub(r"[^a-z0-9-]+", "-", str(t).lower()).strip("-")
    return re.sub(r"-{2,}", "-", s)[:60] or "higolab"


def nama_job(ds, nomor: int, leg: int) -> str:
    return _slug(f"higolab-{Path(ds).name}-l{int(nomor)}-leg{int(leg)}")


def nama_arkip(ds, versi: int) -> str:
    return f"{_slug(f'higolab-{Path(ds).name}-v{int(versi)}')}.tar"


# ============================================================
# PAKET DATASET: SATU ARKIP
# ============================================================

def paketkan(versi_dir: Path, tujuan: Path) -> Path:
    """Bungkus satu versi jadi SATU berkas .tar.

    Tanpa kompresi, dan itu disengaja: isinya JPEG yang sudah termampat, jadi
    gzip hanya menambah waktu CPU di kedua ujung tanpa mengecilkan apa pun yang
    berarti. Yang dicari di sini bukan ukuran melainkan JUMLAH BERKAS: satu
    unggahan besar jauh lebih cepat daripada 131.880 unggahan kecil, dan di
    sisi sana ia dibongkar sekali ke disk lokal.
    """
    tujuan = Path(tujuan)
    tujuan.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tujuan, "w") as t:
        t.add(str(versi_dir), arcname="ds")
    return tujuan


# ============================================================
# SATU-SATUNYA SENTUHAN JARINGAN
# ============================================================

class Awan:
    """Pembungkus tipis lightning_sdk. Tes memalsukan KELAS INI.

    SDK diimpor MALAS supaya modul ini tetap bisa diimpor dan diuji di venv
    yang tidak memasang lightning-sdk.
    """

    def __init__(self, teamspace: str = "", studio: str = "", mesin: str = ""):
        self.teamspace = teamspace or os.environ.get(TEAMSPACE_ENV, "")
        self.nama_studio = studio or STUDIO
        self.mesin = mesin or MESIN

    # -- bahan SDK ---------------------------------------------------
    def _sdk(self):
        import lightning_sdk
        return lightning_sdk

    def studio(self):
        sdk = self._sdk()
        return sdk.Studio(name=self.nama_studio, teamspace=self.teamspace)

    # -- operasi yang dipakai orkestrator -----------------------------
    def unggah(self, lokal: Path, jauh: str) -> None:
        self.studio().upload_file(str(lokal), jauh, progress_bar=False)

    def jalankan(self, nama: str, perintah: str, env: dict | None = None):
        sdk = self._sdk()
        mesin = getattr(sdk.Machine, self.mesin, None) or self.mesin
        return sdk.Job.run(name=nama, command=perintah, machine=mesin,
                           studio=self.studio(), teamspace=self.teamspace,
                           env=dict(env or {}))

    def job(self, nama: str):
        sdk = self._sdk()
        return sdk.Job(name=nama, teamspace=self.teamspace)

    def status(self, job) -> str:
        """Nama status sebagai teks: Pending/Running/Completed/Failed/Stopped."""
        return str(getattr(job, "status", "") or "").split(".")[-1]

    def log(self, job) -> str:
        try:
            return str(job.logs)
        except Exception:                                # noqa: BLE001
            return ""

    def tarik(self, job, tujuan: Path) -> None:
        Path(tujuan).mkdir(parents=True, exist_ok=True)
        job.download_artifacts(str(tujuan))

    def hentikan(self, job) -> None:
        job.stop()


# Diganti di tes. Produksi memakai Awan apa adanya.
_AWAN = Awan


# ============================================================
# MEMBACA KEADAAN JOB
# ============================================================
# Status Lightning (enum Status): Pending, Running, Completed, Failed,
# Stopped, Stopping, Deleted, NotCreated. Dipetakan ke tiga jawaban yang
# dipakai orkestrator, supaya penambahan nilai baru di SDK tidak diam-diam
# terbaca "sukses".
SELESAI_BAIK = ("completed",)
SELESAI_BURUK = ("failed", "stopped", "deleted")
MENGANTRE = ("pending", "notcreated")


def hasil_dari_status(status: str) -> str:
    """'complete' | 'error' | 'jalan' | 'antre'."""
    s = str(status or "").strip().lower()
    if s in SELESAI_BAIK:
        return "complete"
    if s in SELESAI_BURUK:
        return "error"
    if s in MENGANTRE:
        return "antre"
    return "jalan"


def sedang_jalan(status: str) -> bool:
    """Hanya keadaan RUNNING yang benar-benar memakai GPU. Mengantre tidak
    ditagih, dan menghitungnya sebagai pemakaian membuat jatah tampak habis
    padahal belum -- kekeliruan yang sudah terjadi di jalur Kaggle."""
    return str(status or "").strip().lower() == "running"


def sebab_dari_log(teks: str) -> str:
    """Baris galat SUNGGUHAN dari log job.

    Diambil baris pengecualian Python terakhir. Baris berindentasi dilewati
    (itu bingkai traceback dan gema kode sumber, bukan sebabnya), begitu pula
    peringatan yang tidak menjelaskan apa-apa. Lihat kegagalan logo-v1 di
    jalur Kaggle: pesan yang sampai ke user adalah peringatan versi CLI, dan
    sebab sungguhannya tidak kelihatan sama sekali.
    """
    buang = ("warning", "deprecat", "futurewarning", "userwarning")
    baris = []
    for baku in str(teks or "").splitlines():
        b = baku.strip()
        if not b or baku[:1].isspace() or any(x in b.lower() for x in buang):
            continue
        baris.append(b)
    salah = [b for b in baris
             if re.match(r"^[A-Za-z_][\w.]*(Error|Exception|Interrupt)\b", b)]
    if salah:
        return salah[-1][:300]
    return " | ".join(baris[-2:])[:300]


# ============================================================
# SKRIP YANG BENAR-BENAR MELATIH DI SISI LIGHTNING
# ============================================================
# Dibuat dari templat dengan penggantian token (bukan .format) supaya kurung
# di dalam kode Python tidak bentrok -- sama seperti jalur Kaggle.
_TEMPLAT = '''
import json, os, glob, shutil, subprocess, sys, tarfile, time

T_MULAI = time.time()
PAR    = json.loads(r"""__PAR_JSON__""")
TUGAS  = "__TUGAS__"
BOBOT  = "__BOBOT__"
RUN    = "__RUN__"
ARKIP  = "__ARKIP__"
HASIL  = "__HASIL__"
BATAS_DETIK = float(__BATAS_JAM__) * 3600.0

print("MULAI", time.strftime("%Y-%m-%d %H:%M:%S"), flush=True)
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "ultralytics"],
               check=True)
import torch
print("GPU", torch.cuda.is_available(), torch.cuda.device_count(), flush=True)

# --- BONGKAR ARKIP KE DISK LOKAL ---------------------------------------
# Satu berkas .tar, dibongkar sekali. Inilah yang membedakannya dari jalur
# Kaggle, di mana Ultralytics memindai ratusan ribu berkas langsung dari mount
# jaringan 5,3 berkas/detik dan tidak pernah sampai ke epoch pertama.
KERJA = "/tmp/higolab-ds"
if not os.path.isdir(KERJA):
    t0 = time.time()
    os.makedirs(KERJA, exist_ok=True)
    with tarfile.open(ARKIP) as t:
        t.extractall(KERJA)
    print("BONGKAR selesai %.1f dtk" % (time.time() - t0), flush=True)

ys = glob.glob(KERJA + "/**/data.yaml", recursive=True)
assert ys, "data.yaml tak ketemu di dalam arkip"
SRC = os.path.dirname(sorted(ys, key=len)[0])
print("DATASET_DI", SRC, flush=True)

import yaml
y = yaml.safe_load(open(os.path.join(SRC, "data.yaml")))
y["path"] = SRC
for k in ("train", "val", "test"):
    sub = {"val": "valid/images"}.get(k, k + "/images")
    if os.path.isdir(os.path.join(SRC, os.path.dirname(sub))):
        y[k] = sub
DATA_YAML = "/tmp/data.yaml"
yaml.safe_dump(y, open(DATA_YAML, "w"), sort_keys=False, allow_unicode=True)

os.makedirs(HASIL, exist_ok=True)

def _salin_hasil():
    """Salin results.csv + bobot ke folder HASIL (teamspace drive).

    Dipanggil TIAP epoch, supaya job yang mati mendadak paling banyak
    kehilangan satu epoch. Di jalur Kaggle pelajaran ini dibayar mahal:
    kegagalan di tengah berarti leg itu tidak meninggalkan apa pun.
    """
    base = os.path.join("/tmp/runs", RUN)
    try:
        if os.path.exists(base + "/results.csv"):
            shutil.copy(base + "/results.csv", HASIL + "/results.csv")
        for w in ("last.pt", "best.pt"):
            p = base + "/weights/" + w
            if os.path.exists(p):
                shutil.copy(p, HASIL + "/" + w)
    except Exception as e:
        print("SALIN_SKIP", str(e)[:80], flush=True)

from ultralytics import YOLO

# Jangan mulai epoch yang tidak akan muat: syaratnya bukan "belum lewat batas"
# melainkan "masih cukup untuk SATU EPOCH LAGI", memakai lama epoch yang baru
# saja terukur. Sisa waktu sesudah batas itulah cadangan menyimpan.
_ep = [time.time()]

def _awal_epoch(trainer):
    _ep[0] = time.time()

def _tiap_epoch(trainer):
    _salin_hasil()
    kini = time.time()
    lama = max(0.0, kini - _ep[0])
    sisa = BATAS_DETIK - (kini - T_MULAI)
    if sisa <= 0 or sisa < lama:
        print("BATAS_WAKTU berhenti rapi: sisa %.1f mnt, satu epoch %.1f mnt"
              % (sisa / 60.0, lama / 60.0), flush=True)
        trainer.stop = True

model = YOLO(BOBOT)
model.add_callback("on_train_epoch_start", _awal_epoch)
model.add_callback("on_fit_epoch_end", _tiap_epoch)
model.train(data=DATA_YAML, task=TUGAS, project="/tmp/runs", name=RUN,
            exist_ok=True, **PAR)
_salin_hasil()
print("SELESAI dalam %d detik" % int(time.time() - T_MULAI), flush=True)
'''


def skrip_latih(tugas: str, bobot: str, par: dict, *, run: str, arkip: str,
                hasil: str, batas_jam: float = BATAS_JAM) -> str:
    """Rakit skrip yang dijalankan job. Murni -> diuji tanpa jaringan."""
    return (_TEMPLAT
            .replace("__PAR_JSON__", json.dumps(par))
            .replace("__TUGAS__", str(tugas))
            .replace("__BOBOT__", str(bobot))
            .replace("__RUN__", str(run))
            .replace("__ARKIP__", str(arkip))
            .replace("__HASIL__", str(hasil))
            .replace("__BATAS_JAM__", repr(float(batas_jam))))


def serap_hasil(unduhan: Path, tujuan: Path) -> int:
    """Pindahkan results.csv + bobot dari hasil unduhan ke .latih/L<n>/.

    Dicari REKURSIF menurut NAMA, bukan menurut jalur yang ditebak: tata letak
    artefak Lightning belum pernah saya verifikasi langsung, dan menebaknya
    berarti menaruh seluruh rantai penyelamatan bobot di atas asumsi.
    Kembalikan jumlah epoch menurut results.csv (0 kalau tidak ada).
    """
    unduhan, tujuan = Path(unduhan), Path(tujuan)
    (tujuan / "weights").mkdir(parents=True, exist_ok=True)
    ep = 0
    rc = next(iter(sorted(unduhan.rglob("results.csv"))), None)
    if rc is not None:
        shutil.copy2(rc, tujuan / "results.csv")
        try:
            ep = max(0, sum(1 for _ in rc.open()) - 1)
        except OSError:
            ep = 0
    for w in ("last.pt", "best.pt"):
        p = next(iter(sorted(unduhan.rglob(w))), None)
        if p is not None:
            shutil.copy2(p, tujuan / "weights" / w)
    return ep
