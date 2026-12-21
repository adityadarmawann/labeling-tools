"""
Mengurus dataset sebagai "projek": daftar berkartu, ganti nama, duplikat,
gabungkan, dan buang ke tempat sampah.

BATAS YANG TIDAK BOLEH DILANGGAR
--------------------------------
Seluruh operasi di sini menyentuh berkas sungguhan, sebagian ribuan sekaligus.
Tiga aturan menjaganya:

1. **Hanya di dalam ruang kerja akun itu sendiri.** Folder dataset bersama
   (`datasets_root`) boleh dibaca tapi tidak boleh diubah — isinya dipakai
   orang lain, dan sebagian aslinya milik proyek lain di mesin ini.

2. **Nama dibersihkan, bukan dipercaya.** Nama projek datang dari kotak isian.
   Tanpa dibersihkan, `../` di dalamnya cukup untuk memindahkan folder ke luar
   ruang kerja.

3. **Menghapus berarti memindahkan.** Tidak ada `rmtree` di berkas pengguna.
   Yang dibuang mendarat di `_sampah/` dengan cap waktu, dan bisa
   dikembalikan dengan memindahkannya balik lewat berkas manajer biasa.
"""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from ..config import ANN_EXT, FOLDER_INTERNAL, IMG_EXT
from ..log import catat
from .. import i18n

log = catat("labelapp.projek")

SAMPAH = "_sampah"

# Folder yang tidak pernah muncul sebagai projek.
# _scan-cache: cache hasil pindai (session.py, di bawah uploads_root). Bukan
# projek -> jangan pernah muncul sebagai kartu, apa pun root yang didaftar.
_SEMBUNYI = {SAMPAH, "_unggahan", "_scan-cache"}

# Jenis media projek: "image" (bawaan) atau "video". Disimpan di berkas
# pendamping tersendiri supaya terpisah dari .tugas.json (yang lahir belakangan
# saat ada undangan/penugasan); projek lama tanpa berkas ini = "image".
BERKAS_JENIS = ".projek.json"
JENIS_SAH = ("image", "video")
JENIS_BAWAAN = "image"


def jenis_projek(d: Path) -> str:
    """Jenis media sebuah projek, dibaca dari .projek.json. Bawaan 'image'."""
    try:
        j = json.loads((Path(d) / BERKAS_JENIS).read_text(encoding="utf-8"))
        v = str(j.get("jenis") or "").strip().lower()
        return v if v in JENIS_SAH else JENIS_BAWAAN
    except (OSError, ValueError):
        return JENIS_BAWAAN


def sah_jenis(jenis: str) -> str:
    j = str(jenis or "").strip().lower()
    return j if j in JENIS_SAH else JENIS_BAWAAN

# Folder internal yang dilewati saat menelusuri ISI sebuah projek: keranjang
# "Hapus dari projek" (_sampah-gambar) dan folder projek video (_sumber, klip).
# Isinya bukan gambar dataset, jadi _survei dan sidebar harus melewatinya persis
# seperti scanner (lihat scanner.tersembunyi) — kalau tidak, gambar yang sudah
# dibuang atau video/klip tetap terhitung di sidebar sementara papan yang
# memakai scanner tidak, dan lencananya jadi lebih besar dari isinya.
_LEWATI_DALAM = set(FOLDER_INTERNAL)

# Batas penelusuran per folder. Tanpa ini, satu dataset 300 ribu berkas
# membuat halaman daftar menggantung setiap kali dibuka.
#
# Dinaikkan dari 20.000 setelah _survei ditulis ulang memakai os.scandir.
# Batas lama membuat projek produksi terbesar berhenti dihitung di tengah
# jalan: kartunya menyebut "≥10.187 gambar" untuk 11.319 yang sebenarnya, dan
# angka itu ikut ke lencana sidebar. Dengan penelusuran yang sekarang, seluruh
# 22.640 entrinya terbaca dalam 80 ms — lebih cepat daripada 542 ms yang dulu
# dibayar untuk jawaban yang bahkan tidak lengkap.
MAKS_TELUSUR = 60_000


# ------------------------------------------------------------------ kemajuan
#
# Pola yang sama dengan impor dan splitting: dict di memori plus rute polling.
# Menyalin 1,2 GB memakan menit, dan tanpa laporan tombolnya tampak mati.

_maju: dict[str, dict] = {}
_kunci_maju = __import__("threading").Lock()


def catat_maju(kunci: str, **nilai) -> None:
    if kunci:
        with _kunci_maju:
            _maju.setdefault(kunci, {}).update(nilai)


def kemajuan(kunci: str) -> dict:
    with _kunci_maju:
        return dict(_maju.get(kunci) or {})


def bersihkan_maju(kunci: str) -> None:
    if kunci:
        with _kunci_maju:
            _maju.pop(kunci, None)


class Tolak(Exception):
    """Permintaan yang tidak boleh dijalankan, dengan alasan untuk pengguna."""


