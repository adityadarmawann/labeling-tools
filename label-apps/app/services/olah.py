"""
Mesin transformasi gambar + label untuk pembuatan versi dataset.

Dipisah tegas jadi dua tahap, dan pemisahan itu yang paling penting di berkas
ini:

  PRA  — deterministik, dikenakan ke SETIAP gambar di train, valid, dan test.
         Hasilnya harus sama persis tiap kali dijalankan, karena valid dan test
         adalah alat ukur: kalau isinya berubah tiap kali versi dibuat, angka
         mAP dua versi tidak bisa dibandingkan.
  AUG  — acak, HANYA train. Menghasilkan salinan tambahan, tidak pernah
         mengganti aslinya.

Sumber acuan parameter kelompok "default" adalah
`smartbin/sirsak/sirsak-v14/aug-bal-v14.py`. Angkanya disalin apa adanya —
kalau di sini berbeda, kelompok "default (v14)" itu bohong.

Tiga hal yang SENGAJA menyimpang dari v14, beserta alasannya:

  1. Letterbox v14 memakai pelat latar RVM yang dipilih acak (aug-bal-v14.py
     f:1111), jadi ia tidak deterministik. Di sini letterbox adalah PRA, dan
     PRA harus deterministik: warna isiannya tetap. Pelat acak tetap dipakai,
     tetapi hanya di tahap AUG (isian rotate/zoom/skala), tempat keacakan
     memang yang dimaksud.
  2. v14 hanya menyentuh `train/`. Pemisahan pra/aug di atas tidak ada
     bentuknya di sana; ini rancangan baru.
  3. Tiga saklar v14 — `kamera_downscale`, `cahaya_vignette`,
     `kamera_artefak_jpeg` — tidak pernah menghasilkan berkas apa pun pada
     setelan bawaannya (PHASE5_VARIANTS_PER_RESULT=1 membuat n_extra=0 di
     f:1409). Di sini ketiganya transform yang berdiri sendiri di pipeline
     augmentasi, bukan varian Fase 5, jadi menyalakannya benar-benar berarti
     sesuatu.

     Catatan sejarah, supaya tidak terulang: paragraf ini pernah menyatakan
     ketiganya "ADA dan benar-benar bekerja" sejak awal — padahal saat itu
     tidak satu pun terpasang. Tidak ada A.Downscale maupun
     A.ImageCompression di _A(), dan tidak ada fungsi vignette sama sekali.
     Komentar yang menjanjikan lebih daripada yang dikerjakan kodenya lebih
     buruk daripada tidak ada komentar: ia menghentikan orang berikutnya dari
     memeriksa.
"""
from __future__ import annotations

import math
import random
from pathlib import Path

import cv2
import numpy as np

from ..log import catat
from .. import i18n

log = catat("labelapp.olah")

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
LATAR_DIR = DATA_DIR / "latar-rvm"

# --------------------------------------------------------------- tetapan v14
# Angka-angka ini disalin dari aug-bal-v14.py. Jangan "dirapikan".
TARGET_SIZE = 640                      # f:413
WARNA_LATAR_CADANGAN = (118, 112, 122)  # f:799, median pelat RVM
MIN_AREA_RATIO = 0.30                  # f:515
MIN_POLY_POINTS = 8                    # f:516
MIN_STD_OBJEK = 12.0                   # f:442
RENTANG_MEAN_OBJEK = (25.0, 235.0)     # f:443
MAKS_ULANG_AUG = 3                     # f:444
TEMPEL_LEMBUT = 5                      # f:435


# ============================================================== label: baca/tulis
#
# Bentuknya sengaja sama dengan v14: satu label = (kelas, [x1,y1,x2,y2,...])
# dengan koordinat TERNORMALKAN 0..1. Bbox 5-kolom YOLO diubah jadi poligon 4
# titik supaya seluruh mesin ini hanya perlu mengenal satu bentuk.

def baca_label(p: Path) -> list[tuple[int, list[float]]]:
    """Berkas .txt YOLO -> [(kelas, poligon ternormalkan)]. Berkas kosong -> []."""
    if not p.exists():
        return []
    out = []
    for baris in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        bagian = baris.split()
        if len(bagian) < 5:
            continue
        try:
            c = int(float(bagian[0]))
            nilai = [float(x) for x in bagian[1:]]
        except ValueError:
            continue
        if len(nilai) == 4:
            cx, cy, bw, bh = nilai
            x1, y1 = cx - bw / 2, cy - bh / 2
            x2, y2 = cx + bw / 2, cy + bh / 2
            nilai = [x1, y1, x2, y1, x2, y2, x1, y2]
        if len(nilai) < 6 or len(nilai) % 2:
            continue
        out.append((c, nilai))
    return out


def baca_bentuk(p: Path, K: int = 0) -> list[dict]:
    """Berkas .txt YOLO -> daftar bentuk ternormalkan, SADAR POSE.

    baca_label() sengaja dibiarkan apa adanya: ia memasok seluruh jalur
    pembangun versi dan kontraknya (kelas, poligon) dipakai di belasan tempat.
    Yang dibutuhkan pratinjau adalah bentuk ASLINYA — kotak tetap kotak,
    poligon tetap poligon, dan baris pose dipecah jadi kotak + titik +
    visibilitas, bukan diratakan jadi poligon.

    Satu baris pose panjangnya 1 + 4 + 3K. Tanpa K, sisanya bernilai ganjil
    dan baca_label() membuangnya diam-diam — itu sebabnya SELURUH gambar versi
    pose terbaca "negatif" di halaman Hasil, lengkap dengan hitungan kelas nol.
    K diambil dari kpt_shape di data.yaml versinya, jadi tak ada tebakan.

    [{"kelas": int, "jenis": "kotak"|"poligon"|"pose",
      "poli": [x1,y1,x2,y2,...],        # sudut, searah, ternormalkan 0..1
      "kp":   [[x, y, v], ...]}]        # hanya untuk pose; v 0/1/2
    """
    if not p.exists():
        return []
    out: list[dict] = []
    for baris in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        bagian = baris.split()
        if len(bagian) < 5:
            continue
        try:
            c = int(float(bagian[0]))
            nilai = [float(x) for x in bagian[1:]]
        except ValueError:
            continue

        def kotak(v):
            cx, cy, bw, bh = v
            x1, y1, x2, y2 = cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2
            return [x1, y1, x2, y1, x2, y2, x1, y2]

        if K > 0 and len(nilai) == 4 + 3 * K:
            kp = [nilai[4 + i * 3: 7 + i * 3] for i in range(K)]
            out.append({"kelas": c, "jenis": "pose", "poli": kotak(nilai[:4]),
                        "kp": [[a, b, int(v)] for a, b, v in kp]})
            continue
        if len(nilai) == 4:
            out.append({"kelas": c, "jenis": "kotak", "poli": kotak(nilai),
                        "kp": []})
            continue
        if len(nilai) >= 6 and len(nilai) % 2 == 0:
            out.append({"kelas": c, "jenis": "poligon", "poli": nilai, "kp": []})
    return out


def tulis_label(p: Path, label: list[tuple[int, list[float]]], segmentasi: bool) -> None:
    """
    Tulis .txt YOLO. Berkas TETAP DIBUAT walau labelnya kosong — berkas kosong
    itulah yang menandai sampel negatif, dan tidak adanya berkas berarti
    "belum dilabeli". Dua hal yang berbeda.
    """
    baris = []
    for c, poli in label:
        if segmentasi:
            baris.append(str(c) + " " + " ".join(f"{v:.6f}" for v in poli))
        else:
            xs, ys = poli[0::2], poli[1::2]
            x1, x2 = min(xs), max(xs)
            y1, y2 = min(ys), max(ys)
            baris.append(f"{c} {(x1+x2)/2:.6f} {(y1+y2)/2:.6f} {x2-x1:.6f} {y2-y1:.6f}")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(baris) + ("\n" if baris else ""), encoding="utf-8")


def luas_poligon(poli: list[float]) -> float:
    """Luas ternormalkan lewat rumus shoelace (aug-bal-v14.py:1522)."""
    xs = np.asarray(poli[0::2], dtype=np.float64)
    ys = np.asarray(poli[1::2], dtype=np.float64)
    if len(xs) < 3:
        return 0.0
    return float(abs(np.dot(xs, np.roll(ys, -1)) - np.dot(ys, np.roll(xs, -1))) / 2.0)


def _potong_ke_bingkai(poli: list[float], kotak=(0.0, 0.0, 1.0, 1.0)):
    """
    Potong poligon ke sebuah kotak, memakai shapely persis seperti
    clip_polygon_norm v14 (f:1023-1077): make_valid -> intersection -> ambil
    bagian terbesar kalau pecah -> tolak kalau sisa areanya di bawah ambang.

    Mengembalikan None kalau poligonnya harus dibuang.
    """
    from shapely.geometry import Polygon, box
    from shapely.validation import make_valid

    titik = list(zip(poli[0::2], poli[1::2]))
    if len(titik) < 3:
        return None
    try:
        g = make_valid(Polygon(titik))
    except Exception:
        return None
    if g.is_empty:
        return None
    luas_awal = g.area
    if luas_awal <= 0:
        return None
    try:
        g = g.intersection(box(*kotak))
    except Exception:
        return None
    if g.is_empty:
        return None
    # GeometryCollection ikut, bukan cuma MultiPolygon. make_valid pada
    # poligon yang punya juluran berluas nol -- sangat lazim pada mask hasil
    # AI labeler -- mengembalikan [Polygon, LineString], dan LineString itulah
    # yang membuat SELURUH objek dibuang walau bagian Polygon-nya membawa 100%
    # luas aslinya. Terukur pada 200 gambar berlabel per projek:
    #
    #     sirsak-general  12 dari 224 objek (5,4%), poligon 117..440 titik
    #     coca-cola       19 dari 356 objek (5,3%), poligon  60..153 titik
    #     frisian-flag     1 dari 255 objek (0,4%)
    #
    # Pecahnya datang dari bentuk poligonnya sendiri, bukan dari potongannya,
    # jadi angka itu berlaku untuk setiap pemanggil saring_label: Static Crop
    # dan Resize mode "isi".
    #
    # Untuk MultiPolygon hasilnya persis sama seperti dulu: seluruh geoms-nya
    # memang Polygon, jadi menyaringnya lebih dulu tidak mengubah apa pun.
    #
    # Yang TIDAK dibongkar: GeometryCollection yang isinya MultiPolygon lagi,
    # dari cincin yang menyilang dirinya dua kali. Sengaja berhenti di sini.
    # Tiap contoh bentuk itu yang bisa dibuat tetap gugur di ambang jumlah
    # titik beberapa baris di bawah, jadi menambah rekursi berarti menambah
    # kode yang ujinya tak bisa membuktikan apa pun di jalur yang pernah
    # menghapus data diam-diam.
    if g.geom_type in ("MultiPolygon", "GeometryCollection"):
        bagian = [q for q in g.geoms
                  if q.geom_type == "Polygon" and not q.is_empty]
        if not bagian:
            return None
        g = max(bagian, key=lambda q: q.area)
    if g.geom_type != "Polygon" or g.is_empty:
        return None
    if g.area / luas_awal < MIN_AREA_RATIO:
        return None
    koor = list(g.exterior.coords)[:-1]
    # v14 membuang poligon hasil clipping yang titiknya < 8 (f:516, f:1070).
    # Aturan itu benar untuk maksudnya — menangkap poligon rinci yang tercabik
    # jadi puntung — tetapi salah kalau diterapkan apa adanya di sini: label
    # kotak diubah jadi poligon 4 titik oleh baca_label(), dan seluruh dataset
    # deteksi akan lenyap tanpa satu pun pesan. Ambangnya karena itu dibatasi
    # oleh jumlah titik ASLINYA: bentuk yang memang sederhana sejak awal tidak
    # pernah dibuang hanya karena kesederhanaannya.
    #
    # Titik penutup yang digandakan TIDAK ikut dihitung, dan itu bukan
    # kerewelan. koor di atas sudah dibuang titik penutupnya ([:-1], v14 f:1069
    # menyebutnya "buang titik penutup duplikat"), sementara len(titik) masih
    # menghitungnya. Banyak anotasi menutup cincinnya dengan mengulang titik
    # pertama di akhir, jadi tanpa potongan ini setiap bentuk bertutup dengan 8
    # titik mentah atau kurang pasti jatuh di bawah ambangnya sendiri: persis
    # bentuk sederhana yang aturan ini ditulis untuk dilindungi. Terukur, 7
    # dari 224 objek sirsak-general dibuang begitu, dan satu gambar kehilangan
    # 6 dari 7 objeknya.
    asli = len(titik) - (1 if len(titik) > 1 and titik[0] == titik[-1] else 0)
    batas = min(MIN_POLY_POINTS, asli)
    if len(koor) < batas:
        return None
    keluar = []
    for x, y in koor:
        keluar.extend((float(min(max(x, 0.0), 1.0)), float(min(max(y, 0.0), 1.0))))
    return keluar


def saring_label(label, kotak=(0.0, 0.0, 1.0, 1.0)):
    """Potong seluruh label ke kotak, buang yang tidak lolos."""
    out = []
    for c, poli in label:
        baru = _potong_ke_bingkai(poli, kotak)
        if baru:
            out.append((c, baru))
    return out


