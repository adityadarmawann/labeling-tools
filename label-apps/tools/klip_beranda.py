"""Membuat klip pendek "model sedang bekerja" untuk pita di beranda.

DIJALANKAN TANGAN, bukan bagian aplikasi. Hasilnya lima berkas .mp4 dan
posternya di app/static/video/, yang kemudian ikut dikirim seperti berkas
static lain. Ditaruh di repo supaya klipnya bisa DIBUAT ULANG: tanpa
skrip ini, klip di beranda jadi lima berkas biner yang tak seorang pun
tahu asalnya, dan memperbaruinya berarti menebak-nebak.

    .venv-gpu/bin/python tools/klip_beranda.py            # semuanya
    .venv-gpu/bin/python tools/klip_beranda.py pet basket # sebagian

Sumbernya SUNGGUHAN: bobot hasil training di akun prod darma, dijalankan
atas gambar milik akun itu juga. Tidak ada yang digambar tangan. Karena
itu skrip ini menunjuk jalur di luar repo (lihat BASE dan SUMBER_BASKET)
dan hanya bisa dijalankan di mesin yang memegang data itu.

Dua bentuk klip:
  montase  gambar diam dipotong cepat; tiap gambar: foto polos sebentar,
           lalu hasil model TERSAPU masuk dari atas ke bawah, lalu
           ditahan. Sapuan itu jujur -- yang disapu memang keluaran model
           untuk gambar itu, cuma ditampilkan bertahap.
  gerak    frame berurutan dari satu rekaman, diputar apa adanya.

Warnanya memakai palet beranda (lihat blok gaya di landing.html) supaya
klipnya terlihat bagian dari halaman, bukan tangkapan layar alat lain.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from ultralytics import YOLO

# CPU, bukan GPU, kecuali diminta: KLIP_PERANGKAT=0 tools/klip_beranda.py
# GPU di mesin ini cuma 8 GB dan dipakai BERSAMA training serta server SAM
# prod. Alat ini cuma dijalankan sesekali untuk memanggang ulang beberapa
# klip, dan beberapa menit lebih lama di CPU jauh lebih murah daripada
# membuat training yang sudah berjalan berjam-jam mati kehabisan memori.
PERANGKAT = os.environ.get("KLIP_PERANGKAT", "cpu")

BASE = Path("/home/paul/computer-vision/datasets/_unggahan/darma")
KERJA = Path(__file__).resolve().parents[1] / "app" / "static" / "video"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_BIASA = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
# Satu panggung, satu bentuk. Kelima klip dipanggang ke ukuran yang SAMA
# supaya beranda bisa memutarnya di satu bingkai besar yang tidak berubah
# tinggi saat klipnya berganti -- bingkai yang melompat tiap pergantian
# jauh lebih mengganggu daripada bingkai yang sedikit memotong gambar.
PANGGUNG = (1152, 648)
LATAR = (10, 19, 18)
SUMBER_BASKET = Path("/home/paul/computer-vision/campus-league/basketball"
                     "/smart-vision-cl/expect/audit-18-sept-2026/clip_q1_15s.mp4")

# Palet beranda, mode terang. Klipnya dipanggang sekali dan dipakai di kedua
# tema, jadi warnanya dipilih yang tetap terbaca di atas foto gelap maupun
# terang: ini warna PENANDA di atas foto, bukan warna latar halaman.
PALET = [
    (18, 165, 148),   # accent  teal
    (224, 87, 47),    # video   oranye
    (199, 125, 24),   # amber
    (47, 108, 168),   # slate
    (28, 158, 107),   # good    hijau
    (156, 96, 15),    # amber-ink
    (37, 84, 134),    # slate-ink
    (188, 69, 34),    # video-ink
]


def label_manusia(f: Path) -> list[tuple[str, tuple[float, float, float, float]]] | None:
    """Label yang DIBUAT ORANG untuk gambar ini, bukan tebakan model.

    Dipakai sebagai HAKIM, bukan sebagai gambar. Yang tampil di klip tetap
    keluaran model, tetapi gambar yang dipakai cuma yang keluaran modelnya
    cocok dengan label orang. Tanpa ini klip memamerkan kesalahan: talang
    kosong berlapis plastik basah pernah masuk sebagai "mlp 0.47", dan
    karton Full Cream sebagai "mlp 0.95" -- keduanya justru SAMPEL NEGATIF
    yang labelnya sengaja dikosongkan.

    Dua bentuk label hidup berdampingan di folder ini:
      images/<nama>.json   labelme, titik dalam piksel
      labels/<nama>.txt    YOLO-seg, titik ternormalisasi, kelas berupa
                           nomor urut di data.yaml

    Kembaliannya kotak ternormalisasi supaya kedua bentuk bisa dibandingkan
    dengan keluaran model tanpa perlu tahu ukuran gambarnya.

    None  = tak ada label sama sekali, jadi tak ada yang bisa diperiksa.
    []    = labelnya ADA dan sengaja kosong (sampel negatif).
    """
    j = f.with_suffix(".json")
    if j.exists():
        d = json.loads(j.read_text())
        w, h = d.get("imageWidth"), d.get("imageHeight")
        if not w or not h:
            return None
        keluar = []
        for bentuk in d.get("shapes", []):
            t = np.asarray(bentuk["points"], dtype=np.float32)
            keluar.append((bentuk["label"], (float(t[:, 0].min() / w),
                                             float(t[:, 1].min() / h),
                                             float(t[:, 0].max() / w),
                                             float(t[:, 1].max() / h))))
        return keluar
    t = f.parents[1] / "labels" / (f.stem + ".txt")
    if not t.exists():
        return None
    nama = _kelas_dataset(f.parents[1])
    keluar = []
    for baris in t.read_text().split("\n"):
        a = baris.split()
        if len(a) < 5:
            continue
        k = int(a[0])
        n = np.asarray([float(v) for v in a[1:]], dtype=np.float32)
        if len(n) == 4:                       # kotak: x,y,l,t di tengah
            x, y, lb, tg = n
            kot = (x - lb / 2, y - tg / 2, x + lb / 2, y + tg / 2)
        else:                                 # poligon
            xy = n[: len(n) // 2 * 2].reshape(-1, 2)
            kot = (float(xy[:, 0].min()), float(xy[:, 1].min()),
                   float(xy[:, 0].max()), float(xy[:, 1].max()))
        keluar.append((nama[k] if k < len(nama) else str(k), kot))
    return keluar


_KELAS: dict[Path, list[str]] = {}


def _kelas_dataset(akar: Path) -> list[str]:
    """Urutan kelas data.yaml. Dibaca sendiri, tanpa pustaka YAML: berkasnya
    cuma daftar '- nama' di bawah 'names:', dan menambah dependensi demi itu
    tak sepadan."""
    if akar in _KELAS:
        return _KELAS[akar]
    nama: list[str] = []
    y = akar / "data.yaml"
    if y.exists():
        ambil = False
        for baris in y.read_text().split("\n"):
            if baris.startswith("names:"):
                ambil = True
                continue
            if ambil:
                if baris.startswith("- "):
                    nama.append(baris[2:].strip())
                elif baris.strip() and not baris.startswith(" "):
                    break
    _KELAS[akar] = nama
    return nama


def _iou(a, b) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    p = (x1 - x0) * (y1 - y0)
    la = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - p
    return p / la if la > 0 else 0.0


def sesuai_label(r, nama_model: dict, gt: list) -> bool:
    """Keluaran model cocok dengan label orang: jumlahnya sama, dan tiap
    temuan berpasangan dengan label SEKELAS yang tumpang tindih.

    Ambangnya longgar (IoU 0.4): yang diperiksa bukan serapi apa poligonnya,
    melainkan apakah model menunjuk benda yang sama dengan nama yang sama.
    """
    pred = [(nama_model[int(c)], tuple(float(v) for v in k))
            for c, k in zip(r.boxes.cls.cpu().numpy(),
                            r.boxes.xyxyn.cpu().numpy())]
    if len(pred) != len(gt):
        return False
    sisa = list(gt)
    for nm, kot in pred:
        cocok = None
        for i, (gn, gk) in enumerate(sisa):
            if gn == nm and _iou(kot, gk) >= 0.4:
                cocok = i
                break
        if cocok is None:
            return False
        sisa.pop(cocok)
    return True


def warna(i: int) -> tuple[int, int, int]:
    return PALET[i % len(PALET)]


def muat(p: Path) -> np.ndarray:
    im = cv2.imread(str(p))
    if im is None:
        raise RuntimeError(f"tak terbaca: {p}")
    return cv2.cvtColor(im, cv2.COLOR_BGR2RGB)


def chip(gbr: np.ndarray, x: int, y: int, teks: str, rgb, ukuran=15) -> None:
    """Label kecil berlatar penuh, ditulis lewat PIL supaya hurufnya halus."""
    pil = Image.fromarray(gbr)
    d = ImageDraw.Draw(pil, "RGBA")
    f = ImageFont.truetype(FONT, ukuran)
    kotak = d.textbbox((0, 0), teks, font=f)
    w, h = kotak[2] - kotak[0], kotak[3] - kotak[1]
    pad_x, pad_y = 6, 4
    x = max(1, min(x, gbr.shape[1] - w - 2 * pad_x - 1))
    y = max(1, min(y, gbr.shape[0] - h - 2 * pad_y - 1))
    d.rounded_rectangle([x, y, x + w + 2 * pad_x, y + h + 2 * pad_y],
                        radius=4, fill=(*rgb, 235))
    d.text((x + pad_x, y + pad_y - kotak[1]), teks, font=f, fill=(255, 255, 255, 255))
    gbr[:] = np.asarray(pil)


def lapis_segmentasi(dasar, r, skala: float, geser=(0, 0)) -> np.ndarray:
    """Lapisan RGBA berisi mask + garis tepi + label, ukuran sama dengan dasar."""
    h, w = dasar.shape[:2]
    lapis = np.zeros((h, w, 4), np.uint8)
    if r.masks is None:
        return lapis
    kls = r.boxes.cls.cpu().numpy().astype(int)
    conf = r.boxes.conf.cpu().numpy()
    for poli, k, c in zip(r.masks.xy, kls, conf):
        if len(poli) < 3:
            continue
        p = ((np.asarray(poli) - np.asarray(geser)) * skala).astype(np.int32)
        rgb = warna(k)
        isi = np.zeros((h, w), np.uint8)
        cv2.fillPoly(isi, [p], 255)
        lapis[isi > 0, :3] = rgb
        lapis[isi > 0, 3] = 104                      # isi mask, tembus pandang
        cv2.polylines(lapis, [p], True, (*rgb, 255), 2, cv2.LINE_AA)
        x, y = p[:, 0].min(), p[:, 1].min()
        chip(lapis, int(x), int(y) - 22, f"{r.names[k]} {c:.2f}", rgb)
    return lapis


def lapis_kotak(dasar, r, skala: float, geser=(0, 0), tebal=2, ukuran=15,
                nama=True) -> np.ndarray:
    h, w = dasar.shape[:2]
    lapis = np.zeros((h, w, 4), np.uint8)
    if r.boxes is None or not len(r.boxes):
        return lapis
    for b, k, c in zip(r.boxes.xyxy.cpu().numpy(),
                       r.boxes.cls.cpu().numpy().astype(int),
                       r.boxes.conf.cpu().numpy()):
        rgb = warna(k)
        gx, gy = geser
        x1, y1, x2, y2 = ((np.asarray(b) - [gx, gy, gx, gy]) * skala).astype(int)
        cv2.rectangle(lapis, (x1, y1), (x2, y2), (*rgb, 255), tebal, cv2.LINE_AA)
        if nama:
            chip(lapis, x1, y1 - 20, f"{r.names[k]} {c:.2f}", rgb, ukuran)
    return lapis


def tempel(dasar: np.ndarray, lapis: np.ndarray, sampai_y: int | None = None,
           alfa: float = 1.0) -> np.ndarray:
    """Tempelkan lapisan RGBA, boleh hanya sampai baris tertentu (sapuan)."""
    keluar = dasar.astype(np.float32)
    a = (lapis[:, :, 3:4].astype(np.float32) / 255.0) * alfa
    if sampai_y is not None:
        tirai = np.zeros_like(a)
        tirai[:sampai_y] = 1.0
        a = a * tirai
    keluar = keluar * (1 - a) + lapis[:, :, :3].astype(np.float32) * a
    return keluar.astype(np.uint8)


def garis_sapu(gbr: np.ndarray, y: int, rgb=(18, 165, 148)) -> None:
    if 0 <= y < gbr.shape[0]:
        y0, y1 = max(0, y - 1), min(gbr.shape[0], y + 2)
        gbr[y0:y1] = (np.asarray(rgb, np.float32) * 0.85
                      + gbr[y0:y1].astype(np.float32) * 0.15).astype(np.uint8)


def tanpa_bantalan(im: np.ndarray) -> tuple[int, int, int, int]:
    """Kotak gambar SESUDAH bantalan putihnya dibuang.

    Sebagian gambar latih datang dari ekspor Roboflow, yang membuat gambar
    jadi persegi dengan menambah bidang putih rata di tepinya. Bidang itu
    bukan bagian dari fotonya, dan di klip beranda ia muncul sebagai pita
    putih yang tak bisa diterangkan oleh apa pun di halaman.
    """
    h, w = im.shape[:2]
    abu = im.mean(2)

    def polos(baris: np.ndarray) -> bool:
        return float(baris.mean()) > 243.0 and float(baris.std()) < 9.0

    atas, bawah = 0, h
    while atas < h // 3 and polos(abu[atas]):
        atas += 1
    while bawah > h * 2 // 3 and polos(abu[bawah - 1]):
        bawah -= 1
    kiri, kanan = 0, w
    while kiri < w // 3 and polos(abu[:, kiri]):
        kiri += 1
    while kanan > w * 2 // 3 and polos(abu[:, kanan - 1]):
        kanan -= 1
    if bawah - atas < 32 or kanan - kiri < 32:
        return 0, 0, w, h
    return kiri, atas, kanan, bawah


def jendela(isi: tuple[int, int, int, int],
            pusat: tuple[float, float]) -> tuple[int, int, int, int]:
    """Kotak selebar panggung di dalam kotak isi, digeser ke arah `pusat`.

    Panggungnya 16:9 dan fotonya kebanyakan persegi, jadi salah satu sisi
    harus dibuang. Yang dibuang adalah pinggiran yang paling jauh dari
    temuan model: begitu klipnya memenuhi lebar halaman, bagian yang
    dilihat orang memang bagian yang ada isinya, bukan lantai kosong.

    Memotong, bukan memberi bantalan. Foto persegi yang dipasang utuh di
    panggung lebar meninggalkan dua bidang kosong di kiri kanan, dan
    sebesar apa pun bidang itu dihias, yang terbaca tetap gambar kecil di
    tengah halaman lebar, bukan halaman yang terisi.
    """
    x0, y0, x1, y1 = isi
    lebar, tinggi = PANGGUNG
    rasio = lebar / tinggi
    cw, ch = x1 - x0, y1 - y0
    if cw / ch >= rasio:                     # isinya lebih lebar: potong kiri kanan
        jh = ch
        jw = int(round(ch * rasio))
        jy = y0
        jx = int(round(pusat[0] - jw / 2))
        jx = max(x0, min(x1 - jw, jx))
    else:                                    # isinya lebih tinggi: potong atas bawah
        jw = cw
        jh = int(round(cw / rasio))
        jx = x0
        jy = int(round(pusat[1] - jh / 2))
        jy = max(y0, min(y1 - jh, jy))
    return jx, jy, jx + jw, jy + jh


def _panel(gbr: np.ndarray, baris: list[tuple[str, str, tuple]]) -> None:
    """Kartu bacaan yang mengambang di sudut kiri bawah panggung.

    Isinya yang tak bisa dibaca dari gambarnya sendiri: kelas apa yang
    barusan ditemukan, dan seberapa yakin modelnya. Tanpa kartu ini klipnya
    cuma gambar bergerak; dengan kartu ini ia menyatakan apa yang sedang
    terjadi.

    Tanpa kalimat dan tanpa nama projek, dua sebabnya. Nama projek adalah
    nama klien, dan halaman ini tidak menyatakan siapa kliennya. Nama
    KELAS ditulis apa adanya, merek dan semuanya: itu keluaran model yang
    sebenarnya, dan memalsukannya berarti memamerkan sesuatu yang tidak
    pernah dikeluarkan modelnya. Yang dijaga rahasia hubungan kerjanya,
    bukan isi gambarnya. Kalimat perlu diterjemahkan, dan apa pun yang
    dipanggang ke dalam mp4 tidak bisa ikut berganti bahasa;
    keterangannya tinggal di HTML halamannya.

    Kartunya tidak digambar saat belum ada temuan. Kartu kosong yang
    menunggu terbaca sebagai bagian yang gagal memuat; kartu yang baru
    muncul begitu sapuan menemukan sesuatu terbaca sebagai hasil.
    """
    if not baris:
        return
    pil = Image.fromarray(gbr)
    d = ImageDraw.Draw(pil, "RGBA")
    f_kelas = ImageFont.truetype(FONT_BIASA, 18)
    f_nilai = ImageFont.truetype(FONT_MONO, 17)

    pad = 18
    lebar_kartu = 318
    tinggi_kartu = 16 + len(baris) * 30
    x0 = 36
    y0 = PANGGUNG[1] - 36 - tinggi_kartu
    d.rounded_rectangle([x0, y0, x0 + lebar_kartu, y0 + tinggi_kartu],
                        radius=13, fill=(8, 18, 17, 214),
                        outline=(255, 255, 255, 38), width=1)
    y = y0 + 8
    for nama, nilai, rgb in baris:
        d.ellipse([x0 + pad, y + 7, x0 + pad + 10, y + 17], fill=(*rgb, 255))
        d.text((x0 + pad + 20, y + 1), nama, font=f_kelas,
               fill=(236, 243, 240, 255))
        lebar_nilai = d.textbbox((0, 0), nilai, font=f_nilai)[2]
        d.text((x0 + lebar_kartu - pad - lebar_nilai, y + 2), nilai,
               font=f_nilai, fill=(150, 168, 163, 255))
        y += 30
    gbr[:] = np.asarray(pil)


def pilih_gambar(model: YOLO, calon: list[Path], mau: int, sisi: int,
                 conf: float, beda: float,
                 mutu: tuple[float, float, float] | None = None
                 ) -> list[tuple[Path, object]]:
    """Ambil gambar yang modelnya memang menemukan sesuatu, dan yang berbeda.

    Dua saringan, dua sebab yang berbeda:

    1. Harus ADA temuan. Klip yang separuh gambarnya kosong bukan sekadar
       kurang menarik, ia menampilkan model ini seolah sering tidak
       menemukan apa-apa.
    2. Harus BERBEDA. Tangkapan talang RVM punya bingkai yang itu-itu juga,
       dan enam gambar beruntun yang nyaris sama terbaca sebagai satu foto
       diam yang macet, bukan sebagai model yang bekerja berulang kali.
       Pembedanya kasar saja: warna rata-rata dan kelas temuannya. Ambang
       `beda` disetel per klip: kumpulan yang semuanya tangkapan talang
       memang berwarna mirip, dan di sana yang membedakan isinya adalah
       kelasnya, bukan warnanya.
    """
    terkumpul: list[tuple[Path, object]] = []
    terpakai: dict[int, int] = {}
    rerata: list[np.ndarray] = []
    kelas_lalu: list[int] = []
    # SATU gambar per kelas selama kelasnya masih cukup. Dua gambar mlp di
    # antara lima membuat pita terbaca sebagai model satu-kelas, padahal
    # yang hendak ditunjukkan justru kemasannya bermacam-macam.
    batas_kelas = max(1, -(-mau // max(1, len(model.names))))
    for f in calon:
        if len(terkumpul) >= mau:
            break
        try:
            r = model.predict(str(f), imgsz=sisi, conf=conf, verbose=False,
                              device=PERANGKAT)[0]
        except Exception:
            continue
        if r.boxes is None or not len(r.boxes):
            continue
        # HAKIMNYA label orang, bukan keyakinan model. Model ini belum
        # dilatih ulang, jadi angka 0.95 di sampel negatif pun tetap 0.95:
        # yang bisa membedakan benar dari salah cuma label yang sudah
        # dibuat orang untuk gambar itu.
        gt = label_manusia(f)
        if gt is None or not sesuai_label(r, model.names, gt):
            continue
        # Syarat MUTU, bukan syarat benar. Beranda itu wajah: benda yang
        # tepat tapi sebesar perangko, atau yang modelnya ragu-ragu, betul
        # belaka namun tak ada yang bisa dilihat orang dari sana. Bandnya
        # berbatas DUA sisi, sebab yang terlalu besar memenuhi bingkai
        # sampai tepi poligonnya sendiri keluar layar.
        if mutu:
            c_min, l_min, l_max = mutu
            kf = r.boxes.conf.cpu().numpy()
            kn = r.boxes.xyxyn.cpu().numpy()
            luas = (kn[:, 2] - kn[:, 0]) * (kn[:, 3] - kn[:, 1])
            if float(kf.min()) < c_min or not (l_min <= float(luas.max()) <= l_max):
                continue
        kls = sorted(set(int(c) for c in r.boxes.cls.cpu().numpy()))
        if all(terpakai.get(k, 0) >= batas_kelas for k in kls):
            continue
        # Potongan berikutnya harus kelihatan BERGANTI. Dua tangkapan talang
        # beruntun dengan kelas yang sama terbaca sebagai satu foto diam yang
        # macet, bukan sebagai model yang bekerja berulang kali.
        if terkumpul and kls == kelas_lalu:
            continue
        if beda > 0:
            try:
                kecil = cv2.resize(muat(f), (24, 24), interpolation=cv2.INTER_AREA)
            except Exception:
                continue
            rt = kecil.reshape(-1, 3).mean(0)
            if any(float(np.linalg.norm(rt - a)) < beda for a in rerata):
                continue
            rerata.append(rt)
        kelas_lalu = kls
        for k in kls:
            terpakai[k] = terpakai.get(k, 0) + 1
        terkumpul.append((f, r))
    return terkumpul


def tulis(frames, keluar: Path, fps: int, crf: int) -> None:
    h, w = frames[0].shape[:2]
    pipa = subprocess.Popen(
        ["/usr/bin/ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-an",
         "-c:v", "libx264", "-preset", "slow", "-crf", str(crf),
         "-pix_fmt", "yuv420p", "-movflags", "+faststart",
         "-profile:v", "main", "-level", "4.0", str(keluar)],
        stdin=subprocess.PIPE)
    for f in frames:
        pipa.stdin.write(np.ascontiguousarray(f).tobytes())
    pipa.stdin.close()
    if pipa.wait() != 0:
        raise RuntimeError("ffmpeg gagal")


def poster(frame: np.ndarray, nama: str) -> None:
    """Gambar diam yang tampil sebelum klipnya diputar.

    Setengah ukuran klipnya: ia cuma dilihat sekejap sebelum frame
    pertama menggantikannya, dan lima poster seukuran penuh menambah
    beban halaman pertama tanpa ada yang sempat memperhatikannya.
    """
    im = Image.fromarray(frame)
    im.resize((im.width // 2, im.height // 2), Image.LANCZOS).save(
        KERJA / f"{nama}.jpg", quality=72, optimize=True)


def montase(nama: str, bobot: str, calon: list[Path], ukur: int, n: int,
            conf: float, tugas: str, crf: int,
            beda: float = 12.0,
            mutu: tuple[float, float, float] | None = None) -> None:
    """Gambar diam dipotong cepat, masing-masing memenuhi panggung yang sama.

    Ketukannya: foto polos sebentar, hasil model tersapu masuk dari atas ke
    bawah, lalu ditahan. Barisan bacaan di panel ikut muncul menyusul
    sapuannya, jadi yang dibaca orang tumbuh bersama yang dilihatnya.
    """
    model = YOLO(bobot)
    pilih = pilih_gambar(model, calon, n, ukur, conf, beda, mutu)
    if len(pilih) < 3:
        raise RuntimeError(f"{nama}: cuma {len(pilih)} gambar berisi")
    print(f"  {nama}: {len(pilih)} gambar")

    lebar, tinggi = PANGGUNG
    FPS = 25
    # Dua kali lebih lambat daripada versi pertama. Yang pertama membaca
    # seperti kedipan: potongannya berganti sebelum mata sempat menemukan
    # apa yang disorot model, apalagi membaca namanya.
    POLOS, SAPU, TAHAN = 10, 14, 22        # 46 frame -> 1,84 dtk per gambar
    frames: list[np.ndarray] = []
    for f, r in pilih:
        asli = muat(f)
        isi = tanpa_bantalan(asli)
        kotak = (r.boxes.xyxy.cpu().numpy() if r.boxes is not None
                 and len(r.boxes) else np.zeros((0, 4), np.float32))
        if len(kotak):
            pusat = (float(((kotak[:, 0] + kotak[:, 2]) / 2).mean()),
                     float(((kotak[:, 1] + kotak[:, 3]) / 2).mean()))
        else:
            pusat = ((isi[0] + isi[2]) / 2, (isi[1] + isi[3]) / 2)
        jx0, jy0, jx1, jy1 = jendela(isi, pusat)
        skala = lebar / (jx1 - jx0)
        dasar = cv2.resize(asli[jy0:jy1, jx0:jx1], (lebar, tinggi),
                           interpolation=cv2.INTER_AREA)
        lapis = (lapis_segmentasi(dasar, r, skala, (jx0, jy0)) if tugas == "segment"
                 else lapis_kotak(dasar, r, skala, (jx0, jy0)))

        # Bacaan panel, diurut dari yang paling atas: itu pula urutan sapuan
        # menemukannya, jadi barisnya muncul searah dengan garis yang turun.
        # Yang terpotong keluar jendela tidak disebut: panel hanya boleh
        # menyebut apa yang sedang kelihatan.
        temuan = []
        if len(kotak):
            for b, k, c in zip(kotak,
                               r.boxes.cls.cpu().numpy().astype(int),
                               r.boxes.conf.cpu().numpy()):
                bx, by = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
                if not (jx0 <= bx <= jx1 and jy0 <= by <= jy1):
                    continue
                temuan.append(((float(b[1]) - jy0) * skala,
                               r.names[k], f"{c:.2f}", warna(k)))
        temuan.sort()
        temuan = temuan[:3]

        def baris(sampai_y: float) -> list:
            return [(t[1], t[2], t[3]) for t in temuan if t[0] <= sampai_y]

        for _ in range(POLOS):
            frames.append(dasar.copy())
        for i in range(SAPU):
            y = int(tinggi * (i + 1) / SAPU)
            g = tempel(dasar, lapis, sampai_y=y)
            garis_sapu(g, y)
            _panel(g, baris(y))
            frames.append(g)
        isi_penuh = tempel(dasar, lapis)
        _panel(isi_penuh, baris(tinggi))
        for _ in range(TAHAN):
            frames.append(isi_penuh.copy())
    tulis(frames, KERJA / f"{nama}.mp4", FPS, crf)
    poster(frames[POLOS + SAPU + TAHAN // 2], nama)
    kb = (KERJA / f"{nama}.mp4").stat().st_size // 1024
    print(f"  {nama}: {len(frames)} frame, {kb} KB")


POSE_ORANG = Path("/home/paul/computer-vision/smartbin/rvm/labeling-tools-dev"
                  "/models/yolov8s-pose.pt")
CL = Path("/home/paul/computer-vision/campus-league/basketball/smart-vision-cl"
          "/basketball-detection")


def _lapangan():
    """Tabel lapangan + garisnya, dari projek Campus League itu sendiri.

    Modelnya memprediksi 33 titik kunci, dan titik saja cuma tampak sebagai
    taburan noktah. Yang membuatnya terbaca sebagai LAPANGAN adalah garis di
    antaranya, dan letak garis itu tak bisa ditebak dari bobotnya: ia ada di
    tabel milik projek yang melatihnya (KP_INDEX_TO_LABEL -> LABEL_TO_COURT),
    yang sudah diukur ulang terhadap rekaman UNESA UBAYA ini juga.
    """
    import sys
    sys.path.insert(0, str(CL))
    from backend.pipeline.court import (KP_INDEX_TO_LABEL, LABEL_TO_COURT,
                                        HOOP_LEFT, HOOP_RIGHT,
                                        THREE_PT_RADIUS, THREE_PT_STRAIGHT_X)

    def busur(cx, cy, r, a0, a1, n=44):
        a = np.linspace(np.radians(a0), np.radians(a1), n)
        return [[cx + r * np.cos(t), cy + r * np.sin(t)] for t in a]

    garis = [[[0, 0], [28, 0], [28, 15], [0, 15], [0, 0]],
             [[14, 0], [14, 15]],
             busur(14, 7.5, 1.8, 0, 360)]
    for sisi in ("kiri", "kanan"):
        bx = 0.0 if sisi == "kiri" else 28.0
        hx = HOOP_LEFT[0] if sisi == "kiri" else HOOP_RIGHT[0]
        ftx = 5.8 if sisi == "kiri" else 22.2
        tanda = 1 if sisi == "kiri" else -1
        garis.append([[bx, 5.05], [ftx, 5.05], [ftx, 9.95], [bx, 9.95]])
        garis.append([[bx, 3.65], [ftx, 3.65], [ftx, 11.35], [bx, 11.35]])
        a0, a1 = (270, 90) if sisi == "kiri" else (90, 270)
        garis.append(busur(ftx, 7.5, 1.8, a0, a1))
        a0, a1 = (90, 270) if sisi == "kiri" else (270, 90)
        garis.append(busur(hx, 7.5, 1.25, a0, a1))
        for sy in (14.1, 0.9):
            garis.append([[bx, sy], [bx + tanda * THREE_PT_STRAIGHT_X, sy]])
        dx = abs((bx + tanda * THREE_PT_STRAIGHT_X) - hx)
        th = np.degrees(np.arccos(min(dx / THREE_PT_RADIUS, 1.0)))
        a0, a1 = ((90 - th, 270 + th) if sisi == "kiri" else (270 - th, 90 + th))
        garis.append(busur(hx, 7.5, THREE_PT_RADIUS, a0, a1))
        garis.append(busur(hx, 7.5, 0.23, 0, 360, 20))
    meter = [LABEL_TO_COURT.get(l) for l in KP_INDEX_TO_LABEL]
    return meter, [np.asarray(g, np.float32) for g in garis]


def gerak(nama: str, detik_mulai: float, n: int, crf: int,
          rangka: bool = True, kotak: bool = True) -> None:
    """Basket di atas rekaman pertandingan: rangka lapangan, kotak pemain,
    atau keduanya.

    Dipisah jadi dua klip karena yang ditunjukkan dua kemampuan yang
    berbeda. Satu klip berisi keduanya memaksa pemakai menebak mana yang
    mana, dan rangka lapangan yang melintasi kaki pemain justru menutupi
    kotak yang hendak diperlihatkan.

    Sumbernya klip contoh UNESA UBAYA milik projek Campus League, bukan
    frame latih: klip beranda harus menunjukkan model bekerja pada rekaman
    yang BUKAN bahan latihannya, kalau tidak yang dipamerkan cuma hafalan.

    Sumbernya 60 fps dan ditulis 30 fps tanpa frame yang dilewati, jadi
    jalannya setengah kecepatan asli. Disengaja: pada kecepatan penuh
    kotak dan garis lapangan berkelebat terlalu singkat untuk diikuti.
    """
    meter, garis_lapangan = _lapangan()
    det = YOLO(str(BASE / "basket-object-detection/.latih/L3/weights/best.pt"))
    pose = YOLO(str(BASE / "court-basketball/.latih/L1/weights/best.pt"))
    cap = cv2.VideoCapture(str(SUMBER_BASKET))
    cap.set(cv2.CAP_PROP_POS_MSEC, detik_mulai * 1000)
    # Papan skor siaran menempel di bawah frame. Dipotong karena yang hendak
    # ditunjukkan keluaran model, bukan grafis siaran milik pihak lain.
    BAWAH = 595
    lebar, tinggi = PANGGUNG
    # Jendela dihitung SEKALI, bukan per frame: jendela yang mengikuti
    # temuan tiap frame membuat gambarnya bergeser sendiri, dan pergeseran
    # itu terbaca sebagai kamera yang goyang, bukan sebagai sorotan.
    jx0, jy0, jx1, jy1 = jendela((0, 0, 1280, BAWAH), (640, BAWAH / 2))
    skala = lebar / (jx1 - jx0)
    frames = []
    H_lama = None
    while len(frames) < n:
        ok, bgr = cap.read()
        if not ok:
            break
        asli = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        rd = det.predict(asli, imgsz=1280, conf=0.4, verbose=False, device=PERANGKAT)[0]
        rp = pose.predict(asli, imgsz=1280, conf=0.25, verbose=False, device=PERANGKAT)[0]
        dasar = cv2.resize(asli[jy0:jy1, jx0:jx1], (lebar, tinggi),
                           interpolation=cv2.INTER_AREA)
        lapis = np.zeros((tinggi, lebar, 4), np.uint8)

        def ke_panggung(p: np.ndarray) -> np.ndarray:
            return ((p - np.asarray([jx0, jy0], np.float32)) * skala)

        # --- rangka lapangan lewat homografi dari titik kunci model
        H = None
        if rp.keypoints is not None and len(rp.keypoints.xy):
            xy = rp.keypoints.xy[0].cpu().numpy()
            cf = (rp.keypoints.conf[0].cpu().numpy()
                  if rp.keypoints.conf is not None else np.ones(len(xy)))
            src, dst = [], []
            for i, (pt, c) in enumerate(zip(xy, cf)):
                m = meter[i] if i < len(meter) else None
                if m is None or c < 0.55 or (pt[0] <= 0 and pt[1] <= 0):
                    continue
                src.append(m)
                dst.append(pt)
            if len(src) >= 6:
                S = np.asarray(src, np.float32)
                D = np.asarray(dst, np.float32)
                Hc, inlier = cv2.findHomography(S, D, cv2.RANSAC, 5.0)
                if Hc is not None:
                    pr = cv2.perspectiveTransform(S.reshape(-1, 1, 2), Hc).reshape(-1, 2)
                    galat = np.linalg.norm(pr - D, axis=1)
                    # Gerbang mutu. Tanpa ini satu frame dengan titik meleset
                    # menghasilkan lapangan yang MIRING di atas lapangan asli,
                    # dan satu frame salah merusak kesan seluruh klip jauh
                    # lebih dalam daripada satu frame tanpa garis.
                    if int(inlier.sum()) >= 6 and float(np.median(galat)) < 4.0:
                        H = Hc
        if H is None:
            H = H_lama                   # kamera bergoyang sesaat: pakai yang lalu
        elif H_lama is not None:
            # Diratakan antarframe: homografi yang dihitung ulang tiap frame
            # bergetar beberapa piksel, dan getaran itu yang paling kelihatan
            # begitu klipnya dipasang selebar halaman. Dinormalkan dulu karena
            # H hanya berarti sampai skala; mencampur dua H tanpa itu memberi
            # bobot yang salah.
            a = H / H[2, 2]
            b = H_lama / H_lama[2, 2]
            H = 0.45 * a + 0.55 * b
            H_lama = H
        else:
            H_lama = H
        if rangka and H is not None:
            for g in garis_lapangan:
                p = cv2.perspectiveTransform(g.reshape(-1, 1, 2), H).reshape(-1, 2)
                p = ke_panggung(p).astype(np.int32)
                cv2.polylines(lapis, [p], False, (18, 165, 148, 235), 2, cv2.LINE_AA)

        # Titik kuncinya sendiri, bukan cuma garis yang diturunkan darinya.
        # Garis saja menyembunyikan apa yang sebenarnya dikeluarkan model:
        # yang ditemukannya TITIK, dan rangka lapangan cuma akibat dari
        # titik-titik itu. Yang menonton contoh skeleton datang untuk
        # melihat titiknya.
        titik = 0
        if rangka and rp.keypoints is not None and len(rp.keypoints.xy):
            xy = rp.keypoints.xy[0].cpu().numpy()
            cf = (rp.keypoints.conf[0].cpu().numpy()
                  if rp.keypoints.conf is not None else np.ones(len(xy)))
            for pt, c in zip(xy, cf):
                if c < 0.55 or (pt[0] <= 0 and pt[1] <= 0):
                    continue
                tx, ty = ke_panggung(np.asarray(pt, np.float32)).astype(int)
                if not (0 <= tx < lebar and 0 <= ty < tinggi):
                    continue
                cv2.circle(lapis, (tx, ty), 6, (6, 24, 22, 220), -1, cv2.LINE_AA)
                cv2.circle(lapis, (tx, ty), 5, (90, 240, 220, 255), -1, cv2.LINE_AA)
                titik += 1

        # --- kotak pemain DI ATAS rangka
        hitung: dict[str, tuple[int, tuple]] = {}
        for b, kk, c in zip(rd.boxes.xyxy.cpu().numpy() if kotak
                            else np.zeros((0, 4), np.float32),
                            rd.boxes.cls.cpu().numpy().astype(int),
                            rd.boxes.conf.cpu().numpy()):
            n_kelas = rd.names[kk]
            if n_kelas == "number":
                continue                 # nomor punggung: terlalu kecil untuk dibaca
            rgb = warna(kk)
            x1, y1 = ke_panggung(np.asarray(b[:2], np.float32)).astype(int)
            x2, y2 = ke_panggung(np.asarray(b[2:], np.float32)).astype(int)
            if y1 >= tinggi or x2 <= 0 or x1 >= lebar:
                continue
            cv2.rectangle(lapis, (max(x1, 0), y1),
                          (min(x2, lebar - 1), min(y2, tinggi - 1)),
                          (*rgb, 255), 2, cv2.LINE_AA)
            chip(lapis, max(x1, 0), y1 - 18, n_kelas, rgb, 13)
            jml, _ = hitung.get(n_kelas, (0, rgb))
            hitung[n_kelas] = (jml + 1, rgb)
        gbr = tempel(dasar, lapis)
        baris = [(k, str(v[0]), v[1]) for k, v in
                 sorted(hitung.items(), key=lambda kv: -kv[1][0])[:3]]
        if titik:
            # Nama kelasnya di model memang "court", tapi yang dihitung di
            # sini titik kuncinya. Yang dibaca orang harus menyebut yang
            # dihitung, bukan nama kelas yang kebetulan ada di bobotnya.
            baris.insert(0, ("keypoint", str(titik), (90, 240, 220)))
        _panel(gbr, baris)
        frames.append(gbr)
    cap.release()
    if len(frames) < 30:
        raise RuntimeError(f"{nama}: cuma {len(frames)} frame")
    tulis(frames, KERJA / f"{nama}.mp4", 30, crf)
    poster(frames[len(frames) // 3], nama)
    kb = (KERJA / f"{nama}.mp4").stat().st_size // 1024
    print(f"  {nama}: {len(frames)} frame, {kb} KB")


# Rangka tubuh COCO-17: pasangan titik yang dihubungkan garis. Urutannya
# baku dan dipakai semua model pose COCO, jadi tabel ini berlaku untuk
# bobot pose mana pun yang dilatih atasnya.
RANGKA = [(15, 13), (13, 11), (16, 14), (14, 12), (11, 12),
          (5, 11), (6, 12), (5, 6), (5, 7), (6, 8), (7, 9), (8, 10),
          (1, 2), (0, 1), (0, 2), (1, 3), (2, 4), (3, 5), (4, 6)]


def pose(nama: str, detik_mulai: float, n: int, crf: int) -> None:
    """Rangka tubuh orang di atas rekaman pertandingan.

    Dipakai menggantikan rangka LAPANGAN. Model titik kunci lapangan masih
    meleset beberapa piksel dan belum diperbaiki, dan contoh yang hendak
    menunjukkan presisi tidak boleh dibuka dengan sesuatu yang kelihatan
    meleset. Pose orang memakai bobot COCO baku: titiknya banyak,
    rangkanya terbaca sekali lihat, dan ia memang benda yang paling sering
    dimaksud orang saat menyebut "skeleton".

    Sumbernya 60 fps dan ditulis 30 fps tanpa frame yang dilewati, jadi
    jalannya setengah kecepatan asli.
    """
    model = YOLO(str(POSE_ORANG))
    cap = cv2.VideoCapture(str(SUMBER_BASKET))
    cap.set(cv2.CAP_PROP_POS_MSEC, detik_mulai * 1000)
    BAWAH = 595
    lebar, tinggi = PANGGUNG
    jx0, jy0, jx1, jy1 = jendela((0, 0, 1280, BAWAH), (640, BAWAH / 2))
    skala = lebar / (jx1 - jx0)
    frames = []
    while len(frames) < n:
        ok, bgr = cap.read()
        if not ok:
            break
        asli = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        r = model.predict(asli, imgsz=1280, conf=0.45, verbose=False, device=PERANGKAT)[0]
        dasar = cv2.resize(asli[jy0:jy1, jx0:jx1], (lebar, tinggi),
                           interpolation=cv2.INTER_AREA)
        lapis = np.zeros((tinggi, lebar, 4), np.uint8)
        orang = 0
        if r.keypoints is not None and len(r.keypoints.xy):
            for xy, cf in zip(r.keypoints.xy.cpu().numpy(),
                              (r.keypoints.conf.cpu().numpy()
                               if r.keypoints.conf is not None
                               else np.ones(r.keypoints.xy.shape[:2]))):
                titik = {}
                for i, (pt, c) in enumerate(zip(xy, cf)):
                    if c < 0.5 or (pt[0] <= 0 and pt[1] <= 0):
                        continue
                    tx = int((pt[0] - jx0) * skala)
                    ty = int((pt[1] - jy0) * skala)
                    if 0 <= tx < lebar and 0 <= ty < tinggi:
                        titik[i] = (tx, ty)
                if len(titik) < 5:
                    continue
                orang += 1
                # Garis dulu, titik belakangan: titik yang tertimpa garis
                # kehilangan bentuk bulatnya, dan yang membuat rangka
                # terbaca sebagai rangka justru simpul-simpulnya.
                for a, b in RANGKA:
                    if a in titik and b in titik:
                        cv2.line(lapis, titik[a], titik[b],
                                 (18, 165, 148, 240), 2, cv2.LINE_AA)
                # Titiknya kecil saja. Sebelas pemain seukuran ibu jari di
                # layar: simpul sebesar lima piksel membuat tiap orang jadi
                # gumpalan titik, dan rangka yang hendak diperlihatkan
                # justru hilang di dalamnya.
                for t in titik.values():
                    cv2.circle(lapis, t, 4, (6, 24, 22, 220), -1, cv2.LINE_AA)
                    cv2.circle(lapis, t, 2, (150, 250, 232, 255), -1, cv2.LINE_AA)
        gbr = tempel(dasar, lapis)
        if orang:
            _panel(gbr, [("pose", str(orang), (120, 245, 226))])
        frames.append(gbr)
    cap.release()
    if len(frames) < 30:
        raise RuntimeError(f"{nama}: cuma {len(frames)} frame")
    tulis(frames, KERJA / f"{nama}.mp4", 30, crf)
    poster(frames[len(frames) // 3], nama)
    kb = (KERJA / f"{nama}.mp4").stat().st_size // 1024
    print(f"  {nama}: {len(frames)} frame, {kb} KB")


def calon_sirsak() -> list[Path]:
    """Sengaja DICAMPUR, bukan tangkapan RVM saja.

    sirsak-general memuat tiga macam sumber: tangkapan talang RVM
    (detection_*), foto ponsel (IMG_*), dan gambar katalog. Memakai
    talangnya saja memberi enam gambar berbingkai sama; mencampurnya
    menunjukkan model yang sama bekerja di tiga keadaan yang berbeda.
    """
    d = BASE / "sirsak-general/images"
    rvm = sorted(d.glob("detection_*_original.jpg"))[::29][:70]
    # Foto ponsel saja. Gambar KATALOG (produk di atas putih, kerap berteks
    # asing) sengaja dibuang: ia benar sebagai bahan latih, tapi di beranda
    # ia terbaca sebagai gambar stok, bukan sebagai sampah yang dipindai.
    hp = [f for f in sorted(d.glob("IMG_*.jpg"))[::17][:70]]
    campur: list[Path] = []
    for a, b in zip(rvm, hp + hp):
        campur += [a, b]
    # Satu gambar DITUNJUK, sisanya tetap dipilih model. Klipnya perlu satu
    # contoh mlp yang bersih: satu benda, satu poligon yang mengikuti tepi
    # bergerigi sachetnya. Pemilih gambar tak bisa diminta "yang poligonnya
    # rapi" -- ia hanya tahu ada temuan atau tidak -- jadi yang ini
    # disisipkan di depan antrean, bukan dipaksakan masuk: ia tetap lewat
    # saringan yang sama seperti calon lain.
    # Satu contoh sachet dijamin ikut, diambil dari PELABELAN TERBARU.
    # Dulu barisnya menunjuk satu nama berkas; sebelum itu ia bersandar pada
    # awalan "detection_mlp_". Keduanya salah sandaran: awalan itu tebakan
    # mesin RVM sewaktu memungut, bukan keputusan orang.
    # Dipotong DULU, baru sachetnya disisipkan. Urutan sebaliknya pernah
    # membuat potongan 140 itu habis dimakan sachet, sehingga tak tersisa
    # satu pun calon berkelas lain dan klipnya gagal dibuat.
    campur = campur[:140]
    # Sachet DAN kaleng dijamin ikut, keduanya dari label orang. Keterangan
    # di beranda menjanjikan "botol, kaleng, tetra, dan dua lagi", dan
    # kaleng nyaris tak pernah muncul di potongan talang yang diambil
    # berjarak: tanpa baris ini pita itu menjanjikan kaleng lalu tak
    # memperlihatkannya.
    campur[1:1] = berlabel(d, "kaleng", 80)
    campur[1:1] = berlabel(d, "mlp", 150)
    return campur


def berlabel(d: Path, kelas: str, mau: int) -> list[Path]:
    """Gambar yang LABEL ORANGnya satu benda berkelas `kelas`, dari yang
    paling baru dilabeli.

    Urutannya waktu ubah berkas labelnya, bukan nama berkas gambarnya, dan
    bukan pula tebakan model: yang diminta adalah hasil pelabelan terbaru.
    Dibatasi pada yang isinya SATU bentuk supaya contohnya terbaca -- satu
    benda, satu poligon, satu baris di kartu.
    """
    js = sorted(d.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    keluar: list[Path] = []
    for j in js:
        if len(keluar) >= mau:
            break
        try:
            bentuk = json.loads(j.read_text()).get("shapes", [])
        except Exception:
            continue
        if len(bentuk) == 1 and bentuk[0].get("label") == kelas:
            g = j.with_suffix(".jpg")
            if g.exists():
                keluar.append(g)
    return keluar


def _selang_seling(berkas: list[Path]) -> list[Path]:
    """Urutkan bergiliran per merek, bukan menurut abjad.

    Nama berkasnya diawali merek ("ades-1500ml_g...", "fanta-390ml_g..."),
    jadi urutan abjad berarti ratusan ades dulu, baru coca-cola, dan
    seterusnya. Pemilih gambar membaca dari depan dan berhenti begitu
    cukup, sehingga klipnya cuma memuat dua merek pertama -- padahal yang
    hendak ditunjukkan justru model ini mengenali banyak merek.
    """
    kelompok: dict[str, list[Path]] = {}
    for f in berkas:
        kelompok.setdefault(f.name.split("_g2")[0], []).append(f)
    antre = [v for _, v in sorted(kelompok.items())]
    keluar: list[Path] = []
    for i in range(max(len(v) for v in antre)):
        for v in antre:
            if i < len(v):
                keluar.append(v[i])
    return keluar


def calon_coca() -> list[Path]:
    d = BASE / "coca-cola"
    return _selang_seling(sorted(d.glob("*_orig.jpg"))[::3])[:300]


def calon_frisian() -> list[Path]:
    d = BASE / "frisian-flag"
    # "_orig": foto tangkapan asli, bukan hasil augmentasi (rp10/z30t/rm20)
    # yang isinya gambar yang sama diputar atau dipotong.
    return _selang_seling(sorted(d.glob("*_orig.jpg"))[::3])[:300]


if __name__ == "__main__":
    mau = sys.argv[1:] or ["sirsak", "pet", "logo", "frisian", "pose",
                           "pemain", "f-poligon", "f-kotak", "f-skeleton"]
    UKUR, N, CRF = 640, 5, 30
    # (keyakinan terendah, luas terkecil, luas terbesar), luas relatif gambar
    # Batas bawahnya 0.025, bukan 0.06: kaleng di dasar talang memang kecil
    # di foto aslinya, dan panggung memotong mendekat sebelum menampilkan,
    # jadi 0.06 diam-diam membuang seluruh kelas kaleng.
    MUTU = (0.80, 0.025, 0.45)
    if "sirsak" in mau:
        montase("sirsak", str(BASE / "sirsak-general/.latih/L3/weights/best.pt"),
                calon_sirsak(), UKUR, N, 0.45, "segment", CRF, mutu=MUTU)
    if "pet" in mau:
        montase("pet", str(BASE / "coca-cola/.latih/L10/weights/best.pt"),
                calon_coca(), UKUR, N, 0.5, "segment", CRF, beda=0.0)
    if "logo" in mau:
        montase("logo", str(BASE / "coca-cola/.latih/L8/weights/best.pt"),
                calon_coca(), UKUR, N, 0.45, "detect", CRF, beda=0.0)
    if "frisian" in mau:
        montase("frisian", str(BASE / "frisian-flag/.latih/L7/weights/best.pt"),
                calon_frisian(), UKUR, N, 0.5, "segment", CRF, beda=0.0)
    if "pose" in mau:
        pose("pose", 6.5, 190, 31)
    if "pemain" in mau:
        gerak("pemain", 6.5, 190, 31, rangka=False, kotak=True)

    # Klip halaman fitur: panggung yang JAUH lebih memanjang. Di beranda
    # klipnya duduk di samping daftar dan 16:9 pas; di halaman fitur ia
    # membentang selebar wadah tanpa apa pun di sebelahnya, dan 16:9
    # selebar itu jadi sebuah balok yang mendorong teks berikutnya jauh
    # ke bawah layar.
    PANGGUNG = (1280, 548)
    if "f-poligon" in mau:
        montase("f-poligon", str(BASE / "sirsak-general/.latih/L3/weights/best.pt"),
                calon_sirsak(), UKUR, 3, 0.45, "segment", CRF, mutu=MUTU)
    if "f-kotak" in mau:
        # Pemain basket, bukan foto botol. Contoh kotak harus memperlihatkan
        # BANYAK kotak atas benda yang bentuknya tak perlu dicatat; satu
        # botol yang memenuhi layar tak menerangkan apa-apa soal kotak, dan
        # mereknya terbaca sebesar judul.
        gerak("f-kotak", 6.5, 130, 31, rangka=False, kotak=True)
    if "f-skeleton" in mau:
        pose("f-skeleton", 6.5, 130, 31)
