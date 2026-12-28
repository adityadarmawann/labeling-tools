"""
Melatih model YOLO dari sebuah VERSI dataset.

Acuannya train-rvm-v14.py. Angkanya tidak disalin begitu saja: tiap parameter
yang berbeda dari bawaan Ultralytics membawa alasannya sendiri di PRESET_V14,
karena angka tanpa alasan adalah angka yang akan diubah orang berikutnya tanpa
tahu apa yang ia batalkan.

TIGA KEPUTUSAN RANCANGAN YANG PERLU DIKETAHUI LEBIH DULU

1. TRAINING BERJALAN SEBAGAI SUBPROSES, BUKAN THREAD.
   Satu training memakan berjam-jam. Server dev berjalan dengan --reload dan
   menyalakan ulang dirinya tiap kali ada berkas berubah; server produksi pun
   sekali waktu di-restart. Thread di dalam proses server akan mati bersamanya
   dan membuang pekerjaan setengah jalan tanpa sisa. Subproses yang terlepas
   bertahan melewati itu.

2. KEMAJUAN DIBACA DARI DISK, BUKAN DARI MEMORI.
   Konsekuensi dari nomor 1: tidak ada objek di memori yang bisa ditanyai.
   Untungnya Ultralytics sendiri menulis results.csv tiap epoch, jadi kemajuan
   dan metriknya bisa dibaca dari situ oleh siapa pun, kapan pun — termasuk
   sesudah server dinyalakan ulang di tengah training.

3. SATU TRAINING PADA SATU WAKTU.
   Bukan kerapian: satu training YOLO mengisi hampir seluruh VRAM. Dua
   sekaligus di kartu 8 GB bukan dua kali lebih cepat melainkan dua-duanya
   gagal kehabisan memori. Yang lain menunggu di antrean, dan antreannya
   terlihat di layar.

SINKRONISASI WARNA DENGAN VERSINYA — INI YANG PALING MUDAH SALAH

v14 menaikkan hsv_h dari 0,0 ke 0,030 karena v13 melaporkan mAP50-95 0,9499
lalu gagal 0 dari 7 pada foto RVM sungguhan. Sebabnya model memutuskan lewat
WARNA, bukan bentuk: gelas plastik dijawab `kaleng` 0,97, tetapi gelas yang
sama dalam grayscale dijawab `plastic-cup` 0,93.

Docstring train-rvm-v14.py menyatakannya tegas:

    "aug-bal membuka warna di sisi dataset, script ini membukanya di sisi
     waktu-latih. Kalau salah satu dikembalikan ke setelan v13, perbaikannya
     batal."

Karena itu form training di sini TIDAK menawarkan setelan warna sebagai
pilihan bebas. Ia membaca resep versinya, menyimpulkan apakah warna dibuka di
sisi dataset, lalu menyarankan setelan waktu-latih yang sejalan — dan
memperingatkan kalau keduanya tidak cocok. Lihat periksa_warna().
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from ..log import catat
from ..env import env
from .. import i18n

log = catat("labelapp.latih")

FOLDER = ".latih"
MAKS_NAMA = 60
MAKS_CATATAN = 300

_kunci = threading.Lock()


# ============================================================
# PARAMETER v14
# ============================================================
#
# Disalin dari train-rvm-v14.py beserta alasannya. Yang berubah dari bawaan
# Ultralytics diberi tanda; yang sama dengan bawaan tetap ditulis supaya
# seluruh setelan yang berlaku bisa dibaca di satu tempat, bukan separuh di
# sini dan separuh di dalam pustaka.
PRESET_V14: dict = {
    # ---- dasar ----
    "imgsz": 640,
    "epochs": 250,
    "batch": 16,
    "workers": 8,

    # ---- optimizer & laju belajar ----
    # AdamW dengan lr0 kecil: v14 melatih dari bobot pra-latih pada dataset
    # yang sudah diaugmentasi berat, jadi langkah besar merusak lebih banyak
    # daripada menolong.
    "optimizer": "AdamW",
    "lr0": 0.0003,
    "lrf": 0.01,
    "cos_lr": True,
    "warmup_epochs": 3,
    "patience": 50,

    # ---- bobot loss ----
    # cls 2.0 dipertahankan dari v13, DENGAN catatan v14: bobot loss bukan
    # obat untuk pintasan warna. Yang menyembuhkan augmentasi warna dan data
    # latar RVM, bukan angka ini.
    "box": 7.5,
    "cls": 2.0,
    "dfl": 1.5,

    # ---- WARNA: inti perubahan v14 ----
    # v13 memakai hsv_h=0.0 dan hsv_s=0.20 dengan alasan "saturasi pembeda
    # utama antar-material, jangan dilonggarkan". Alasan itu terbalik:
    # augmentasi bekerja dengan membuat sebuah petunjuk TIDAK BISA
    # DIANDALKAN. Kunci warnanya, dan warna jadi petunjuk termurah yang
    # paling akurat di data latih — model memakainya lalu berhenti belajar
    # bentuk.
    #
    # hsv_h 0.030 itu dua kali bawaan Ultralytics (0.015), karena pergeseran
    # iluminan RVM ekstrem: puncak hue produksi 310 derajat (ungu) lawan 26
    # derajat di data latih.
    "hsv_h": 0.030,
    "hsv_s": 0.70,
    # hsv_v 0.40 = bawaan yang DIDOKUMENTASIKAN Ultralytics ("a solid starting
    # point"). Sebelumnya 0.50, melampaui bawaan itu 25% tanpa alasan yang
    # pernah dicatat -- dan terang sudah diacak sekali lagi saat versinya
    # dibangun (olah.terang_kontras), jadi dua tahap bertumpuk. Lihat
    # mode_warna.par_latih untuk angka produksi yang mengukurnya.
    "hsv_v": 0.40,
    # Tukar kanal R<->B pada 10% gambar. Cara termurah memaksa model tidak
    # menyandarkan keputusan pada satu kanal warna tertentu. Diverifikasi
    # berlaku untuk segmentasi (ultralytics/data/augment.py, kelas Format).
    "bgr": 0.10,

    # ---- skala & geometri ----
    # scale 0.3 dipertahankan dari v13 dan alasannya tetap benar: variasi
    # ukuran sudah ditangani fase crop/zoom di pembuatan versi secara
    # terarah, jadi tidak perlu diacak lebar lagi di sini.
    "scale": 0.3,
    "degrees": 25,
    "translate": 0.15,
    "shear": 0.0,
    "perspective": 0.0,
    "fliplr": 0.5,
    "flipud": 0.3,

    # ---- komposisi ----
    # mosaic 0.3, bukan 0.6. Diukur pada keluaran aug-bal v14:
    #     mosaic  median  <0,5% frame  seukuran produksi
    #     0.6      1,91%     19,1%          26,3%
    #     0.3      3,05%     12,8%          28,0%
    # Objek di RVM sungguhan sekitar 5-7% frame. Pada 0.6 hampir seperlima
    # contoh latih mengecil di bawah 0,5% frame — pada 640x640 itu cuma
    # ~2.000 piksel, terlalu sedikit untuk dipelajari.
    #
    # Catatan jujur yang ikut disalin dari v14: ini penyesuaian berdasarkan
    # sebaran ukuran, BUKAN perbaikan yang sudah terbukti menaikkan akurasi.
    "mosaic": 0.3,
    "close_mosaic": 30,
    # Menempel objek antar-gambar merusak konteks RVM yang justru sedang
    # diajarkan.
    "copy_paste": 0.0,
    "mixup": 0.0,
    "cutmix": 0.0,

    # ---- khusus segmentasi ----
    "overlap_mask": True,
    "mask_ratio": 2,

    # ---- keluaran ----
    "rect": False,
    "cache": False,
    "seed": 0,
    "plots": True,
}

# erasing SENGAJA TIDAK ADA di sini. Sempat disetel 0.20 di rancangan awal
# v14 lalu dibatalkan setelah diperiksa: parameter itu hanya dibaca
# classify_augmentations() (jalur ClassificationDataset), jadi untuk
# task=segment ia tidak berpengaruh sama sekali. Menuliskannya hanya menipu
# pembaca berikutnya seolah ada oklusi padahal tidak ada.

# Batas yang boleh diubah orang lewat form. Di luar ini permintaan ditolak —
# bukan untuk menggurui, tetapi karena angka di luar rentang ini hampir selalu
# salah ketik, dan salah ketik yang lolos baru ketahuan enam jam kemudian.
BATAS: dict[str, tuple] = {
    "epochs": (1, 1000),
    "batch": (1, 64),
    "imgsz": (320, 1280),
    "workers": (0, 16),
    "lr0": (1e-6, 0.1),
    "lrf": (1e-4, 1.0),
    "patience": (0, 500),
    "warmup_epochs": (0, 20),
    "box": (0.0, 20.0),
    "cls": (0.0, 20.0),
    "dfl": (0.0, 20.0),
    "hsv_h": (0.0, 0.5),
    "hsv_s": (0.0, 1.0),
    "hsv_v": (0.0, 1.0),
    "bgr": (0.0, 1.0),
    "scale": (0.0, 1.0),
    "degrees": (0.0, 180.0),
    "translate": (0.0, 1.0),
    "fliplr": (0.0, 1.0),
    "flipud": (0.0, 1.0),
    "mosaic": (0.0, 1.0),
    "close_mosaic": (0, 200),
    "copy_paste": (0.0, 1.0),
    "mask_ratio": (1, 8),
}

# ============================================================
# PRESET BASKET / OLAHRAGA
# ============================================================
#
# Preset KEDUA di sebelah PRESET_V14 (RVM) — TIDAK mengubahnya. Dipilih orang
# lewat selektor "Jenis preset" di form. Beda dari RVM, dan alasannya:
#   imgsz 1280  : frame broadcast lebar, bola cuma ~10-20 px — resolusi adalah
#                 tuas terbesar untuk objek kecil (RVM objeknya besar, 640 cukup)
#   batch 8     : 1280 makan VRAM, jadi diturunkan dari 16
#   degrees 5   : siaran olahraga ~datar (RVM 25 untuk konveyor yang objeknya
#                 boleh berputar bebas)
#   flipud 0    : adegan basket tak pernah terbalik (RVM top-down, 0.3 wajar)
#   scale 0.5   : variasi zoom pemain dekat-jauh (crop/zoom BOLEH)
# WARNA: hsv_h/s/v DIWARISI dari v14 (variasi rona/saturasi/terang KUAT) —
#   persis yang diminta: jersey beda tiap laga, jadi warna diacak supaya model
#   tahan antar-pertandingan. TAPI bgr (tukar kanal merah<->biru) DIMATIKAN
#   khusus basket. Alasannya: pergeseran hsv itu pemetaan SATU-KE-SATU seragam
#   se-frame — dua warna beda tetap jadi dua warna beda, putih tetap putih,
#   mustahil dua jersey menyatu jadi satu warna. Sedang bgr bisa membuat jersey
#   MERAH tampil BIRU (menukar IDENTITAS warna pembeda tim). Untuk basket warna
#   pembeda tiap tim WAJIB tetap beda dan tak tertukar, jadi bgr=0 di sini
#   (RVM tetap bgr=0.10 — tak tersentuh). Gambar TETAP berwarna (bukan
#   grayscale). mixup/cutmix/copy_paste tetap 0 -> TANPA occlusion/penghalang.
#   Tak ada augmentasi blur. Karena warna sudah diurus preset ini, toggle
#   Bentuk/Warna (mode_warna) TIDAK berlaku untuk preset basket.
PRESET_OLAHRAGA: dict = {
    **PRESET_V14,
    "imgsz": 1280,
    "batch": 8,
    "degrees": 5.0,
    "flipud": 0.0,
    "scale": 0.5,
    "translate": 0.10,
    "bgr": 0.0,          # jangan tukar merah<->biru: warna pembeda tim harus tetap
}

# Registry preset yang ditawarkan di form. `warna=True` -> preset memakai toggle
# Bentuk/Warna (hanya RVM). Nama & penjelasan ditulis untuk orang awam.
PRESET: dict = {
    "rvm": {
        "nama": "SmartBin — botol · kaleng · tetra",
        "jelas": "Objek sedang di konveyor. Warna diacak kuat supaya model "
                 "memutuskan lewat BENTUK, bukan warna.",
        "par": PRESET_V14,
        "warna": True,
    },
    "olahraga": {
        "nama": "Basket / Olahraga — pemain · bola · court",
        "jelas": "Frame siaran lebar dengan objek kecil (bola). Resolusi tinggi, "
                 "warna jersey divariasikan supaya tahan antar-laga, tak dibalik, "
                 "tanpa occlusion/blur.",
        "par": PRESET_OLAHRAGA,
        "warna": False,
    },
}
PRESET_BAWAAN = "rvm"


def preset_sah(nama: str | None) -> str:
    """Nama preset yang valid; jatuh ke bawaan (RVM) kalau asing/kosong."""
    return nama if nama in PRESET else PRESET_BAWAAN


def preset_par(nama: str | None) -> dict:
    """Salinan par dasar sebuah preset."""
    return dict(PRESET[preset_sah(nama)]["par"])


def preset_pakai_warna(nama: str | None) -> bool:
    """True kalau preset ini memakai toggle Bentuk/Warna (cuma RVM)."""
    return bool(PRESET[preset_sah(nama)].get("warna"))


# ============================================================
# ARSITEKTUR: YOLO (ultralytics) vs RF-DETR
# ============================================================
#
# Dimensi BARU, ortogonal terhadap preset/backend/tugas. "yolo" = jalur lama
# tak berubah; "rfdetr" = transformer DETR dari Roboflow (unggul objek kecil/
# okludsi — bola basket). Keduanya hidup di .venv-gpu; user memilih di form.
ARSITEKTUR = ("yolo", "rfdetr", "maskrcnn")

# Ukuran model RF-DETR yang ditawarkan (resolusi native naik seiring ukuran).
RFDETR_MODEL = ("nano", "small", "medium", "large")
RFDETR_MODEL_BAWAAN = "nano"

# Hyperparameter RF-DETR (beda total dari YOLO). Nilai & alasan dari docs/
# notebook Roboflow:
#   batch_size 4 x grad_accum 4 = effective 16  (resep T4 di notebook; rfdetr
#       juga punya auto_batch_target_effective=16 — ini menyetelnya eksplisit)
#   lr 1e-4, lr_encoder 1.5e-4   (encoder DINOv2 di-lr lebih kecil — default lib)
#   resolution 560 = kelipatan 56 (patch 14 x num_windows 4); makin tinggi makin
#       baik untuk bola kecil, tapi makan VRAM. Worker menjepit ke kelipatan 56.
#   early_stopping default mati (seperti lib), use_ema ditangani default lib.
PRESET_RFDETR: dict = {
    "epochs": 100,
    "batch_size": 4,
    "grad_accum_steps": 4,
    "resolution": 560,
    "lr": 0.0001,
    "lr_encoder": 0.00015,
    "warmup_epochs": 0.0,
    "early_stopping": False,
}
BATAS_RFDETR: dict[str, tuple] = {
    "epochs": (1, 1000),
    "batch_size": (1, 64),
    "grad_accum_steps": (1, 64),
    "resolution": (280, 1288),      # dijepit ke kelipatan 56 oleh worker
    "lr": (1e-6, 0.01),
    "lr_encoder": (1e-6, 0.01),
    "warmup_epochs": (0.0, 20.0),
}


def arsitektur_sah(nama: str | None) -> str:
    return nama if nama in ARSITEKTUR else "yolo"


def rfdetr_model_sah(nama: str | None) -> str:
    return nama if nama in RFDETR_MODEL else RFDETR_MODEL_BAWAAN


def siap_rfdetr() -> tuple[bool, str]:
    """Server ini bisa melatih RF-DETR lokal atau tidak. Butuh paket `rfdetr`
    (hanya terpasang di .venv-gpu). Di server CPU -> tidak bisa."""
    import importlib.util
    if importlib.util.find_spec("rfdetr") is None:
        return False, (i18n.T(
            "Server ini tanpa paket 'rfdetr' (hanya ada di .venv-gpu). Nyalakan dengan "
            "ANNOTATE_OLAH=gpu untuk melatih RF-DETR."))
    return True, ""


# ---- Mask R-CNN (arsitektur ketiga; satu model: mask produk + kotak logo) ----
# Lewat torchvision (maskrcnn_resnet50_fpn[_v2]) — Detectron2 tak mendukung torch
# modern (2.14/cu13/py3.13); torchvision ikut torch, jadi tanpa dependensi baru.
MASKRCNN_MODEL = ("r50v2", "r50")       # fpn_v2 (akurat) / fpn (lebih ringan)
MASKRCNN_MODEL_BAWAAN = "r50v2"
PRESET_MASKRCNN: dict = {
    "epochs": 50,
    "batch_size": 2,
    "lr": 0.005,            # SGD; dijepit warmup linear di worker
    "resolution": 800,      # min_size transform; max_size ~ 5/3 x di worker
    "warmup_epochs": 1.0,
}
BATAS_MASKRCNN: dict[str, tuple] = {
    "epochs": (1, 500),
    "batch_size": (1, 16),
    "lr": (1e-5, 0.05),
    "resolution": (320, 1333),
    "warmup_epochs": (0.0, 10.0),
}


def maskrcnn_model_sah(nama: str | None) -> str:
    return nama if nama in MASKRCNN_MODEL else MASKRCNN_MODEL_BAWAAN


def siap_maskrcnn() -> tuple[bool, str]:
    """Server ini bisa melatih Mask R-CNN lokal atau tidak. Butuh `torchvision`
    (ikut torch di .venv-gpu). Di server CPU tanpa torch -> tidak bisa."""
    import importlib.util
    if importlib.util.find_spec("torchvision") is None:
        return False, (i18n.T(
            "Server ini tanpa 'torchvision' (hanya ada di .venv-gpu). Nyalakan dengan "
            "ANNOTATE_OLAH=gpu untuk melatih Mask R-CNN."))
    return True, ""


TUGAS = ("segment", "detect", "pose")

# Bobot awal yang boleh dipakai. Dicari di beberapa tempat supaya tidak
# menuntut orang menyalin berkas dulu sebelum bisa melatih sekali pun.
# Nama yang diunduh sendiri oleh Ultralytics kalau tidak ada berkas lokal.
# Disediakan supaya orang bisa melatih sekali pun tanpa menyalin berkas dulu;
# yang lokal tetap didahulukan karena tidak menuntut jaringan.
BOBOT_UNDUH = (
    ("yolo26n-seg.pt", "segment", "YOLO26 nano — segmentasi (dipakai v14)"),
    ("yolo26s-seg.pt", "segment", "YOLO26 small — segmentasi, lebih besar"),
    ("yolo26n.pt", "detect", "YOLO26 nano — deteksi kotak"),
    ("yolo26s.pt", "detect", "YOLO26 small — deteksi kotak"),
    # Keypoint/pose. yolo26n-pose terbaru; yolov8*-pose sebagai cadangan yang
    # pasti ada di rilis Ultralytics kalau yolo26-pose belum terbit.
    ("yolo26n-pose.pt", "pose", "YOLO26 nano — keypoint/pose"),
    ("yolov8n-pose.pt", "pose", "YOLOv8 nano — keypoint/pose (cadangan)"),
    ("yolov8s-pose.pt", "pose", "YOLOv8 small — keypoint/pose"),
)


def tugas_bobot(stem: str) -> str:
    """Tugas yang disiratkan nama berkas bobot Ultralytics."""
    if "-pose" in stem:
        return "pose"
    return "segment" if "-seg" in stem else "detect"


def dir_bobot() -> list[Path]:
    """Tempat berkas .pt dicari, berurutan."""
    v = (env("BOBOT_DIR") or "").strip()
    urut = [Path(v).expanduser()] if v else []
    # app/services/latih.py -> app -> label-apps -> labeling-tools(-dev)
    akar = Path(__file__).resolve().parents[3]
    urut.append(akar / "models")
    # Folder pipeline v14, kalau kebetulan ada di sebelah. Bukan keharusan:
    # sistem ini tidak boleh menuntut projek lain hadir untuk bisa jalan.
    urut.append(akar.parent.parent / "sirsak" / "sirsak-v14")
    return [d for d in urut if d.is_dir()]


def bobot_tersedia() -> list[dict]:
    """Bobot awal yang bisa dipakai: berkas lokal dulu, baru yang diunduh."""
    keluar, terlihat = [], set()
    for d in dir_bobot():
        for p in sorted(d.glob("*.pt")):
            if p.name in terlihat:
                continue
            terlihat.add(p.name)
            keluar.append({
                "nama": p.name, "path": str(p), "lokal": True,
                "mb": round(p.stat().st_size / 1e6, 1),
                # "-seg"/"-pose" di nama berkas Ultralytics menandai tugasnya.
                "tugas": tugas_bobot(p.stem),
                "ket": f"berkas lokal di {d.name}/",
            })
    for nama, tugas, ket in BOBOT_UNDUH:
        if nama in terlihat:
            continue
        keluar.append({"nama": nama, "path": nama, "lokal": False,
                       "mb": 0, "tugas": tugas,
                       "ket": ket + " (diunduh saat pertama dipakai)"})
    return keluar


# ============================================================
# SINKRONISASI WARNA
# ============================================================
#
# Operasi augmentasi di pembuatan versi yang benar-benar MENGGESER WARNA.
# grayscale ikut: ia menghapus warna sepenuhnya, yang juga membuat warna tidak
# bisa diandalkan. terang_kontras dan gamma TIDAK ikut — keduanya mengubah
# kecerahan tanpa menyentuh rona, jadi model yang memakai rona sebagai pintasan
# tetap aman memakainya.
OP_WARNA = ("hue_sat", "blackbody", "iluminan", "color_jitter", "grayscale",
            "saturasi")


def _aug_aktif(resep: dict, oid: str, bawaan: bool = True) -> bool:
    par = ((resep or {}).get("aug") or {}).get(oid)
    if par is None:
        return bawaan
    return bool(par.get("aktif", True))


def periksa_warna(versi: dict, katalog_aug: dict | None = None) -> dict:
    """Lihat _periksa_warna_bentuk / _periksa_warna_warna."""
    from . import mode_warna as mw

    resep = (versi or {}).get("resep") or {}
    m = mw.dari_resep(resep)
    if m == mw.WARNA:
        return _periksa_warna_warna(resep, m)
    return _periksa_warna_bentuk(versi, katalog_aug, m)


def _periksa_warna_warna(resep: dict, m: str) -> dict:
    """Mode `warna`: yang diperiksa justru KEBALIKANNYA.

    Di sini rona adalah identitas kelasnya, jadi yang harus dipastikan bukan
    "apakah warna sudah dibuka" melainkan "apakah warna sudah benar-benar
    DIKUNCI". Operasi penggeser rona yang tertinggal menyala menghasilkan
    dataset yang labelnya diam-diam salah.
    """
    from . import mode_warna as mw

    aug = resep.get("aug") or {}
    bocor = [o for o in mw.OP_GESER_RONA
             if (aug.get(o) or {}).get("aktif") is not False]
    saran = mw.par_latih(m)
    if bocor:
        # bangun_pipeline memaksanya mati, jadi ini tidak pernah sampai ke
        # datasetnya — tetapi tetap dilaporkan supaya resepnya bisa dirapikan.
        return {"dibuka": False, "mode": m, "tingkat": "ok", "saran": saran,
                "op_nyala": bocor, "pelat": "",
                "pesan": i18n.T(
                    "Mode warna: rona dipertahankan, jadi setelan waktu-latih "
                    "mengunci hsv_h dan bgr. Operasi penggeser rona di resep "
                    "(%(a1)s) diabaikan saat augmentasi.",
                    a1=", ".join(bocor))}
    return {"dibuka": False, "mode": m, "tingkat": "ok", "saran": saran,
            "op_nyala": [], "pelat": "",
            "pesan": (i18n.T(
                "Mode warna: warna kemasan adalah bagian dari kelasnya, jadi rona "
                "tidak digeser di augmentasi dan dikunci di waktu-latih (hsv_h 0, bgr "
                "0). Yang tetap divariasikan hanya terang."))}


def _periksa_warna_bentuk(versi: dict, katalog_aug: dict | None, m: str) -> dict:
    """Apakah setelan warna waktu-latih akan sejalan dengan versinya.

    Mengembalikan keterangan siap-tampil, bukan sekadar bool: yang perlu
    diketahui orang bukan "cocok/tidak" melainkan APA yang tidak cocok dan apa
    akibatnya, karena akibatnya baru terlihat enam jam kemudian dalam bentuk
    mAP tinggi yang tidak berarti apa-apa.
    """
    resep = (versi or {}).get("resep") or {}
    kat = katalog_aug or {}
    nyala = [o for o in OP_WARNA
             if _aug_aktif(resep, o, bool(kat.get(o, {}).get("bawaan_aktif", True)))]

    # Mode pelat latar RVM: "netral" menetralkan rona pelatnya, "asli"
    # membiarkan warna ruangan apa adanya. Yang netral membuat latar berhenti
    # jadi petunjuk kelas; itu sejalan dengan membuka warna.
    pelat = ((resep or {}).get("latar") or {}).get("mode") or ""

    dibuka = len(nyala) >= 2
    from . import mode_warna as mw

    if dibuka:
        saran = mw.par_latih(m)
        pesan = ("Versi ini dibuat untuk MENGABAIKAN WARNA: ronanya sengaja "
                 "diacak lebar (%s) supaya model tidak bisa menebak dari warna "
                 "dan terpaksa belajar bentuk — cocok untuk botol/kaleng/tetra. "
                 "Setelan waktu-latih di bawah menyamainya (hsv_h dibuka)."
                 % ", ".join(nyala))
        tingkat = "ok"
    else:
        # Warna terkunci di sisi dataset. Membukanya di sini saja TIDAK
        # memperbaiki apa pun — v14 menyatakan keduanya harus sejalan — tetapi
        # menguncinya di kedua sisi persis keadaan v13 yang gagal 0 dari 7.
        saran = mw.par_latih(m)
        pesan = ("Versi ini dibuat dengan augmentasi warna nyaris mati (%s), "
                 "jadi warna asli masih utuh di datanya dan model bisa memakainya "
                 "sebagai pintasan. Itu keadaan v13, yang melaporkan mAP50-95 "
                 "0,9499 lalu gagal 0 dari 7 pada foto RVM sungguhan karena "
                 "model memutuskan lewat warna, bukan bentuk. Mengacak warna "
                 "hanya saat latih tidak menambalnya — buat ulang versinya "
                 "dengan augmentasi warna menyala."
                 % (", ".join(nyala) if nyala else "tidak ada satu pun"))
        tingkat = "awas"

    return {"dibuka": dibuka, "tingkat": tingkat, "pesan": pesan, "mode": m,
            "op_nyala": nyala, "pelat": pelat, "saran": saran}


# ============================================================
# BERKAS
# ============================================================

def _dir(ds) -> Path:
    return Path(ds) / FOLDER


def dir_latih(ds, nomor: int) -> Path:
    return _dir(ds) / f"L{int(nomor)}"


def berkas_latih(ds, nomor: int) -> Path:
    return _dir(ds) / f"L{int(nomor)}.json"


def bobot_training(ds, nomor: int, jenis: str = "best") -> Path | None:
    """Berkas bobot hasil sebuah training (best.pt / last.pt), untuk dipakai
    sebagai titik awal training lanjutan. None kalau belum ada."""
    j = "last" if str(jenis).lower() == "last" else "best"
    p = dir_latih(ds, nomor) / "weights" / f"{j}.pt"
    return p if p.exists() else None


def nomor_berikut(ds) -> int:
    d = _dir(ds)
    if not d.is_dir():
        return 1
    n = 0
    for p in d.glob("L*.json"):
        m = re.fullmatch(r"L(\d+)", p.stem)
        if m:
            n = max(n, int(m.group(1)))
    return n + 1


def baca(ds, nomor: int) -> dict | None:
    p = berkas_latih(ds, nomor)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ rekam
# Record training ditulis dari DUA proses: server web dan subprocess training
# yang terlepas (`python -m app.services.latih_*`). threading.Lock hanya menjaga
# antar-thread di satu proses, jadi tulisannya harus diamankan di tingkat BERKAS.
# Helper di bawah ini generik (berbasis path) supaya latih.py dan latih_aksi.py
# memakai implementasi yang SAMA -- dulu keduanya punya salinan sendiri dan
# bug yang sama harus diperbaiki dua kali.

def simpan_atomik(simpan, obj, tujuan: Path) -> None:
    """Simpan bobot/checkpoint sedemikian rupa sehingga server yang mati
    mendadak tak bisa menghapus yang sudah tersimpan.

    torch.save menulis LANGSUNG ke berkas tujuannya. Checkpoint itu besar
    (last.ckpt Mask R-CNN 366 MB), jadi jendela penulisannya bukan sekejap.
    Kalau mesin mati di tengah jendela itu (listrik padam, OOM killer,
    reboot), yang tersisa adalah berkas terpotong DAN checkpoint epoch
    sebelumnya sudah terlanjur tertimpa. Yang hilang bukan satu epoch,
    melainkan seluruh training yang sudah berjam-jam berjalan, sebab
    "Lanjutkan" tak bisa memuat berkas terpotong.

    Maka: tulis ke berkas sementara, paksa isinya turun ke disk, baru ganti
    namanya. os.replace() atomik dalam satu sistem berkas, jadi pembaca
    melihat checkpoint LAMA secara utuh atau yang BARU secara utuh, tak
    pernah yang separuh.

    fsync-nya perlu dan bukan berlebihan: tanpa itu penggantian nama bisa
    mendarat di disk lebih dulu daripada isinya, dan sesudah listrik padam
    namanya benar tetapi isinya kosong.

    Nama tmp dibuat unik per proses dengan alasan yang sama seperti
    tulis_rekam: dua training yang menulis nama tmp yang sama lalu
    os.replace akan menerbitkan isi campur-aduk.

    `simpan` dioper (bukan torch.save langsung) supaya logikanya bisa diuji
    di venv CPU tanpa torch, termasuk kasus mati-di-tengah-penulisan.
    """
    tujuan = Path(tujuan)
    tujuan.parent.mkdir(parents=True, exist_ok=True)
    tmp = tujuan.with_name(f"{tujuan.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "wb") as fh:
            simpan(obj, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, tujuan)
    except BaseException:
        # Yang lama HARUS tetap utuh; .tmp yang tertinggal cuma jadi sampah
        # yang nanti membingungkan.
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def tulis_rekam(p: Path, isi: dict) -> None:
    """Tulis record secara atomik. Nama sementara UNIK PER PROSES: dengan nama
    tmp yang sama, dua proses menulis ke berkas yang sama lalu os.replace
    menerbitkan isi campur-aduk -> record rusak (pernah terjadi: satu record
    tinggal 60 byte)."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + f".{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(isi, indent=1))
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def kunci_rekam(p: Path):
    """Kunci ANTAR-PROSES untuk baca-ubah-tulis satu record."""
    lp = p.with_suffix(".lock")
    try:
        lp.parent.mkdir(parents=True, exist_ok=True)
        f = open(lp, "a+")
    except OSError:                      # tak bisa mengunci -> jalan apa adanya
        yield
        return
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        finally:
            f.close()