# ================================================================ pelat latar
#
# Dimuat sekali per proses dan disimpan di memori: 9 pelat 640x640 = ~11 MB
# terdekode. v14 menyimpannya di _BG_CACHE tanpa batas (f:918); di sini
# jumlahnya tetap karena pelatnya ikut dibundel bersama aplikasi.

_pelat: list[np.ndarray] = []
_warna_latar: tuple[int, int, int] | None = None


def muat_pelat() -> list[np.ndarray]:
    global _pelat, _warna_latar
    if _pelat:
        return _pelat
    kumpul = []
    for p in sorted(LATAR_DIR.glob("*.png")):
        im = cv2.imread(str(p))
        if im is not None:
            kumpul.append(im)
    _pelat = kumpul
    if kumpul:
        semua = np.concatenate([im.reshape(-1, 3) for im in kumpul], axis=0)
        _warna_latar = tuple(int(v) for v in np.median(semua, axis=0))
    else:
        _warna_latar = WARNA_LATAR_CADANGAN
    return _pelat


def warna_latar() -> tuple[int, int, int]:
    """Median warna seluruh pelat RVM — dipakai sebagai isian tepi (v14 f:925)."""
    if _warna_latar is None:
        muat_pelat()
    return _warna_latar or WARNA_LATAR_CADANGAN


def pelat_projek(ds, pakai_bawaan: bool = True) -> list[np.ndarray]:
    """Pelat milik projek `ds`, DITAMBAH pelat RVM bawaan kalau `pakai_bawaan`.

    Ditambah, bukan diganti: latar yang lebih beragam membuat model lebih
    sulit menghafal satu ruangan, dan membuang pelat bawaan berarti dataset
    kecil kehilangan variasi yang sudah ada tanpa mendapat gantinya.

    `pakai_bawaan=False` -> HANYA pelat projek (TANPA 9 pelat ruang RVM bawaan di
    app/data/latar-rvm). Dipakai projek NON-RVM (basket, dll): tanpa ini latar
    ruang RVM menyusup ke dataset projek apa pun lewat fase crop/zoom. Projek
    tanpa pelat sendiri -> daftar kosong -> kanvas_latar jatuh ke warna polos,
    jadi tak ada ruang RVM yang menempel. Bawaannya True supaya RVM & versi lama
    byte-identik.

    Tidak di-cache di modul ini. Cache global `_pelat` boleh ada karena isinya
    ikut dibundel bersama aplikasi dan tidak pernah berubah; pelat projek
    berubah tiap kali orang mengunggah atau menghapus foto, dan cache yang
    dikunci nama projek akan menyajikan pelat yang sudah dibuang. Pemanggilnya
    (buatversi) memuat sekali di awal lalu memegangnya sendiri.
    """
    from . import latar as svc_latar

    bawaan = list(muat_pelat()) if pakai_bawaan else []
    if ds is None:
        return bawaan
    projek = []
    for p in svc_latar.daftar_pelat(Path(ds)):
        im = cv2.imread(str(p))
        if im is not None:
            projek.append(im)
    if not projek:
        return bawaan
    # DISELANG-SELING, bukan disambung di belakang. Pemerataan per kelas di
    # buatversi berjalan berurutan dari satu titik mulai, jadi kelas yang
    # sampelnya sedikit hanya menyentuh sepotong daftar ini. Kalau seluruh
    # pelat bawaan berbaris di depan, potongan itu isinya bawaan semua.
    #
    # Terukur pada 9 bawaan + 9 projek: dengan daftar bersambung, kelas
    # bersampel paling sedikit mendapat 0 dari 9 tempelannya di pelat projek —
    # foto ruang yang baru saja diunggah orang tidak pernah dipakai untuk kelas
    # yang justru paling butuh variasi latar.
    campur = []
    for i in range(max(len(bawaan), len(projek))):
        if i < len(bawaan):
            campur.append(bawaan[i])
        if i < len(projek):
            campur.append(projek[i])
    return campur


def kanvas_latar(w: int, h: int, rng: random.Random,
                 pelat: list[np.ndarray] | None = None,
                 indeks: int | None = None) -> np.ndarray:
    """
    Kanvas berisi potongan pelat RVM. HANYA untuk tahap augmentasi —
    pemakaian di preprocessing membuat hasilnya tidak deterministik.

    `pelat` boleh diserahkan pemanggil supaya pelat milik projek ikut terpakai
    tanpa dibaca ulang dari disk pada tiap gambar.

    `indeks` memilih pelat TERTENTU alih-alih acak. Ini yang dipakai pemerataan
    per kelas di buatversi: pemilihan acak membuat kelas yang sampelnya sedikit
    hanya menyentuh sebagian kecil pelat — terukur pada 18 pelat, kelas dengan
    6 sampel cuma menginjak 4 pelat dan 14 pelat tidak pernah dipakainya sama
    sekali. Latar yang selalu sama untuk satu kelas adalah pintasan: model
    belajar "ruangan ini berarti kelas itu", persis kekeliruan yang membuat
    v13 memakai warna sebagai pintasan kelas.
    """
    pelat = muat_pelat() if pelat is None else pelat
    if not pelat:
        return np.full((h, w, 3), warna_latar(), np.uint8)
    src = pelat[rng.randrange(len(pelat))] if indeks is None \
        else pelat[indeks % len(pelat)]
    sh, sw = src.shape[:2]
    if sh < h or sw < w:
        s = max(h / sh, w / sw)
        src = cv2.resize(src, (int(math.ceil(sw * s)), int(math.ceil(sh * s))),
                         interpolation=cv2.INTER_LINEAR)
        sh, sw = src.shape[:2]
    oy = rng.randrange(sh - h + 1)
    ox = rng.randrange(sw - w + 1)
    return src[oy:oy + h, ox:ox + w].copy()


def kanvas_polos(w: int, h: int, warna=None) -> np.ndarray:
    """Kanvas warna tetap. Inilah yang dipakai preprocessing."""
    return np.full((h, w, 3), warna or warna_latar(), np.uint8)


