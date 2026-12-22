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
from ..env import env
from .. import i18n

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


def lepas_latih(pid: int | None = None) -> None:
    """Dipanggil subproses training saat selesai (di blok finally).

    `pid` = proses yang merasa memegang penanda. Kalau penanda ternyata milik
    proses LAIN, ia dibiarkan.

    Sebabnya antrean. Training B di-spawn selagi A masih melatih: aplikasi
    sudah menulis penanda ber-pid B, sedangkan yang benar-benar memegang GPU
    masih A, dan B menunggu di flock. Begitu A selesai, `lepas_latih()` tanpa
    syarat MENGHAPUS penanda milik B -- lalu B mulai melatih tanpa penanda
    sama sekali, SAM mengira GPU kosong, dan training B bisa kehabisan VRAM.
    Itulah OOM yang muncul tiba-tiba di tengah training.

    Tanpa argumen ia tetap menghapus apa adanya, karena pemanggil seperti
    pembersih penanda basi memang harus bisa membuang penanda milik proses
    yang sudah tak ada.
    """
    if pid:
        try:
            d = json.loads(_MARKER.read_text())
        except (OSError, ValueError):
            return                   # tak ada penanda -> tak ada yang dilepas
        if int(d.get("pid") or 0) != int(pid):
            log.info("penanda GPU milik pid %s, bukan %s; dibiarkan",
                     d.get("pid"), pid)
            return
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
    env("KB_LABEL_PER_GAMBAR", "11") or 11)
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
VRAM_SISA_MIB = int(env("VRAM_SISA_MIB", "800") or 800)
# Porsi RAM tersedia yang boleh dipakai training. Sisanya untuk aplikasi, SAM,
# dan sistem. Mesin yang kehabisan RAM tidak cuma menggagalkan training, ia
# menghentikan seluruh server.
PORSI_RAM = float(env("PORSI_RAM", "0.6") or 0.6)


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
RAM_LANTAI_GB = float(env("RAM_LANTAI_GB", "4") or 4)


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
            i18n.T(
                "RAM tersedia tinggal %(a1)s GB, di bawah batas aman %(a2)s GB. "
                "Memulai training sekarang berisiko membuat seluruh server tidak bisa "
                "diakses, bukan cuma menggagalkan trainingnya. Tutup pekerjaan lain "
                "dulu.",
                a1=f'{tersedia:.1f}', a2=f'{RAM_LANTAI_GB:.0f}'))
    label = ram_label_gb(n_gambar)
    perlu = label * (1 + max(1, int(workers or 1)))
    if perlu > tersedia * PORSI_RAM:
        return False, (
            i18n.T(
                "Label saja sudah perlu sekitar %(a1)s GB (%(a2)s GB x %(a3)s proses), "
                "melebihi %(a4)s GB yang boleh dipakai dari %(a5)s GB tersedia. "
                "Kurangi worker atau kecilkan jumlah gambar versinya.",
                a1=f'{perlu:.1f}',
                a2=f'{label:.1f}',
                a3=f'{1 + workers}',
                a4=f'{tersedia * PORSI_RAM:.1f}',
                a5=f'{tersedia:.1f}'))
    return True, ""


def ram_kritis(tersedia_gb: float | None = None) -> tuple[bool, str]:
    """RAM sudah mendekati habis SEKARANG. Dipanggil berulang saat training.

    Inilah penjagaan yang sebenarnya. Pemakaian memori training merayap naik
    selama berjam-jam, jadi satu-satunya cara jujur mengetahuinya adalah
    melihat RAM yang benar-benar tersisa, berulang kali, lalu berhenti RAPI
    selagi masih sempat menyimpan bobot.

    Berhenti sendiri jauh lebih baik daripada dibunuh kernel: saat
    `global_oom` terjadi 14 Desember 09:32, yang mati bukan cuma training
    melainkan `annotate.service`, dan server tidak bisa diakses sama sekali.
    """
    tersedia = ram_tersedia_gb() if tersedia_gb is None else tersedia_gb
    if tersedia is None:
        return False, ""
    if tersedia >= RAM_LANTAI_GB:
        return False, ""
    return True, (
        i18n.T(
            "RAM tersedia tinggal %(a1)s GB, di bawah batas aman %(a2)s GB. Training "
            "dihentikan rapi supaya bobotnya tersimpan dan server tidak ikut tercekik.",
            a1=f'{tersedia:.1f}', a2=f'{RAM_LANTAI_GB:.0f}'))