def _potret_mati(ds, nomor: int, d: Path) -> None:
    """Potret keadaan mesin untuk run yang mati mendadak.

    Dipanggil dari status() saat sebuah run berpindah ke "hilang". Berlaku
    untuk SEMUA backend: yang mati bisa training lokal itu sendiri, bisa pula
    penarik backend Server/Kaggle -- dan pada ketiganya pertanyaannya sama.

    `sehat` diimpor di dalam fungsi, bukan di kepala modul: sehat mengimpor
    latih untuk menulis record, jadi impor di tingkat modul akan saling
    mengunci.
    """
    try:
        from . import sehat
        sehat.rekam(sehat.sh, d, ds, nomor, "mati mendadak (keadaan hilang)",
                    (baca(ds, nomor) or {}).get("sehat_ekstrem"),
                    akar=str(d), kernel=True, mesin="lokal")
    except Exception:                                   # noqa: BLE001
        pass                                            # catatan tak boleh menggagalkan status()


def perbarui_rekam(p: Path, nilai: dict, label: str = "") -> dict:
    """Perbarui record yang SUDAH ADA. TIDAK PERNAH membuat record baru.

    Dulu `baca() or {}` membuat record muncul kembali dari ketiadaan: training
    yang sudah DIHAPUS pengguna hidup lagi sebagai "hantu" begitu subprocess
    yatimnya menulis status terakhir -- tampil di halaman sebagai "gagal" tanpa
    direktori, tanpa backend, tanpa apa pun. Record yang berkasnya tak ada
    berarti sengaja dihapus: pembaruannya dibuang."""
    with kunci_rekam(p):
        if not p.exists():
            log.info("rekam %s sudah dihapus, pembaruan diabaikan (%s)",
                     label or p.name, ", ".join(sorted(nilai)))
            return {}
        try:
            isi = json.loads(p.read_text())
        except (OSError, ValueError):     # ADA tapi rusak -> selamatkan, jangan diam
            rusak = p.with_suffix(".json.rusak")
            with contextlib.suppress(OSError):
                shutil.copy2(p, rusak)
            log.error("rekam %s rusak, salinan disimpan di %s",
                      label or p.name, rusak.name)
            isi = {}
        isi.update(nilai)
        tulis_rekam(p, isi)
        return isi