def warna_bgr(nilai) -> tuple[int, int, int] | None:
    """
    '#rrggbb' atau (b, g, r) -> (b, g, r). None berarti "ikut pelat RVM".

    Peramban hanya bisa mengirim heks lewat <input type="color">, sedangkan
    OpenCV bekerja dalam BGR. Penerjemahnya duduk di sini, satu tempat, supaya
    tidak ada yang menebak urutan kanal di tempat lain.
    """
    if nilai is None:
        return None
    if isinstance(nilai, str):
        teks = nilai.strip().lstrip("#")
        if len(teks) != 6:
            return None
        try:
            r, g, b = (int(teks[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return None
        return (b, g, r)
    try:
        b, g, r = (int(v) for v in nilai)
    except (TypeError, ValueError):
        return None
    return tuple(min(255, max(0, v)) for v in (b, g, r))


def hex_dari_bgr(warna) -> str:
    """(b, g, r) -> '#rrggbb', untuk ditawarkan ke pemilih warna peramban."""
    b, g, r = (int(min(255, max(0, v))) for v in warna)
    return f"#{r:02x}{g:02x}{b:02x}"


# =========================================================== operasi PRA
#
# Tanda tangan seragam: f(img, label, par) -> (img, label) atau None.
# None berarti gambar ini dibuang dari versi sama sekali.
# `label` selalu daftar (kelas, poligon ternormalkan 0..1).

def _pra_periksa_label(img, label, par):
    """
    Buang label tak sah dan jepit koordinat ke dalam bingkai.
    Padanan periksa_label() v14 (f:1920-1990), tetapi tanpa menulis balik ke
    berkas sumber — di sini sumber tidak pernah disentuh.
    """
    nk = int(par.get("n_kelas") or 0)
    out = []
    for c, poli in label:
        if nk and not (0 <= c < nk):
            continue
        if len(poli) < 6 or len(poli) % 2:
            continue
        jepit = [min(max(v, 0.0), 1.0) for v in poli]
        if luas_poligon(jepit) <= 0:
            continue
        out.append((c, jepit))
    return img, out


# EXIF orientation 1..8. Kodenya menyatakan bagaimana piksel TERSIMPAN harus
# diubah supaya tampil tegak. Kebalikan tiap kode dipakai saat saklarnya mati:
# 6 (putar 90 searah jarum) dibatalkan oleh 8, sedangkan 2, 3, 4, 5, dan 7
# membatalkan dirinya sendiri.
INVERS_EXIF = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 8, 7: 7, 8: 6}


def putar_exif_gambar(img, kode: int):
    """Piksel tersimpan -> piksel tegak, menurut kode EXIF orientation."""
    if kode == 2:
        return cv2.flip(img, 1)
    if kode == 3:
        return cv2.flip(img, -1)
    if kode == 4:
        return cv2.flip(img, 0)
    if kode == 5:
        return cv2.transpose(img)
    if kode == 6:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if kode == 7:
        return cv2.flip(cv2.transpose(img), -1)
    if kode == 8:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img


def putar_exif_titik(poli: list[float], kode: int) -> list[float]:
    """
    Poligon TERNORMALKAN mengikuti putaran yang sama dengan gambarnya.

    Ternormalkan, jadi tidak perlu tahu ukuran gambarnya sama sekali — dan
    itu yang membuat pemetaannya bisa dibalik tanpa membawa dimensi ke
    mana-mana.
    """
    keluar = []
    for i in range(0, len(poli), 2):
        x, y = poli[i], poli[i + 1]
        if kode == 2:
            u, v = 1.0 - x, y
        elif kode == 3:
            u, v = 1.0 - x, 1.0 - y
        elif kode == 4:
            u, v = x, 1.0 - y
        elif kode == 5:
            u, v = y, x
        elif kode == 6:
            u, v = 1.0 - y, x
        elif kode == 7:
            u, v = 1.0 - y, 1.0 - x
        elif kode == 8:
            u, v = y, 1.0 - x
        else:
            u, v = x, y
        keluar.extend((u, v))
    return keluar


def _pra_auto_orient(img, label, par):
    """
    Tegakkan gambar menurut EXIF orientation, lalu buang metadatanya.

    Gambarnya dibaca MENTAH (cv2.IMREAD_IGNORE_ORIENTATION) dan labelnya ikut
    dibawa ke ruang mentah, jadi operasi ini benar-benar yang menegakkan
    keduanya. Sebelumnya cv2.imread menegakkan sendiri lebih dulu dan fungsi
    ini tidak mengerjakan apa pun: saklarnya ada di layar tetapi mematikannya
    tidak mengubah satu piksel pun.

    Mematikannya sekarang berarti gambar keluar apa adanya seperti tersimpan
    — miring kalau memang begitu tersimpannya — dan labelnya ikut miring
    bersamanya, sehingga datasetnya tetap sah, hanya tidak ditegakkan.
    """
    kode = int(par.get("orientasi") or 1)
    if kode == 1:
        return img, label
    return (putar_exif_gambar(img, kode),
            [(c, putar_exif_titik(poli, kode)) for c, poli in label])


def _pra_resize(img, label, par):
    """
    Tiga mode, sama seperti Roboflow:
      fit    — muat seluruh gambar, sisanya diisi warna tetap (letterbox v14)
      regang — tarik ke ukuran sasaran, rasio berubah
      isi    — isi penuh lalu potong tengah, rasio tetap tetapi tepi hilang
    """
    W = int(par.get("lebar") or TARGET_SIZE)
    H = int(par.get("tinggi") or TARGET_SIZE)
    mode = par.get("mode") or "fit"
    h, w = img.shape[:2]
    if w <= 0 or h <= 0:
        return None

    if mode == "regang":
        keluar = cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)
        return keluar, label            # koordinat ternormalkan tidak berubah

    if mode == "isi":
        s = max(W / w, H / h)
        nw, nh = int(round(w * s)), int(round(h * s))
        kecil = cv2.resize(img, (nw, nh),
                           interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
        ox, oy = (nw - W) // 2, (nh - H) // 2
        keluar = kecil[oy:oy + H, ox:ox + W]
        baru = []
        for c, poli in label:
            p = []
            for i in range(0, len(poli), 2):
                p.append((poli[i] * nw - ox) / W)
                p.append((poli[i + 1] * nh - oy) / H)
            baru.append((c, p))
        return keluar, saring_label(baru)

    # fit / letterbox — v14 Fase 0, tetapi warna isiannya TETAP.
    s = min(W / w, H / h)
    nw, nh = max(1, int(round(w * s))), max(1, int(round(h * s)))
    kecil = cv2.resize(img, (nw, nh),
                       interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    keluar = kanvas_polos(W, H, warna_bgr(par.get("warna")))
    pl, pt = (W - nw) // 2, (H - nh) // 2
    keluar[pt:pt + nh, pl:pl + nw] = kecil
    baru = []
    for c, poli in label:
        p = []
        for i in range(0, len(poli), 2):
            p.append((poli[i] * nw + pl) / W)
            p.append((poli[i + 1] * nh + pt) / H)
        baru.append((c, p))
    return keluar, baru                 # tidak ada yang keluar bingkai


def _pra_grayscale(img, label, par):
    abu = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return cv2.cvtColor(abu, cv2.COLOR_GRAY2BGR), label


def _pra_auto_kontras(img, label, par):
    """
    CLAHE pada kanal L (LAB), bukan peregangan histogram global: foto RVM
    sering punya satu sudut sangat terang, dan peregangan global memakai sudut
    itu sebagai titik putih lalu meratakan seluruh sisanya.
    """
    klip = float(par.get("klip") or 2.0)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=klip, tileGridSize=(8, 8)).apply(l)
    return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR), label


def _pra_potong_tetap(img, label, par):
    """Static crop: kotak tetap dalam persen, sama untuk setiap gambar."""
    x1 = float(par.get("x1", 0)) / 100.0
    y1 = float(par.get("y1", 0)) / 100.0
    x2 = float(par.get("x2", 100)) / 100.0
    y2 = float(par.get("y2", 100)) / 100.0
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        return img, label
    h, w = img.shape[:2]
    px1, py1 = int(x1 * w), int(y1 * h)
    px2, py2 = int(x2 * w), int(y2 * h)
    if px2 - px1 < 8 or py2 - py1 < 8:
        return img, label
    keluar = img[py1:py2, px1:px2]
    nw, nh = px2 - px1, py2 - py1
    baru = []
    for c, poli in label:
        p = []
        for i in range(0, len(poli), 2):
            p.append((poli[i] * w - px1) / nw)
            p.append((poli[i + 1] * h - py1) / nh)
        baru.append((c, p))
    return keluar, saring_label(baru)


def _pra_buang_bantalan(img, label, par):
    """
    Buang pita polos yang sudah TERLANJUR TERPANGGANG di tepi foto sumber.

    Kenapa ini ada
    --------------
    Foto yang pernah melewati Roboflow keluar sudah di-letterbox: isinya 4:3
    ditempel ke tengah kanvas persegi dan sisanya diisi PUTIH POLOS. Terukur
    pada contoh 250-300 gambar per projek, sumber apa adanya:

        sirsak-general  93,7% gambar berbantalan, median 25,0% luas piksel
        coca-cola       97,6% gambar berbantalan, median 25,0% luas piksel
        frisian-flag    92,4% gambar berbantalan, median 25,0% luas piksel
        paragon-kahf     0,0% (foto ponsel, tak pernah lewat Roboflow)
        basket           4,8% pita HITAM video, cuma 0,2% luas piksel

    Jadi seperempat piksel yang masuk ke model dari ketiga projek RVM adalah
    putih aras abu 255 yang tak pernah ada di ruang detektor. latar.py sudah
    mencatat akibatnya pada v13: memindahkan objek yang sama ke latar putih
    menaikkan akurasi 0/7 jadi 3/7, jadi yang dipelajari model memang latarnya.

    Apa yang BUKAN dikerjakan operasi ini
    -------------------------------------
    Ini tidak menaikkan resolusi objek. Dengan Resize mode fit, 640x640 yang
    isinya 640x480 dipotong jadi 640x480 lalu di-letterbox lagi ke 640x640,
    dan skalanya tepat 1,0: objeknya sama besar, piksel demi piksel. Yang
    berubah adalah WARNA pita tepinya, dari putih jadi warna ruang detektor
    (kanvas_polos jatuh ke warna_latar()), plus deraunya ikut sejalan karena
    bantalan Roboflow deraunya nol sedangkan foto sensor tidak.

    Resolusi objek baru bertambah kalau Resize-nya mode "isi" (isi penuh lalu
    potong): 640x480 -> skala 1,333 -> objek 33% lebih besar, dengan harga
    tepi kiri-kanan terpotong. Itu pilihan orangnya, bukan diputuskan di sini.

    Label tidak pernah ikut terpotong
    ---------------------------------
    Batas potong DILEBARKAN lebih dulu sampai memuat seluruh kotak pembungkus
    label. Terukur, ada anotasi yang memang menjorok beberapa piksel ke dalam
    pita: 0,41% objek di sirsak-general dan 1,36% di coca-cola, paling banyak
    10,0% luas satu kotak. Tanpa pelebaran ini, anotasi itu ikut terpangkas.
    Dengan pelebaran, harganya cuma beberapa baris bantalan yang ikut tinggal.
    """
    from . import latar as svc_latar

    tol = float(par.get("toleransi") or 6.0)
    kotak = svc_latar.kotak_isi(img, tol)
    if kotak is None:
        return img, label
    h, w = img.shape[:2]
    x0, y0, x1, y1 = kotak

    # Lebarkan sampai memuat seluruh label. floor/ceil, bukan round: yang
    # dicari batas piksel yang masih DITUTUPI label, dan pembulatan ke terdekat
    # bisa memotongnya setengah piksel.
    if label:
        xs = [v for _, poli in label for v in poli[0::2]]
        ys = [v for _, poli in label for v in poli[1::2]]
        if xs and ys:
            x0 = min(x0, int(math.floor(min(xs) * w)))
            y0 = min(y0, int(math.floor(min(ys) * h)))
            x1 = max(x1, int(math.ceil(max(xs) * w)) - 1)
            y1 = max(y1, int(math.ceil(max(ys) * h)) - 1)
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(w - 1, x1), min(h - 1, y1)

    if x0 <= 0 and y0 <= 0 and x1 >= w - 1 and y1 >= h - 1:
        return img, label           # tak ada bantalan, atau label memenuhinya

    nw, nh = x1 - x0 + 1, y1 - y0 + 1
    # .copy(), bukan irisan telanjang. Resize, Grayscale dan Auto-Adjust
    # Contrast masing-masing mengembalikan larik baru, jadi biasanya
    # keterusannya sudah dipulihkan sebelum ada yang lain melihatnya -- tetapi
    # ketiganya bisa dimatikan sekaligus, dan irisan yang tak kontigu itulah
    # yang membuat sebagian fungsi cv2 di jalur augmentasi melempar. Satu
    # salinan per gambar jauh lebih murah daripada versi yang gagal di menit
    # kedua puluh.
    keluar = img[y0:y1 + 1, x0:x1 + 1].copy()
    # TANPA saring_label, sengaja, dan ini bukan kelalaian.
    #
    # Operasi potong lain memanggilnya untuk membuang bagian yang benar-benar
    # keluar bingkai. Di sini tidak ada yang keluar bingkai: pelebaran di atas
    # sudah menjamin setiap titik jatuh di dalam [0, 1], sebab x0 tidak pernah
    # lebih besar daripada floor(x_min*w) dan x1+1 tidak pernah lebih kecil
    # daripada ceil(x_maks*w). Jadi tak ada pekerjaan yang tersisa untuknya.
    #
    # Memanggilnya juga tidak gratis: ia melewatkan tiap poligon ke shapely
    # make_valid, dan poligon di sini bisa 440 titik dikali puluhan ribu
    # gambar. Lewat jalan inilah dua lubang di saring_label ketahuan. Waktu
    # operasi ini masih memanggilnya, 19 dari 224 objek sirsak-general lenyap
    # tanpa pesan: 12 karena cabang GeometryCollection yang ketinggalan waktu
    # fungsi itu disalin dari v14, dan 7 karena ambang jumlah titik yang ikut
    # menghitung titik penutup yang digandakan. Keduanya sudah ditambal di
    # _potong_ke_bingkai, tetapi alasan untuk tidak memanggilnya dari sini
    # tetap berlaku.
    #
    # Koordinatnya tetap dijepit: kalau Periksa label dimatikan, label sumber
    # bisa saja memang melewati tepi. Dijepit per titik, bukan lewat shapely,
    # supaya jumlah titiknya utuh dan tak ada objek yang bisa hilang.
    baru = []
    for c, poli in label:
        q = []
        for i in range(0, len(poli), 2):
            q.append(min(max((poli[i] * w - x0) / nw, 0.0), 1.0))
            q.append(min(max((poli[i + 1] * h - y0) / nh, 0.0), 1.0))
        baru.append((c, q))
    return keluar, baru


def _pra_buang_kosong(img, label, par):
    """
    Buang gambar tanpa objek.

    Bawaannya MATI, dan itu disengaja: di projek ini gambar berlabel kosong
    adalah SAMPEL NEGATIF yang sengaja dibuat — kemasan yang harus ditolak
    mesin RVM. Menyalakannya membuang justru data yang paling mahal
    dikumpulkan.
    """
    return None if not label else (img, label)


def _pra_ubah_kelas(img, label, par):
    """
    Ganti nama, gabungkan, atau buang kelas.
    `peta` = {indeks_lama: indeks_baru}, indeks_baru None berarti dibuang.
    """
    peta = par.get("peta") or {}
    if not peta:
        return img, label
    out = []
    for c, poli in label:
        baru = peta.get(str(c), peta.get(c, c))
        if baru is None:
            continue
        out.append((int(baru), poli))
    return img, out


# =========================================================== iluminan v14
#
# Disalin dari aug-bal-v14.py f:598-634. Lampu berwarna tidak "menggeser hue"
# secara seragam; ia MENGALIKAN tiap kanal, sehingga objek terang dan objek
# gelap terpengaruh berbeda — itu yang tidak bisa ditiru HueSaturationValue.
# Ruang detektor RVM berlampu ungu/magenta, di luar lokus blackbody, jadi
# PlanckianJitter saja tidak cukup.

ILLUM_GAIN_RANGE = (0.65, 1.35)     # f:494
ILLUM_PROB = 0.70                   # f:495
ILLUM_JENUH_PROB = 0.35             # f:496
ILLUM_JENUH_KUAT = (0.30, 0.85)     # f:497
FISHEYE_K1_RANGE = (0.08, 0.20)     # f:464
FISHEYE_PROB = 0.35                 # f:465
FISHEYE_MAX_R = 0.80                # f:479

# Vignette v14 (f:1373). Tepi yang menggelap adalah ciri lensa murah kamera
# RVM, dan tanpa ini model belajar bahwa sudut frame selalu seterang tengahnya.
VIGNETTE_KUAT = (0.40, 0.85)        # f:1375
VIGNETTE_RADIUS = (0.45, 0.85)      # f:1376
VIGNETTE_GESER_PUSAT = 0.05         # f:1377-1378, pusat gelap tidak pas tengah

# Turun-naik resolusi v14 (f:1366, tetapan f:522). Nilainya di v14 sisi piksel
# tetap [480, 320] pada frame 640; di sini disimpan sebagai RASIO supaya tetap
# berarti sama saat ukuran keluarannya bukan 640.
DOWNSCALE_SKALA = (320 / 640, 480 / 640)   # = (0.50, 0.75)

# Artefak JPEG v14 (f:1387, tetapan f:523). Rentang 5-85 dibuang di v14 karena
# artefak beratnya menghapus tekstur yang justru jadi pembeda kelas.
JPEG_MUTU = (35, 90)                # f:523


def vignette_acak(img, kuat=None, radius=None, **_):
    """Gelapkan tepi frame. Dipanggil A.Lambda, jadi labelnya tidak bergerak.

    Disalin dari apply_vignette v14 (f:1373-1384), termasuk pusat yang sengaja
    digeser sedikit dari tengah: lensa yang benar-benar simetris tidak ada, dan
    vignette yang selalu terpusat sempurna justru jadi pola yang bisa dihafal.
    """
    h, w = img.shape[:2]
    kuat = np.random.uniform(*(kuat or VIGNETTE_KUAT))
    radius = np.random.uniform(*(radius or VIGNETTE_RADIUS))
    cx = w / 2 + np.random.uniform(-w * VIGNETTE_GESER_PUSAT,
                                   w * VIGNETTE_GESER_PUSAT)
    cy = h / 2 + np.random.uniform(-h * VIGNETTE_GESER_PUSAT,
                                   h * VIGNETTE_GESER_PUSAT)
    Y, X = np.ogrid[:h, :w]
    jarak = np.sqrt((X - cx) ** 2 + (Y - cy) ** 2)
    maks = np.sqrt(cx ** 2 + cy ** 2)
    topeng = np.clip(1.0 - kuat * np.clip(jarak / (maks * radius), 0, 1),
                     0, 1).astype(np.float32)
    return np.clip(img.astype(np.float32) * topeng[..., None],
                   0, 255).astype(np.uint8)


def _vignette_fn(kuat, radius):
    """A.Lambda memanggil fungsinya tanpa argumen tambahan, jadi setelan yang
    digeser orang dititipkan lewat closure — bukan lewat tetapan modul, yang
    akan membuat dua versi berjalan bersamaan saling menimpa setelannya.

    `setelan` ditempelkan ke fungsinya supaya angka itu bisa DIBACA dari luar.
    Tanpa itu sidik jari A.Lambda cuma berisi nama transformnya, sehingga dua
    vignette dengan setelan yang jauh berbeda tampak identik — dan penjaga yang
    memastikan tiap batang geser benar-benar tersambung jadi buta untuk operasi
    ini. Nilainya tidak dipakai saat menjalankan; yang dipakai closure-nya.
    """
    def terap(img, **_):
        return vignette_acak(img, kuat=kuat, radius=radius)
    terap.setelan = {"kuat": tuple(kuat), "radius": tuple(radius)}
    return terap


def gain_dari_rona(hue_deg: float, kuat: float):
    warna = cv2.cvtColor(np.uint8([[[int(hue_deg / 2) % 180, 255, 255]]]),
                         cv2.COLOR_HSV2BGR)[0, 0].astype(np.float32) / 255.0
    warna = warna / max(warna.max(), 1e-6)
    return (1.0 - kuat) + kuat * warna


def iluminan_acak(img, **_):
    if np.random.random() < ILLUM_JENUH_PROB:
        g = gain_dari_rona(np.random.uniform(0.0, 360.0),
                           np.random.uniform(*ILLUM_JENUH_KUAT))
    else:
        g = np.random.uniform(ILLUM_GAIN_RANGE[0], ILLUM_GAIN_RANGE[1], 3)
    # Luminans rata-rata dijaga: yang berubah hanya keseimbangan warna, bukan
    # tingkat terang. Tanpa normalisasi ini, gain jenuh yang kebetulan besar
    # memotong kanal ke 255 dan objek jadi bidang polos tanpa tekstur — label
    # yang menunjuk ke ruang kosong. Terukur di v14: 3,5% objek kehilangan
    # tekstur sebelum perbaikan ini.
    g = np.asarray(g, np.float32)
    g = g / max(float(g.mean()), 1e-6) * np.random.uniform(0.90, 1.10)
    return np.clip(img.astype(np.float32) * g.reshape(1, 1, 3), 0, 255).astype(np.uint8)


# ------------------------------------------------------------ fisheye v14
# Tidak bisa jadi A.Lambda: ia memindahkan piksel, jadi poligonnya harus ikut
# dipetakan. Peta mundur untuk piksel (cv2.remap), Newton per titik untuk label.

_peta_fisheye: dict[tuple[int, int, float], tuple] = {}


def _fisheye_maps(w: int, h: int, k1: float):
    # Di-cache per (w, h, k1): v14 membangun ulang dua peta float32 640x640
    # setiap pemanggilan (f:648), dan pada puluhan ribu gambar itu jadi
    # pekerjaan terbesar kedua setelah JPEG.
    kunci = (w, h, round(k1, 4))
    jadi = _peta_fisheye.get(kunci)
    if jadi is not None:
        return jadi
    cx, cy = w / 2.0, h / 2.0
    R = math.sqrt(cx * cx + cy * cy)
    ys, xs = np.indices((h, w), dtype=np.float32)
    dx, dy = (xs - cx) / R, (ys - cy) / R
    f = 1.0 + k1 * (dx * dx + dy * dy)
    jadi = ((cx + dx * f * R).astype(np.float32), (cy + dy * f * R).astype(np.float32))
    if len(_peta_fisheye) < 64:
        _peta_fisheye[kunci] = jadi
    return jadi


def _fisheye_titik(x, y, w, h, k1):
    cx, cy = w / 2.0, h / 2.0
    R = math.sqrt(cx * cx + cy * cy)
    dx, dy = (x - cx) / R, (y - cy) / R
    rs = math.hypot(dx, dy)
    if rs < 1e-9:
        return x, y
    ro = rs
    for _ in range(25):
        fx = ro + k1 * ro ** 3 - rs
        fp = 1.0 + 3.0 * k1 * ro * ro
        if abs(fp) < 1e-12:
            break
        step = fx / fp
        ro -= step
        if abs(step) < 1e-10:
            break
    if ro <= 1e-9:
        return x, y
    s = ro / rs
    return cx + dx * s * R, cy + dy * s * R


def radius_maks_objek(label) -> float:
    rm = 0.0
    for _, poli in label:
        for i in range(0, len(poli), 2):
            dx, dy = poli[i] - 0.5, poli[i + 1] - 0.5
            rm = max(rm, math.hypot(dx, dy) / math.hypot(0.5, 0.5))
    return rm


def terapkan_fisheye(img, label, k1=None, rng=None):
    """
    Lengkungkan gambar beserta poligonnya.

    Dilewati kalau objeknya terlalu besar atau terlalu ke tepi (FISHEYE_MAX_R):
    di ruang detektor objek selalu kecil dan dekat pusat-bawah, dan
    melengkungkan objek yang memenuhi frame menghasilkan bentuk yang tidak
    pernah ada di produksi.
    """
    if label and radius_maks_objek(label) > FISHEYE_MAX_R:
        return img, label, False
    rng = rng or random
    if k1 is None:
        k1 = rng.uniform(*FISHEYE_K1_RANGE)
    h, w = img.shape[:2]
    mx, my = _fisheye_maps(w, h, k1)
    keluar = cv2.remap(img, mx, my, interpolation=cv2.INTER_LINEAR,
                       borderMode=cv2.BORDER_REPLICATE)
    baru = []
    for c, poli in label:
        koor = []
        for i in range(0, len(poli), 2):
            nx, ny = _fisheye_titik(poli[i] * w, poli[i + 1] * h, w, h, k1)
            koor.extend((nx / w, ny / h))
        baru.append((c, koor))
    return keluar, saring_label(baru), True


# ------------------------------------------------- penjaga keterbacaan objek
def objek_terbaca(img_bgr, label) -> bool:
    """
    Tolak hasil augmentasi yang objeknya jadi bidang polos.

    v14 f:716-745. Ambangnya std gray < 12 di dalam masker poligon; sebelum
    penjaga ini ada, 3,5% objek kehilangan seluruh teksturnya dan labelnya
    menunjuk ke ruang kosong.
    """
    if not label:
        return True
    h, w = img_bgr.shape[:2]
    abu = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    for _, poli in label:
        titik = np.array([[poli[i] * w, poli[i + 1] * h]
                          for i in range(0, len(poli), 2)], np.int32)
        if len(titik) < 3:
            continue
        masker = np.zeros((h, w), np.uint8)
        cv2.fillPoly(masker, [titik], 255)
        piksel = abu[masker > 0]
        if piksel.size < 16:
            continue
        if float(piksel.std()) < MIN_STD_OBJEK:
            return False
        rata = float(piksel.mean())
        if not (RENTANG_MEAN_OBJEK[0] <= rata <= RENTANG_MEAN_OBJEK[1]):
            return False
    return True


# ==================================================== pipeline augmentasi
#
# Enam belas transform Fase 1 v14 (f:802-871), masing-masing jadi saklar
# tersendiri supaya bisa dimatikan satu-satu dari popup. Parameternya disalin
# apa adanya; kalau berbeda, kelompok "default (v14)" itu bohong.
#
# Urutan daftar = urutan eksekusi. Jangan diurutkan ulang: warna diacak
# SEBELUM blur dan derau, supaya deraunya tidak ikut tergeser warnanya.

def _A():
    import albumentations as A
    return A


AUG_V14 = [
    # (id, kelompok saklar v14, pembangun)
    ("flip_h",      "geo_flip_horizontal",   lambda A, p: A.HorizontalFlip(p=p.get("p", 0.5))),
    ("flip_v",      "geo_flip_vertikal",     lambda A, p: A.VerticalFlip(p=p.get("p", 0.3))),
    ("rotasi",      "geo_rotasi",            lambda A, p: A.Rotate(
        limit=p.get("derajat", 25), p=p.get("p", 0.7),
        border_mode=cv2.BORDER_CONSTANT, fill=warna_latar())),
    ("terang_kontras", "cahaya_terang_kontras", lambda A, p: A.RandomBrightnessContrast(
        brightness_limit=(p.get("terang_min", -0.15), p.get("terang_maks", 0.35)),
        contrast_limit=(p.get("kontras_min", -0.30), p.get("kontras_maks", 0.30)),
        p=p.get("p", 0.85))),
    ("gamma",       "cahaya_gamma",          lambda A, p: A.RandomGamma(
        gamma_limit=(p.get("min", 60), p.get("maks", 150)), p=p.get("p", 0.40))),
    ("blackbody",   "warna_blackbody",       lambda A, p: A.PlanckianJitter(
        mode="blackbody", p=p.get("p", 0.45))),
    ("iluminan",    "warna_iluminan_berwarna", lambda A, p: A.Lambda(
        image=iluminan_acak, p=p.get("p", ILLUM_PROB))),
    ("hue_sat",     "warna_hue_saturasi",    lambda A, p: A.HueSaturationValue(
        hue_shift_limit=p.get("hue", 50), sat_shift_limit=p.get("sat", 45),
        val_shift_limit=p.get("val", 35), p=p.get("p", 0.80))),
    ("color_jitter", "warna_color_jitter",   lambda A, p: A.ColorJitter(
        brightness=p.get("terang", 0.30), contrast=p.get("kontras", 0.30),
        saturation=p.get("saturasi", 0.45), hue=p.get("hue", 0.12),
        p=p.get("p", 0.50))),
    ("grayscale",   "warna_grayscale",       lambda A, p: A.ToGray(p=p.get("p", 0.12))),
    ("bayangan",    "cahaya_bayangan",       lambda A, p: A.RandomShadow(
        shadow_roi=(0, 0, 1, 1), num_shadows_limit=(1, 2),
        shadow_dimension=7, p=p.get("p", 0.18))),
    ("blur",        "kamera_blur",           lambda A, p: A.Blur(
        blur_limit=(3, p.get("maks", 5)), p=p.get("p", 0.25))),
    ("derau_gauss", "kamera_derau_gauss",    lambda A, p: A.GaussNoise(
        std_range=(p.get("min", 0.02), p.get("maks", 0.04)), p=p.get("p", 0.35))),
    ("derau_iso",   "kamera_derau_iso",      lambda A, p: A.ISONoise(
        color_shift=(0.01, 0.05), intensity=(0.1, 0.5), p=p.get("p", 0.20))),
    ("crop_acak",   "geo_crop_acak",         lambda A, p: A.RandomResizedCrop(
        size=p.get("sisi_hw") or (TARGET_SIZE, TARGET_SIZE),
        scale=(p.get("skala_min", 0.80), 1.0), ratio=(0.9, 1.1), p=p.get("p", 0.4))),
    ("affine",      "geo_affine",            lambda A, p: A.Affine(
        scale=(p.get("skala_min", 0.72), p.get("skala_maks", 1.10)),
        translate_percent={"x": (-p.get("geser", 0.25), p.get("geser", 0.25)),
                           "y": (-p.get("geser", 0.25), p.get("geser", 0.25))},
        rotate=0, shear=0, p=p.get("p", 0.6),
        border_mode=cv2.BORDER_CONSTANT, fill=warna_latar())),
    # Ketiganya ADA di daftar saklar v14 tetapi tidak pernah menghasilkan satu
    # berkas pun di sana: keduanya varian Fase 5, dan bawaan
    # PHASE5_VARIANTS_PER_RESULT=1 membuat n_extra=0 (f:1409), jadi tidak ada
    # varian tambahan yang pernah dipilih. Di sini ketiganya transform biasa
    # yang berdiri sendiri, jadi menyalakannya benar-benar berarti sesuatu.
    ("vignette",    "cahaya_vignette",       lambda A, p: A.Lambda(
        image=_vignette_fn(
            (p.get("kuat_min", VIGNETTE_KUAT[0]), p.get("kuat_maks", VIGNETTE_KUAT[1])),
            (p.get("radius_min", VIGNETTE_RADIUS[0]),
             p.get("radius_maks", VIGNETTE_RADIUS[1]))),
        p=p.get("p", 0.25))),
    ("downscale",   "kamera_downscale",      lambda A, p: A.Downscale(
        scale_range=(p.get("skala_min", DOWNSCALE_SKALA[0]),
                     p.get("skala_maks", DOWNSCALE_SKALA[1])),
        p=p.get("p", 0.20))),
    ("artefak_jpeg", "kamera_artefak_jpeg",  lambda A, p: A.ImageCompression(
        quality_range=(p.get("mutu_min", JPEG_MUTU[0]),
                       p.get("mutu_maks", JPEG_MUTU[1])),
        p=p.get("p", 0.25))),
]

# Tambahan gaya Roboflow yang TIDAK ada di v14.
AUG_TAMBAHAN = [
    ("rotasi_90",   lambda A, p: A.RandomRotate90(p=p.get("p", 0.5))),
    ("shear",       lambda A, p: A.Affine(
        shear={"x": (-p.get("derajat", 10), p.get("derajat", 10)),
               "y": (-p.get("derajat", 10), p.get("derajat", 10))},
        p=p.get("p", 0.3), border_mode=cv2.BORDER_CONSTANT, fill=warna_latar())),
    ("cutout",      lambda A, p: A.CoarseDropout(
        num_holes_range=(1, p.get("jumlah", 8)),
        hole_height_range=(0.02, p.get("ukuran", 0.10)),
        hole_width_range=(0.02, p.get("ukuran", 0.10)), p=p.get("p", 0.3))),
    ("eksposur",    lambda A, p: A.RandomToneCurve(
        scale=p.get("kuat", 0.25), p=p.get("p", 0.3))),
    ("saturasi",    lambda A, p: A.HueSaturationValue(
        hue_shift_limit=0, sat_shift_limit=p.get("sat", 40),
        val_shift_limit=0, p=p.get("p", 0.3))),
]

_TAMBAHAN = dict(AUG_TAMBAHAN)


def ukuran_keluaran(resep: dict) -> tuple[int, int] | None:
    """
    (H, W) yang dihasilkan preprocessing, atau None kalau Resize dimatikan.

    Dipakai crop_acak, yang harus mengeluarkan gambar seukuran gambar
    masuknya. Tanpa ini ia memakai TARGET_SIZE mati: dataset yang
    dipreprocessing ke 416 mendapat sebagian train 640 sementara valid dan
    test tetap 416, dan tidak ada satu pun pesan yang menyebutnya.
    """
    par = ((resep or {}).get("pra") or {}).get("resize")
    aktif = (KATALOG_PRA["resize"]["bawaan_aktif"] if par is None
             else par.get("aktif", True))
    if not aktif:
        return None
    par = par or {}
    return (int(par.get("tinggi") or TARGET_SIZE),
            int(par.get("lebar") or TARGET_SIZE))


def ada_aug(resep: dict) -> bool:
    """
    Apakah resep menyalakan setidaknya satu transform augmentasi?

    Menjawab dengan aturan yang sama persis dengan bangun_pipeline, tetapi
    TANPA mengimpor albumentations. Dibutuhkan sejak pipeline disusun per
    gambar: yang memutuskan sebuah fase berjalan atau tidak tidak lagi bisa
    menunggu sampai ada gambar untuk menyusunnya.
    """
    aug = (resep or {}).get("aug") or {}
    for oid, _saklar, _bangun in AUG_V14:
        par = aug.get(oid)
        if par is None or par.get("aktif", True):
            return True
    for oid, _bangun in AUG_TAMBAHAN:
        par = aug.get(oid)
        if par and par.get("aktif"):
            return True
    return False


def bangun_pipeline(resep: dict, sisi: tuple[int, int] | None = None,
                    lewati: set | None = None):
    """
    Susun albumentations.Compose dari resep.

    `lewati` = kumpulan id augmentasi yang DILEWATI (mis. flip untuk pose, yang
    ditangani manual pakai flip_idx). Kalau None, tak ada yang dilewati.

    `resep["aug"]` = {id: {aktif: bool, ...param}}. Yang tidak disebut memakai
    bawaan v14 dan dianggap AKTIF — sama seperti panel SAKLAR v14 yang seluruh
    bawaannya True.

    `sisi` (H, W) adalah ukuran keluaran yang harus dipatuhi crop_acak. Kalau
    tidak disebut, diambil dari langkah Resize di resepnya.
    """
    A = _A()
    # Mode warna diterapkan DI SINI, di pintu masuknya, bukan di tempat resep
    # disusun. Dengan begitu tidak ada jalur mana pun yang bisa melewatinya:
    # mode `warna` dengan hue_sat tertinggal menyala menghasilkan dataset yang
    # labelnya diam-diam salah — objek biru diberi label produk berkemasan
    # hijau — dan tidak ada yang menyadarinya sampai modelnya gagal.
    from . import mode_warna as _mw

    resep = _mw.terap_ke_aug(resep or {})
    aug = (resep or {}).get("aug") or {}
    if sisi is None:
        sisi = ukuran_keluaran(resep)
    lewati = lewati or set()
    urut = []
    par_bayangan = None
    for oid, _saklar, bangun in AUG_V14:
        if oid in lewati:
            continue
        par = aug.get(oid)
        if par is not None and not par.get("aktif", True):
            continue
        p = saring_par(KATALOG_AUG[oid]["param"], par or {})
        if oid == "bayangan":
            # Bayangan TIDAK lagi lewat albumentations (RandomShadow =
            # segitiga acak bertepi keras). Ia dikerjakan sebagai langkah PASCA
            # pipeline di augmentasi_sekali, memakai SILUET objek yang dilabeli
            # -> bayangan berbentuk objek projek itu, jatuh di latar, tepi
            # lembut. Parameternya dititipkan ke Compose di bawah.
            par_bayangan = p
            continue
        if oid == "crop_acak" and sisi:
            # Lewat parameter, bukan konstanta: satu-satunya yang boleh
            # menentukan ukuran keluaran adalah langkah Resize.
            p["sisi_hw"] = (int(sisi[0]), int(sisi[1]))
        urut.append(bangun(A, p))
    for oid, bangun in AUG_TAMBAHAN:
        if oid in lewati:
            continue
        par = aug.get(oid)
        if not par or not par.get("aktif"):
            continue                      # tambahan bawaannya MATI
        urut.append(bangun(A, saring_par(KATALOG_AUG[oid]["param"], par)))
    if not urut and par_bayangan is None:
        return None
    comp = A.Compose(urut, keypoint_params=A.KeypointParams(
        format="xy", label_fields=["kp_label"], remove_invisible=False))
    # Dititipkan ke objek Compose supaya augmentasi_sekali tahu harus mencor
    # bayangan siluet sesudah pipeline, tanpa mengubah tanda tangan pemanggil.
    comp._bayangan = par_bayangan
    return comp


def _rng(rng):
    """numpy Generator deterministik dari rng apa pun.

    Build memakai `random.Random` (stdlib) yang tak punya .integers()/.uniform
    ala numpy; numpy Generator dipakai apa adanya; int/None jadi benih. Dari
    random.Random diturunkan benih (getrandbits) -> tetap deterministik mengikuti
    benih build, hanya mengonsumsi sedikit dari alirannya."""
    if isinstance(rng, np.random.Generator):
        return rng
    if rng is None:
        return np.random.default_rng()
    if isinstance(rng, int):
        return np.random.default_rng(rng)
    try:
        return np.random.default_rng(rng.getrandbits(63))
    except AttributeError:
        return np.random.default_rng()


def _cor_siluet(rgb, pts_px, rng):
    """Satu bayangan: warp SILUET poligon seolah dicor cahaya rendah.

    Dikecilkan vertikal (foreshorten) + dimiringkan (shear) + digeser ke satu
    arah 'cahaya', jadi bayangannya jatuh ke SAMPING/BAWAH objek, bukan menimpa.
    Kembalikan mask float32 HxW [0..1] (tepi masih keras; dilembutkan pemanggil).
    """
    h, w = rgb.shape[:2]
    pts = np.asarray(pts_px, np.float32).reshape(-1, 2)
    if len(pts) < 3:
        return None
    sil = np.zeros((h, w), np.uint8)
    cv2.fillPoly(sil, [pts.astype(np.int32)], 255)
    x0, y0 = pts.min(0)
    x1, y1 = pts.max(0)
    diag = float(np.hypot(x1 - x0, y1 - y0)) or 1.0
    base = np.array([(x0 + x1) / 2.0, (y0 + y1) / 2.0], np.float32)  # pusat objek
    # Bayangan matahari-rendah MEMANJANG ke satu arah, bukan dipipihkan: siluet
    # diregang sepanjang arah acak (panjang 1.4-2.6x), sedikit dimiringkan, lalu
    # digeser menjauh dari objek supaya emanasi dari kakinya ke latar.
    ang = float(rng.uniform(0.0, 2.0 * np.pi))                # arah bayangan
    panjang = float(rng.uniform(1.4, 2.6))                    # regang (memanjang)
    lebar = float(rng.uniform(0.80, 1.05))
    shear = float(rng.uniform(-0.25, 0.25))
    c, s = np.cos(ang), np.sin(ang)
    R = np.array([[c, -s], [s, c]], np.float32)
    S = np.array([[lebar, shear], [0.0, panjang]], np.float32)
    Alin = (R @ S @ R.T).astype(np.float32)                  # regang sepanjang ang
    sumbu = np.array([-s, c], np.float32)                    # arah panjang (= R·y)
    off = sumbu * (float(rng.uniform(0.20, 0.55)) * diag)
    t = (base + off) - Alin @ base
    M = np.hstack([Alin, t.reshape(2, 1)]).astype(np.float32)
    cast = cv2.warpAffine(sil, M, (w, h), flags=cv2.INTER_LINEAR,
                          borderValue=0)
    return cast.astype(np.float32) / 255.0


def bayangan_siluet(rgb, polys_px, rng, par=None):
    """Cor 1-2 bayangan berbentuk SILUET objek ke LATAR (bukan menimpa objek),
    bertepi lembut dan gelap ringan. `polys_px` = daftar poligon [(x,y),...] di
    ruang piksel gambar. Mengubah & mengembalikan rgb (uint8)."""
    par = par or {}
    rng = _rng(rng)
    h, w = rgb.shape[:2]
    polys = [np.asarray(p, np.float32).reshape(-1, 2) for p in polys_px
             if len(np.asarray(p).reshape(-1, 2)) >= 3]
    if not polys:
        return rgb
    # Union siluet objek: bayangan TAK boleh menimpa objek (pilihan "latar saja").
    objek = np.zeros((h, w), np.uint8)
    for p in polys:
        cv2.fillPoly(objek, [p.astype(np.int32)], 255)
    n = int(rng.integers(1, 3))                               # 1-2 bayangan
    idx = rng.permutation(len(polys))[:n]
    mask = np.zeros((h, w), np.float32)
    for i in idx:
        cast = _cor_siluet(rgb, polys[i], rng)
        if cast is not None:
            mask = np.maximum(mask, cast)
    mask[objek > 0] = 0.0                                     # latar saja
    if mask.max() <= 0:
        return rgb
    k = max(3, int(min(h, w) * 0.03) | 1)                     # blur ganjil ~3% sisi
    mask = cv2.GaussianBlur(mask, (k, k), 0)
    # Blur menyebarkan bayangan ke tepi objek; nol-kan LAGI area objek supaya
    # piksel objek benar-benar tak tersentuh (pilihan "latar saja").
    mask[objek > 0] = 0.0
    gelap = float(rng.uniform(par.get("gelap_lo", 0.55),
                              par.get("gelap_hi", 0.82)))      # 0.55-0.82 (ringan)
    faktor = (1.0 - mask * (1.0 - gelap))[..., None]
    return np.clip(rgb.astype(np.float32) * faktor, 0, 255).astype(np.uint8)


def bayangan_blob(rgb, rng, par=None):
    """Untuk gambar NEGATIF (tanpa objek): 1-2 bayangan BLOB lembut membulat
    (bukan segitiga tajam) supaya latar tetap bervariasi. Mengembalikan rgb."""
    par = par or {}
    rng = _rng(rng)
    h, w = rgb.shape[:2]
    mask = np.zeros((h, w), np.float32)
    for _ in range(int(rng.integers(1, 3))):
        cx, cy = int(rng.uniform(0.15, 0.85) * w), int(rng.uniform(0.15, 0.85) * h)
        ax = int(rng.uniform(0.10, 0.28) * w)
        ay = int(rng.uniform(0.10, 0.28) * h)
        ang = int(rng.uniform(0, 180))
        blob = np.zeros((h, w), np.uint8)
        cv2.ellipse(blob, (cx, cy), (ax, ay), ang, 0, 360, 255, -1)
        mask = np.maximum(mask, blob.astype(np.float32) / 255.0)
    k = max(3, int(min(h, w) * 0.06) | 1)                     # blob lebih lembut
    mask = cv2.GaussianBlur(mask, (k, k), 0)
    gelap = float(rng.uniform(par.get("gelap_lo", 0.60),
                              par.get("gelap_hi", 0.85)))
    faktor = (1.0 - mask * (1.0 - gelap))[..., None]
    return np.clip(rgb.astype(np.float32) * faktor, 0, 255).astype(np.uint8)


def augmentasi_sekali(img_bgr, label, pipeline, rng=None):
    """
    Satu percobaan augmentasi pada satu gambar.

    Poligon dibawa sebagai keypoint — sama seperti v14, yang tidak memakai
    bbox_params maupun mask. Mengembalikan (img, label) atau None kalau
    hasilnya harus dibuang.

    Gambar TANPA objek tetap diaugmentasi: itu sampel negatif, dan variasi
    lampu pada latar kosong justru yang mengajari model menolak ruang kosong.
    """
    rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    par_bay = getattr(pipeline, "_bayangan", None)
    if not label:
        hasil = pipeline(image=rgb, keypoints=[], kp_label=[])
        out = hasil["image"]
        # Negatif (tanpa objek): bayangan BLOB lembut, bukan segitiga tajam.
        if par_bay:
            r = _rng(rng)
            if r.random() < par_bay.get("p", 0.18):
                out = bayangan_blob(out, r, par_bay)
        return cv2.cvtColor(out, cv2.COLOR_RGB2BGR), []

    h, w = rgb.shape[:2]
    titik, milik = [], []
    for i, (_c, poli) in enumerate(label):
        for j in range(0, len(poli), 2):
            titik.append((poli[j] * w, poli[j + 1] * h))
            milik.append(i)

    hasil = pipeline(image=rgb, keypoints=titik, kp_label=milik)
    out = hasil["image"]
    ah, aw = out.shape[:2]
    kumpul: dict[int, list[float]] = {}
    for (x, y), i in zip(hasil["keypoints"], hasil["kp_label"]):
        kumpul.setdefault(i, []).extend((x / aw, y / ah))

    baru = []
    for i, (c, _poli) in enumerate(label):
        koor = kumpul.get(i)
        if not koor or len(koor) < 6:
            continue
        baru.append((c, koor))
    baru = saring_label(baru)
    if not baru:
        return None
    # Bayangan ber-SILUET: cor bentuk objek yang dilabeli ke latar, tepi lembut.
    # Memakai poligon HASIL transform (posisi final) supaya bayangan menempel
    # pada objek di gambar keluaran.
    if par_bay:
        r = _rng(rng)
        if r.random() < par_bay.get("p", 0.18):
            polys_px = [[(koor[j] * aw, koor[j + 1] * ah)
                         for j in range(0, len(koor), 2)]
                        for (_c, koor) in baru]
            out = bayangan_siluet(out, polys_px, r, par_bay)
    return cv2.cvtColor(out, cv2.COLOR_RGB2BGR), baru


# ================================================================= POSE AUG
# Augmentasi untuk keypoint/pose — INILAH yang tak dimiliki ekspor Roboflow
# polos (court user). Titik ikut ter-transform lewat albumentations (jalur
# keypoint yang sama dengan poligon), tetapi dua hal ditangani khusus pose:
# (1) horizontal flip memakai flip_idx untuk menukar identitas kiri<->kanan —
#     tanpa itu, mirror mengajari model bahu-kiri sebagai bahu-kanan; (2) titik
# yang keluar bingkai setelah transform jadi ABSEN (v=0), bukan dibuang dari
# slot. Vertical flip dimatikan (merusak orientasi pose), sama seperti
# train-court.py (flipud=0).

def bangun_pipeline_pose(resep: dict, sisi: tuple[int, int] | None = None):
    """Pipeline aug pose: sama dengan bangun_pipeline tapi TANPA flip (hflip
    ditangani manual dengan flip_idx, vflip dimatikan)."""
    return bangun_pipeline(resep, sisi, lewati={"flip_h", "flip_v"})


def p_flip_pose(resep: dict, flip_idx=None) -> float:
    """
    Peluang flip horizontal untuk jalur pose, DIBACA DARI RESEP (0.0 = mati).

    Jalur pose melewati flip_h/flip_v di albumentations (bangun_pipeline_pose)
    dan mencerminkan sendiri memakai flip_idx. Karena itu saklar flip di resep
    HARUS dibaca di sini: tanpa ini satu-satunya yang menentukan adalah nilai
    bawaan parameter augmentasi_pose_sekali, dan saklarnya di form tidak
    berpengaruh sama sekali -- mematikan flip tetap menghasilkan separuh
    olahan tercermin. Terukur 226 dari 400 olahan (56,5%) pada projek
    court-badminton dengan flip_h aktif:false di resepnya.

    Tiga hal mematikannya, dan ketiganya aturan yang sudah berlaku di jalur
    lain:

    1. `flip_h` mati di resep -> 0,0. Peluang 0,0 yang disetel orang juga
       dihormati apa adanya, bukan dianggap "kosong" lalu dikembalikan ke 0,5.
    2. Mode warna kunci-rona (`warna`/`gerbang`) mematikan flip lewat
       mode_warna.terap_ke_aug, persis seperti jalur poligon. Tanpa melewatkan
       resep ke sana, flip manual pose akan menerobos mode warna.
    3. flip_idx KOSONG atau IDENTITAS -> 0,0. Keduanya berarti template tak
       punya pasangan cermin kiri-kanan, dan mencerminkan gambar tanpa menukar
       identitas titik melatih bahu-kiri sebagai bahu-kanan. latih_jalan.py
       (dan latih_server.py) memakai aturan yang sama persis untuk memaksa
       fliplr=0 saat training; sebelum ini, jalur BUILD tidak memakainya,
       jadi gambarnya sudah tercermin salah sebelum ultralytics melihatnya.
       `flip_idx=None` berarti "jangan periksa" (pemanggil yang menanggung).
    """
    from . import mode_warna as _mw

    aug = (_mw.terap_ke_aug(resep or {}).get("aug") or {})
    par = aug.get("flip_h")
    if par is not None and not par.get("aktif", True):
        return 0.0
    if flip_idx is not None:
        fi = list(flip_idx)
        if not fi or fi == list(range(len(fi))):
            return 0.0
    p = saring_par(KATALOG_AUG["flip_h"]["param"], par or {})
    return min(1.0, max(0.0, float(p.get("p", _PELUANG["flip_h"]))))


def _di_isian(masker, x: float, y: float) -> bool:
    """Titik (x,y) piksel mendarat di tambalan tanpa foto? False kalau tak ada
    masker. Dibulatkan ke piksel terdekat lalu dijepit ke dalam larik: titik
    tepat di tepi (x == lebar-1,0) tak boleh melempar IndexError."""
    if masker is None:
        return False
    th, tw = masker.shape[:2]
    xi = min(tw - 1, max(0, int(round(x))))
    yi = min(th - 1, max(0, int(round(y))))
    return bool(masker[yi, xi] == 0)


def augmentasi_pose_sekali(img_bgr, instans, pipeline, flip_idx=None,
                           p_flip: float = 0.5, rng=None):
    """
    Satu augmentasi pada gambar pose.

    `instans` = [{"kelas": int, "kp": [(x, y, v), ...K]}] dengan x,y TERNORMALKAN
    [0,1] dan v in {0,1,2}. Mengembalikan (img_bgr, instans_baru), atau None
    kalau tak ada instance tersisa. flip_idx panjang K (identitas kalau None).
    """
    rng = rng if rng is not None else np.random.default_rng()
    rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)

    # 1. Horizontal flip MANUAL + flip_idx. Deep-copy kp dulu supaya input tak
    #    termutasi bagi pemanggil.
    instans = [{"kelas": it["kelas"], "kp": [tuple(t) for t in it["kp"]]}
               for it in instans]
    if flip_idx and len(flip_idx) and float(rng.random()) < p_flip:
        rgb = np.ascontiguousarray(rgb[:, ::-1, :])
        for inst in instans:
            kp = inst["kp"]
            K = len(kp)
            baru_kp = list(kp)
            for i in range(K):
                j = flip_idx[i] if (i < len(flip_idx) and 0 <= flip_idx[i] < K) else i
                x, y, v = kp[i]
                baru_kp[j] = (1.0 - x, y, v)
            inst["kp"] = baru_kp

    h, w = rgb.shape[:2]
    titik, milik = [], []
    for ii, inst in enumerate(instans):
        for si, (x, y, v) in enumerate(inst["kp"]):
            if v >= 1:
                titik.append((x * w, y * h))
                milik.append((ii, si))

    # MASKER "di sini ada fotonya". Putih seukuran gambar, dibawa lewat
    # transform GEOMETRI yang sama persis dengan gambarnya (albumentations
    # memakai parameter acak yang sama untuk image dan mask dalam satu
    # panggilan), tepinya diisi 0 dan interpolasinya nearest. Transform warna,
    # blur, dan derau tak menyentuhnya: semuanya ImageOnlyTransform.
    #
    # KENAPA PERLU. Satu transform geometri saja TAK PERNAH bisa menaruh titik
    # di atas isian: piksel di posisi akhir sebuah titik selalu berasal dari
    # piksel asalnya. Tetapi DUA yang disusun bisa. remove_invisible=False
    # menahan titik yang terdorong keluar bingkai tetap hidup, lalu transform
    # berikutnya menariknya masuk lagi -- sementara isi gambar yang dulu
    # bersamanya sudah terpotong batas kanvas. Titiknya kini di dalam bingkai,
    # lolos pemeriksaan [0,1], dan v-nya tetap 2: model dilatih mencari garis
    # lapangan di tengah tambalan abu-abu polos.
    #
    # Terukur: Rotate sendiri 0 dari 21.651 titik, Affine sendiri 0 dari
    # 19.665; Rotate lalu Affine 873 dari 19.238 (4,54%). Pada versi 1
    # court-badminton yang sudah dibangun, 103 dari 8.725 titik v>0 di berkas
    # _aug (1,18%, 49 dari 400 gambar) mendarat di isian, sedangkan gambar
    # aslinya 0 dari 10.048.
    if pipeline is None:
        out = rgb
        ah, aw = h, w
        pos = {milik[k]: titik[k] for k in range(len(titik))}
        masker = None
    else:
        hasil = pipeline(image=rgb, mask=np.full((h, w), 255, np.uint8),
                         keypoints=titik, kp_label=list(range(len(titik))))
        out = hasil["image"]
        masker = hasil.get("mask")
        ah, aw = out.shape[:2]
        # remove_invisible=False -> jumlah & urutan keypoint hasil = input.
        pos = {milik[k]: hasil["keypoints"][k] for k in range(len(milik))}

    baru = []
    for ii, inst in enumerate(instans):
        kp_out = []
        for si, (x, y, v) in enumerate(inst["kp"]):
            if v == 0 or (ii, si) not in pos:
                kp_out.append((0.0, 0.0, 0))
                continue
            nx, ny = pos[(ii, si)]
            nxn, nyn = nx / aw, ny / ah
            if not (0.0 <= nxn <= 1.0 and 0.0 <= nyn <= 1.0):
                kp_out.append((0.0, 0.0, 0))          # keluar frame -> absen
            elif _di_isian(masker, nx, ny):
                kp_out.append((0.0, 0.0, 0))          # mendarat di isian -> absen
            else:
                kp_out.append((float(nxn), float(nyn), int(v)))
        if any(v >= 1 for _, _, v in kp_out):
            baru.append({"kelas": inst["kelas"], "kp": kp_out})
    if not baru:
        return None
    return cv2.cvtColor(out, cv2.COLOR_RGB2BGR), baru


