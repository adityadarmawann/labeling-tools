"""
Sinyal ringan "GPU sedang dipakai training" antar-proses.

Masalah yang diselesaikan: SAM (MobileSAM/osam) berjalan DI DALAM proses app dan
bisa menahan beberapa GB VRAM. Training berjalan di SUBPROSES terpisah. Di GPU 8
GB, kalau sesi SAM masih memegang ~4 GB saat training mulai, training gagal
"CUDA out of memory". Proses yang berbeda tak bisa saling membebaskan memori,
jadi butuh sinyal sederhana: training menulis penanda saat ia MEMEGANG GPU, dan
layanan SAM di proses app membacanya untuk memilih CPU selama itu.

Penanda = berkas kecil di /tmp berisi PID training. PID dipakai supaya penanda
BASI (training mati mendadak, mis. dibunuh OOM-killer, tanpa sempat membersihkan)
terdeteksi lewat proses yang sudah tak ada, lalu diabaikan dan dihapus. Modul ini
sengaja TANPA dependensi berat (tak ada torch/onnxruntime/cv2) supaya murah
diimpor baik oleh proses app maupun oleh subproses training.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from ..log import catat

log = catat("labelapp.gpu")

_MARKER = Path(tempfile.gettempdir()) / "labelapp-latih-gpu-aktif.json"


def tandai_latih(pid: int | None = None) -> None:
    """Dipanggil subproses training SAAT ia sudah memegang GPU (sesudah flock)."""
    # pid KOSONG berarti pemanggilnya tak tahu proses mana yang memegang GPU.
    # Dulu itu diam-diam diganti pid sendiri, dan di jalur peluncuran training
    # pid sendiri adalah proses APLIKASI, bukan trainingnya. Akibatnya penanda
    # bertahan selama aplikasi hidup, dan setiap klik SAM di seluruh mesin
    # mengalah ke CPU untuk training yang sudah lama selesai.
    if not pid:
        log.warning("tandai_latih dipanggil tanpa pid; penanda TIDAK ditulis")
        return
    p = int(pid)
    if p <= 1:                       # init (pid 1) tak pernah training
        log.warning("tandai_latih dipanggil dengan pid %s; diabaikan", p)
        return
    try:
        _MARKER.write_text(json.dumps({"pid": p}))
    except OSError:
        pass


def lepas_latih() -> None:
    """Dipanggil subproses training saat selesai (di blok finally)."""
    try:
        _MARKER.unlink()
    except OSError:
        pass


def _hidup(pid: int) -> bool:
    # pid <= 1 tak pernah sah: 0 = tak ada, 1 = init (/sbin/init) yang SELALU
    # hidup. Marker ber-pid 1 (pernah terjadi: training menulisnya lalu mati di
    # reboot, pid tersapu) akan membuat penanda macet "hidup" selamanya kalau
    # init diterima. Tolak <= 1 supaya penanda seperti itu dianggap basi.
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:          # ada, cuma beda pemilik
        return True
    except OSError:
        return False
    return True


def latih_aktif() -> bool:
    """True kalau ada training yang SEDANG memegang GPU (penanda ada & pid-nya
    hidup). Penanda basi dari proses yang sudah mati dibersihkan lalu diabaikan.
    Murah: satu baca berkas kecil + satu cek pid, aman dipanggil tiap klik SAM."""
    try:
        d = json.loads(_MARKER.read_text())
    except (OSError, ValueError):
        return False
    if _hidup(int(d.get("pid") or 0)):
        return True
    lepas_latih()                    # basi -> bersihkan
    return False


# ============================================================
# MENGUKUR, BUKAN MENEBAK
# ============================================================
#
# Penanda di atas menjawab "apakah ada training yang memegang GPU". Dulu
# jawabannya langsung dipakai menurunkan SAM ke CPU, dengan anggapan VRAM 8 GB
# tidak muat untuk keduanya. Anggapan itu TIDAK PERNAH DIUKUR, dan ketika
# akhirnya diukur ia keliru.
#
# Diukur 14 Desember 2026 di RTX 3060 Ti 8 GB, dengan sesi SAM 3 tetap penuh di
# GPU (3.798 MiB) selama training berjalan:
#
#     tugas     batch   puncak training   total GPU terpakai
#     detect     16        2.660 MiB         4.654 / 8.192
#     detect     32        3.422 MiB         4.632 / 8.192
#     segment    16        3.354 MiB         4.658 / 8.192
#     segment    32        3.410 MiB         4.644 / 8.192
#
# Keduanya muat dengan sisa ~3,5 GB. Jadi penurunan SAM ke CPU menyelesaikan
# masalah yang tidak ada, dan ia MERUGIKAN: inferensi SAM di CPU memakan lebih
# dari 150% CPU, berebut dengan worker dataloader.
#
# Yang BENAR-BENAR menghabiskan mesin adalah RAM. Pada 14 Desember 09:32 kernel
# mencatat `global_oom`, dipicu `pt_data_worker`, dan membunuh proses training
# ber-RSS 10,6 GB; seluruh server ikut hang. Sebabnya tugas segment, 83.490
# gambar, dan workers=8: tiap worker PyTorch proses sendiri, dan refcounting
# Python mewujudkan salinan copy-on-write label induknya.
#
# Label diukur pada dua tugas:
#     detect  v5  61.749 gambar -> 0,71 GB   (~12,1 KB/gambar)
#     segment v4  83.490 gambar -> 0,83 GB   (~10,4 KB/gambar)
#
# Jadi ~11 KB per gambar, hampir sama untuk kedua tugas.
KB_LABEL_PER_GAMBAR = float(
    os.environ.get("LABELAPP_KB_LABEL_PER_GAMBAR", "11") or 11)
# Sisa VRAM yang harus tetap ada sesudah SAM mendapat bagiannya.
#
# BUKAN puncak training. Itu kekeliruan yang terbukti di prod: versi pertama
# penjaga ini menuntut sebesar PUNCAK training (3.600 MiB) tetap bebas,
# padahal training yang sudah berjalan SUDAH memegang memorinya sendiri dan
# sisa-bebas yang dibaca nvidia-smi sudah memperhitungkannya. Hitungannya jadi
# ganda. Akibatnya, 14 Desember 17:33, klik SAM ditolak terus-menerus
# ("VRAM tinggal 2622 MiB, perlu 3600") padahal SAM 3 dan training sedang
# berdampingan dengan baik: SAM 3.776 MiB, training 1.566 MiB, total 5.570
# dari 8.192 MiB. Penjaganya menghalangi keadaan yang justru ingin dicapai.
#
# Yang disisakan sekarang hanya penyangga untuk lonjakan sesaat, terutama
# validasi di akhir epoch yang sebentar memakai lebih banyak daripada
# langkah latih biasa.
VRAM_SISA_MIB = int(os.environ.get("LABELAPP_VRAM_SISA_MIB", "800") or 800)
# Porsi RAM tersedia yang boleh dipakai training. Sisanya untuk aplikasi, SAM,
# dan sistem. Mesin yang kehabisan RAM tidak cuma menggagalkan training, ia
# menghentikan seluruh server.
PORSI_RAM = float(os.environ.get("LABELAPP_PORSI_RAM", "0.6") or 0.6)


def ram_tersedia_gb() -> float | None:
    """MemAvailable dari /proc/meminfo, dalam GB. None kalau tak terbaca.

    MemAvailable, bukan MemFree: yang kedua tidak menghitung cache yang bisa
    dilepas, jadi ia hampir selalu tampak mencekam dan akan menolak training
    yang sebenarnya muat.
    """
    try:
        for b in Path("/proc/meminfo").read_text().splitlines():
            if b.startswith("MemAvailable:"):
                return int(b.split()[1]) / 1024 ** 2
    except (OSError, ValueError, IndexError):
        return None
    return None


def vram_bebas_mib() -> int | None:
    """VRAM bebas sekarang, MiB. None kalau tak ada GPU/nvidia-smi.

    Lewat nvidia-smi, bukan torch: modul ini sengaja tanpa dependensi berat
    supaya murah diimpor proses app MAUPUN subproses training.
    """
    import shutil
    import subprocess
    if not shutil.which("nvidia-smi"):
        return None
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10)
        if p.returncode != 0:
            return None
        pakai, total = (int(x) for x in p.stdout.strip().splitlines()[0].split(","))
        return max(0, total - pakai)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def ram_label_gb(n_gambar: int) -> float:
    """Perkiraan RAM yang dipegang SATU proses untuk label sebanyak itu."""
    return max(0.0, n_gambar) * KB_LABEL_PER_GAMBAR / 1024 ** 2


def workers_muat(n_gambar: int, diminta: int,
                 tersedia_gb: float | None = None) -> int:
    """Berapa worker dataloader yang RAM-nya sanggup menanggung.

    Tiap worker PyTorch adalah proses sendiri, dan salinan label induknya ikut
    terwujud. Jadi pemakaiannya kira-kira (1 + workers) x RAM label. Dari situ
    jumlah worker dipilih, bukan dipatok.

    Tidak pernah mengembalikan di bawah 1: satu worker selalu dicoba, sebab
    menolak training hanya karena RAM mepet adalah urusan `cukup_ram`, bukan
    urusan fungsi ini.
    """
    diminta = max(1, int(diminta or 1))
    tersedia = ram_tersedia_gb() if tersedia_gb is None else tersedia_gb
    label = ram_label_gb(n_gambar)
    if tersedia is None or label <= 0:
        return diminta
    anggaran = tersedia * PORSI_RAM
    muat = int(anggaran / label) - 1          # satu bagian untuk proses induk
    return max(1, min(diminta, muat))


# Batas bawah RAM tersedia. Di bawah ini mesin mulai tercekik: bukan cuma
# training yang mati, seluruh server ikut tak bisa diakses.
RAM_LANTAI_GB = float(os.environ.get("LABELAPP_RAM_LANTAI_GB", "4") or 4)


def cukup_ram(n_gambar: int, workers: int,
              tersedia_gb: float | None = None) -> tuple[bool, str]:
    """Apakah MASUK AKAL memulai training sebesar ini sekarang.

    PERIKSAAN INI SENGAJA KASAR, DAN TAHU DIRI
    ------------------------------------------
    Godaannya memperkirakan pemakaian puncak lalu menolak yang tidak muat.
    Perkiraan seperti itu akan MELUKAI kepercayaan, sebab ia tidak bisa benar:
    diuji terhadap kejadian nyata 14 Desember 2026, rumus "RAM label x jumlah
    proses" meluluskan setelan yang justru membuat mesin hang (83.490 gambar,
    workers 8, perkiraan 7,9 GB) padahal korban OOM sendirian ber-RSS 10,6 GB.
    Sebabnya memori itu MERAYAP NAIK selama training: OOM-nya datang di epoch
    ke-36 sesudah 19 jam, bukan saat start.
    
    Maka yang diperiksa di sini hanya dua hal yang memang bisa dijawab jujur:
    apakah RAM sekarang sudah di bawah lantai, dan apakah label saja sudah
    melebihi anggaran. Penjagaan sesungguhnya ada di `ram_kritis`, yang
    dipanggil BERULANG selagi training berjalan.
    """
    tersedia = ram_tersedia_gb() if tersedia_gb is None else tersedia_gb
    if tersedia is None:
        return True, ""                       # tak terukur, jangan menghalangi
    if tersedia < RAM_LANTAI_GB:
        return False, (
            f"RAM tersedia tinggal {tersedia:.1f} GB, di bawah batas aman "
            f"{RAM_LANTAI_GB:.0f} GB. Memulai training sekarang berisiko "
            f"membuat seluruh server tidak bisa diakses, bukan cuma "
            f"menggagalkan trainingnya. Tutup pekerjaan lain dulu.")
    label = ram_label_gb(n_gambar)
    perlu = label * (1 + max(1, int(workers or 1)))
    if perlu > tersedia * PORSI_RAM:
        return False, (
            f"Label saja sudah perlu sekitar {perlu:.1f} GB ({label:.1f} GB x "
            f"{1 + workers} proses), melebihi {tersedia * PORSI_RAM:.1f} GB "
            f"yang boleh dipakai dari {tersedia:.1f} GB tersedia. Kurangi "
            f"worker atau kecilkan jumlah gambar versinya.")
    return True, ""


def ram_kritis(tersedia_gb: float | None = None) -> tuple[bool, str]:
    """RAM sudah mendekati habis SEKARANG. Dipanggil berulang saat training.

    Inilah penjagaan yang sebenarnya. Pemakaian memori training merayap naik
    selama berjam-jam, jadi satu-satunya cara jujur mengetahuinya adalah
    melihat RAM yang benar-benar tersisa, berulang kali, lalu berhenti RAPI
    selagi masih sempat menyimpan bobot.

    Berhenti sendiri jauh lebih baik daripada dibunuh kernel: saat
    `global_oom` terjadi 14 Desember 09:32, yang mati bukan cuma training
    melainkan `higolab.service`, dan server tidak bisa diakses sama sekali.
    """
    tersedia = ram_tersedia_gb() if tersedia_gb is None else tersedia_gb
    if tersedia is None:
        return False, ""
    if tersedia >= RAM_LANTAI_GB:
        return False, ""
    return True, (
        f"RAM tersedia tinggal {tersedia:.1f} GB, di bawah batas aman "
        f"{RAM_LANTAI_GB:.0f} GB. Training dihentikan rapi supaya bobotnya "
        f"tersimpan dan server tidak ikut tercekik.")


def sam_boleh_gpu(butuh_mib: int = 0) -> tuple[bool, str]:
    """Apakah klik SAM boleh memakai GPU sekarang.

    JAWABANNYA TIDAK PERNAH "pakai CPU saja". SAM di CPU memakan lebih dari
    150% CPU dan berebut dengan worker dataloader, jadi ia justru menyeret
    mesin yang sedang melatih. Kalau VRAM memang tidak cukup, permintaannya
    DITOLAK dengan alasan, dan trainingnya yang didahulukan.

    `butuh_mib` adalah VRAM TAMBAHAN yang diperlukan permintaan ini, bukan
    ukuran modelnya. Sesi SAM yang sudah termuat tidak meminta apa-apa lagi,
    jadi 0 adalah nilai yang benar untuknya.

    Yang dituntut hanya menyisakan `VRAM_SISA_MIB` sebagai penyangga lonjakan
    sesaat. Training yang sedang berjalan TIDAK dihitung lagi di sini: ia
    sudah memegang memorinya, dan sisa-bebas yang dibaca sudah
    memperhitungkannya. Menghitungnya dua kali pernah membuat penjaga ini
    menolak klik SAM pada keadaan yang justru sehat.
    """
    bebas = vram_bebas_mib()
    if bebas is None:
        return True, ""                       # tak terukur, jangan menghalangi
    if bebas - butuh_mib >= VRAM_SISA_MIB:
        return True, ""
    return False, (
        f"VRAM tinggal {bebas} MiB, dan menyisakan {VRAM_SISA_MIB} MiB untuk "
        f"lonjakan sesaat membuatnya tidak cukup. Training yang sedang "
        f"berjalan didahulukan. Coba lagi sesudah training selesai.")