def _tulis(ds, nomor: int, isi: dict) -> None:
    tulis_rekam(berkas_latih(ds, nomor), isi)


def perbarui(ds, nomor: int, **nilai) -> dict:
    with _kunci:
        return perbarui_rekam(berkas_latih(ds, nomor), nilai, f"L{nomor}")


# ============================================================
# NOTIFIKASI EMAIL HASIL TRAINING
# ============================================================
#
# Saat training mencapai keadaan akhir, pemiliknya sering tidak sedang menonton
# -- apalagi kalau GPU kehabisan memori dan ia baru tahu berjam-jam kemudian saat
# membuka ANNOTATE lagi. Fungsi ini mengirim SATU email ringkas ke email akun
# pemiliknya. Idempoten lewat flag `surel_terkirim` di record, jadi boleh
# dipanggil dari subprocess training MAUPUN dari status() ketika ia menemukan
# proses yang mati mendadak -- email tetap cuma sekali. SMTP mati (smtp_host
# kosong) = diam saja, tak ada yang rusak.

_AKHIR = ("selesai", "gagal", "batal", "hilang")
_kunci_surel = threading.Lock()
_surel_proses: set = set()


def _rincian_hasil(ds, nomor: int, keadaan: str, isi: dict) -> str:
    """Satu baris untuk badan email: metrik terbaik kalau berhasil, pesan galat
    kalau gagal/hilang. Kosong kalau tak ada yang berguna."""
    if keadaan == "selesai":
        h = baca_hasil_csv(dir_latih(ds, nomor))
        ep = h.get("epoch") or 0
        tb = h.get("terbaik") or {}
        bagian = [f"{ep} epoch"] if ep else []
        bagian += [f"{lbl} {v:.3f}" for lbl, v in list(tb.items())[:3]]
        return ", ".join(bagian)
    if keadaan in ("gagal", "hilang"):
        g = (isi.get("galat") or "").strip()
        if not g and keadaan == "hilang":
            g = "proses berhenti mendadak (kemungkinan kehabisan memori)"
        return g
    return ""