def _baris_pose(inst: dict, K: int):
    """Satu instance pose -> baris YOLO-pose `cls cx cy w h (px py v)*K`.

    bbox: pakai `inst["box"]` (kotak tergambar/manual, ternormalkan x0,y0,x1,y1)
    kalau ada; kalau tidak, dari HULL titik v>=1 + sedikit padding. Selalu
    dipaksa tepat K slot dan ukuran minimal (tak pernah kotak nol-luas) supaya
    cocok dengan kpt_shape di data.yaml. None kalau tak ada titik terlihat."""
    kp = list(inst["kp"])
    if len(kp) < K:                              # jaga-jaga: selalu K slot
        kp += [(0.0, 0.0, 0)] * (K - len(kp))
    elif len(kp) > K:
        kp = kp[:K]
    box = inst.get("box")
    if box:
        x0, y0, x1, y1 = box
    else:
        vis = [(x, y) for (x, y, v) in kp if v >= 1]
        if not vis:
            return None
        xs = [p[0] for p in vis]
        ys = [p[1] for p in vis]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        pad = max(0.01, (x1 - x0 + y1 - y0) * 0.04)
        x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    x0 = min(1.0, max(0.0, x0)); y0 = min(1.0, max(0.0, y0))
    x1 = min(1.0, max(0.0, x1)); y1 = min(1.0, max(0.0, y1))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    bw, bh = max(x1 - x0, 0.01), max(y1 - y0, 0.01)   # min-size, tak degenerate
    bag = [str(int(inst["kelas"])),
           f"{cx:.6f}", f"{cy:.6f}", f"{bw:.6f}", f"{bh:.6f}"]
    for (x, y, v) in kp:
        if v == 0:
            bag += ["0.000000", "0.000000", "0"]
        else:
            bag += [f"{x:.6f}", f"{y:.6f}", str(int(v))]
    return " ".join(bag)


