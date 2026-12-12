"""
Membaca folder dataset dan menilai anotasinya.

Mendukung tiga tata letak:
  - labelme / AnyLabeling : <nama>.jpg + <nama>.json bersebelahan
  - YOLO                  : images/ + labels/ (+ classes.txt)
  - ekspor Roboflow       : train/ valid/ test/, masing-masing YOLO, plus
                            data.yaml berisi nama kelas di akarnya

Penilaian di inspect() sengaja konservatif: yang dilaporkan hanya hal yang
hampir pasti salah (mask terlalu kecil, titik di luar gambar, poligon dengan
titik terlalu sedikit), bukan selera. Temuan palsu membuat orang berhenti
mempercayai papan periksa.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import cv2
import numpy as np
import yaml

from ..log import catat

log = catat("labelapp.scanner")
from PIL import Image

from ..config import FOLDER_INTERNAL, IMG_EXT

# Nama folder split yang dikenali pada ekspor Roboflow/ultralytics. `val` dan
# `valid` dua-duanya dipakai di lapangan: data.yaml Roboflow menulis `val:`
# tetapi foldernya bernama `valid`.
SPLIT_DIKENAL = ("train", "valid", "val", "test")


def item_key(item: dict) -> str:
    """Kunci per gambar untuk penamaan berkas thumbnail.

    Memakai sha1, BUKAN hash() bawaan. hash() untuk string diacak ulang setiap
    proses (PYTHONHASHSEED), jadi kunci yang dihasilkannya cuma berlaku selama
    proses itu hidup — persis jebakan yang sudah dicatat di render.hash_kelas.
    Selama thumbnail dihapus tiap kali server mati itu tidak pernah
    kelihatan, tetapi ia menutup pintu untuk cache yang dipakai bersama
    maupun yang bertahan melewati nyala-ulang.
    """
    return hashlib.sha1(
        rp(item).encode()).hexdigest()[:16]


def kunci_isi(item: dict) -> str:
    """Kunci yang ikut berubah begitu gambar atau anotasinya berubah.

    Dipakai supaya thumbnail bisa dipakai BERSAMA semua akun. Dengan cache
    per akun, anotasi yang diperbaiki satu orang tidak pernah membatalkan
    salinan milik orang lain — drop_thumbs_for cuma dipanggil pada sesi yang
    mengedit — sehingga yang lain terus melihat mask yang sudah usang.
    Kunci yang diturunkan dari ISI berkasnya membuat persoalan itu tidak bisa
    muncul: begitu berkasnya berubah, kuncinya berubah, dan yang lama tidak
    akan pernah terbaca lagi oleh siapa pun.

    Yang dipakai waktu-ubah dan ukuran, bukan isi berkasnya: membaca ulang
    tiap berkas untuk menghitung sidik justru mengembalikan ongkos yang
    hendak dihemat.
    """
    # Berkas label YOLO IKUT. Pada projek tata-letak YOLO, anotasinya tinggal
    # di labels/<nama>.txt dan .json-nya tak pernah ada: menandai latar
    # borongan menulis .txt kosong tanpa menyentuh satu pun berkas yang
    # terhitung di sini, jadi kuncinya tak berubah, thumbnail lama terus
    # dilayani -- bahkan sesudah muat ulang, dan untuk SEMUA akun karena
    # cachenya dipakai bersama. sig_item sudah menyertakan labels/*.txt sejak
    # dulu; yang tertinggal justru kunci thumbnail ini.
    kandidat = [item["img"], item["img"].with_suffix(".json")]
    lab = item.get("labels")
    if lab:
        kandidat.append(Path(lab))
    bagian = []
    for p in kandidat:
        try:
            st = p.stat()
            bagian.append(f"{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            bagian.append("-")                  # anotasinya memang boleh tidak ada
    return hashlib.sha1("|".join(bagian).encode()).hexdigest()[:12]


def _sig_berkas(p) -> tuple | None:
    """(mtime_ns, ukuran) sebuah berkas, None kalau tak ada. Pembanding MURAH
    (satu stat) untuk tahu apakah isi item sudah berubah sejak di-cache."""
    try:
        st = os.stat(p)
        return (st.st_mtime_ns, st.st_size)
    except (OSError, TypeError, ValueError):
        return None


def rp(item: dict) -> str:
    """Jalur gambar yang sudah diselesaikan, dihitung SEKALI per item.

    Jalur terselesaikan dipakai sebagai identitas gambar di hampir semua
    tempat: kunci peta pindai inkremental, kunci indeks path->item, kunci tag,
    penanda posisi di navigasi labeler, kunci thumbnail. Path.resolve() bukan
    operasi murah -- ia melakukan lstat untuk setiap komponen direktori -- dan
    sebelum ini ia dipanggil ulang tiap kali salah satu dari itu dibutuhkan.

    Terukur pada darma/coca-cola (29.907 gambar): membangun peta pindai dari
    memori 1,19 detik dan membangun indeks path->item 0,58 detik, keduanya
    hampir seluruhnya resolve(). Dengan hasilnya disimpan di itemnya,
    keduanya turun ke sekitar nol.

    Disimpan di item dan itu aman: `img` sebuah item tak pernah berganti
    sepanjang hidup item itu. Item yang dipakai ulang pemindaian berikutnya
    dicari DENGAN jalur terselesaikan itu sebagai kuncinya, jadi item yang
    dipakai ulang pasti punya jalur yang sama. Berkas yang dipindahkan
    menghasilkan item lain, bukan item ini dengan jalur baru.

    Cache pindai lama yang belum punya kunci ini tetap terpakai: nilainya
    dihitung saat pertama diminta.
    """
    k = item.get("rp")
    if k is None:
        try:
            k = str(item["img"].resolve())
        except (OSError, ValueError):
            k = str(item["img"])
        item["rp"] = k
    return k


def sig_item(item: dict) -> tuple:
    """Tanda tangan ISI satu item hasil pindai: stat gambar + berkas anotasinya.
    Dipakai cache pindai inkremental -> item yang tanda tangannya cocok dipakai
    ulang tanpa dibaca ulang; yang beda dibaca ulang. Harus mencakup SEMUA
    berkas yang memengaruhi shapes/issues: YOLO = gambar + labels/.txt + .json
    cadangan; labelme = gambar + .json."""
    ip = item["img"]
    if item.get("yolo"):
        return (_sig_berkas(ip), _sig_berkas(item.get("labels")),
                _sig_berkas(ip.with_suffix(".json")))
    return (_sig_berkas(ip), _sig_berkas(item.get("ann")))


def sigs_pindai(items: list[dict]) -> dict:
    """{path-gambar-terselesaikan: sig_item} untuk ditulis ke cache."""
    out = {}
    for it in items:
        try:
            out[rp(it)] = sig_item(it)
        except (OSError, ValueError):
            continue
    return out


def dimensi(ip: Path) -> tuple[int, int] | None:
    """
    (H, W) sebuah gambar, dibaca dari HEADER-nya saja.

    Dulu di sini dipakai `cv2.imread`, yang mendekode seluruh piksel padahal
    yang dibutuhkan cuma dua angka. Pada dataset 55 ribu gambar bedanya bukan
    sedikit: header ~33x lebih cepat, memindai turun dari satu setengah menit
    jadi beberapa detik.

    Mengembalikan None kalau berkasnya tidak terbaca — itu sekaligus jadi
    penyaring berkas rusak, sama seperti `imread` yang mengembalikan None.
    """
    try:
        with Image.open(ip) as im:
            w, h = im.size
            o = int((im.getexif() or {}).get(0x0112, 1) or 1)
        if w > 0 and h > 0:
            # EXIF orientation 5-8 = foto diputar 90/270 derajat: piksel TEGAK-nya
            # bertukar lebar<->tinggi dari yang tersimpan di header. cv2.imread
            # (dipakai SAM & pembuatan versi) DAN peramban (auto-orient saat
            # menggambar) sama-sama menegakkan gambarnya, jadi dimensi di sini
            # HARUS ikut tegak. Kalau dibiarkan mentah, kanvas label menggambar
            # gambar tegak ke dalam kotak mentah (W,H tertukar) -> gepeng, dan
            # titik prompt SAM meleset karena ruang koordinatnya beda. Foto HP 4:3
            # (orientation 6) persis kasus ini; dataset Roboflow (orientation 1,
            # kotak) tak terpengaruh. Lihat juga orientasi().
            if o >= 5:
                w, h = h, w
            return h, w
    except Exception:
        pass
    # Sebagian format yang dikenali OpenCV tidak dikenali Pillow (dan
    # sebaliknya); jatuh ke jalur lama daripada membuang gambarnya. cv2.imread
    # sudah menerapkan EXIF orientation sendiri, jadi shape-nya sudah tegak.
    im = cv2.imread(str(ip))
    if im is None:
        return None
    return im.shape[:2]


def orientasi(ip: Path) -> int:
    """
    Kode EXIF orientation sebuah gambar (1..8), 1 kalau tidak ada.

    Dibaca dari header seperti dimensi(), dan karena alasan yang sama: yang
    dibutuhkan satu angka, bukan seluruh pikselnya.

    Kode inilah yang menentukan apakah piksel yang tersimpan sudah tegak atau
    masih harus diputar. cv2.imread memutarnya diam-diam; pembuatan versi
    memilih sendiri lewat saklar Auto-Orient, jadi ia perlu angkanya.
    """
    try:
        with Image.open(ip) as im:
            k = int((im.getexif() or {}).get(0x0112, 1) or 1)
        return k if 1 <= k <= 8 else 1
    except Exception:
        return 1


# Berkas nama kelas yang ADA tetapi tidak bisa dibaca. Dicatat di sini supaya
# periksa_kelengkapan bisa membedakan "tidak punya data.yaml" dari "punya, tapi
# rusak" — dua keadaan yang perlu tindakan berbeda dan dulu terlihat sama
# persis: keduanya sama-sama menghasilkan kelas bernama 0, 1, 2.
_rusak: dict[str, str] = {}


def _nama_dari_yaml(p: Path) -> dict:
    """`names` di data.yaml -> {indeks: nama}. Terima bentuk daftar maupun peta."""
    try:
        d = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        _rusak[str(p)] = str(e).splitlines()[0][:120]
        log.warning("data.yaml tidak bisa dibaca (%s): %s", p, e)
        return {}
    if not isinstance(d, dict):
        _rusak[str(p)] = "isinya bukan peta kunci-nilai"
        log.warning("data.yaml bukan peta kunci-nilai: %s", p)
        return {}
    _rusak.pop(str(p), None)
    n = d.get("names")
    if isinstance(n, list):
        return {i: str(v) for i, v in enumerate(n)}
    if isinstance(n, dict):
        out = {}
        for k, v in n.items():
            try:
                out[int(k)] = str(v)
            except (TypeError, ValueError):
                continue
        return out
    return {}


def baca_nama_kelas(src: Path) -> dict:
    """
    Cari nama kelas untuk dataset YOLO di `src`.

    Ditelusuri dari folder itu sendiri lalu naik dua tingkat, karena ekspor
    Roboflow menaruh `data.yaml` di AKAR sementara gambarnya ada di
    `train/images`. Tanpa penelusuran ke atas, membuka satu split membuat
    kelasnya tampil sebagai "0", "1", "2" — angka yang tidak berarti apa-apa
    bagi orang yang sedang memeriksa anotasi.
    """
    src = Path(src)
    for folder in (src, src.parent, src.parent.parent):
        for nama in ("data.yaml", "data.yml", "dataset.yaml"):
            p = folder / nama
            if p.is_file():
                n = _nama_dari_yaml(p)
                if n:
                    return n
        cf = folder / "classes.txt"
        if cf.is_file():
            try:
                baris = cf.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            n = {i: b.strip() for i, b in enumerate(baris) if b.strip()}
            if n:
                return n
    return {}


def nama_sumber_dataset(src: Path) -> str:
    """Nama SUMBER dataset dari ekspor Roboflow/YOLO: `roboflow.project` di
    data.yaml. Dipakai menamai kartu Dataset di papan Anotasi ("yang diunggah
    ini datasetnya apa"). "" kalau bukan ekspor ber-data.yaml atau tak ber-field
    itu. Dibaca di akar projek dan satu folder pembungkus (ekspor tak diratakan).
    """
    src = Path(src)
    kandidat = [src]
    try:
        kandidat += [p for p in src.iterdir()
                     if p.is_dir() and not p.name.startswith((".", "_"))]
    except OSError:
        pass
    for folder in kandidat:
        for nama in ("data.yaml", "data.yml", "dataset.yaml"):
            p = folder / nama
            if not p.is_file():
                continue
            try:
                d = yaml.safe_load(p.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError):
                continue
            rf = d.get("roboflow") if isinstance(d, dict) else None
            if isinstance(rf, dict) and rf.get("project"):
                return " ".join(str(rf["project"]).split())[:80]
    return ""


def _pose_dari_yaml(p: Path) -> dict:
    """`kpt_shape`/`flip_idx` di data.yaml -> {"K":K, "flip_idx":[...]}.

    {} kalau berkasnya bukan yaml pose (tak ada `kpt_shape` yang sah). Pembacaan
    yaml-nya dijaga sama seperti _nama_dari_yaml: berkas rusak jadi {}, bukan
    lemparan. `flip_idx` hanya dipakai kalau panjangnya persis K — selainnya
    dikosongkan (nanti _sah_skeleton tetap memvalidasi involusinya).
    """
    try:
        d = yaml.safe_load(Path(p).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    if not isinstance(d, dict):
        return {}
    ks = d.get("kpt_shape")
    if not (isinstance(ks, list) and len(ks) == 2):
        return {}
    try:
        K = int(ks[0])
    except (TypeError, ValueError):
        return {}
    if K < 1:
        return {}
    flip = d.get("flip_idx")
    if isinstance(flip, list) and len(flip) == K:
        try:
            flip = [int(x) for x in flip]
        except (TypeError, ValueError):
            flip = []
    else:
        flip = []
    return {"K": K, "flip_idx": flip}


def baca_pose_template(src: Path) -> dict:
    """
    Spek pose dataset YOLO di `src`: {"K","flip_idx","names"} atau {} kalau bukan.

    Menelusuri folder itu sendiri lalu naik dua tingkat, PERSIS baca_nama_kelas,
    supaya ekspor Roboflow yang dibuka di salah satu split tetap menemukan
    data.yaml di akarnya. `names` dibawa serta (dari baca_nama_kelas folder yang
    sama) untuk menamai KELAS template. Nama KEYPOINT tidak ada di data.yaml pose
    Roboflow — ia cuma mengapalkan kpt_shape+flip_idx — jadi nama slot asli tak
    bisa dipulihkan dari impor murni-YOLO, dan itu keterbatasan yang didokumenkan,
    bukan bug.
    """
    src = Path(src)
    for folder in (src, src.parent, src.parent.parent):
        for nama in ("data.yaml", "data.yml", "dataset.yaml"):
            p = folder / nama
            if p.is_file():
                spec = _pose_dari_yaml(p)
                if spec:
                    spec["names"] = baca_nama_kelas(folder)
                    return spec
    return {}


def nama_slot_keypoint(K: int) -> list:
    """
    Nama keypoint bawaan saat data.yaml tak membawa nama: nomor slot 1-based
    berpad nol ("01".."33" untuk K=33, "1".."4" untuk K=4).

    Satu sumber kebenaran, dipakai BERSAMA oleh pembaca pose (fallback saat
    projek belum punya skeleton) dan pembuat template (tugas.template_dari_pose)
    — supaya nama slot yang dipakai read_yolo sebelum skeleton lahir identik
    dengan yang nanti disimpan di template.
    """
    w = len(str(K)) if K > 0 else 1
    return [f"{i + 1:0{w}d}" for i in range(K)]


def _skeleton_titik(src: Path) -> list:
    """
    Nama titik template skeleton projek, dibaca LANGSUNG dari .tugas.json.

    Sejalan dengan jenis_projek(): pemindai tak tahu di mana akar unggahan, dan
    untuk membaca satu medan ia memang tak perlu tahu. Disaring persis
    _sah_skeleton (nama rapi, unik) supaya urutan slotnya sinkron dengan ekspor.
    [] kalau projek ini bukan projek keypoint (atau berkasnya rusak/tak ada).
    """
    p = Path(src) / ".tugas.json"
    if not p.is_file():
        return []
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    sk = d.get("skeleton") if isinstance(d, dict) else None
    if not isinstance(sk, dict):
        return []
    out, lihat = [], set()
    for t in sk.get("titik") or []:
        nm = " ".join(str(t or "").split())[:40]
        if nm and nm not in lihat:
            lihat.add(nm)
            out.append(nm)
    return out


def _kpt_dari_projek(src: Path) -> dict | None:
    """
    Spek keypoint untuk read_yolo: {"K","titik"} atau None kalau bukan pose.

    Utamakan template skeleton projek (.tugas.json): itu nama slot yang dipakai
    ekspor, TERMASUK kalau owner sudah menggantinya di editor. Kalau projek belum
    punya skeleton (impor baru), jatuh ke kpt_shape data.yaml dataset dengan nama
    slot bawaan. K tak diketahui -> None -> read_yolo byte-identik dengan dulu.
    """
    titik = _skeleton_titik(src)
    if titik:
        return {"K": len(titik), "titik": titik}
    spec = baca_pose_template(src)
    if spec:
        K = int(spec["K"])
        return {"K": K, "titik": nama_slot_keypoint(K)}
    return None


def _tulis_nama_kelas(src: Path, names: dict) -> None:
    """Simpan {indeks: nama} ke berkas kelas dataset — data.yaml kalau ada
    (dengan `nc` ikut diperbarui), kalau tidak classes.txt. Ditulis di TEMPAT
    yang SAMA dengan yang dibaca baca_nama_kelas, supaya tak ada dua daftar
    berbeda. Kunci lain di data.yaml (train/val/roboflow) dipertahankan."""
    src = Path(src)
    urut = [names[i] for i in sorted(names)]

    def _atomik(p: Path, teks: str) -> None:
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(teks, encoding="utf-8")
        tmp.replace(p)

    for folder in (src, src.parent, src.parent.parent):
        for nm in ("data.yaml", "data.yml", "dataset.yaml"):
            p = folder / nm
            if p.is_file():
                try:
                    d = yaml.safe_load(p.read_text(encoding="utf-8"))
                except (OSError, yaml.YAMLError):
                    d = None
                d = d if isinstance(d, dict) else {}
                d["names"] = urut
                d["nc"] = len(urut)
                _atomik(p, yaml.safe_dump(d, allow_unicode=True, sort_keys=False))
                return
        cf = folder / "classes.txt"
        if cf.is_file():
            _atomik(cf, "\n".join(urut) + "\n")
            return
    _atomik(src / "classes.txt", "\n".join(urut) + "\n")


def daftarkan_kelas(src: Path, names_ada: dict, nama_baru) -> dict:
    """Tambahkan kelas BARU ke daftar kelas dataset dan kembalikan {indeks:
    nama} yang lengkap.

    `names_ada` adalah nama yang SEDANG dipakai sesi (indeksnya itulah yang
    tertulis di label lama), jadi kelas baru diberi indeks BERIKUTNYA — bukan
    di-index ulang dari nol, yang akan menggeser arti label yang sudah ada.

    Kenapa perlu: kelas yang dibuat lewat dialog kanvas belum ada di data.yaml/
    classes.txt. Menyimpan objeknya di dataset YOLO tanpa mendaftarkannya
    membuat tulis_yolo tak bisa memetakan namanya ke indeks — objeknya terbuang
    diam-diam dan gambarnya jadi latar. Idempoten: nama yang sudah ada dilewati.
    """
    ada = dict(names_ada)
    punya = set(ada.values())
    tambah = []
    for n in nama_baru:
        t = str(n).strip()
        if t and t not in punya and t not in tambah:
            tambah.append(t)
    if not tambah:
        return ada
    mulai = (max(ada) + 1) if ada else 0
    for j, t in enumerate(tambah):
        ada[mulai + j] = t
    _tulis_nama_kelas(src, ada)
    return ada


def tutup_cincin(pts: list) -> list:
    """
    Tambahkan lagi titik pertama di akhir poligon, kalau belum ada.

    AnyLabeling melakukannya untuk setiap poligon hasil SAM
    (`segment_anything.py:235`), dan ekspor Roboflow juga menutup cincinnya —
    diukur 40 dari 40 poligon. Supaya keluaran kita bisa dibandingkan
    berdampingan dengan keduanya, cincinnya ditutup juga.

    Tidak mengubah bentuk sama sekali: perasterisasi menutup poligon sendiri,
    jadi mask-nya identik dengan atau tanpa titik ini.
    """
    if len(pts) < 3:
        return list(pts)
    a, b = pts[0], pts[-1]
    if abs(float(a[0]) - float(b[0])) < 1e-9 and abs(float(a[1]) - float(b[1])) < 1e-9:
        return list(pts)
    return list(pts) + [list(a)]


def buka_cincin(pts: list) -> list:
    """
    Kebalikan `tutup_cincin` — buang titik terakhir kalau sama dengan yang pertama.

    Dipakai di batas PEMBACAAN. Kanvas bekerja dengan cincin terbuka: dua titik
    yang bertumpuk persis membuat penyuntingan menyesatkan — menyeret salah
    satunya meninggalkan duri yang tidak terlihat asalnya. Jadi berkas menyimpan
    cincin tertutup, kanvas memakainya terbuka, dan penutupannya dikembalikan
    saat menulis.
    """
    if len(pts) > 3:
        a, b = pts[0], pts[-1]
        if abs(float(a[0]) - float(b[0])) < 1e-9 and abs(float(a[1]) - float(b[1])) < 1e-9:
            return list(pts[:-1])
    return list(pts)


def rapikan_titik(pts: list, W: int, H: int) -> list:
    """
    Rapikan titik sebelum ditulis: kurung ke dalam gambar, buang kembaran beruntun.

    Dua hal yang diukur berbeda dari Roboflow, dan dua-duanya berpihak pada
    Roboflow. Dari 3.905 poligon nyata mereka: **nol** koordinat di luar [0,1]
    dan **nol** titik kembar beruntun.

    Koordinat di luar gambar tidak pernah datang dari kanvas kita — di sana
    setiap titik sudah dikurung. Yang mungkin membawanya adalah berkas impor.
    Meneruskannya apa adanya membuat perasterisasi saat latihan memotong
    seenaknya; mengurungnya membuat bentuknya jelas dan sah.
    """
    out = []
    for x, y in pts:
        x = min(max(float(x), 0.0), float(W))
        y = min(max(float(y), 0.0), float(H))
        if out and abs(out[-1][0] - x) < 1e-9 and abs(out[-1][1] - y) < 1e-9:
            continue
        out.append([x, y])
    # Pengurungan bisa membuat titik pertama dan terakhir jadi kembar juga.
    while len(out) > 3 and abs(out[0][0] - out[-1][0]) < 1e-9 \
            and abs(out[0][1] - out[-1][1]) < 1e-9:
        out.pop()
    return out


def periksa_kelengkapan(src: Path) -> list[str]:
    """
    Hal yang membuat sebuah folder dataset kurang lengkap, dalam bahasa manusia.

    Dipakai setelah unggahan supaya orang tahu SEBELUM mulai bekerja. Yang
    paling sering terjadi: folder ekspor Roboflow diunggah tanpa `data.yaml`,
    dan kelasnya lalu tampil sebagai "0", "1", "2" — anotasinya benar, cuma
    namanya hilang, dan itu baru ketahuan setelah gambar dibuka satu per satu.
    """
    src = Path(src)
    pesan: list[str] = []
    if not src.is_dir():
        return ["folder tidak ada"]

    # Hasil versi disimpan di .versi/vN/train/labels/*.txt. Tanpa saringan
    # tersembunyi(), satu versi yang pernah dibuat membuat projek labelme ini
    # salah dikenali sebagai dataset YOLO.
    punya_txt = any(True for p in telusuri(src)
                    if p.suffix == ".txt" and p.parent.name == "labels")
    if punya_txt and not baca_nama_kelas(src):
        # Dua sebab, dua tindakan. Sebelumnya keduanya menghasilkan kalimat yang
        # sama — "tidak punya data.yaml" — padahal berkasnya jelas-jelas ada,
        # dan orang yang membacanya mencari berkas yang sudah ia unggah.
        rusak = [f"{Path(k).name}: {v}" for k, v in _rusak.items()
                 if Path(k).is_file() and str(src) in k]
        if rusak:
            pesan.append(
                "berkas nama kelas ADA tetapi tidak bisa dibaca (" +
                "; ".join(rusak) + "), jadi kelasnya akan tampil sebagai angka "
                "(0, 1, 2). Perbaiki berkasnya, jangan mengunggah ulang yang "
                "sama.")
        else:
            pesan.append(
                "dataset YOLO ini tidak punya data.yaml atau classes.txt, jadi "
                "nama kelasnya akan tampil sebagai angka (0, 1, 2). Unggah juga "
                "data.yaml-nya, atau buat classes.txt berisi satu nama kelas "
                "per baris.")

    if any(True for _ in anotasi_json(src)) and punya_txt:
        pesan.append(
            "folder ini memuat anotasi labelme (.json) DAN YOLO (.txt) "
            "sekaligus — periksa mana yang sebenarnya dimaksud.")
    return pesan


def tersembunyi(p: Path, src: Path) -> bool:
    """
    True kalau `p` berada di dalam folder berawalan titik relatif terhadap
    `src`, di dalam salah satu folder internal (`_sampah-gambar/`, `_sumber/`,
    `klip/`), atau namanya sendiri berawalan titik.

    Berkas maupun FOLDER berawalan titik adalah keterangan aplikasi ini, bukan
    data: `.tag.json`, `.tugas.json`, dan `.versi/`. Sejak versi dataset
    menyimpan gambar hasilnya di `.versi/vN/`, aturan ini berhenti jadi
    kerapian dan jadi syarat kebenaran — tanpa ia, setiap versi yang dibuat
    akan terbaca sebagai puluhan ribu gambar baru di projek yang sama, dan
    versi berikutnya dibuat dari hasil versi sebelumnya.

    Folder internal (FOLDER_INTERNAL) ikut di sini walau awalannya "_" bukan
    ".": gambar yang dibuang lewat "Hapus dari projek" mendarat di
    `_sampah-gambar/`, dan projek video menaruh video mentahnya di `_sumber/`
    serta klip hasil potong di `klip/` (termasuk `klip/_ditolak` dan
    `_sumber/_bad`, yang terlewati karena induknya sudah di sini). Menghitungnya
    lagi membuat scanner tak sepakat dengan papan maupun sidebar.
    """
    try:
        bagian = p.relative_to(src).parts
    except ValueError:
        return False
    return any(b.startswith(".") or b in FOLDER_INTERNAL for b in bagian)


def telusuri(src: Path):
    """Berkas di dalam `src`, dengan folder yang TAK DIPINDAI tidak dituruni.

    Padanan `src.rglob("*")` yang sudah tersaring, dan selisihnya bukan
    kerapian melainkan pokok persoalan. rglob menuruni SEMUA folder lalu
    hasilnya dibuang tersembunyi() satu per satu. Dihitung di prod 10 Desember
    2026:

        projek                     semua berkas   di dalam .versi/
        frisian-flag                    475.085            408.135
        sirsak-general                  495.078            444.169
        basket-object-detection          90.841             33.567

    Jadi memindai frisian-flag berarti menelusuri 475 ribu entri, dua kali
    (sekali untuk *.json dan sekali untuk *), lalu membuang 86 persennya
    dengan relative_to() yang mahal untuk tiap berkas. Hasil versi dataset
    memang disimpan di .versi/vN/, dan jumlahnya tumbuh tiap kali orang
    membuat versi baru -- artinya projek jadi makin lambat dipindai justru
    karena dipakai, bukan karena datanya bertambah.

    Aturan yang dipakai SAMA dengan tersembunyi() dan dengan sidik_disk():
    nama berawalan titik dan FOLDER_INTERNAL dilewati, symlink direktori tidak
    dituruni. Keduanya harus sama persis, sebab sidik_disk menjadi kunci cache
    pindai: apa pun yang dihitung di satu sisi tetapi tidak di sisi lain
    membuat cache dianggap sah padahal isinya sudah lain.
    """
    tumpukan = [os.fspath(src)]
    while tumpukan:
        d = tumpukan.pop()
        try:
            with os.scandir(d) as isi:
                for e in isi:
                    if e.name.startswith("."):
                        continue
                    try:
                        if e.is_dir():
                            if (e.name not in FOLDER_INTERNAL
                                    and not e.is_symlink()):
                                tumpukan.append(e.path)
                            continue
                    except OSError:
                        continue
                    yield Path(e.path)
        except OSError:
            continue


def anotasi_json(src: Path):
    """
    Berkas .json yang benar-benar ANOTASI di dalam `src`.

    Berkas pendamping aplikasi ini berawalan titik (.tag.json, .tugas.json),
    dan tanpa saringan ini ia ikut terhitung sebagai anotasi labelme. Akibatnya
    dua-duanya salah sekaligus: dataset YOLO yang sudah pernah ditugaskan
    diperingatkan "memuat anotasi labelme DAN YOLO sekaligus", dan berkas yang
    isinya bukan anotasi dicoba dibaca sebagai anotasi lalu dicatat rusak.

    Aturannya sengaja umum, bukan daftar nama: berkas maupun FOLDER berawalan
    titik memang keterangan, bukan data. Folder ikut diperiksa karena versi
    dataset disimpan di .versi/, dan berkas di dalamnya bernama v1.json yang
    namanya sendiri tidak berawalan titik.
    """
    return (p for p in telusuri(src) if p.suffix == ".json")


def poly_area(p: np.ndarray) -> float:
    x, y = p[:, 0], p[:, 1]
    return abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) / 2.0


# Enam tipe bentuk AnyLabeling (shape.py:89-103), beserta jumlah titik minimal
# yang membuatnya sah. Rectangle dan circle disimpan 2 titik di berkas labelme;
# pemekaran jadi poligon hanya untuk menggambar, tidak pernah untuk menyimpan.
JENIS_BENTUK = {
    "polygon": 3, "rectangle": 2, "circle": 2,
    "line": 2, "linestrip": 2, "point": 1,
}
# Jumlah sisi saat lingkaran dijadikan poligon untuk luas dan thumbnail.
SISI_LINGKARAN = 32

# Akhiran nama berkas yang menandai gambar TURUNAN, yaitu hasil augmentasi atau
# penyeimbangan, bukan foto yang benar-benar dipotret.
#
# Dipakai menyaring dataset yang diunggah dalam keadaan sudah ber-aug-bal.
# Bentuknya diambil dari keluaran aug-bal-v14.py yang sebenarnya, bukan dari
# perkiraan. Pada satu keluaran berisi 55.580 berkas, seluruh ruas yang pernah
# muncul cuma tujuh:
#
#   (kosong)                foto asli                        11.319
#   _aug1                   Fase 1, augmentasi dasar          8.837
#   _swout0 _swout1 _swin2  Fase sweep                       20.283
#   _p5crop_normal          Fase 5, ruasnya berpasangan       3.208
#   _p5zoom_normal          (_normal / _ds / _vgn / _jpg /
#   _p5combo_normal          _fish menempel sesudahnya)
#   _sc<c>b<bin>_<n>        Fase 5B, penyeimbangan skala      ~1.400
#   _bal<kelas>_<n>         Fase 3, penyeimbangan kelas       ~1.000
#
# Ruasnya bisa BERANTAI: "_swout1_sc1b2_11_bal4_774" lewat tiga fase. Kalau
# salah satunya penyeimbangan, gambarnya dihitung "bal" — fase itu yang
# menentukan berapa banyak salinan ini ada, dan itulah yang dicari orang saat
# menyaringnya.
#
# Dicocokkan UTUH per ruas, tidak dengan awalan. Awalan "sw" menangkap
# "foto_sweater.jpg", "bal" menangkap "rak_balkon.jpg", dan "sc" menangkap
# "hasil_scan_2.jpg"; salah menandai foto sungguhan sebagai salinan mesin jauh
# lebih merugikan daripada melewatkan satu salinan.
POLA_BAL = re.compile(r"^(?:bal|neg)\d*$")
POLA_AUG = re.compile(r"^(?:aug|swout|swin|p5crop|p5zoom|p5combo)\d*$"
                      r"|^sc\d+b\d+$")


def jenis_turunan(nama: str) -> str:
    """
    "asli" | "aug" | "bal" untuk satu nama berkas.

    "asli" berarti tidak ada satu pun ruas turunan. Pembedaan ini yang membuat
    orang bisa memeriksa atau mengunduh foto sungguhan saja, terpisah dari
    puluhan ribu salinan hasil augmentasi yang menyertainya.
    """
    # Ruas pertama adalah nama aslinya dan TIDAK pernah diperiksa: berkas yang
    # kebetulan bernama "aug1.jpg" tetap foto, dan yang menjadikan sebuah nama
    # turunan adalah ruas yang DITAMBAHKAN di belakangnya.
    ruas = [r.lower() for r in Path(nama).stem.split("_")[1:]]
    if any(POLA_BAL.match(r) for r in ruas):
        return "bal"
    if any(POLA_AUG.match(r) for r in ruas):
        return "aug"
    return "asli"


# Bentuk yang BISA menjadi mask sungguhan di dataset segmentasi. Lingkaran ikut
# karena pemekarannya jadi poligon 32 sisi memang mengikuti benda bulat; kotak
# TIDAK, karena empat titiknya mengarang mask persegi yang tidak pernah
# digambar siapa pun. Titik, garis, dan garis patah tidak punya luas sama
# sekali.
BENTUK_MASK_SAH = ("polygon", "circle")


def jenis_projek(src) -> str:
    """
    Setelan `jenis_anotasi` projek, dibaca LANGSUNG dari .tugas.json di folder
    itu. Tidak lewat tugas.baca_projek() karena pemindai tidak tahu di mana
    akar unggahan berada -- dan untuk membaca satu medan, ia memang tidak perlu
    tahu.
    """
    p = Path(src) / ".tugas.json"
    if not p.is_file():
        return ""
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    j = (d.get("jenis_anotasi") or "").strip().lower() if isinstance(d, dict) else ""
    # "kerangka" ikut dikenali: projek keypoint menyimpan `point` + `rectangle`
    # per instance, dan tanpa ini terapkan_jenis menebaknya "poligon" lalu
    # menandai SETIAP titik & kotak pose sebagai "bentuk di dataset poligon" —
    # temuan palsu di tiap gambar pose.
    return j if j in ("poligon", "kotak", "kerangka") else ""


def terapkan_jenis(items: list, jenis: str = "") -> str:
    """
    Tambahkan temuan ketidaksesuaian bentuk ke tiap item, kembalikan jenis yang
    dipakai.

    Dijalankan sebagai pas TERAKHIR karena tebakannya butuh melihat seluruh
    bentuk lebih dulu: jenis ditentukan bentuk TERBANYAK, bukan bentuk pertama
    yang kebetulan ditemui.
    """
    j = (jenis or "").strip().lower()
    if j not in ("poligon", "kotak", "kerangka"):
        n_kotak = sum(1 for it in items for s in it.get("shapes") or []
                      if (s.get("type") or "polygon") == "rectangle")
        n_lain = sum(1 for it in items for s in it.get("shapes") or []
                     if (s.get("type") or "polygon") != "rectangle")
        j = "kotak" if n_kotak > n_lain else "poligon"
    if j != "poligon":
        # Tujuan kotak: tak ada yang tak sesuai. Tujuan kerangka: `point` &
        # `rectangle` memang bentuk yang diharapkan — tak ada yang ditandai.
        return j
    for it in items:
        tak = bentuk_tak_sesuai(it.get("shapes") or [], j)
        if not tak:
            continue
        pesan = {f"{s.get('type') or 'bentuk'} di dataset poligon" for s in tak}
        it["issues"] = sorted(set(it.get("issues") or []) | pesan)
    return j


def bentuk_tak_sesuai(shapes, jenis: str) -> list:
    """
    Bentuk yang tidak cocok dengan format tujuan dataset.

    Sengaja ASIMETRIS, dan itu inti persoalannya:

      tujuan "kotak"   -> tidak ada yang tidak cocok. Poligon diturunkan jadi
                          kotak pembungkusnya, dan itu penurunan yang wajar:
                          tidak ada yang dikarang, hanya ketelitian yang
                          dilepas.
      tujuan "poligon" -> kotak, titik, garis, dan garis patah TIDAK cocok.
                          Menuliskannya sebagai poligon berarti mengarang mask
                          yang tidak pernah ada, dan model belajar bahwa
                          objeknya memang berbentuk begitu.
    """
    if (jenis or "").strip().lower() != "poligon":
        return []
    return [s for s in shapes or []
            if (s.get("type") or s.get("shape_type") or "polygon")
            not in BENTUK_MASK_SAH]


def lingkaran_ke_poligon(pusat, tepi, n: int = SISI_LINGKARAN):
    """Circle labelme (titik pusat + satu titik di tepi) -> poligon n sisi."""
    cx, cy = float(pusat[0]), float(pusat[1])
    r = float(np.hypot(float(tepi[0]) - cx, float(tepi[1]) - cy))
    sudut = np.linspace(0.0, 2.0 * np.pi, n, endpoint=False)
    return [[cx + r * np.cos(a), cy + r * np.sin(a)] for a in sudut]


def untuk_menggambar(jenis: str, pts: list) -> list:
    """
    Titik apa adanya -> titik untuk digambar/dihitung luasnya.

    Hanya rectangle dan circle yang berubah. Sengaja dipisah dari titik yang
    disimpan: berkas labelme menuntut rectangle tepat 2 titik, dan mencampurkan
    keduanya pernah membuat rectangle buatan desktop tersimpan jadi 4 titik.
    """
    if jenis == "rectangle" and len(pts) == 2:
        (x1, y1), (x2, y2) = pts
        return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]
    if jenis == "circle" and len(pts) == 2:
        return lingkaran_ke_poligon(pts[0], pts[1])
    return pts


def _flag_hidup(d) -> list[str]:
    """Nama flag tingkat GAMBAR yang menyala, terurut.

    Hanya yang bernilai benar: labelme menuliskan SELURUH flag bawaan ke tiap
    berkas, termasuk yang false. Menyimpan yang false berarti tiap gambar
    tampak memiliki semua flag, dan saringannya berhenti berarti apa-apa.
    """
    if not isinstance(d, dict):
        return []
    return sorted(k for k, v in (d.get("flags") or {}).items()
                  if v and isinstance(k, str) and k.strip())


def read_json(jp: Path):
    """
    Baca anotasi labelme/AnyLabeling.

    `pts` adalah bentuk SIAP GAMBAR (rectangle dan circle sudah dimekarkan),
    sedangkan `pts_asli` mempertahankan titik seperti di berkas. Pembeda itu
    yang menjaga rectangle tetap 2 titik saat disimpan ulang.

    Mengembalikan (shapes, W, H, perlu_dicek, flags).
    """
    d = json.loads(Path(jp).read_text(encoding="utf-8"))
    W, H = d.get("imageWidth"), d.get("imageHeight")
    # Penanda auto-label "perlu dicek" (ditulis prelabel/autolabel_zero,
    # dibersihkan /api/simpan). Dikembalikan bersama shapes supaya scan bisa
    # menaruhnya di item TANPA membaca .json kedua kali -> hitungan/filter/badge
    # grid jadi gratis dan ikut cache (tanda tangan .json sudah dilacak).
    perlu_dicek = bool(d.get("perlu_dicek")) if isinstance(d, dict) else False
    # FLAG tingkat gambar (labelme `flags`), hanya yang bernilai benar.
    # Dikembalikan dari sini dengan alasan yang SAMA seperti perlu_dicek di
    # atas: kalau tidak, menyaring kisi per flag berarti membuka ulang berkas
    # .json tiap gambar, puluhan ribu kali per render. Ikut ke item hasil
    # pindai, jadi ia gratis dan ikut cache (tanda tangan .json sudah dilacak).
    flags = _flag_hidup(d)
    shapes = []
    for i, s in enumerate(d.get("shapes", [])):
        pts = s.get("points") or []
        jenis = s.get("shape_type") or "polygon"
        if jenis not in JENIS_BENTUK or len(pts) < JENIS_BENTUK[jenis]:
            continue
        # Cincin dibuka untuk pemakaian di kanvas; berkasnya sendiri tidak
        # diubah, dan penutupannya dipasang lagi saat menulis.
        if jenis == "polygon":
            pts = buka_cincin(pts)
        # `idx` adalah nomor urut bentuk ini DI BERKAS, bukan di daftar hasil.
        # Keduanya berbeda begitu ada satu bentuk yang dilewati di atas, dan
        # pemanggil yang memasangkan bentuk dengan barisan aslinya harus memakai
        # nomor ini. Dulu dipakai nomor urut hasil, sehingga satu bentuk yang
        # dilewati membuat group_id, catatan, dan flag SELURUH bentuk sesudahnya
        # menempel ke objek yang salah.
        shapes.append({"label": s.get("label"), "type": jenis, "idx": i,
                       # group_id + flags ikut dibawa: ekspor keypoint/pose
                       # mengelompokkan titik per instance lewat group_id dan
                       # membaca visibilitas dari flags.v. Field tambahan ini
                       # diabaikan jalur ekspor lain.
                       "group_id": s.get("group_id"),
                       "flags": s.get("flags") if isinstance(s.get("flags"), dict) else {},
                       "pts": np.array(untuk_menggambar(jenis, pts), np.float32),
                       "pts_asli": [[float(x), float(y)] for x, y in pts]})
    return shapes, W, H, perlu_dicek, flags


def bentuk_terlewat(mentah: dict) -> list[dict]:
    """
    Bentuk di berkas yang TIDAK sampai ke kanvas, apa adanya.

    Bentuk seperti ini tidak bisa digambar (tipenya asing, atau titiknya kurang
    dari minimum tipenya), tetapi ia tetap milik orang yang membuatnya. Tanpa
    dikembalikan saat menyimpan, ia hilang permanen pada penyimpanan pertama
    dari web — padahal pemakainya tidak pernah menyentuhnya.
    """
    out = []
    for s in mentah.get("shapes") or []:
        if not isinstance(s, dict):
            continue
        jenis = s.get("shape_type") or "polygon"
        if jenis not in JENIS_BENTUK or len(s.get("points") or []) < JENIS_BENTUK[jenis]:
            out.append(s)
    return out


def read_yolo(tp: Path, W: int, H: int, names: dict, kpt: dict | None = None):
    """Baca satu berkas label YOLO: bbox (5 kolom), poligon, ATAU pose.

    `kpt` = {"K":K, "titik":[nama...]} membuka cabang pose. Sebuah baris
    diperlakukan POSE hanya kalau K DIKETAHUI dan jumlah kolomnya persis
    `5 + 3K` (`cls cx cy w h` lalu `px py v` per titik). Kalau tidak, ia jatuh
    ke logika bbox/poligon lama TANPA perubahan. Tanpa K (projek bukan keypoint)
    perilakunya byte-identik dengan sebelum cabang ini ada — itulah yang menjaga
    tiap dataset bbox/segmentasi tak tersentuh: poligon 51-titik (103 angka) sah
    dan tak bisa dibedakan dari pose K=33 tanpa tahu K lebih dulu, jadi tak ada
    tebakan dari isi; K-lah penentunya.
    """
    shapes = []
    if not os.path.exists(tp):
        return shapes
    K = None
    titik: list = []
    if isinstance(kpt, dict):
        try:
            k = int(kpt.get("K") or 0)
        except (TypeError, ValueError):
            k = 0
        titik = list(kpt.get("titik") or [])
        if k >= 1 and len(titik) >= k:
            K = k
    # gid = nomor baris berkas: satu instance pose = 1 rectangle + K point
    # ber-group_id sama (skema yang dibaca _instansi_pose saat ekspor).
    for gid, line in enumerate(Path(tp).read_text().strip().splitlines()):
        p = line.split()
        if len(p) < 5:
            continue
        cid = int(float(p[0]))
        v = [float(x) for x in p[1:]]
        if K is not None and len(v) == 4 + 3 * K:
            cx, cy, bw, bh = v[0], v[1], v[2], v[3]
            rect = [[(cx - bw / 2) * W, (cy - bh / 2) * H],
                    [(cx + bw / 2) * W, (cy + bh / 2) * H]]
            # Kotak terimpor OTORITATIF: titipan BUKAN kp_auto, jadi perbaruiBbox/
            # "Rapikan box" tak akan menggesernya, dan _bbox_pose ekspor memilih
            # kotak ini apa adanya.
            shapes.append({"label": names.get(cid, str(cid)), "type": "rectangle",
                           "group_id": gid, "flags": {}, "titipan": {},
                           "pts": np.array(untuk_menggambar("rectangle", rect), np.float32),
                           "pts_asli": [[float(x), float(y)] for x, y in rect]})
            cxp, cyp = cx * W, cy * H
            for i in range(K):
                px, py, vis = v[4 + 3 * i], v[5 + 3 * i], v[6 + 3 * i]
                vis = int(vis)
                # v0 (absen) ditulis 0,0 di berkas; ditaruh di PUSAT bbox supaya
                # tak jadi hantu di pojok kiri-atas — posisinya tak penting,
                # ekspor menulis ulang `0 0 0`. Titiknya TETAP ada (tak dihapus)
                # supaya identitas/pemetaan slot utuh.
                qx, qy = (px * W, py * H) if vis >= 1 else (cxp, cyp)
                shapes.append({"label": str(titik[i]), "type": "point",
                               "group_id": gid, "flags": {"v": vis}, "titipan": {},
                               "pts": np.array([[qx, qy]], np.float32),
                               "pts_asli": [[float(qx), float(qy)]]})
            continue
        if len(v) == 4:
            # Baris 5 kolom = kotak. Dibaca sebagai `rectangle` 2 titik, BUKAN
            # poligon 4 titik: kalau ditandai poligon, menyimpannya kembali akan
            # menulis ulang seluruh berkas dalam format segmentasi dan diam-diam
            # mengubah jenis dataset orang.
            cx, cy, bw, bh = v
            pts = [[(cx - bw / 2) * W, (cy - bh / 2) * H],
                   [(cx + bw / 2) * W, (cy + bh / 2) * H]]
            jenis = "rectangle"
        else:
            pts = [[v[i] * W, v[i + 1] * H] for i in range(0, len(v) - 1, 2)]
            jenis = "polygon"
            if len(pts) < 3:
                continue
            pts = buka_cincin(pts)      # Roboflow menutup cincinnya; kanvas tidak
        shapes.append({"label": names.get(cid, str(cid)), "type": jenis,
                       "pts": np.array(untuk_menggambar(jenis, pts), np.float32),
                       "pts_asli": [[float(x), float(y)] for x, y in pts]})
    return shapes


def format_yolo(tp: Path) -> str:
    """Format berkas label YOLO yang sudah ada: "bbox" | "seg" | "" kalau kosong."""
    try:
        for baris in Path(tp).read_text().splitlines():
            k = baris.split()
            if len(k) >= 5:
                return "bbox" if len(k) == 5 else "seg"
    except OSError:
        pass
    return ""


def _baris_lama_kalau_sama(lama: str | None, baru: str) -> str:
    """
    Kembalikan baris LAMA kalau isinya sama dengan yang baru, jika tidak yang baru.

    "Sama" diukur pada angkanya, bukan teksnya: berkas asli bisa menyimpan
    `0.144853125` sementara kita menulis `0.144853`, dan pada gambar 4000 piksel
    beda itu 0,004 piksel — bukan perubahan anotasi. Yang tidak disunting siapa
    pun sebaiknya tetap tertulis apa adanya.

    Ambangnya 1e-6, yaitu satu satuan pada desimal keenam yang kita tulis.
    Suntingan yang lebih halus dari itu tidak mungkin dilakukan dengan mouse.

    Perbedaan penutupan cincin juga diabaikan: poligon yang sama boleh ditulis
    dengan atau tanpa titik pertama diulang di akhir, dan itu bukan suntingan.
    Tanpa pengecualian ini, menambahkan penutupan cincin akan menulis ulang
    seluruh berkas milik orang lain hanya untuk satu titik yang tidak mengubah
    bentuk apa pun.
    """
    if not lama:
        return baru
    a, b = lama.split(), baru.split()
    if not a or not b or a[0] != b[0]:
        return baru
    try:
        va = [float(x) for x in a[1:]]
        vb = [float(x) for x in b[1:]]
    except ValueError:
        return baru

    def buka(v):
        if len(v) >= 6 and abs(v[0] - v[-2]) <= 1e-6 and abs(v[1] - v[-1]) <= 1e-6:
            return v[:-2]
        return v

    va, vb = buka(va), buka(vb)
    if len(va) == len(vb) and all(abs(x - y) <= 1e-6 for x, y in zip(va, vb)):
        return lama
    return baru


def tulis_yolo(tp: Path, bentuk: list[dict], W: int, H: int,
               indeks: dict) -> tuple[int, list[str]]:
    """
    Tulis anotasi ke berkas label YOLO. -> (jumlah baris, daftar peringatan)

    `bentuk` memakai bentuk labelme (label + shape_type + points piksel).
    `indeks` memetakan nama kelas -> id angka.

    Format dipilih sendiri: begitu ada satu bentuk yang bukan rectangle,
    seluruh berkas ditulis sebagai poligon — menulisnya sebagai bbox akan
    membuang bentuk maskny. Kalau semuanya rectangle, format berkas yang lama
    dipertahankan supaya dataset tidak berganti bentuk tanpa diminta.
    """
    tp = Path(tp)
    peringatan: list[str] = []
    dipakai = [s for s in bentuk if s.get("shape_type") in
               ("polygon", "rectangle", "circle")]
    dilewat = [s for s in bentuk if s not in dipakai]
    if dilewat:
        jenis = sorted({s.get("shape_type", "?") for s in dilewat})
        peringatan.append(
            f"{len(dilewat)} bentuk ({', '.join(jenis)}) tidak muat di format "
            "YOLO — tersimpan di berkas .json saja")

    perlu_seg = any(s.get("shape_type") != "rectangle" for s in dipakai)
    mode = "seg" if perlu_seg else (format_yolo(tp) or "bbox")

    # Baris lama disimpan supaya yang TIDAK berubah bisa ditulis kembali persis
    # seperti aslinya. Tanpa ini, memperbaiki satu objek akan menulis ulang
    # seluruh berkas dengan 6 desimal dan diam-diam memangkas ketelitian objek
    # lain yang tidak disentuh siapa pun.
    try:
        lama = [b for b in tp.read_text().splitlines() if b.strip()]
    except OSError:
        lama = []

    baris = []
    for s in dipakai:
        nama = str(s.get("label", "")).strip()
        if nama not in indeks:
            peringatan.append(f'kelas "{nama}" belum ada di daftar kelas dataset')
            continue
        cid = indeks[nama]
        pts = untuk_menggambar(s.get("shape_type"), s.get("points") or [])
        if len(pts) < 2:
            continue
        pts = rapikan_titik(pts, W, H)
        if len(pts) < (3 if mode == "seg" else 2):
            continue
        if s.get("shape_type") == "polygon" or mode == "seg":
            pts = tutup_cincin(pts)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        if mode == "seg":
            if len(pts) < 3:
                continue
            v = " ".join(f"{x / W:.6f} {y / H:.6f}" for x, y in pts)
            b = f"{cid} {v}"
        else:
            x1, x2 = min(xs), max(xs)
            y1, y2 = min(ys), max(ys)
            b = (f"{cid} {(x1 + x2) / 2 / W:.6f} {(y1 + y2) / 2 / H:.6f} "
                 f"{(x2 - x1) / W:.6f} {(y2 - y1) / H:.6f}")
        i = len(baris)
        baris.append(_baris_lama_kalau_sama(lama[i] if i < len(lama) else None, b))

    tp.parent.mkdir(parents=True, exist_ok=True)
    tmp = tp.with_suffix(".txt.tmp")
    tmp.write_text("\n".join(baris) + ("\n" if baris else ""), encoding="utf-8")
    tmp.replace(tp)
    return len(baris), peringatan


def inspect(shapes, W, H, has_ann=False, jenis: str = "") -> list[str]:
    if not shapes:
        return ["latar (tanpa objek)"] if has_ann else ["belum dilabeli"]
    out, frame = [], (W or 1) * (H or 1)
    # Bentuk yang tidak bisa jadi mask di dataset poligon. Dilaporkan sebagai
    # temuan, BUKAN diperbaiki diam-diam: yang tahu apakah benda itu memang
    # persegi atau cuma dikotaki buru-buru adalah orang yang melihat fotonya.
    for s in bentuk_tak_sesuai(shapes, jenis):
        out.append(f"{s.get('type') or 'bentuk'} di dataset poligon")
    for s in shapes:
        if s["label"] is None:
            out.append("label kosong")
        # Bentuk yang memang tidak punya luas (titik, garis, polyline) tidak
        # dinilai dengan ukuran mask — di sana "hanya 2 titik" bukan cacat,
        # itu memang bentuknya.
        berluas = s["type"] in ("polygon", "rectangle", "circle")
        if berluas and len(s["pts"]) < 8 and s["type"] not in ("rectangle", "circle"):
            out.append(f"hanya {len(s['pts'])} titik")
        a = poly_area(s["pts"]) if berluas else 0.0
        if berluas and a / frame < 0.002:
            out.append("mask sangat kecil")
        if berluas and a / frame > 0.92:
            out.append("mask memenuhi frame")
        x, y = s["pts"][:, 0], s["pts"][:, 1]
        if (x < -1).any() or (y < -1).any() or (x > W + 1).any() or (y > H + 1).any():
            out.append("titik di luar gambar")
    return sorted(set(out))


def objek_per_kelas(it: dict, skel_kelas: str = "") -> tuple[dict, int]:
    """Hitung OBJEK satu gambar per kelas, dengan instance pose dilipat.

    Satu instance pose (titik-titik ber-group_id sama) = SATU objek, kelasnya
    dari KOTAK bbox-nya, bukan tiap keypoint dihitung kelas tersendiri. Tanpa
    pelipatan ini projek keypoint tampil sebagai "34 objek, 34 kelas" berisi
    slot titik 01..33 padahal di gambar cuma ADA SATU court -- dan daftar kelas
    di menu saringan ikut terisi 33 nama palsu.

    Dulu aturan ini hanya hidup di rute /view. Kisi Dataset menghitung per
    BENTUK, jadi satu projek menyebut dua angka berbeda untuk gambar yang sama
    di dua halaman. Dipindahkan ke sini supaya keduanya memakai satu aturan.
    """
    hitung: dict[str, int] = {}
    instance_kelas: dict = {}
    n_obj = 0
    for s in it["shapes"]:
        gid = s.get("group_id")
        if gid is None:
            k = str(s["label"])
            hitung[k] = hitung.get(k, 0) + 1
            n_obj += 1
        elif s.get("type") == "rectangle":
            instance_kelas[gid] = str(s["label"])
        else:
            instance_kelas.setdefault(gid, None)
    for gid, kelas in instance_kelas.items():
        k = kelas or skel_kelas or "objek"
        hitung[k] = hitung.get(k, 0) + 1
        n_obj += 1
    return hitung, n_obj


def severity(it: dict) -> str:
    """ok | warn | stop | bg — menentukan warna rel di kartu dan strip atas."""
    if not it["shapes"]:
        return "bg" if "latar (tanpa objek)" in it["issues"] else "stop"
    return "warn" if it["issues"] else "ok"


def meta_simpan(it: dict) -> dict:
    """{pelabel, disunting} satu gambar: siapa TERAKHIR menyimpan anotasinya dan
    kapan (epoch detik). Dibaca dari field .json yang ditulis /api/simpan; kalau
    gambar lama belum punya field itu, `disunting` jatuh ke mtime berkas anotasi
    dan `pelabel` dibiarkan kosong. "" / 0 kalau benar-benar tak diketahui.

    Agak mahal (baca+parse .json per gambar), jadi dipanggil HANYA untuk ubin
    yang benar-benar tampil di satu halaman grid, bukan seluruh isi job."""
    img = it["img"]
    jp = img.with_suffix(".json")
    pelabel, disunting, perlu_dicek = "", 0, False
    try:
        d = json.loads(jp.read_text(encoding="utf-8"))
        pelabel = str(d.get("pelabel") or "")
        disunting = int(d.get("disunting") or 0)
        # Ditulis auto-label (prelabel/autolabel_zero), dibersihkan saat manusia
        # menyimpan (lihat KUNCI_ATAS di annotate.py). True = hasil AI, belum
        # diverifikasi manusia.
        perlu_dicek = bool(d.get("perlu_dicek"))
    except (OSError, ValueError, TypeError):
        pass
    if not disunting:
        # Berkas label YOLO ada di labels/*.txt (it["ann"]), .json di sebelah
        # gambar; mtime salah satunya cukup untuk "kapan terakhir disentuh".
        for p in (jp, it.get("ann")):
            if not p:
                continue
            try:
                disunting = int(p.stat().st_mtime)
                break
            except OSError:
                continue
    return {"pelabel": pelabel, "disunting": disunting,
            "perlu_dicek": perlu_dicek}


def perlu_dicek(it: dict) -> bool:
    """True kalau anotasi gambar ini hasil auto-label yang BELUM diverifikasi
    manusia (field top-level 'perlu_dicek' di .json, ditulis prelabel/
    autolabel_zero, dibersihkan /api/simpan). Membaca .json, jadi dipakai hanya
    saat filter 'perlu dicek' aktif atau per ubin yang tampil."""
    try:
        d = json.loads(it["img"].with_suffix(".json").read_text(encoding="utf-8"))
        return bool(d.get("perlu_dicek"))
    except (OSError, ValueError, TypeError):
        return False


def _scan_yolo(src: Path, names: dict | None = None, kpt: dict | None = None,
               peta: dict | None = None, sigs_keluar: dict | None = None):
    items = []
    if names is None:
        names = baca_nama_kelas(src)
    # kpt resolusi-sendiri hanya kalau tak dioper: pemanggil split (scan) sudah
    # memecahkannya di AKAR projek — di mana .tugas.json berada — karena src di
    # sini bisa jadi folder split (train/) yang tak punya .tugas.json sendiri.
    if kpt is None:
        kpt = _kpt_dari_projek(src)
    for ip in sorted(p for p in (src / "images").iterdir() if p.suffix.lower() in IMG_EXT):
        tp = src / "labels" / (ip.stem + ".txt")
        # Cache inkremental: kalau item ini sudah ada di cache DAN tanda tangan
        # isinya (gambar+txt+json) tak berubah, pakai ulang tanpa baca+inspect.
        ulang = _pakai_ulang(peta, ip, (_sig_berkas(ip), _sig_berkas(tp),
                                        _sig_berkas(ip.with_suffix(".json"))),
                             sigs_keluar)
        if ulang is not None:
            items.append(ulang)
            continue
        d = dimensi(ip)
        if d is None:
            continue
        H, W = d
        sh = read_yolo(tp, W, H, names, kpt=kpt)
        pd, fl = _gabung_cadangan(ip, sh)
        items.append({"img": ip, "shapes": sh, "W": W, "H": H, "yolo": True,
                      "labels": tp, "ann": tp, "perlu_dicek": pd, "flag": fl,
                      "issues": inspect(sh, W, H, tp.exists())})
    return items, names


def _pakai_ulang(peta: dict | None, ip: Path, sig_sekarang: tuple,
                 sigs_keluar: dict | None = None):
    """Item cache untuk gambar ip kalau tanda tangannya == sig_sekarang; None
    kalau tak ada di cache atau sudah berubah (-> pemanggil membacanya ulang).

    `sigs_keluar` (opsional) diisi {path: sig_sekarang}. Tanda tangan itu sudah
    dihitung di sini -- dua sampai tiga stat per gambar -- jadi mengembalikannya
    menghemat satu telusur penuh di pemanggil. Pada projek 29.907 gambar
    sigs_pindai() terpisah makan 0,98 detik, dan ia menghitung persis angka
    yang baru saja dihitung baris di atas.
    """
    try:
        kunci = str(ip.resolve())
    except (OSError, ValueError):
        return None
    if sigs_keluar is not None:
        sigs_keluar[kunci] = sig_sekarang
    if not peta:
        return None
    c = peta.get(kunci)
    if c is not None and c[0] == sig_sekarang:
        # Jalurnya baru saja diselesaikan di atas; dititipkan ke itemnya
        # supaya tak ada yang menghitungnya lagi. Lihat rp().
        c[1]["rp"] = kunci
        return c[1]
    return None


def _gabung_cadangan(ip: Path, shapes: list[dict]) -> tuple[bool, list[str]]:
    """
    Ambil kembali hal-hal yang tidak muat di format YOLO dari cadangan .json.

    Format YOLO hanya punya kelas dan koordinat. `group_id`, catatan teks, dan
    flag per-bentuk disimpan aplikasi ini di berkas .json di sebelah gambarnya.
    Geometri TIDAK diambil dari sana: yang menentukan tetap berkas .txt, karena
    itu yang dibaca saat melatih. Cadangan yang jumlah bentuknya sudah tidak
    cocok diabaikan seluruhnya — menebak pasangannya lebih berbahaya daripada
    kehilangan catatan.
    """
    jp = ip.with_suffix(".json")
    if not jp.is_file():
        return False, []
    try:
        d = json.loads(jp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, []
    perlu_dicek = bool(d.get("perlu_dicek")) if isinstance(d, dict) else False
    # Flag gambar juga tinggal di cadangan .json ini pada projek YOLO: format
    # .txt tak punya tempat untuk menyimpannya.
    flags = _flag_hidup(d)
    cad = d.get("shapes") if isinstance(d, dict) else None
    if not isinstance(cad, list) or len(cad) != len(shapes):
        return perlu_dicek, flags     # penanda tetap dibaca walau cadangan tak cocok
    for s, a in zip(shapes, cad):
        if not isinstance(a, dict):
            continue
        s["group_id"] = a.get("group_id")
        s["text"] = a.get("text") or ""
        s["flags"] = a.get("flags") or {}
        s["titipan"] = {k: v for k, v in a.items()
                        if k not in ("label", "text", "points", "group_id",
                                     "shape_type", "flags")}
    return perlu_dicek, flags


# Urutan pilihan akhiran gambar untuk satu berkas anotasi: tiap akhiran yang
# dikenal, huruf kecil lebih dulu lalu huruf besar. Sama persis dengan urutan
# percobaan `jp.with_suffix(e)` / `jp.with_suffix(e.upper())` yang dulu
# dijalankan dengan exists() satu per satu.
_URUT_AKHIRAN = {a: i for i, a in enumerate(
    [v for e in IMG_EXT for v in (e, e.upper())])}


def _scan_labelme(src: Path, peta: dict | None = None,
                  sigs_keluar: dict | None = None):
    """
    Pindai dataset labelme: satu gambar + satu .json bersebelahan.

    SATU KALI TELUSUR, dan itu bukan kerapian. Sebelumnya folder ditelusuri dua
    kali -- sekali mencari *.json, sekali mencari gambar yang belum punya
    anotasi -- lalu untuk SETIAP berkas anotasi, gambar pasangannya dicari
    dengan sampai dua belas exists() (tiap akhiran yang dikenal, huruf kecil
    dan huruf besar). Pada darma/coca-cola (29.907 gambar, 57.274 berkas) itu
    terukur sebagai:

        dua kali sorted() atas objek Path          2,75 dtk
        resolve() 57.274 kali di fungsi ini        1,70 dtk
        ditambah exists() berlapis per anotasi

    Ketiganya menjawab pertanyaan yang sudah terjawab oleh telusurnya sendiri:
    telusur itu melewati setiap berkas di folder, jadi pasangan gambar-anotasi
    bisa dijodohkan di memori lewat (folder, nama tanpa akhiran) tanpa satu pun
    stat tambahan.

    Yang TIDAK berubah, dan dijaga uji: urutan item, aturan memilih akhiran
    gambar kalau ada beberapa, anotasi tanpa gambar dilewati, anotasi rusak
    membuat gambarnya bertanda "berkas anotasi rusak" bukan "belum dilabeli",
    dan gambar yang headernya tak terbaca tidak jadi item.
    """
    # Satu telusur, dipilah per jenis. Kunci penjodohan (folder, nama tanpa
    # akhiran) -- itulah arti `jp.with_suffix(e)`: folder sama, nama sama,
    # akhiran lain.
    jsons: list[tuple[str, Path]] = []
    gambar: dict[tuple[str, str], list[Path]] = {}
    for q in telusuri(src):
        akhiran = q.suffix
        if akhiran == ".json":
            jsons.append((str(q), q))
        elif akhiran.lower() in IMG_EXT:
            gambar.setdefault((str(q.parent), q.stem), []).append(q)

    def _pasangan(kunci):
        """Gambar pilihan untuk satu kunci, dengan urutan akhiran yang sama
        seperti percobaan exists() berlapis yang digantikannya."""
        kandidat = gambar.get(kunci)
        if not kandidat:
            return None
        if len(kandidat) == 1:
            return kandidat[0]
        return min(kandidat,
                   key=lambda q: _URUT_AKHIRAN.get(q.suffix, len(IMG_EXT) * 2))

    items, seen, broken = [], set(), set()
    # Diurut sebagai STRING, bukan sebagai Path. Hasilnya sama persis -- di
    # POSIX, Path.__lt__ membandingkan str(path) juga -- tetapi
    # perbandingannya tidak lagi melewati pathlib untuk 30 ribu objek.
    for _, jp in sorted(jsons):
        kunci = (str(jp.parent), jp.stem)
        ip = _pasangan(kunci)
        # json tanpa gambar tak jadi item mana pun -> dilewati.
        if ip is None:
            continue
        ulang = _pakai_ulang(peta, ip, (_sig_berkas(ip), _sig_berkas(jp)),
                             sigs_keluar)
        # `seen` memakai jalur apa adanya, bukan jalur terselesaikan. Kedua
        # perulangan mengambil gambarnya dari telusur yang SAMA, jadi tak ada
        # lagi dua penulisan jalur untuk satu berkas yang perlu disamakan lewat
        # resolve() -- 57.274 pemanggilan yang hilang.
        #
        # Per GAMBAR, bukan per kunci penjodohan, dan bedanya nyata: satu
        # folder boleh memuat a.jpg DAN a.png. Anotasi a.json berpasangan
        # dengan salah satunya saja; yang satu lagi tetap gambar tanpa anotasi
        # dan tetap harus muncul sebagai item sendiri.
        if ulang is not None:
            seen.add(str(ip))
            items.append(ulang)
            continue
        try:
            sh, W, H, pd, fl = read_json(jp)
        except Exception:
            broken.add(jp.stem)
            continue
        seen.add(str(ip))
        items.append({"img": ip, "shapes": sh, "W": W, "H": H, "ann": jp,
                      "perlu_dicek": pd, "flag": fl,
                      "issues": inspect(sh, W, H, True)})

    # gambar yang belum punya anotasi sama sekali
    sisa = []
    for kandidat in gambar.values():
        for ip in kandidat:
            q = str(ip)
            if q not in seen:
                sisa.append((q, ip))
    for _, ip in sorted(sisa):
        jp = ip.with_suffix(".json")
        ulang = _pakai_ulang(peta, ip, (_sig_berkas(ip), _sig_berkas(jp)),
                             sigs_keluar)
        if ulang is not None:
            items.append(ulang)
            continue
        d = dimensi(ip)
        if d is None:
            continue
        H, W = d
        iss = ["berkas anotasi rusak"] if ip.stem in broken else ["belum dilabeli"]
        items.append({"img": ip, "shapes": [], "W": W, "H": H,
                      "ann": jp, "perlu_dicek": False, "flag": [],
                      "issues": iss})
    # Dataset labelme boleh punya daftar kelas resmi juga (classes.txt atau
    # data.yaml di folder yang sama). Kalau ada, daftar itu yang membuat kanvas
    # bisa menahan salah ketik nama kelas, dan membuat indeks kelas saat
    # mengekspor tetap stabil walau sebagian kelas kebetulan tidak terpakai.
    return items, baca_nama_kelas(src)


def _yolo_disini(d: Path) -> bool:
    return (d / "images").is_dir() and (d / "labels").is_dir()


def split_bersarang(src: Path) -> list[Path]:
    """
    Subfolder split ekspor bersplit, urut train -> valid -> val -> test.

    Sengaja KETAT, karena salah menebak di sini berarti gambar hilang dari
    pandangan tanpa pesan apa pun. Tiga syarat:

      1. `src` sendiri bukan dataset YOLO.
      2. Tidak ada gambar yang tergeletak langsung di `src`.
      3. SETIAP subfolder split yang ditemukan berbentuk YOLO (images/+labels/).

    Syarat ketiga yang membedakan ekspor Roboflow dari folder biasa yang
    kebetulan punya subfolder bernama "test". Dataset labelme bersarang tidak
    perlu jalur ini: pemindai labelme sudah menelusuri subfolder sendiri.
    """
    src = Path(src)
    if _yolo_disini(src):
        return []
    try:
        if any(p.suffix.lower() in IMG_EXT for p in src.iterdir() if p.is_file()):
            return []
    except OSError:
        return []
    out = [src / n for n in SPLIT_DIKENAL if (src / n).is_dir()]
    if not out or not all(_yolo_disini(d) for d in out):
        return []
    return out


def scan(src: Path, peta: dict | None = None,
         sigs_keluar: dict | None = None):
    """
    Pindai folder dataset -> (items, names).

    `peta` (opsional) = {path-gambar-terselesaikan: (sig_item, item)} dari cache
    pindai sebelumnya. Untuk tiap gambar yang tanda tangan isinya TAK berubah,
    item cache dipakai ulang tanpa baca+inspect ulang -> buka projek 30rb gambar
    yang cuma berubah sedikit jadi jauh lebih cepat. Enumerasi berkas tetap dari
    disk (otoritatif), jadi gambar baru tetap dibaca dan yang terhapus hilang
    sendiri -> hasilnya IDENTIK dengan pindai penuh. Tanpa peta = perilaku lama.

    `sigs_keluar` (opsional) sebuah dict yang akan DIISI {path: sig_item} untuk
    tiap gambar yang ditemui. Tanda tangan itu memang dihitung di sepanjang
    pemindaian ini; mengembalikannya membuat pemanggil tak perlu menelusurinya
    sekali lagi lewat sigs_pindai().

    Ekspor Roboflow ditunjuk di AKARNYA akan dipindai seluruh splitnya
    sekaligus, dan tiap gambar diberi tahu berasal dari split mana. Sebelum
    ini, menunjuk akar membuat seluruh gambar tampak "belum dilabeli" — bukan
    karena anotasinya hilang, melainkan karena `labels/` ada satu tingkat lebih
    dalam dan tidak pernah dicari. Itu jauh lebih menyesatkan daripada sekadar
    tidak menemukan apa-apa.
    """
    src = Path(src)
    splits = split_bersarang(src)
    if splits:
        # Nama kelas dibaca SEKALI di akar, lalu dipakai untuk semua split,
        # supaya id kelas yang sama berarti kelas yang sama di seluruh dataset.
        names = baca_nama_kelas(src)
        # kpt dipecahkan SEKALI di akar (di sinilah .tugas.json dan data.yaml
        # pose berada), lalu dipakai untuk semua split — slot keypoint yang sama
        # berarti titik yang sama di seluruh dataset, persis seperti names.
        kpt = _kpt_dari_projek(src)
        items = []
        for d in splits:
            bagian, _ = _scan_yolo(d, names, kpt, peta, sigs_keluar)
            for it in bagian:
                it["split"] = d.name
            items.extend(bagian)
    elif _yolo_disini(src):
        items, names = _scan_yolo(src, peta=peta, sigs_keluar=sigs_keluar)
    else:
        items, names = _scan_labelme(src, peta=peta, sigs_keluar=sigs_keluar)
    items.sort(key=lambda it: (it.get("split", ""), it["img"].name))
    terapkan_jenis(items, jenis_projek(src))
    return items, names


def waktu_label(it: dict) -> float:
    """
    Kapan anotasi gambar ini terakhir ditulis, sebagai detik epoch. 0 kalau
    belum pernah dilabeli.

    Dibaca dari disk SETIAP dipanggil, bukan disimpan saat memindai. Itu
    disengaja: orang melabeli beberapa gambar lalu kembali ke grid untuk melihat
    hasilnya, dan nilai yang dibekukan saat pindai tidak akan berubah sampai
    dipindai ulang — persis membuat urutan "terbaru dilabeli" tidak berguna.
    """
    a = it.get("ann")
    if not a:
        return 0.0
    try:
        return a.stat().st_mtime
    except OSError:
        return 0.0


def count_images(d: Path, cap: int = 2000) -> tuple[int, bool]:
    """
    Hitung gambar di sebuah folder, berhenti di cap. Dipakai halaman pemilih
    dataset; tanpa batas, satu folder raksasa membuat halaman itu lambat.
    """
    n = 0
    for p in telusuri(d):
        if p.suffix.lower() in IMG_EXT:
            n += 1
            if n >= cap:
                return n, True
    return n, False


def list_dirs(root: Path | None) -> list[dict]:
    """Subfolder berisi gambar di dalam root, untuk daftar pilihan dataset."""
    if not root or not Path(root).is_dir():
        return []
    out = []
    for d in sorted(Path(root).iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        n, more = count_images(d)
        if n:
            out.append({"nama": d.name, "path": str(d.resolve()),
                        "jumlah": n, "lebih": more})
    return out
