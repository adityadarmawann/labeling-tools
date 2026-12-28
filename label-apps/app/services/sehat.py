"""
Rekaman KEADAAN MESIN selama training, untuk semua backend.

KENAPA ADA

sirsak-general-v17 (23-27 Desember 2026, backend Server/clvision) berhenti di
epoch 81 dari 400 dan tak satu pun berkas di ANNOTATE bisa menyebut sebabnya:
run/EXIT tak pernah ditulis, PID remote hilang, folder remote sudah dihapus
oleh `finally`, dan L4.log bersih dari kata "error" maupun "out of memory".
Jejak yang tersisa cuma laju per-batch yang melambat 13x dalam 40 menit.

Yang direkam selama ini hanya keluaran TRAINING. Keadaan MESINNYA tidak pernah
direkam sama sekali, jadi pertanyaan "apakah RAM-nya habis pada jam itu" tidak
punya jawaban. Penghitung swap/OOM memang bisa dibaca sesudahnya, tetapi
angkanya KUMULATIF SEJAK BOOT: tanpa dua sampel berstempel waktu untuk
dikurangkan, ia tidak membuktikan apa pun tentang jam-jam itu. Pemeriksaan pun
selalu dilakukan berjam-jam kemudian, saat mesinnya sudah lega kembali -- dan
mesin yang sudah pulih terlihat seperti mesin yang tak pernah bermasalah.

Bukan cuma clvision. Pada 14 Desember 2026 training LOKAL menghabiskan RAM
server paul: kernel membunuh proses ber-RSS 10,6 GB jam 09:32:31 dan SELURUH
server tak bisa diakses. Dan di Kaggle, 11 jam 31 menit kuota pernah terbakar
tanpa menghasilkan satu bobot pun. Ketiga tempat itu punya pertanyaan yang
sama dan sama-sama tak punya jawaban.

APA YANG DIREKAM, DI MANA

Satu perintah shell BACA-SAJA memotret RAM, swap, VRAM, suhu, tekanan
memori/IO, penghitung OOM kernel, sisa disk, dan RSS proses trainingnya.
Perintah yang SAMA dipakai ketiga backend -- dijalankan lewat SSH untuk
clvision, lewat sh untuk training lokal, dan ditanam ke dalam skrip notebook
untuk Kaggle -- supaya catatannya bisa dibandingkan langsung antar-mesin dan
tak ada tiga versi logika yang pelan-pelan berbeda.

Hasilnya ditulis menumpuk ke .latih/L<n>/sehat.log DI MESIN INI, jadi ia
selamat walaupun mesin yang diperiksa hilang, dihapus, atau tak terjangkau.
Ringkasan sampel terakhir dan nilai paling ekstrem ikut masuk record training
supaya terbaca tanpa membuka berkasnya.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import latih
from ..env import env

# Jeda antar-POTRET. Berbeda dari poll: poll menarik HASIL training tiap
# belasan detik, potret merekam keadaan MESINNYA. Tiap jam sudah cukup rapat
# untuk menunjukkan tren berjam-jam tanpa beban yang berarti; tiap epoch baru
# direkam juga, dengan lantai JEDA_MIN supaya run berepoch pendek tidak
# membanjiri mesin yang sedang training dengan pemeriksaan.
SEHAT_MENIT = float(env("LATIH_SEHAT_MENIT") or 60)
SEHAT_JEDA_MIN = 60.0

# Pemanggil perintah: (perintah) -> (berhasil, keluaran). Tak boleh melempar.
Pelari = Callable[[str], "tuple[bool, str]"]


def sekarang() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ------------------------------------------------------------- perintahnya
def perintah(akar: str = ".", pid_file: str = "") -> str:
    """Satu perintah shell BACA-SAJA yang memotret keadaan satu mesin.

    Dikemas jadi SATU perintah supaya biayanya setara satu poll biasa, dan tiap
    bagian dibungkus `|| true` supaya mesin tanpa nvidia-smi atau tanpa
    /proc/pressure tetap memberikan bagian-bagian lainnya. Tidak ada satu pun
    perintah yang menulis, membunuh, atau menghapus: run yang sedang diperiksa
    justru yang paling tak boleh terganggu oleh pemeriksanya.

    `akar` dipakai untuk mengukur disk tempat run-nya hidup. `pid_file` berisi
    PID proses training kalau ada berkasnya (backend Server menulis run/PID);
    kalau kosong, bagian prosesnya dilewati -- lihat `perintah_pid` untuk
    memotret PID yang sudah diketahui langsung.
    """
    bagian = [
        # Jam MESIN YANG DIPERIKSA ikut direkam di samping jam lokal: selisih
        # jam antar-mesin membuat dua catatan yang sezaman tampak berjauhan.
        ("waktu", "date '+%Y-%m-%d %H:%M:%S %z'"),
        ("boot", "uptime -s"),
        ("beban", "cat /proc/loadavg"),
        ("memori", "free -m"),
        # Penghitung kumulatif sejak boot. Sendirian tak berarti apa-apa; yang
        # dicari adalah SELISIHNYA antara dua sampel berstempel waktu. Karena
        # itu `boot` di atas ikut direkam: begitu mesinnya reboot, penghitungnya
        # kembali nol dan selisih terhadap sampel sebelumnya jadi omong kosong.
        ("penghitung", "grep -E '^(pswpin|pswpout|pgmajfault|oom_kill) ' /proc/vmstat"),
        ("tekanan_memori", "cat /proc/pressure/memory"),
        ("tekanan_io", "cat /proc/pressure/io"),
        ("tekanan_cpu", "cat /proc/pressure/cpu"),
        ("gpu", "nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,"
                "memory.total,temperature.gpu,power.draw --format=csv,noheader"),
        ("gpu_proses", "nvidia-smi --query-compute-apps=pid,used_memory "
                       "--format=csv,noheader"),
        ("disk", f"df -h {akar} || df -h ."),
    ]
    if pid_file:
        bagian.append(
            ("proses", f'p=$(cat {pid_file} 2>/dev/null); '
                       '[ -n "$p" ] && ps -o pid=,etime=,rss=,pcpu=,stat= -p "$p"'))
    return _rangkai(bagian)


def perintah_pid(akar: str, pid: int) -> str:
    """Seperti `perintah`, tetapi untuk PID yang sudah diketahui (training
    lokal dan Kaggle jalan di proses ini sendiri, tanpa berkas PID)."""
    return perintah(akar) + "; " + _rangkai([
        ("proses", f"ps -o pid=,etime=,rss=,pcpu=,stat= -p {int(pid)}")])


def _rangkai(bagian) -> str:
    return "; ".join(f'echo "## {nama}"; {{ {cmd} ; }} 2>/dev/null || true'
                     for nama, cmd in bagian)


def sh(cmd: str, timeout: int = 60) -> tuple[bool, str]:
    """Pelari untuk mesin INI. Tak pernah melempar."""
    try:
        r = subprocess.run(["/bin/sh", "-c", cmd], capture_output=True,
                           text=True, errors="replace", timeout=timeout)
    except Exception:                                    # noqa: BLE001
        return False, ""
    return r.returncode == 0, r.stdout


# ---------------------------------------------------------------- membaca
def pisah(teks: str) -> dict:
    """Pecah keluaran bertanda `## nama` jadi {nama: isi}."""
    bagian: dict[str, list] = {}
    nama = None
    for baris in (teks or "").splitlines():
        if baris.startswith("## "):
            nama = baris[3:].strip()
            bagian.setdefault(nama, [])
        elif nama is not None:
            bagian[nama].append(baris)
    return {k: "\n".join(v).strip() for k, v in bagian.items()}


_ANGKA = re.compile(r"-?\d+(?:[.,]\d+)?")


def _num(s: str) -> float | None:
    m = _ANGKA.search(s or "")
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", "."))
    except ValueError:
        return None


def ringkas(teks: str) -> dict:
    """Angka-angka penting dari satu potret, untuk ditaruh di record training.

    Hanya kunci yang BENAR-BENAR terbaca yang dikembalikan: mesin tanpa GPU
    atau tanpa /proc/pressure tidak boleh menitipkan nol palsu ke record, sebab
    nol palsu dibaca orang sebagai hasil pengukuran.
    """
    b = pisah(teks)
    r: dict = {}
    if b.get("waktu"):
        r["saat_mesin"] = b["waktu"].splitlines()[0].strip()
    if b.get("boot"):
        r["boot"] = b["boot"].splitlines()[0].strip()
    if b.get("beban"):
        f = b["beban"].split()
        v = _num(f[0]) if f else None
        if v is not None:
            r["beban"] = v
    for baris in (b.get("memori") or "").splitlines():
        f = baris.split()
        if f and f[0] == "Mem:" and len(f) >= 4:
            r["ram_total_mb"] = int(_num(f[1]) or 0)
            r["ram_pakai_mb"] = int(_num(f[2]) or 0)
            # Kolom "available", bukan "free": cache yang masih bisa dilepas
            # ikut dihitung, dan itulah yang menentukan apakah proses
            # berikutnya kebagian memori atau dibunuh kernel.
            r["ram_tersedia_mb"] = int(_num(f[6] if len(f) > 6 else f[3]) or 0)
        elif f and f[0] == "Swap:" and len(f) >= 3:
            r["swap_total_mb"] = int(_num(f[1]) or 0)
            r["swap_pakai_mb"] = int(_num(f[2]) or 0)
    for baris in (b.get("penghitung") or "").splitlines():
        f = baris.split()
        if len(f) >= 2 and f[0] in ("pswpin", "pswpout", "pgmajfault", "oom_kill"):
            r[f[0]] = int(_num(f[1]) or 0)
    for nama, kunci in (("tekanan_memori", "tekanan_memori_detik"),
                        ("tekanan_io", "tekanan_io_detik")):
        for baris in (b.get(nama) or "").splitlines():
            # Baris "full" = SELURUH proses terhenti menunggu sumber daya itu.
            # total= dalam mikrodetik, kumulatif sejak boot.
            if baris.startswith("full") and "total=" in baris:
                v = _num(baris.split("total=")[1])
                if v is not None:
                    r[kunci] = round(v / 1e6, 1)
    baris_gpu = (b.get("gpu") or "").splitlines()
    if baris_gpu:
        f = [p.strip() for p in baris_gpu[0].split(",")]
        if len(f) >= 7:
            r["gpu_nama"] = f[1]
            r["gpu_jumlah"] = len(baris_gpu)
            for i, kunci in ((2, "gpu_util"), (3, "gpu_vram_mb"),
                             (4, "gpu_vram_total_mb"), (5, "gpu_suhu"),
                             (6, "gpu_watt")):
                v = _num(f[i])
                if v is not None:
                    r[kunci] = v
    baris_disk = (b.get("disk") or "").splitlines()
    if len(baris_disk) >= 2:
        f = baris_disk[-1].split()
        if len(f) >= 5:
            r["disk_sisa"] = f[3]
            r["disk_pakai"] = f[4]
    if b.get("proses"):
        f = b["proses"].split()
        if len(f) >= 5:
            r["proses_hidup_sejak"] = f[1]
            r["proses_rss_mb"] = round((_num(f[2]) or 0) / 1024, 1)
            r["proses_cpu"] = _num(f[3])
            # D = uninterruptible sleep, yakni terhenti menunggu I/O. Inilah
            # yang membedakan "sedang melambat" dari "sedang menunggu disk".
            r["proses_keadaan"] = f[4]
    return r


# Arah "lebih buruk" per kunci. Penghitung kumulatif (oom_kill, pswpout,
# pgmajfault, tekanan) selalu naik, jadi maksimumnya = nilai terakhir; yang
# berguna dari situ bukan angkanya melainkan STEMPEL WAKTUNYA.
_MIN = ("ram_tersedia_mb", "disk_lokal_sisa_gb")
_MAX = ("beban", "swap_pakai_mb", "gpu_vram_mb", "gpu_suhu", "gpu_watt",
        "proses_rss_mb", "proses_cpu", "oom_kill", "pswpin", "pswpout",
        "pgmajfault", "tekanan_memori_detik", "tekanan_io_detik")


def ekstrem(lama: dict | None, baru: dict, saat: str) -> dict:
    """Nilai paling buruk yang PERNAH terlihat, lengkap dengan kapan.

    Sampel per jam bisa saja melewatkan puncaknya, tapi "RAM tersedia pernah
    menyentuh 180 MB pada 05:42" adalah kalimat yang bisa ditindaklanjuti,
    sedangkan "RAM tersedia sekarang 28 GB" (dibaca sesudah mesinnya pulih)
    tidak mengatakan apa-apa tentang saat kejadian.
    """
    hasil = dict(lama or {})
    for kunci in _MIN + _MAX:
        n = baru.get(kunci)
        if not isinstance(n, (int, float)) or isinstance(n, bool):
            continue
        p = hasil.get(kunci)
        if not isinstance(p, dict) or "nilai" not in p:
            hasil[kunci] = {"nilai": n, "saat": saat}
            continue
        buruk = n < p["nilai"] if kunci in _MIN else n > p["nilai"]
        if buruk:
            hasil[kunci] = {"nilai": n, "saat": saat}
    return hasil


def saatnya(sejak: float, epoch_baru: bool) -> bool:
    """Boleh mengambil sampel berikutnya sekarang?

    `sejak` = detik sejak sampel terakhir. Lantai SEHAT_JEDA_MIN berlaku untuk
    SEMUA pemicu, termasuk epoch baru: dataset kecil bisa menuntaskan satu
    epoch dalam hitungan detik, dan 400 epoch pendek berarti 400 pemeriksaan ke
    mesin yang sedang training kalau pemicu epoch dibiarkan tanpa lantai.
    """
    if sejak < SEHAT_JEDA_MIN:
        return False
    return epoch_baru or sejak >= SEHAT_MENIT * 60


# ------------------------------------------------------------- log kernel
def jejak_kernel(jalan: Pelari) -> str:
    """Bukti OOM dari log kernel -- atau pengakuan bahwa ia tak terbaca.

    Bagian ini ada justru karena kekeliruan yang sudah pernah terjadi saat
    membedah v17: `journalctl | grep oom` tidak memberi satu baris pun, dan itu
    sempat dilaporkan sebagai "tidak ada OOM", padahal akun yang menjalankannya
    memang tak pernah boleh melihat pesan kernel. Kosong karena tak ada dan
    kosong karena tak boleh dibaca adalah dua hal yang sangat berbeda, dan
    hanya satu dari keduanya yang membebaskan OOM dari kecurigaan. Maka di sini
    izinnya ikut direkam, dan kalau log kernelnya memang tertutup, kalimat itu
    yang tertulis -- bukan kesimpulan.
    """
    perintah_k = _rangkai([
        ("dmesg", "dmesg -T | tail -n 40"),
        ("journal", "journalctl -k --since '-6 hours' --no-pager "
                    "| grep -iE 'out of memory|oom-kill|killed process' "
                    "| tail -n 20"),
        ("dmesg_restrict", "cat /proc/sys/kernel/dmesg_restrict"),
    ])
    ok, out = jalan(perintah_k)
    if not ok:
        return "(mesin tak terjangkau saat log kernel dibaca)"
    b = pisah(out)
    if not (b.get("dmesg") or b.get("journal")):
        return ("CATATAN: log kernel TIDAK TERBACA dari akun ini"
                + (" (dmesg_restrict=1)" if b.get("dmesg_restrict") == "1" else "")
                + ". Bagian yang kosong di bawah BUKAN bukti tidak ada OOM.\n"
                + out)
    return out


# --------------------------------------------------------------- menulis
_kunci_tulis = threading.Lock()


def tulis(dl: Path, sebab: str, teks: str, tambahan: str = "",
          mesin: str = "") -> str:
    """Tambahkan satu blok ke .latih/L<n>/sehat.log. Mengembalikan stempelnya.

    MENUMPUK, tak pernah menimpa: satu sampel tidak berguna, yang menjawab
    pertanyaan adalah selisih antara dua sampel berstempel waktu.
    """
    saat = sekarang()
    kepala = f"===== {saat} · {sebab}" + (f" · {mesin}" if mesin else "") + " ====="
    blok = (kepala + "\n"
            + (teks.strip() or "(mesin tidak menjawab permintaan potret)")
            + "\n" + (tambahan or "") + "\n")
    # Dikunci: pemantau berkala (thread) dan callback epoch bisa menulis pada
    # saat yang sama, dan blok yang saling menyisip tak bisa dibaca lagi.
    with _kunci_tulis:
        try:
            dl.mkdir(parents=True, exist_ok=True)
            with (dl / "sehat.log").open("a", encoding="utf-8") as f:
                f.write(blok)
        except OSError:
            pass
    return saat


def rekam(jalan: Pelari, dl: Path, ds, nomor: int, sebab: str,
          eks: dict | None, *, akar: str = ".", pid_file: str = "",
          pid: int = 0, kernel: bool = False, mesin: str = "",
          perbarui=None) -> dict:
    """Potret satu sampel -> sehat.log + record. TAK PERNAH melempar.

    Pemantauan tidak boleh pernah menjadi sebab kegagalan training yang
    dipantaunya: seluruh badan fungsi ini ada di dalam satu try, dan nilai
    baliknya tetap ekstrem yang lama kalau apa pun di dalamnya gagal.
    """
    try:
        cmd = (perintah_pid(akar, pid) if pid
               else perintah(akar, pid_file=pid_file))
        ok, out = jalan(cmd)
        teks = out if ok else ""
        r = ringkas(teks)
        # Sisa disk MESIN INI ikut direkam walau yang diperiksa mesin lain:
        # bobot ditarik ke sini tiap poll, dan disk lokal yang penuh
        # menggagalkan run yang mesin trainingnya sehat walafiat.
        try:
            r["disk_lokal_sisa_gb"] = round(shutil.disk_usage(dl).free / 2 ** 30, 1)
        except OSError:
            pass
        tambahan = f"## disk_lokal\nsisa: {r.get('disk_lokal_sisa_gb')} GiB\n"
        if kernel:
            tambahan += "## kernel\n" + jejak_kernel(jalan) + "\n"
        saat = tulis(dl, sebab, teks, tambahan, mesin)
        r["saat"] = saat
        r["sebab"] = sebab
        if mesin:
            r["mesin"] = mesin
        if not ok:
            r["terjangkau"] = False
        baru = ekstrem(eks, r, saat)
        try:
            (perbarui or latih.perbarui)(ds, nomor, sehat=r, sehat_ekstrem=baru)
        except Exception:                                # noqa: BLE001
            pass
        return baru
    except Exception:                                    # noqa: BLE001
        return dict(eks or {})


def mulai_pemantau(potret: Callable[[str], None],
                   jeda: float | None = None) -> Callable[[], None]:
    """Potret BERKALA di thread latar; mengembalikan fungsi penghentinya.

    KENAPA BUKAN CUKUP CALLBACK EPOCH

    Satu epoch bisa berjam-jam, dan selama itu tak satu pun callback epoch
    dipanggil: epoch pertama coca-cola v2 memakan 2,3 jam (16.543 batch), dan
    satu epoch SlowFast 7.013 langkah pada batch 2 lebih lama lagi. Padahal
    justru babak itulah yang paling rawan -- dataset di-cache, worker
    dataloader bercabang, memori menanjak -- dan dari layar ia tak bisa
    dibedakan dari training yang menggantung.

    Thread ini tidak bergantung pada framework apa pun, jadi ia tetap merekam
    saat dataset dipindai, saat validasi berjalan, dan saat trainingnya diam
    tanpa kabar. Ia daemon: proses tak akan tertahan olehnya saat keluar.
    """
    stop = threading.Event()
    jeda = float(jeda or SEHAT_MENIT * 60)

    def _putar() -> None:
        akhir = time.monotonic() + jeda
        while not stop.wait(2.0):
            if time.monotonic() >= akhir:
                try:
                    potret("berkala")
                except Exception:                        # noqa: BLE001
                    pass                                 # tak boleh menjatuhkan training
                akhir = time.monotonic() + jeda

    threading.Thread(target=_putar, daemon=True,
                     name="potret-sehat").start()
    return stop.set