def tulis_label_pose(p: Path, instans: list[dict], K: int) -> int:
    """Tulis berkas label YOLO-pose satu gambar. Kembalikan jumlah instance."""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    baris = [b for b in (_baris_pose(i, K) for i in instans) if b]
    p.write_text("\n".join(baris) + ("\n" if baris else ""), encoding="utf-8")
    return len(baris)


# ================================================================= katalog
#
# Satu-satunya sumber kebenaran untuk popup "Tambah langkah". Setiap operasi
# menyebut sendiri namanya, kelompoknya, dan parameternya, jadi menambah
# operasi baru cukup di sini — templat dan JS membacanya lewat /api/versi/katalog.
#
# kelompok "default" = berasal dari aug-bal-v14 dan menyala sejak awal.
# kelompok "tambahan" = gaya Roboflow yang belum ada di v14, bawaannya mati.

def _p(jenis, bawaan, **sisa):
    return {"jenis": jenis, "bawaan": bawaan, **sisa}


KATALOG_PRA = {
    "periksa_label": {
        "nama": "Periksa label", "kelompok": "default", "bawaan_aktif": True,
        "ket": "Buang label tak sah dan jepit koordinat ke dalam bingkai.",
        "param": {}, "fn": _pra_periksa_label,
        "ringkas": lambda p: "Dibersihkan",
    },
    "resize": {
        "nama": "Resize", "kelompok": "default", "bawaan_aktif": True,
        "ket": "Ubah ukuran semua gambar. Mode fit memuat gambar utuh lalu "
               "mengisi sisa tepinya dengan warna tetap.",
        "param": {
            "mode": _p("pilih", "fit", label="Cara memuat",
                       pilihan=[["fit", "Fit (isi tepi)"],
                                ["regang", "Regang"],
                                ["isi", "Isi lalu potong"]]),
            "lebar": _p("int", TARGET_SIZE, min=64, maks=2048, langkah=32,
                        label="Lebar", satuan=" px"),
            "tinggi": _p("int", TARGET_SIZE, min=64, maks=2048, langkah=32,
                         label="Tinggi", satuan=" px"),
            # Hanya berlaku pada mode fit — dua mode lain tidak menyisakan tepi
            # untuk diisi. Bawaannya None, artinya ikut median pelat RVM;
            # katalog_json menggantinya dengan warna itu dalam heks supaya yang
            # ditawarkan popup adalah warna yang benar-benar dipakai.
            "warna": _p("warna", None, label="Warna isian tepi (mode fit)"),
        },
        "fn": _pra_resize,
        "ringkas": lambda p: f"{p.get('mode','fit')} {p.get('lebar',640)}×{p.get('tinggi',640)}",
    },
    "auto_orient": {
        "nama": "Auto-Orient", "kelompok": "tambahan", "bawaan_aktif": True,
        "ket": "Tegakkan gambar menurut EXIF orientation lalu buang "
               "metadatanya. Dimatikan berarti piksel keluar apa adanya "
               "seperti tersimpan, dan labelnya ikut.",
        "param": {}, "fn": _pra_auto_orient,
        "ringkas": lambda p: "Diterapkan",
    },
    "auto_kontras": {
        "nama": "Auto-Adjust Contrast", "kelompok": "tambahan", "bawaan_aktif": False,
        "ket": "Naikkan kontras per bagian gambar. Lebih aman daripada "
               "peregangan menyeluruh kalau ada satu sudut yang sangat terang.",
        "param": {"klip": _p("float", 2.0, min=0.5, maks=8.0, langkah=0.1,
                             label="Batas kontras")},
        "fn": _pra_auto_kontras,
        "ringkas": lambda p: f"CLAHE klip {p.get('klip', 2.0)}",
    },
    "grayscale": {
        "nama": "Grayscale", "kelompok": "tambahan", "bawaan_aktif": False,
        "ket": "Buang warna dari semua gambar. Hati-hati: warna dipakai model "
               "ini sebagai petunjuk.",
        "param": {}, "fn": _pra_grayscale,
        "ringkas": lambda p: "Semua gambar",
    },
    "potong_tetap": {
        "nama": "Static Crop", "kelompok": "tambahan", "bawaan_aktif": False,
        "ket": "Potong kotak tetap dalam persen, sama untuk setiap gambar.",
        "param": {
            "x1": _p("int", 0, min=0, maks=99, label="Tepi kiri", satuan="%"),
            "y1": _p("int", 0, min=0, maks=99, label="Tepi atas", satuan="%"),
            "x2": _p("int", 100, min=1, maks=100, label="Tepi kanan", satuan="%"),
            "y2": _p("int", 100, min=1, maks=100, label="Tepi bawah", satuan="%"),
        },
        "fn": _pra_potong_tetap,
        "ringkas": lambda p: f"{p.get('x1',0)},{p.get('y1',0)} – {p.get('x2',100)},{p.get('y2',100)}%",
    },
    "buang_bantalan": {
        "nama": "Buang bantalan", "kelompok": "tambahan", "bawaan_aktif": False,
        "ket": "Potong pita polos yang sudah terpanggang di tepi foto sumber, "
               "misalnya bantalan putih bekas Roboflow. Label ikut dipindahkan "
               "dan tidak pernah ikut terpotong.",
        "param": {
            # Sebuah baris disebut bantalan kalau simpangan bakunya di bawah
            # angka ini DAN warnanya memang terang atau gelap pekat (lihat
            # latar._rata). Bawaannya 6 mengikuti latar.py, yang memakai ambang
            # itu untuk pekerjaan yang sama pada foto ruang detektor.
            "toleransi": _p("float", 6.0, min=1.0, maks=24.0, langkah=0.5,
                            label="Batas keseragaman", satuan=" aras abu"),
        },
        "fn": _pra_buang_bantalan,
        "ringkas": lambda p: f"batas {p.get('toleransi', 6.0)} aras abu",
    },
    "buang_kosong": {
        "nama": "Filter Null", "kelompok": "tambahan", "bawaan_aktif": False,
        "ket": "Buang gambar tanpa objek. Sengaja mati: gambar berlabel kosong "
               "di sini adalah sampel negatif yang memang dikumpulkan.",
        "param": {}, "fn": _pra_buang_kosong,
        "ringkas": lambda p: "Gambar tanpa objek dibuang",
    },
    "ubah_kelas": {
        "nama": "Modify Classes", "kelompok": "tambahan", "bawaan_aktif": False,
        "ket": "Ganti nama, gabungkan, atau buang kelas tanpa menyentuh anotasi "
               "aslinya.",
        # `peta` menggabungkan/membuang (dikerjakan _pra_ubah_kelas, per label),
        # `nama` mengganti nama (dikerjakan buatversi saat menulis data.yaml).
        "param": {"peta": _p("peta_kelas", {}, label="Gabung atau buang"),
                  "nama": _p("nama_kelas", {}, label="Ganti nama")},
        "fn": _pra_ubah_kelas,
        "ringkas": lambda p: f"{len(p.get('peta') or {})} kelas diubah",
    },
}

