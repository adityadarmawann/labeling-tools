"""
Nama berkas untuk bobot yang diunduh.

MASALAHNYA. Unduhan dulu bernama `L4-last.pt`. Begitu ada beberapa training
berjalan di tiga tempat (GPU server ini, clvision lewat SSH, Kaggle), berkas
di folder Unduhan tidak bisa dibedakan lagi: dari projek mana, epoch ke
berapa, dan apakah ia hasil akhir atau potret di tengah jalan.

BENTUKNYA

    last_{tempat}_{nama}_epoch-ke-{N}-dari-{target}-berjalan.pt
    best_{tempat}_{nama}_epoch-ke-{B}-dari-{N}-berjalan.pt

Angka sesudah "dari" berbeda artinya, dan itu disengaja:

    last  -> dari TARGET yang diminta. Menjawab "sudah sejauh apa".
    best  -> dari N yang SUDAH berjalan. Menjawab "yang terbaik sejauh ini
             ditemukan di epoch mana".

Akhiran `-berjalan` menandai potret di tengah jalan, supaya bobot sementara
tidak tertukar dengan hasil akhir berbulan-bulan kemudian.

DARI MANA NOMOR EPOCHNYA. ANNOTATE tidak menyimpan "epoch terbaik" di mana
pun; Ultralytics menulis best.pt diam-diam tiap kali fitness membaik. Tetapi
riwayatnya ada di results.csv, jadi nomornya dihitung ulang dari sana dengan
rumus fitness Ultralytics. Rumus itu MILIK mereka dan disalin sadar ke sini:
kalau suatu saat diubah, nomor di nama berkas ikut meleset tanpa ada yang
tahu. Risiko itu diterima sengaja dan dicatat, supaya orang berikutnya tidak
perlu menebak dari mana angkanya datang.
"""
from __future__ import annotations

import csv
import re
import socket
from pathlib import Path

# DetMetrics.fitness = (mean_results * [0, 0, 0.1, 0.9]).sum(), yaitu
# 0,1 x mAP50 + 0,9 x mAP50-95. SegmentMetrics menjumlahkan fitness kotak dan
# mask; PoseMetrics kotak dan pose. Di results.csv tiap kelompok ditandai
# akhiran kolom: (B) kotak, (M) mask, (P) pose.
BOBOT_MAP50 = 0.1
BOBOT_MAP5095 = 0.9


def _slug(t: str, maks: int = 48) -> str:
    """Aman dipakai sebagai nama berkas di Windows maupun Linux."""
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", str(t or "").strip())
    s = re.sub(r"-{2,}", "-", s).strip("-._")
    return s[:maks] or "tanpa-nama"


def _angka(x, bawaan: int = 0) -> int:
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return bawaan


def tempat_training(isi: dict, settings=None) -> str:
    """Di mesin mana training ini berjalan.

    Bukan sekadar nama backend: yang berguna di nama berkas adalah MESINNYA,
    sebab "lokal" tidak berarti apa-apa begitu berkasnya pindah ke komputer
    lain.
    """
    isi = isi or {}
    backend = str(isi.get("backend") or "lokal").lower()
    if backend == "kaggle":
        akun = str((isi.get("kaggle") or {}).get("akun") or "")
        return _slug(f"kaggle-{akun}" if akun else "kaggle", 32)
    if backend == "server":
        host = str((isi.get("remote_run") or {}).get("host") or "")
        if "@" in host:
            return _slug(host.split("@", 1)[0], 32)
        return _slug(getattr(settings, "remote_nama", "") or "server", 32)
    try:
        return _slug(socket.gethostname().split(".")[0], 32)
    except OSError:                                      # pragma: no cover
        return "lokal"


def baris_hasil(dl) -> list[dict]:
    """Isi results.csv sebagai daftar baris. Kosong kalau tak terbaca."""
    try:
        with (Path(dl) / "results.csv").open(encoding="utf-8") as f:
            return [{(k or "").strip(): v for k, v in r.items()}
                    for r in csv.DictReader(f)]
    except (OSError, csv.Error):
        return []


def epoch_terakhir(dl, isi: dict | None = None) -> int:
    """Berapa epoch yang SUDAH selesai, dalam hitungan yang dilihat orang.

    Untuk Kaggle dipakai angka kumulatif dari rekaman, bukan jumlah baris
    results.csv: tiap leg memulai penomoran epoch dari 1 lagi, jadi
    results.csv hanya memuat leg TERAKHIR.
    """
    kumulatif = _angka(((isi or {}).get("kaggle") or {}).get("epochs_done"))
    return kumulatif if kumulatif > 0 else len(baris_hasil(dl))


def epoch_terbaik(dl, isi: dict | None = None) -> int:
    """Epoch yang menghasilkan best.pt, 0 kalau results.csv kosong.

    Untuk Kaggle berleg banyak, nomor di results.csv adalah nomor DI DALAM leg
    terakhir. Ia digeser ke hitungan kumulatif supaya sama dengan angka yang
    dilihat orang di layar: epoch sebelum leg ini = epochs_done dikurangi
    jumlah baris leg ini.
    """
    baris = baris_hasil(dl)
    if not baris:
        return 0
    kolom = list(baris[0])
    m50 = [k for k in kolom if "mAP50(" in k]
    m95 = [k for k in kolom if "mAP50-95(" in k]

    if m50 and m95:
        def nilai(r: dict) -> float:
            total = 0.0
            for k in m50:
                total += BOBOT_MAP50 * float(r.get(k) or 0.0)
            for k in m95:
                total += BOBOT_MAP5095 * float(r.get(k) or 0.0)
            return total
        try:
            i = max(range(len(baris)), key=lambda j: nilai(baris[j]))
        except (TypeError, ValueError):
            i = len(baris) - 1
    else:
        # Tanpa kolom mAP (mis. results.csv terpotong) nomor terbaiknya tak
        # bisa dibedakan dari yang terakhir; itu jawaban terdekat yang masih
        # berdasar data, bukan karangan.
        i = len(baris) - 1

    dalam_leg = _angka(baris[i].get("epoch"), i + 1)
    kumulatif = _angka(((isi or {}).get("kaggle") or {}).get("epochs_done"))
    sebelum_leg = max(0, kumulatif - len(baris)) if kumulatif else 0
    return sebelum_leg + dalam_leg


def nama_unduhan(isi: dict, jenis: str, nomor: int, dl, settings=None) -> str:
    """Nama berkas untuk unduhan bobot. Lihat catatan di kepala modul."""
    jenis = "best" if str(jenis).lower() == "best" else "last"
    isi = isi or {}
    nama = "_".join([jenis, tempat_training(isi, settings),
                     _slug(isi.get("nama") or f"L{nomor}")])

    target = _angka((isi.get("par") or {}).get("epochs"))
    sudah = epoch_terakhir(dl, isi)
    ini, dari = ((epoch_terbaik(dl, isi), sudah) if jenis == "best"
                 else (sudah, target))

    ekor: list[str] = []
    if ini:
        ekor.append(f"epoch-ke-{ini}")
        if dari:
            ekor.append(f"dari-{dari}")
    elif target:
        # Belum ada satu epoch pun (mis. kernel Kaggle masih mengantre).
        ekor.append(f"target-{target}-epoch")
    if str(isi.get("keadaan") or "") in ("jalan", "antre"):
        ekor.append("berjalan")

    return nama + ("_" + "-".join(ekor) if ekor else "") + ".pt"
