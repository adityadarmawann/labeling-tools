"""
Pembelahan train/valid/test yang tidak membocorkan foto yang sama ke dua sisi.

MASALAHNYA
----------
Membelah per-gambar terdengar adil, tapi menghasilkan angka validasi palsu.
Foto yang diambil dua detik berselang — meja yang sama, cahaya yang sama,
produk fisik yang sama, tangan yang bergeser sedikit — praktis gambar yang
sama. Kalau satu masuk train dan satu masuk valid, model dinilai memakai
sesuatu yang sudah dia hafal.

Diukur pada dataset pengguna sendiri (paragon, 476 gambar): pengelompokan
lama `kunci_asal()` menghasilkan 476 grup untuk 476 gambar — yaitu nol
perlindungan, karena tiap gambar jadi grupnya sendiri. Seluruh datasetnya
diambil dalam SATU JAM.

Penyakit yang sama membuat model sirsak-v13 melaporkan mAP 0,9499 tapi 0/7
di ruang detektor sungguhan.

DUA LAPIS PERTAHANAN
--------------------
1. **Sesi pemotretan.** Gambar dari sesi yang sama tidak pernah terpisah
   split. Kuncinya dari stempel waktu di nama berkas.

2. **Kemiripan isi (dHash).** Lapis pertama tidak berguna kalau namanya acak
   — UUID, hash, nama dari sumber campur aduk. Karena itu isi gambarnya yang
   diperiksa, dan gambar valid/test yang punya kembaran di train DIPINDAHKAN
   ke train.

Kenapa dipindahkan, bukan dibuang: kriteria keluarnya sama persis, jadi
valid/test-nya identik dua-duanya — bedanya cuma datanya terbuang atau tidak.
Riset yang jadi acuan (Barz & Denzler 2020, "Purging CIFAR of Near-Duplicates")
membuang dari test karena train set CIFAR tidak boleh diubah; tujuan mereka
memperbaiki tolok ukur yang sudah dipakai ribuan makalah. Kita mengendalikan
kedua sisi, jadi membuang hanya merugikan tanpa menambah kebersihan.

Kenapa memindahkan harus DIULANG: gambar yang baru pindah ke train bisa
punya kembaran lain di test yang tadinya aman. Sekali jalan tidak cukup.

YANG SENGAJA TIDAK DILAKUKAN
----------------------------
Kembaran TIDAK digabungkan menjadi satu grup. Penggabungan bersifat transitif
— A~B dan B~C menyatukan A, B, C walau A dan C tidak mirip. Diukur pada
dataset sirsak, cara itu meruntuhkan 66-85% gambar jadi satu grup raksasa
sehingga rasio train/valid/test mustahil dipenuhi. Memindahkan mencapai
tujuan yang sama tanpa efek samping itu.
"""
from __future__ import annotations

import re
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

from . import olah_gpu
# Ambang "mendekati rasio" dipinjam dari export, bukan disalin: yang menilai
# dan yang memperbaiki harus memakai angka yang sama persis.
from .export import toleransi_rasio
from ..log import catat

log = catat("labelapp.split")

# Butuh sekurang-kurangnya sekian sesi sebelum sebuah granularitas dianggap
# layak. Di bawah ini train dan valid pasti berbagi kondisi pemotretan, dan
# angka validasinya akan optimistis walau pembelahannya sendiri benar.
MIN_SESI = 20

# Satu grup tidak boleh memuat lebih dari sekian bagian dataset; kalau
# melebihi, rasio yang diminta tidak mungkin dipenuhi.
MAKS_GRUP = 0.40

# Sisi petak dHash. 16 -> sidik jari 256 bit.
#
# Diukur 21 Agustus 2026 pada dua dataset yang sangat berbeda (paragon:
# 476 foto ponsel 4080x2296; botol-kaleng: 11.319 ekspor Roboflow 640x640),
# dengan kembaran BUATAN yang pasti benar (kompresi ulang q70/q50, ubah
# ukuran lewat 640, kecerahan +12%, potong 2%, geser 4 px) dan pasangan
# bukan-kembaran yang pasti benar (lintas kedua dataset):
#
#     8x8  (64 bit)   kembaran maks 14  ·  bukan-kembaran min 11  -> TUMPANG TINDIH
#     16x16 (256 bit) kembaran maks 65  ·  bukan-kembaran min 77  -> celah 12 bit
#
# Pada 64 bit tidak ada satu pun ambang yang menangkap seluruh kembaran
# tanpa ikut menangkap foto yang berbeda. Menyetel ambang di alat ukur
# sekasar itu hanya memilih jenis kesalahan mana yang mau ditanggung.
SISI_HASH = 16
BIT_HASH = SISI_HASH * SISI_HASH

# Ambang cadangan, dipakai hanya kalau kalibrasi tidak bisa dijalankan
# (mis. gambarnya tidak terbaca). Angka yang sebenarnya dipakai selalu
# diukur dari dataset yang bersangkutan — lihat kalibrasi_ambang().
#
# Satu angka tetap TIDAK cukup, dan ini terukur. Dengan pembanding yang
# benar (pasangan beda-sesi di dalam dataset yang sama):
#
#     paragon       kembaran p99  39  ·  beda-sesi p1  97  -> ambang 68
#     botol-kaleng  kembaran p99  47  ·  beda-sesi p1  51  -> ambang 48
#
# Memakai 72 untuk keduanya menguras botol-kaleng: 10% pasangan beda-sesi
# ikut tertangkap, dan valid tinggal 36 dari 11.319 gambar.
AMBANG_KEMBAR = 56

# Batas atas hasil kalibrasi. Lebih tinggi dari ini, foto yang benar-benar
# berbeda mulai ikut terseret dan valid/test terkuras tanpa alasan.
AMBANG_MAKS = 96

# Pemindahan diulang sampai tidak ada lagi yang pindah, bukan sampai
# sekian putaran. Batas ini semata penjaga supaya tidak berputar selamanya.
#
# Versi pertama berhenti di 5 putaran, dan pada paragon itu memotong sebelum
# selesai: 4 kembaran tetap tertinggal di valid, padahal justru itu yang
# hendak dicegah. Tiap putaran memindahkan gambar ke train, dan gambar yang
# baru pindah bisa punya kembaran lain yang tadinya aman — jadi yang benar
# adalah berhenti saat keadaannya tenang, bukan saat jatah putarannya habis.
MAKS_PUTARAN = 60

FASE = {
    "pindai": "Mengumpulkan gambar",
    "sesi": "Mengelompokkan per sesi pemotretan",
    "dhash": "Membaca isi gambar",
    "kalibrasi": "Mengukur ambang kemiripan dataset ini",
    "bagi": "Membagikan ke train/valid/test",
    "bersih": "Memindahkan kembaran keluar dari valid/test",
    "nilai": "Menilai kemandirian valid dan test",
    "selesai": "Selesai",
}


# ============================================================
# KEMAJUAN
# ============================================================
#
# Pola yang sama dengan impor: dict di memori plus rute polling. Pekerjaannya
# berjalan di thread lain, jadi permintaan HTTP-nya tidak menggantung.

_maju: dict[str, dict] = {}
_kunci = threading.Lock()


def catat_maju(kunci: str, **nilai) -> None:
    if kunci:
        with _kunci:
            _maju.setdefault(kunci, {}).update(nilai)


def kemajuan(kunci: str) -> dict:
    with _kunci:
        return dict(_maju.get(kunci) or {})


def bersihkan_maju(kunci: str) -> None:
    if kunci:
        with _kunci:
            _maju.pop(kunci, None)


class Dibatalkan(Exception):
    """Pengguna menghentikan pembelahan di tengah jalan."""


# ============================================================
# KUNCI SESI
# ============================================================

_RF = re.compile(r"\.rf\.")
_AUG = re.compile(r"_(aug|bal|p5[a-z]*|sw[a-z]*)\d*.*$", re.I)

# RUNTUN BERNOMOR: banyak berkas memakai satu prefiks yang sama lalu nomor
# urut. Penghasil utamanya ekstraksi video di aplikasi ini sendiri
# (`ekstraksi._nama_bebas`: `<slug nama video>-NNN.jpg`, lebar angka mengikuti
# jumlah frame dengan minimum 3, dan `-<k>` ditambahkan kalau namanya sudah
# terpakai), tapi polanya sengaja tidak mengikat ke situ: prefiksnya apa saja,
# dan pemisahnya `-` atau `_` supaya frame dari alat lain (`rekaman_0042.jpg`)
# ikut terbaca.
#
# Nama "runtun", bukan "video", karena yang benar-benar dikenali cuma
# runtunnya. Satu seri foto beruntun dari kamera juga runtun, dan
# mengelompokkannya memang perilaku anti-bocor yang benar: satu seri itu satu
# sesi. Jadi aturan ini tidak terikat pada satu projek atau satu alat.
_FRAME = re.compile(r"^(.+?)[-_](\d{3,})(?:-(\d+))?$")

# Sebuah prefiks baru dianggap runtun frame kalau sekurangnya sekian frame
# memakainya. Di bawah ini kemungkinan besar kebetulan: satu foto yang
# namanya memang berakhir angka bukan runtun video.
MIN_RUNTUN = 8


def stem_asli(nama: str) -> str:
    """Nama foto aslinya: hash Roboflow, sufiks augmentasi, dan penanda
    salinan dibuang."""
    s = _RF.split(str(nama))[0]
    s = re.sub(r"\.(jpg|jpeg|png|webp|bmp|tif|tiff)$", "", s, flags=re.I)
    s = re.sub(r"_(jpg|jpeg|png)$", "", s, flags=re.I)
    s = _AUG.sub("", s)
    s = re.sub(r"[-_ ]?(Copy|copy|salinan)$", "", s)
    s = re.sub(r"\s*\(\d+\)$", "", s)
    return s


def _stempel(s: str) -> tuple[str, str, str] | None:
    """(tanggal, jam, menit) dari nama berkas, atau None."""
    # 20240506_170457 / IMG_20240506_170457
    m = re.search(r"(?<!\d)(\d{8})[_-](\d{2})(\d{2})\d{2}(?!\d)", s)
    if m:
        return m.group(1), m.group(2), m.group(3)
    # 2024-05-06 17.04.57 / 2024-05-06T17:04
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})[ _T](\d{2})[.:]?(\d{2})", s)
    if m:
        return f"{m.group(1)}{m.group(2)}{m.group(3)}", m.group(4), m.group(5)
    # Tanggal saja
    m = re.search(r"(?<!\d)(20\d{6})(?!\d)", s)
    if m:
        return m.group(1), "", ""
    return None