# Urutan penerapan preprocessing. Tetap, tidak mengikuti urutan orang menambah:
# memotong sesudah resize berarti memotong piksel yang sudah dibuang.
# buang_bantalan duduk SESUDAH potong_tetap: persen Static Crop dibaca orang
# dari gambar seperti yang diunggah, bantalan dan semuanya, jadi memotong
# bantalan lebih dulu akan menggeser arti persen itu. Dan SEBELUM auto_kontras,
# karena petak CLAHE yang menumpang di perbatasan pita putih menghitung
# kontrasnya dari piksel yang sebentar lagi dibuang.
URUT_PRA = ["periksa_label", "ubah_kelas", "buang_kosong", "auto_orient",
            "potong_tetap", "buang_bantalan", "auto_kontras", "grayscale",
            "resize"]

_KET_AUG = {
    "flip_h": ("Flip horizontal", "Cermin kiri-kanan."),
    "flip_v": ("Flip vertikal", "Cermin atas-bawah."),
    "rotasi": ("Rotasi", "Putar acak. Tepinya diisi warna ruang detektor."),
    "terang_kontras": ("Terang & kontras",
                       "Rentangnya mengikuti ragam terang yang terukur di ruang detektor."),
    "gamma": ("Gamma", "Melengkungkan respons terang, bukan menggesernya."),
    "blackbody": ("Suhu warna", "Cahaya hangat sampai dingin, seperti pergantian lampu."),
    "iluminan": ("Lampu berwarna", "Meniru lampu berwarna ruang detektor yang ungu atau magenta."),
    "hue_sat": ("Hue / saturasi / nilai", "Pengacakan warna kuat."),
    "color_jitter": ("Color jitter", "Guncangan warna gabungan."),
    "grayscale": ("Grayscale acak", "Sebagian kecil salinan dibuat abu-abu."),
    "bayangan": ("Bayangan", "Bayangan jatuh acak."),
    "blur": ("Blur", "Kabur ringan, meniru fokus meleset."),
    "derau_gauss": ("Derau Gauss", "Derau sensor."),
    "derau_iso": ("Derau ISO", "Derau berwarna pada ISO tinggi."),
    "crop_acak": ("Crop acak", "Potong lalu kembalikan ke ukuran semula."),
    "affine": ("Geser & skala", "Digeser dan diperbesar-kecilkan. Tepinya diisi warna ruang "
                    "detektor."),
    "vignette": ("Vignette", "Tepi frame menggelap seperti lensa murah. Pusat gelapnya "
                    "digeser sedikit dari tengah supaya polanya tidak bisa dihafal."),
    "downscale": ("Turun-naik resolusi", "Dikecilkan lalu dikembalikan ke ukuran semula, "
                    "meniru kamera beresolusi rendah. Teksturnya hilang, bentuknya tidak."),
    "artefak_jpeg": ("Artefak JPEG", "Disimpan ulang dengan mutu rendah, meniru gambar yang "
                    "sudah berkali-kali dikompresi."),
}
_KET_TAMBAHAN = {
    "rotasi_90": ("Rotasi 90°", "Putar kelipatan 90°."),
    "shear": ("Shear", "Miringkan bidang gambar."),
    "cutout": ("Cutout", "Tutup beberapa petak acak supaya model tidak bergantung pada "
                    "satu bagian objek."),
    "eksposur": ("Eksposur", "Kurva nada, meniru over/under-exposure."),
    "saturasi": ("Saturasi", "Hanya saturasi, tanpa menggeser rona."),
}

