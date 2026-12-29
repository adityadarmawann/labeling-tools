"""
Pembangkit versi dataset: menjalankan resep preprocessing + augmentasi pada
seluruh isi dataset, menulis hasilnya, dan melaporkan kemajuannya.

Perbedaan mendasar dari aug-bal-v14.py, dan semuanya disengaja:

  1. v14 MENIMPA gambar dan label sumbernya di tempat (f:1153-1155). Di sini
     sumber tidak pernah disentuh sama sekali; seluruh hasil ditulis ke
     `<projek>/.versi/vN/`. Itu yang membuat sebuah versi bisa dibuang tanpa
     menyisakan kerusakan, dan membuat dua versi bisa hidup berdampingan.

  2. v14 melacak asal-usul berkas lewat substring nama (`_aug`, `_bal`, `_p5`,
     …), sehingga gambar pemakai yang kebetulan bernama `foto_p5.jpg` salah
     diklasifikasi. Di sini asal-usul dicatat di MANIFES.json.

  3. v14 memanggil np.random.seed di tingkat modul (f:579-580), yang mengubah
     RNG SELURUH proses. Di server itu berarti dua pekerjaan paralel saling
     merusak. Di sini setiap pekerjaan memegang Random-nya sendiri.

  4. v14 hanya menyentuh `train/`. Di sini preprocessing berlaku ke train,
     valid, dan test; augmentasi hanya ke train.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import threading
import time
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from ..log import catat
from . import (export, olah, olah_gpu, scanner, tag, tugas, mode_warna,
               warna_gerbang)
from ..env import env

log = catat("labelapp.buatversi")

MUTU_JPEG = 92

# Luas ternormalkan terkecil yang masih masuk katalog fase skala
# (MIN_OBJ_AREA_ABS v14 f:1504). Diberi nama supaya bisa dirujuk, bukan
# tertanam sebagai 0.004 di tengah pengulangan.
#
# DIUKUR dan BUKAN sebab: pernah diduga ambang inilah yang membuat perkiraan
# fase skala melampaui kenyataan 78,9% pada versi logo coca-cola. Bukan.
# Yang lolos ambang ini 20.908 dari 20.909 gambar train berobjek, jadi
# selisihnya nol. Sebab yang sebenarnya penjaga keterbacaan di dalam
# _varian_skala, yang menolak sekitar 44% sapuan pada objek sekecil logo.
MIN_LUAS_SKALA = 0.004
SPLIT = ("train", "valid", "test")

# Fase dan bobotnya pada bilah kemajuan. Angkanya perkiraan porsi waktu, dan
# hanya dipakai supaya bilahnya tidak melompat — bukan janji.
FASE = [
    ("pra",   "Preprocessing"),
    ("aug",   "Augmentasi"),
    ("crop",  "Crop & zoom"),
    ("skala", "Menyeimbangkan ukuran objek"),
    ("kelas", "Menyeimbangkan jumlah kelas"),
    ("neg",   "Memulihkan porsi sampel negatif"),
    ("warnaneg", "Contoh warna-salah (gerbang warna)"),
    ("lateval", "Latar ruang detektor untuk valid/test"),
    ("tutup", "Menulis manifes"),
]

# ------------------------------------------------------------------ kemajuan
# Pola yang sama dengan split.py dan impor.py: dict modul berkunci akun,
# dilindungi lock. Hilang kalau proses mati, dan itu memang yang diinginkan —
# tidak ada yang tertinggal untuk dibersihkan.
_maju: dict[str, dict] = {}
_kunci = threading.Lock()


def catat_maju(kunci: str, **nilai) -> None:
    with _kunci:
        d = _maju.setdefault(kunci, {})
        d.update(nilai)
        d["saat"] = time.time()


def kemajuan(kunci: str) -> dict:
    with _kunci:
        return dict(_maju.get(kunci) or {})


def bersihkan_maju(kunci: str) -> None:
    with _kunci:
        _maju.pop(kunci, None)


def mulai_sekali(kunci: str) -> bool:
    """Tandai akun ini mulai membangun versi, kalau belum ada yang berjalan.

    Memeriksa dan menandai dalam SATU langkah berkunci. Penjaga yang memeriksa
    dulu lalu menandai 30 detik kemudian -- sesudah memuat bahan, membelah, dan
    menghitung ringkasan -- tidak menjaga apa pun: enam klik yang datang dalam
    rentang itu lolos semua, karena saat masing-masing memeriksa, belum ada yang
    sempat menandai. Itu yang terjadi pada versi v1 projek coca-cola: tiga
    pekerjaan berjalan serentak ke folder yang sama dan saling menghapus
    hasilnya.

    False artinya sudah ada yang berjalan untuk akun ini, jadi permintaannya
    ditolak seketika. Keadaan lama (selesai/galat dari pembuatan sebelumnya)
    ditimpa, bukan disatukan: sisa `selesai=True` membuat panel kemajuan
    melaporkan pekerjaan baru sebagai sudah beres.
    """
    with _kunci:
        if (_maju.get(kunci) or {}).get("jalan"):
            return False
        _maju[kunci] = {"jalan": True, "persen": 0.0,
                        "fase_nama": "Menyiapkan", "saat": time.time()}
        return True


# ------------------------------------------- batas pekerjaan yang serentak
#
# KENAPA ADA. Penjaga di rute /api/versi/mulai hanya menolak pembuatan versi
# kedua DARI AKUN YANG SAMA. Lima orang yang berbeda bisa menekan "Buat"
# bersamaan, dan itu memang akan terjadi begitu alat ini dipakai satu tim.
#
# YANG DILINDUNGI BUKAN PEKERJAAN LATARNYA. Ini penting dan sempat saya kira
# sebaliknya: membatasi jumlah pekerjaan serentak TIDAK membuat pekerjaan latar
# lebih cepat selesai — justru lebih lambat, karena mesinnya jadi kurang
# terpakai. Yang dilindungi adalah orang yang sedang melabeli di depan layar.
#
# Terukur, lima pembuatan versi serentak sambil satu orang memakai pelabelan
# otomatis (klik tanpa beban apa pun: 48 ms):
#     tanpa batas : klik terburuk 137,7 ms | lima versi selesai  8,4 detik
#     dibatasi 2  : klik terburuk  52,5 ms | lima versi selesai 13,6 detik
#     dibatasi 3  : klik terburuk  54,0 ms | lima versi selesai 10,5 detik
#     dibatasi 4  : klik terburuk  56,1 ms | lima versi selesai 10,5 detik
# Tiga dipilih karena ia mengambil hampir seluruh perlindungan yang didapat
# dua, dengan ongkos pekerjaan latar yang jauh lebih kecil. Empat tidak
# menambah apa pun.
#
# Pertukarannya disengaja: pekerjaan latar selesai lebih lambat, orang yang
# menunggu di depan layar tidak merasakan apa-apa. Bagi alat pelabelan itu
# pertukaran yang benar — tidak ada yang menunggui pembuatan versi, semua
# orang menunggui kliknya sendiri.
#
# Yang dibatasi jumlah yang BERJALAN, bukan jumlah yang boleh diminta. Yang
# belum kebagian menunggu giliran dan melihat posisinya — bukan ditolak,
# karena menolak berarti orang harus menekan tombolnya lagi nanti.
SERENTAK = max(1, int(env("VERSI_SERENTAK") or 3))
_giliran = threading.Semaphore(SERENTAK)
_antre_kunci = threading.Lock()
_antre = 0


def menunggu() -> int:
    """Berapa pembuatan versi yang sedang menunggu giliran."""
    with _antre_kunci:
        return _antre


class Giliran:
    """Tahan satu tempat dari SERENTAK yang tersedia.

    Dipakai sebagai context manager di sekitar pekerjaan. Selagi menunggu,
    kemajuan akun itu diisi supaya antarmukanya bisa berkata "menunggu
    giliran" alih-alih diam tanpa keterangan — pekerjaan yang tampak macet
    padahal sedang antre itu persis yang membuat orang menekan tombolnya
    berkali-kali.
    """

    def __init__(self, kunci: str):
        self.kunci = kunci

    def __enter__(self):
        global _antre
        if _giliran.acquire(blocking=False):
            return self
        with _antre_kunci:
            _antre += 1
        try:
            catat_maju(self.kunci, jalan=True, persen=0.0,
                       fase_nama="Menunggu giliran",
                       antre=menunggu())
            _giliran.acquire()
        finally:
            with _antre_kunci:
                _antre -= 1
        catat_maju(self.kunci, fase_nama="Menyiapkan", antre=0)
        return self

    def __exit__(self, *a):
        _giliran.release()
        return False


# ------------------------------------------------------- batas jumlah utas
#
# cv2 dan torch masing-masing mengambil sebanyak-banyaknya utas kalau tidak
# dibatasi, dan keduanya tidak tahu satu sama lain. Tiga pembuatan versi
# serentak dengan bawaan cv2 berarti 3 x 12 = 36 utas di 12 inti; waktunya
# habis berpindah konteks dan cache tiap inti saling dibuang.
#
# Tidak seperti batas serentak di atas, batas utas ini menolong DUA-DUANYA.
# Terukur, tiga pekerjaan serentak sambil ada yang melabeli:
#     bawaan cv2 (12 utas) : klik terburuk 105,6 ms | lima versi 11,93 detik
#     dibatasi 3 utas      : klik terburuk  56,5 ms | lima versi 10,18 detik
# Membuang utas yang berlebih justru mempercepat pekerjaannya sendiri.
#
# Batasnya diturunkan dari SERENTAK supaya keduanya tidak bisa berselisih:
# tiap pekerjaan mendapat jatah inti, dan satu inti disisakan untuk melayani
# permintaan web serta pelabelan otomatis yang sedang berlangsung — itu yang
# ditunggu orang di depan layar, dan tidak boleh kalah oleh pekerjaan latar.
def batasi_utas() -> dict:
    """Pasang batas utas untuk proses ini. Kembalikan yang dipasang."""
    inti = os.cpu_count() or 4
    jatah = max(1, (inti - 1) // SERENTAK)
    minta = env("UTAS")
    if minta:
        jatah = max(1, int(minta))
    try:
        cv2.setNumThreads(jatah)
    except Exception:                            # noqa: BLE001
        pass
    try:
        import torch
        torch.set_num_threads(jatah)
    except Exception:                            # noqa: BLE001
        pass
    return {"inti": inti, "serentak": SERENTAK, "utas_per_pekerjaan": jatah}


class Dibatalkan(Exception):
    """Dilempar dari dalam pekerjaan saat pemakai menekan Hentikan."""


# ------------------------------------------------------------------- berkas
def dir_versi(ds: Path, nomor: int) -> Path:
    return Path(ds) / ".versi" / f"v{nomor}"


def ukuran_versi(ds: Path, nomor: int) -> int:
    d = dir_versi(ds, nomor)
    if not d.exists():
        return 0
    total = 0
    for p in d.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def buang_hasil(ds: Path, nomor: int) -> None:
    shutil.rmtree(dir_versi(ds, nomor), ignore_errors=True)


# ------------------------------------------------- memesan nomor versi
#
# KENAPA PERLU DIPESAN
#
# `versi.nomor_berikut` membaca .versi/v*.json, dan vN.json baru ditulis
# SESUDAH pekerjaannya selesai -- setengah jam kemudian pada dataset puluhan
# ribu gambar. Selama setengah jam itu nomor yang sama masih tampak kosong,
# jadi dua pekerjaan yang dimulai berdekatan sama-sama mendapat nomor 1 dan
# sama-sama menulis ke .versi/v1. Lebih buruk lagi, tiap pekerjaan membuka
# `jalankan` dengan buang_hasil: yang belakangan menghapus hasil yang sedang
# ditulis yang terdahulu.
#
# Terbukti di projek coca-cola: tiga pekerjaan selesai dalam 4 detik, folder
# v1 kehilangan data.yaml, dan jumlah gambar train (37.749) tidak cocok dengan
# jumlah labelnya (37.771) -- sisa dari penghapusan di tengah penulisan. Tanpa
# data.yaml, halaman Training tidak menganggap versinya siap dan panel detail
# tidak punya contoh gambar untuk ditampilkan.
#
# Pemesanan menutupnya: nomornya dipilih DAN foldernya dibuat dalam satu
# langkah yang tak bisa disela. mkdir(exist_ok=False) bersifat atomik di
# berkas, jadi penjagaannya tetap berlaku walau nanti servernya dijalankan
# dengan lebih dari satu proses.
_kunci_pesan = threading.Lock()
_dipesan: set[tuple[str, int]] = set()


def pesan_nomor(ds: Path, mulai: int) -> int:
    """Pesan nomor versi yang belum terpakai dan kunci foldernya sekaligus.

    `mulai` biasanya versi.nomor_berikut(ds). Kalau nomor itu sudah dipesan
    pekerjaan lain yang masih berjalan, nomor berikutnya yang dipakai -- bukan
    menolak, karena dua orang yang membangun versi di projek yang sama pada
    waktu yang sama memang boleh, asal masing-masing dapat nomornya sendiri.
    """
    ds = Path(ds)
    with _kunci_pesan:
        n = max(1, int(mulai or 1))
        for _ in range(1000):
            kunci = (str(ds), n)
            if kunci in _dipesan or (ds / ".versi" / f"v{n}.json").exists():
                n += 1
                continue
            d = dir_versi(ds, n)
            # Folder tanpa vN.json berarti sisa pekerjaan yang mati (server
            # direstart di tengah jalan). Boleh dipakai ulang; kalau tidak,
            # nomornya hangus selamanya dan sampahnya menetap di disk.
            shutil.rmtree(d, ignore_errors=True)
            try:
                d.mkdir(parents=True, exist_ok=False)
            except FileExistsError:
                n += 1
                continue
            _dipesan.add(kunci)
            return n
    raise RuntimeError("tidak ada nomor versi yang bisa dipesan")


def lepas_nomor(ds: Path, nomor: int) -> None:
    """Lepaskan pesanan. Wajib dipanggil pada SEMUA jalan keluar pekerjaan."""
    with _kunci_pesan:
        _dipesan.discard((str(Path(ds)), nomor))


def _tulis(dirv: Path, split: str, nama: str, img, label, segmentasi: bool) -> None:
    ip = dirv / split / "images" / f"{nama}.jpg"
    ip.parent.mkdir(parents=True, exist_ok=True)
    # Encode kena SETIAP gambar keluaran, jadi untung 8,3x di sini terkali
    # jumlah berkas -- termasuk berkas yang tidak diaugmentasi sama sekali.
    # Kalau GPU tidak tersedia atau gagal, cv2 mengambil alih tanpa suara.
    if not olah_gpu.simpan_jpeg(ip, img, MUTU_JPEG):
        cv2.imwrite(str(ip), img, [int(cv2.IMWRITE_JPEG_QUALITY), MUTU_JPEG])
    olah.tulis_label(dirv / split / "labels" / f"{nama}.txt", label, segmentasi)


def _baca_item(it: dict, kode: int = 1):
    """
    Satu item hasil pindai -> (img BGR MENTAH, label ternormalkan di ruang
    mentah yang sama).

    Bentuk `shape` aplikasi ini (pts piksel) diubah ke poligon ternormalkan,
    yaitu bentuk yang dipakai seluruh mesin olah.

    Pikselnya dibaca APA ADANYA. Dulu di sini cv2.imread menegakkan gambar
    ber-EXIF diam-diam, dan akibatnya saklar Auto-Orient tidak pernah
    menentukan apa pun: menyalakan atau mematikannya menghasilkan berkas yang
    sama persis. Sekarang yang menegakkan adalah langkah Auto-Orient sendiri.

    `pts` yang disimpan aplikasi ini berada di ruang TAMPIL — itulah yang
    dilihat orang di kanvas saat melabeli — jadi ia dinormalkan memakai ukuran
    TAMPIL lalu dibawa ke ruang mentah lewat kebalikan kodenya. Dengan begitu
    gambar dan labelnya berangkat dari ruang yang sama, apa pun pilihan
    saklarnya nanti.
    """
    img = cv2.imread(str(it["img"]),
                     cv2.IMREAD_IGNORE_ORIENTATION | cv2.IMREAD_COLOR)
    if img is None:
        return None, None
    h, w = img.shape[:2]
    if kode in (5, 6, 7, 8):        # tampil = sisi mentah yang tertukar
        h, w = w, h
    label = []
    for s in it.get("shapes") or []:
        if s.get("label") is None:
            continue
        pts = s.get("pts")
        if pts is None or len(pts) < 2:
            continue
        koor = []
        for x, y in np.asarray(pts, dtype=np.float64):
            koor.extend((float(x) / w, float(y) / h))
        if len(koor) == 4:              # garis/2 titik -> kotak pembungkus
            x1, y1, x2, y2 = koor
            koor = [x1, y1, x2, y1, x2, y2, x1, y2]
        if len(koor) >= 6:
            if kode != 1:
                koor = olah.putar_exif_titik(koor, olah.INVERS_EXIF[kode])
            label.append((s["label"], koor))
    return img, label


def rencana_kelas(names: dict, n_kelas: int, resep: dict):
    """
    (peta indeks -> indeks yang sudah dipadatkan, daftar nama akhir).

    Petanya None kalau tidak ada yang perlu dipadatkan, supaya jalur biasa
    — yang tidak memakai Modify Classes sama sekali — tidak membayar apa pun.
    Kuncinya indeks SESUDAH penggabungan, karena itulah yang ditulis
    _pra_ubah_kelas ke label.

    n_kelas sendiri sengaja TIDAK ikut mengecil: periksa_label berjalan lebih
    dulu dan memakainya untuk membuang kelas di luar jangkauan, jadi
    mengecilkannya di sini akan membuang label yang justru mau digabung.

    Fungsi murni supaya jalur build (Pekerjaan._rencana_kelas) dan jalur split
    (saring_untuk_split) memakai aturan yang SAMA PERSIS, tanpa salinan logika.
    """
    if not names:
        return None, []
    uk = ((resep.get("pra") or {}).get("ubah_kelas") or {})
    ganti, peta = {}, {}
    if uk.get("aktif"):
        for k, v in (uk.get("nama") or {}).items():
            teks = str(v).strip()
            if teks:
                try:
                    ganti[int(k)] = teks
                except (TypeError, ValueError):
                    pass
        for k, v in (uk.get("peta") or {}).items():
            try:
                peta[int(k)] = None if v is None else int(v)
            except (TypeError, ValueError):
                pass
    bertahan = set()
    for i in range(n_kelas):
        t = peta.get(i, i)
        if t is not None:
            bertahan.add(t)
    bertahan = sorted(bertahan)
    # Indeks yang bertahan dipadatkan DENGAN menggabungkan yang berakhir
    # bernama sama. Mengganti nama beberapa kelas menjadi satu nama = minta
    # penggabungan: memetakan empat varian "tetra-ff-*" ke "tetra-ff" berarti
    # SATU kelas tetra-ff, bukan empat kelas bernama sama yang memecah data
    # latihnya dan membuat data.yaml mengumumkan nama rangkap.
    # (perkirakan() sudah menjumlah per nama; ini menyamakan jalur build.)
    nama_ke_baru: dict[str, int] = {}
    nama: list[str] = []
    padat: dict[int, int] = {}
    for t in bertahan:
        n = ganti.get(t, names.get(t, str(t)))
        if n not in nama_ke_baru:
            nama_ke_baru[n] = len(nama)
            nama.append(n)
        padat[t] = nama_ke_baru[n]
    if padat == {i: i for i in range(n_kelas)}:
        return None, nama
    return padat, nama


def saring_untuk_split(items: list[dict], names: dict, resep: dict) -> list[dict]:
    """
    items dengan shapes HANYA kelas yang akan BERTAHAN sesudah Modify Classes.

    Dipakai SEBELUM export.bagi_split di jalur build. Tanpa ini, gambar yang
    semua objeknya akan dibuang (mis. gambar non-ff yang dijadikan latar) masih
    terlihat "positif" saat dibelah, merebut jatah valid/test, lalu dikosongkan
    saat kelas dibuang -> valid/test tanpa objek -> mAP 0. Juga kenapa "split
    anti-bocor" meleset: ia menghitung isi dataset MENTAH, tidak tahu Tahap 2.

    Dengan menyaring di sini, gambar yang bakal kosong menjadi NEGATIF di mata
    bagi_split (yang memaksa negatif ke train lebih dulu), sementara positif
    yang sebenarnya terbagi 80/10/10. idx dan padat dihitung dengan jalan yang
    SAMA PERSIS dengan Pekerjaan (export.peta_kelas + rencana_kelas), jadi
    "bertahan" di sini identik dengan yang ditulis build.
    """
    idx = export.peta_kelas(items, names)             # nama -> indeks
    padat, _ = rencana_kelas({i: n for n, i in idx.items()}, len(idx), resep)
    if padat is None:
        return items                                  # tak ada Modify Classes
    def hidup(label) -> bool:
        ci = idx.get(label)
        if ci is None and isinstance(label, int):
            ci = label
        return ci is not None and ci in padat
    keluar = []
    for it in items:
        sh = it.get("shapes") or []
        tetap = [s for s in sh if hidup(s.get("label"))]
        keluar.append(it if len(tetap) == len(sh) else {**it, "shapes": tetap})
    return keluar


# ============================================================ pekerjaan utama
class Pekerjaan:
    """
    Satu pembuatan versi. Seluruh keadaan dipegang instance ini — tidak ada
    global yang dimutasi, jadi dua pekerjaan boleh berjalan bersamaan tanpa
    saling merusak keacakannya.
    """

    def __init__(self, ds: Path, nomor: int, items: list[dict], names: dict,
                 resep: dict, peta_split: dict, *, kunci: str, seed: int = 42,
                 batal=None, jenis: str = "", pemilik: str = "",
                 skeleton: dict | None = None, dipesan: bool = False):
        self.ds = Path(ds)
        self.nomor = nomor
        # dipesan=True berarti foldernya sudah dibuat pesan_nomor dan dijamin
        # kosong serta hanya milik pekerjaan ini, jadi jalankan() TIDAK boleh
        # menghapusnya lebih dulu. Bawaannya False supaya pemanggil lain (uji,
        # skrip) tetap berperilaku seperti sebelumnya.
        self.dipesan = bool(dipesan)
        self.items = items
        self.names = names or {}
        self.resep = resep or {}
        self.peta = peta_split or {}
        self.kunci = kunci
        self.pemilik = pemilik
        self.rng = random.Random(seed)
        self.np_rng = np.random.default_rng(seed)
        # Pelat bawaan DITAMBAH pelat ruang detektor milik projek ini. Dibaca
        # SEKALI di sini, bukan pada tiap gambar: satu versi bisa menempel
        # puluhan ribu kali, dan membaca ulang folder tiap kali berarti puluhan
        # ribu pembacaan disk untuk isi yang tidak berubah selama versi jalan.
        # Pelat RVM bawaan HANYA untuk projek RVM. latar_bawaan default True ->
        # RVM & versi lama tak berubah; projek NON-RVM (preset Basket menyetel
        # False) tak kemasukan latar ruang RVM lewat fase crop/zoom.
        #
        # resep["latar"] adalah sakelar induknya: mati berarti TIDAK ADA pelat
        # sama sekali, bukan cuma yang bawaan. Tanpa pelat, kanvas_latar
        # memberi warna rata, jadi crop/zoom dan balans ukuran tetap jalan dan
        # bantalannya jadi polos. Bawaannya True supaya versi lama dan projek
        # RVM tidak berubah; wizard yang mematikannya untuk projek yang tidak
        # punya foto ruang detektor sendiri.
        self.latar_mati = self.resep.get("latar") is False
        self.pelat = ([] if self.latar_mati else olah.pelat_projek(
            ds, pakai_bawaan=bool(self.resep.get("latar_bawaan", True))))
        # Giliran pelat PER KELAS. Tanpa ini pelatnya dipilih acak tiap kali
        # menempel, dan kelas yang sampelnya sedikit hanya menyentuh sebagian
        # kecil pelat: terukur pada 18 pelat, kelas dengan 6 sampel cuma
        # menginjak 4 pelat sementara 14 lainnya tidak pernah. Latar yang
        # selalu sama untuk satu kelas adalah pintasan yang gampang dipelajari
        # -- "ruangan ini berarti kelas itu" -- dan itu justru bentuk kegagalan
        # yang membuat pelat latar diadakan sejak awal.
        #
        # Tiap kelas mulai dari titik yang berbeda, bukan sama-sama dari nol:
        # kalau semuanya mulai dari 0, kelas A dan kelas B selalu berbagi pelat
        # yang sama pada langkah yang sama, dan pemerataannya jadi semu.
        self._giliran: dict[int, int] = {}
        # Jalur augmentasi. Diperiksa SUNGGUHAN, bukan disimpulkan dari
        # saklarnya: saklar gpu di venv tanpa torch harus jatuh ke CPU dengan
        # alasan yang tercatat, bukan menjatuhkan versi yang sudah setengah
        # jalan. Diputuskan sekali di sini supaya satu versi tidak pernah
        # separuh dibuat di CPU dan separuhnya di GPU.
        self.pakai_gpu = olah_gpu.tersedia()
        self._par_gpu = (olah_gpu.par_gpu(self.resep, olah.katalog_json()["aug"])
                         if self.pakai_gpu else {})
        if self.pakai_gpu:
            log.info("augmentasi memakai GPU (%s), %s operasi",
                     olah_gpu.alasan(), len(self._par_gpu))
            # VRAM SAM dilepas dulu. Model SAM yang pernah naik GPU menyita
            # beberapa GB sampai dilepas, dan kartu ini 8 GB: terlihat sebagai
            # "CUDA error: out of memory" pada augmentasi, bukan pada SAM-nya,
            # sehingga sebabnya tak tampak dari pesan galatnya.
            #
            # Baru bisa dikerjakan sejak model berjalan di proses terpisah.
            # Sebelumnya melepas tidak mengembalikan apa pun (ONNX Runtime
            # menahan VRAM selama prosesnya hidup), jadi penjaga seperti ini
            # hanya akan memberi rasa aman yang palsu.
            #
            # Sesudah ini SAM masih boleh naik GPU lagi kalau ruangnya cukup;
            # yang menjaganya adalah ambang VRAM di autolabel, bukan baris ini.
            try:
                from . import autolabel
                if autolabel.bebaskan_gpu():
                    log.info("VRAM SAM dilepas untuk augmentasi GPU")
            except Exception:                              # noqa: BLE001
                log.warning("gagal melepas VRAM SAM sebelum augmentasi",
                            exc_info=True)
        self._batal = batal or (lambda: False)
        self.dirv = dir_versi(ds, nomor)
        # Format keluaran ditentukan SETELAN PROJEK (dengan tebakan mayoritas
        # sebagai bawaan), bukan `any(bentuk bukan rectangle)` seperti dulu.
        # Aturan lama itu membuat satu poligon nyasar di antara sepuluh ribu
        # kotak menulis kesepuluh ribu kotak itu sebagai poligon empat titik --
        # mask persegi yang tidak pernah digambar siapa pun. Lima bentuk
        # `point`, yang bahkan tidak punya luas, sudah cukup memicunya.
        self.jenis = (jenis or "").strip().lower()
        if self.jenis == "kerangka":
            pass                               # projek keypoint/pose
        elif self.jenis not in ("poligon", "kotak", "campuran"):
            self.jenis = scanner.terapkan_jenis(list(items), "")
        # "campuran" = untuk Mask R-CNN: tulis POLIGON untuk semua (produk pakai
        # poligon aslinya; kotak/logo jadi poligon-rektangel = kotaknya), dan
        # JANGAN buang shape kotak (bentuk_tak_sesuai hanya membuang saat jenis
        # "poligon"). Jadi satu versi membawa mask produk + kotak logo bersama,
        # yang ekspor COCO-nya menyinyalkan partial-mask ke Mask R-CNN.
        self.segmentasi = self.jenis in ("poligon", "campuran")
        # Projek pose: template skeleton (K keypoint + flip_idx). Build-nya lewat
        # jalur tersendiri (_bangun_pose) dengan augmentasi keypoint-aware.
        self.skeleton = skeleton if isinstance(skeleton, dict) else {}
        self.pose = self.jenis == "kerangka" and bool(self.skeleton.get("titik"))
        # Gambar yang memuat bentuk tak sesuai TIDAK ikut ke versi, dan
        # dikembalikan ke "Belum ditugaskan" supaya ada orang yang benar-benar
        # membetulkannya. Diisi fase_pra.
        self.dipulangkan: list[str] = []
        self.manifes: list[dict] = []
        # Indeks kelas lewat jalur yang sama dengan ekspor. Dulu dipetakan
        # langsung dari self.names, dan itu punya dua lubang: dataset labelme
        # TANPA data.yaml/classes.txt memberi names kosong, sehingga kelas_idx
        # menjawab None untuk setiap bentuk dan SELURUH objek terbuang tanpa
        # satu pun pesan — versinya jadi dataset tanpa anotasi. Lubang kedua:
        # label yang ada di anotasi tetapi tidak tercantum di data.yaml ikut
        # hilang. export.peta_kelas menutup keduanya, dan memakainya berarti
        # indeks versi selalu sama dengan indeks ekspor biasa.
        self.idx = export.peta_kelas(items, self.names)
        self.names = {i: n for n, i in self.idx.items()}
        self.n_kelas = len(self.idx)
        self._t0 = time.time()
        self._langkah_selesai = 0
        self._langkah_total = 1
        # Ukuran keluaran preprocessing, kalau Resize menyala. crop_acak wajib
        # mematuhinya; lihat _pipa().
        self._sisi = olah.ukuran_keluaran(self.resep)
        self._pipa_cache: dict[tuple[int, int], object] = {}
        # Modify Classes boleh MENGGABUNGKAN (2 -> 1) dan MEMBUANG (3 -> None).
        # Keduanya menyisakan indeks yang tidak dipakai satu label pun, dan
        # tanpa pemadatan data.yaml tetap mengumumkan nc yang lama lengkap
        # dengan nama kelas yang sudah mati.
        self._padat, self.nama_akhir = self._rencana_kelas()
        # Gerbang warna (mode `color-gated`): histogram rona per kelas dari
        # piksel objek, dikumpulkan di fase_pra dan dipakai fase_warna_negatif
        # untuk memilih warna "salah". Kosong kalau modenya bukan gerbang.
        self._par_gerbang = mode_warna.par_gerbang(self.resep)
        self._hist_hue: dict[int, np.ndarray] = {}

    def _rencana_kelas(self):
        return rencana_kelas(self.names, self.n_kelas, self.resep)

    def _pipa(self, img):
        """
        Pipeline augmentasi untuk satu gambar.

        Saat Resize menyala seluruh gambar berukuran sama, jadi cache ini
        berisi tepat satu pipeline. Saat Resize DIMATIKAN ukurannya beragam,
        dan crop_acak harus mengembalikan tiap gambar ke ukuran ASALNYA —
        kalau tidak, ia diam-diam menyeragamkan sebagian train ke 640
        sementara gambar aslinya tetap seperti apa adanya.
        """
        sisi = self._sisi or img.shape[:2]
        if sisi not in self._pipa_cache:
            # Saat jalur GPU hidup, operasi fotometrik DIMATIKAN di pipeline
            # CPU ini dan dikerjakan olah_gpu sesudahnya. Tanpa mematikannya,
            # keduanya berjalan dan gambarnya diaugmentasi dua kali.
            resep = (olah_gpu.resep_cpu_saja(self.resep) if self.pakai_gpu
                     else self.resep)
            self._pipa_cache[sisi] = olah.bangun_pipeline(resep, sisi=sisi)
        return self._pipa_cache[sisi]

    def _augmentasi(self, img, label):
        """Satu percobaan augmentasi, lewat jalur yang berlaku.

        Urutannya sama dengan jalur CPU: geometri dulu (albumentations, yang
        juga memindahkan labelnya), baru fotometrik. Membaliknya mengubah
        artinya -- derau yang ditambahkan sebelum diputar ikut diinterpolasi,
        butirannya melunak, dan ia berhenti meniru derau sensor.
        """
        hasil = olah.augmentasi_sekali(img, label, self._pipa(img), self.rng)
        if hasil is None or not self.pakai_gpu:
            return hasil
        g, l = hasil
        # Label tidak diserahkan: tidak satu pun operasi GPU menggeser piksel,
        # jadi label dari tahap geometri di atas tetap berlaku apa adanya.
        return olah_gpu.jalankan_gpu(g, self._par_gpu, self.rng), l

    # ---------------------------------------------------------- pembantu
    def cek(self):
        if self._batal():
            raise Dibatalkan()

    def maju(self, fase: str, n: int = 0, total: int = 0, **sisa):
        i = [k for k, _ in FASE].index(fase)
        dalam = (n / total) if total else 0.0
        persen = round((i + min(dalam, 1.0)) / len(FASE) * 100, 1)
        catat_maju(self.kunci, fase=fase, fase_nama=dict(FASE)[fase],
                   fase_ke=i + 1, fase_dari=len(FASE),
                   n=n, total=total, persen=persen,
                   detik=round(time.time() - self._t0, 1), **sisa)

    def kelas_idx(self, nama) -> int | None:
        if nama in self.idx:
            return self.idx[nama]
        if isinstance(nama, int):
            return nama
        return None

    def _simpan(self, split: str, nama: str, img, label, asal: str, sumber: str):
        _tulis(self.dirv, split, nama, img, label, self.segmentasi)
        self.manifes.append({"berkas": f"{split}/images/{nama}.jpg", "split": split,
                             "asal": asal, "sumber": sumber, "objek": len(label)})

    # ------------------------------------------------------------- Fase 0
    def fase_pra(self):
        """
        Preprocessing: SETIAP gambar, SEMUA split, deterministik.

        Inilah satu-satunya fase yang menyentuh valid dan test. Kalau ia tidak
        deterministik, dua versi tidak bisa dibandingkan angkanya — dan itu
        sebabnya letterbox di sini memakai warna tetap, bukan pelat acak
        seperti v14.
        """
        total = len(self.items)
        dibuang = 0
        self.asli: dict[str, list[str]] = {s: [] for s in SPLIT}
        for i, it in enumerate(self.items):
            self.cek()
            if i % 25 == 0:
                self.maju("pra", i, total, dibuang=dibuang)
            nama_berkas = it["img"].name
            # Bentuk yang tidak bisa jadi mask di dataset poligon (kotak, titik,
            # garis) TIDAK dipakai: menuliskannya sebagai poligon berarti
            # mengarang mask yang tidak pernah ada. TAPI kalau gambar yang sama
            # juga punya poligon -- satu foto sengaja dilabeli untuk DUA model,
            # mask DAN kotak -- gambarnya TETAP ikut dengan poligonnya saja;
            # kotaknya cuma diabaikan, bukan seluruh gambarnya dibuang. Dulu
            # satu kotak saja membuang seluruh gambar beserta masknya.
            #
            # Hanya gambar yang SEMUA bentuknya tak-sesuai (tak ada satu pun
            # mask) yang dikeluarkan ke kolom "Belum ditugaskan": ia tak bisa
            # menyumbang mask, dan menjadikannya negatif akan salah karena
            # objeknya memang ada, cuma dilabeli kotak. Anotasi SUMBER tak
            # tersentuh; yang berubah cuma keanggotaan versi ini.
            if scanner.bentuk_tak_sesuai(it.get("shapes") or [], self.jenis):
                sah = [s for s in (it.get("shapes") or [])
                       if (s.get("type") or s.get("shape_type") or "polygon")
                       in scanner.BENTUK_MASK_SAH]
                if not sah:
                    self.dipulangkan.append(tag.kunci_gambar(self.ds, it["img"]))
                    dibuang += 1
                    continue
                it = {**it, "shapes": sah}
            split = self.peta.get(nama_berkas) or self.peta.get(it["img"].stem) or "train"
            # Kode orientasi dibaca dari header, sama murahnya dengan dimensi.
            # Ia dibutuhkan dua kali: menempatkan label di ruang mentah, dan
            # memberi tahu Auto-Orient berapa banyak yang harus diputar.
            kode = scanner.orientasi(it["img"])
            img, label = _baca_item(it, kode)
            if img is None:
                dibuang += 1
                continue
            # label pakai nama kelas -> indeks
            num = []
            for c, poli in label:
                ci = self.kelas_idx(c)
                if ci is not None:
                    num.append((ci, poli))
            hasil = olah.terapkan_pra(img, num, self.resep, self.n_kelas, kode)
            if hasil is None:
                dibuang += 1
                continue
            img, num = hasil
            if self._padat is not None:
                num = [(self._padat[c], poli) for c, poli in num
                       if c in self._padat]
            # Gambar yang kehilangan SEMUA objeknya (kelasnya dibuang -- mis.
            # gambar non-ff yang dijadikan latar, atau kelas di luar jangkauan)
            # kini jadi sampel negatif. Negatif tidak boleh di valid/test: di
            # sana ia tak punya objek untuk diukur, jadi mAP 0. bagi_split sudah
            # memaksa negatif ke train, tapi ia memakai label MENTAH; pengosongan
            # baru ketahuan DI SINI, sesudah kelas dibuang. Arahkan ke train.
            if not num and split != "train":
                split = "train"
            stem = Path(nama_berkas).stem
            self._simpan(split, stem, img, num, "asli", nama_berkas)
            self.asli[split].append(stem)
            # Gerbang warna: ukur rona objek train per kelas dari gambar yang
            # SUDAH di-preprocess (ruang piksel yang sama dengan yang dilatih).
            if self._par_gerbang["aktif"] and split == "train" and num:
                self._kumpulkan_rona(img, num)
        if self.dipulangkan:
            try:
                tugas.keluarkan(self.ds, self.dipulangkan, self.pemilik)
            except OSError as e:
                # Gagal menulis berkas tugas tidak boleh menggagalkan versinya:
                # gambarnya sudah TIDAK ikut, dan itu bagian yang penting.
                log.warning("gagal mengembalikan %s gambar ke antrean: %s",
                            len(self.dipulangkan), e)
        self.maju("pra", total, total, dibuang=dibuang,
                  dipulangkan=len(self.dipulangkan))
        return dibuang

    # ------------------------------------------------------------- Fase 1
    def fase_aug(self):
        """
        Augmentasi dasar: hanya train, N salinan per gambar.

        Gambar tanpa objek IKUT diaugmentasi secara BAWAAN — itu sampel negatif,
        dan variasi lampu pada latar kosong justru yang mengajari model menolak
        ruang kosong. v14 melakukan hal yang sama (f:1181-1194).

        Saklar volume.aug_negatif=False mematikan itu: sampel negatif TIDAK
        digandakan (aslinya sudah di dataset, cukup 1x). Berguna saat negatifnya
        sudah banyak (mis. hasil merge dataset lain yang kelasnya dibuang jadi
        latar) sehingga augmentasi akan membuatnya membanjiri positif. Positif
        tetap diaugmentasi penuh.
        """
        vol = self.resep.get("volume") or {}
        n_salin = int(vol.get("per_gambar", 1))
        aug_neg = bool(vol.get("aug_negatif", True))
        if n_salin <= 0:
            self.maju("aug", 0, 0)
            return 0
        if not olah.ada_aug(self.resep):
            self.maju("aug", 0, 0)
            return 0
        sumber = list(self.asli["train"])
        if not aug_neg:
            sumber = [s for s in sumber
                      if olah.baca_label(self.dirv / "train" / "labels" / f"{s}.txt")]
        total = len(sumber) * n_salin
        jadi = gagal = 0
        for i, stem in enumerate(sumber):
            self.cek()
            img, label = self._muat_hasil("train", stem)
            if img is None:
                continue
            pipeline = self._pipa(img)
            for k in range(n_salin):
                if (jadi + gagal) % 25 == 0:
                    self.maju("aug", jadi + gagal, total, jadi=jadi, gagal=gagal)
                hasil = self._coba_aug(img, label, pipeline)
                if hasil is None:
                    gagal += 1
                    continue
                g, l = hasil
                self._simpan("train", f"{stem}_aug{k}", g, l, "aug", stem)
                jadi += 1
        self.maju("aug", total, total, jadi=jadi, gagal=gagal)
        return jadi

    def _coba_aug(self, img, label, pipeline):
        """Augmentasi dengan percobaan ulang, persis MAKS_ULANG_AUG v14."""
        for _ in range(olah.MAKS_ULANG_AUG):
            self.cek()
            hasil = self._augmentasi(img, label)
            if hasil is None:
                continue
            g, l = hasil
            if label and not olah.objek_terbaca(g, l):
                continue
            return g, l
        return None

    def _muat_hasil(self, split: str, stem: str):
        """Baca kembali berkas yang sudah ditulis fase sebelumnya."""
        ip = self.dirv / split / "images" / f"{stem}.jpg"
        img = cv2.imread(str(ip))
        if img is None:
            return None, None
        return img, olah.baca_label(self.dirv / split / "labels" / f"{stem}.txt")

    # ------------------------------------------------------------- Fase 5
    def _pelat_giliran(self, label) -> int | None:
        """Nomor pelat berikutnya untuk kelas yang ada di `label`.

        Kelasnya diambil yang PALING BANYAK menempati gambar ini, bukan yang
        pertama: gambar dengan satu botol besar dan satu tutup kecil pada
        dasarnya gambar botol, dan itulah kelas yang perlu diratakan.

        None kalau tidak ada pelat sama sekali; pemanggil jatuh ke acak.
        """
        if not self.pelat or not label:
            return None
        luas: dict[int, float] = {}
        for c, poli in label:
            xs = poli[0::2]
            ys = poli[1::2]
            luas[c] = luas.get(c, 0.0) + (max(xs) - min(xs)) * (max(ys) - min(ys))
        kelas = max(luas, key=luas.get)
        # Titik mulai berbeda per kelas, lalu maju satu tiap kali dipakai.
        n = self._giliran.get(kelas)
        if n is None:
            n = kelas % len(self.pelat)
        self._giliran[kelas] = n + 1
        return n

    def _tempel(self, kanvas, kecil, label_kecil, ox, oy):
        """
        Tempel `kecil` ke `kanvas` di (ox, oy) lewat masker poligon objeknya,
        bukan sebagai petak persegi.

        Petak persegi meninggalkan bingkai tajam berisi latar asal foto, dan
        model belajar mendeteksi bingkai itu, bukan objeknya. Masker dilebarkan
        lalu dikaburkan (TEMPEL_LEMBUT) supaya tepinya tidak jadi garis.
        """
        kh, kw = kecil.shape[:2]
        H, W = kanvas.shape[:2]
        if kh <= 0 or kw <= 0 or oy + kh > H or ox + kw > W:
            return kanvas
        if not label_kecil:
            kanvas[oy:oy + kh, ox:ox + kw] = kecil
            return kanvas
        m = np.zeros((kh, kw), np.uint8)
        for _c, poli in label_kecil:
            titik = np.array([[poli[i] * kw, poli[i + 1] * kh]
                              for i in range(0, len(poli), 2)], np.int32)
            if len(titik) >= 3:
                cv2.fillPoly(m, [titik], 255)
        k = olah.TEMPEL_LEMBUT * 2 + 1
        if self.pakai_gpu:
            petak = olah_gpu.tempel_gpu(kanvas, kecil, m, oy, ox, k)
            if petak is not None:
                kanvas[oy:oy + kh, ox:ox + kw] = petak
                return kanvas
        m = cv2.dilate(m, np.ones((k, k), np.uint8))
        m = cv2.GaussianBlur(m, (k, k), 0)
        a = (m.astype(np.float32) / 255.0)[:, :, None]
        petak = kanvas[oy:oy + kh, ox:ox + kw].astype(np.float32)
        kanvas[oy:oy + kh, ox:ox + kw] = (
            kecil.astype(np.float32) * a + petak * (1 - a)).astype(np.uint8)
        return kanvas

    def _potong_keras(self, img, label):
        """Potong satu sisi acak 20–45%, lalu letterbox hasilnya ke pelat RVM."""
        h, w = img.shape[:2]
        f = self.rng.uniform(0.20, 0.45)
        sisi = self.rng.choice(("kiri", "kanan", "atas", "bawah"))
        x1, y1, x2, y2 = 0, 0, w, h
        if sisi == "kiri":
            x1 = int(w * f)
        elif sisi == "kanan":
            x2 = int(w * (1 - f))
        elif sisi == "atas":
            y1 = int(h * f)
        else:
            y2 = int(h * (1 - f))
        if x2 - x1 < 32 or y2 - y1 < 32:
            return None
        potong = img[y1:y2, x1:x2]
        ph, pw = potong.shape[:2]
        S = max(h, w)
        s = min(S / pw, S / ph)
        nw, nh = int(pw * s), int(ph * s)
        kanvas = olah.kanvas_latar(S, S, self.rng, self.pelat,
                                       self._pelat_giliran(label))
        pl, pt = (S - nw) // 2, (S - nh) // 2
        kanvas[pt:pt + nh, pl:pl + nw] = cv2.resize(potong, (nw, nh),
                                                    interpolation=cv2.INTER_AREA)
        baru = []
        for c, poli in label:
            koor = []
            for i in range(0, len(poli), 2):
                koor.append(((poli[i] * w - x1) * s + pl) / S)
                koor.append(((poli[i + 1] * h - y1) * s + pt) / S)
            baru.append((c, koor))
        # Dipotong ke KOTAK ISI, bukan ke bingkai: di luar kotak isi itu pelat
        # latar, dan objek tidak mungkin ada di sana.
        kotak = (pl / S, pt / S, (pl + nw) / S, (pt + nh) / S)
        return kanvas, olah.saring_label(baru, kotak)

    def _zoom_keluar(self, img, label, kanvas=None):
        """Kecilkan seluruh frame lalu tempel di posisi acak pada pelat RVM.

        `kanvas` boleh diserahkan pemanggil supaya fase alat ukur bisa memaksa
        pelat berwarna asli — di valid dan test, pelat yang warnanya digeser
        tidak boleh ikut sama sekali.
        """
        h, w = img.shape[:2]
        S = max(h, w)
        sf = self.rng.uniform(0.20, 0.55)
        nw, nh = max(8, int(w * sf)), max(8, int(h * sf))
        kecil = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
        if kanvas is None:
            kanvas = olah.kanvas_latar(S, S, self.rng, self.pelat,
                                       self._pelat_giliran(label))
        m = int(S * 0.08)
        ox = self.rng.randint(m, max(m, S - nw - m)) if S - nw - 2 * m > 0 else m
        oy = self.rng.randint(m, max(m, S - nh - m)) if S - nh - 2 * m > 0 else m
        kecil_label = [(c, list(poli)) for c, poli in label]
        kanvas = self._tempel(kanvas, kecil, kecil_label, ox, oy)
        baru = []
        for c, poli in label:
            koor = []
            for i in range(0, len(poli), 2):
                koor.append((poli[i] * nw + ox) / S)
                koor.append((poli[i + 1] * nh + oy) / S)
            baru.append((c, koor))
        return kanvas, olah.saring_label(baru)

    def fase_crop(self):
        """
        Crop keras dan zoom-keluar pada sebagian pool train.

        Gambar tanpa objek DILEWATI di sini, sama seperti v14 (f:1461):
        memotong dan mengecilkan latar kosong tidak menambah informasi apa pun.
        """
        par = (self.resep.get("fase") or {}).get("crop_zoom") or {}
        # Fase ini MENEMPEL objek ke pelat ruang detektor. Tanpa pelat, yang
        # ditempelinya kanvas satu warna, dan keluarannya jadi objek kecil di
        # tengah bidang polos. Terukur di coca-cola v2 (latar mati): 57,5%
        # keluaran crop_zoom dan 70,5% keluaran balans_skala punya satu warna
        # yang menutup 40% piksel atau lebih, yaitu sekitar 52.000 dari 265.401
        # gambar. Latar polos sebanyak itu adalah pintasan yang gampang
        # dihafal, dan persis sebab v13 jatuh 0/7 di ruang detektor sungguhan.
        # Jadi kalau latarnya dimatikan, fase ini tidak dijalankan sama sekali.
        if self.latar_mati or not par.get("aktif", True):
            self.maju("crop", 0, 0)
            return 0
        porsi = float(par.get("porsi", 0.20))
        kolam = [s for s in self.asli["train"]
                 if olah.baca_label(self.dirv / "train" / "labels" / f"{s}.txt")]
        n = int(len(kolam) * porsi)
        if n <= 0:
            self.maju("crop", 0, 0)
            return 0
        pilih = self.rng.sample(kolam, n)
        jadi = 0
        for i, stem in enumerate(pilih):
            self.cek()
            if i % 10 == 0:
                self.maju("crop", i, n, jadi=jadi)
            img, label = self._muat_hasil("train", stem)
            if img is None or not label:
                continue
            mode = self.rng.choice(("crop", "zoom"))
            hasil = self._potong_keras(img, label) if mode == "crop" \
                else self._zoom_keluar(img, label)
            if not hasil or not hasil[1]:
                continue
            g, l = hasil
            if self.rng.random() < olah.FISHEYE_PROB:
                g, l, _ = olah.terapkan_fisheye(g, l, rng=self.rng)
                if not l:
                    continue
            if not olah.objek_terbaca(g, l):
                continue
            self._simpan("train", f"{stem}_p5{mode}", g, l, "crop_zoom", stem)
            jadi += 1
        self.maju("crop", n, n, jadi=jadi)
        return jadi

    # -------------------------------------------------- Fase A / 5B / 5C
    def _katalog_skala(self):
        """
        Katalog (stem, kelas, luas) untuk seluruh train yang punya objek.
        Dipakai kedua fase skala. Gambar negatif tidak masuk katalog.
        """
        kat = []
        for stem in list(self.asli["train"]):
            lab = olah.baca_label(self.dirv / "train" / "labels" / f"{stem}.txt")
            for c, poli in lab:
                luas = olah.luas_poligon(poli)
                if luas >= MIN_LUAS_SKALA:   # MIN_OBJ_AREA_ABS v14 f:1504
                    kat.append((stem, c, luas))
        return kat

    def _ubah_skala(self, img, label, faktor):
        """
        Perbesar/perkecil objek dengan menskalakan seluruh frame.

        Cabang mengecil menempel ke pelat RVM; cabang membesar mengambil
        jendela berpusat pada objek. v14 (f:1728-1740) melewatkan pelat DAN
        iluminan komposit di cabang membesar, sehingga varian membesar tidak
        mendapat perbaikan domain sama sekali — di sini keduanya diperlakukan
        sama.
        """
        h, w = img.shape[:2]
        S = max(h, w)
        nw, nh = max(8, int(w * faktor)), max(8, int(h * faktor))
        skala = cv2.resize(img, (nw, nh),
                           interpolation=cv2.INTER_AREA if faktor < 1 else cv2.INTER_CUBIC)
        if faktor <= 1.0:
            kanvas = olah.kanvas_latar(S, S, self.rng, self.pelat,
                                       self._pelat_giliran(label))
            ox = self.rng.randint(0, max(0, S - nw))
            oy = self.rng.randint(0, max(0, S - nh))
            kanvas = self._tempel(kanvas, skala, [(c, list(p)) for c, p in label], ox, oy)
            baru = [(c, [v for i in range(0, len(p), 2)
                         for v in ((p[i] * nw + ox) / S, (p[i + 1] * nh + oy) / S)])
                    for c, p in label]
            return kanvas, olah.saring_label(baru)
        # membesar: jendela S×S berpusat di objek pertama
        cx = int(np.mean(label[0][1][0::2]) * nw)
        cy = int(np.mean(label[0][1][1::2]) * nh)
        sx = min(max(0, cx - S // 2), max(0, nw - S))
        sy = min(max(0, cy - S // 2), max(0, nh - S))
        jendela = skala[sy:sy + S, sx:sx + S]
        if jendela.shape[0] < S or jendela.shape[1] < S:
            kanvas = olah.kanvas_latar(S, S, self.rng, self.pelat,
                                       self._pelat_giliran(label))
            kanvas[:jendela.shape[0], :jendela.shape[1]] = jendela
            jendela = kanvas
        baru = [(c, [v for i in range(0, len(p), 2)
                     for v in ((p[i] * nw - sx) / S, (p[i + 1] * nh - sy) / S)])
                for c, p in label]
        return jendela, olah.saring_label(baru)

    def _varian_skala(self, stem, luas_asal, luas_sasaran, tanda):
        f = float(np.sqrt(luas_sasaran / max(luas_asal, 1e-9)))
        if not (1 / 3.0 <= f <= 3.0):          # MAX_SCALE_FACTOR v14 f:1503
            return False
        img, label = self._muat_hasil("train", stem)
        if img is None or not label:
            return False
        g, l = self._ubah_skala(img, label, f)
        if not l or not olah.objek_terbaca(g, l):
            return False
        self._simpan("train", f"{stem}_{tanda}", g, l, "skala", stem)
        return True

    def fase_skala(self):
        """
        Dua langkah v14 digabung: sapu menyeluruh (5C) lalu penambalan defisit
        per bin (5B). Yang diseimbangkan SEBARAN UKURAN objek, bukan jumlahnya.
        """
        par = (self.resep.get("fase") or {}).get("balans_skala") or {}
        # Alasan yang sama dengan fase_crop: cabang mengecil menempel frame ke
        # pelat, dan tanpa pelat hasilnya bidang polos. Dijalankan setengah --
        # hanya cabang membesar -- justru memiringkan sebaran ukuran ke arah
        # besar, yaitu kebalikan dari gunanya fase ini.
        if self.latar_mati or not par.get("aktif", True):
            self.maju("skala", 0, 0)
            return 0
        n_kecil = int(par.get("sapu_kecil", 2))
        n_besar = int(par.get("sapu_besar", 1))
        kat = self._katalog_skala()
        if not kat:
            self.maju("skala", 0, 0)
            return 0

        # 5C — satu entri per GAMBAR, diwakili objek terbesarnya (v14 f:1780).
        per_gambar: dict[str, tuple] = {}
        for stem, c, luas in kat:
            if stem not in per_gambar or luas > per_gambar[stem][1]:
                per_gambar[stem] = (c, luas)
        total = len(per_gambar) * (n_kecil + n_besar)
        jadi = 0
        i = 0
        for stem, (_c, luas) in per_gambar.items():
            self.cek()
            for k in range(n_kecil):
                i += 1
                if i % 10 == 0:
                    self.maju("skala", i, total, jadi=jadi)
                jadi += self._varian_skala(
                    stem, luas, self.rng.uniform(0.012, 0.055), f"swout{k}")
            for k in range(n_besar):
                i += 1
                jadi += self._varian_skala(
                    stem, luas, self.rng.uniform(0.10, 0.30), f"swin{k}")

        # 5B — tambal defisit per (kelas, bin), acuan "union" seperti v14.
        bins = np.logspace(np.log10(0.005), np.log10(0.60), 13)
        hist: dict[int, np.ndarray] = defaultdict(lambda: np.zeros(12))
        sumber: dict[int, list] = defaultdict(list)
        for stem, c, luas in self._katalog_skala():
            b = int(np.clip(np.searchsorted(bins, luas) - 1, 0, 11))
            hist[c][b] += 1
            sumber[c].append((stem, luas))
        if hist:
            prop = {c: (h / max(h.sum(), 1)) for c, h in hist.items()}
            acuan = np.max(np.stack(list(prop.values())), axis=0)
            acuan = acuan / max(acuan.sum(), 1e-9)
            for c, h in hist.items():
                self.cek()
                tot = h.sum()
                for b in range(12):
                    butuh = int(max(acuan[b] * tot - h[b], 0))
                    if butuh <= 0 or not sumber[c]:
                        continue
                    butuh = min(butuh, 40)     # rem: v14 tidak punya, dan pada
                                               # dataset kecil defisitnya meledak
                    gagal = 0
                    for n in range(butuh):
                        if gagal >= butuh * 4:
                            break
                        self.cek()
                        stem, luas = sumber[c][(n + gagal) % len(sumber[c])]
                        sasaran = float(self.rng.uniform(bins[b], bins[b + 1]))
                        if self._varian_skala(stem, luas, sasaran, f"sc{c}b{b}_{n}"):
                            jadi += 1
                        else:
                            gagal += 1
        self.maju("skala", total, total, jadi=jadi)
        return jadi

    # ------------------------------------------------------------- Fase 3
    def fase_kelas(self):
        """
        Seimbangkan JUMLAH OBJEK per kelas — inilah yang membuat namanya
        "aug-bal".

        Sasaran bawaan p75, sama seperti v14 (f:2357). Sumber diputar melingkar
        supaya tiap gambar dipakai adil, dan kuota dihitung dalam OBJEK bukan
        gambar — satu gambar bisa menyumbang beberapa objek kelas yang sama.

        v14 memakai rem tetap MAX_BALANCE_PER_CLASS=1500, tetapi angka itu
        dikalibrasi untuk 8.889 gambar (komentar f:564-575). Rem di sini
        mengikuti ukuran dataset, bukan angka mati yang benar untuk satu
        dataset saja.
        """
        par = (self.resep.get("fase") or {}).get("balans_kelas") or {}
        if not par.get("aktif", True):
            self.maju("kelas", 0, 0)
            return 0
        sasaran_mode = par.get("sasaran", "p75")

        # Dihitung dari SELURUH isi train saat ini, bukan dari gambar asli:
        # fase-fase sebelumnya sudah memperbanyak tiap kelas secara
        # proporsional, jadi menghitung dari yang asli berarti menambal
        # ketimpangan dengan angka yang sudah basi — dan ketimpangannya lolos
        # utuh ke hasil akhir. v14 memindai ulang folder di Fase 2 (f:2336)
        # persis karena ini.
        #
        # SUMBER tetap hanya gambar asli (v14 f:2381-2383): mengaugmentasi
        # hasil augmentasi menumpuk distorsi di atas distorsi.
        hitung: dict[int, int] = defaultdict(int)
        berkas_kelas: dict[int, list[str]] = defaultdict(list)
        asli = set(self.asli["train"])
        for p_lab in sorted((self.dirv / "train" / "labels").glob("*.txt")):
            lab = olah.baca_label(p_lab)
            kelas_di_sini = set()
            for c, _ in lab:
                hitung[c] += 1
                kelas_di_sini.add(c)
            if p_lab.stem in asli:
                for c in kelas_di_sini:
                    berkas_kelas[c].append(p_lab.stem)
        if len(hitung) < 2:
            self.maju("kelas", 0, 0)
            return 0

        nilai = sorted(hitung.values())
        if sasaran_mode == "max":
            sasaran = nilai[-1]
        elif sasaran_mode == "median":
            sasaran = int(np.median(nilai))
        else:
            sasaran = int(np.percentile(nilai, 75))
        rem = int(par.get("maks_per_kelas") or max(50, len(self.asli["train"]) // 2))

        # Fase ini menambal kekurangan dengan MENGAUGMENTASI. Tanpa satu pun
        # transform yang menyala ia tidak bisa menghasilkan apa-apa, dan
        # berputar tanpa hasil hanya membuat bilah kemajuan berbohong.
        if not olah.ada_aug(self.resep):
            self.maju("kelas", 0, 0)
            return 0
        rencana = {c: min(max(sasaran - n, 0), rem) for c, n in hitung.items()}
        total = sum(rencana.values())
        jadi = 0
        sudah = 0
        for c, butuh in rencana.items():
            if butuh <= 0 or not berkas_kelas[c]:
                continue
            srcs = berkas_kelas[c]
            dibuat_obj = 0
            jaga = 0
            i = 0
            while dibuat_obj < butuh and jaga < butuh * 4:
                self.cek()
                sudah += 1
                if sudah % 20 == 0:
                    self.maju("kelas", sudah, total, jadi=jadi, sasaran=sasaran)
                stem = srcs[i % len(srcs)]
                i += 1
                img, label = self._muat_hasil("train", stem)
                if img is None or not label:
                    jaga += 1
                    continue
                hasil = self._coba_aug(img, label, self._pipa(img))
                if hasil is None:
                    jaga += 1
                    continue
                g, l = hasil
                self._simpan("train", f"{stem}_bal{c}_{jadi}", g, l, "balans_kelas", stem)
                jadi += 1
                dibuat_obj += max(1, sum(1 for cc, _ in l if cc == c))
        self.maju("kelas", total, total, jadi=jadi, sasaran=sasaran)
        return jadi

    # ------------------------------------------------------------- Fase 7
    def fase_latar_eval(self):
        """
        Tambahkan gambar berlatar pelat ke VALID dan TEST.

        Ini satu-satunya fase selain preprocessing yang menyentuh valid dan
        test, dan penyimpangannya dari aturan "alat ukur tidak pernah
        diaugmentasi" disengaja serta dibatasi ketat.

        Kenapa boleh: yang diukur valid/test seharusnya kemampuan di RUANG
        DETEKTOR. Kalau isinya cuma foto asli yang berlatar meja atau bantalan
        polos, angkanya menjawab pertanyaan yang salah — persis kekeliruan v13,
        yang mAP-nya bagus lalu gagal 0/7 di RVM.

        Empat pagar yang membuatnya tetap alat ukur:

          1. HANYA pelat "warna asli". Pelat yang warnanya digeser -- termasuk
             seluruh pelat bawaan aplikasi, yang dinetralkan -- tidak pernah
             masuk. Alat ukur yang isinya warna buatan mengukur sesuatu yang
             tidak ada di ruang detektor mana pun.
          2. Sumbernya HANYA gambar valid/test itu sendiri. Mengambil dari
             train akan membocorkan data latih ke alat ukurnya.
          3. MENAMBAH, tidak mengganti. Foto aslinya tetap ada, jadi angka
             lama tetap bisa dibandingkan.
          4. Jumlahnya dijaga tetap jauh di bawah train (lihat _batas_eval).
        """
        par = (self.resep.get("fase") or {}).get("latar_eval") or {}
        if not par.get("aktif", True):
            self.maju("lateval", 0, 0)
            return 0
        from . import latar as svc_latar

        jalur = svc_latar.daftar_pelat(self.ds, mode="asli")
        pelat = []
        for p in jalur:
            im = cv2.imread(str(p))
            if im is not None:
                pelat.append(im)
        if not pelat:
            # Tidak ada pelat berwarna asli: tidak ada yang boleh masuk alat
            # ukur. Diam-diam memakai pelat bawaan yang sudah dinetralkan
            # justru melanggar pagar pertama.
            self.maju("lateval", 0, 0)
            return 0

        porsi = float(par.get("porsi", 0.30))
        jadi = 0
        for split in ("valid", "test"):
            kolam = [s for s in self.asli.get(split, [])
                     if olah.baca_label(self.dirv / split / "labels" / f"{s}.txt")]
            n = min(int(len(kolam) * porsi), self._batas_eval())
            if n <= 0:
                continue
            # Seed tetap: alat ukur harus sama isinya tiap kali versi dibuat
            # ulang dari resep yang sama, kalau tidak dua angka tidak bisa
            # dibandingkan.
            pilih = random.Random(1234).sample(kolam, n)
            for i, stem in enumerate(pilih):
                self.cek()
                img, label = self._muat_hasil(split, stem)
                if img is None or not label:
                    continue
                S = max(img.shape[:2])
                kanvas = olah.kanvas_latar(S, S, self.rng, pelat,
                                           self._pelat_giliran(label))
                hasil = self._zoom_keluar(img, label, kanvas=kanvas)
                if not hasil or not hasil[1]:
                    continue
                g, l = hasil
                if not olah.objek_terbaca(g, l):
                    continue
                self._simpan(split, f"{stem}_latar", g, l, "latar_eval", stem)
                jadi += 1
        self.maju("lateval", 1, 1, jadi=jadi)
        return jadi

    def _batas_eval(self) -> int:
        """Berapa gambar berlatar pelat yang boleh masuk SATU split alat ukur.

        Train harus tetap jauh lebih banyak. Kalau tidak, "model belajar di
        ruang detektor" berubah jadi "model diuji di ruang detektor tanpa
        pernah cukup berlatih di sana", dan angkanya jatuh tanpa sebab yang
        kelihatan. Seperempat dari jumlah gambar train berlatar pelat sudah
        lebih dari cukup untuk mengukur, dan tidak mungkin menyamainya.
        """
        n_train = sum(1 for m in self.manifes
                      if m["split"] == "train"
                      and m.get("asal") in ("crop_zoom", "skala"))
        return max(0, n_train // 4)

    def fase_negatif(self):
        """
        Pulihkan porsi sampel negatif.

        Fase-fase sebelumnya hanya memperbanyak gambar BERONJEK: crop/zoom,
        skala, dan balans kelas semuanya melewati gambar kosong. Akibatnya
        porsi negatif yang dirancang menyusut — terukur di v14 dari 17,8%
        menjadi 7,0% (komentar f:2433-2439). Fase ini mengembalikannya.

        PORSI YANG MANA, TEPATNYA
        -------------------------
        Porsi negatif di train SESUDAH Modify Classes, bukan porsi dataset
        sumber. Dua angka itu bisa berbeda sangat jauh, dan yang dipakai di
        sini memang yang kedua: `self.asli["train"]` dibaca dari label yang
        sudah ditulis ke folder versi, jadi gambar yang objeknya habis
        terbuang oleh "buang kelas" sudah terhitung negatif di situ.

        Terukur pada projek coca-cola: hanya 2,8% gambar sumber yang benar
        benar tak berlabel, tetapi 30,2% tidak punya satu pun objek `pet_*`
        dan 39,7% tidak punya satu pun `logo_*`. Versi pet memulihkan ke
        30,6% dan versi logo ke 40,3%, keduanya cocok dengan angka sesudah
        pembuangan kelas, bukan dengan 2,8%.

        Kalimat lama di sini berbunyi "porsi dataset ASLI", dan dari situ
        59.769 salinan negatif di satu versi tampak seperti kekeliruan besar
        padahal perilakunya benar. Yang keliru kalimatnya.

        Kalau yang diinginkan memang porsi dataset sumber, itu diatur lewat
        `fase.porsi_negatif.porsi` secara eksplisit, atau dimatikan lewat
        `volume.aug_negatif`.
        """
        par = (self.resep.get("fase") or {}).get("porsi_negatif") or {}
        if not par.get("aktif", True):
            self.maju("neg", 0, 0)
            return 0

        # Saklar volume.aug_negatif=False berarti sampel negatif TIDAK boleh
        # diaugmentasi sama sekali. fase_aug sudah melewatinya; di sini kita
        # juga tidak boleh MEMULIHKAN porsinya dengan menggandakan negatif,
        # karena justru penggandaan itu yang membuat negatif membanjiri positif
        # (mis. setelah merge dataset lain yang kelasnya dibuang jadi latar).
        if not bool((self.resep.get("volume") or {}).get("aug_negatif", True)):
            self.maju("neg", 0, 0)
            return 0

        neg_asli = [s for s in self.asli["train"]
                    if not olah.baca_label(self.dirv / "train" / "labels" / f"{s}.txt")]
        if not neg_asli:
            self.maju("neg", 0, 0)
            return 0
        pos0 = len(self.asli["train"]) - len(neg_asli)
        porsi0 = len(neg_asli) / max(len(self.asli["train"]), 1)
        sasaran_porsi = par.get("porsi")
        sasaran_porsi = porsi0 if sasaran_porsi is None else float(sasaran_porsi)
        if sasaran_porsi >= 0.999:
            self.maju("neg", 0, 0)
            return 0

        kini = list((self.dirv / "train" / "labels").glob("*.txt"))
        neg_kini = sum(1 for p in kini if p.stat().st_size == 0)
        pos_kini = len(kini) - neg_kini
        neg_sasaran = int(round(sasaran_porsi * pos_kini / max(1 - sasaran_porsi, 1e-9)))
        butuh = max(0, neg_sasaran - neg_kini)
        if not butuh:
            self.maju("neg", 0, 0, porsi=round(porsi0, 4))
            return 0

        # Porsi dipulihkan dengan MENGAUGMENTASI sampel negatif yang sudah
        # ada; tanpa satu pun transform yang menyala tidak ada yang bisa
        # dibuat, dan memutar gelangnya hanya menghabiskan waktu.
        if not olah.ada_aug(self.resep):
            self.maju("neg", 0, 0, porsi_asal=round(porsi0, 4))
            return 0
        jadi = jaga = 0
        i = 0
        while jadi < butuh and jaga < butuh * 4:
            self.cek()
            if (jadi + jaga) % 20 == 0:
                self.maju("neg", jadi, butuh, porsi_asal=round(porsi0, 4))
            stem = neg_asli[i % len(neg_asli)]
            i += 1
            img, _ = self._muat_hasil("train", stem)
            if img is None:
                jaga += 1
                continue
            hasil = self._augmentasi(img, [])
            if hasil is None:
                jaga += 1
                continue
            self._simpan("train", f"{stem}_neg{jadi}", hasil[0], [], "negatif", stem)
            jadi += 1
        self.maju("neg", butuh, butuh, jadi=jadi, porsi_asal=round(porsi0, 4))
        return jadi

    # --------------------------------------------------------- Fase gerbang
    def _kumpulkan_rona(self, img, num) -> None:
        """Tambahkan histogram rona objek per kelas (untuk gerbang warna)."""
        per_kelas: dict[int, list] = {}
        for c, poli in num:
            per_kelas.setdefault(c, []).append(poli)
        for c, polys in per_kelas.items():
            h = warna_gerbang.hist_rona_objek(img, polys)
            self._hist_hue[c] = (self._hist_hue[c] + h
                                 if c in self._hist_hue else h)

    def fase_warna_negatif(self):
        """
        Gerbang warna: buat contoh "bentuk benar, warna salah" sebagai negatif.

        Mode `color-gated`. Rona tiap kelas sudah diukur di fase_pra dari piksel
        objeknya. Di sini: tentukan rona yang DILARANG (rona diterima + margin),
        pilih beberapa rona di luarnya, lalu untuk tiap gambar positif train
        buat salinan yang RONA OBJEKNYA digeser ke rona terlarang itu dan simpan
        dengan label KOSONG. Model jadi belajar menolak bentuk yang warnanya
        salah tanpa perlu foto produk pesaing.

        JUMLAHNYA DIBATASI PROPORSI, bukan per-gambar: sebanyak `porsi` x positif
        train saat ini. Ini yang menjaga akurasi -- negatif yang membanjiri
        membuat model takut mendeteksi (recall turun), jadi positif selalu
        dibuat tetap mayoritas. Sumbernya positif ASLI (bukan hasil augmentasi),
        dipakai berulang dengan warna berbeda sampai kuotanya penuh.

        Dilewati diam-diam kalau: modenya bukan gerbang, tak ada rona terukur
        (objek semuanya pucat), atau seluruh roda warna sudah diterima (produk
        warna-warni -- tak ada "warna salah" yang bisa dibuat).
        """
        par = self._par_gerbang
        if not par["aktif"]:
            self.maju("warnaneg", 0, 0)
            return 0
        hist_ada = {c: h for c, h in self._hist_hue.items()
                    if np.asarray(h).sum() > 0}
        if not hist_ada:
            self.maju("warnaneg", 0, 0, alasan="tak ada rona terukur")
            return 0
        terlarang = warna_gerbang.rona_terlarang(hist_ada, par["margin_deg"])
        target = warna_gerbang.hue_negatif(terlarang, par["n_warna"])
        if not target:
            self.maju("warnaneg", 0, 0, alasan="semua warna diterima")
            return 0
        dom = {c: warna_gerbang.rona_dominan(h) for c, h in hist_ada.items()}

        pos = [s for s in self.asli["train"]
               if olah.baca_label(self.dirv / "train" / "labels" / f"{s}.txt")]
        if not pos:
            self.maju("warnaneg", 0, 0)
            return 0
        # Kuota = porsi x positif train SAAT INI (termasuk hasil augmentasi),
        # jadi rasionya terkendali berapa pun volume augmentasi. Dibatasi keras
        # supaya tak pernah melebihi jumlah positif yang bisa dijadikan sumber
        # kali ragam warna (tiap positif-sumber dipakai paling banyak sekali
        # per warna).
        kini = list((self.dirv / "train" / "labels").glob("*.txt"))
        pos_kini = sum(1 for p in kini if p.stat().st_size > 0)
        butuh = min(int(round(float(par["porsi"]) * pos_kini)),
                    len(pos) * len(target), 50000)
        if butuh <= 0:
            self.maju("warnaneg", 0, 0, ketat=par["ketat"])
            return 0
        jadi = 0
        i = 0
        while jadi < butuh:
            self.cek()
            if jadi % 20 == 0:
                self.maju("warnaneg", jadi, butuh, ketat=par["ketat"])
            stem = pos[i % len(pos)]
            putaran = i // len(pos)                 # warna berbeda tiap putaran
            i += 1
            img, label = self._muat_hasil("train", stem)
            if img is None or not label:
                if i >= len(pos) * (len(target) + 1):
                    break                           # semua sumber tak terbaca
                continue
            per_kelas: dict[int, list] = {}
            for c, poli in label:
                per_kelas.setdefault(c, []).append(poli)
            hasil = img
            for c, polys in per_kelas.items():
                t = target[(putaran + c) % len(target)]
                hasil = warna_gerbang.recolor_objek(hasil, polys, t, dom.get(c))
            self._simpan("train", f"{stem}_warnaneg{putaran}", hasil, [],
                         "warna_neg", stem)
            jadi += 1
        self.maju("warnaneg", butuh, butuh, jadi=jadi, ketat=par["ketat"],
                  warna=len(target))
        return jadi

    # ------------------------------------------------------------- penutup
    def tutup(self, catatan: str = "") -> dict:
        """data.yaml, MANIFES.json, dan ringkasan angka."""
        self.maju("tutup", 0, 1)
        # Disiapkan _rencana_kelas() di awal pekerjaan, bukan disusun di sini:
        # daftar ini harus sepakat dengan indeks yang benar-benar ditulis ke
        # label, dan yang memadatkan indeks itu fase_pra. Dua tempat menyusun
        # daftar kelas adalah cara termudah membuat nc dan isinya berselisih.
        nama_kelas = list(self.nama_akhir)
        yaml = ["train: ../train/images", "val: ../valid/images",
                "test: ../test/images", "",
                f"nc: {len(nama_kelas)}",
                "names: [" + ", ".join(f"'{n}'" for n in nama_kelas) + "]", ""]
        (self.dirv / "data.yaml").write_text("\n".join(yaml), encoding="utf-8")

        jumlah = {}
        objek = 0
        per_kelas: dict[str, int] = defaultdict(int)
        negatif = 0
        for s in SPLIT:
            d = self.dirv / s / "labels"
            berkas = sorted(d.glob("*.txt")) if d.exists() else []
            jumlah[s] = len(berkas)
            for p in berkas:
                lab = olah.baca_label(p)
                if not lab:
                    negatif += 1
                objek += len(lab)
                for c, _ in lab:
                    per_kelas[nama_kelas[c] if c < len(nama_kelas) else str(c)] += 1

        (self.dirv / "MANIFES.json").write_text(json.dumps({
            "versi": self.nomor, "resep": self.resep, "berkas": self.manifes,
        }, ensure_ascii=False), encoding="utf-8")

        ringkas = {"n": sum(jumlah.values()), "jumlah": jumlah, "objek": objek,
                   "kelas": len(per_kelas), "per_kelas": dict(per_kelas),
                   "negatif": negatif, "byte": ukuran_versi(self.ds, self.nomor),
                   # Ikut DISIMPAN, bukan cuma ditampilkan sekilas saat berjalan:
                   # tanpa ini, orang yang membuka versinya besok cuma melihat
                   # jumlah gambar yang lebih sedikit tanpa satu pun keterangan
                   # kenapa.
                   "jenis": self.jenis,
                   "dipulangkan": len(self.dipulangkan),
                   "detik": round(time.time() - self._t0, 1)}
        # `ringkas` memuat kunci "n", yang bentrok dengan parameter maju();
        # dikirim sebagai satu bundel supaya penambahan medan baru di ringkasan
        # tidak bisa lagi menabrak tanda tangan pelaporan kemajuan.
        self.maju("tutup", 1, 1, ringkas=ringkas)
        return ringkas

    # ------------------------------------------------------------- POSE
    def _item_ke_pose(self, it: dict) -> list[dict]:
        """Item hasil pindai -> instance pose [{kelas:0, kp:[(x,y,v)...K]}],
        koordinat TERNORMALKAN. Titik v=0/absen jadi slot (0,0,0)."""
        from . import export
        W, H = it["W"], it["H"]
        titik = self.skeleton.get("titik") or []
        K = len(titik)
        if not W or not H or K < 1:
            return []
        slot = {n: i for i, n in enumerate(titik)}
        out = []
        for inst in export._instansi_pose(it, slot).values():
            kp = inst["kp"]
            if not kp:
                continue
            rec = [(0.0, 0.0, 0)] * K
            ada = False
            for i in range(K):
                s = kp.get(i)
                if s is None:
                    continue
                v = export._v_shape(s)
                if v == 0:
                    continue
                x, y = s["pts"].tolist()[0]
                nx, ny = x / W, y / H
                # Titik di LUAR bingkai jadi absen, bukan ditempelkan ke tepi.
                # Dulu dijepit ke [0,1] dengan v dipertahankan, jadi titik yang
                # tak terlihat diajarkan berada persis di pinggir gambar --
                # posisi yang salah, diajarkan dengan yakin. Aturan ini sudah
                # dipakai augmentasi_pose_sekali untuk titik yang keluar
                # bingkai SESUDAH transform; ini menyamakan sumbernya.
                # Terukur 0 dari 236.100 titik court-badminton hari ini, jadi
                # ini pagar untuk yang akan datang, bukan perbaikan data.
                if not (0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0):
                    continue
                rec[i] = (nx, ny, v)
                ada = True
            if not ada:
                continue
            # Kotak tergambar (termasuk penyesuaian manual + padding dari kanvas)
            # ikut dibawa untuk gambar ASLI, supaya bbox-nya sama dengan ekspor;
            # salinan ter-augment tak membawanya (kotak dihitung ulang dari
            # titik hasil transform).
            box = None
            rect = inst.get("rect")
            if rect is not None:
                rp = rect["pts"].tolist()
                xs = [p[0] for p in rp]
                ys = [p[1] for p in rp]
                box = (min(xs) / W, min(ys) / H, max(xs) / W, max(ys) / H)
            out.append({"kelas": 0, "kp": rec, "box": box})
        return out

    def _simpan_pose(self, split, nama, img, instans, K, sumber, asal):
        ip = self.dirv / split / "images" / f"{nama}.jpg"
        ip.parent.mkdir(parents=True, exist_ok=True)
        if not olah_gpu.simpan_jpeg(ip, img, MUTU_JPEG):
            cv2.imwrite(str(ip), img, [int(cv2.IMWRITE_JPEG_QUALITY), MUTU_JPEG])
        olah.tulis_label_pose(self.dirv / split / "labels" / f"{nama}.txt",
                              instans, K)
        self.manifes.append({"berkas": f"{split}/images/{nama}.jpg",
                             "split": split, "asal": asal, "sumber": sumber})

    def _bangun_pose(self, catatan: str = "") -> dict:
        """Build versi untuk projek keypoint: augmentasi POSE-AWARE (flip_idx,
        visibilitas, out-of-frame->absen) + volume per_gambar di train; valid/
        test apa adanya. Inilah aug+balancer yang ekspor Roboflow polos tak
        punya. bbox tiap instance dihitung otomatis dari titik v>=1."""
        titik = self.skeleton.get("titik") or []
        K = len(titik)
        # flip_idx template APA ADANYA dulu (boleh kosong), baru dijatuhkan ke
        # identitas untuk loop penukarnya. Bedanya penting: p_flip_pose harus
        # bisa MEMBEDAKAN "template tak punya pasangan cermin" dari "punya",
        # dan identitas yang sudah diisi di sini menyembunyikan bedanya ->
        # gambar tercermin tanpa nomor titiknya ikut tertukar.
        flip_tpl = list(self.skeleton.get("flip_idx") or [])
        flip_idx = flip_tpl or list(range(K))
        p_flip = olah.p_flip_pose(self.resep, flip_tpl)
        pipeline = olah.bangun_pipeline_pose(self.resep) if olah.ada_aug(self.resep) else None
        # `per` = jumlah SALINAN TAMBAHAN per gambar, sama seperti fase_aug di
        # jalur poligon dan sama seperti yang dihitung perkirakan(). Dulu
        # `range(per - 1)`: 3 salinan menghasilkan 2 berkas, dan perkiraan di
        # form menjanjikan 3. Pesan commit yang memperkenalkannya (a2118b4)
        # sendiri berbunyi "di-augment per_gambar kali", jadi -1 itu tak pernah
        # disengaja. 0 berarti tanpa augmentasi, sesuai min=0 di formnya.
        per = max(0, int((self.resep.get("volume") or {}).get("per_gambar", 1)))
        total = len(self.items)
        for idx, it in enumerate(self.items):
            self.cek()
            if idx % 10 == 0:
                self.maju("aug", idx, total)
            img = cv2.imread(str(it["img"]))
            if img is None:
                continue
            split = (self.peta.get(it["img"].name)
                     or self.peta.get(it["img"].stem) or "train")
            nama0 = it["img"].stem
            instans = self._item_ke_pose(it)
            # Original selalu ikut (termasuk gambar tanpa objek = negatif).
            self._simpan_pose(split, nama0, img, instans, K, it["img"].name, "asli")
            # Augmentasi HANYA di train, dan hanya kalau ada objeknya.
            #
            # `p_flip > 0` ikut jadi syarat, bukan cuma pipeline: flip di jalur
            # pose dikerjakan SENDIRI (bangun_pipeline_pose melewatinya), jadi
            # resep yang cuma menyalakan Flip horizontal menghasilkan Compose
            # kosong -> bangun_pipeline mengembalikan None -> dulu tak ada satu
            # pun salinan yang ditulis, padahal saklarnya menyala.
            # augmentasi_pose_sekali memang menerima pipeline=None.
            if split == "train" and instans and (pipeline is not None
                                                 or p_flip > 0):
                for a in range(per):
                    self.cek()
                    hasil = olah.augmentasi_pose_sekali(
                        img, instans, pipeline, flip_idx, p_flip=p_flip,
                        rng=self.np_rng)
                    if hasil is None:
                        continue
                    aimg, ainst = hasil
                    self._simpan_pose("train", f"{nama0}_aug{a + 1}", aimg, ainst,
                                      K, it["img"].name, "aug")
        self.maju("aug", total, total)

        # data.yaml pose (kpt_shape/flip_idx) + MANIFES + ringkasan (hitung dari
        # disk supaya angkanya pasti cocok dengan berkas yang benar-benar ada).
        from . import export
        (self.dirv / "data.yaml").write_text(
            export.data_yaml_pose(self.skeleton, self.ds.name), encoding="utf-8")
        (self.dirv / "MANIFES.json").write_text(json.dumps({
            "versi": self.nomor, "resep": self.resep, "berkas": self.manifes,
            "skeleton": self.skeleton,
        }, ensure_ascii=False), encoding="utf-8")
        jumlah, objek, negatif = {}, 0, 0
        for s in SPLIT:
            d = self.dirv / s / "labels"
            berkas = sorted(d.glob("*.txt")) if d.exists() else []
            jumlah[s] = len(berkas)
            for p in berkas:
                baris = [b for b in p.read_text().splitlines() if b.strip()]
                if not baris:
                    negatif += 1
                objek += len(baris)
        ringkas = {"n": sum(jumlah.values()), "jumlah": jumlah, "objek": objek,
                   "kelas": 1, "per_kelas": {self.skeleton.get("kelas") or "objek": objek},
                   "negatif": negatif, "byte": ukuran_versi(self.ds, self.nomor),
                   "jenis": "kerangka", "keypoint": K,
                   "dipulangkan": len(self.dipulangkan),
                   "detik": round(time.time() - self._t0, 1)}
        self.maju("tutup", 1, 1, ringkas=ringkas)
        return ringkas

    # ------------------------------------------------------------- jalankan
    def jalankan(self, catatan: str = "") -> dict:
        # Folder yang SUDAH dipesan tidak dihapus: menghapusnya di sini pernah
        # jadi cara tiga pekerjaan serentak saling merusak hasil (lihat
        # pesan_nomor). Yang belum dipesan tetap dibersihkan supaya pengulangan
        # sesudah kegagalan tidak bercampur dengan sisa yang lama.
        if not self.dipesan:
            buang_hasil(self.ds, self.nomor)
        self.dirv.mkdir(parents=True, exist_ok=True)
        if self.pose:
            try:
                return self._bangun_pose(catatan)
            except Dibatalkan:
                buang_hasil(self.ds, self.nomor)
                catat_maju(self.kunci, batal=True, fase_nama="Dibatalkan")
                raise
        try:
            self.fase_pra()
            self.fase_aug()
            self.fase_crop()
            self.fase_skala()
            self.fase_kelas()
            self.fase_negatif()
            # Setelah porsi negatif dipulihkan: tambahkan contoh "warna salah".
            # Harus SESUDAH fase_negatif supaya fase itu menghitung porsi dari
            # negatif yang asli, bukan dari negatif buatan gerbang warna.
            self.fase_warna_negatif()
            # Paling akhir: batasnya dihitung dari jumlah gambar berlatar
            # pelat di train, jadi seluruh fase yang menghasilkannya harus
            # sudah selesai lebih dulu.
            self.fase_latar_eval()
            return self.tutup(catatan)
        except Dibatalkan:
            buang_hasil(self.ds, self.nomor)
            catat_maju(self.kunci, batal=True, fase_nama="Dibatalkan")
            raise


# ================================================================= perkiraan
def _ubah_kelas_peta(resep: dict):
    """Baca resep.pra.ubah_kelas -> (peta indeks->indeks|None, nama indeks->teks),
    atau None kalau operasinya mati.

    Dipakai perkiraan supaya angkanya SAMA dengan yang ditulis _rencana_kelas +
    _pra_ubah_kelas saat versi dibangun: kelas yang dibuang (None) hilang, yang
    digabung (angka) pindah, yang diganti nama terhitung di bawah nama barunya.
    """
    uk = ((resep.get("pra") or {}).get("ubah_kelas") or {})
    if not uk.get("aktif"):
        return None
    peta, ganti = {}, {}
    for k, v in (uk.get("peta") or {}).items():
        try:
            peta[int(k)] = None if v is None else int(v)
        except (TypeError, ValueError):
            pass
    for k, v in (uk.get("nama") or {}).items():
        teks = str(v).strip()
        if teks:
            try:
                ganti[int(k)] = teks
            except (TypeError, ValueError):
                pass
    return peta, ganti


def kelas_tak_bisa_poligon(items: list[dict], names: dict, resep: dict) -> list[str]:
    """Nama kelas yang DIPAKAI (tidak dijadikan latar) tetapi DIDOMINASI kotak,
    jadi tak bisa jadi mask di versi segmentasi.

    Dipakai guard versi segmentasi: menggabung kelas kotak (mis. logo) dan kelas
    poligon jadi satu versi poligon TIDAK sah -- kotak tidak bisa jadi mask jujur.
    Build-nya ditolak dengan menyebut kelas mana, bukan diam-diam memulangkan
    semua gambarnya ke "Belum ditugaskan".
    """
    idx = export.peta_kelas(items, names)             # nama -> indeks
    ubk = _ubah_kelas_peta(resep)
    cnt: dict[str, list] = {}                          # nama -> [kotak, poligon]
    for it in items:
        for sh in it.get("shapes") or []:
            lbl = sh.get("label")
            if lbl is None:
                continue
            t = (sh.get("type") or sh.get("shape_type") or "polygon")
            c = cnt.setdefault(str(lbl), [0, 0])
            if t == "rectangle":
                c[0] += 1
            elif t == "polygon":
                c[1] += 1
    blok = []
    for nama, (k, p) in cnt.items():
        i = idx.get(nama)
        if i is None:
            continue
        if ubk is not None and ubk[0].get(i, i) is None:
            continue                                   # dijadikan latar -> abaikan
        if k > p:                                      # didominasi kotak
            blok.append(nama)
    return blok


# Berapa contoh gambar diukur untuk menaksir ukuran berkas keluaran.
# 24 cukup: yang menentukan taksirannya keramaian isi foto, dan keramaian itu
# seragam dalam satu projek jauh lebih sering daripada tidak.
CONTOH_BYTE = 24

# Patokan kalau tak satu pun contoh bisa dibaca: ~43 KB untuk JPEG 640x640
# mutu 92, diukur dari 265.401 berkas versi v2 projek coca-cola.
BYTE_PATOKAN = 43_000


def _byte_per_gambar(items: list[dict], sisi_hw, sisi: int,
                     contoh: int = CONTOH_BYTE) -> float:
    """Rata-rata byte satu gambar keluaran, DIUKUR, bukan dikonstankan.

    KENAPA DIUKUR
    -------------
    Dulu angkanya tetap: 70 KB untuk 640x640, diskalakan kuadratik. Satu
    konstanta untuk semua projek, dan ongkos kekeliruannya ditanggung orang
    yang disuruh menyiapkan ruang disk. Terukur pada coca-cola: perkiraan
    melampaui kenyataan 53% di v2 dan 94% di v3, sebab isi fotonya (satu
    objek di latar rata) jauh lebih sepi daripada foto yang melahirkan angka
    70 KB itu. Yang nyata 43.344 dan 45.640 byte per gambar.

    Jadi di sini sejumlah kecil gambar sumber benar-benar dibaca, diubah ke
    ukuran keluaran, dan dikodekan pada mutu yang sama dengan yang dipakai
    membangun versi. Contohnya diambil merata sepanjang daftar, bukan dari
    depan saja: dataset sering tersusun per batch, dan 24 gambar pertama bisa
    saja satu batch yang tidak mewakili apa pun.

    Kalau tak satu pun contoh terbaca (gambar belum terunduh, izin, berkas
    rusak), jatuh ke `BYTE_PATOKAN` yang juga hasil pengukuran, bukan ke
    konstanta lama.
    """
    import cv2

    if not items:
        return BYTE_PATOKAN * (sisi / 640.0) ** 2
    langkah = max(1, len(items) // max(contoh, 1))
    ukur: list[int] = []
    for it in items[::langkah][:contoh]:
        try:
            im = cv2.imread(str(it["img"]))
        except Exception:
            im = None
        if im is None:
            continue
        if sisi_hw:
            im = cv2.resize(im, (sisi_hw[1], sisi_hw[0]),
                            interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", im,
                               [int(cv2.IMWRITE_JPEG_QUALITY), MUTU_JPEG])
        if ok:
            ukur.append(int(buf.size))
    if not ukur:
        return BYTE_PATOKAN * (sisi / 640.0) ** 2
    # Rata-rata, bukan median: yang ditanya total byte, dan total memang
    # dijumlah -- median membuang justru berkas besar yang paling menentukan
    # cukup atau tidaknya disk.
    return sum(ukur) / len(ukur)


def perkirakan(items: list[dict], names: dict, resep: dict, peta: dict,
               pose: bool = False) -> dict:
    """
    Perkirakan jumlah gambar, objek, dan ukuran SEBELUM apa pun ditulis.

    `pose` = projek kerangka, yang dibangun lewat _bangun_pose. Jalur itu
    TIDAK menjalankan satu pun fase lanjutan (crop/zoom, seimbangkan ukuran,
    seimbangkan kelas, porsi negatif) dan tidak mengaugmentasi gambar tanpa
    instance. Tanpa bendera ini perkiraannya menjumlahkan keempat fase yang
    tak pernah jalan: pada resep bawaan itu berarti menjanjikan sekitar empat
    kali lipat gambar dari yang benar-benar ditulis.

    Dihitung dengan rumus yang sama dengan fasenya, bukan faktor tetap hasil
    kalibrasi satu dataset — v14 memakai konstanta yang diturunkan dari dataset
    sirsak 8.889 gambar (f:2049) dan angkanya menyesatkan di dataset lain.

    Tetap sebuah PERKIRAAN: berapa augmentasi yang ditolak penjaga keterbacaan
    tidak bisa diketahui tanpa menjalankannya.
    """
    pra = (resep.get("pra") or {})
    fase = (resep.get("fase") or {})
    volume = (resep.get("volume") or {})
    buang_kosong = (pra.get("buang_kosong") or {}).get("aktif", False)

    # Modify Classes ikut diperhitungkan supaya pratinjau di langkah Buat = hasil
    # sebenarnya: kelas yang dibuang lenyap, gambar yang objeknya habis terbuang
    # jadi sampel negatif (memindahkan train_obj->train_neg dan mengubah seluruh
    # matematika augmentasi), yang digabung/diganti nama terhitung di bawah nama
    # akhirnya. Semantiknya sama dengan _rencana_kelas di jalur build.
    idx = export.peta_kelas(items, names)             # nama -> indeks
    idx2nama = {i: n for n, i in idx.items()}
    ubk = _ubah_kelas_peta(resep)                     # (peta, ganti) atau None

    def _nama_akhir(label):
        i = idx.get(str(label))
        if i is None:
            return None
        if ubk is None:
            return idx2nama.get(i, str(i))
        pmeta, ganti = ubk
        t = pmeta.get(i, i)
        if t is None:
            return None                               # dibuang -> jadi latar
        return ganti.get(t, idx2nama.get(t, str(t)))

    n_split = {"train": 0, "valid": 0, "test": 0}
    train_obj = train_neg = neg_semua = 0
    per_kelas: dict[str, int] = defaultdict(int)       # HASIL (sesudah Modify)
    per_kelas_asli: dict[str, int] = defaultdict(int)  # ASLI (untuk pemilih kelas)
    # Bentuk anotasi per kelas (kotak / poligon / lain) -> ditampilkan di panel
    # Kelas supaya orang tahu komposisinya sebelum memilih format versi.
    bentuk_kelas: dict[str, dict] = defaultdict(
        lambda: {"kotak": 0, "poligon": 0, "lain": 0})
    for it in items:
        akhir = []
        for sh in it.get("shapes") or []:
            if sh.get("label") is None:
                continue
            lbl = str(sh["label"])
            per_kelas_asli[lbl] += 1
            _t = (sh.get("type") or sh.get("shape_type") or "polygon")
            bentuk_kelas[lbl]["kotak" if _t == "rectangle"
                              else "poligon" if _t == "polygon"
                              else "lain"] += 1
            fn = _nama_akhir(sh["label"])
            if fn is not None:
                akhir.append(fn)
        punya = bool(akhir)                            # punya objek yang BERTAHAN
        if buang_kosong and not punya:
            continue
        s = peta.get(it["img"].name) or "train"
        n_split[s] = n_split.get(s, 0) + 1
        if not punya:
            neg_semua += 1
        if s == "train":
            if punya:
                train_obj += 1
            else:
                train_neg += 1
        for fn in akhir:
            per_kelas[fn] += 1

    n = sum(n_split.values())
    tambah = 0
    # Tiga fase di bawah menambah gambar dengan MENGAUGMENTASI, jadi semuanya
    # ikut mati kalau seluruh transform dimatikan di langkah Augmentasi.
    # Pemeriksaan lama berbunyi `resep.get("aug") is not False`, dan wizard
    # tidak pernah mengirim False — ia mengirim dict berisi saklar yang semua
    # matinya. Akibatnya perkiraan menjanjikan puluhan gambar yang tidak
    # pernah ditulis. crop_zoom dan balans_skala TIDAK ikut: keduanya memakai
    # potong/zoom/skala sendiri, bukan pipeline albumentations.
    punya_aug = olah.ada_aug(resep)
    # Saklar volume.aug_negatif=False: sampel negatif tidak digandakan (sama
    # dengan fase_aug + fase_negatif di build). Perkiraan harus ikut, kalau
    # tidak angkanya tetap menggelembung meski saklar sudah dimatikan.
    aug_neg = bool(volume.get("aug_negatif", True))
    # Sumbangan TIAP fase disimpan terpisah, bukan cuma jumlahnya.
    #
    # Tanpa ini, perkiraan yang meleset tidak bisa ditelusuri: yang terlihat
    # hanya satu angka total, dan fase mana yang salah hitung cuma bisa
    # diduga. Terukur pada coca-cola, perkiraan v3 melampaui kenyataan 26,5%
    # sementara v2 hanya 5,0% dengan resep yang hampir sama, dan tanpa
    # rincian tidak ada cara memeriksa di mana selisihnya.
    rincian: dict[str, int] = {}

    def _tambah(nama: str, berapa: int) -> None:
        nonlocal tambah
        berapa = max(0, int(berapa))
        if berapa:
            rincian[nama] = rincian.get(nama, 0) + berapa
            tambah += berapa

    if volume.get("per_gambar", 1) and punya_aug:
        # Jalur pose mensyaratkan `instans` tak kosong, jadi gambar tanpa objek
        # tak pernah digandakan di sana -- berapa pun saklar aug_negatif-nya.
        basis = train_obj + (0 if pose else (train_neg if aug_neg else 0))
        _tambah("aug", basis * int(volume.get("per_gambar", 1)))
    # Keempat fase lanjutan ini TIDAK dijalankan jalur pose (_bangun_pose):
    # ia hanya menyimpan original + per_gambar salinan di train. Menjumlahkannya
    # untuk projek kerangka berarti menjanjikan gambar yang tak pernah ditulis.
    if not pose:
        if (fase.get("crop_zoom") or {}).get("aktif", True):
            _tambah("crop_zoom",
                    train_obj * float((fase.get("crop_zoom") or {}).get("porsi", 0.20)))
        if (fase.get("balans_skala") or {}).get("aktif", True):
            p = fase.get("balans_skala") or {}
            _tambah("balans_skala",
                    train_obj * (int(p.get("sapu_kecil", 2))
                                 + int(p.get("sapu_besar", 1))))
        if (fase.get("balans_kelas") or {}).get("aktif", True) and len(per_kelas) > 1 \
                and punya_aug:
            nilai = sorted(per_kelas.values())
            sasaran = int(np.percentile(nilai, 75))
            # Dikalikan lipatan fase sebelumnya: kekurangan dihitung dari keadaan
            # SESUDAH fase-fase itu, bukan dari gambar asli.
            lipat = (n + tambah) / max(n, 1)
            _tambah("balans_kelas",
                    sum(max(sasaran - v, 0) for v in per_kelas.values()) * lipat)
        if (fase.get("porsi_negatif") or {}).get("aktif", True) and train_neg \
                and punya_aug and aug_neg:
            porsi0 = train_neg / max(train_obj + train_neg, 1)
            pos_akhir = (train_obj / max(train_obj + train_neg, 1)) * (n + tambah)
            _tambah("negatif",
                    int(porsi0 * pos_akhir / max(1 - porsi0, 1e-9)) - train_neg)

    total = n + tambah
    # Lewat ukuran_keluaran, bukan membaca `lebar` mentah: resize yang
    # DIMATIKAN tetapi masih menyimpan lebar 416 dulu ikut terhitung 416.
    sisi_hw = olah.ukuran_keluaran(resep)
    sisi = sisi_hw[1] if sisi_hw else olah.TARGET_SIZE
    byte = int(total * _byte_per_gambar(items, sisi_hw, sisi))
    return {"n_sumber": n, "n": total, "tambahan": tambah,
            # Sumbangan per fase, supaya perkiraan yang meleset bisa
            # ditelusuri sampai fasenya, bukan cuma disebut meleset.
            "rincian": rincian,
            "jumlah": n_split, "byte": byte,
            # Supaya langkah Buat bisa mengatakannya, bukan membiarkan orang
            # menemukan sendiri bahwa tiga fase yang tampak menyala diam saja.
            "ada_aug": punya_aug,
            # objek & kelas SESUDAH Modify Classes — inilah yang akan masuk versi.
            "objek_sumber": sum(per_kelas.values()),
            "kelas": len(per_kelas),
            # Daftar kelas ASLI (indeks + nama + jumlah objek asli): dipakai
            # panel "Kelas" untuk pemilihnya, jadi harus TETAP lengkap walau ada
            # yang dibuang/digabung — indeks itu pula yang dibaca _pra_ubah_kelas.
            "daftar_kelas": [{"i": i, "nama": n, "objek": per_kelas_asli.get(n, 0),
                              "kotak": bentuk_kelas[n]["kotak"],
                              "poligon": bentuk_kelas[n]["poligon"],
                              "lain": bentuk_kelas[n]["lain"]}
                             for n, i in sorted(idx.items(), key=lambda kv: kv[1])],
            # Total bentuk anotasi di seluruh dataset (untuk ringkasan + default
            # pilihan format di panel Kelas).
            "bentuk_total": {
                "kotak": sum(v["kotak"] for v in bentuk_kelas.values()),
                "poligon": sum(v["poligon"] for v in bentuk_kelas.values()),
                "lain": sum(v["lain"] for v in bentuk_kelas.values())},
            # Dua angka, karena keduanya menjawab pertanyaan berbeda: yang
            # pertama "berapa sampel negatif yang kupunya", yang kedua "berapa
            # yang dipakai fase pemulihan porsi" (fase itu hanya menyentuh
            # train). Satu angka untuk keduanya menyesatkan di kedua arah.
            "negatif_sumber": neg_semua,
            "negatif_train": train_neg,
            "detik": round(total * 0.045, 1)}


# ============================================ membaca kembali hasil versi
def ada_hasil(ds: Path, nomor: int) -> bool:
    return (dir_versi(ds, nomor) / "data.yaml").exists()


def kelas_versi(ds: Path, nomor: int) -> list[str]:
    """Daftar nama kelas sebuah versi, URUT indeks, dibaca dari data.yaml.

    Inilah nama-nama yang benar-benar dilatih modelnya (sesudah Modify Classes:
    yang digabung/dibuang/diganti nama sudah tercermin di data.yaml). Kosong
    kalau versinya sudah dihapus. Pemanggil membekukannya ke rekaman training
    supaya keterangan kelas tetap ada meski versinya belakangan dihapus.
    """
    yml = dir_versi(ds, nomor) / "data.yaml"
    if not yml.exists():
        return []
    for baris in yml.read_text(encoding="utf-8").splitlines():
        if baris.startswith("names:"):
            isi = baris.split(":", 1)[1].strip().strip("[]")
            return [n.strip().strip("'\"") for n in isi.split(",")
                    if n.strip().strip("'\"")]
    return []


_INDEKS_CACHE: dict[tuple[str, int], tuple[float, dict]] = {}


def kpt_versi(ds: Path, nomor: int) -> int:
    """Jumlah keypoint (K dari `kpt_shape`) sebuah versi; 0 kalau bukan versi
    pose. Sepasang dengan kelas_versi: sama-sama dibaca dari data.yaml versi,
    yang memang satu-satunya sumber kebenaran tentang bentuk labelnya."""
    yml = dir_versi(ds, nomor) / "data.yaml"
    if not yml.exists():
        return 0
    return int((scanner._pose_dari_yaml(yml) or {}).get("K") or 0)


def indeks_hasil(ds: Path, nomor: int) -> dict:
    """Indeks RINGAN isi sebuah versi untuk halaman Hasil (grid per-versi):
    tiap gambar + split-nya + nama kelas yang ada di dalamnya, plus hitungan
    per-split dan per-kelas.

    Filter kelas/split + paginasi di halaman Hasil dikerjakan ATAS indeks ini di
    memori, jadi tiap klik paginasi TIDAK memindai ulang puluhan ribu label.
    Di-cache per (ds, nomor) dan otomatis basi kalau data.yaml versi berubah
    (versi dibangun ulang). Hanya BACA LABEL (tak mendekode gambar) -> jauh lebih
    murah dari items_hasil.

    {"kelas": [nama urut indeks],
     "items": [{"nama": "<split>/images/<file>.jpg", "split", "kelas": [nama],
                "neg": bool}],
     "jumlah_split": {train,valid,test}, "hitung_kelas": {nama: n},
     "negatif": n, "total": n}
    """
    d = dir_versi(ds, nomor)
    yml = d / "data.yaml"
    mt = yml.stat().st_mtime if yml.exists() else 0.0
    kunci = (str(d), int(nomor))
    simpan = _INDEKS_CACHE.get(kunci)
    if simpan and simpan[0] == mt:
        return simpan[1]
    nama_kelas = kelas_versi(ds, nomor)
    # kpt_shape versi ini. Tanpa K, baris YOLO-pose (1+4+3K kolom) tak bisa
    # dibedakan dari poligon dan terbuang diam-diam -- seluruh gambar versi
    # pose lalu terhitung "negatif" dengan hitungan kelas nol.
    K = kpt_versi(ds, nomor)
    items: list[dict] = []
    jumlah = {s: 0 for s in SPLIT}
    hitung: dict[str, int] = defaultdict(int)
    negatif = 0
    for split in SPLIT:
        gdir = d / split / "images"
        if not gdir.is_dir():
            continue
        for ip in sorted(gdir.glob("*.jpg")):
            lp = d / split / "labels" / f"{ip.stem}.txt"
            seen: list[str] = []
            lihat = set()
            for b in olah.baca_bentuk(lp, K):
                c = b["kelas"]
                n = nama_kelas[c] if 0 <= c < len(nama_kelas) else str(c)
                if n not in lihat:
                    lihat.add(n)
                    seen.append(n)
            neg = not seen
            items.append({"nama": f"{split}/images/{ip.name}", "split": split,
                          "kelas": seen, "neg": neg})
            jumlah[split] += 1
            if neg:
                negatif += 1
            for n in seen:
                hitung[n] += 1
    hasil = {"kelas": nama_kelas, "items": items, "jumlah_split": jumlah,
             "hitung_kelas": dict(hitung), "negatif": negatif,
             "total": len(items), "K": K}
    if len(_INDEKS_CACHE) >= 6:                       # bounded: 6 versi terakhir
        _INDEKS_CACHE.pop(next(iter(_INDEKS_CACHE)))
    _INDEKS_CACHE[kunci] = (mt, hasil)
    return hasil


def items_hasil(ds: Path, nomor: int):
    """
    Baca berkas hasil sebuah versi jadi bentuk `item` yang dikenal export.py.

    Dengan ini kelima format ekspor — YOLO, YOLO-seg, COCO, VOC, CreateML —
    bekerja pada hasil versi TANPA satu baris pun kode ekspor berubah, dan
    seluruh uji ekspor yang sudah ada tetap menjaganya.

    Mengembalikan (items, names, peta_split).
    """
    d = dir_versi(ds, nomor)
    names: dict[int, str] = {}
    yml = d / "data.yaml"
    if yml.exists():
        teks = yml.read_text(encoding="utf-8")
        for baris in teks.splitlines():
            if baris.startswith("names:"):
                isi = baris.split(":", 1)[1].strip().strip("[]")
                for i, n in enumerate(x.strip().strip("'\"") for x in isi.split(",")):
                    if n:
                        names[i] = n
    items, peta = [], {}
    for split in SPLIT:
        gdir = d / split / "images"
        if not gdir.is_dir():
            continue
        for ip in sorted(gdir.glob("*.jpg")):
            lp = d / split / "labels" / f"{ip.stem}.txt"
            # Dari HEADER, bukan ditebak. Dulu di sini dipakai
            # IMREAD_REDUCED_COLOR_8 lalu dikalikan 8, dan pembulatan
            # OpenCV membuatnya meleset untuk tiap ukuran yang bukan
            # kelipatan 8: gambar 417 px dilaporkan 424. Angka itu masuk apa
            # adanya ke `width`/`height` COCO dan <size> VOC, jadi anotasinya
            # tidak lagi sejajar dengan gambarnya. Header sekaligus lebih
            # murah daripada mendekode piksel yang tidak dipakai.
            hw = scanner.dimensi(ip)
            if hw is None:
                continue
            H, W = hw
            bentuk = []
            for c, poli in olah.baca_label(lp):
                pts = np.array([[poli[i] * W, poli[i + 1] * H]
                                for i in range(0, len(poli), 2)], np.float32)
                bentuk.append({"label": names.get(c, str(c)), "type": "polygon",
                               "pts": pts, "pts_asli": pts.tolist()})
            items.append({"img": ip, "shapes": bentuk, "W": W, "H": H,
                          "ann": lp, "issues": [], "split": split})
            peta[ip.name] = split
    return items, names, peta


def isi_versi(ds: Path, nomor: int, contoh: int = 12) -> dict:
    """
    Rincian satu versi untuk panel detail: jumlah per split, per kelas, dan
    beberapa nama berkas contoh untuk deretan thumbnail.

    Dibaca dari MANIFES.json kalau ada — jauh lebih murah daripada memindai
    puluhan ribu berkas hanya untuk menghitung. Kalau manifesnya hilang,
    jatuh ke memindai, karena kartu yang tidak bisa menyebutkan isinya lebih
    buruk daripada kartu yang lambat sekali.
    """
    d = dir_versi(ds, nomor)
    if not (d / "data.yaml").exists():
        # Folder berisi tapi tanpa data.yaml = pembuatannya tidak sampai
        # selesai (dulu: dua pekerjaan serentak saling menghapus, lihat
        # pesan_nomor). Dibedakan dari versi lama yang memang tidak pernah
        # punya berkas hasil: yang itu foldernya tidak ada sama sekali.
        # Tanpa pembedaan ini, versi yang rusak tampil seperti versi normal,
        # cuma tanpa contoh gambar -- dan halaman Training diam-diam tidak
        # menawarkannya tanpa satu pun keterangan kenapa.
        return {"rusak": True} if d.is_dir() and any(d.iterdir()) else {}
    jumlah = {}
    per_kelas: dict[str, int] = defaultdict(int)
    negatif = 0
    nama_kelas: list[str] = []
    yml = d / "data.yaml"
    for baris in yml.read_text(encoding="utf-8").splitlines():
        if baris.startswith("names:"):
            isi = baris.split(":", 1)[1].strip().strip("[]")
            nama_kelas = [x.strip().strip("'\"") for x in isi.split(",") if x.strip()]
    # Sadar pose, sama alasannya seperti di indeks_hasil: tanpa K, baris
    # YOLO-pose terbuang (K ganjil) atau terbaca sebagai poligon campur-aduk
    # (K genap), dan panel detail melaporkan seluruh versi "negatif".
    K = kpt_versi(ds, nomor)
    for s in SPLIT:
        ldir = d / s / "labels"
        berkas = sorted(ldir.glob("*.txt")) if ldir.is_dir() else []
        jumlah[s] = len(berkas)
        for p in berkas:
            lab = olah.baca_bentuk(p, K)
            if not lab:
                negatif += 1
            for b in lab:
                c = b["kelas"]
                per_kelas[nama_kelas[c] if c < len(nama_kelas) else str(c)] += 1
    # Contoh diambil merata dari train, bukan 12 pertama: dua belas berkas
    # pertama menurut abjad hampir selalu berasal dari satu gambar sumber yang
    # sama, dan deretannya jadi dua belas salinan yang mirip.
    gdir = d / "train" / "images"
    semua = sorted(p.name for p in gdir.glob("*.jpg")) if gdir.is_dir() else []
    langkah = max(1, len(semua) // max(contoh, 1))
    return {"jumlah": jumlah, "per_kelas": dict(per_kelas), "negatif": negatif,
            "objek": sum(per_kelas.values()), "byte": ukuran_versi(ds, nomor),
            "contoh": [f"train/images/{n}" for n in semua[::langkah][:contoh]]}


def berkas_versi(ds: Path, nomor: int, nama: str) -> Path | None:
    """
    Selesaikan `nama` di dalam folder versi, atau None kalau ia menunjuk keluar.

    Nama datang dari URL, jadi ia tidak boleh dipercaya. Yang menjaga di sini
    bukan penyaringan karakter melainkan resolve() lalu memeriksa hasilnya
    benar-benar berada di dalam folder versinya — satu-satunya cara yang tidak
    bisa diakali oleh `..%2f`, tautan simbolik, atau path absolut.
    """
    akar = dir_versi(ds, nomor).resolve()
    try:
        p = (akar / nama).resolve()
        p.relative_to(akar)
    except (ValueError, OSError):
        return None
    return p if p.is_file() else None