def beritahu_hasil(ds, nomor: int) -> bool:
    """Kirim email hasil training ke pemiliknya, SEKALI saja. True kalau terkirim.

    Aman dipanggil berulang & dari proses mana pun: flag `surel_terkirim` di
    record mencegah kirim ganda, dan kegagalan apa pun ditelan (training/status
    tak boleh rusak gara-gara email)."""
    try:
        isi = baca(ds, nomor)
        if not isi or isi.get("surel_terkirim"):
            return False
        keadaan = isi.get("keadaan")
        if keadaan not in _AKHIR:
            return False

        from ..config import get_settings
        from . import surel
        settings = get_settings()
        if not surel.aktif(settings):
            return False

        # Tujuan = email akun yang menjalankan training (pemilik projek pribadi).
        ke = ""
        try:
            from .. import security
            users = json.loads(Path(settings.users_file).read_text())
            ke = security.email_akun(users, isi.get("oleh") or "")
        except (OSError, ValueError, TypeError):
            ke = ""
        if not ke:
            return False

        # Kunci dalam-proses: cegah beberapa polling status() mengirim bersamaan.
        # Antar-PROSES dijaga flag persisten di record.
        kunci = (str(ds), int(nomor))
        with _kunci_surel:
            isi = baca(ds, nomor) or {}
            if isi.get("surel_terkirim") or kunci in _surel_proses:
                return False
            _surel_proses.add(kunci)
        try:
            base = (settings.basis_publik or "").rstrip("/")
            terkirim = surel.kirim_hasil_latih(
                settings, ke, Path(ds).name,
                isi.get("nama") or f"Training L{nomor}", keadaan,
                (isi.get("catatan") or "").strip(),
                _rincian_hasil(ds, nomor, keadaan, isi),
                (base + "/") if base else "")
            if terkirim:
                perbarui(ds, nomor, surel_terkirim=True)
            return terkirim
        finally:
            with _kunci_surel:
                _surel_proses.discard(kunci)
    except Exception as e:                            # noqa: BLE001
        log.warning("gagal memberi tahu hasil training %s L%s: %s", ds, nomor, e)
        return False


# ============================================================
# MEMBACA KEMAJUAN DARI DISK
# ============================================================
#
# Ultralytics menulis results.csv setiap epoch selesai. Itu yang dipakai di
# sini, bukan callback ke dalam memori: proses servernya boleh mati dan
# menyala lagi di tengah training tanpa kehilangan satu angka pun.

# Kolom metrik yang ditampilkan, diurutkan sesuai kepentingannya. Nama
# kolomnya berbeda antara detect dan segment — (B) untuk kotak, (M) untuk
# mask — jadi keduanya dicari dan yang ada dipakai.
METRIK = (
    ("mAP50-95(M)", "mAP50-95 mask"),
    ("mAP50-95(B)", "mAP50-95 kotak"),
    ("mAP50(M)", "mAP50 mask"),
    ("mAP50(B)", "mAP50 kotak"),
    ("precision(B)", "presisi"),
    ("recall(B)", "recall"),
)