def prefiks_runtun(nama: list[str]) -> frozenset[str]:
    """Prefiks nama berkas yang benar-benar satu runtun frame video.

    KENAPA INI ADA
    --------------
    Frame video tidak punya jam di namanya, hanya tanggal, jadi `_stempel`
    hanya menemukan tanggalnya dan `kunci_sesi` memulangkan `ts:<tanggal>`
    untuk SEMUA frame dari SEMUA video yang direkam hari itu. Sepuluh video
    yang berbeda runtuh jadi satu grup tak-terpisahkan.

    Terukur pada projek coca-cola: 800 frame dari 10 video jadi satu sesi
    `ts:20261113`. Grup itu memenuhi kuota valid sendirian, sehingga train
    berisi 99,9% foto katalog dan valid 96,7% frame video. Model dilatih pada
    satu jenis sumber lalu dinilai pada jenis yang lain: loss latih turun
    rapi (cls 4,100 ke 0,897) sementara mAP validasi 0,000 selama delapan
    epoch berturut.

    Satu video adalah satuan anti-bocor yang BENAR: frame-frame di dalamnya
    satu ruangan, satu cahaya, satu sesi. Yang salah adalah menyatukan video
    yang berbeda hanya karena tanggalnya sama.

    KENAPA DIBATASI PADA NAMA TANPA JAM
    -----------------------------------
    Nama yang memuat jam sudah ditangani stempel waktu, dan itu mekanisme
    yang dirancang untuk foto. Kalau runtun diterapkan di situ juga, nama
    foto katalog seperti `ades-1500ml_g20261207-133721-312` (angka terakhir
    itu milidetik, bukan nomor frame) bisa ikut tertangkap. Dibatasi begini,
    aturan ini hanya menyentuh kasus yang memang rusak dan tidak mengubah
    apa pun pada dataset yang namanya berstempel waktu lengkap.

    Runtun yang terlalu besar tidak perlu dijaga di sini: `rencanakan` sudah
    membubarkan grup mana pun yang melebihi MAKS_GRUP menjadi per-gambar,
    lalu menyerahkan perlindungannya ke pemeriksaan isi gambar.
    """
    kandidat: dict[str, set[int]] = defaultdict(set)
    for x in nama:
        s = stem_asli(x)
        t = _stempel(s)
        if t and t[1]:                  # ada jam -> stempel waktu per-foto
            continue
        m = _FRAME.match(s)
        if m:
            kandidat[m.group(1)].add(int(m.group(2)))
    return frozenset(p for p, no in kandidat.items() if len(no) >= MIN_RUNTUN)


def dari_runtun(nama: str, runtun: frozenset[str]) -> bool:
    """Apakah berkas ini anggota runtun bernomor yang dikenali.

    Dipisahkan dari `kunci_sesi` dengan sengaja: kunci sesi bisa BERUBAH
    (runtun yang melebihi MAKS_GRUP dibubarkan jadi per-gambar), sementara
    jenis sumbernya tidak berubah. Kalau jenis dibaca dari kunci sesi, runtun
    yang dibubarkan jadi tidak terhitung sama sekali, dan justru di keadaan
    itulah peringatan tukar-domain paling dibutuhkan.
    """
    if not runtun:
        return False
    m = _FRAME.match(stem_asli(nama))
    return bool(m) and m.group(1) in runtun


def kunci_sesi(nama: str, gran: str = "menit",
               runtun: frozenset[str] = frozenset()) -> str:
    """
    Kunci sesi pemotretan. Gambar sesesi tidak pernah terpisah split.

    Aturannya sengaja KETAT dan hanya mengenali penanda waktu. Mengelompokkan
    berdasarkan prefiks nama (mis. semua `img_00044` jadi sesi "img") terdengar
    masuk akal tapi salah arah: prefiks semacam itu konvensi penamaan SELURUH
    dataset, bukan sesi pemotretan. Diukur pada dataset sirsak, cara itu
    menyatukan 85% gambar jadi satu grup.

    Berkas tanpa penanda waktu menjadi sesinya sendiri. Itu bukan kelalaian:
    kemiripan nyata antar-berkas tetap tertangkap oleh dHash, yang tidak
    peduli namanya apa.
    """
    s = stem_asli(nama)
    t = _stempel(s)
    # Runtun frame menang atas stempel TANGGAL-SAJA: prefiks videonya lebih
    # khusus daripada tanggalnya, dan satu video itulah sesi yang sebenarnya.
    # Ia TIDAK menang atas stempel waktu lengkap; lihat prefiks_runtun().
    if runtun and not (t and t[1]):
        m = _FRAME.match(s)
        if m and m.group(1) in runtun:
            return "vid:" + m.group(1)
    if not t:
        return "file:" + s
    tgl, jam, menit = t
    if gran == "hari" or not jam:
        return "ts:" + tgl
    if gran == "jam":
        return f"ts:{tgl}_{jam}"
    return f"ts:{tgl}_{jam}{menit}"


def pilih_granularitas(nama: list[str], rasio=(0.8, 0.1, 0.1),
                       runtun: frozenset[str] = frozenset()) -> tuple[str, dict]:
    """
    Granularitas paling KASAR yang grup terbesarnya masih muat di split
    terkecil yang diminta.

    Kenapa otomatis: kedua skrip acuan mematoknya dan dua-duanya jadi salah di
    dataset yang lain. Sirsak memakai per-jam; dipakai di paragon — yang
    seluruhnya diambil dalam satu jam — hasilnya 1 grup dan pembelahan
    mustahil. Paragon memakai per-menit; dipakai di dataset yang terbentang
    berbulan-bulan, per-menit memecah sesi yang sebenarnya satu.

    Kenapa syaratnya "muat di split terkecil", bukan "sekurangnya sekian
    sesi": sesi tidak boleh dipecah, jadi satu grup yang lebih besar daripada
    kuota valid akan selalu melompatinya. Dinyatakan begitu, syaratnya
    mengikuti rasio yang benar-benar diminta alih-alih angka tetap yang
    kebetulan cocok di satu dataset.

    Kasar lebih aman daripada halus — makin kasar kuncinya, makin banyak foto
    yang dijaga tetap bersama — tapi hanya sampai batas itu. Terlalu kasar
    membuat rasio meleset tanpa menambah perlindungan yang berarti: dataset
    2.000 gambar dalam 200 sesi jadi 76:12:12 kalau dikunci per-hari, dan
    80:10:10 persis kalau per-jam.
    """
    n = max(len(nama), 1)
    aktif = [r for r in rasio if r > 0]
    muat = min(aktif) * n if aktif else n
    laporan = {}
    for g in ("hari", "jam", "menit"):
        c = Counter(kunci_sesi(n2, g, runtun) for n2 in nama)
        besar = max(c.values()) if c else 0
        laporan[g] = {"sesi": len(c), "terbesar": besar, "pct": besar / n}
        if besar <= muat:
            return g, laporan
    # Tidak ada yang layak. Yang paling halus dipakai, karena menolak sama
    # sekali berarti pengguna tidak bisa mengekspor apa pun — dan angkanya
    # tetap kita laporkan apa adanya.
    return "menit", laporan


# ============================================================
# dHASH
# ============================================================

_BIT = np.unpackbits(np.arange(256, dtype=np.uint8)[:, None], axis=1).sum(1).astype(np.uint8)


def _hash_dari(im: np.ndarray) -> np.ndarray:
    """dHash dari citra yang sudah di memori."""
    if im.ndim == 3:
        im = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    im = cv2.resize(im, (SISI_HASH + 1, SISI_HASH), interpolation=cv2.INTER_AREA)
    return np.packbits(im[:, 1:] > im[:, :-1])


def dhash(path) -> np.ndarray | None:
    """Sidik jari 256-bit dari gradien mendatar gambar kecil.

    Tahan terhadap perubahan ukuran, kompresi ulang, dan pergeseran kecerahan
    — persis tiga hal yang membuat dua salinan foto yang sama punya md5 beda.
    """
    im = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if im is None:
        return None
    return _hash_dari(im)


# Berapa banyak jarak dihitung sekaligus. Satu petak memakai
# tinggi x lebar x 32 byte, jadi batas ini menjaga pemakaian memori tetap
# di kisaran 64 MB berapa pun besar datasetnya.
SEL_PER_PETAK = 2_000_000


# Jarak Hamming ditulis ulang sebagai perkalian matriks:
#
#     hamming(a, b) = popcount(a) + popcount(b) - 2 * (a . b)
#
# Bentuk lamanya, _BIT[a XOR b].sum(2), harus mewujudkan satu larik
# (tinggi x lebar x 32) lalu membacanya lewat tabel — 32 byte lalu-lintas
# memori per pasangan, dengan pembacaan acak yang tidak bisa dipercepat cache.
# Bentuk matriksnya menyerahkan pekerjaan yang sama ke BLAS. Terukur pada
# 9.000 x 9.000 sidik berkorelasi: 7.709,9 ms -> 369,8 ms, yaitu 20,8x, dan
# hasilnya bit-identik karena seluruhnya bilangan bulat.
#
# Angka itu murni dari perubahan bentuk hitungannya, masih di CPU. GPU
# menambah 33,8x lagi di atasnya; lihat olah_gpu.jarak_terdekat_gpu.


def _buka_bit(petak: np.ndarray) -> np.ndarray:
    """Sidik terkemas -> matriks bit float32, siap dikalikan."""
    return np.unpackbits(petak, axis=1).astype(np.float32)


def _jarak_petak(blok: np.ndarray, acuan: np.ndarray) -> np.ndarray:
    """Jarak Hamming tiap baris `blok` ke baris `acuan` terdekat."""
    B, A = _buka_bit(blok), _buka_bit(acuan)
    skor = (B @ A.T) * 2 - A.sum(1)[None, :]
    return (B.sum(1) - skor.max(1)).astype(np.int32)


def cari_kembar(acuan: dict[int, np.ndarray], uji: dict[int, np.ndarray],
                ambang: int = AMBANG_KEMBAR) -> set[int]:
    """
    Indeks di `uji` yang punya kembaran di `acuan` (Hamming <= ambang).

    Dihitung menyeluruh, dalam petak-petak yang muat di memori.

    Versi sebelumnya memakai indeks banyak-pita: hash dipotong jadi ambang+1
    pita, dan dua hash berjarak <= ambang pasti sama persis di sekurangnya
    satu pita. Cara itu jauh lebih cepat, tapi menuntut jumlah pita lebih
    banyak daripada ambangnya — mustahil di sini, karena ambang 72 berarti
    73 pita sedangkan hash 256 bit hanya punya 32 byte.

    Melepasnya boleh, tetapi ALASAN yang dulu ditulis di sini keliru dan
    sudah diukur: "perbandingan menyeluruh selesai dalam hitungan menit" itu
    tidak benar. Pada mesin ini, hash acak, 12.000 x 12.000 sidik memakan
    13,9 detik — dan karena kerjanya kuadratik, sejuta gambar berarti sekitar
    26,7 JAM, bukan menit. Yang menyelamatkannya bukan indeks berpita,
    melainkan menulis ulang jaraknya sebagai perkalian matriks (lihat
    _jarak_petak), yang membuatnya 20,8x lebih cepat di CPU dan 705x di GPU.
    Dengan itu barulah kalimat "menukar menit demi ketepatan itu murah"
    benar-benar berlaku.
    """
    if not acuan or not uji:
        return set()
    lewat_gpu = olah_gpu.cari_kembar_gpu(acuan, uji, ambang)
    if lewat_gpu is not None:
        return lewat_gpu
    k_uji = list(uji)
    return {k_uji[i] for i in np.flatnonzero(jarak_terdekat(acuan, uji) <= ambang)}