# Angka yang boleh digeser orang. Kuncinya HARUS sama persis dengan yang
# dibaca pembangun transform di AUG_V14/AUG_TAMBAHAN, dan bawaannya HARUS sama
# dengan bawaan p.get() di sana: katalog inilah yang mengaku "bawaan dari
# v14", jadi kalau keduanya berbeda pengakuan itu bohong. tests/test_versi_par
# membandingkan keduanya baris demi baris supaya tidak bisa menyimpang diam-diam.
#
# `sisi` pada crop_acak sengaja TIDAK dibuka sebagai parameter yang bisa
# disetel orang: ia harus mengikuti ukuran resize, dan dua tempat mengatur
# ukuran keluaran adalah cara termudah menghasilkan dataset yang gambarnya
# tidak seragam. Yang menyalurkannya adalah bangun_pipeline lewat `sisi_hw`;
# sebelum itu ada, niat ini cuma tertulis di komentar dan crop_acak diam-diam
# memakai 640 pada dataset yang dipreprocessing ke ukuran lain.

# Peluang tiap transform dipakai pada satu salinan (albumentations `p=`).
_PELUANG = {
    "flip_h": 0.5, "flip_v": 0.3, "rotasi": 0.7, "terang_kontras": 0.85,
    "gamma": 0.40, "blackbody": 0.45, "iluminan": ILLUM_PROB, "hue_sat": 0.80,
    "color_jitter": 0.50, "grayscale": 0.12, "bayangan": 0.18, "blur": 0.25,
    "derau_gauss": 0.35, "derau_iso": 0.20, "crop_acak": 0.4, "affine": 0.6,
    "vignette": 0.25, "downscale": 0.20, "artefak_jpeg": 0.25,
    "rotasi_90": 0.5, "shear": 0.3, "cutout": 0.3, "eksposur": 0.3,
    "saturasi": 0.3,
}