def _angka(s: str):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def baca_hasil_csv(d: Path) -> dict:
    """Ringkas results.csv: berapa epoch selesai dan metrik terbaiknya."""
    p = Path(d) / "results.csv"
    if not p.exists():
        return {"epoch": 0, "baris": [], "metrik": {}, "terbaik": {}}
    try:
        teks = p.read_text().strip().splitlines()
    except OSError:
        return {"epoch": 0, "baris": [], "metrik": {}, "terbaik": {}}
    if len(teks) < 2:
        return {"epoch": 0, "baris": [], "metrik": {}, "terbaik": {}}

    kepala = [k.strip() for k in teks[0].split(",")]
    baris = []
    for ln in teks[1:]:
        sel = [s.strip() for s in ln.split(",")]
        if len(sel) != len(kepala):
            continue                      # baris yang sedang separuh ditulis
        baris.append(dict(zip(kepala, sel)))
    if not baris:
        return {"epoch": 0, "baris": [], "metrik": {}, "terbaik": {}}

    akhir = baris[-1]

    def cari(nama_akhir: str):
        for k, v in akhir.items():
            if k.endswith(nama_akhir):
                return _angka(v)
        return None

    metrik, terbaik = {}, {}
    for kunci, label in METRIK:
        v = cari(kunci)
        if v is None:
            continue
        metrik[label] = v
        kolom = next((k for k in kepala if k.endswith(kunci)), None)
        nilai = [_angka(b.get(kolom)) for b in baris] if kolom else []
        nilai = [x for x in nilai if x is not None]
        if nilai:
            terbaik[label] = max(nilai)

    # Kurva untuk grafik: epoch + metrik utama + loss, dijarangkan supaya
    # jawaban rutenya tidak membengkak pada training 250 epoch.
    utama = next((l for _, l in METRIK if l in metrik), None)
    kolom_utama = next((k for k in kepala
                        if utama and k.endswith(
                            next(kk for kk, ll in METRIK if ll == utama))), None)
    kurva = []
    langkah = max(1, len(baris) // 120)
    for b in baris[::langkah]:
        kurva.append({
            "epoch": _angka(b.get("epoch")) or 0,
            "nilai": _angka(b.get(kolom_utama)) if kolom_utama else None,
            "box": next((_angka(v) for k, v in b.items()
                         if k.endswith("train/box_loss")), None),
        })
    return {"epoch": int(_angka(akhir.get("epoch")) or len(baris)),
            "metrik": metrik, "terbaik": terbaik, "kurva": kurva,
            "utama": utama,
            "detik": _angka(akhir.get("time")) or 0.0}


def hidup(pid) -> bool:
    """Proses training itu masih berjalan atau tidak."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # PID bisa dipakai ulang sistem. Diperiksa bahwa yang memakainya memang
    # proses training kita, bukan proses lain yang kebetulan mendapat nomor
    # yang sama — tanpa ini, training yang sudah mati bisa terlihat "berjalan"
    # selamanya.
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf8", "replace")
        # Worker sah: latih_jalan (YOLO lokal), latih_kaggle (offload Kaggle),
        # latih_server (offload SSH ke GPU mesin lain), latih_rfdetr, latih_maskrcnn.
        # Dicocokkan ke JALUR MODUL bertitik ("app.services.latih_jalan"), bukan
        # sekadar "latih_jalan", karena itulah yang benar-benar ada di cmdline
        # (dijalankan `-m app.services.<modul>`). Cocok longgar "latih_jalan"
        # ikut terpicu oleh proses lain yang kebetulan memuat substring itu —
        # mis. pytest yang menyebut tests/test_latih_rfdetr.py di argv-nya —
        # sehingga proses mati bisa salah terlihat "hidup" saat PID dipakai ulang.
        # latih_server WAJIB di sini: tanpa itu training clvision yang HIDUP
        # terbaca mati -> status() salah menandainya "hilang" -> UI "Terputus".
        return any(f"app.services.{w}" in cmd for w in
                   ("latih_jalan", "latih_kaggle", "latih_server",
                    "latih_rfdetr", "latih_maskrcnn"))
    except OSError:
        return True


def statistik() -> dict:
    """GPU dan RAM sekarang. Kosong kalau pustakanya tidak ada."""
    out: dict = {}
    try:
        import psutil

        v = psutil.virtual_memory()
        out["ram"] = {"pakai_gb": round(v.used / 2 ** 30, 1),
                      "total_gb": round(v.total / 2 ** 30, 1),
                      "persen": v.percent}
        out["cpu"] = psutil.cpu_percent(interval=None)
    except Exception:                            # noqa: BLE001
        pass
    try:
        import pynvml

        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        m = pynvml.nvmlDeviceGetMemoryInfo(h)
        u = pynvml.nvmlDeviceGetUtilizationRates(h)
        nama = pynvml.nvmlDeviceGetName(h)
        out["gpu"] = {
            "nama": nama.decode() if isinstance(nama, bytes) else nama,
            "vram_pakai_mb": m.used // 2 ** 20,
            "vram_total_mb": m.total // 2 ** 20,
            "util": u.gpu,
            "suhu": pynvml.nvmlDeviceGetTemperature(h, 0),
        }
    except Exception:                            # noqa: BLE001
        pass
    return out


# ============================================================
# STATUS SATU TRAINING
# ============================================================

# Status yang mungkin, dan artinya:
#   antre    -> subprosesnya hidup tetapi sedang menunggu kunci GPU
#   jalan    -> sedang melatih
#   selesai  -> berhenti wajar, bobotnya ada
#   gagal    -> berhenti dengan galat
#   batal    -> dihentikan orang
#   hilang   -> prosesnya tidak ada lagi padahal statusnya masih jalan.
#               Ini yang terjadi kalau mesin mati di tengah training, dan
#               menamainya sendiri lebih jujur daripada membiarkannya
#               tampak berjalan selamanya.
BERJALAN = ("antre", "jalan")


def _mulai_run(isi: dict) -> float | None:
    """Kapan run ini MULAI, sebagai waktu unix, atau None kalau tak tercatat.

    Backend server memakai angka REMOTE lebih dulu: di sana trainingnya sudah
    mulai sebelum penariknya dijalankan, dan sesudah disambung ulang
    `mulai_pada` sengaja tidak ditulis lagi."""
    for t in ((isi.get("remote_run") or {}).get("mulai"), isi.get("mulai_pada")):
        try:
            return datetime.strptime(str(t), "%Y-%m-%d %H:%M").timestamp()
        except (TypeError, ValueError):
            continue
    return None


def _mulai_epoch_pertama(d: Path, ds, isi: dict) -> float:
    """Perkiraan kapan epoch PERTAMA mulai mengiterasi — bukan kapan prosesnya
    dinyalakan. mtime cache label versi paling tepat: ia ditulis persis setelah
    pemindaian dataset selesai dan iterasi dimulai."""
    try:
        c = (Path(ds) / ".versi" / f"v{int(isi.get('versi'))}"
             / "train" / "labels.cache")
        if c.exists():
            return c.stat().st_mtime
    except (OSError, TypeError, ValueError):
        pass
    lg = d.parent / f"{d.name}.log"
    try:
        if lg.exists():
            return lg.stat().st_mtime
    except OSError:
        pass
    return time.time()


def _log_bilang_selesai(d: Path) -> bool:
    """Orkestrator mencetak baris SELESAI hanya sesudah training kembali
    dengan selamat, jadi baris itu pernyataannya sendiri, bukan tebakan dari
    berkas sampingan. Dibaca dari ekor log saja supaya log 25 MB tidak ikut
    masuk memori."""
    lg = Path(d).parent / f"{Path(d).name}.log"
    try:
        with lg.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 4096))
            ekor = f.read().decode("utf-8", errors="replace")
    except OSError:
        return False
    return any(b.strip().startswith("SELESAI") for b in ekor.splitlines())


def status(ds, nomor: int) -> dict:
    """Keadaan satu training SEKARANG, disusun dari disk."""
    isi = baca(ds, nomor)
    if isi is None:
        return {}
    d = dir_latih(ds, nomor)
    keadaan = isi.get("keadaan") or "antre"
    if keadaan in BERJALAN and not hidup(isi.get("pid")):
        # "SELESAI" YANG SAH CUMA YANG DINYATAKAN ORKESTRATORNYA SENDIRI
        # --------------------------------------------------------------
        # Dulu di sini adanya best.pt dipakai sebagai bukti run LOKAL tuntas,
        # dengan alasan "di sana best.pt baru muncul saat training tuntas".
        # Alasan itu KELIRU: ultralytics menulis best.pt sejak epoch-epoch
        # awal dan memperbaruinya tiap kali mAP naik.
        #
        # Terukur pada coca-cola L5 "coca-cola-v2-paul". Mesin reboot di
        # tengah training, run itu baru 36 dari 350 epoch, dan ia ditandai
        # "selesai" karena best.pt-nya ada -- padahal best.pt itu bertanggal
        # 33 menit sesudah run dimulai. Dengan patience 70, berhenti wajar di
        # epoch 36 juga mustahil. Jadi model 36 epoch tersaji sebagai hasil
        # akhir, dan tidak ada apa pun di layar yang menandakan sebaliknya.
        #
        # Yang dipakai sekarang pernyataan orkestratornya sendiri, dan itu
        # berlaku untuk SEMUA backend: `detik_total` ditulis dalam panggilan
        # `perbarui` yang SAMA dengan keadaan="selesai" (latih_jalan.py dan
        # latih_server.py), jadi tidak ada celah antara keduanya. Cacah epoch
        # TIDAK bisa jadi ukuran: frisian-flag L1 berhenti di 194 dari 300
        # epoch karena patience dan itu selesai yang sah.
        #
        # Baris "SELESAI" di log dipakai sebagai cadangan, sebab ia juga
        # pernyataan orkestrator: ia dicetak hanya sesudah training kembali
        # dengan selamat. Gunanya untuk run yang tuntas tapi tulisan
        # recordnya yang terakhir tidak sempat mendarat.
        selesai_wajar = bool(isi.get("detik_total")) or _log_bilang_selesai(d)
        keadaan = "selesai" if selesai_wajar else "hilang"
        isi = perbarui(ds, nomor, keadaan=keadaan,
                       selesai_pada=isi.get("selesai_pada")
                       or datetime.now().strftime("%Y-%m-%d %H:%M"))
        if keadaan == "hilang":
            # MATI MENDADAK: prosesnya tak sempat mengabari apa pun, jadi
            # inilah satu-satunya potret keadaan mesin yang masih bisa diambil
            # -- dan OOM-killer adalah tertuduh utamanya. Di thread latar
            # karena dmesg/journalctl bisa makan waktu dan ini dipanggil dari
            # permintaan web. Cabang ini hanya terlewati SEKALI: sesudahnya
            # keadaannya "hilang" dan tak lagi masuk ke sini.
            threading.Thread(target=_potret_mati, args=(ds, nomor, d),
                             daemon=True).start()
        # Prosesnya mati mendadak tanpa sempat mengabari sendiri (mis. dibunuh
        # OOM-killer), jadi subprocess tak mengirim email. Kirim di sini, tapi di
        # thread latar supaya SMTP (sampai 20 dtk) tak memblok permintaan web.
        if not isi.get("surel_terkirim"):
            threading.Thread(target=beritahu_hasil, args=(ds, nomor),
                             daemon=True).start()

    csv = baca_hasil_csv(d)
    epochs = int((isi.get("par") or {}).get("epochs") or 0)
    ep = csv.get("epoch") or 0
    persen = min(100.0, round(ep / epochs * 100, 1)) if epochs else 0.0

    # Estimasi sisa dari rata-rata waktu per epoch yang SUDAH terjadi, bukan
    # dari taksiran awal: epoch pertama selalu lebih lama (kompilasi kernel,
    # cache dataset), jadi menaksir dari situ saja membuat angkanya meleset
    # jauh justru di menit-menit pertama ketika orang paling sering melihat.
    detik = csv.get("detik") or 0.0
    sisa = (detik / ep * (epochs - ep)) if (ep and epochs > ep) else 0.0

    # Kemajuan DI DALAM epoch yang sedang berjalan. results.csv hanya bertambah
    # saat sebuah epoch SELESAI, jadi tanpa ini bilahnya diam di 0/400 selama
    # epoch pertama (bisa 20+ menit di dataset besar) dan orang tidak tahu
    # apakah ia jalan atau menggantung.
    #
    # `persen_epoch` HANYA dihitung sejak epoch kedua, dari rata-rata durasi
    # epoch yang BENAR-BENAR terjadi — itu akurat. Untuk epoch PERTAMA sengaja
    # TIDAK menebak persen: laju latih bergantung disk/dataset (di sini terukur
    # ~2x lebih lambat dari tolok ukur RAM), jadi taksiran a-priori pasti
    # meleset dan "99%" di paruh jalan lebih menyesatkan daripada menolong.
    # Sebagai gantinya UI menampilkan waktu berlalu + bilah "sedang bekerja".
    epoch_berjalan = ep
    persen_epoch = None
    berlalu_epoch = None
    if keadaan in BERJALAN and epochs and ep < epochs:
        epoch_berjalan = ep + 1
        rp = d / "results.csv"
        mulai_epoch = (rp.stat().st_mtime if rp.exists()
                       else _mulai_epoch_pertama(d, ds, isi))
        berlalu_epoch = round(max(0.0, time.time() - mulai_epoch))
        if ep >= 1 and detik > 0:
            durasi = detik / ep
            if durasi > 0:
                persen_epoch = min(99.0, round(berlalu_epoch / durasi * 100, 1))
        # Backend "server" punya sumber yang jauh lebih baik daripada taksiran
        # di atas: log training di remote menyebut batch keberapa dari berapa
        # dan lajunya, dan penariknya menyalin log itu tiap poll. Angka
        # TERUKUR ini menggantikan taksiran, dan -- yang terpenting -- ia ada
        # SEJAK EPOCH PERTAMA. Tanpa ini kartu diam di "epoch 0" selama satu
        # epoch penuh; pada coca-cola v2 itu 2,3 jam tanpa satu pun angka
        # bergerak, yang dari layar tak bisa dibedakan dari training macet.
        mr = isi.get("maju_remote") or {}
        if mr.get("batch_total") and int(mr.get("epoch") or 0) >= ep + 1:
            epoch_berjalan = int(mr["epoch"])
            persen_epoch = min(99.9, float(mr.get("persen") or 0.0))
            laju = float(mr.get("laju") or 0.0)
            if laju > 0:
                # Sisa = batch yang belum dikerjakan di epoch ini, ditambah
                # epoch penuh sesudahnya. Jauh lebih jujur daripada rata-rata
                # dari epoch yang sudah selesai, yang pada epoch pertama belum
                # ada sama sekali.
                sisa_batch = ((mr["batch_total"] - mr["batch"])
                              + max(0, epochs - epoch_berjalan) * mr["batch_total"])
                sisa = sisa_batch / laju
    # "Terpakai" di kartu dibaca dari results.csv, yang baru bertambah saat
    # sebuah epoch SELESAI. Selama epoch pertama ia nol -- di coca-cola v2 itu
    # berarti kartu menulis "Terpakai 0m" bersebelahan dengan "sisa 918 jam",
    # padahal trainingnya sudah berjalan setengah hari. Untuk run yang SEDANG
    # berjalan, waktu dinding sejak mulai adalah angka yang benar di situ, dan
    # satu-satunya yang ada. Diletakkan SESUDAH `sisa` dihitung supaya tidak
    # pernah dipakai menaksir: taksiran tetap hanya dari epoch yang nyata.
    if not detik and keadaan in BERJALAN:
        _m = _mulai_run(isi)
        if _m:
            detik = round(max(0.0, time.time() - _m))

    # Bilah keseluruhan yang halus: epoch yang selesai + pecahan epoch berjalan.
    frac = (persen_epoch or 0.0) / 100.0
    persen_halus = (min(100.0, round((ep + frac) / epochs * 100, 1))
                    if epochs else persen)

    # Kelas dibekukan sejak siapkan(). Training LAMA tak punya field ini; selama
    # versinya belum dihapus, dibaca ulang dari data.yaml agar rincian tetap
    # menampilkannya tanpa harus melatih ulang.
    kelas = isi.get("kelas")
    if not kelas and isi.get("versi"):
        from . import buatversi
        kelas = buatversi.kelas_versi(ds, int(isi["versi"]))
    out = {
        **{k: isi.get(k) for k in
           ("nomor", "nama", "catatan", "versi", "tugas", "bobot", "oleh",
            "dibuat", "selesai_pada", "galat", "par", "warna", "lanjut_dari")},
        "kelas": kelas or [],
        # Di mana training ini berjalan + kemajuan khusus Kaggle (akun, leg,
        # tautan kernel, status remote). backend bawaan "lokal" untuk entri lama.
        "backend": isi.get("backend") or "lokal",
        "preset": isi.get("preset") or "rvm",
        "arsitektur": isi.get("arsitektur") or "yolo",
        "rfdetr_model": isi.get("rfdetr_model") or "",
        "rfdetr_multigpu": bool(isi.get("rfdetr_multigpu")),
        "rfdetr": isi.get("rfdetr") or {},
        # Identitas run di mesin remote (backend "server"). Diisi selama
        # training dan dikosongkan saat selesai bersih; kalau MASIH terisi pada
        # training yang gagal/terputus, artinya folder di remote sengaja
        # dibiarkan utuh -- hasilnya masih bisa diambil dari sana.
        "remote_run": isi.get("remote_run") or {},
        # Kemajuan terukur di dalam epoch yang sedang berjalan (backend
        # "server"), dibaca dari log training remote. Dikirim apa adanya supaya
        # panel rincian bisa menyebut batch keberapa dari berapa.
        "maju_remote": isi.get("maju_remote") or {},
        # Tahap yang sedang dikerjakan, dan kapan terakhir backend bersuara.
        # Keduanya untuk babak SEBELUM epoch pertama: mengirim dataset dan
        # menunggu giliran GPU remote bisa makan puluhan menit, dan selama itu
        # bilah kemajuan diam di 0%. Dari layar, diam karena bekerja dan diam
        # karena putus tampak sama persis; denyut inilah yang memisahkannya.
        "tahap": str(isi.get("tahap") or ""),
        "terdengar": str(isi.get("terdengar") or ""),
        "maskrcnn_model": isi.get("maskrcnn_model") or "",
        "maskrcnn": isi.get("maskrcnn") or {},
        "kaggle": isi.get("kaggle") or {},
        "keadaan": keadaan,
        "epoch": ep, "epochs": epochs, "persen": persen,
        "epoch_berjalan": epoch_berjalan, "persen_epoch": persen_epoch,
        "persen_halus": persen_halus, "berlalu_epoch": berlalu_epoch,
        "detik": detik, "sisa": sisa,
        "metrik": csv.get("metrik") or {},
        "terbaik": csv.get("terbaik") or {},
        "utama": csv.get("utama"),
        "punya_bobot": (d / "weights" / "best.pt").exists(),
        # Checkpoint RF-DETR state-penuh (last.ckpt) ada -> training ini bisa
        # DILANJUTKAN (resume sejati). Dipakai kartu untuk menampilkan tombol
        # "Lanjutkan" pada RF-DETR, setara YOLO yang memakai best.pt.
        "rfdetr_ckpt": (d / "rfdetr" / "last.ckpt").exists(),
        # Checkpoint Mask R-CNN state-penuh -> bisa "Lanjutkan" (resume sejati).
        "maskrcnn_ckpt": (d / "maskrcnn" / "last.ckpt").exists(),
    }
    return out


def daftar(ds) -> list[dict]:
    """Semua training di projek ini, terbaru dulu."""
    d = _dir(ds)
    if not d.is_dir():
        return []
    nomor = []
    for p in d.glob("L*.json"):
        m = re.fullmatch(r"L(\d+)", p.stem)
        if m:
            nomor.append(int(m.group(1)))
    return [s for s in (status(ds, n) for n in sorted(nomor, reverse=True)) if s]


def ada_yang_jalan(ds) -> dict | None:
    for s in daftar(ds):
        if s.get("keadaan") in BERJALAN:
            return s
    return None


# ============================================================
# MENJALANKAN
# ============================================================

def _saring_par(minta: dict, dasar: dict | None = None,
                batas: dict | None = None) -> tuple[dict, list[str]]:
    """Ambil preset DASAR lalu timpa yang diminta, dijepit ke BATAS. dasar/batas
    =None -> PRESET_V14/BATAS (RVM-YOLO), supaya pemanggil lama sama persis.
    RF-DETR memakai dasar=PRESET_RFDETR, batas=BATAS_RFDETR."""
    dasar = dasar if dasar is not None else PRESET_V14
    batas = batas if batas is not None else BATAS
    par = dict(dasar)
    galat: list[str] = []
    for k, v in (minta or {}).items():
        if k not in dasar:
            continue                       # kunci asing diabaikan, bukan ditolak
        if k in batas:
            lo, hi = batas[k]
            try:
                v = type(dasar[k])(v) if not isinstance(
                    dasar[k], bool) else bool(v)
            except (TypeError, ValueError):
                galat.append(f"{k} bukan angka")
                continue
            if not (lo <= v <= hi):
                galat.append(f"{k} harus antara {lo} dan {hi}")
                continue
        par[k] = v
    return par, galat


def siapkan(ds, *, nama: str, versi_nomor: int, tugas: str, bobot: str,
            par: dict, oleh: str, catatan: str = "",
            warna: dict | None = None, lanjut_dari: int | None = None,
            backend: str = "lokal", preset: str = "rvm",
            arsitektur: str = "yolo", rfdetr_model: str = "",
            rfdetr_multigpu: bool = False, maskrcnn_model: str = "") -> dict:
    """Catat satu training baru. Belum dijalankan."""
    n = nomor_berikut(ds)
    preset = preset_sah(preset)
    arsitektur = arsitektur_sah(arsitektur)
    rfdetr_model = rfdetr_model_sah(rfdetr_model) if arsitektur == "rfdetr" else ""
    maskrcnn_model = maskrcnn_model_sah(maskrcnn_model) if arsitektur == "maskrcnn" else ""
    # RF-DETR hanya deteksi kotak — tak punya keypoint/mask. Pose & segment HANYA
    # YOLO. Dipaksa di server supaya UI (yang sudah menyaring) tak bisa dilewati.
    if arsitektur == "rfdetr":
        tugas = "detect"
    # Mask R-CNN = deteksi+segmentasi instance (kotak + mask), bukan pose.
    elif arsitektur == "maskrcnn" and tugas == "pose":
        tugas = "segment"
    # Saklar 2-GPU (Kaggle T4x2) — hanya bermakna untuk RF-DETR; default mati.
    rfdetr_multigpu = bool(rfdetr_multigpu) and arsitektur == "rfdetr"
    # Tiap arsitektur punya hyperparameter & batas sendiri, dan TIDAK memakai
    # preset augmentasi/mode_warna YOLO (augmentasinya internal / torchvision).
    if arsitektur == "rfdetr":
        par_bersih, galat = _saring_par(par, dasar=PRESET_RFDETR, batas=BATAS_RFDETR)
    elif arsitektur == "maskrcnn":
        par_bersih, galat = _saring_par(par, dasar=PRESET_MASKRCNN, batas=BATAS_MASKRCNN)
    else:
        par_bersih, galat = _saring_par(par, dasar=preset_par(preset))
    if galat:
        raise ValueError("; ".join(galat))

    # SETELAN WARNA DIPAKSA DARI MODENYA, apa pun yang dikirim pemanggil.
    #
    # Keempat angka ini (hsv_h, hsv_s, hsv_v, bgr) tidak lagi ditawarkan di
    # form, dan tidak boleh bisa disetel dari luar sama sekali. Alasannya bukan
    # kerapian: keempatnya harus SEJALAN dengan cara versinya diaugmentasi, dan
    # kombinasi yang tidak sejalan menghasilkan model yang angkanya bagus lalu
    # gagal di ruang detektor — itu persis kegagalan v13 (mAP50-95 0,9499, lalu
    # benar 0 dari 7).
    #
    # Selama keempatnya jadi kotak isian, selalu ada jalan untuk memasang
    # kombinasi yang salah: lewat permintaan yang dibuat sendiri, lewat batch
    # yang disalin dari percobaan lain, atau lewat orang yang mengubah satu
    # angka tanpa tahu pasangannya. Dipaksa di sini, jalan itu tertutup.
    # Pemaksaan warna (Bentuk/Warna) HANYA untuk preset RVM — di situ hsv harus
    # sejalan dengan cara versinya diaugmentasi. Preset basket mengurus warnanya
    # sendiri (variasi rona kuat, baked di preset), jadi mode_warna dilewati dan
    # angka warna preset dibiarkan apa adanya.
    if arsitektur == "yolo" and preset_pakai_warna(preset):
        from . import mode_warna as mw

        mode = mw.sah((warna or {}).get("mode"))
        par_bersih.update(mw.par_latih(mode))
    else:
        warna = {}                     # basket / RF-DETR / Mask R-CNN: tanpa toggle
    if tugas not in TUGAS:
        raise ValueError(f"tugas harus salah satu dari {TUGAS}")
    # Daftar kelas DIBEKUKAN di sini, sama alasannya dengan warna: versinya bisa
    # dihapus belakangan, dan keterangan "model ini kenal kelas apa saja" harus
    # tetap terbaca sesudah itu. Ini nama sesudah Modify Classes, urut indeks.
    from . import buatversi
    kelas = buatversi.kelas_versi(ds, int(versi_nomor))
    isi = {
        "nomor": n,
        "nama": " ".join((nama or "").split())[:MAKS_NAMA] or f"Latihan {n}",
        "catatan": " ".join((catatan or "").split())[:MAKS_CATATAN],
        "versi": int(versi_nomor),
        "kelas": kelas,
        # Training lanjutan: nomor training sumber yang bobotnya jadi titik awal.
        # None untuk training biasa (dari bobot pra-latih).
        "lanjut_dari": int(lanjut_dari) if lanjut_dari else None,
        "tugas": tugas,
        "bobot": bobot,
        # DI MANA dijalankan: "lokal" (GPU mesin ini, jalur latih_jalan) atau
        # "kaggle" (offload ke GPU Kaggle lewat API, jalur latih_kaggle). Bawaan
        # lokal supaya perilaku lama tak berubah sama sekali.
        "backend": backend if backend in ("lokal", "kaggle", "server") else "lokal",
        # Preset yang dipakai: "rvm" (PRESET_V14, pakai toggle Bentuk/Warna) atau
        # "olahraga" (basket — warna divariasikan di preset, tanpa toggle).
        "preset": preset,
        # Arsitektur: "yolo" (ultralytics, jalur lama) atau "rfdetr" (transformer
        # DETR). rfdetr_model = ukuran (nano/small/medium/large) saat rfdetr.
        "arsitektur": arsitektur,
        "rfdetr_model": rfdetr_model,
        "rfdetr_multigpu": rfdetr_multigpu,
        "maskrcnn_model": maskrcnn_model,
        "par": par_bersih,
        # Hasil periksa_warna DIBEKUKAN di sini, bukan dihitung ulang saat
        # ditampilkan: versinya bisa saja dihapus nanti, dan alasan sebuah
        # training disetel begitu harus tetap terbaca sesudah itu.
        "warna": warna or {},
        "oleh": oleh,
        "dibuat": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "keadaan": "antre",
        "pid": 0,
    }
    _tulis(ds, n, isi)
    return isi


def siap_server(settings) -> tuple[bool, str]:
    """Backend 'server' (offload SSH ke GPU mesin lain) siap dipakai?

    Hanya memeriksa KONFIGURASI (host + kunci privat ada) -- murah, aman tiap
    muat halaman. Koneksi sesungguhnya diverifikasi saat Jalankan; kalau server
    mati/kunci ditolak, training ditandai 'gagal' dengan pesan jelas, bukan
    menggantung halaman form."""
    if not settings.remote_ssh.strip():
        return False, i18n.T("server remote belum disetel")
    if not settings.remote_key.strip() or \
            not Path(settings.remote_key).expanduser().is_file():
        return False, i18n.T("kunci SSH remote tak ditemukan")
    return True, ""


def siap_server_rfdetr(settings) -> tuple[bool, str]:
    """Backend 'server' siap melatih RF-DETR? Sama dengan siap_server PLUS
    interpreter rfdetr khusus di remote (remote_py_rfdetr) sudah disetel. Kosong
    = remote cuma punya env YOLO, jadi RF-DETR tak ditawarkan untuk server dan UI
    tetap mengarahkan RF-DETR ke PC ini / Kaggle."""
    ok, alasan = siap_server(settings)
    if not ok:
        return False, alasan
    if not (settings.remote_py_rfdetr or "").strip():
        return False, i18n.T("remote belum punya env RF-DETR (remote_py_rfdetr kosong)")
    return True, ""


def siap_latih() -> tuple[bool, str]:
    """Server ini bisa menjalankan training atau tidak, beserta alasannya.

    Diperiksa SEBELUM orang menekan Jalankan, bukan sesudah. ultralytics hanya
    ada di .venv-gpu; di server yang berjalan mode CPU, tanpa pemeriksaan ini
    trainingnya diluncurkan, subprosesnya jatuh pada baris import, lalu
    kartunya muncul dengan status "gagal" beberapa detik kemudian. Orang yang
    menunggu tidak punya cara tahu bahwa yang kurang sebuah paket, bukan
    datanya atau setelannya.

    Melatih di CPU sebenarnya bisa, tetapi memakan berhari-hari untuk pekerjaan
    yang di GPU selesai dalam menit, jadi ultralytics sengaja TIDAK dipasang di
    venv CPU. Yang benar bukan memasangnya di sana, melainkan mengatakan apa
    adanya bahwa server ini perlu dijalankan dengan ANNOTATE_OLAH=gpu.
    """
    try:
        import importlib.util

        if importlib.util.find_spec("ultralytics") is None:
            raise ImportError("ultralytics")
    except Exception:                            # noqa: BLE001
        from . import mode_warna  # noqa: F401  (biar impor gagal kelihatan)

        return False, (
            i18n.T(
                "Server ini berjalan tanpa ultralytics, jadi training belum bisa "
                "dijalankan dari sini. Nyalakan server dengan ANNOTATE_OLAH=gpu (lihat "
                "requirements-gpu.txt); melatih di CPU memakan berhari-hari untuk "
                "pekerjaan yang di GPU selesai dalam menit."))
    return True, ""


def jalankan(ds, nomor: int, sambung: bool = False) -> dict:
    """Luncurkan subproses training yang terlepas dari server.

    `sambung` hanya berlaku untuk backend "server": alih-alih memulai run
    baru, subprosesnya MENEMPEL ke run yang sudah berjalan di mesin remote dan
    melanjutkan menarik kemajuannya. Lihat latih_server.lokasi_remote.
    """
    isi = baca(ds, nomor)
    if isi is None:
        raise ValueError(f"training L{nomor} tidak ada")
    d = dir_latih(ds, nomor)
    d.mkdir(parents=True, exist_ok=True)
    log_p = _dir(ds) / f"L{nomor}.log"

    akar = Path(__file__).resolve().parents[2]
    # Subproses dijalankan dengan interpreter YANG SAMA dengan server, jadi
    # saklar ANNOTATE_OLAH ikut menentukan venv mana yang melatih — sama
    # seperti bagian lain sistem ini.
    #
    # DUA JALUR, dipilih oleh field backend yang dibekukan di siapkan():
    #   lokal  -> latih_jalan  (GPU mesin ini, satu pada satu waktu via flock)
    #   kaggle -> latih_kaggle (offload ke GPU Kaggle; TIDAK ambil flock lokal,
    #            jadi boleh jalan berbarengan dengan training lokal)
    # Keduanya subproses terlepas dengan kontrak yang sama: menulis
    # results.csv + weights/best.pt ke .latih/L<n>/ dan memperbarui keadaan,
    # sehingga status()/hidup(pid) berlaku tanpa pembedaan.
    #   backend kaggle -> latih_kaggle (menangani YOLO MAUPUN RF-DETR, pilih
    #            jalur dari field arsitektur). lokal + rfdetr -> latih_rfdetr.
    #            lokal + yolo -> latih_jalan.
    if isi.get("backend") == "server":
        # Offload ke GPU server LAIN lewat SSH (YOLO). GPU-nya di remote, jadi
        # TIDAK ambil flock lokal -- boleh jalan berbarengan dgn lokal/Kaggle.
        modul = "app.services.latih_server"
    elif isi.get("backend") == "kaggle":
        modul = "app.services.latih_kaggle"
    elif isi.get("arsitektur") == "rfdetr":
        modul = "app.services.latih_rfdetr"
    elif isi.get("arsitektur") == "maskrcnn":
        modul = "app.services.latih_maskrcnn"
    else:
        modul = "app.services.latih_jalan"
    lokal_gpu = modul not in ("app.services.latih_kaggle",
                              "app.services.latih_server")

    # Muat tidak di VRAM yang ADA SEKARANG? Tolak DI MUKA, jangan menyala lalu
    # mati OOM di tengah jalan. Dulu tidak ada pemeriksaan ini sama sekali:
    # `sam_boleh_gpu` menjaga klik SAM dari training, tetapi tak ada yang
    # menjaga training dari apa pun, jadi training yang terlalu besar mati
    # beberapa menit kemudian dan pemakainya hanya melihat "gagal" tanpa
    # sebab, dengan epoch yang sudah berjalan terbuang percuma.
    #
    # Hanya arsitektur yang kebutuhannya TERUKUR yang dijaga (lihat
    # gpu_sinyal.perkiraan_vram_latih); sisanya lewat tanpa diganggu.
    if lokal_gpu:
        from . import gpu_sinyal
        par_latih = isi.get("par") or {}
        boleh, sebab = gpu_sinyal.latih_boleh_gpu(
            str(isi.get("arsitektur") or ""),
            par_latih.get("batch_size"), par_latih.get("resolution"))
        if not boleh:
            raise RuntimeError(sebab)
    # SESI SAM TIDAK LAGI DIBEBASKAN SEBELUM TRAINING.
    #
    # Dulu VRAM sesi SAM dibebaskan sebelum training mulai, supaya training
    # tidak OOM. Diukur 14 Desember 2026 di RTX 3060 Ti 8 GB dengan sesi
    # SAM 3 tetap penuh (3.798 MiB): training detect batch 32 memuncak
    # 3.422 MiB, segment batch 32 memuncak 3.410 MiB. Total ~4,6 dari 8,2
    # GB, sisa ~3,5 GB. Jadi pembebasan itu menyelesaikan masalah yang
    # tidak ada.
    #
    # Lebih buruk: sesudah dibebaskan, klik SAM berikutnya jatuh ke CPU,
    # dan inferensi SAM di CPU memakan lebih dari 150% CPU serta beberapa
    # GB RAM di atas beban training. Jam 09:32:31 hari itu kombinasi
    # training + SAM-di-CPU menghabiskan RAM mesin (`global_oom`),
    # membunuh proses ber-RSS 10,6 GB, dan membuat SELURUH server tidak
    # bisa diakses. Yang dimaksud melindungi justru yang merusak.
    #
    # Penanda di bawah tetap dipasang, tetapi artinya berubah: ia bukan
    # lagi perintah "SAM menyingkir", melainkan keterangan "ada training
    # yang perlu disisakan VRAM-nya" yang dipakai gpu_sinyal.sam_boleh_gpu
    # untuk memutuskan dari sisa VRAM yang SEBENARNYA.

    perintah = [sys.executable, "-m", modul,
                str(Path(ds).resolve()), str(nomor)]
    if sambung:
        perintah.append("--sambung")
    env = dict(os.environ)
    env.setdefault("PYTHONPATH", str(akar))
    # Ultralytics menulis setelan dan cache ke home; dibiarkan, tetapi
    # verbose-nya dimatikan supaya log berisi baris kemajuan kita sendiri.
    env["YOLO_VERBOSE"] = "False"

    with open(log_p, "ab", buffering=0) as f:
        f.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} mulai L{nomor} ===\n"
                .encode())
        p = subprocess.Popen(perintah, cwd=str(akar), env=env,
                             stdout=f, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL,
                             # Sesi sendiri: subproses TIDAK ikut mati ketika
                             # server dimatikan atau --reload menyalakannya
                             # ulang. Itu seluruh alasan memakai subproses.
                             start_new_session=True)
    if lokal_gpu:
        # Ditandai sejak SPAWN (pakai pid anak), bukan menunggu subprosesnya
        # memasang sendiri: di sela itu `sam_boleh_gpu` tidak akan tahu ada
        # training yang perlu disisakan VRAM-nya. Subproses menegaskan ulang
        # penanda ini saat memegang flock, dan melepasnya di finally.
        #
        # Artinya penanda ini KETERANGAN, bukan perintah. Ia tidak lagi
        # menyuruh SAM menyingkir ke CPU; ia memberi tahu bahwa ada yang perlu
        # disisakan, dan keputusannya diambil dari sisa VRAM yang sebenarnya.
        from . import gpu_sinyal
        gpu_sinyal.tandai_latih(p.pid)
    log.info("training L%s dimulai di %s (pid %s)", nomor, Path(ds).name, p.pid)
    return perbarui(ds, nomor, pid=p.pid, keadaan="antre")


def batalkan(ds, nomor: int) -> dict:
    """Hentikan training yang sedang berjalan."""
    isi = baca(ds, nomor) or {}
    pid = isi.get("pid") or 0
    if hidup(pid):
        try:
            # Seluruh grup: Ultralytics memakai worker DataLoader, dan
            # mematikan induknya saja meninggalkan mereka menggantung.
            os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError) as e:
            log.warning("gagal menghentikan L%s: %s", nomor, e)
    return perbarui(ds, nomor, keadaan="batal",
                    selesai_pada=datetime.now().strftime("%Y-%m-%d %H:%M"))


def buang(ds, nomor: int) -> bool:
    """Hapus satu training beserta bobotnya."""
    isi = baca(ds, nomor)
    if isi is None:
        return False
    if isi.get("keadaan") in BERJALAN and hidup(isi.get("pid")):
        raise ValueError("training itu masih berjalan. Hentikan dulu")
    shutil.rmtree(dir_latih(ds, nomor), ignore_errors=True)
    # SELURUH berkas milik nomor ini disapu dengan pola, bukan disebut satu per
    # satu. Versi sebelumnya menyebut L<n>.json dan L<n>.log saja, dan ketika
    # evaluasi produksi ditambahkan belakangan, L<n>.eval.json dan
    # L<n>.eval.log tertinggal sebagai berkas yatim — tidak terlihat di layar,
    # tidak bisa dihapus dari mana pun, dan menumpuk diam-diam.
    #
    # Pola ini ikut menyapu berkas sementara (.tmp) yang tertinggal kalau
    # penulisan manifes terputus di tengah.
    #
    # Nomor tidak pernah dipakai ulang (nomor_berikut selalu dari yang
    # TERBESAR), jadi pola ini tidak mungkin mengenai training lain.
    for x in _dir(ds).glob(f"L{int(nomor)}.*"):
        if x.is_file():
            x.unlink(missing_ok=True)
    return True


# Gambar yang digambar Ultralytics sendiri, dikelompokkan menurut pertanyaan
# yang dijawabnya. Bukan sekadar daftar berkas: satu folder hasil training
# berisi enam belas gambar dengan nama seperti BoxPR_curve.png dan
# MaskF1_curve.png, dan menampilkannya sebagai daftar nama menuntut orang tahu
# lebih dulu mana yang ingin ia lihat.
#
# Yang paling berguna justru pasangan val_batch*_labels dan val_batch*_pred:
# keduanya petak gambar yang sama, satu dengan poligon sebenarnya dan satu
# dengan poligon tebakan model. Berdampingan, keduanya menjawab "model ini
# sebenarnya melihat apa" jauh lebih cepat daripada angka mana pun.
KELOMPOK_GAMBAR = (
    ("prediksi", "Prediksi pada data validasi",
     "Petak yang sama, dua versi: poligon sebenarnya di kiri, tebakan model "
     "di kanan. Klik untuk memperbesar, lalu panah kiri/kanan untuk "
     "bergantian melihat keduanya.",
     ("val_batch*_labels.jpg", "val_batch*_pred.jpg")),
    ("bingung", "Matriks kebingungan",
     "Kelas mana yang tertukar dengan kelas mana.",
     ("confusion_matrix_normalized.png", "confusion_matrix.png")),
    ("kurva", "Kurva lengkap",
     "Seluruh loss dan metrik yang dicatat Ultralytics, plus kurva "
     "presisi-recall per kelas.",
     ("results.png", "BoxPR_curve.png", "MaskPR_curve.png",
      "BoxF1_curve.png", "MaskF1_curve.png")),
    ("contoh", "Contoh data latih",
     "Sebagian gambar train setelah augmentasi, apa adanya seperti yang "
     "dilihat model. Berguna untuk memeriksa augmentasinya tidak kebablasan.",
     ("train_batch*.jpg", "labels.jpg")),
)


def gambar_hasil(ds, nomor: int) -> list[dict]:
    """Gambar hasil training yang BENAR-BENAR ada, sudah dikelompokkan.

    Yang tidak ada tidak disebut sama sekali: gambar rusak di layar jauh lebih
    membingungkan daripada bagian yang memang tidak muncul, dan berkas mana
    yang dihasilkan berbeda-beda menurut tugas (segment menghasilkan Mask*,
    detect tidak) dan menurut setelan plots.
    """
    d = dir_latih(ds, nomor)
    if not d.is_dir():
        return []
    keluar = []
    for kunci, judul, ket, pola in KELOMPOK_GAMBAR:
        nama = []
        for po in pola:
            nama += sorted(x.name for x in d.glob(po) if x.is_file())
        if nama:
            keluar.append({"kunci": kunci, "judul": judul, "ket": ket,
                           "berkas": nama})
    return keluar


def _ekor(p: Path, baris: int) -> str:
    try:
        return "\n".join(p.read_text(errors="replace").splitlines()[-baris:])
    except OSError:
        return ""


def ekor_log(ds, nomor: int, baris: int = 40) -> str:
    """Ekor log satu training untuk panel Rincian.

    Untuk backend SERVER (offload SSH), log yang benar-benar menjelaskan
    training ada di MESIN REMOTE. latih_server menariknya tiap poll ke
    L<n>/remote.log, dan di sini keduanya disatukan: log orkestrator (kemajuan
    epoch, kirim dataset) lalu keluaran asli dari remote. Tanpa ini panel
    Rincian hanya menampilkan "epoch N" dan sebab kegagalan tak pernah terlihat.
    """
    lokal = _ekor(_dir(ds) / f"L{nomor}.log", baris)
    jauh = _ekor(dir_latih(ds, nomor) / "remote.log", baris)
    if not jauh:
        return lokal
    kepala = "----- keluaran dari mesin remote -----"
    return (lokal + "\n\n" + kepala + "\n" + jauh) if lokal else (kepala + "\n" + jauh)


# ============================================================
# EVALUASI PRODUKSI
# ============================================================
#
# Dipisah dari training karena ia menjawab pertanyaan yang berbeda. Training
# menghasilkan mAP; evaluasi ini menjawab "apakah model ini bisa dipakai di
# ruang detektor" — dan v13 membuktikan keduanya bisa sangat berbeda: mAP50-95
# 0,9499, lalu benar 0 dari 7 pada foto RVM sungguhan.
#
# Tidak memakai kunci GPU. Inferensi model nano memakai beberapa ratus MB dan
# selesai dalam belasan detik; menunggui training yang berjam-jam hanya untuk
# itu berarti tombol Uji tidak bisa dipakai sepanjang hari.

def jalankan_evaluasi(ds, nomor: int) -> dict:
    """Luncurkan evaluasi produksi untuk satu training yang sudah selesai."""
    isi = baca(ds, nomor)
    if isi is None:
        raise ValueError(f"training L{nomor} tidak ada")
    if not (dir_latih(ds, nomor) / "weights" / "best.pt").exists():
        raise ValueError("belum ada best.pt. Trainingnya belum selesai")

    akar = Path(__file__).resolve().parents[2]
    log_p = _dir(ds) / f"L{nomor}.eval.log"
    env = dict(os.environ)
    env.setdefault("PYTHONPATH", str(akar))
    env["YOLO_VERBOSE"] = "False"
    with open(log_p, "ab", buffering=0) as f:
        f.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} evaluasi L{nomor} ===\n"
                .encode())
        p = subprocess.Popen(
            [sys.executable, "-m", "app.services.evaluasi_jalan",
             str(Path(ds).resolve()), str(nomor)],
            cwd=str(akar), env=env, stdout=f, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True)
    log.info("evaluasi L%s dimulai (pid %s)", nomor, p.pid)
    return {"pid": p.pid}


def hasil_evaluasi(ds, nomor: int) -> dict | None:
    from . import evaluasi_jalan

    return evaluasi_jalan.baca(ds, nomor)