# ============================================================
# KALIBRASI AMBANG
# ============================================================

# Perubahan yang PASTI menghasilkan gambar yang sama: kompresi ulang, ubah
# ukuran, dan geser kecerahan. Ketiganya benar-benar terjadi di jalur kerja
# ini — ekspor Roboflow mengompresi ulang dan mengubah ukuran, augmentasi
# menggeser kecerahan.
def _varian(im: np.ndarray) -> list[np.ndarray]:
    out = []
    ok, buf = cv2.imencode(".jpg", im, [int(cv2.IMWRITE_JPEG_QUALITY), 50])
    if ok:
        out.append(cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE))
    h, w = im.shape[:2]
    if w > 1:
        kecil = cv2.resize(im, (640, max(1, int(640 * h / w))))
        out.append(cv2.resize(kecil, (w, h)))
    out.append(np.clip(im.astype(np.int16) * 1.12, 0, 255).astype(np.uint8))
    # Perubahan bentuk ikut, dan ini yang paling menentukan: augmentasi
    # memotong dan menggeser, dan hasilnya masih foto yang sama. Tanpa
    # keduanya, kalibrasi pada dataset yang sudah 640x640 nyaris tidak
    # mengukur apa-apa — "ubah ukuran lewat 640" di sana tidak mengubah apa
    # pun, dan ambangnya tersetel jauh terlalu rendah.
    if h > 4 and w > 4:
        dy, dx = max(1, int(h * .02)), max(1, int(w * .02))
        out.append(cv2.resize(im[dy:h - dy, dx:w - dx], (w, h)))
        out.append(cv2.warpAffine(im, np.float32([[1, 0, 4], [0, 1, 4]]), (w, h)))
    return [o for o in out if o is not None]


# Berapa BAGIAN valid yang masih boleh hilang hanya karena salah tangkap.
#
# Di atas ini, tahap pemindahan kembaran tidak dijalankan: ia merugikan lebih
# banyak daripada yang dilindunginya.
MAKS_PORSI_SALAH = 0.25


def porsi_salah_pindah(laju: float | None, n_acuan: int) -> float | None:
    """Perkiraan bagian gambar valid yang dipindahkan karena KEKELIRUAN.

    KENAPA INI ADA
    --------------
    Ambang dikalibrasi dari pemisahan PER PASANGAN, lalu dipakai sebagai uji
    tetangga terdekat terhadap SELURUH train. Dua hal yang jauh berbeda, dan
    perbedaannya tidak pernah dihitung.

    Terukur pada projek coca-cola: pada ambang 41 bit, 2,2% pasangan foto
    berbeda sudah masuk ambang. Kecil, dan dari situ tampak tak berbahaya.
    Tetapi tiap gambar valid diuji terhadap sekitar 28.000 gambar train, jadi
    peluangnya menemukan SESUATU yang di bawah ambang menjadi

        1 - (1 - 0,022) ** 28.000  ~  1,0

    yaitu kepastian. Dan begitulah yang terjadi: 4.912 dari 5.127 gambar
    valid dipindahkan ke train, valid tinggal 1,0% dari yang diminta 10%, dan
    tak satu pun di antaranya benar-benar kembaran.

    Alasan lama untuk tetap memindahkan ditulis di `kalibrasi_ambang`: "foto
    berbeda yang salah tertangkap cuma pindah ke train, tidak ada yang
    hilang". Itu benar untuk SATU gambar. Kalau yang salah tertangkap hampir
    semuanya, yang hilang valid-nya sendiri, beserta seluruh kemampuan
    mengukur model.
    """
    if laju is None or n_acuan <= 0:
        return None
    if laju <= 0:
        return 0.0
    if laju >= 1:
        return 1.0
    # Dihitung di ruang log supaya tidak mendasar-nolkan pada n yang besar.
    return float(-np.expm1(n_acuan * np.log1p(-laju)))