_PAR_AUG = {
    "rotasi": {"derajat": _p("int", 25, min=0, maks=180, langkah=1,
                             label="Sudut maksimum", satuan="\u00b0")},
    # Sisi GELAP dipersempit dari -0,45 ke -0,15, dan ini bukan selera.
    #
    # Terukur pada 400 tangkapan perangkat sungguhan (sirsak-general,
    # detection_*): terang frame produksi bergerak -11% .. +36% terhadap
    # mediannya (persentil 1 sampai 99), dan cuma -8% .. +26% di p5..p95.
    # Ruang detektor itu kotak tertutup berlampu tetap; ia tidak pernah
    # menggelap 45%. Yang digelapkan 45% bukan ragam cahaya yang dipelajari
    # model, melainkan kondisi yang tidak pernah ada.
    #
    # Sisi TERANG dibiarkan di +0,35: di situ produksi memang sampai (+36% di
    # p99), jadi menyempitkannya justru membuang ragam yang nyata.
    #
    # Dasarnya, bukan karangan sendiri:
    #  - Roboflow mendokumentasikan bawaan Brightness 15% dan menasihati
    #    setelan yang sedang, karena nilai ekstrem menghasilkan gambar yang
    #    tidak menyerupai kondisi produksi.
    #  - Xu dkk., "A Comprehensive Survey of Image Augmentation Techniques for
    #    Deep Learning" (arXiv 2205.01491) sec. 4.1.1: "Two factors must be
    #    considered when using these methods: the magnitude of the operation to
    #    preserve label identity and variations in the dataset." Pada -0,45,
    #    label merek di crop objek 92x308 px terukur tidak terbaca lagi --
    #    identitas labelnya justru hilang.
    #  - Xu dkk. sec. 4.1.2: "Color image processing for augmentation assumes
    #    that the training and testing dataset distributions fluctuate in terms
    #    of colors, such as contrast." Asumsi itu bisa diuji, dan di ruang
    #    detektor berlampu tetap ia terukur meleset.
    #
    # Projek yang domainnya BELUM diukur (lapangan, video luar ruang) tidak
    # ikut dipersempit diam-diam: preset Basket menyetel angka lamanya secara
    # eksplisit (app/static/versi.js).
    "terang_kontras": {
        "terang_min": _p("float", -0.15, min=-1.0, maks=0.0, langkah=0.01,
                         label="Paling gelap"),
        "terang_maks": _p("float", 0.35, min=0.0, maks=1.0, langkah=0.01,
                          label="Paling terang"),
        "kontras_min": _p("float", -0.30, min=-1.0, maks=0.0, langkah=0.01,
                          label="Kontras terendah"),
        "kontras_maks": _p("float", 0.30, min=0.0, maks=1.0, langkah=0.01,
                           label="Kontras tertinggi"),
    },
    "gamma": {"min": _p("int", 60, min=10, maks=100, langkah=1,
                        label="Gamma terendah"),
              "maks": _p("int", 150, min=100, maks=300, langkah=1,
                         label="Gamma tertinggi")},
    "hue_sat": {"hue": _p("int", 50, min=0, maks=100, langkah=1,
                          label="Geser rona"),
                "sat": _p("int", 45, min=0, maks=100, langkah=1,
                          label="Geser saturasi"),
                "val": _p("int", 35, min=0, maks=100, langkah=1,
                          label="Geser kecerahan")},
    "color_jitter": {"terang": _p("float", 0.30, min=0.0, maks=1.0, langkah=0.01,
                                  label="Terang"),
                     "kontras": _p("float", 0.30, min=0.0, maks=1.0, langkah=0.01,
                                   label="Kontras"),
                     "saturasi": _p("float", 0.45, min=0.0, maks=1.0, langkah=0.01,
                                    label="Saturasi"),
                     "hue": _p("float", 0.12, min=0.0, maks=0.5, langkah=0.01,
                               label="Rona")},
    "blur": {"maks": _p("int", 5, min=3, maks=15, langkah=2,
                        label="Radius maksimum", satuan=" px")},
    # Derau terkuat diturunkan dari 0,10 ke 0,04, karena 0,10 lebih berisik
    # daripada objeknya sendiri.
    #
    # Terukur pada 463 objek berlabel sirsak-general: simpangan baku isi kotak
    # objek (sinyal yang harus dipelajari) median 24,5 aras abu. Derau std 0,10
    # berarti 25,5 aras abu -- SNR 0,96x, deraunya MELEBIHI sinyalnya, dan 77%
    # objek jatuh di bawah SNR 2. Pada 0,04 (10,2 aras abu) SNR mediannya 2,4x.
    # Persis yang dilarang Xu dkk. sec. 4.1.1: magnitudo harus menjaga
    # identitas label.
    #
    # Pembanding derau NYATA, dengan penaksir Immerkaer 1996: frame perangkat
    # bermedian 0,3 aras abu dan foto katalog 0,6 (p90 2,3). Penaksir ini
    # memang bias ke bawah pada JPEG, jadi ia dipakai sebagai pembanding kasar
    # saja; 0,04 tetap memberi kelonggaran berlipat di atasnya.
    #
    # Roboflow menganjurkan derau mulai ~5% sebagai titik awal, tetapi
    # satuannya PERSEN PIKSEL yang diubah, bukan simpangan baku Gauss. Angkanya
    # tidak dipakai di sini -- yang dipakai pengukuran di atas.
    "derau_gauss": {"min": _p("float", 0.02, min=0.0, maks=0.5, langkah=0.01,
                              label="Derau paling lemah"),
                    "maks": _p("float", 0.04, min=0.01, maks=1.0, langkah=0.01,
                               label="Derau paling kuat")},
    "crop_acak": {"skala_min": _p("float", 0.80, min=0.1, maks=1.0, langkah=0.01,
                                  label="Sisa luas terkecil")},
    "affine": {"skala_min": _p("float", 0.72, min=0.1, maks=1.0, langkah=0.01,
                               label="Perbesaran terkecil"),
               "skala_maks": _p("float", 1.10, min=1.0, maks=2.0, langkah=0.01,
                                label="Perbesaran terbesar"),
               "geser": _p("float", 0.25, min=0.0, maks=0.9, langkah=0.01,
                           label="Geser maksimum")},
    "vignette": {"kuat_min": _p("float", VIGNETTE_KUAT[0], min=0.0, maks=1.0,
                                langkah=0.01, label="Paling samar"),
                 "kuat_maks": _p("float", VIGNETTE_KUAT[1], min=0.0, maks=1.0,
                                 langkah=0.01, label="Paling pekat"),
                 "radius_min": _p("float", VIGNETTE_RADIUS[0], min=0.1, maks=1.5,
                                  langkah=0.01, label="Lingkar terang tersempit"),
                 "radius_maks": _p("float", VIGNETTE_RADIUS[1], min=0.1, maks=1.5,
                                   langkah=0.01, label="Lingkar terang terlebar")},
    # Rentang skala, bukan sisi piksel tetap seperti v14: pada keluaran yang
    # bukan 640 px, "kecilkan ke 320" berarti pengurangan tekstur yang
    # berbeda-beda, sedangkan rasio berarti sama di ukuran mana pun.
    "downscale": {"skala_min": _p("float", DOWNSCALE_SKALA[0], min=0.1, maks=1.0,
                                  langkah=0.01, label="Sekecil-kecilnya"),
                  "skala_maks": _p("float", DOWNSCALE_SKALA[1], min=0.1, maks=1.0,
                                   langkah=0.01, label="Sebesar-besarnya")},
    "artefak_jpeg": {"mutu_min": _p("int", JPEG_MUTU[0], min=1, maks=100, langkah=1,
                                    label="Mutu terendah"),
                     "mutu_maks": _p("int", JPEG_MUTU[1], min=1, maks=100, langkah=1,
                                     label="Mutu tertinggi")},
    "shear": {"derajat": _p("int", 10, min=1, maks=45, langkah=1,
                            label="Kemiringan", satuan="\u00b0")},
    "cutout": {"jumlah": _p("int", 8, min=1, maks=32, langkah=1,
                            label="Petak terbanyak"),
               "ukuran": _p("float", 0.10, min=0.02, maks=0.5, langkah=0.01,
                            label="Petak terbesar")},
    "eksposur": {"kuat": _p("float", 0.25, min=0.05, maks=1.0, langkah=0.01,
                            label="Kekuatan")},
    "saturasi": {"sat": _p("int", 40, min=0, maks=100, langkah=1,
                           label="Geser saturasi")},
}

# Pasangan yang tidak boleh terbalik. albumentations melempar ValueError kalau
# gamma_limit=(150, 60), dan orang yang menggeser batang bawah melewati batang
# atas tidak sedang meminta versinya gagal di tengah jalan.
PASANGAN_PAR = [("terang_min", "terang_maks"), ("kontras_min", "kontras_maks"),
                ("min", "maks"), ("skala_min", "skala_maks"),
                ("mutu_min", "mutu_maks"), ("kuat_min", "kuat_maks"),
                ("radius_min", "radius_maks")]


def _par_aug(oid: str) -> dict:
    """Peluang selalu ada; sisanya menurut operasinya."""
    return {"p": _p("peluang", _PELUANG[oid], min=0.0, maks=1.0, langkah=0.01,
                    label="Peluang dipakai"),
            **_PAR_AUG.get(oid, {})}


def saring_par(spec: dict, par: dict) -> dict:
    """
    Jepit tiap angka ke rentang katalognya, lalu betulkan pasangan min/maks
    yang terbalik.

    Nilai yang tidak dikenal katalog dibiarkan lewat: `sisi` dan `n_kelas`
    dipakai mesin tetapi sengaja tidak ditawarkan ke orang.
    """
    keluar = dict(par or {})
    for kunci, s in (spec or {}).items():
        if kunci not in keluar:
            continue
        nilai = keluar[kunci]
        jenis = s.get("jenis")
        if jenis in ("int", "float", "peluang"):
            try:
                nilai = int(nilai) if jenis == "int" else float(nilai)
            except (TypeError, ValueError):
                keluar[kunci] = s["bawaan"]
                continue
            if "min" in s:
                nilai = max(s["min"], nilai)
            if "maks" in s:
                nilai = min(s["maks"], nilai)
            keluar[kunci] = nilai
        elif jenis == "warna":
            # Heks tak sah dikembalikan ke bawaan, bukan diteruskan ke
            # np.full — yang akan melempar di tengah versi yang sudah jalan.
            keluar[kunci] = nilai if warna_bgr(nilai) else s["bawaan"]
        elif jenis == "pilih":
            sah = [a for a, _ in s.get("pilihan", [])]
            if nilai not in sah:
                keluar[kunci] = s["bawaan"]
    for bawah, atas in PASANGAN_PAR:
        if bawah not in (spec or {}) or atas not in (spec or {}):
            continue
        # Cukup SATU batang yang digeser untuk membalik pasangannya, dan popup
        # memang hanya menulis batang yang disentuh. derau_gauss.min bisa
        # sampai 0,5 sementara maks-nya masih di bawaan 0,1; yang sampai ke
        # albumentations adalah std_range=(0,5, 0,1) dan ia melempar
        # ValueError — di tengah pembuatan versi yang sudah berjalan berjam-jam.
        # Karena itu pasangan yang belum disebut diisi bawaannya dulu, bukan
        # dilewati.
        keluar.setdefault(bawah, spec[bawah].get("bawaan"))
        keluar.setdefault(atas, spec[atas].get("bawaan"))
        try:
            if keluar[bawah] > keluar[atas]:
                keluar[bawah], keluar[atas] = keluar[atas], keluar[bawah]
        except TypeError:
            pass
    return keluar


KATALOG_AUG = {}
for _oid, _saklar, _b in AUG_V14:
    _nama, _ket = _KET_AUG[_oid]
    KATALOG_AUG[_oid] = {"nama": _nama, "kelompok": "default", "bawaan_aktif": True,
                         "ket": _ket, "saklar_v14": _saklar,
                         "param": _par_aug(_oid)}
for _oid, _b in AUG_TAMBAHAN:
    _nama, _ket = _KET_TAMBAHAN[_oid]
    KATALOG_AUG[_oid] = {"nama": _nama, "kelompok": "tambahan", "bawaan_aktif": False,
                         "ket": _ket, "param": _par_aug(_oid)}


# Nama dan keterangan operasi dibaca pemakai, jadi ia ikut katalog bahasa.
# Diterjemahkan DI SINI, bukan di KATALOG_PRA/KATALOG_AUG: katalog itu
# konstanta modul yang dibangun sekali saat impor, dan membungkusnya di sana
# berarti membekukan bahasanya pada bahasa yang kebetulan berlaku waktu
# proses dinyalakan. katalog_json() dipanggil per permintaan, jadi di sinilah
# bahasanya masih bisa ditanyakan.
_TEKS_KATALOG = ("nama", "ket", "label", "satuan")


def _jalan_katalog(kerja, d):
    """Telusuri katalog, kenakan `kerja` pada tiap teks yang dibaca orang.

    Satu penelusuran dipakai dua kali: menerjemahkan (kerja = i18n.T) dan
    mendaftar msgid-nya (kerja = pencatat). Kalau keduanya ditulis terpisah,
    suatu hari yang satu bertambah dan yang lain ketinggalan, lalu ujinya
    menuduh baris katalog sebagai yatim padahal ia benar-benar dipakai.
    """
    if isinstance(d, dict):
        keluar = {}
        for k, v in d.items():
            if k == "pilihan" and isinstance(v, list):
                # [["fit", "Fit (isi tepi)"], ...]: nilainya kunci, labelnya teks.
                keluar[k] = [[x[0], kerja(x[1])] if (isinstance(x, (list, tuple))
                                                     and len(x) == 2
                                                     and isinstance(x[1], str))
                             else x for x in v]
            elif k in _TEKS_KATALOG and isinstance(v, str):
                keluar[k] = kerja(v)
            else:
                keluar[k] = _jalan_katalog(kerja, v)
        return keluar
    if isinstance(d, list):
        return [_jalan_katalog(kerja, x) for x in d]
    return d


def _terjemah_katalog(d):
    return _jalan_katalog(i18n.T, d)


def teks_katalog() -> set[str]:
    """Seluruh kalimat katalog operasi yang melewati i18n.T() saat disajikan.

    Msgid-nya tak pernah muncul sebagai argumen harfiah i18n.T() di berkas
    mana pun, jadi pengumpul berbasis parser di uji dua bahasa tidak bisa
    melihatnya. Di sinilah ia dinyatakan, dari data yang sama persis dengan
    yang nanti diterjemahkan.
    """
    kumpul: set[str] = set()

    def catat(teks):
        kumpul.add(teks)
        return teks

    _jalan_katalog(catat, _katalog_mentah())
    return kumpul


def _katalog_mentah() -> dict:
    """Katalog apa adanya, masih berbahasa sumber. Lihat katalog_json()."""
    def bersih(d):
        keluar = {}
        for k, v in d.items():
            item = {kk: vv for kk, vv in v.items() if kk not in ("fn", "ringkas")}
            # param disalin, bukan dibagi: di bawah ada bawaan yang diisi saat
            # permintaan datang, dan menulisnya ke dict katalog akan mengubah
            # katalog seluruh proses.
            item["param"] = {pk: dict(pv) for pk, pv in (v.get("param") or {}).items()}
            keluar[k] = item
        return keluar
    pra = bersih(KATALOG_PRA)
    # Warna isian tepi bawaannya bukan angka tetap melainkan median pelat RVM,
    # dan itu baru diketahui setelah pelatnya dimuat. Popup harus menawarkan
    # warna yang BENAR-BENAR dipakai kalau tidak ada yang menyentuhnya.
    warna = pra.get("resize", {}).get("param", {}).get("warna")
    if warna is not None and warna.get("bawaan") is None:
        warna["bawaan"] = hex_dari_bgr(warna_latar())
    return {"pra": pra, "aug": bersih(KATALOG_AUG), "urut_pra": URUT_PRA}


def katalog_json() -> dict:
    """Katalog untuk popup, tanpa objek Python yang tidak bisa di-JSON-kan."""
    return _terjemah_katalog(_katalog_mentah())


def terapkan_pra(img, label, resep: dict, n_kelas: int = 0,
                 orientasi: int = 1):
    """
    Jalankan seluruh preprocessing yang aktif, berurutan tetap.
    Mengembalikan None kalau gambarnya harus dibuang dari versi.

    `orientasi` adalah kode EXIF gambar ini; hanya auto_orient yang memakainya,
    dan disalurkan lewat par dengan cara yang sama seperti n_kelas.
    """
    pra = (resep or {}).get("pra") or {}
    for oid in URUT_PRA:
        meta = KATALOG_PRA[oid]
        par = pra.get(oid)
        aktif = meta["bawaan_aktif"] if par is None else par.get("aktif", True)
        if not aktif:
            continue
        p = saring_par(meta["param"], par or {})
        p.setdefault("n_kelas", n_kelas)
        p.setdefault("orientasi", orientasi)
        hasil = meta["fn"](img, label, p)
        if hasil is None:
            return None
        img, label = hasil
    return img, label
