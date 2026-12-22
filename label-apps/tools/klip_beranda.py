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

import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from ultralytics import YOLO

BASE = Path("/home/paul/computer-vision/datasets/_unggahan/darma")
KERJA = Path(__file__).resolve().parents[1] / "app" / "static" / "video"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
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
    """Kotak gambar SESUDAH bantalan putihnya dibuang, lalu dipersegi.

    Sebagian gambar latih datang dari ekspor Roboflow, yang membuat gambar
    jadi persegi dengan menambah bidang putih rata di tepinya. Bidang itu
    bukan bagian dari fotonya, dan di tile beranda ia muncul sebagai pita
    putih di atas klip yang tak bisa diterangkan oleh apa pun di halaman.

    Dikembalikan kotak persegi di tengah bagian yang bukan bantalan, supaya
    tilenya tetap 1:1 tanpa gambarnya dipipihkan.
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
    sisi = min(bawah - atas, kanan - kiri)
    if sisi < 32:
        return 0, 0, w, h
    cx, cy = (kiri + kanan) // 2, (atas + bawah) // 2
    x0 = max(0, min(w - sisi, cx - sisi // 2))
    y0 = max(0, min(h - sisi, cy - sisi // 2))
    return x0, y0, x0 + sisi, y0 + sisi


def pilih_gambar(model: YOLO, calon: list[Path], mau: int, sisi: int,
                 conf: float, beda: float) -> list[tuple[Path, object]]:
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
    batas_kelas = max(2, -(-mau // max(1, len(model.names))))
    for f in calon:
        if len(terkumpul) >= mau:
            break
        try:
            r = model.predict(str(f), imgsz=sisi, conf=conf, verbose=False,
                              device=0)[0]
        except Exception:
            continue
        if r.boxes is None or not len(r.boxes):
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


def montase(nama: str, bobot: str, calon: list[Path], sisi: int, n: int,
            conf: float, tugas: str, crf: int, beda: float = 12.0) -> None:
    model = YOLO(bobot)
    pilih = pilih_gambar(model, calon, n, 640, conf, beda)
    if len(pilih) < 3:
        raise RuntimeError(f"{nama}: cuma {len(pilih)} gambar berisi")
    print(f"  {nama}: {len(pilih)} gambar")

    FPS = 25
    POLOS, SAPU, TAHAN = 5, 7, 11          # frame per ketukan -> 23/25 dtk
    frames: list[np.ndarray] = []
    for f, r in pilih:
        asli = muat(f)
        x0, y0, x1, y1 = tanpa_bantalan(asli)
        skala = sisi / (x1 - x0)
        dasar = cv2.resize(asli[y0:y1, x0:x1], (sisi, sisi),
                           interpolation=cv2.INTER_AREA)
        lapis = (lapis_segmentasi(dasar, r, skala, (x0, y0)) if tugas == "segment"
                 else lapis_kotak(dasar, r, skala, (x0, y0)))
        for i in range(POLOS):
            frames.append(dasar.copy())
        for i in range(SAPU):
            y = int(sisi * (i + 1) / SAPU)
            g = tempel(dasar, lapis, sampai_y=y)
            garis_sapu(g, y)
            frames.append(g)
        penuh = tempel(dasar, lapis)
        for i in range(TAHAN):
            frames.append(penuh.copy())
    tulis(frames, KERJA / f"{nama}.mp4", FPS, crf)
    poster(frames[POLOS + SAPU + 2], nama)
    print(f"  {nama}: {len(frames)} frame -> {(KERJA / f'{nama}.mp4').stat().st_size//1024} KB")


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


def gerak(nama: str, detik_mulai: float, n: int, lebar: int, crf: int) -> None:
    """Basket: rangka lapangan + kotak pemain, di atas rekaman pertandingan.

    Sumbernya klip contoh UNESA UBAYA milik projek Campus League, bukan
    frame latih: klip beranda harus menunjukkan model bekerja pada rekaman
    yang BUKAN bahan latihannya, kalau tidak yang dipamerkan cuma hafalan.

    Sumbernya 60 fps. Frame diambil berselang satu lalu ditulis 30 fps,
    jadi gerakannya sama cepat dengan aslinya, bukan gerak lambat.
    """
    meter, garis_lapangan = _lapangan()
    det = YOLO(str(BASE / "basket-object-detection/.latih/L3/weights/best.pt"))
    pose = YOLO(str(BASE / "court-basketball/.latih/L1/weights/best.pt"))
    cap = cv2.VideoCapture(str(SUMBER_BASKET))
    cap.set(cv2.CAP_PROP_POS_MSEC, detik_mulai * 1000)
    # Papan skor siaran menempel di bawah frame. Dipotong karena yang hendak
    # ditunjukkan keluaran model, bukan grafis siaran milik pihak lain.
    BAWAH = 595
    # Genap: h264 dengan yuv420p mencicil warna per dua piksel, jadi sisi
    # ganjil ditolak encodernya dan pipanya putus tanpa pesan yang jelas.
    tinggi = round(lebar * BAWAH / 1280) // 2 * 2
    frames = []
    H_lama = None
    while len(frames) < n:
        ok, bgr = cap.read()
        if not ok:
            break
        if not cap.read()[0]:            # lewati satu: 60 fps -> 30 fps
            break
        asli = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        rd = det.predict(asli, imgsz=1280, conf=0.4, verbose=False, device=0)[0]
        rp = pose.predict(asli, imgsz=1280, conf=0.25, verbose=False, device=0)[0]
        skala = lebar / asli.shape[1]
        dasar = cv2.resize(asli[:BAWAH], (lebar, tinggi), interpolation=cv2.INTER_AREA)
        lapis = np.zeros((tinggi, lebar, 4), np.uint8)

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
            # di tile kecil. Dinormalkan dulu karena H hanya berarti sampai
            # skala; mencampur dua H tanpa itu memberi bobot yang salah.
            a = H / H[2, 2]
            b = H_lama / H_lama[2, 2]
            H = 0.45 * a + 0.55 * b
            H_lama = H
        else:
            H_lama = H
        if H is not None:
            for g in garis_lapangan:
                p = cv2.perspectiveTransform(g.reshape(-1, 1, 2), H).reshape(-1, 2)
                p = (p * skala).astype(np.int32)
                cv2.polylines(lapis, [p], False, (18, 165, 148, 235), 2, cv2.LINE_AA)

        # --- kotak pemain DI ATAS rangka
        for b, kk, c in zip(rd.boxes.xyxy.cpu().numpy(),
                            rd.boxes.cls.cpu().numpy().astype(int),
                            rd.boxes.conf.cpu().numpy()):
            n_kelas = rd.names[kk]
            if n_kelas == "number":
                continue                 # nomor punggung: terlalu kecil di tile
            rgb = warna(kk)
            x1, y1 = int(b[0] * skala), int(b[1] * skala)
            x2, y2 = int(b[2] * skala), int(b[3] * skala)
            if y1 >= tinggi:
                continue
            cv2.rectangle(lapis, (x1, y1), (x2, min(y2, tinggi - 1)),
                          (*rgb, 255), 2, cv2.LINE_AA)
            chip(lapis, x1, y1 - 16, n_kelas, rgb, 11)
        frames.append(tempel(dasar, lapis))
    cap.release()
    if len(frames) < 30:
        raise RuntimeError(f"{nama}: cuma {len(frames)} frame")
    tulis(frames, KERJA / f"{nama}.mp4", 30, crf)
    poster(frames[len(frames) // 3], nama)
    print(f"  {nama}: {len(frames)} frame -> {(KERJA / f'{nama}.mp4').stat().st_size//1024} KB")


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
    return campur[:140]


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
    mau = sys.argv[1:] or ["sirsak", "pet", "logo", "frisian", "basket"]
    SISI, CRF = 456, 31
    if "sirsak" in mau:
        montase("sirsak", str(BASE / "sirsak-general/.latih/L3/weights/best.pt"),
                calon_sirsak(), SISI, 7, 0.45, "segment", CRF)
    if "pet" in mau:
        montase("pet", str(BASE / "coca-cola/.latih/L10/weights/best.pt"),
                calon_coca(), SISI, 7, 0.5, "segment", CRF, beda=0.0)
    if "logo" in mau:
        montase("logo", str(BASE / "coca-cola/.latih/L8/weights/best.pt"),
                calon_coca(), SISI, 7, 0.45, "detect", CRF, beda=0.0)
    if "frisian" in mau:
        montase("frisian", str(BASE / "frisian-flag/.latih/L7/weights/best.pt"),
                calon_frisian(), SISI, 7, 0.5, "segment", CRF, beda=0.0)
    if "basket" in mau:
        gerak("basket", 6.5, 150, 820, 32)