def bersihkan_nama(s: str) -> str:
    """Nama folder projek yang aman: tanpa pemisah path, titik depan, spasi tepi."""
    s = re.sub(r"[^\w .()-]+", "-", str(s or "").strip(), flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip(" .-")
    return s[:80]


def _didalam(anak: Path, induk: Path) -> bool:
    try:
        anak.resolve().relative_to(induk.resolve())
        return True
    except (ValueError, OSError):
        return False


def _folder(root: Path, nama: str) -> Path:
    """Folder projek `nama` di dalam `root`, dengan seluruh pemeriksaannya."""
    bersih = bersihkan_nama(nama)
    if not bersih:
        raise Tolak("nama projek kosong atau seluruhnya karakter terlarang")
    d = (Path(root) / bersih)
    if not _didalam(d, Path(root)):
        raise Tolak("nama itu menunjuk ke luar ruang kerja sendiri")
    return d


# ============================================================
# DAFTAR
# ============================================================

def anotasi_untuk(gambar: Path) -> Path | None:
    """
    Berkas anotasi milik sebuah gambar, kalau ada.

    Dua tata letak beredar dan keduanya harus dikenali. Labelme menaruh
    `.json` bersebelahan dengan gambarnya; YOLO menaruh `.txt` di folder
    `labels/` yang sejajar dengan `images/`. Memeriksa `.json` saja membuat
    seluruh dataset YOLO tampak belum berlabel — terukur pada
    botol-kaleng-tetra-mlp-cup-1: 11.321 berkas .txt, nol .json.
    """
    j = gambar.with_suffix(".json")
    if j.is_file():
        return j
    t = gambar.with_suffix(".txt")
    if t.is_file():
        return t
    if gambar.parent.name == "images":
        t = gambar.parent.parent / "labels" / (gambar.stem + ".txt")
        if t.is_file():
            return t
    return None


# Hasil penelusuran disimpan sebentar. Setiap halaman projek — papan, grid,
# rincian job, halaman bagi, versi, unggah — memanggilnya lewat konteks(),
# dan pada projek produksi terbesar sekali telusur memakan 542 ms untuk 11.319
# gambar. Delapan orang yang sedang melabeli membayar itu di setiap muat
# halaman, hanya untuk mengisi angka di sidebar.
#
# CATATAN UKURAN, bukan penanda yang harus dipercaya buta.
#
# _survei menelusuri seluruh folder, dan setiap halaman projek memanggilnya
# lewat konteks(). Pada projek produksi terbesar — 11.319 gambar — sekali
# telusur memakan 542 ms, dan itu dibayar di tiap muat halaman hanya untuk
# mengisi angka di sidebar.
#
# Simpanan sempat dipasang untuk menutupnya, dikunci penanda perubahan dan cap
# folder. Ia dicabut lagi: pada mesin ini menambah berkas ternyata tidak selalu
# mengubah waktu folder induknya, jadi angka yang tampil bisa tertinggal tanpa
# ada yang bisa menjelaskan kapan. Simpanan yang pembatalannya tidak dipahami
# lebih berbahaya daripada halaman yang lambat.
_survei_cache: dict[str, tuple[float, dict]] = {}
_survei_lock = threading.Lock()
# Simpanan BERBATAS WAKTU, bukan berbasis waktu-ubah folder. Lihat _survei:
# simpanan lama berkunci mtime folder dicabut karena menambah berkas tak selalu
# mengubahnya -> angka tertinggal tanpa batas. TTL tak punya masalah itu: paling
# lama basi 15 detik lalu dihitung ulang, tak pernah basi selamanya. Permukaan
# KERJA (grid, papan anotasi) tidak memakai _survei -- mereka membaca sess.items
# yang selalu segar -- jadi yang bisa basi sejenak hanya ANGKA RINGKAS di kartu
# daftar & sidebar, dan itu sepadan dengan menghindari telusur 30rb entri tiap
# render. Projek 30rb gambar: ~500 ms telusur jadi O(1) dalam jendela ini.
_SURVEI_TTL = 15.0


def _kunci_survei(d) -> str:
    """Kunci cache yang SAMA apa pun bentuk path pemanggil (resolve), supaya
    invalidasi dari rute mutasi pasti mengenai entri yang dibuat saat render."""
    try:
        return str(Path(d).resolve())
    except OSError:
        return str(Path(d))


def lupakan_survei(d) -> None:
    """Buang entri cache survei satu projek -> dihitung ulang segar pada render
    berikutnya. Dipanggil dari tiap mutasi yang mengubah jumlah gambar/anotasi
    (unggah, rescan, tulis anotasi), supaya kartu & sidebar tak tertinggal.
    Murah (pop berkunci); kalau suatu jalur terlewat, entrinya toh pulih sendiri
    dalam _SURVEI_TTL detik, jadi paling buruk angka basi sejenak, bukan rusak."""
    kunci = _kunci_survei(d)
    with _survei_lock:
        _survei_cache.pop(kunci, None)


def _survei(d: Path) -> dict:
    """Pembungkus ber-TTL atas _survei_hitung (lihat sebab di _survei_cache)."""
    kunci = _kunci_survei(d)
    skr = time.time()
    with _survei_lock:
        v = _survei_cache.get(kunci)
        if v is not None and skr - v[0] < _SURVEI_TTL:
            return v[1]
    hasil = _survei_hitung(d)
    with _survei_lock:
        # Buang entri kedaluwarsa sekalian supaya peta tak menumpuk projek lama.
        if len(_survei_cache) > 64:
            for k in [k for k, x in _survei_cache.items()
                      if skr - x[0] >= _SURVEI_TTL]:
                _survei_cache.pop(k, None)
        _survei_cache[kunci] = (skr, hasil)
    return hasil


def _survei_hitung(d: Path) -> dict:
    """Sekali telusur untuk semua angka yang dibutuhkan satu kartu.

    Digabung menjadi satu jalan karena menelusuri folder besar itu mahal:
    menghitung gambar, menghitung anotasi, mencari sampul, dan mencari berkas
    terbaru masing-masing sendiri berarti empat kali kerja yang sama.

    Dua hal yang membuatnya cepat, dan keduanya lahir dari pengukuran pada
    projek produksi terbesar (11.319 gambar, semula 542 ms):

    1. os.scandir, bukan Path.rglob. scandir membawa jenis entri dari hasil
       baca folder yang sama, jadi tidak ada satu pun stat tambahan untuk
       memutuskan berkas atau folder: 96 ms jadi 15 ms.

    2. Pasangan anotasi ditentukan dari SATU telusur yang sama, bukan dengan
       menanyakan tiap gambar apakah anotasinya ada. anotasi_untuk melakukan
       sampai tiga stat per gambar, dan pada sebelas ribu gambar itu sendirian
       memakan 276 ms — separuh biaya seluruh fungsi ini.

    Sampulnya dipilih dari urutan nama, bukan urutan folder. Yang dulu
    bergantung pada urutan yang dikembalikan sistem berkas, jadi projek yang
    sama bisa menampilkan sampul berbeda di mesin berbeda.

    Fungsi INI tidak menyimpan apa-apa; pembungkus _survei di atasnya yang
    memberi simpanan ber-TTL. Dulu _survei sendiri sempat berkunci waktu-ubah
    folder lalu dicabut (menambah berkas tak selalu mengubahnya -> angka
    tertinggal tanpa batas). TTL menghindari jebakan itu: paling lama basi 15
    detik, tak pernah selamanya, dan kebenaran tetap satu tempat (hasil telusur
    ini) -- yang di-cache cuma SALINAN berumur pendek.
    """
    import os

    akar = str(Path(d))
    n_img = 0
    gambar: list[tuple[str, float]] = []      # (path, mtime) — calon sampul
    ann_batang: set[str] = set()              # path tanpa akhiran, untuk .json/.txt
    ann_labels: set[tuple[str, str]] = set()  # (akar split, stem) untuk labels/
    terbaru = 0.0
    n = 0
    lebih = False
    tumpuk = [akar]
    while tumpuk and not lebih:
        try:
            entri = os.scandir(tumpuk.pop())
        except OSError:
            continue
        with entri:
            for e in entri:
                if e.name.startswith(".") or e.name in _LEWATI_DALAM:
                    continue
                n += 1
                if n > MAKS_TELUSUR:
                    lebih = True
                    break
                try:
                    if e.is_dir(follow_symlinks=False):
                        tumpuk.append(e.path)
                        continue
                except OSError:
                    continue
                nama = e.name
                titik = nama.rfind(".")
                if titik < 0:
                    continue
                sfx = nama[titik:].lower()
                if sfx in IMG_EXT:
                    n_img += 1
                    gambar.append((e.path, 0.0))
                elif sfx in ANN_EXT:
                    batang = e.path[:-len(sfx)]
                    ann_batang.add(batang)
                    induk = os.path.dirname(e.path)
                    if os.path.basename(induk) == "labels":
                        ann_labels.add((os.path.dirname(induk), nama[:titik]))
                    try:
                        terbaru = max(terbaru, e.stat().st_mtime)
                    except OSError:
                        pass

    def punya_anotasi(jalur: str) -> bool:
        """Sama aturannya dengan anotasi_untuk, tetapi dari hasil telusur tadi."""
        batang = jalur[:jalur.rfind(".")]
        if batang in ann_batang:
            return True
        induk = os.path.dirname(jalur)
        if os.path.basename(induk) == "images":
            return (os.path.dirname(induk), os.path.basename(batang)) in ann_labels
        return False

    # Sampul diambil dari gambar yang PUNYA anotasi, bukan yang pertama menurut
    # abjad. Foto produk di atas meja yang belum dilabeli tidak memberi tahu
    # apa pun tentang isi projeknya — yang tampak cuma mejanya.
    gambar.sort(key=lambda x: x[0])
    sampul = None
    n_ann_cocok = 0
    for jalur, _ in gambar:
        if punya_anotasi(jalur):
            n_ann_cocok += 1
            if sampul is None or not sampul[1]:
                sampul = (jalur, True)
        elif sampul is None:
            sampul = (jalur, False)
    if not terbaru:
        try:
            terbaru = Path(d).stat().st_mtime
        except OSError:
            terbaru = 0.0
    # Tata letak YOLO menaruh label di folder labels/ yang sejajar images/,
    # jadi batangnya tidak pernah sama. Di situ jumlah anotasi dihitung apa
    # adanya, seperti sebelumnya.
    n_ann = n_ann_cocok if n_ann_cocok else len(ann_batang)
    return {"gambar": n_img,
            "anotasi": min(n_ann, n_img) if n_ann_cocok else n_ann,
            "sampul": Path(sampul[0]) if sampul else None,
            "diubah": terbaru, "lebih": lebih}


def _usia(t: float) -> str:
    if not t:
        return "-"
    d = max(0, time.time() - t)
    for batas, satuan, bagi in ((60, "detik", 1), (3600, "menit", 60),
                                (86400, "jam", 3600), (2592000, "hari", 86400)):
        if d < batas:
            n = int(d // bagi) or 1
            return f"{n} {satuan} lalu"
    return datetime.fromtimestamp(t).strftime("%d %b %Y")


def boleh_buka(d: Path, akun: str, uploads_root, datasets_root,
               impor_roots=()) -> str:
    """
    Pesan penolakan kalau akun ini tidak boleh membuka folder itu, atau "".

    Tiga yang boleh, dan cuma tiga:

    1. Folder dataset bersama (`datasets_root`). Isinya memang untuk dilihat
       bersama, dan tidak bisa ditambahi dari sini.
    2. Ruang kerja akun ini sendiri.
    3. Projek akun lain yang MENGUNDANG akun ini.

    Tanpa penjagaan ini, `?ds=` yang dijaga rapi jadi tidak ada artinya:
    /setsrc menerima path apa adanya, dan projek yang belum pernah ditugaskan
    membolehkan siapa saja menyuntingnya. Satu permintaan dengan path tebakan
    sudah cukup untuk menulis anotasi ke projek orang lain dan mengunduh ZIP-nya.
    """
    from . import tugas as svc_tugas

    try:
        d = d.resolve()
    except OSError:
        return i18n.T("folder tidak bisa dibaca")

    # URUTANNYA PENTING, dan ini bukan gaya penulisan.
    #
    # Di produksi, ruang unggahan berada DI DALAM folder dataset bersama:
    #   DATASETS_ROOT = /home/paul/computer-vision/datasets
    #   UPLOADS_ROOT  = /home/paul/computer-vision/datasets/_unggahan
    #
    # Kalau folder bersama diperiksa lebih dulu, setiap projek setiap akun
    # lolos lewat cabang itu dan seluruh penjagaan ini tidak menjaga apa pun.
    # Ruang unggahan karena itu diperiksa PERTAMA; folder bersama hanya yang
    # benar-benar di luarnya.
    unggahan = Path(uploads_root).resolve()
    di_unggahan = True
    try:
        sisa = d.relative_to(unggahan).parts
    except ValueError:
        di_unggahan, sisa = False, ()

    if not di_unggahan:
        akar_bersama = datasets_root
        if akar_bersama:
            try:
                d.relative_to(Path(akar_bersama).resolve())
                return ""
            except ValueError:
                pass
        # Akar impor yang diizinkan admin (ANNOTATE_IMPOR_ROOTS). Folder server
        # di luar ruang kerja & dataset bersama boleh jadi SUMBER asalkan berada
        # di bawah salah satunya — itulah yang membuat "Ambil dari folder di
        # server" bisa menyalin aset dari folder lain di server, tanpa membuka
        # seluruh disk (admin memilih akarnya). Projek PRIBADI akun lain tetap
        # aman: ia di bawah uploads_root, sudah dicabang di atas, tak sampai sini.
        for r in (impor_roots or ()):
            try:
                d.relative_to(Path(r).resolve())
                return ""
            except (ValueError, OSError):
                continue
        return (i18n.T(
            "folder itu di luar ruang kerja sendiri dan bukan dataset bersama; salin "
            "dulu ke ruang kerja sendiri lewat halaman Unggah data"))

    if not sisa:
        return i18n.T("itu folder induk unggahan, bukan sebuah projek")
    if sisa[0] == akun:
        return ""

    # Projek akun lain: boleh hanya kalau diundang. Yang tidak diundang tidak
    # dibedakan dari projek yang tidak ada — membedakannya berarti memberi tahu
    # orang luar projek apa saja yang dimiliki orang lain.
    projek_lain = unggahan / sisa[0] / sisa[1] if len(sisa) > 1 else None
    if projek_lain and svc_tugas.boleh_lihat(
            svc_tugas.baca_projek(projek_lain, unggahan), akun):
        return ""
    return i18n.T("folder tidak ada di server")


def pemilik_dari(uploads_root: Path, d: Path) -> str:
    """
    Akun pemilik sebuah folder projek, dari LETAKNYA.

    Projek tinggal di `uploads_root/<akun>/<nama>`, jadi pemiliknya sudah
    tertulis di pathnya sendiri. Sebelumnya pemilik diambil dari siapa yang
    kebetulan membaca berkas tugasnya lebih dulu — dan pada folder yang belum
    punya berkas itu, siapa pun yang menyentuhnya pertama menjadi pemiliknya.
    Satu permintaan dari akun biasa cukup untuk mengangkat dirinya jadi pemilik
    folder dataset BERSAMA, lalu mengunci adminnya sendiri di luar.

    Folder di luar ruang unggahan (dataset bersama) sengaja TIDAK punya
    pemilik: tidak ada yang boleh membagi tugas atau mengurus versi di sana.
    """
    try:
        sisa = Path(d).resolve().relative_to(Path(uploads_root).resolve()).parts
    except (ValueError, OSError):
        return ""
    return sisa[0] if sisa else ""


def temukan(uploads_root: Path, akun: str, ds: str) -> Path | None:
    """
    Folder projek yang boleh dibuka `akun`, dari nama di URL.

    Dua bentuk yang diterima:
        "paragon"          projek milik akun ini sendiri
        "darma/paragon"    projek milik orang lain yang mengundang akun ini

    Bentuk kedua yang membuat penugasan lintas akun mungkin. Ia tetap dijaga:
    yang tidak diundang mendapat None, sama seperti kalau projeknya tidak ada.
    Membedakan "tidak ada" dari "tidak boleh" berarti memberi tahu orang luar
    projek apa saja yang dimiliki orang lain.
    """
    from . import tugas

    ds = (ds or "").strip().strip("/")
    if not ds:
        return None
    root = Path(uploads_root)
    if "/" in ds:
        pemilik, _, nama = ds.partition("/")
        pemilik, nama = bersihkan_nama(pemilik), bersihkan_nama(nama)
        if not pemilik or not nama:
            return None
        d = root / pemilik / nama
        if not _didalam(d, root) or not d.is_dir():
            return None
        if pemilik == akun:
            return d
        data = tugas.baca(d, pemilik)
        return d if tugas.boleh_lihat(data, akun) else None

    d = root / akun / bersihkan_nama(ds)
    return d if _didalam(d, root / akun) and d.is_dir() else None


def punya_tamu(uploads_root: Path, akun: str) -> list[dict]:
    """
    Projek milik akun LAIN yang mengundang `akun`.

    Ditelusuri dengan membaca berkas tugas tiap projek, bukan lewat daftar
    terpusat. Satu daftar terpusat berarti dua sumber kebenaran yang harus
    dijaga tetap sama, dan yang menang saat berbeda tidak pernah jelas.
    """
    from . import tugas

    root = Path(uploads_root)
    out = []
    if not root.is_dir():
        return out
    for folder_akun in sorted(root.iterdir()):
        if not folder_akun.is_dir() or folder_akun.name == akun:
            continue
        for d in sorted(folder_akun.iterdir()):
            if not d.is_dir() or d.name.startswith(".") or d.name in _SEMBUNYI:
                continue
            if not (d / tugas.BERKAS).is_file():
                continue
            data = tugas.baca(d, folder_akun.name)
            if akun not in data["anggota"]:
                continue
            # Angkanya dihitung dengan penelusuran yang sama dengan kartu
            # projek sendiri, supaya kartu di kedua tab tidak menyebut hal
            # yang berbeda tentang folder yang sama.
            s = _survei(d)
            n_tugas = sum(1 for x in data["tugas"].values()
                          if x.get("pelabel") == akun)
            n_jatah = sum(len(x.get("gambar") or [])
                          for x in data["tugas"].values()
                          if x.get("pelabel") == akun)
            out.append({"pemilik": folder_akun.name, "nama": d.name,
                        "path": str(d.resolve()),
                        "ds": f"{folder_akun.name}/{d.name}",
                        # Jenis media untuk memisahkan tab Image/Video di sisi
                        # Sharing, sama seperti projek sendiri.
                        "jenis": jenis_projek(d),
                        # Peran akun ini di projek itu (editor/pelabel) — dipakai
                        # kartu sharing untuk menyebut hak aksesnya.
                        "peran": tugas.peran_anggota(data, akun),
                        "jumlah": s["gambar"], "anotasi": s["anotasi"],
                        "sampul": str(s["sampul"]) if s["sampul"] else "",
                        "kosong": s["gambar"] == 0,
                        "diubah": s["diubah"], "usia": _usia(s["diubah"]),
                        # Yang paling ingin diketahui orang yang diundang:
                        # ada tidaknya jatah untuknya di sini.
                        "tugasku": n_tugas, "gambarku": n_jatah})
    return out


def cari_undangan(uploads_root: Path, token: str) -> Path | None:
    """
    Projek pemilik undangan bertoken ini.

    Ditelusuri, bukan disimpan di daftar terpusat, karena tokennya sengaja
    tidak memuat nama projek: tautan yang menyebut nama projek sudah
    membocorkan isinya sebelum ada yang menerima undangannya.
    """
    from . import tugas

    if not token or len(token) < 12:
        return None
    root = Path(uploads_root)
    if not root.is_dir():
        return None
    for folder_akun in sorted(root.iterdir()):
        if not folder_akun.is_dir():
            continue
        for d in sorted(folder_akun.iterdir()):
            if not d.is_dir() or not (d / tugas.BERKAS).is_file():
                continue
            if token in tugas.baca(d, folder_akun.name)["undangan"]:
                return d
    return None


def ringkas(d: Path) -> dict:
    """Angka satu projek untuk kepala halaman dan sidebar.

    Memakai penelusuran yang sama dengan kartu di halaman projek, jadi angka
    di sidebar dan angka di kartunya tidak pernah berbeda.
    """
    s = _survei(Path(d))
    return {"jumlah": s["gambar"], "anotasi": s["anotasi"],
            "sampul": str(s["sampul"]) if s["sampul"] else "",
            "lebih": s["lebih"]}


def konteks(d: Path, uploads_root: Path, aku: str) -> dict:
    """
    Isi sidebar projek, dihitung di satu tempat saja.

    Dulu tiap halaman merakit dict ini sendiri, dan yang terjadi persis seperti
    yang selalu terjadi pada angka yang disalin: `versi` tertulis 0 di empat
    halaman karena hanya halaman Versi yang repot menghitungnya, dan `belum`
    tidak pernah diisi sama sekali sehingga lencana di menu Anotasi tidak
    pernah muncul di halaman mana pun.

    Awalan pemilik pada `ds` dihitung dari letak foldernya, bukan disalin dari
    URL yang sedang dibuka. Bedanya kelihatan di grid: tautan saringannya hanya
    menulis ulang `?f=...` dan membuang `ds`, jadi sidebar yang menyalin dari
    URL akan kehilangan awalannya begitu satu chip diklik, lalu diam-diam
    menunjuk ke projek sendiri yang kebetulan bernama sama.
    """
    from . import tugas as svc_tugas
    from . import versi as svc_versi
    pemilik = pemilik_dari(uploads_root, d)
    s = ringkas(d)
    # Kedua lencana menghitung hal yang sama dengan halaman yang dibukanya.
    # Lencana Dataset yang menyebut 476 sementara halamannya menampilkan 38
    # bukan sekadar salah angka: ia menyangkal saringan halamannya sendiri,
    # dan yang membacanya menyimpulkan gambarnya hilang.
    data = svc_tugas.baca(d, pemilik)
    # Dihitung atas gambar yang BENAR-BENAR ada, bukan panjang daftarnya.
    # Daftar dataset bisa menyebut berkas yang sudah tidak ada di disk, dan
    # papan maupun grid sudah menyaringnya sejak awal — lencana yang memakai
    # angka mentah lalu menyebut 8 sementara halamannya menampilkan 6, dan
    # lencana Anotasi bahkan hilang sama sekali padahal masih ada yang
    # menunggu. Sekali telusur, dengan aturan yang sama seperti _survei.
    if data["kurasi"]:
        # os.scandir dengan alasan yang sama seperti _survei: rglob memaksa
        # satu stat per entri hanya untuk tahu ia berkas atau folder, dan
        # angka ini dihitung di setiap muat halaman projek.
        import os

        from ..config import IMG_EXT

        ada = set()
        akar = str(Path(d).resolve())
        tumpuk = [akar]
        while tumpuk:
            try:
                entri = os.scandir(tumpuk.pop())
            except OSError:
                continue
            with entri:
                for e in entri:
                    if e.name.startswith(".") or e.name in _LEWATI_DALAM:
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            tumpuk.append(e.path)
                            continue
                    except OSError:
                        continue
                    titik = e.name.rfind(".")
                    if titik >= 0 and e.name[titik:].lower() in IMG_EXT:
                        ada.add(e.path[len(akar) + 1:].replace(os.sep, "/"))
        n_dataset = sum(1 for k in data["dataset"] if k in ada)
    else:
        n_dataset = s["jumlah"]
    # Jenis media + apakah classifier aksi aktif — dipakai sidebar untuk
    # mengarahkan projek VIDEO aksi ke halaman Label Aksi (/aksi) alih-alih
    # papan Anotasi gambar, tanpa mengubah projek image sama sekali.
    jenis = jenis_projek(d)
    aksi = svc_tugas.aksi_aktif(data)
    # Lencana klip hanya dihitung untuk projek video+aksi (klip_scan menelusuri
    # klip/). Projek image tak pernah menyentuh ini — dibungkus try supaya
    # halaman projek tak gagal dimuat hanya karena folder klip rusak.
    n_klip = klip_belum = 0
    if jenis == "video" and aksi:
        try:
            from . import klip_scan
            hk = klip_scan.hitung(d)
            n_klip, klip_belum = hk["klip"], max(hk["klip"] - hk["berlabel"], 0)
        except Exception:                        # noqa: BLE001
            pass
    return {"nama": d.name, "path": str(d), **s, "pemilik": pemilik,
            "ds": d.name if pemilik == aku else f"{pemilik}/{d.name}",
            "n_dataset": n_dataset,
            "jenis": jenis, "aksi": aksi,
            "klip": n_klip, "klip_belum": klip_belum,
            # Yang dikelola halaman Anotasi: gambar yang belum masuk dataset.
            "belum": max(s["jumlah"] - n_dataset, 0),
            "versi": len(svc_versi.daftar(d)),
            # Lencana Training. Yang sedang BERJALAN dihitung terpisah supaya
            # lencananya bisa berkata "ada yang jalan" dari halaman mana pun —
            # training memakan berjam-jam, dan orang yang sedang melabeli di
            # halaman lain tetap perlu tahu tanpa membuka tabnya.
            **_hitung_latih(d)}


def _hitung_latih(d: Path) -> dict:
    """Jumlah training dan berapa yang sedang berjalan.

    Dibungkus try: halaman projek tidak boleh gagal dimuat hanya karena
    folder .latih rusak atau pustakanya belum ada.
    """
    try:
        from . import latih as svc_latih

        semua = svc_latih.daftar(d)
        jalan = sum(1 for x in semua if x.get("keadaan") in svc_latih.BERJALAN)
        return {"latih": len(semua), "latih_jalan": jalan}
    except Exception:                            # noqa: BLE001
        return {"latih": 0, "latih_jalan": 0}


def daftar(root: Path | None) -> list[dict]:
    """Kartu untuk tiap projek di dalam `root`."""
    if not root or not Path(root).is_dir():
        return []
    out = []
    for d in sorted(Path(root).iterdir()):
        if not d.is_dir() or d.name.startswith(".") or d.name in _SEMBUNYI:
            continue
        s = _survei(d)
        # Projek KOSONG tetap ditampilkan. Dulu dibuang, dan itu benar selama
        # projek hanya lahir bersama unggahannya. Sejak projek dibuat lebih
        # dulu lalu diisi belakangan, membuangnya berarti orang menekan "Projek
        # baru", berhasil, lalu kembali ke halaman yang tidak menampilkan
        # apa-apa.
        out.append({
            "nama": d.name, "path": str(d.resolve()),
            "jenis": jenis_projek(d),
            "jumlah": s["gambar"], "anotasi": s["anotasi"], "lebih": s["lebih"],
            "kosong": s["gambar"] == 0,
            "diubah": s["diubah"], "usia": _usia(s["diubah"]),
            "sampul": str(s["sampul"]) if s["sampul"] else "",
        })
    return out


# ============================================================
# OPERASI
# ============================================================

def buat(root: Path, nama: str, jenis: str = JENIS_BAWAAN) -> dict:
    """
    Projek kosong, tanpa satu berkas pun selain penanda jenisnya.

    Membuat projek dan mengisinya dipisah karena itulah bentuk pekerjaannya:
    satu projek diisi berkali-kali, dari sumber yang berbeda, pada hari yang
    berbeda. Menyatukan keduanya memaksa orang menyiapkan seluruh gambarnya
    sebelum boleh memberi nama.

    `jenis` ("image"/"video") menentukan jenis media projek dan disimpan di
    .projek.json. Jenis tak bisa diganti setelah projek dibuat.
    """
    jenis = sah_jenis(jenis)
    d = _folder(root, nama)
    if d.exists():
        raise Tolak(f"sudah ada projek bernama '{d.name}'")
    d.mkdir(parents=True)
    (d / BERKAS_JENIS).write_text(
        json.dumps({"jenis": jenis}, ensure_ascii=False), encoding="utf-8")
    log.info("projek dibuat: %r (jenis %s)", d.name, jenis)
    return {"nama": d.name, "path": str(d.resolve()), "jenis": jenis}


def ganti_nama(root: Path, lama: str, baru: str) -> dict:
    src = _folder(root, lama)
    dst = _folder(root, baru)
    if not src.is_dir():
        raise Tolak(f"projek '{lama}' tidak ada")
    if dst == src:
        return {"nama": dst.name, "path": str(dst)}
    if dst.exists():
        raise Tolak(f"sudah ada projek bernama '{dst.name}'")
    src.rename(dst)
    log.info("ganti nama: %r -> %r", src.name, dst.name)
    return {"nama": dst.name, "path": str(dst)}


def duplikat(root: Path, nama: str, baru: str = "", *,
             kunci: str = "", batal=None) -> dict:
    """Salinan penuh. Berat, tapi itu memang yang diminta."""
    src = _folder(root, nama)
    if not src.is_dir():
        raise Tolak(f"projek '{nama}' tidak ada")
    dst = _folder(root, baru) if baru else None
    if dst is None:
        # Nama bebas berikutnya, supaya menekan tombolnya dua kali tidak gagal.
        for i in range(2, 100):
            calon = _folder(root, f"{src.name} {i}")
            if not calon.exists():
                dst = calon
                break
        else:
            raise Tolak("terlalu banyak salinan dengan nama serupa")
    if dst.exists():
        raise Tolak(f"sudah ada projek bernama '{dst.name}'")

    # Disalin sendiri per berkas, bukan lewat shutil.copytree, semata supaya
    # kemajuannya bisa dilaporkan. Menyalin 1,2 GB memakan menit, dan selama
    # itu layar diam sepenuhnya kalau penyalinannya satu panggilan tertutup.
    berkas = [f for f in src.rglob("*") if f.is_file()]
    total = len(berkas)
    t = time.monotonic()
    catat_maju(kunci, tahap="salin", n=0, total=total, persen=0.0,
               judul=f"Menduplikat {src.name}")
    dst.mkdir(parents=True)
    langkah = max(1, total // 200)
    for i, f in enumerate(berkas, 1):
        if batal is not None and batal():
            # Salinan setengah jadi lebih berbahaya daripada tidak ada:
            # ia muncul sebagai projek utuh di daftar.
            shutil.rmtree(dst, ignore_errors=True)
            bersihkan_maju(kunci)
            raise Tolak("dihentikan; salinan setengah jadi dibuang")
        tuj = dst / f.relative_to(src)
        tuj.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, tuj)
        if i % langkah == 0 or i == total:
            catat_maju(kunci, n=i, total=total, persen=i / max(total, 1))
    catat_maju(kunci, tahap="selesai", persen=1.0)
    log.info("duplikat: %r -> %r, %s berkas dalam %.0f dtk", src.name, dst.name,
             f"{total:,}", time.monotonic() - t)
    return {"nama": dst.name, "path": str(dst), "berkas": total}


def ke_sampah(root: Path, nama: str) -> dict:
    """
    Dipindahkan ke `_sampah/`, TIDAK dihapus.

    Satu klik keliru di sini berarti ribuan gambar dan jam kerja pelabelan
    hilang tanpa bisa dikembalikan. Memindahkan memberi jalan pulang, dan
    ruang disknya bisa dibersihkan belakangan lewat berkas manajer biasa.
    """
    src = _folder(root, nama)
    if not src.is_dir():
        raise Tolak(f"projek '{nama}' tidak ada")
    kotak = Path(root) / SAMPAH
    kotak.mkdir(parents=True, exist_ok=True)
    cap = datetime.now().strftime("%Y%m%d-%H%M%S")
    dst = kotak / f"{src.name}--{cap}"
    src.rename(dst)
    log.info("ke sampah: %r -> %s", src.name, dst)
    return {"nama": src.name, "sampah": str(dst)}


def _ukuran_folder(d: Path) -> int:
    """Total byte seluruh berkas di dalam `d` (rekursif, tanpa mengikuti
    symlink). os.scandir supaya jenis entri terbawa tanpa stat tambahan."""
    import os

    total = 0
    tumpuk = [str(d)]
    while tumpuk:
        try:
            with os.scandir(tumpuk.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            tumpuk.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _ukuran_manusiawi(n: int) -> str:
    x = float(n)
    for satuan in ("B", "KB", "MB", "GB"):
        if x < 1024:
            return f"{x:.0f} {satuan}" if satuan == "B" else f"{x:.1f} {satuan}"
        x /= 1024
    return f"{x:.1f} TB"


def isi_sampah(root: Path | None) -> list[dict]:
    kotak = Path(root) / SAMPAH if root else None
    if not kotak or not kotak.is_dir():
        return []
    out = []
    for d in sorted(kotak.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        nama, _, cap = d.name.rpartition("--")
        try:
            t = datetime.strptime(cap, "%Y%m%d-%H%M%S").timestamp()
        except ValueError:
            nama, t = d.name, d.stat().st_mtime
        b = _ukuran_folder(d)
        out.append({"nama": nama or d.name, "folder": d.name,
                    "path": str(d.resolve()), "usia": _usia(t),
                    "bytes": b, "ukuran": _ukuran_manusiawi(b)})
    return out


def pulihkan(root: Path, folder: str) -> dict:
    """Kembalikan satu projek dari tempat sampah."""
    kotak = Path(root) / SAMPAH
    # Nama yang menyusut jadi kosong DITOLAK di sini, sebelum dirangkai jadi
    # path. bersihkan_nama mengembalikan "" untuk "", "   ", ".", "..", dan
    # "/" — dan `kotak / ""` bukan galat melainkan `kotak` itu sendiri. Dulu
    # penjagaan di bawah meloloskannya: tempat sampah memang ada di dalam
    # dirinya sendiri dan memang sebuah folder, jadi yang ikut di-rename
    # KELUAR adalah seluruh tempat sampahnya — isinya muncul sebagai satu
    # projek bernama "_sampah pulih" dan folder sampahnya lenyap.
    #
    # ke_sampah tidak kena karena ia lewat _folder(), yang sudah menolak nama
    # kosong; di sini pathnya dirangkai sendiri, jadi penjagaannya harus
    # ditulis sendiri juga.
    bersih = bersihkan_nama(folder)
    if not bersih:
        raise Tolak("nama folder sampah kosong atau seluruhnya karakter terlarang")
    src = kotak / bersih
    if src == kotak or not _didalam(src, kotak) or not src.is_dir():
        raise Tolak("tidak ada di tempat sampah")
    nama = src.name.rpartition("--")[0] or src.name
    dst = _folder(root, nama)
    if dst.exists():
        dst = _folder(root, f"{nama} pulih")
        if dst.exists():
            raise Tolak(f"sudah ada projek bernama '{nama}'; ganti namanya dulu")
    src.rename(dst)
    log.info("pulih dari sampah: %s -> %r", folder, dst.name)
    return {"nama": dst.name, "path": str(dst)}


def hapus_permanen(root: Path, folder: str) -> dict:
    """
    Hapus SATU folder di tempat sampah dari disk — permanen, membebaskan ruang.

    Ini satu-satunya jalur di aplikasi ini yang benar-benar `rmtree` berkas
    pengguna (aturan no. 3 di kepala berkas: menghapus = memindahkan). Boleh
    di sini justru karena isinya SUDAH di tempat sampah — sudah lewat langkah
    "buang" yang bisa dibatalkan, jadi ini keputusan kedua yang disengaja.

    Penjagaannya ketat dan sama persis dengan pulihkan(): nama dibersihkan
    lebih dulu, dan targetnya WAJIB berada DI DALAM `_sampah/` dan bukan
    `_sampah/` itu sendiri. Tanpa itu, "" atau ".." bisa menghapus seluruh
    ruang kerja — dan di sini akibatnya tak bisa dikembalikan.
    """
    kotak = Path(root) / SAMPAH
    bersih = bersihkan_nama(folder)
    if not bersih:
        raise Tolak("nama folder sampah kosong atau seluruhnya karakter terlarang")
    src = kotak / bersih
    if src == kotak or not _didalam(src, kotak) or not src.is_dir():
        raise Tolak("tidak ada di tempat sampah")
    nama = src.name.rpartition("--")[0] or src.name
    shutil.rmtree(src)
    log.info("hapus permanen dari sampah: %r", src.name)
    return {"nama": nama, "folder": folder}


def gabung(root: Path, sumber: str, tujuan: str, *, kunci: str = "",
           batal=None, label: bool = True) -> dict:
    """
    Salin isi projek `sumber` ke dalam `tujuan`, keduanya di ruang kerja ini.

    Memakai mesin yang sama dengan "Tambah gambar" di halaman grid, termasuk
    Penempat-nya: kalau tujuan sudah terbagi train/valid/test, berkas baru
    mendarat mengikuti perbandingan yang ada, dan gambar beserta labelnya
    dijaga tetap di split yang sama.

    Sumbernya TIDAK dihapus. Menggabungkan lalu membuang yang lama adalah dua
    keputusan berbeda, dan yang kedua harus disengaja.

    `label=True` (bawaan, perilaku lama) membawa berkas anotasinya juga.
    `label=False` menyalin gambarnya saja -- yang dipakai kalau projek tujuan
    jenisnya berbeda, atau kalau memang mau dilabeli ulang dari nol di sana.
    """
    from . import impor, tambah
    from ..config import ANN_EXT

    a = _folder(root, sumber)
    b = _folder(root, tujuan)
    if not a.is_dir():
        raise Tolak(f"projek '{sumber}' tidak ada")
    if not b.is_dir():
        raise Tolak(f"projek '{tujuan}' tidak ada")
    if a == b:
        raise Tolak("sumber dan tujuannya projek yang sama")
    if _didalam(a, b) or _didalam(b, a):
        raise Tolak("salah satu folder berada di dalam yang lain")

    penempat = tambah.Penempat(b)

    # Melewatkan anotasi di PENENTU tempatnya, bukan dengan menyaring daftar
    # berkas lebih dulu: itu satu-satunya titik yang dilewati setiap berkas,
    # jadi tak ada jalur yang bisa menyelinap membawa label.
    def tentukan(rel):
        if not label and str(rel).lower().endswith(ANN_EXT):
            return None
        return penempat.tujuan(rel)

    t = time.monotonic()
    hasil = impor.impor_folder(a, b, kunci=kunci, batal=batal,
                               tentukan=tentukan,
                               lapor_nama=penempat.catat)
    log.info("gabung: %r -> %r, %s berkas dalam %.0f dtk (label %s)",
             a.name, b.name, f"{hasil['berkas']:,}", time.monotonic() - t,
             "ikut" if label else "tidak ikut")
    return {"sumber": a.name, "tujuan": b.name, "label": bool(label),
            "ditambah": hasil["berkas"], "sudah_ada": hasil["sudah_ada"],
            "dilewati": hasil["dilewati"], "bentrok": hasil.get("bentrok", [])}


def salin_gambar_ke_projek(tujuan: Path, gambar, batch: str = "", *,
                           kunci: str = "", batal=None,
                           label: bool = False, sumber: Path | None = None) -> dict:
    """
    Salin DAFTAR gambar ke projek `tujuan`, dengan atau tanpa anotasinya.

    Dipakai "Kirim gambar ke projek lain" dari papan Anotasi: gambar satu job
    (atau batch) disalin ke projek lain milik sendiri untuk dianotasi di sana.
    Berbeda dari gabung() yang menyalin SELURUH projek -- ini subset.

    `label=False` (bawaan) menyalin berkas gambarnya saja: itu yang diminta
    kalau tujuannya memang melabeli ulang di sana, atau kalau jenis projeknya
    berbeda sehingga label lama tak berarti apa-apa. `label=True` membawa
    berkas anotasinya sekali jalan; tanpa pilihan itu, satu-satunya cara
    memindahkan pekerjaan yang sudah jadi adalah menyalin ribuan berkas
    lewat terminal.

    Anotasi hanya ikut untuk gambar yang BENAR-BENAR baru di tujuan. Gambar
    yang sudah ada di sana bisa saja sudah dilabeli orang lain, dan menimpanya
    dengan label dari projek ini membuang pekerjaan yang tak kelihatan dari
    sini. Yang dilewati karena itu dilaporkan tersendiri.

    Mendarat mengikuti tata letak tujuan (Penempat), tak pernah menimpa, dan
    ditandai `batch` supaya muncul sebagai satu kartu di "Belum ditugaskan"
    tujuan. Sumbernya tidak disentuh. Kemajuan lewat /api/impor/kemajuan.

    `sumber` dipakai membawa TAG tiap gambar ikut pindah, dan ia ikut tanpa
    syarat -- tidak terikat `label`. Tag bukan hasil pekerjaan pelabelan: ia
    keterangan tentang gambarnya sendiri ("penyok", "berair"), diketik orang
    yang mengirimnya, dan kehilangannya di tujuan berarti kehilangan
    informasi yang tak bisa disimpulkan ulang dari berkas apa pun. Statusnya
    berbeda dari "sudah masuk dataset", penugasan, dan tanda verifikasi, yang
    memang sengaja TIDAK dibawa: ketiganya keadaan pekerjaan di projek ASAL,
    dan di tujuan gambarnya memang baru.

    Menempelkannya tak bisa merusak apa pun di tujuan: tag.pasang MENAMBAH,
    bukan menimpa, dan yang ditempeli cuma gambar yang benar-benar baru
    mendarat -- bukan gambar yang kebetulan sudah ada di sana milik orang
    lain, persis aturan yang sudah dipakai untuk anotasi.
    """
    from . import impor, tambah, tag
    from ..config import ANN_EXT, IMG_EXT

    tujuan = Path(tujuan)
    if not tujuan.is_dir():
        raise Tolak("projek tujuan tidak ada")
    gambar = [Path(g) for g in gambar
              if Path(g).is_file() and Path(g).suffix.lower() in IMG_EXT]
    if not gambar:
        raise Tolak("tidak ada gambar yang bisa disalin")

    total_byte = sum(g.stat().st_size for g in gambar)
    sisa = shutil.disk_usage(tujuan).free
    if sisa - total_byte < impor.SISA_MIN_BYTE:
        raise Tolak(f"perlu {total_byte / 1073741824:.1f} GB sementara sisa disk "
                    f"{sisa / 1073741824:.1f} GB, terlalu mepet")

    penempat = tambah.Penempat(tujuan)
    impor.catat_maju(kunci, tahap="salin", berkas=0, bytes=0,
                     total=len(gambar), total_bytes=total_byte)
    disalin = sudah_ada = dilewati = 0
    label_ikut = label_lewat = 0
    # Tag sumber dibaca SEKALI. baca_cepat mengembalikan objek yang dipakai
    # bersama, jadi di sini ia hanya dibaca, tak pernah diubah.
    tag_sumber = tag.baca_cepat(sumber) if sumber else None
    per_tag: dict[tuple, list[str]] = {}
    byte = 0
    kunci_baru: list[str] = []
    for g in gambar:
        if batal and batal():
            raise Tolak("dibatalkan")
        dest = penempat.tujuan(g.name)
        if dest is None:
            dilewati += 1
            continue
        # Salin ke nama sementara lalu serahkan ke tambah.pasang: proses yang
        # terputus tak meninggalkan gambar setengah jadi, dan tak ada yang ditimpa.
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            shutil.copy2(g, tmp)
            akhir, hasil = tambah.pasang(tmp, dest)
        except OSError:
            tmp.unlink(missing_ok=True)
            dilewati += 1
            continue
        if hasil == "sudah-ada":
            sudah_ada += 1
            continue
        penempat.catat(g.name, akhir)
        k_tujuan = tag.kunci_gambar(tujuan, akhir)
        kunci_baru.append(k_tujuan)
        if tag_sumber is not None:
            tg = tag.untuk(tag_sumber, tag.kunci_gambar(sumber, g))["tag"]
            if tg:
                # Dikelompokkan per KUMPULAN tag, bukan ditulis per gambar:
                # satu kiriman bisa 1.700 gambar, dan tag.pasang menulis
                # berkas tag sekali per panggilan.
                per_tag.setdefault(tuple(tg), []).append(k_tujuan)
        disalin += 1
        byte += akhir.stat().st_size
        if label:
            # Penempat mengingat keputusannya per nama-tanpa-ekstensi, jadi
            # berkas label ini dijamin mendarat di split yang SAMA dengan
            # gambarnya. Label yatim di split lain membuat gambarnya tampak
            # belum dilabeli, dan itu lebih buruk daripada tak menyalinnya.
            for sfx in ANN_EXT:
                asal = g.with_suffix(sfx)
                if not asal.is_file():
                    continue
                d_lab = penempat.tujuan(asal.name)
                if d_lab is None:
                    label_lewat += 1
                    continue
                t_lab = d_lab.with_suffix(d_lab.suffix + ".part")
                try:
                    shutil.copy2(asal, t_lab)
                    a_lab, h_lab = tambah.pasang(t_lab, d_lab)
                except OSError:
                    t_lab.unlink(missing_ok=True)
                    label_lewat += 1
                    continue
                if a_lab is None:
                    label_lewat += 1          # sudah ada, isinya sama persis
                    continue
                penempat.catat(asal.name, a_lab)
                label_ikut += 1
        if disalin % impor.LAPOR_TIAP == 0:
            impor.catat_maju(kunci, berkas=disalin, bytes=byte)

    impor.catat_maju(kunci, tahap="pindai", berkas=disalin, bytes=byte)
    if kunci_baru and batch:
        tag.pasang(tujuan, kunci_baru, batch=batch)
    tag_ikut = 0
    for tg, kk in per_tag.items():
        tag.pasang(tujuan, kk, tambah=list(tg))
        tag_ikut += len(kk)
    lupakan_survei(tujuan)
    log.info("kirim gambar -> %r: %s disalin, %s sudah-ada, %s dilewati, "
             "label %s ikut / %s lewat, tag %s ikut (batch %r)",
             tujuan.name, f"{disalin:,}", f"{sudah_ada:,}", f"{dilewati:,}",
             f"{label_ikut:,}", f"{label_lewat:,}", f"{tag_ikut:,}", batch)
    return {"tujuan": tujuan.name, "batch": batch, "disalin": disalin,
            "sudah_ada": sudah_ada, "dilewati": dilewati,
            "label": bool(label), "label_ikut": label_ikut,
            "label_lewat": label_lewat, "tag_ikut": tag_ikut}