def kalibrasi_ambang(items: list[dict], sidik: dict[int, np.ndarray],
                     sesi: list[str], contoh: int = 60) -> tuple[int, dict]:
    """
    Ambang untuk dataset INI, diukur dari dua distribusinya sendiri.

    Tidak ada satu angka yang benar untuk semua dataset, dan itu terukur:
    foto yang lebih kecil dan sudah lebih terkompresi kehilangan lebih banyak
    detail saat diproses ulang, sekaligus lebih mirip satu sama lain. Kedua
    hal itu menggeser ambang ke arah berlawanan, jadi keduanya harus diukur.

    **Yang wajib tertangkap** — beberapa foto dataset ini diproses ulang
    dengan perubahan yang PASTI tidak mengubah isinya. Semuanya masih foto
    yang sama, jadi jaraknya menandai batas bawah.

    **Yang wajib lolos** — pasangan dari SESI BERBEDA di dalam dataset ini.
    Sebagian memang kembaran, justru itu yang sedang diburu; karena itu yang
    dipakai persentil 1, bukan nilai terkecilnya.

    Pembandingnya harus dari dataset yang sama. Versi pertama memakai
    pasangan lintas-dataset (paragon lawan botol-kaleng) dan itu terlalu
    mudah — produk berbeda di ruangan berbeda memang berjauhan. Ambangnya
    tersetel 72, dan valid botol-kaleng terkuras jadi 36 dari 11.319 gambar.
    """
    kosong = (AMBANG_KEMBAR, {})
    if not items or not sidik:
        return kosong

    langkah = max(1, len(items) // max(contoh, 1))
    pos: list[int] = []
    dipakai = 0
    for it in items[::langkah][:contoh]:
        im = cv2.imread(str(it["img"]), cv2.IMREAD_GRAYSCALE)
        if im is None:
            continue
        h0 = _hash_dari(im)
        dipakai += 1
        for v in _varian(im):
            pos.append(int(_BIT[np.bitwise_xor(h0, _hash_dari(v))].sum()))
        del im
    if not pos:
        return kosong

    # Negatifnya nyaris gratis: sidik jarinya sudah dihitung semua.
    idx = list(sidik)[::max(1, len(sidik) // 200)][:200]
    neg = [int(_BIT[np.bitwise_xor(sidik[a], sidik[b])].sum())
           for i, a in enumerate(idx) for b in idx[i + 1:]
           if sesi[a] != sesi[b]]

    t_pos = float(np.percentile(pos, 99))
    t_neg = float(np.percentile(neg, 1)) if neg else None
    if t_neg is not None and t_neg > t_pos:
        usul, terpisah = int((t_pos + t_neg) / 2), True
    else:
        # Bertumpuk: foto berbeda di dataset ini sudah sedekat kembarannya.
        # Yang didahulukan adalah menangkap kembaran — kembaran yang lolos
        # menggelembungkan angka validasi diam-diam, sedangkan foto berbeda
        # yang salah tertangkap cuma pindah ke train, tidak ada yang hilang.
        usul, terpisah = int(t_pos), False
    ambang = max(1, min(AMBANG_MAKS, usul))
    # Berapa BAGIAN pasangan foto berbeda yang sudah masuk ambang ini.
    #
    # Inilah angka yang dulu tidak pernah dihitung, dan ketiadaannya yang
    # membuat tahap pemindahan menghukum nyaris seluruh valid. Persentil 1
    # saja tidak cukup: ia menjawab "seberapa dekat yang paling dekat",
    # bukan "seberapa sering keliru", dan yang kedua itu yang menentukan
    # akibatnya saat tiap gambar valid diuji terhadap puluhan ribu gambar
    # train.
    laju_salah = (float(np.mean(np.asarray(neg) <= ambang)) if neg else None)
    return ambang, {
        "dipotong": usul > AMBANG_MAKS,
        "laju_salah": laju_salah,
        "contoh": dipakai, "pasangan": len(pos), "pasangan_beda": len(neg),
        "kembaran_p99": t_pos, "kembaran_maks": int(max(pos)),
        "beda_p1": t_neg, "terpisah": terpisah,
        # Median dipakai sebagai patokan "jarak wajar" oleh nilai_kemandirian.
        "beda_median": float(np.median(neg)) if neg else None,
        "dipakai": ambang, "cadangan": AMBANG_KEMBAR,
    }


# ============================================================
# SEBERAPA MANDIRI VALID/TEST
# ============================================================

def jarak_terdekat(acuan: dict[int, np.ndarray],
                   uji: dict[int, np.ndarray]) -> np.ndarray:
    """Jarak tiap gambar `uji` ke gambar `acuan` yang PALING MIRIP."""
    if not acuan or not uji:
        return np.array([], dtype=np.int32)
    lewat_gpu = olah_gpu.jarak_terdekat_gpu(acuan, uji)
    if lewat_gpu is not None:
        return lewat_gpu
    A = np.array(list(acuan.values()), dtype=np.uint8)
    B = np.array(list(uji.values()), dtype=np.uint8)
    lebar = min(len(A), 32_768)
    tinggi = max(1, SEL_PER_PETAK // max(lebar, 1))
    out = np.full(len(B), 1 << 30, dtype=np.int32)
    for i in range(0, len(B), tinggi):
        sub = B[i:i + tinggi]
        for j in range(0, len(A), lebar):
            out[i:i + len(sub)] = np.minimum(out[i:i + len(sub)],
                                             _jarak_petak(sub, A[j:j + lebar]))
    return out


def nilai_kemandirian(sidik: dict[int, np.ndarray], hasil: dict[str, list[int]],
                      sesi: list[str], contoh: int = 200) -> dict:
    """
    Seberapa mandiri valid/test dari train, dibanding patokan yang setara.

    Kebocoran nol tidak berarti angka validasinya bisa dipercaya. Nol hanya
    berarti tidak ada yang melewati ambang; gambar valid masih bisa duduk
    tepat di atasnya — mirip, tapi tidak cukup mirip untuk dipindahkan.

    **Patokannya harus setara.** Versi pertama membandingkan jarak-terdekat
    gambar valid ke train dengan MEDIAN pasangan acak. Itu keliru: minimum
    atas ratusan gambar memang selalu jauh di bawah median pasangan acak,
    jadi skornya pasti di bawah 1 dan makin kecil setiap train membesar —
    artefak, bukan ukuran. Terbukti terbalik saat diuji: dataset yang seluruh
    fotonya nyaris sama justru mendapat skor LEBIH TINGGI.

    Yang dipakai sekarang: jarak-terdekat gambar TRAIN ke train lain dari
    sesi berbeda. Dua-duanya minimum atas kumpulan yang sama, jadi bisa
    dibandingkan.

        ~1,0  valid semandiri satu gambar train terhadap sesi train lain
        <1,0  valid lebih mirip train daripada train mirip dirinya sendiri
    """
    out: dict = {}
    train = [i for i in hasil["train"] if i in sidik]
    if not train:
        return out

    # Patokan: ambil sebagian train, cari tetangga terdekatnya di train yang
    # SESINYA BERBEDA. Sesi yang sama sengaja dibuang — gambar sesesi memang
    # nyaris kembar, dan memasukkannya membuat patokannya terlalu kecil.
    langkah = max(1, len(train) // max(contoh, 1))
    cuplik = train[::langkah][:contoh]
    dasar: list[int] = []
    A = np.array([sidik[i] for i in train], dtype=np.uint8)
    sesi_train = np.array([sesi[i] for i in train])
    for i in cuplik:
        beda = sesi_train != sesi[i]
        if not beda.any():
            continue
        d = _BIT[np.bitwise_xor(A[beda], sidik[i][None, :])].sum(1)
        dasar.append(int(d.min()))
    patokan = float(np.median(dasar)) if dasar else None
    out["patokan"] = patokan
    out["patokan_n"] = len(dasar)

    acuan = {i: sidik[i] for i in train}
    for split in ("valid", "test"):
        uji = {i: sidik[i] for i in hasil[split] if i in sidik}
        bagian = {"n": len(uji), "n_sesi": len({sesi[i] for i in hasil[split]})}
        d = jarak_terdekat(acuan, uji)
        if len(d):
            bagian["terdekat_median"] = float(np.median(d))
            bagian["terdekat_min"] = int(d.min())
            if patokan:
                bagian["kemandirian"] = float(np.median(d)) / patokan
        out[split] = bagian
    return out


# ============================================================
# PEMBELAHAN
# ============================================================

SPLIT = ("train", "valid", "test")


def _kelas_item(it: dict) -> Counter:
    return Counter(str(s.get("label")) for s in it.get("shapes") or [])


def _bagikan_kolam(grup: list[list[int]], kc: list[Counter], rasio,
                   ) -> dict[str, list[int]]:
    """
    Bagikan satu kolam grup ke train/valid/test.

    Valid dan test diisi LEBIH DULU, dari grup yang komposisi kelasnya paling
    mirip komposisi kolam. Kenapa: pada dataset dengan sedikit grup, sebagian
    grup homogen — satu menit pemotretan bisa berisi satu kelas saja.
    Pembagian serakah biasa menaruh grup homogen itu di test, dan hasilnya
    test yang isinya nyaris satu kelas: metrik yang tidak terbaca.
    """
    hasil: dict[str, list[int]] = {k: [] for k in SPLIT}
    if not grup:
        return hasil

    total = sum(len(g) for g in grup)
    semua = Counter()
    for c in kc:
        semua.update(c)
    urut_kelas = sorted(semua)
    prop = np.array([semua[k] for k in urut_kelas], float)
    prop = prop / max(prop.sum(), 1.0)

    kuota = {s: rasio[i] * total for i, s in enumerate(SPLIT)}
    aktif = [s for s in SPLIT if kuota[s] > 0] or ["train"]
    jml = {s: 0 for s in SPLIT}
    punya = {s: Counter() for s in SPLIT}
    milik: dict[int, str] = {}

    def penalti(tambah_ke: str | None = None, gi: int | None = None) -> float:
        """Seberapa jauh keadaan sekarang dari yang diminta.

        Dua hal dinilai bersamaan: ukuran tiap split terhadap kuotanya, dan
        komposisi kelasnya terhadap komposisi kolam. Menilai keduanya dalam
        SATU angka menghindari dua aturan yang saling menabrak — versi
        sebelumnya mengisi valid/test lebih dulu demi keseimbangan kelas, dan
        pada kolam yang cuma punya tiga grup itu membuat train kebagian
        paling sedikit: 15,8% objek untuk train, 56,8% untuk test.
        """
        nilai = 0.0
        for s in aktif:
            n_s = jml[s] + (len(grup[gi]) if s == tambah_ke else 0)
            nilai += abs(n_s / kuota[s] - 1.0)
            if not urut_kelas:
                continue
            c = punya[s] + kc[gi] if s == tambah_ke else punya[s]
            v = np.array([c.get(k, 0) for k in urut_kelas], float)
            # Split yang belum punya objek sama sekali dihitung menyimpang
            # penuh: itulah yang mendorong objek tersebar, bukan menumpuk.
            nilai += 2.0 if v.sum() <= 0 else float(np.abs(v / v.sum() - prop).sum())
        return nilai

    # KUOTA JADI BATAS, BUKAN CUMA TIMBANGAN
    # --------------------------------------
    # `penalti()` menilai ukuran dan komposisi kelas dalam satu angka, dan
    # pada kolam besar perbandingan keduanya tidak seimbang. Suku ukuran
    # dinormalkan oleh kuota, jadi satu sesi berisi 6 gambar menggeser
    # n_s/kuota[s] cuma 0,0002, sementara suku komposisi bisa bergeser
    # ratusan kali lebih besar. Akibatnya komposisi menang di SETIAP
    # keputusan dan ukuran praktis tidak ikut dihitung.
    #
    # Terukur pada kolam utama coca-cola (5.610 sesi, 34.367 gambar,
    # diminta 80:10:10). Tanpa suku komposisi, pembagian serakah yang sama
    # mendarat di 79,93 : 10,07 : 10,00 — jadi penilaian ukurannya sendiri
    # memang tepat. Dengan suku komposisi, 73,62 : 13,71 : 12,66. Enam poin
    # itu seluruhnya diambil dari train.
    #
    # Perbaikannya bukan mengecilkan bobot komposisi, sebab bobot yang pas
    # bergantung pada ukuran kolam dan tidak bisa dipatok sekali untuk
    # semua projek. Yang dipatok kuotanya: split yang sudah penuh berhenti
    # jadi tujuan selama masih ada split yang belum penuh. Komposisi tetap
    # yang memilih DI ANTARA split yang belum penuh, jadi penjagaan supaya
    # objek tersebar tidak hilang; yang dibatasi cuma BANYAKNYA.
    #
    # Batasnya tidak kaku melebihi satu sesi: grup yang melewati garis
    # penuh tetap diterima utuh, sebab sesi tidak boleh dipecah. Karena
    # grup besar ditempatkan lebih dulu, yang melewati garis selalu grup
    # kecil, dan kelebihannya tinggal pecahan persen.
    #
    # Grup besar ditempatkan lebih dulu: yang kecil masih bisa menambal sisa,
    # sedangkan grup besar yang datang belakangan hanya bisa merusak.
    for gi in sorted(range(len(grup)), key=lambda g: -len(grup[g])):
        layak = [s for s in aktif if jml[s] < kuota[s]] or aktif
        pilih = min(layak, key=lambda s: penalti(s, gi))
        milik[gi] = pilih
        jml[pilih] += len(grup[gi])
        punya[pilih].update(kc[gi])

    # Split yang diminta tapi kosong: selama grupnya cukup, tiap split wajib
    # kebagian sekurang-kurangnya satu. Valid atau test yang kosong tidak bisa
    # dipakai sama sekali, sedangkan rasio yang meleset masih bisa dibaca —
    # dan memang diperingatkan.
    if len(grup) >= len(aktif):
        for s in aktif:
            if jml[s]:
                continue
            sumber = [gi for gi, ke in milik.items()
                      if sum(1 for g2, k2 in milik.items() if k2 == ke) > 1]
            if not sumber:
                break
            gi = min(sumber, key=lambda g: abs(len(grup[g]) - kuota[s]))
            lama = milik[gi]
            jml[lama] -= len(grup[gi])
            punya[lama].subtract(kc[gi])
            milik[gi] = s
            jml[s] += len(grup[gi])
            punya[s].update(kc[gi])

    # TIAP KELAS HARUS MUNCUL DI TIAP SPLIT YANG DIMINTA
    # ---------------------------------------------------
    # Komposisi kelas sudah ikut dinilai `penalti()`, tapi itu dorongan
    # lunak: ia menimbang selisih proporsi, dan selisih untuk kelas yang
    # jumlahnya kecil hampir tidak terasa di samping selisih ukuran split.
    # Jadi kelas kecil tetap bisa habis di satu sisi tanpa satu pun langkah
    # yang melanggar aturan.
    #
    # Terukur pada projek coca-cola: valid tidak memuat satu pun
    # `pet_coca-cola`, kelas yang justru jadi nama projeknya. AP kelas itu
    # tidak terdefinisi, jadi mAP dihitung tanpa dia dan angkanya tampak
    # wajar: tidak ada yang kelihatan salah dari layar.
    #
    # Di sini syaratnya dijadikan KERAS, bukan ditimbang. Sebuah split yang
    # tidak memuat kelas K tidak bisa mengukur K sama sekali, berapa pun
    # gambar yang ia punya, dan itu kerugian yang tidak sebanding dengan
    # rasio yang meleset beberapa persen.
    #
    # Yang dipindah grup TERKECIL yang menyumbang kelas itu, supaya rasionya
    # terganggu sesedikit mungkin. Dan tidak pernah memindah grup yang
    # membuat split ASALNYA kehilangan sebuah kelas: menutup satu lubang
    # dengan menggali lubang lain bukan perbaikan.
    if urut_kelas and len(grup) >= len(aktif):
        def _aman(gi: int, dari: str) -> bool:
            """Pindah ini tidak mengosongkan kelas apa pun dari `dari`."""
            return all(punya[dari].get(k, 0) > n
                       for k, n in kc[gi].items() if n > 0)

        # Memindah bisa membuka lubang baru di tempat lain, jadi diulang.
        # Batasnya jumlah kelas: tiap putaran menutup sekurangnya satu lubang
        # atau berhenti, jadi ia tidak bisa berputar selamanya.
        for _ in range(len(urut_kelas) + 1):
            berubah = False
            for s in aktif:
                for k in urut_kelas:
                    if punya[s].get(k, 0) > 0 or semua.get(k, 0) <= 0:
                        continue
                    calon = [gi for gi in range(len(grup))
                             if kc[gi].get(k, 0) > 0 and milik[gi] != s
                             and _aman(gi, milik[gi])]
                    if not calon:
                        continue
                    gi = min(calon, key=lambda g: (len(grup[g]),
                                                   -kc[g].get(k, 0)))
                    lama = milik[gi]
                    jml[lama] -= len(grup[gi])
                    punya[lama].subtract(kc[gi])
                    milik[gi] = s
                    jml[s] += len(grup[gi])
                    punya[s].update(kc[gi])
                    berubah = True
            if not berubah:
                break

    for gi, s in milik.items():
        hasil[s].extend(grup[gi])
    return hasil


def _bagikan(grup: list[list[int]], item: list[dict], rasio,
             dari_vid: list[bool] | None = None) -> dict[str, list[int]]:
    """
    Bagikan grup sesi, dengan contoh negatif dibagi sebagai kolam TERPISAH.

    Kenapa dipisah: pengisian valid/test memilih grup yang komposisi kelasnya
    paling mewakili. Pada dataset yang baru sebagian dilabeli, "paling
    mewakili" sama artinya dengan "yang ada labelnya" — dan grup berlabel
    habis terserap ke valid/test lebih dulu. Diukur pada paragon (476 gambar,
    87 beranotasi): SELURUH 95 objek mendarat di valid+test dan train dapat
    nol objek. Model yang dilatih dari situ tidak belajar apa pun.

    Membelah dua kolam dengan rasio yang sama menyelesaikannya sekaligus
    menjaga porsi contoh negatif tetap seragam di ketiga split — yang memang
    harus dijaga, karena label kosong di sini disengaja, bukan pekerjaan
    yang belum selesai.

    JENIS SUMBER DIBELAH SEBAGAI KOLAM TERPISAH JUGA
    ------------------------------------------------
    Alasannya sama bentuknya, akibatnya lebih parah. Satu runtun direkam
    sekali jalan, di satu tempat, dengan satu cahaya. Kalau SELURUH runtun
    jatuh ke satu sisi, yang dihasilkan bukan "train dan valid tanpa bocor"
    melainkan TUKAR DOMAIN: model belajar satu keadaan lalu dinilai di
    keadaan yang lain.

    Terukur pada projek coca-cola v2: train 99,93% foto non-runtun, valid
    96,68% gambar runtun. Loss latih turun bersih sementara mAP validasi
    0,000 selama delapan epoch berturut. Angka itu tidak mengukur mutu model,
    ia mengukur jarak antar-keadaan.

    Catatan penting supaya tidak salah dibaca kemudian: di projek itu yang
    runtun JUSTRU bukan domain produksi. Foto non-runtunnya diambil di dalam
    ruang detektor (lampu LED ungu, talang merah, 640x640), sedangkan
    runtunnya direkam di rak swalayan dan di lantai (478x850). Jadi modelnya
    dilatih di keadaan yang benar lalu DINILAI di keadaan yang salah. Arahnya
    bisa terbalik di projek lain, dan pemisahan di sini memang tidak
    menebak-nebak arah: ia hanya menjaga kedua keadaan terwakili di ketiga
    split, dan membiarkan orangnya yang memutuskan mana yang jadi penggaris.

    Membelahnya per kolam menjamin tiap split kebagian porsi yang sama dari
    kedua keadaan, tanpa satu pun sesi menyeberang split.

    `dari_vid` kosong berarti tidak ada runtun frame yang dikenali, dan
    kolamnya kembali persis seperti sebelum ini ada.
    """
    kc = [Counter() for _ in grup]
    for gi, g in enumerate(grup):
        for i in g:
            kc[gi].update(_kelas_item(item[i]))

    dv = dari_vid or [False] * len(item)
    kolam: dict[tuple[bool, bool], list[int]] = defaultdict(list)
    for gi, g in enumerate(grup):
        # Grup ikut JENIS MAYORITAS anggotanya. Grup campuran hampir tidak
        # ada (frame video punya kunci sesinya sendiri), tapi bisa muncul
        # kalau sebuah video terlalu sedikit frame-nya untuk dikenali runtun
        # dan ikut terkelompok ke stempel tanggal bersama foto biasa.
        vid = sum(1 for i in g if dv[i]) * 2 > len(g)
        kolam[(bool(kc[gi]), vid)].append(gi)

    hasil: dict[str, list[int]] = {k: [] for k in SPLIT}
    # Urutan kolam dipatok supaya hasilnya bisa diulang persis.
    for kunci in sorted(kolam):
        isi = kolam[kunci]
        bagian = _bagikan_kolam([grup[gi] for gi in isi],
                                [kc[gi] for gi in isi], rasio)
        for s in SPLIT:
            hasil[s].extend(bagian[s])
    return hasil


# Sebanyak apa gambar calon diperiksa sekaligus saat penyaringan.
#
# Penyaringan adalah satu perkalian matriks per petak, jadi yang menentukan
# ongkosnya jumlah petak, bukan jumlah sesi: 5.966 sesi diperiksa satu-satu
# memakan 250 detik, diperiksa dalam petak 4.000 gambar memakan 6 detik.
ISI_PER_PETAK = 4000

# Batas sesi yang boleh benar-benar DIPINDAHKAN sesudah lolos penyaringan.
# Bukan batas pemeriksaan: seluruh calon selalu disaring, supaya laporan
# "tidak ada sesi yang bebas kembaran" hanya diucapkan kalau memang seluruh
# sesi sudah diperiksa.
ISI_MAKS_COBA = 4000


def _calon_bersih(train: list[int], sidik: dict[int, np.ndarray],
                  grup: list[list[int]], calon: list[int], ambang: int,
                  per_petak: int = ISI_PER_PETAK) -> tuple[list[int], dict]:
    """Calon yang tak punya kembaran di train DI LUAR petaknya sendiri.

    Dihitung per petak, bukan per sesi. Sesi diperiksa satu-satu kalau tiap
    pemeriksaannya |sesi| x |train|, dan 5.966 sesi berarti 250 detik; dalam
    petak, seluruhnya satu lintasan atas |calon| x |train| dan selesai dalam
    hitungan detik. Yang tersisa belum terperiksa cuma kembaran ANTAR-calon
    di petak yang sama, dan itu diperiksa persis sebelum tiap pemindahan,
    petak demi petak, dengan acuan yang kecil.

    Mengembalikan daftar indeks grup yang lolos, dan peta grup -> isi petaknya
    (dipakai pemeriksaan pamungkas itu).
    """
    bersih: list[int] = []
    petak_isi: dict[int, set[int]] = {}
    # Dihitung SEKALI. Versi pertama menulis `if k in set(train) - set_isi`
    # di dalam pemahaman dict, dan Python menghitung ulang seluruh himpunan
    # itu untuk setiap gambar: 35.874 gambar x 35.000 anggota per petak.
    sidik_train = {i: sidik[i] for i in train if i in sidik}
    i = 0
    while i < len(calon):
        petak: list[int] = []
        isi: list[int] = []
        while i < len(calon) and (not petak or len(isi) < per_petak):
            petak.append(calon[i])
            isi.extend(grup[calon[i]])
            i += 1
        set_isi = set(isi)
        luar = {k: v for k, v in sidik_train.items() if k not in set_isi}
        kena = cari_kembar(luar, {k: sidik[k] for k in isi if k in sidik},
                           ambang)
        for gi in petak:
            if any(k in kena for k in grup[gi]):
                continue
            bersih.append(gi)
            petak_isi[gi] = set_isi
    return bersih, petak_isi


def isi_ulang_rasio(hasil: dict[str, list[int]], sidik: dict[int, np.ndarray],
                    grup: list[list[int]], kelas: list[Counter], rasio,
                    ambang: int, maks_coba: int = ISI_MAKS_COBA) -> dict:
    """
    Kembalikan sesi dari train ke valid/test sampai rasionya mendekati minta.

    KENAPA INI ADA
    --------------
    Pembagian di `_bagikan` memilih sesi tanpa tahu isi gambarnya. Sesudah
    itu pemeriksaan sidik jari mencabut setiap gambar valid/test yang ternyata
    kembaran gambar di train. Dua tahap itu benar sendiri-sendiri, tapi
    gabungannya tidak pernah membereskan akibatnya: valid yang diminta 10%
    bisa tinggal 0,4%, dan yang dilakukan sistem cuma menerangkannya.

    Terukur pada projek coca-cola, 35.874 gambar, diminta 80:10:10: yang
    terjadi 99,1 : 0,4 : 0,4, karena 4.738 dari 4.897 gambar valid dan 4.379
    dari 4.535 gambar test dipindahkan ke train. Padahal pencabutan itu hanya
    menyatakan "sesi INI kembaran train" -- bukan "tidak ada sesi lain yang
    bisa dipakai". Di sini sesi lain itu dicari.

    SYARAT YANG DIPEGANG
    --------------------
    Satu sesi hanya dipindahkan kalau ketiganya terpenuhi:

    1. Sesinya UTUH di train. Memindahkan sebagian sesi memecah sesi, dan
       sesi yang terpecah antar-split persis kebocoran yang dihindari.
    2. Tiap gambarnya punya sidik jari dan tak satu pun berkembaran dengan
       gambar yang TETAP di train. Gambar yang sidik jarinya tak terbaca
       ditolak: tidak terperiksa bukan sama dengan aman.
    3. Train tidak kehilangan kelas terakhirnya. Kelas yang hilang dari train
       berarti model tidak pernah melihatnya, dan itu lebih merusak daripada
       rasio yang meleset.

    Jadi tahap ini tidak pernah bisa menambah kebocoran: yang masuk valid/test
    justru gambar yang sudah dibuktikan bukan kembaran train. Kalau dataset
    memang tidak punya sesi mandiri, tak ada yang dipindahkan dan angkanya
    dilaporkan apa adanya -- itu jawaban yang benar, bukan kegagalan.

    SELURUH CALON DISARING, BUKAN SEBAGIANNYA
    -----------------------------------------
    Rancangan pertama memeriksa sesi satu-satu dengan jatah 400 percobaan.
    Pada coca-cola jatah itu habis sesudah menyentuh 400 dari 5.966 sesi, dan
    laporannya tetap berbunyi "tidak ada sesi yang bebas kembaran" -- kalimat
    yang belum diperiksa untuk 94% datanya. Sekarang penyaringannya menyeluruh
    dan `mentok` menyatakan terang-terangan kalau yang berhenti itu jatah
    pemindahannya, bukan datanya.
    """
    n = sum(len(hasil[s]) for s in SPLIT)
    lap = {"valid": 0, "test": 0, "dicoba": 0, "tolak_kembar": 0,
           "tolak_kelas": 0, "tolak_sidik": 0, "calon": 0, "bersih": 0,
           "mentok": False}
    if not n or not sidik:
        return lap

    di = {i: s for s in SPLIT for i in hasil[s]}
    # Hanya sesi yang UTUH di train. Sesi yang sebagian sudah di valid/test
    # (akibat pencabutan kembaran) dilewati: memindahkan sisanya tidak
    # menyatukannya kembali, hanya memindah belahannya.
    calon = [gi for gi, g in enumerate(grup)
             if g and all(di.get(i) == "train" for i in g)]
    lap["calon"] = len(calon)
    # Sidik jari yang tak terbaca ditolak di sini, sebelum penyaringan:
    # ketiadaannya bukan sesuatu yang bisa dibuktikan aman.
    utuh = [gi for gi in calon if all(i in sidik for i in grup[gi])]
    lap["tolak_sidik"] = len(calon) - len(utuh)
    if not utuh:
        return lap

    bersih, petak_isi = _calon_bersih(hasil["train"], sidik, grup, utuh,
                                      ambang)
    lap["bersih"] = len(bersih)
    lap["tolak_kembar"] = len(utuh) - len(bersih)
    if not bersih:
        return lap

    punya_train = Counter()
    for i in hasil["train"]:
        punya_train.update(kelas[i])

    target = {s: rasio[si] * n for si, s in enumerate(SPLIT)}
    sisa = set(bersih)
    coba = 0
    # Kelas apa saja yang ADA di dataset, dan apa saja yang sudah dipunyai
    # tiap split. Dipakai memilih sesi mana yang dipulangkan: kalau valid
    # belum memuat sebuah kelas, sesi yang membawanya lebih berharga daripada
    # sesi yang cuma menambah jumlah. Kelas yang tidak ada di valid membuat AP
    # kelas itu tidak terdefinisi, jadi mAP dihitung tanpa dia dan angkanya
    # tampak wajar padahal ada yang tidak terukur sama sekali.
    semua_kelas = Counter()
    for k in kelas:
        semua_kelas.update(k)
    punya_tujuan = {s: Counter() for s in SPLIT}
    for s in SPLIT:
        for i in hasil[s]:
            punya_tujuan[s].update(kelas[i])

    def _kurang(s: str) -> float:
        return target[s] - len(hasil[s])

    # Dihitung sekali per sesi, bukan tiap putaran pemilihan.
    kelas_grup = {}
    for gi in sisa:
        c = Counter()
        for i in grup[gi]:
            c.update(kelas[i])
        kelas_grup[gi] = c

    def _nilai(gi: int, tujuan: str, k: float) -> tuple:
        """Sesi yang paling menolong dulu, lalu yang ukurannya paling pas."""
        belum = sum(1 for kk, v in kelas_grup[gi].items()
                    if v > 0 and not punya_tujuan[tujuan].get(kk, 0)
                    and semua_kelas.get(kk, 0) > 0)
        return (-belum, abs(len(grup[gi]) - k), gi)

    while coba < maks_coba:
        # Yang paling tertinggal dilayani lebih dulu, dan hanya selama
        # ketertinggalannya masih di luar toleransi.
        butuh = [s for s in ("valid", "test")
                 if rasio[SPLIT.index(s)] > 0
                 and _kurang(s) > toleransi_rasio(rasio[SPLIT.index(s)]) * n]
        if not butuh or not sisa:
            break
        s = max(butuh, key=_kurang)
        k = _kurang(s)
        # Yang membawa kelas yang belum ada di tujuan lebih dulu, lalu yang
        # ukurannya paling dekat dengan kekurangannya supaya tidak melewati
        # target lalu merusak rasio dari arah sebaliknya.
        gi = min(sisa, key=lambda g: _nilai(g, s, k))
        sisa.discard(gi)
        coba += 1
        lap["dicoba"] = coba
        g = grup[gi]
        sg = set(g)

        # Train tidak boleh kehilangan kelas terakhirnya.
        isi_g = Counter()
        for i in g:
            isi_g.update(kelas[i])
        if any(punya_train.get(kk, 0) <= v for kk, v in isi_g.items() if v > 0):
            lap["tolak_kelas"] += 1
            continue
        # Pemeriksaan pamungkas, dan satu-satunya yang menentukan boleh atau
        # tidak: kembaran ANTAR-calon di petak yang sama, yang penyaringan
        # tadi memang tidak menjangkaunya. Acuannya sekecil satu petak, dan
        # dibatasi yang masih benar-benar di train, sebab calon yang sudah
        # pindah bukan lagi sumber kebocoran.
        tetap = {i: sidik[i] for i in petak_isi.get(gi, ())
                 if i not in sg and di.get(i) == "train" and i in sidik}
        if cari_kembar(tetap, {i: sidik[i] for i in g}, ambang):
            lap["tolak_kembar"] += 1
            continue

        hasil["train"] = [i for i in hasil["train"] if i not in sg]
        hasil[s].extend(sorted(g))
        for i in g:
            di[i] = s
        punya_train.subtract(isi_g)
        punya_tujuan[s].update(isi_g)
        lap[s] += len(g)
    else:
        lap["mentok"] = bool(sisa)
    for s in SPLIT:
        hasil[s].sort()
    return lap

def rencanakan(items: list[dict], rasio=(0.8, 0.1, 0.1), *,
               kunci: str = "", batal=None, pakai_dhash: bool = True) -> dict:
    """
    Susun rencana pembelahan lengkap dengan diagnosanya.

    Tidak menyentuh satu berkas pun — yang dikembalikan hanya peta
    `nama berkas -> split` beserta angka-angka untuk dinilai pengguna
    SEBELUM ekspor dijalankan.
    """
    def cek():
        if batal is not None and batal():
            raise Dibatalkan()

    n = len(items)
    t0 = time.monotonic()
    log.info("splitting mulai: %s gambar, rasio %s, akun %r",
             f"{n:,}", ":".join(f"{x:.0%}"[:-1] for x in rasio), kunci or "-")
    catat_maju(kunci, fase="pindai", n=0, total=n, persen=0.0)
    cek()

    nama = [it["img"].name for it in items]
    peringatan: list[str] = []

    # -- 1. sesi
    catat_maju(kunci, fase="sesi", persen=5.0)
    runtun = prefiks_runtun(nama)
    gran, laporan = pilih_granularitas(nama, rasio, runtun)
    sesi = [kunci_sesi(x, gran, runtun) for x in nama]
    # Dicatat SEBELUM grup apa pun dibubarkan; lihat dari_runtun().
    frame_vid = [dari_runtun(x, runtun) for x in nama]
    gbr_vid = sum(frame_vid)
    tanpa_stempel = sum(1 for s in sesi if s.startswith("file:"))

    peta_sesi: dict[str, list[int]] = defaultdict(list)
    for i, s in enumerate(sesi):
        peta_sesi[s].append(i)

    # Stempel waktu yang memuat sebagian besar dataset BUKAN sesi pemotretan.
    #
    # Tidak semua gambar datang dari kamera sendiri. Bundel unduhan, ekspor
    # ulang, dan berkas yang diberi nama massal sering memakai satu stempel
    # waktu yang sama untuk seluruh isinya — waktu mengunduhnya, bukan waktu
    # memotretnya. Dipercaya begitu saja, seluruh dataset jadi satu grup
    # tak-terpisahkan: terukur train 100%, valid 0, test 0.
    #
    # Sesi pemotretan sungguhan tidak pernah sebesar itu (paragon: terbesar
    # 13,9%). Jadi grup sebesar ini dipecah jadi per-gambar, dan
    # perlindungannya diserahkan sepenuhnya ke pemeriksaan isi gambar —
    # persis seperti berkas tanpa stempel waktu, yang memang sudah bekerja.
    batch = [k for k, v in peta_sesi.items() if n and len(v) / n > MAKS_GRUP]
    if batch:
        n_batch = sum(len(peta_sesi[k]) for k in batch)
        for k in batch:
            for i in peta_sesi.pop(k):
                sesi[i] = f"file:{items[i]['img'].name}"
                peta_sesi[sesi[i]].append(i)
        vid_batch = [k for k in batch if k.startswith("vid:")]
        if vid_batch:
            peringatan.append(
                f"{n_batch} gambar berasal dari {len(vid_batch)} runtun bernomor "
                f"(biasanya satu video) yang masing-masing memuat lebih dari "
                f"{100 * MAKS_GRUP:.0f}% dataset. Runtun sebesar itu tidak bisa "
                f"dijaga utuh tanpa membuat rasio mustahil, jadi anggotanya "
                f"dipisah dan yang menjaga seluruhnya pemeriksaan isi gambar. "
                f"Perbaikan sungguhannya: rekam video yang lebih banyak dan "
                f"lebih pendek, atau pecah serinya.")
        else:
            peringatan.append(
                f"{n_batch} gambar memakai satu stempel waktu yang sama persis. "
                f"Itu ciri berkas hasil unduhan atau penamaan massal, bukan sesi "
                f"pemotretan, jadi stempelnya diabaikan dan yang menjaga "
                f"seluruhnya pemeriksaan isi gambar.")

    grup = list(peta_sesi.values())
    besar = max((len(g) for g in grup), default=0)

    n_vid = sum(1 for k in peta_sesi if k.startswith("vid:"))
    log.info("sesi: granularitas %s, %s sesi, terbesar %s (%.1f%%), "
             "%s tanpa stempel waktu, %s runtun dikenali (%s gambar, %s grup utuh)",
             gran, f"{len(peta_sesi):,}", f"{besar:,}",
             100.0 * besar / max(n, 1), f"{tanpa_stempel:,}",
             len(runtun), f"{gbr_vid:,}", n_vid)
    if len(peta_sesi) < MIN_SESI:
        peringatan.append(
            f"Hanya {len(peta_sesi)} sesi foto untuk {n} gambar. Train dan valid "
            f"pasti berbagi kondisi pemotretan yang sama, jadi angka validasi "
            f"akan tetap optimistis. Perbaikan sungguhannya: foto ulang di "
            f"hari, tempat, atau cahaya yang berbeda, lalu jadikan itu test.")
    if n and besar / n > MAKS_GRUP:
        peringatan.append(
            f"Satu sesi memuat {100 * besar / n:.0f}% dataset, jadi rasio yang "
            f"diminta tidak mungkin dipenuhi persis.")
    if tanpa_stempel == n and n:
        peringatan.append(
            "Tidak ada nama berkas yang memuat stempel waktu, jadi "
            "pengelompokan sesi tidak memberi perlindungan apa pun. "
            "Seluruhnya bergantung pada pemeriksaan isi gambar.")
    cek()

    # -- 2. bagikan
    catat_maju(kunci, fase="bagi", persen=10.0)
    hasil = _bagikan(grup, items, rasio, frame_vid)
    # Ukuran SEBELUM kembaran dipindahkan. Tanpa ini, rasio yang meleset
    # akibat pemindahan akan dilaporkan seolah salah pembagian sesi — dan
    # pengguna mencari-cari sebab di tempat yang salah.
    sebelum = {s: len(hasil[s]) for s in SPLIT}
    # Kelas yang ADA di tiap split sebelum kembaran dipindahkan. Dipakai di
    # akhir untuk membedakan dua sebab yang perbaikannya berbeda jauh:
    # pembagian yang memang tidak bisa menjangkaunya (sesi kelas itu terlalu
    # sedikit), lawan kelas yang tadinya ada lalu hilang karena gambarnya
    # ternyata kembaran gambar di train.
    kelas_sebelum = {s: {k for k in sum((_kelas_item(items[i])
                                         for i in hasil[s]), Counter())}
                     for s in SPLIT}
    # Berapa SESI yang memuat tiap kelas. Inilah batas kerasnya: kelas yang
    # cuma ada di satu sesi tidak mungkin muncul di tiga split, sebab sesi
    # tidak boleh dipecah dan memecahnya persis kebocoran yang dihindari.
    # Angka ini yang bisa ditindaklanjuti orang, bukan "kelasnya tidak ada".
    sesi_kelas: dict[str, set[str]] = defaultdict(set)
    for i, it in enumerate(items):
        for k in _kelas_item(it):
            sesi_kelas[k].add(sesi[i])
    cek()

    # -- 3. dHash, kalibrasi, lalu pindahkan kembaran keluar dari valid/test
    dipindah = {"valid": 0, "test": 0}
    isi = {"valid": 0, "test": 0, "dicoba": 0, "tolak_kembar": 0,
           "tolak_kelas": 0, "tolak_sidik": 0, "calon": 0, "mentok": False}
    terbaca = 0
    kalib: dict = {}
    mandiri: dict = {}
    ambang = AMBANG_KEMBAR
    if pakai_dhash and n:
        catat_maju(kunci, fase="dhash", n=0, total=n, persen=10.0)
        H: dict[int, np.ndarray] = {}
        # Langkah laporan mengikuti besar datasetnya, bukan angka tetap.
        # Dengan patokan tetap 50, dataset 40 gambar hanya melapor sekali dan
        # bilahnya tampak diam; dataset sejuta melapor 20.000 kali tanpa ada
        # yang bisa membedakannya. Sekitar 200 laporan pas untuk keduanya.
        langkah = max(1, n // 200)
        for k, it in enumerate(items):
            h = dhash(it["img"])
            if h is not None:
                H[k] = h
            if k % langkah == 0:
                cek()
                # Pembacaan gambar mendominasi waktu kerjanya, jadi ia yang
                # mengisi sebagian besar bilah: 10% -> 74%.
                catat_maju(kunci, n=k + 1, total=n,
                           persen=10.0 + 64.0 * (k + 1) / n)
        terbaca = len(H)
        log.info("sidik jari: %s dari %s gambar terbaca dalam %.0f dtk",
                 f"{terbaca:,}", f"{n:,}", time.monotonic() - t0)
        if terbaca < n:
            log.warning("%s gambar TIDAK terbaca dan tidak ikut diperiksa "
                        "kemiripannya", f"{n - terbaca:,}")
        cek()

        # Kalibrasi SESUDAH sidik jarinya jadi: separuh bahannya — pasangan
        # foto beda-sesi — sudah tersedia gratis di situ.
        catat_maju(kunci, fase="kalibrasi", persen=76.0)
        ambang, kalib = kalibrasi_ambang(items, H, sesi)
        log.info("kalibrasi: ambang %s bit dari %s (kembaran p99 %s, "
                 "beda-sesi p1 %s, %s foto contoh, terpisah=%s)",
                 ambang, BIT_HASH,
                 f"{kalib.get('kembaran_p99', 0):.0f}",
                 "-" if kalib.get("beda_p1") is None else f"{kalib['beda_p1']:.0f}",
                 kalib.get("contoh", 0), kalib.get("terpisah"))
        if kalib.get("dipotong"):
            peringatan.append(
                f"Foto dataset ini berubah sangat jauh saat diproses ulang "
                f"({kalib['kembaran_p99']:.0f} bit dari {BIT_HASH}), jadi ambang "
                f"yang diperlukan melampaui batas aman {AMBANG_MAKS}. Ambangnya "
                f"dipatok di {AMBANG_MAKS} dan sebagian kembaran bisa lolos.")
        elif kalib and not kalib.get("terpisah"):
            peringatan.append(
                f"Foto dataset ini terlalu mirip satu sama lain untuk dipisahkan "
                f"dengan pasti: jarak antar-foto dari sesi berbeda sudah sedekat "
                f"jarak antara satu foto dan hasil olah ulangnya sendiri. Ambang "
                f"{ambang} bit dipilih untuk mendahulukan menangkap kembaran.")
        cek()

        # Apakah ambang ini masih layak dipakai MEMINDAHKAN gambar.
        #
        # Ambangnya dikalibrasi dari pemisahan per pasangan, tetapi dipakai
        # sebagai uji tetangga terdekat terhadap seluruh train. Lihat
        # porsi_salah_pindah: pada coca-cola laju salah 2,2% per pasangan
        # berarti kepastian salah ketika dikali 28.000 perbandingan, dan
        # valid terkuras jadi 1,0% tanpa satu pun kembaran sungguhan
        # tertangkap.
        #
        # Kalau begitu keadaannya, tahap ini DILEWATI. Yang menjaga tinggal
        # pengelompokan sesi, dan itu perlindungan yang nyata: satu sesi tak
        # pernah terbelah, jadi seluruh varian satu foto tetap sepaket.
        # Melewatinya bukan melonggarkan penjagaan demi angka; memindahkan
        # dengan alat yang tidak bisa membedakan bukan penjagaan, cuma
        # kerusakan yang kebetulan berwujud aman.
        porsi_salah = porsi_salah_pindah(kalib.get("laju_salah"),
                                         len(hasil["train"]))
        kalib["porsi_salah"] = porsi_salah
        layak_pindah = porsi_salah is None or porsi_salah <= MAKS_PORSI_SALAH
        kalib["dipakai_memindah"] = bool(layak_pindah)
        if not layak_pindah:
            log.warning("pemindahan kembaran DILEWATI: pada ambang %s bit, "
                        "%.1f%% pasangan foto berbeda sudah masuk ambang, dan "
                        "terhadap %s gambar train itu berarti sekitar %.0f%% "
                        "gambar valid akan dipindahkan karena keliru",
                        ambang, 100 * (kalib.get("laju_salah") or 0),
                        f"{len(hasil['train']):,}", 100 * porsi_salah)
            peringatan.append(
                f"Pemeriksaan kembaran lewat isi gambar DILEWATI pada dataset "
                f"ini. Pada ambang {ambang} bit, "
                f"{100 * (kalib.get('laju_salah') or 0):.1f}% pasangan foto "
                f"yang BERBEDA sudah masuk ambang, dan karena tiap gambar "
                f"valid diuji terhadap {len(hasil['train']):,} gambar train, "
                f"sekitar {100 * porsi_salah:.0f}% gambar valid akan "
                f"dipindahkan hanya karena keliru. Yang menjaga pembagian ini "
                f"pengelompokan sesi: satu sesi tidak pernah terbelah, jadi "
                f"seluruh varian dari satu foto tetap berada di split yang "
                f"sama. Perbaikan sungguhannya foto dengan latar atau sudut "
                f"yang lebih beragam, supaya isi gambar bisa dibedakan.")
        cek()

        catat_maju(kunci, fase="bersih", persen=80.0)
        # Diulang sampai TENANG, bukan sampai jatah putaran habis. Gambar yang
        # baru pindah ke train ikut jadi acuan, dan bisa menarik gambar lain
        # yang tadinya aman.
        putaran = 0
        while layak_pindah and putaran < MAKS_PUTARAN:
            putaran += 1
            acuan = {i: H[i] for i in hasil["train"] if i in H}
            pindah_kali_ini = 0
            for split in ("valid", "test"):
                uji = {i: H[i] for i in hasil[split] if i in H}
                kena = cari_kembar(acuan, uji, ambang)
                if not kena:
                    continue
                hasil[split] = [i for i in hasil[split] if i not in kena]
                hasil["train"].extend(sorted(kena))
                dipindah[split] += len(kena)
                pindah_kali_ini += len(kena)
            catat_maju(kunci, persen=80.0 + 15.0 * min(putaran / 8.0, 1.0))
            if pindah_kali_ini:
                log.info("putaran %d: %s gambar pindah ke train "
                         "(valid %s, test %s)", putaran, f"{pindah_kali_ini:,}",
                         f"{len(hasil['valid']):,}", f"{len(hasil['test']):,}")
            cek()
            if not pindah_kali_ini:
                break
        else:
            # Hanya berarti kalau loopnya memang berjalan. Saat ambangnya tak
            # layak, loop itu tidak pernah masuk putaran pertama, dan "belum
            # tenang" akan jadi peringatan tentang pekerjaan yang tak pernah
            # dikerjakan.
            if layak_pindah:
                peringatan.append(
                    f"Pemindahan kembaran belum tenang setelah "
                    f"{MAKS_PUTARAN} putaran, jadi mungkin masih ada sisa "
                    f"kembaran di valid/test. Laporkan ini, seharusnya tidak "
                    f"terjadi.")

        # -- 3c. isi ulang: rasio yang diminta harus DIDEKATI, bukan cuma
        #        diterangkan sesudah meleset. Baru bisa dikerjakan di sini,
        #        sebab syaratnya "bukan kembaran train" dan train yang
        #        dimaksud adalah train SESUDAH pencabutan tenang.
        catat_maju(kunci, fase="isi-ulang", persen=95.0)
        # Penyaringannya memakai ambang yang sama, jadi kalau ambang itu tak
        # layak memindahkan, ia juga tak layak menyaring. Tanpa penjaga ini
        # pengisian ulang akan menolak hampir semua calon dengan alasan yang
        # keliru, lalu melaporkan "dataset tidak punya sesi mandiri" --
        # kesimpulan yang persis salah dan yang sudah sempat saya sampaikan.
        kelas_item = [_kelas_item(it) for it in items]
        isi = (isi_ulang_rasio(hasil, H, grup, kelas_item, rasio, ambang)
               if layak_pindah else isi)
        if isi["valid"] or isi["test"]:
            log.info("isi ulang: valid +%s, test +%s dari %s sesi utuh di "
                     "train (%s dicoba, %s ditolak kembaran, %s ditolak "
                     "cakupan kelas, %s ditolak sidik tak terbaca)",
                     f"{isi['valid']:,}", f"{isi['test']:,}",
                     f"{isi['calon']:,}", isi["dicoba"], isi["tolak_kembar"],
                     isi["tolak_kelas"], isi["tolak_sidik"])
        elif isi["dicoba"]:
            log.info("isi ulang: tak ada yang bisa dipindahkan dari %s sesi "
                     "utuh di train (%s dicoba, %s ditolak kembaran)",
                     f"{isi['calon']:,}", isi["dicoba"], isi["tolak_kembar"])
        cek()

        # -- 3b. seberapa mandiri valid/test setelah semuanya bersih
        catat_maju(kunci, fase="nilai", persen=96.0)
        mandiri = nilai_kemandirian(H, hasil, sesi)
        for split in ("valid", "test"):
            b = mandiri.get(split) or {}
            nilai = b.get("kemandirian")
            if nilai is not None and b.get("n") and nilai < 0.8:
                peringatan.append(
                    f"{split} bersih dari kembaran, tapi belum tentu berarti: "
                    f"gambarnya cuma {nilai:.2f}x sejauh dari train dibanding "
                    f"jarak satu gambar train ke sesi train lain. Angka "
                    f"validasinya akan optimistis walau tidak ada yang bocor.")
            if b.get("n") and b.get("n_sesi", 0) <= 2 and len(peta_sesi) > 3:
                peringatan.append(
                    f"{split} hanya berasal dari {b['n_sesi']} sesi pemotretan, "
                    f"jadi ia cuma menguji {b['n_sesi']} kondisi: meja, cahaya, "
                    f"dan sudut yang itu-itu saja, berapa pun jumlah gambarnya.")

    # -- 4. verifikasi: tidak boleh ada sesi yang muncul di dua split
    catat_maju(kunci, fase="selesai", persen=97.0)
    dimana: dict[str, set[str]] = defaultdict(set)
    for split in SPLIT:
        for i in hasil[split]:
            dimana[sesi[i]].add(split)
    bocor = sorted(k for k, v in dimana.items() if len(v) > 1)
    # Sesi yang terbelah HANYA boleh terjadi akibat pemindahan kembaran, dan
    # arahnya selalu menuju train — itu mengurangi kebocoran, bukan menambah.
    bocor_bukan_train = [k for k in bocor if dimana[k] != {"train", "valid"}
                         and dimana[k] != {"train", "test"}]
    if bocor_bukan_train:
        peringatan.append(
            f"{len(bocor_bukan_train)} sesi muncul di valid DAN test sekaligus "
            f"Laporkan ini, seharusnya tidak terjadi.")

    n_objek = {s: sum(_kelas_item(items[i]).total() for i in hasil[s])
               for s in SPLIT}
    r_kelas = {s: dict(sum((_kelas_item(items[i]) for i in hasil[s]),
                           Counter())) for s in SPLIT}

    # Satu peringatan per split, sebab yang paling menjelaskan saja. Versi
    # sebelumnya mengeluarkan sampai sembilan baris untuk dataset empat gambar
    # — "valid habis", "valid jadi 0% padahal diminta 25%", dan "valid tidak
    # memuat objek" adalah tiga cara mengatakan hal yang sama, dan tumpukan
    # begitu justru membuat yang penting ikut terlewat.
    for si, split in enumerate(SPLIT):
        if rasio[si] <= 0 or not n:
            continue
        nyata = len(hasil[split]) / n
        meleset = abs(nyata - rasio[si]) > max(0.05, 0.5 * rasio[si])

        if split != "train" and not hasil[split]:
            if sebelum[split] and dipindah.get(split) >= sebelum[split]:
                peringatan.append(
                    f"{split} habis: seluruh {sebelum[split]} gambarnya ternyata "
                    f"kembaran gambar di train, jadi dipindahkan ke sana. "
                    f"Dataset ini terlalu banyak memuat foto yang sama untuk "
                    f"bisa dinilai sendiri. Tidak ada yang tersisa yang belum "
                    f"pernah dilihat model.")
            else:
                peringatan.append(
                    f"{split} tidak kebagian satu gambar pun. Sesi tidak boleh "
                    f"dipecah dan dataset ini hanya punya {len(peta_sesi)} sesi, "
                    f"jadi tidak ada sesi tersisa untuk diberikan.")
            continue

        if split != "train" and not n_objek[split] and sum(n_objek.values()):
            peringatan.append(
                f"{split} berisi {len(hasil[split])} gambar tapi tidak satu pun "
                f"memuat objek, jadi tidak bisa dipakai menilai model. mAP-nya "
                f"tidak terdefinisi. Labeli lebih banyak sesi lebih dulu.")
            continue

        if split != "train" and len(hasil[split]) < 50:
            peringatan.append(
                f"{split} tinggal {len(hasil[split])} gambar, terlalu sedikit "
                f"untuk metrik yang stabil. Dataset ini banyak berisi foto "
                f"berulang; menambah foto baru lebih menolong daripada "
                f"melonggarkan ambang.")
            continue

        if not meleset:
            continue
        # Sebabnya disebut menurut apa yang benar-benar terjadi. Rasio yang
        # meleset karena kembaran dipindahkan bukan soal pembagian sesi, dan
        # menyalahkan sesi hanya menyuruh orang mencari di tempat yang salah.
        if dipindah.get(split):
            # Kenapa sebabnya disebut BERDUA: pencabutan kembaran menjelaskan
            # kenapa porsinya turun, tapi tidak menjelaskan kenapa tidak
            # dipulihkan. Yang kedua itu yang bisa ditindaklanjuti orang.
            if isi[split]:
                pulih = (f" Sesudah itu {isi[split]} gambar dari sesi lain di "
                         f"train dipulihkan ke sini, dan sisanya tetap tidak "
                         f"tertutup: dari {isi['calon']} sesi yang utuh di "
                         f"train, {isi['tolak_kembar']} ternyata kembaran "
                         f"train juga.")
            elif isi["calon"] and not isi["bersih"]:
                pulih = (f" Sudah diperiksa SELURUH {isi['calon']} sesi yang "
                         f"utuh di train untuk dipulihkan ke sini, dan "
                         f"{isi['tolak_kembar']} di antaranya kembaran train "
                         f"juga. Dataset ini memang tidak punya sesi yang "
                         f"belum pernah dilihat model.")
            elif isi["calon"]:
                # Ada sesi bebas kembaran, tapi tak satu pun mendarat di
                # split INI. Mengatakan "dataset tidak punya sesi mandiri" di
                # sini keliru, dan keliru ke arah yang membuat orang berhenti
                # mencari padahal ada yang bisa dilakukan.
                pulih = (f" Dari {isi['calon']} sesi yang utuh di train, "
                         f"{isi['bersih']} bebas kembaran, tetapi semuanya "
                         f"terpakai di split lain atau tidak bisa dipindahkan "
                         f"tanpa mencabut kelas terakhir train.")
            else:
                pulih = ""
            peringatan.append(
                f"{split} jadi {100 * nyata:.0f}% padahal diminta "
                f"{100 * rasio[si]:.0f}%, karena {dipindah[split]} dari "
                f"{sebelum[split]} gambarnya kembaran gambar di train dan "
                f"dipindahkan ke sana." + pulih)
        else:
            peringatan.append(
                f"{split} jadi {100 * nyata:.0f}% padahal diminta "
                f"{100 * rasio[si]:.0f}%. Sesi tidak boleh dipecah, dan dataset "
                f"ini hanya punya {len(peta_sesi)} sesi, jadi rasio persis memang "
                f"tidak tercapai.")

    # Keseimbangan JENIS SUMBER, dilaporkan terpisah dari keseimbangan kelas.
    #
    # Inilah angka yang dulu tidak ada, dan ketiadaannya membuat projek
    # coca-cola berlatih 38 hari mengejar metrik yang mengukur jarak
    # antar-dunia, bukan mutu model: valid 96,68% frame video sementara frame
    # video hanya 1,9% dataset. Tidak satu pun peringatan menyebutnya, sebab
    # pembagian sesinya sendiri memang sah dan rasio totalnya tampak wajar.
    jenis = {}
    for split in SPLIT:
        nv = sum(1 for i in hasil[split] if frame_vid[i])
        jenis[split] = {"runtun": nv, "lepas": len(hasil[split]) - nv}
    if gbr_vid and n:
        porsi = gbr_vid / n
        for si, split in enumerate(SPLIT):
            if rasio[si] <= 0 or not hasil[split]:
                continue
            p_s = jenis[split]["runtun"] / len(hasil[split])
            if p_s > 0.8 and porsi < 0.5:
                peringatan.append(
                    f"{split} berisi {100 * p_s:.0f}% gambar dari runtun bernomor "
                    f"(frame video atau satu seri foto) padahal runtun hanya "
                    f"{100 * porsi:.0f}% dataset. Model akan dilatih pada satu "
                    f"jenis sumber lalu dinilai pada jenis yang lain, dan angka "
                    f"yang keluar mengukur jarak antar-keduanya, bukan mutu "
                    f"modelnya.")
            elif porsi >= 0.1 and not jenis[split]["runtun"]:
                peringatan.append(
                    f"{split} tidak memuat satu gambar runtun pun padahal runtun "
                    f"{100 * porsi:.0f}% dataset. Jenis sumber itu jadi tidak "
                    f"terwakili di situ.")

    # CAKUPAN KELAS: split yang tidak memuat sebuah kelas tidak bisa
    # mengukur kelas itu sama sekali. Dilaporkan terpisah dari jumlah gambar,
    # sebab split yang gemuk pun bisa buta terhadap satu kelas.
    semua_kelas = set()
    for s in SPLIT:
        semua_kelas |= set(r_kelas[s])
    kurang: dict[str, list[str]] = {}
    for si, split in enumerate(SPLIT):
        if rasio[si] <= 0 or not semua_kelas:
            continue
        hilang = sorted(semua_kelas - set(r_kelas[split]))
        if not hilang:
            continue
        kurang[split] = hilang
        # Sebabnya disebut menurut apa yang benar-benar terjadi.
        oleh_dhash = sorted(k for k in hilang if k in kelas_sebelum[split])
        if oleh_dhash:
            peringatan.append(
                f"{split} kehilangan kelas {', '.join(oleh_dhash[:5])}"
                f"{' dan lainnya' if len(oleh_dhash) > 5 else ''} karena "
                f"gambarnya ternyata kembaran gambar di train dan dipindahkan "
                f"ke sana. AP kelas itu tidak terdefinisi, jadi mAP dihitung "
                f"tanpa mereka dan angkanya tampak wajar padahal ada yang "
                f"tidak terukur sama sekali.")
        sisa = [k for k in hilang if k not in kelas_sebelum[split]]
        if sisa:
            butuh = sum(1 for r2 in rasio if r2 > 0)
            # Disebut berikut jumlah sesinya: itu angka yang bisa
            # ditindaklanjuti. "Kelasnya tidak ada" hanya menyuruh orang
            # menambah gambar, dan menambah gambar di sesi yang SAMA tidak
            # mengubah apa pun.
            rinci = ", ".join(
                f"{k} ({len(sesi_kelas.get(k, ()))} sesi)" for k in sisa[:4])
            peringatan.append(
                f"{split} tidak memuat kelas {rinci}"
                f"{f' dan {len(sisa) - 4} kelas lain' if len(sisa) > 4 else ''}. "
                f"Sesi tidak boleh dipecah, jadi sebuah kelas butuh sekurangnya "
                f"{butuh} sesi berbeda untuk bisa muncul di {butuh} split. "
                f"Perbaikannya memotret kelas itu di sesi yang berbeda, bukan "
                f"menambah gambar di sesi yang sudah ada.")

    peta = {}
    for split in SPLIT:
        for i in hasil[split]:
            peta[items[i]["img"].name] = split

    tot = sum(len(hasil[s]) for s in SPLIT) or 1
    ringkas = {
        "peta": peta,
        "granularitas": gran,
        "laporan_granularitas": laporan,
        "n_sesi": len(peta_sesi),
        # Jumlah runtun yang DIKENALI, bukan yang grupnya selamat: runtun
        # yang dibubarkan MAKS_GRUP tetap terhitung di sini, sebab jenis
        # sumbernya tidak berubah hanya karena grupnya dipecah.
        "n_runtun": len(runtun),
        "runtun_utuh": n_vid,
        "gambar_runtun": gbr_vid,
        "jenis": jenis,
        "grup_terbesar": besar,
        "grup_terbesar_pct": 100.0 * besar / max(n, 1),
        "tanpa_stempel": tanpa_stempel,
        "dipindah": dipindah,
        "isi_ulang": isi,
        "dhash_terbaca": terbaca,
        "ambang": ambang,
        "kalibrasi": kalib,
        "kemandirian": mandiri,
        "jumlah": {s: len(hasil[s]) for s in SPLIT},
        "persen": {s: 100.0 * len(hasil[s]) / tot for s in SPLIT},
        "kelas": r_kelas,
        "kelas_kurang": kurang,
        "sesi_per_kelas": {k: len(v) for k, v in sorted(sesi_kelas.items())},
        "peringatan": peringatan,
        "total": n,
    }
    log.info("selesai dalam %.0f dtk: train %s / valid %s / test %s "
             "(%.1f : %.1f : %.1f), %s peringatan",
             time.monotonic() - t0,
             f"{ringkas['jumlah']['train']:,}", f"{ringkas['jumlah']['valid']:,}",
             f"{ringkas['jumlah']['test']:,}",
             ringkas["persen"]["train"], ringkas["persen"]["valid"],
             ringkas["persen"]["test"], len(peringatan))
    for b in ("valid", "test"):
        m = (mandiri.get(b) or {})
        if m.get("kemandirian") is not None:
            log.info("  %s: kemandirian %.2f, %s sesi, %s gambar",
                     b, m["kemandirian"], f"{m['n_sesi']:,}", f"{m['n']:,}")
    # Peringatan ikut ke log, bukan cuma ke layar: kalau nanti ada yang
    # janggal, layarnya sudah lama tertutup.
    for w in peringatan:
        log.warning("  ! %s", w)
    catat_maju(kunci, fase="selesai", persen=100.0, hasil=ringkas)
    return ringkas
