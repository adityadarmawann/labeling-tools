"""
Backend training KEEMPAT: Lightning AI (GPU awan, SDK Python).

KENAPA ADA
----------
HIGOLAB sudah punya tiga tempat melatih: GPU server ini, GPU mesin lain lewat
SSH, dan Kaggle. Kaggle tier gratisnya paling murah hati (30 jam/minggu, sesi
12 jam) tetapi kuotanya habis, dan saat habis tidak ada ke mana-mana. Lightning
AI memberi hibah awal sekitar 80 jam GPU sekali saja plus kredit bulanan, jadi
ia cadangan yang masuk akal: bukan pengganti Kaggle, melainkan tempat lari
ketika Kaggle mentok.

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