def vram_total_mib() -> int | None:
    """VRAM total kartu ini, MiB. None kalau tak terukur."""
    import shutil
    import subprocess
    if not shutil.which("nvidia-smi"):
        return None
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10)
        if p.returncode != 0:
            return None
        return int(p.stdout.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


# ---- Perkiraan VRAM training ----
#
# Diukur di RTX 3060 Ti 8 GB, 21 Desember 2026, Mask R-CNN r50v2, SATU PROSES
# SEGAR per titik (torch.cuda.max_memory_reserved). Proses segar itu penting:
# pengukuran pertama dilakukan dalam satu proses untuk semua titik, dan model
# dari titik sebelumnya ternyata masih dipegang, sehingga yang terukur adalah
# kebocoran alat ukurnya, bukan kebutuhan modelnya.
#
#     batch 1 @ 640px  1.948 MiB        batch 1 @ 800px  2.390 MiB
#     batch 2 @ 640px  3.236 MiB        batch 2 @ 800px  4.498 MiB
#
# Dua titik batch pada resolusi yang SAMA memisahkan biaya tetap dari biaya
# per gambar: 3.236 - 1.948 = 1.288 MiB per gambar di 640px, jadi dasarnya
# 1.948 - 1.288 = 660 MiB. Per piksel: 1.288 / 640^2 = 0,00315 MiB.
#
# Rumus ini sengaja MELEBIHKAN sedikit: ia menduga 2.673 MiB untuk titik yang
# terukur 2.390, dan 4.686 untuk yang terukur 4.498. Untuk sebuah penjaga,
# melebihkan adalah arah yang benar.
VRAM_LATIH_DASAR_MIB = 660
VRAM_LATIH_PER_PIKSEL_MIB = 0.00315

# Penyangga TERSENDIRI, lebih kecil daripada VRAM_SISA_MIB milik SAM.
#
# Awalnya penjaga ini memakai VRAM_SISA_MIB (800 MiB) dan langsung menolak
# batch 2 @ 800px, padahal konfigurasi itu baru saja terbukti BERJALAN di
# kartu yang sama. Penjaga yang menolak yang sehat itu merusak, bukan
# menjaga.
#
# Dua angka itu memang menjawab dua hal yang berbeda. 800 MiB milik SAM
# menyediakan ruang untuk LONJAKAN SESAAT: klik SAM datang tiba-tiba, di
# atas beban yang sudah ada, dan puncaknya tak diketahui sebelumnya. Puncak
# training sebaliknya terukur dan mantap sepanjang jalannya, dan perkiraan
# di atas sudah melebihkan sekitar 190 MiB, kira-kira sebesar konteks CUDA
# yang tak ikut terhitung di max_memory_reserved. Jadi kelonggaran yang
# ditumpuk di atasnya tak perlu sebesar itu.
VRAM_SISA_LATIH_MIB = int(
    env("VRAM_SISA_LATIH_MIB", "400") or 400)


def perkiraan_vram_latih(arsitektur: str, batch: int,
                         resolusi: int) -> int | None:
    """Perkiraan VRAM puncak satu training, MiB. None berarti BELUM TERUKUR.

    None sengaja berarti "jangan menebak". Hanya maskrcnn yang punya
    pengukuran di sini. YOLO terukur jauh lebih ringan (detect batch 32
    memuncak 3.422 MiB, segment batch 32 memuncak 3.410 MiB, diukur 14
    Desember 2026) dan belum pernah jadi masalah, jadi ia sengaja TIDAK
    dijaga: penjaga yang menebak akan menolak training yang sebetulnya sehat,
    dan itu lebih merugikan daripada tidak menjaga sama sekali.
    """
    if str(arsitektur) != "maskrcnn":
        return None
    b = max(1, int(batch or 1))
    r = max(1, int(resolusi or 800))
    return int(VRAM_LATIH_DASAR_MIB + b * r * r * VRAM_LATIH_PER_PIKSEL_MIB)


def batch_muat(arsitektur: str, resolusi: int, tersedia_mib: int) -> int:
    """Batch terbesar yang masih muat di `tersedia_mib`. 0 = tak ada yang muat.

    Dipakai untuk memberi tahu angka yang BISA dipakai, bukan sekadar menolak.
    """
    b = 0
    while b < 64:
        butuh = perkiraan_vram_latih(arsitektur, b + 1, resolusi)
        if butuh is None or butuh + VRAM_SISA_LATIH_MIB > tersedia_mib:
            break
        b += 1
    return b


def latih_boleh_gpu(arsitektur: str, batch: int,
                    resolusi: int) -> tuple[bool, str]:
    """Apakah training ini muat di GPU, SEBELUM ia diluncurkan.

    KENAPA ADA. `sam_boleh_gpu` melindungi training dari klik SAM, tetapi
    kebalikannya tidak ada sama sekali: peluncur training tidak pernah
    memeriksa VRAM, jadi training yang terlalu besar menyala, berjalan
    beberapa saat, lalu mati OOM di tengah jalan. Yang dilihat pemakainya
    hanya "gagal" tanpa sebab, dan epoch yang sudah berjalan terbuang.

    Menolak di muka dengan alasan yang menyebut angka jauh lebih berguna
    daripada mati di tengah jalan. Dua sebab penolakan dibedakan, sebab
    tindakannya berbeda: kartunya memang terlalu kecil (turunkan batch), atau
    kartunya sedang dipakai yang lain (tunggu, atau turunkan batch).

    Tidak terukur -> TIDAK menghalangi, sama seperti sam_boleh_gpu.
    """
    butuh = perkiraan_vram_latih(arsitektur, batch, resolusi)
    if butuh is None:
        return True, ""
    total = vram_total_mib()
    res = max(1, int(resolusi or 800))

    # Kartu ini memang tak sanggup, berapa pun lamanya ditunggu.
    if total is not None and butuh + VRAM_SISA_LATIH_MIB > total:
        muat = batch_muat(arsitektur, res, total)
        return False, (
            f"Batch {batch} di {res}px diperkirakan butuh {butuh} MiB VRAM, "
            f"sedangkan kartu ini hanya {total} MiB. Menunggu tidak akan "
            f"menolong." + (f" Batch {muat} masih muat." if muat else
                            f" Coba resolusi yang lebih kecil dari {res}px."))

    bebas = vram_bebas_mib()
    if bebas is None:
        return True, ""
    if bebas - butuh >= VRAM_SISA_LATIH_MIB:
        return True, ""
    muat = batch_muat(arsitektur, res, bebas)
    return False, (
        f"Batch {batch} di {res}px diperkirakan butuh {butuh} MiB VRAM, "
        f"tetapi yang bebas tinggal {bebas} MiB dan {VRAM_SISA_LATIH_MIB} MiB "
        f"perlu disisakan. Ada yang sedang memakai GPU."
        + (f" Batch {muat} muat sekarang." if muat else
           " Coba lagi sesudah GPU senggang."))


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
        i18n.T(
            "VRAM tinggal %(a1)s MiB, dan menyisakan %(a2)s MiB untuk lonjakan sesaat "
            "membuatnya tidak cukup. Training yang sedang berjalan didahulukan. Coba "
            "lagi sesudah training selesai.",
            a1=f'{bebas}', a2=f'{VRAM_SISA_MIB}'))
