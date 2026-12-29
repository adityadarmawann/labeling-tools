"""
Penugasan pelabelan: siapa mengerjakan gambar yang mana.

KENAPA ADA
----------
Selama satu orang mengerjakan satu projek sendirian, tidak ada yang perlu
dicatat. Begitu pekerjaannya dibagi, tiga pertanyaan muncul dan tidak satu pun
bisa dijawab sistem ini sebelumnya: siapa yang boleh membuka projek ini, siapa
yang mengerjakan gambar yang mana, dan gambar mana yang sudah dinyatakan
selesai sehingga pantas ikut ke dataset.

BENTUK PENYIMPANANNYA
---------------------
Satu berkas `.tugas.json` di akar projek, bersebelahan dengan `.tag.json`.
Alasannya sama: gambar yang belum dilabeli tidak punya berkas anotasi, dan
justru gambar itulah yang paling perlu ditugaskan.

PROJEK WARISAN
--------------
Projek yang belum pernah ditugaskan TIDAK punya berkas ini, dan itu bukan
keadaan yang perlu diperbaiki. Ia dibaca sebagai "milik pemilik foldernya,
tanpa tamu, dan seluruh isinya sudah di dataset" — persis kelakuan aplikasi
ini sebelum penugasan ada. Berkasnya baru lahir saat seseorang pertama kali
diundang atau ditugaskan.

Itu yang membuat fitur ini bisa dipasang tanpa memigrasi satu projek pun, dan
tanpa membuat ekspor projek lama mendadak kosong.

HAK
---
    pemilik projek   : melihat, melabeli APA PUN, mengelola projeknya
    pelabel bertugas : melihat semuanya, melabeli HANYA jatahnya
    anggota lain     : melihat semuanya, tidak boleh melabeli
    bukan anggota    : projeknya tidak muncul sama sekali

Melihat pekerjaan orang lain sengaja dibiarkan terbuka: itu satu-satunya cara
seorang pelabel tahu bagaimana kelas yang sama diberi bentuk oleh rekannya,
dan tanpa itu tiap orang mengarang gayanya sendiri.
"""
from __future__ import annotations

import json
import statistics
import re
import secrets
import threading
from datetime import datetime
from pathlib import Path

from ..log import catat
from .tag import kunci_gambar
from .. import i18n

log = catat("labelapp.tugas")

BERKAS = ".tugas.json"
VERSI = 1

# Keadaan sebuah job, dan ketiganya jadi kolom di papan Anotasi.
BARU = "baru"            # sudah ditugaskan, belum ada yang dilabeli
JALAN = "jalan"          # sebagian sudah dilabeli
SELESAI = "selesai"      # seluruh gambarnya sudah masuk dataset

_kunci = threading.Lock()


def _p(ds: Path) -> Path:
    return Path(ds) / BERKAS


def kosong(pemilik: str = "") -> dict:
    return {"versi": VERSI, "pemilik": pemilik, "anggota": {},
            "tugas": {}, "dataset": [], "undangan": {},
            # Kapan tiap gambar DIMASUKKAN ke dataset (kunci -> "%Y-%m-%d %H:%M").
            # Dipakai kartu kolom Dataset di papan supaya unggahan dataset tahu
            # tanggal/jamnya sendiri, bukan cuma nama batch. Lihat masukkan().
            "dataset_waktu": {},
            "kurasi": False, "jenis_anotasi": "",
            # Template skeleton (keypoint/pose) tingkat projek. Kosong = projek
            # ini bukan projek keypoint. Lihat _sah_skeleton/set_skeleton.
            "skeleton": {"kelas": "", "titik": [], "edge": [],
                         "flip_idx": [], "warna": [], "tata": []},
            # Daftar kelas aksi tingkat projek (projek VIDEO sub-jenis aksi).
            # Kosong = projek ini belum/ bukan classifier aksi. Padanan
            # skeleton{} untuk klip; lihat _sah_aksi/set_aksi.
            "aksi": {"kelas": [], "merge": {}, "warna": [], "negatif": ""},
            # Kelas "starter" tingkat projek: nama kelas yang DITAWARKAN di
            # dropdown pelabelan sebelum satu objek pun diberi nama. Kosong =
            # perilaku lama (kelas muncul hanya setelah dipakai + extra_labels
            # global). Dipakai set kelas Basket. Lihat set_kelas_awal().
            "kelas_awal": [],
            # Warna identitas kelas pilihan projek: {nama: "#rrggbb"}. Kosong =
            # semua kelas pakai warna bawaan dari palet (lihat render.warna_hex).
            # Dipakai supaya satu kelas tampil dengan warna yang sama & bisa
            # dipilih di kanvas, grid, thumbnail, dan halaman Versi.
            "kelas_warna": {},
            "warisan": True}


# Simpanan hasil baca(), ditandai (waktu-ubah, ukuran) berkasnya.
#
# KENAPA ADA. tolak_tulis() membaca berkas tugas DAN berkas tag untuk SETIAP
# gambar, dan ia dipanggil di dalam perulangan di sepuluh tempat. Pada
# darma/basket-object-detection (39.828 gambar di berkas tag) itu berarti
# puluhan json.loads penuh untuk satu halaman kisi.
#
# Terbukti lewat py-spy 18 Desember 2026: sembilan dari lima belas potret
# tumpukan prod berada di frame yang sama persis selama satu permintaan
# berjalan 39,93 detik --
#
#     index (review.py:306) -> tolak_tulis (tugas.py) -> tag.baca -> json.loads
#
# Polanya menyalin tag.baca_cepat() yang sudah ada dan sudah terbukti.
_cache_baca: dict[str, tuple[int, int, dict]] = {}
_kunci_cache_baca = threading.Lock()
MAKS_CACHE_BACA = 8


def baca_cepat(ds: Path, pemilik: str = "") -> dict:
    """baca() yang boleh menjawab dari simpanan. HANYA UNTUK MEMBACA.

    Yang dikembalikan objek yang DIPAKAI BERSAMA, sama seperti
    tag.baca_cepat(). Mengubahnya berarti mengubah apa yang dilihat pemanggil
    lain. Jalur yang menulis WAJIB memakai baca() biasa.
    """
    p = _p(ds)
    k = f"{p}|{pemilik}"
    try:
        st = p.stat()
        tanda = (st.st_mtime_ns, st.st_size)
    except OSError:
        return baca(ds, pemilik)
    with _kunci_cache_baca:
        ada = _cache_baca.get(k)
        if ada is not None and (ada[0], ada[1]) == tanda:
            return ada[2]
    d = baca(ds, pemilik)
    with _kunci_cache_baca:
        if len(_cache_baca) >= MAKS_CACHE_BACA:
            _cache_baca.clear()
        _cache_baca[k] = (tanda[0], tanda[1], d)
    return d


def _lupakan_cache_baca(p: Path) -> None:
    """Buang semua simpanan untuk satu berkas tugas, pemilik mana pun.

    Kuncinya berawalan "<jalur>|" sebab isi yang dikembalikan baca() ikut
    bergantung `pemilik`. Jadi satu berkas bisa punya beberapa entri, dan
    sesudah ditulis semuanya basi.
    """
    awalan = f"{p}|"
    with _kunci_cache_baca:
        for k in [k for k in _cache_baca if k.startswith(awalan)]:
            del _cache_baca[k]


def baca(ds: Path, pemilik: str = "") -> dict:
    """
    Isi berkas tugas, selalu lengkap.

    `warisan` True berarti berkasnya belum pernah ada. Pemanggilnya memakai itu
    untuk memutuskan bahwa seluruh isi projek dianggap sudah di dataset.
    """
    p = _p(ds)
    if not p.is_file():
        return kosong(pemilik)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # Berkas rusak tidak boleh mengunci seluruh tim di luar projeknya.
        # Dibaca sebagai warisan: semua kembali seperti sebelum ada penugasan.
        log.warning("berkas tugas rusak, dibaca sebagai warisan: %s", p)
        return kosong(pemilik)
    if not isinstance(d, dict):
        return kosong(pemilik)
    return {"versi": d.get("versi", VERSI),
            "pemilik": d.get("pemilik") or pemilik,
            "anggota": d.get("anggota") or {},
            "tugas": d.get("tugas") or {},
            "dataset": d.get("dataset") or [],
            # Berkas lama tidak punya ini: kartunya cukup tampil tanpa tanggal
            # sampai ada gambar baru yang dimasukkan. Lihat kosong()/masukkan().
            "dataset_waktu": d.get("dataset_waktu") or {},
            "undangan": d.get("undangan") or {},
            # Kurasi dimulai saat orang pertama kali menekan "Tambahkan ke
            # dataset", BUKAN saat berkas ini lahir. Berkas ini lahir karena
            # banyak sebab — mengundang, membagi, menandai — dan hanya satu di
            # antaranya berarti "aku mulai memilih isi dataset".
            #
            # Daftar dataset yang berisi dibaca sebagai kurasi yang sudah
            # berjalan, sekalipun penandanya tidak ada. Hanya masukkan() yang
            # bisa mengisi daftar itu, jadi isinya adalah buktinya sendiri —
            # dan berkas yang ditulis sebelum penanda ini ada memang berisi
            # daftar tanpa penanda. Tanpa aturan ini, projek yang pemiliknya
            # sudah memilih 38 gambar tetap menampilkan seluruh 476-nya.
            "kurasi": bool(d.get("kurasi")) or bool(d.get("dataset")),
            # "" = belum ditentukan, jadi ditebak dari bentuk yang ada.
            # Lihat set_jenis() untuk alasan kenapa ini setelan, bukan tebakan
            # saja.
            "jenis_anotasi": (d.get("jenis_anotasi") or "").strip().lower(),
            # Template skeleton disaring agar selalu konsisten (edge menunjuk
            # indeks titik yang ada, flip_idx panjangnya = jumlah titik, dst).
            "skeleton": _sah_skeleton(d.get("skeleton")),
            # Daftar kelas aksi disaring sama ketatnya (nama unik, target merge
            # ada di kelas, kelas negatif salah satu kelas yang ada).
            "aksi": _sah_aksi(d.get("aksi")),
            "kelas_awal": _sah_kelas_awal(d.get("kelas_awal")),
            "kelas_warna": _sah_warna_kelas(d.get("kelas_warna")),
            "warisan": False}


def baca_projek(ds: Path, uploads_root: Path) -> dict:
    """
    Berkas tugas sebuah projek, dengan pemilik yang diambil dari LETAKNYA.

    Ini yang harus dipakai rute, bukan baca() langsung. baca() menerima
    pemilik sebagai nilai cadangan, dan rute yang mengoperkan akun pemanggil
    ke situ membuat siapa pun yang menyentuh folder lebih dulu jadi pemiliknya.
    """
    from .projek import pemilik_dari

    return baca(ds, pemilik_dari(uploads_root, ds))


def _tanpa_perubahan(data: dict, hasil: dict) -> dict:
    """
    Kembalikan hasil TANPA menulis berkasnya.

    Ini bukan penghematan I/O. Projek yang belum pernah ditugaskan tidak punya
    berkas ini sama sekali, dan itulah yang membuatnya dibaca sebagai warisan:
    semua boleh menyunting, semua terhitung masuk dataset. Menulis berkas
    kosong pada projek seperti itu — misalnya saat membubarkan job yang tidak
    ada — mengubahnya jadi projek berdataset KOSONG, dan ekspornya terjun ke
    nol tanpa satu pun tindakan yang benar-benar mengubah sesuatu.

    Karena itu setiap operasi tulis harus memastikan ada yang berubah lebih
    dulu, dan berhenti di sini kalau tidak.
    """
    return hasil


def _tulis(ds: Path, data: dict) -> None:
    simpan = {k: v for k, v in data.items() if k != "warisan"}
    p = _p(ds)
    # Lapis kedua pembatalan, sama seperti tag._tulis. Tanda (mtime, ukuran)
    # saja TIDAK cukup untuk tulisan kita sendiri: granularitas mtime sistem
    # berkas bisa lebih kasar daripada jarak dua penulisan, dan dua tulisan
    # berurutan yang kebetulan berukuran sama akan bertanda IDENTIK. Tanpa
    # baris ini, tulis-lalu-baca bisa menyajikan keadaan sebelum tulisan.
    _lupakan_cache_baca(p)
    tmp = p.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps(simpan, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(p)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


# ============================================================
# HAK
# ============================================================

def boleh_lihat(data: dict, akun: str) -> bool:
    return akun == data["pemilik"] or akun in data["anggota"]


def boleh_kelola(data: dict, akun: str) -> bool:
    """Ganti nama, gabung, gandakan, buang, membagi tugas, DAN kelola anggota.

    Sengaja tetap PEMILIK saja, termasuk setelah peran Editor ada: Editor boleh
    mengunggah dan melabeli, tetapi mengelola projek dan anggotanya tetap hak
    pemilik. Satu pintu ini menjaga semua rute pengelolaan tetap owner-only
    tanpa perlu disentuh satu per satu.
    """
    return akun == data["pemilik"]


# ------------------------------------------------------------ peran & akses
#
# Model akses anggota (keputusan desain): PERAN + SCOPE adalah penentu utama
# siapa boleh apa. Papan "Bagi tugas" tetap ada sebagai alat pemilik, tetapi
# anggota sharing tidak wajib ditugaskan per-gambar lebih dulu untuk mulai
# melabeli — cukup perannya memberi hak itu.
#
#   Editor            : mengunggah media + melabeli SEMUA (tak mengelola)
#   Labeler menyeluruh: melabeli SEMUA (akses="semua"), tak mengunggah
#   Labeler spesifik  : melabeli hanya batch tertentu (akses="spesifik")
#
# Anggota LAMA (dibuat sebelum RBAC) tidak punya kolom `akses`. Mereka sengaja
# dibiarkan berperilaku seperti dulu: hak labelnya hanya gambar yang ditugaskan
# lewat papan. Jadi scope baru ini OPT-IN — hanya berlaku kalau pemilik memang
# menyetelnya lewat UI anggota.
PERAN_SAH = ("editor", "pelabel")
PERAN_BAWAAN = "pelabel"
AKSES_SAH = ("semua", "spesifik")
AKSES_BAWAAN = "semua"


def sah_peran(peran: str) -> str:
    p = str(peran or "").strip().lower()
    return p if p in PERAN_SAH else PERAN_BAWAAN


def sah_akses(akses: str) -> str:
    a = str(akses or "").strip().lower()
    return a if a in AKSES_SAH else AKSES_BAWAAN


def _bersih_batch(batch) -> list[str]:
    """Daftar nama batch yang rapi & unik, urut, untuk scope labeler spesifik."""
    if isinstance(batch, str):
        batch = batch.split(",")
    keluar, lihat = [], set()
    for b in batch or []:
        nama = " ".join(str(b or "").split())[:80]
        if nama and nama not in lihat:
            lihat.add(nama)
            keluar.append(nama)
    return sorted(keluar, key=str.lower)


def peran_anggota(data: dict, akun: str) -> str:
    """Peran seseorang di projek ini: 'pemilik', 'editor', 'pelabel', atau ''
    (bukan anggota). Pemilik selalu menang."""
    if akun == data["pemilik"]:
        return "pemilik"
    a = data["anggota"].get(akun)
    if not a:
        return ""
    return sah_peran(a.get("peran"))


def boleh_unggah(data: dict, akun: str) -> bool:
    """Siapa yang boleh menambah media ke projek: pemilik atau Editor.

    Labeler tidak pernah mengunggah — perannya melabeli yang sudah ada. Projek
    warisan (belum ada berkas tugas/anggota) tetap milik pemilik foldernya, dan
    hanya dia yang lolos di sini, sama seperti sebelum peran ada."""
    return akun == data["pemilik"] or peran_anggota(data, akun) == "editor"


def boleh_bagi(data: dict, akun: str) -> bool:
    """Siapa yang boleh MENGELOLA PEKERJAAN: membagi tugas, menugaskan ulang,
    membubarkan job, dan memasukkan gambar ke dataset borongan. Pemilik ATAU
    Editor — Editor memang mengurus alur kerja pelabelan, bukan cuma mengunggah,
    jadi setara boleh_unggah.

    Beda dari boleh_kelola (pemilik saja): mengurus ANGGOTA (undang/keluarkan/
    atur peran), mengganti nama/gabung/hapus projek, dan setelan projek (template
    keypoint, format anotasi) tetap hak pemilik — itu memengaruhi SEMUA orang,
    bukan cuma pembagian kerja."""
    return boleh_unggah(data, akun)


def pelabel_gambar(data: dict, kunci: str) -> str:
    """Siapa yang ditugaskan pada satu gambar. Kosong berarti belum ada.

    Untuk SATU gambar. Yang menanyakannya untuk seluruh isi projek harus
    memakai peta_pelabel(): fungsi ini menyisir setiap job, jadi memanggilnya
    di dalam perulangan atas puluhan ribu gambar berarti O(n x job x isi-job).
    """
    for t in data["tugas"].values():
        if kunci in (t.get("gambar") or []):
            return str(t.get("pelabel") or "")
    return ""


def peta_pelabel(data: dict) -> dict[str, str]:
    """{kunci gambar: pelabel} untuk SELURUH penugasan, disusun sekali.

    Terukur di prod pada darma/coca-cola (35.874 gambar): memanggil
    pelabel_gambar per gambar makan 2,54 detik tiap kali halaman dirender,
    sebab tiap panggilan menyisir daftar gambar tiap job dari awal. Disusun
    sekali begini, ongkosnya sekali lewat atas penugasan.

    Job yang lebih dulu menang, sama seperti pelabel_gambar yang berhenti di
    kecocokan pertama -- aturannya harus sama persis, sebab keduanya menjawab
    pertanyaan yang sama.
    """
    out: dict[str, str] = {}
    for t in data.get("tugas", {}).values():
        nm = str(t.get("pelabel") or "")
        for k in (t.get("gambar") or ()):
            if k not in out:
                out[k] = nm
    return out


def set_dataset(data: dict) -> set[str] | None:
    """Isi dataset sebagai HIMPUNAN, atau None kalau kurasinya belum mulai.

    `data["dataset"]` sebuah daftar, dan `kunci in daftar` di dalam perulangan
    atas seluruh isi projek adalah O(n kuadrat): terukur 3,26 detik untuk
    35.874 gambar pada daftar 28 ribu, dibayar tiap kali halaman dirender.
    None berarti "semuanya masuk", jawaban yang sama dengan di_dataset untuk
    projek yang kurasinya belum pernah dimulai.
    """
    if not data.get("kurasi"):
        return None
    return set(data.get("dataset") or ())


def boleh_labeli(data: dict, akun: str, kunci: str, batch: str = "") -> bool:
    """
    Siapa yang boleh MENYUNTING label satu gambar.

    Urutannya:
      - Pemilik & Editor: selalu boleh (bertanggung jawab / berhak penuh atas
        seluruh isi).
      - Labeler "menyeluruh" (akses="semua"): boleh semua gambar.
      - Labeler "spesifik" (akses="spesifik"): boleh kalau batch gambar ini ada
        di scope-nya — ATAU gambar ini memang ditugaskan ke dia lewat papan
        (penugasan eksplisit pemilik menang atas scope).
      - Anggota LAMA tanpa kolom `akses`: perilaku warisan — hanya gambar yang
        ditugaskan ke dia lewat papan.
      - Projek yang belum diorganisasi sama sekali: siapa pun yang bisa membuka
        boleh menyunting, persis seperti sebelum penugasan ada.

    `batch` = nama batch gambar ini (dari .tag.json), hanya dipakai untuk
    labeler spesifik. Pemanggil yang tidak menyediakannya (mis. pengecekan
    kasar) membuat scope spesifik jatuh ke penugasan papan saja.

    Anggota lain sengaja tidak boleh menimpa di luar haknya: dua orang yang
    menyunting gambar yang sama tanpa saling tahu berakhir dengan yang terakhir
    menimpa yang pertama.
    """
    if akun == data["pemilik"]:
        return True
    peran = peran_anggota(data, akun)
    if peran == "editor":
        return True
    # Projek yang belum diorganisasi sama sekali berperilaku seperti sebelum
    # penugasan ada: siapa pun yang bisa membukanya boleh menyuntingnya.
    if not data["tugas"] and not data["anggota"]:
        return True
    ditugaskan = pelabel_gambar(data, kunci) == akun
    if peran == "pelabel":
        akses = (data["anggota"].get(akun) or {}).get("akses")
        if akses == "semua":
            return True
        if akses == "spesifik":
            scope = (data["anggota"].get(akun) or {}).get("batch") or []
            return ditugaskan or (bool(batch) and batch in scope)
        # akses tak disetel (anggota lama): jatuh ke penugasan papan saja.
    return ditugaskan


def tata_contoh(ds: Path, titik: list, maks_berkas: int = 400) -> dict | None:
    """Tata letak keypoint contoh, diambil dari anotasi yang SUDAH ada.

    Dipakai "Drop semua" pada projek yang belum pernah menyimpan tata letak
    default. Cadangan lamanya menebar titik di sebuah ELIPS: pada projek
    lapangan basket hasilnya cincin bernomor yang tak menyerupai apa pun, dan
    tiap titik harus digeser dari nol. Terbukti di prod -- uji elips atas
    berkas yang dihasilkannya memberi r kuadrat rata-rata 1,003.

    Yang dikembalikan SATU instance nyata, bukan rata-rata. Me-median-kan
    banyak instance terlihat menggoda karena meredam derau, tetapi tiap gambar
    diambil dari sudut kamera yang berbeda: hasilnya campuran beberapa
    perspektif sekaligus, dan bentuknya berhenti menyerupai lapangan. Yang
    dipilih instance yang PALING DEKAT ke median -- median dipakai sebagai
    penilai, bukan sebagai jawaban.

    Dikembalikan juga `kotak`: letak khas instance itu di dalam GAMBAR, dalam
    pecahan lebar dan tinggi. Tanpa itu, tata letak sebagus apa pun tetap
    dijatuhkan di kotak 40% di tengah bingkai, padahal lapangan sungguhan
    hampir memenuhi gambar -- dan seluruhnya harus diperbesar manual.

    None kalau tak ada satu pun instance lengkap untuk dicontoh.
    """
    from . import tag as _tag                      # noqa: F401  (konsistensi impor)

    ds = Path(ds)
    nama = [str(t) for t in (titik or [])]
    if not nama:
        return None
    berkas = sorted(p for p in ds.glob("*.json") if not p.name.startswith("."))
    if not berkas:
        berkas = sorted(p for p in ds.glob("images/*.json")
                        if not p.name.startswith("."))
    # Disampel merata, bukan diambil dari depan: nama berkas sering berurut
    # per klip, dan 400 pertama bisa saja satu sudut kamera saja.
    if len(berkas) > maks_berkas:
        langkah = len(berkas) / maks_berkas
        berkas = [berkas[int(i * langkah)] for i in range(maks_berkas)]

    tata: list[list[list[float]]] = []
    kotak: list[list[float]] = []
    for p in berkas:
        try:
            isi = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        gw = float(isi.get("imageWidth") or 0) or None
        gh = float(isi.get("imageHeight") or 0) or None
        grup: dict = {}
        for sh in isi.get("shapes") or []:
            g = sh.get("group_id")
            if g is None:
                continue
            r = grup.setdefault(g, {"t": {}, "k": None})
            if sh.get("shape_type") == "point":
                r["t"][str(sh.get("label"))] = sh.get("points", [[0, 0]])[0]
            elif sh.get("shape_type") == "rectangle":
                r["k"] = sh.get("points")
        for r in grup.values():
            if r["k"] is None or len(r["t"]) != len(nama):
                continue
            if any(n not in r["t"] for n in nama):
                continue
            (x0, y0), (x1, y1) = r["k"]
            w, h = (x1 - x0) or 1, (y1 - y0) or 1
            tata.append([[min(1.0, max(0.0, (r["t"][n][0] - x0) / w)),
                          min(1.0, max(0.0, (r["t"][n][1] - y0) / h))]
                         for n in nama])
            if gw and gh:
                kotak.append([x0 / gw, y0 / gh, w / gw, h / gh])
    if not tata:
        return None

    med = [[statistics.median(t[i][a] for t in tata) for a in (0, 1)]
           for i in range(len(nama))]

    def simpangan(t):
        return sum(((t[i][0] - med[i][0]) ** 2
                    + (t[i][1] - med[i][1]) ** 2) ** 0.5 for i in range(len(nama)))

    pilih = min(range(len(tata)), key=lambda i: simpangan(tata[i]))
    # Kotaknya di-median-kan (bukan diambil dari instance terpilih): letak
    # lapangan di bingkai jauh lebih stabil antar gambar daripada bentuk
    # perspektifnya, jadi median di sini meredam derau tanpa merusak apa pun.
    if kotak:
        km = [statistics.median(k[a] for k in kotak) for a in range(4)]
    else:
        km = [0.3, 0.3, 0.4, 0.4]
    return {"tata": tata[pilih], "kotak": km, "dari": len(tata)}


def boleh_labeli_lepas(data: dict, akun: str) -> bool:
    """Boleh mengerjakan gambar yang BELUM ditugaskan ke siapa pun.

    Pemilik dan Editor jelas boleh. Yang sering terlewat: Labeler berakses
    "semua" juga boleh menurut boleh_labeli -- haknya memang berlaku untuk
    gambar apa pun di projek ini.

    Tanpa fungsi ini, antarmuka menggerbangi kolom "Belum ditugaskan" dengan
    boleh_bagi (pemilik/Editor saja), sehingga pemilik yang memberi seseorang
    peran "Labeler menyeluruh" mendapati orang itu login dan tidak menemukan
    satu gambar pun untuk dikerjakan: papan menyembunyikan kolomnya, halaman
    job hanya memuat yang sudah dibagi, dan kisi Dataset hanya memuat yang
    sudah dinyatakan masuk. Perannya ada, jalannya tidak.
    """
    if boleh_bagi(data, akun):
        return True
    if peran_anggota(data, akun) != "pelabel":
        return False
    return ((data["anggota"].get(akun) or {}).get("akses")) == "semua"


def buang_hasil_ai(ds: Path, items: list) -> dict:
    """Singkirkan hasil auto-label yang BELUM diverifikasi, bisa dikembalikan.

    Auto-label yang salah resep meninggalkan ratusan anotasi keliru sekaligus,
    dan membetulkannya satu per satu jauh lebih lama daripada menjalankannya
    ulang. Tanpa jalan ini, satu-satunya cara adalah membuka tiap gambar lalu
    menghapus bentuknya dengan tangan.

    DUA penjaga, dan keduanya diperiksa pada tiap berkas tepat sebelum
    disentuh:

      1. Hanya berkas yang masih bertanda `perlu_dicek`. Begitu manusia
         menyimpannya, tandanya hilang dan berkas itu bukan lagi hasil AI
         mentah melainkan pekerjaan orang.
      2. Hanya yang TIDAK menyimpan nama pelabel. Nama itu ditulis jalur
         simpan manusia, jadi keberadaannya berarti gambar ini pernah
         disentuh orang betapapun tandanya berbunyi.

    Berkasnya DIPINDAHKAN ke folder berawalan titik, bukan dihapus. Folder
    bertitik dilewati pemindai, jadi isinya tak muncul sebagai gambar baru,
    tetapi berkasnya tetap utuh dan bisa dikembalikan dengan satu perintah
    yang ditulis di CATATAN.txt di dalamnya.
    """
    import json
    import shutil
    from datetime import datetime

    cap = datetime.now().strftime("%Y%m%d-%H%M%S")
    tujuan = Path(ds) / f".ai-dibuang-{cap}"
    dibuang = bentuk = dilindungi = 0
    siap = False
    for it in items:
        lab = Path(it["img"]).with_suffix(".json")
        if not lab.is_file():
            continue
        try:
            d = json.loads(lab.read_text())
        except (OSError, ValueError):
            continue
        if not d.get("perlu_dicek"):
            continue
        if str(d.get("pelabel") or "").strip():
            dilindungi += 1
            continue
        if not siap:
            (tujuan / "isi").mkdir(parents=True, exist_ok=True)
            siap = True
        # Nama berkas bisa bertabrakan kalau gambar bernama sama ada di dua
        # subfolder; diberi awalan jalur relatifnya supaya tetap bisa
        # dikembalikan ke tempat asalnya.
        try:
            rel = lab.relative_to(ds)
        except ValueError:
            rel = Path(lab.name)
        sasaran = tujuan / "isi" / str(rel).replace("/", "__")
        bentuk += len(d.get("shapes") or [])
        try:
            shutil.move(str(lab), str(sasaran))
        except OSError:
            continue
        dibuang += 1

    if siap:
        (tujuan / "CATATAN.txt").write_text(
            f"Hasil auto-label yang dibuang pada {cap}.\n"
            f"{dibuang} berkas anotasi, {bentuk} bentuk.\n\n"
            "Semuanya masih bertanda perlu_dicek dan tak satu pun menyimpan\n"
            "nama pelabel, jadi tak ada pekerjaan manusia di dalamnya.\n\n"
            "Nama berkas di sini memakai '__' sebagai pengganti '/' dari jalur\n"
            "aslinya, supaya bisa dikembalikan ke tempat semula.\n",
            encoding="utf-8")
        log.info("buang hasil AI di %s: %s berkas, %s bentuk, %s dilindungi",
                 Path(ds).name, f"{dibuang:,}", f"{bentuk:,}", dilindungi)
    return {"dibuang": dibuang, "bentuk": bentuk, "dilindungi": dilindungi,
            "folder": tujuan.name if siap else ""}


def target_autolabel(items: list, data: dict, ds: Path, *,
                     tid: str | None = None, batch: str | None = None,
                     sasaran: str = "belum") -> list | None:
    """Gambar yang akan dikerjakan satu jalan auto-label. None = tugas asing.

    SATU pemilih, dipakai pekerjanya maupun pencacah di antarmuka. Kalau
    antarmuka menurunkan aturannya sendiri, angka yang dijanjikan di dialog
    dan gambar yang benar-benar dikerjakan boleh berbeda tanpa ada satu pun
    yang terlihat salah. Pemetaan sasaran -> saring tinggal di sini, bukan
    disalin di dua tempat.
    """
    sasaran = sasaran if sasaran in SASARAN else "belum"
    if batch is not None:
        return gambar_belum_batch(items, ds, batch, sasaran)
    return gambar_konteks_job(
        items, data, ds, tid,
        saring="belum" if sasaran == "belum"
        else ("ai" if sasaran == "dicek" else "semua"))


def cacah_autolabel(items: list, data: dict, ds: Path, akun: str, *,
                    tid: str | None = None,
                    batch: str | None = None) -> dict:
    """{sasaran: {"total": n, "boleh": m}} untuk KETIGA pilihan sekaligus.

    Ketiganya dihitung sekali jalan supaya dialog bisa mengganti angkanya
    saat pilihan "Kerjakan" diubah tanpa menunggu server lagi.

    `boleh` memisahkan gambar yang benar-benar boleh ditulis akun ini. Berkas
    tugas dan berkas tag dibaca SEKALI lalu dipakai ulang; tolak_tulis membaca
    keduanya pada setiap panggilan, dan pada projek 11 ribu gambar itu berarti
    22 ribu pembacaan berkas hanya untuk satu angka di kepala dialog.
    """
    from . import tag as _tag

    tdata = _tag.baca(ds)
    keluar: dict[str, dict] = {}
    for s in SASARAN:
        target = target_autolabel(items, data, ds, tid=tid, batch=batch,
                                  sasaran=s)
        if target is None:
            return {}
        boleh = 0
        for it in target:
            k = kunci_gambar(ds, it["img"])
            b = _tag.untuk(tdata, k).get("batch", "")
            if not alasan_tolak(data, akun, k, b):
                boleh += 1
        keluar[s] = {"total": len(target), "boleh": boleh}
    return keluar


def tolak_tulis(ds: Path, akun: str, gambar: Path) -> str:
    """
    Penjaga satu pintu untuk SEMUA jalur yang mengubah label sebuah gambar.

    Dipanggil dari rute simpan, tandai latar, dan batalkan latar. Menaruhnya di
    satu tempat bukan kerapian: kalau tiap rute memeriksa sendiri, satu rute
    baru yang lupa memeriksa membuat seluruh aturannya tidak berlaku, dan
    tidak ada yang terlihat salah sampai ada yang menimpa pekerjaan orang lain.

    Kunci gambarnya memakai aturan yang sama dengan berkas tag, supaya satu
    gambar tidak punya dua nama di dua berkas pendamping.

    Batch gambarnya ikut dibaca dari berkas tag dan diteruskan: labeler
    spesifik berhak atas batch yang masuk scope-nya, dan tanpa batch itu
    pengecekannya jatuh ke penugasan papan saja — menolak yang seharusnya boleh.
    """
    from . import tag as _tag

    kunci = kunci_gambar(ds, gambar)
    # Keduanya lewat jalur ber-cache: fungsi ini MEMBACA saja, dan ia
    # dipanggil per gambar di dalam perulangan. alasan_tolak() dan
    # boleh_labeli() sudah diperiksa tidak pernah mengubah isinya.
    batch = _tag.untuk(_tag.baca_cepat(ds), kunci).get("batch", "")
    return alasan_tolak(baca_cepat(ds), akun, kunci, batch)


def alasan_tolak(data: dict, akun: str, kunci: str, batch: str = "") -> str:
    """Pesan yang bisa dibaca, atau "" kalau boleh."""
    if boleh_labeli(data, akun, kunci, batch):
        return ""
    siapa = pelabel_gambar(data, kunci)
    if siapa:
        return (i18n.T(
            "gambar ini ditugaskan ke %(a1)s; hanya dia dan pemilik projek yang bisa "
            "menyuntingnya",
            a1=f'{siapa}'))
    return (i18n.T(
        "gambar ini belum ditugaskan ke akun ini; minta pemilik projek menugaskannya "
        "lebih dulu"))


# ============================================================
# DATASET
# ============================================================

def di_dataset(data: dict, kunci: str) -> bool:
    """
    Apakah satu gambar terhitung masuk dataset.

    Selama kurasinya belum dimulai, SELURUH isi projek adalah datasetnya —
    persis kelakuan aplikasi ini sebelum penugasan ada. Yang mengubahnya cuma
    satu tindakan: seseorang menekan "Tambahkan ke dataset" untuk pertama
    kalinya. Sejak saat itu, yang di dataset hanya yang disebutkan.

    Sengaja TIDAK bergantung pada ada atau tidaknya berkas tugas. Berkas itu
    lahir karena mengundang, membagi, atau menandai; tidak satu pun berarti
    "aku mulai memilih isi dataset".
    """
    return (not data["kurasi"]) or kunci in data["dataset"]


def saring_dataset(items: list, ds: Path, uploads_root: Path) -> tuple[list, dict]:
    """
    Hanya gambar yang sudah dinyatakan masuk dataset, beserta angkanya.

    Inilah yang membedakan "sudah dilabeli" dari "sudah selesai". Melabeli
    dilakukan berkali-kali sambil ragu; menyatakan masuk dataset sekali dan
    berakibat, dan yang berakibat itu justru di sini: splitting, versi, dan
    ekspor semuanya bekerja pada hasil saringan ini.

    Projek yang kurasinya belum pernah dimulai mengembalikan seluruhnya apa
    adanya — itu satu-satunya kelakuan yang masuk akal untuk folder dataset
    bersama, yang dibuka langsung dari path server dan tidak punya alur
    unggah, tugas, maupun dataset sama sekali.

    Projek di ruang kerja tidak pernah tinggal di keadaan itu: kurasinya
    dinyalakan saat aplikasi menyala atau saat gambar pertama masuk, mana yang
    lebih dulu.
    """
    from .tag import kunci_gambar

    data = baca_projek(ds, uploads_root)
    if not data["kurasi"]:
        return list(items), {"n_semua": len(items), "n_dataset": len(items),
                             "warisan": True}
    # Himpunan, bukan daftar: lihat set_dataset().
    punya = set_dataset(data) or set()
    dipakai = [it for it in items
               if kunci_gambar(ds, it["img"]) in punya]
    return dipakai, {"n_semua": len(items), "n_dataset": len(dipakai),
                     "warisan": False}


def sudah_dimasukkan(data: dict, kunci: str) -> bool:
    """
    Apakah gambar ini DISEBUT dalam daftar dataset, apa adanya.

    Berbeda dari di_dataset, dan bedanya penting. di_dataset menjawab "apakah
    ia ikut diekspor" — selama kurasinya belum dimulai, jawabannya ya untuk
    semuanya. Yang ini menjawab "apakah seseorang sudah menekan Tambahkan ke
    dataset untuknya", dan itu yang menggerakkan kolom ketiga di papan serta
    cap di halaman rincian job.

    Memakai di_dataset di sana membuat setiap job langsung tampak selesai pada
    projek yang belum pernah dikurasi, padahal belum ada yang dikerjakan.
    """
    return kunci in data["dataset"]


def set_dimasukkan(data: dict) -> set[str]:
    """Isi `data["dataset"]` sebagai HIMPUNAN, untuk dipakai di perulangan.

    `data["dataset"]` sebuah daftar, dan daftar itu bisa berisi puluhan ribu
    kunci: 28.478 di darma/coca-cola. `kunci in daftar` di dalam perulangan
    atas isi projek atau isi job karena itu O(n kuadrat), dan ia dibayar di
    jalur yang paling sering dilewati -- termasuk gambar_konteks_job, yang
    dipanggil tiap kali panah kiri/kanan ditekan di kanvas.

    Disusun sekali per permintaan oleh pemanggilnya, bukan di-cache global:
    `data` sendiri sudah dibaca sekali per permintaan, dan cache kedua yang
    harus dibatalkan sendiri hanya menambah cara baru untuk menjadi basi.
    """
    return set(data.get("dataset") or ())


def mulai_kurasi(ds: Path, pemilik: str = "") -> dict:
    """
    Nyatakan projek ini tunduk pada aturan dataset, tanpa memasukkan apa pun.

    Dipanggil dari setiap jalur yang menambah gambar, dan sekali untuk tiap
    projek lama saat aplikasi menyala. Yang dilakukannya cuma menyalakan
    penanda; daftar datasetnya dibiarkan apa adanya — biasanya kosong.

    Sengaja TIDAK membekukan gambar yang sudah dianotasi ke dalam dataset.
    Sempat begitu, dengan alasan menjaga ekspor projek lama tidak berubah, dan
    alasan itu salah: "sudah dianotasi" bukan "sudah dinyatakan masuk". Yang
    memutuskan sebuah gambar layak ikut ke dataset adalah orang, lewat
    Tambahkan ke dataset, dan sistem yang memutuskannya sendiri atas nama
    orang persis kebalikan dari yang diminta halaman ini.

    Yang membuatnya aman bukan pembekuan itu, melainkan tombol borongan di
    kolom "Belum ditugaskan": seluruh isi projek lama bisa dimasukkan dengan
    satu klik, dengan angkanya disebutkan lebih dulu, oleh pemiliknya.

    Idempoten: projek yang kurasinya sudah berjalan tidak disentuh sama sekali.
    """
    with _kunci:
        data = baca(ds, pemilik)
        if data["kurasi"]:
            return _tanpa_perubahan(data, {"dimulai": False,
                                           "total": len(data["dataset"])})
        data["pemilik"] = data["pemilik"] or pemilik
        data["kurasi"] = True
        _tulis(ds, data)
    log.info("kurasi dimulai di %s (%s gambar sudah di dataset)",
             Path(ds).name, len(data["dataset"]))
    return {"dimulai": True, "total": len(data["dataset"])}


def kurasi_projek_lama(uploads_root: Path) -> list[dict]:
    """
    Nyalakan kurasi pada setiap projek lama yang belum punya berkas tugas.

    Dijalankan sekali saat aplikasi menyala. Tanpa ini, projek yang tidak
    pernah diunggahi lagi tetap memakai aturan warisan selamanya: SELURUH
    isinya terhitung dataset, termasuk gambar yang belum dilabeli sama sekali,
    dan halaman Dataset dua projek bersebelahan berperilaku berbeda tanpa ada
    yang bisa menjelaskan kenapa.

    Hanya membuat berkas yang belum ada. Berkas yang sudah ada tidak pernah
    disentuh: isinya adalah keputusan yang sudah diambil orang.
    """
    akar = Path(uploads_root)
    if not akar.is_dir():
        return []
    hasil = []
    for ruang in sorted(p for p in akar.iterdir() if p.is_dir()):
        if ruang.name.startswith((".", "_")):
            continue
        for d in sorted(q for q in ruang.iterdir() if q.is_dir()):
            if d.name.startswith((".", "_")) or _p(d).is_file():
                continue
            try:
                mulai_kurasi(d, ruang.name)
            except OSError as e:
                log.warning("kurasi %s gagal: %s", d, e)
                continue
            hasil.append({"projek": f"{ruang.name}/{d.name}"})
    return hasil


def belum_ditugaskan_siap(data: dict, berlabel: set[str], semua: set[str],
                          batch: str | None = None,
                          batch_dari: dict[str, str] | None = None) -> list[str]:
    """
    Gambar yang sudah dianotasi tetapi tidak ditugaskan ke siapa pun.

    Dipakai tombol borongan di kolom "Belum ditugaskan". Aturannya dihitung di
    sini, bukan dikirim peramban sebagai daftar path: daftar yang datang dari
    luar bisa memuat gambar yang justru sedang dikerjakan orang lain, dan
    memasukkannya berarti menyatakan pekerjaan orang selesai tanpa ia tahu.

    `batch` None = SEMUA unggahan (tombol "Masukkan semua"); string = HANYA
    batch itu, termasuk "" untuk kelompok "Tanpa nama unggahan". Dulu dipakai
    `not batch` sehingga "" diperlakukan sama dengan None -> tombol kartu batch
    tanpa-nama justru memasukkan SELURUH batch. Dibedakan tegas sekarang, sama
    seperti keys_batch_hapus.
    """
    bd = batch_dari or {}
    ditugaskan = {k for t in data["tugas"].values() for k in (t.get("gambar") or [])}
    dimasukkan = set_dimasukkan(data)          # lihat set_dimasukkan()
    return sorted(k for k in semua
                  if k in berlabel and k not in ditugaskan
                  and k not in dimasukkan
                  and (batch is None or (bd.get(k) or "") == batch))


def keys_batch_belum(data: dict, semua: set[str], batch: str,
                     batch_dari: dict[str, str] | None = None) -> list[str]:
    """Kunci gambar satu BATCH yang masih "Belum ditugaskan": belum masuk job
    mana pun DAN belum masuk dataset.

    Dipakai tombol "Hapus batch" di papan — ia membuang kartu batch itu, jadi
    lingkupnya SAMA PERSIS dengan yang kartu tampilkan (b.n). Gambar batch yang
    sudah dibagi ke orang atau sudah masuk dataset TIDAK ikut: itu ada di kolom
    lain, bukan di kartu ini. Beda dari belum_ditugaskan_siap(): TIDAK menuntut
    sudah berlabel — yang masih mentah pun ikut, karena kartunya memang memuat
    keduanya.

    Lingkupnya dihitung di sini, bukan dari daftar path kiriman peramban: daftar
    dari luar bisa memuat gambar yang sedang dikerjakan orang lain."""
    bd = batch_dari or {}
    ditugaskan = {k for t in data["tugas"].values() for k in (t.get("gambar") or [])}
    dimasukkan = set_dimasukkan(data)          # lihat set_dimasukkan()
    return sorted(k for k in semua
                  if k not in ditugaskan
                  and k not in dimasukkan
                  and (bd.get(k) or "") == batch)


def keys_batch_hapus(data: dict, semua: set[str], batch: str,
                     batch_dari: dict[str, str] | None,
                     pemilik: str) -> tuple[list[str], int, int]:
    """Kunci satu BATCH yang pemilik BOLEH hapus total, + yang dilindungi.

    Beda dari keys_batch_belum (yang cuma yang murni belum ditugaskan): sistem
    kini otomatis menugaskan unggahan ke pemilik sendiri, sehingga batch baru pun
    langsung "ditugaskan" dan tak bisa dihapus. Jadi di sini yang ditugaskan ke
    PEMILIK SENDIRI ikut boleh dihapus (nanti dilepas dari jobnya dulu). Yang
    DILINDUNGI: ditugaskan ke labeler LAIN, atau sudah masuk dataset.

    Kembalikan (bisa_hapus, n_lindungi_orang_lain, n_lindungi_dataset)."""
    bd = batch_dari or {}
    bisa: list[str] = []
    lindungi_lain = 0
    lindungi_ds = 0
    dimasukkan = set_dimasukkan(data)          # lihat set_dimasukkan()
    for k in semua:
        if (bd.get(k) or "") != batch:
            continue
        if k in dimasukkan:
            lindungi_ds += 1
            continue
        pel = pelabel_gambar(data, k)          # "" = belum ditugaskan
        if not pel or pel == pemilik:
            bisa.append(k)
        else:
            lindungi_lain += 1
    return sorted(bisa), lindungi_lain, lindungi_ds


def lepas_dari_job_pemilik(ds: Path, pemilik: str, kunci_lepas) -> int:
    """Lepas sekumpulan gambar dari job milik PEMILIK (pelabel==pemilik) supaya
    bisa dihapus; job yang jadi kosong ikut dibuang. Job labeler lain tak
    disentuh. Kembalikan jumlah gambar yang dilepas."""
    lepas = set(kunci_lepas)
    if not lepas:
        return 0
    n = 0
    with _kunci:
        data = baca(ds, pemilik)
        for tid, t in list(data["tugas"].items()):
            if str(t.get("pelabel") or "") != pemilik:
                continue
            g = t.get("gambar") or []
            sisa = [k for k in g if k not in lepas]
            n += len(g) - len(sisa)
            if sisa:
                t["gambar"] = sisa
            else:
                data["tugas"].pop(tid, None)   # job kosong -> buang
        _tulis(ds, data)
    return n


def masukkan(ds: Path, kunci_daftar: list[str], pemilik: str = "") -> dict:
    """Nyatakan sekumpulan gambar masuk dataset."""
    with _kunci:
        data = baca(ds, pemilik)
        ada = set(data["dataset"])
        baru = [k for k in kunci_daftar if k not in ada]
        if not baru and data["kurasi"]:
            return _tanpa_perubahan(data, {"ditambah": 0,
                                           "total": len(data["dataset"])})
        # Menyalakan kurasi adalah keputusan besar: sejak ini, gambar yang
        # tidak disebutkan TIDAK ikut diekspor. Karena itu hanya di sini.
        data["kurasi"] = True
        data["dataset"] = data["dataset"] + baru
        # Cap waktu per gambar baru, dipakai kartu kolom Dataset untuk
        # menampilkan kapan unggahan itu masuk. Hanya untuk yang BARU; yang
        # sudah ada mempertahankan waktunya, jadi memasukkan ulang tak menggeser
        # tanggalnya.
        kini = datetime.now().strftime("%Y-%m-%d %H:%M")
        wkt = dict(data.get("dataset_waktu") or {})
        for k in baru:
            wkt.setdefault(k, kini)
        data["dataset_waktu"] = wkt
        _tulis(ds, data)
    log.info("%s gambar masuk dataset di %s", len(baru), Path(ds).name)
    return {"ditambah": len(baru), "total": len(data["dataset"])}


def gambar_konteks_job(items: list[dict], data: dict, ds: Path, tid: str, *,
                       saring: str = "semua", dsf: str = "semua",
                       cari: str = "", urut: str = "nama",
                       kelas=(), latar: bool = False,
                       tag=(), batch: str = "", flag=()) -> list[dict] | None:
    """Item gambar TERURUT untuk satu konteks job + filter — sama persis
    dengan yang ditampilkan halaman rincian job (routers/tugas.halaman_job).

    Dipakai kanvas supaya panah kiri/kanan hanya menyusuri gambar penugasan ini
    yang cocok filter yang dibuka (mis. "belum dianotasi"), bukan seluruh folder
    projek. `None` kalau tid tak dikenal — pemanggil lalu memakai daftar penuh.

    Aturan saringnya WAJIB tetap sama dengan router: kalau salah satu berubah,
    subset kanvas dan grid job jadi berbeda diam-diam. test_konteks_kanvas
    menjaganya tetap sinkron.
    """
    from . import scanner
    from . import tag as _tag
    job = (data.get("tugas") or {}).get(tid)
    if job is None:
        return None
    punya = set(job.get("gambar") or [])
    kpset = set(kelas)
    tgset = {str(t) for t in tag if t}
    flset = {str(t) for t in flag if t}
    batch = str(batch or "")
    # Berkas tag dibaca SEKALI, dan hanya kalau saringannya dipakai: pada job
    # 11 ribu gambar membacanya untuk pertanyaan yang tak ditanyakan cuma
    # menambah kerja ke tiap panah kiri/kanan.
    tdata = _tag.baca_cepat(ds) if (tgset or batch) else None
    # Himpunan, disusun sekali. Lihat set_dimasukkan(): fungsi ini dipanggil
    # tiap kali panah kiri/kanan ditekan, dan `kunci in daftar` di dalam
    # perulangan atas isi job adalah O(n kuadrat).
    dimasukkan = set_dimasukkan(data) if dsf in ("di", "belum") else None
    keluar = []
    for it in items:
        k = _tag.kunci_gambar(ds, it["img"])
        if k not in punya:
            continue
        if tdata is not None:
            ket = _tag.untuk(tdata, k)
            # "Punya SALAH SATU tag", aturan yang sama dengan kisi Dataset:
            # "darmi atau paper-cup" adalah satu pertanyaan, dan menuntut
            # keduanya sekaligus hampir tidak pernah yang dimaksud.
            if tgset and not (tgset & set(ket["tag"])):
                continue
            if batch and ket["batch"] != batch:
                continue
        # Flag tingkat gambar ikut ke item hasil pindai, jadi menyaringnya
        # tak perlu membuka berkas apa pun di sini.
        if flset and not (flset & set(it.get("flag") or ())):
            continue
        sev = scanner.severity(it)
        berlabel = sev != "stop"           # latar TERMASUK sudah dianotasi
        if saring == "belum" and berlabel:
            continue
        # Lingkup sasaran auto-label dipetakan ke saringan yang sudah ada:
        # "ai" = gambar kosong ATAU hasil AI yang belum diverifikasi, yaitu
        # yang boleh ditambahi oleh jalan auto-label berikutnya.
        if saring == "ai" and berlabel and not it.get("perlu_dicek"):
            continue
        if saring == "sudah" and not berlabel:
            continue
        # "dicek" = sudah ADA anotasi tapi hasil auto-label yang belum
        # diverifikasi manusia. `perlu_dicek` sudah ada di item dari scan (gratis,
        # ikut cache) -> tak perlu baca .json lagi di sini.
        if saring == "dicek" and (not berlabel or not it.get("perlu_dicek")):
            continue
        # "verif" = sudah ada anotasi DAN sudah dilewati manusia. Dulu tak ada
        # saringan ini sama sekali: "sudah" mencampur hasil AI mentah dengan
        # yang benar-benar sudah diperiksa orang, sehingga tidak ada satu pun
        # cara melihat berapa yang betul-betul selesai diverifikasi.
        if saring == "verif" and (not berlabel or it.get("perlu_dicek")):
            continue
        if dsf == "di" and k not in dimasukkan:
            continue
        if dsf == "belum" and k in dimasukkan:
            continue
        if kpset or latar:
            kls = {str(s["label"]) for s in it["shapes"]}
            if not ((latar and sev == "bg") or (kpset & kls)):
                continue
        keluar.append(it)
    # Cari nama berkas dan urutan, aturan yang SAMA dengan rute job. Tanpa
    # keduanya, panah kiri/kanan kanvas menyusuri subset yang urutannya berbeda
    # dari yang dilihat orang di kisi: "berikutnya" melompat ke gambar yang
    # tidak bertetangga di layar.
    if cari:
        pola = cari.lower()
        keluar = [x for x in keluar if pola in x["img"].name.lower()]
    from . import konteks_kisi
    return konteks_kisi.urutkan(keluar, urut if urut in konteks_kisi.URUT
                                else konteks_kisi.URUT_BAWAAN)


# Gambar mana yang boleh disentuh auto-label.
#   "belum"  -- belum beranotasi sama sekali (perilaku lama, paling aman)
#   "dicek"  -- itu DITAMBAH hasil AI yang belum diverifikasi manusia
#   "semua"  -- itu DITAMBAH yang sudah diverifikasi manusia
SASARAN = ("belum", "dicek", "semua")


def _boleh_sasaran(it: dict, sasaran: str) -> bool:
    """Apakah gambar ini boleh jadi sasaran auto-label untuk lingkup `sasaran`.

    Aturan lama cuma satu: gambar yang belum beranotasi. Itu membuat jalan
    KEDUA mustahil -- sesudah jalan pertama, seluruh gambar batch sudah punya
    bentuk, jadi menjalankan auto-label lagi (mis. untuk menambah kotak logo
    sesudah mask produk) menemukan nol sasaran.

    "dicek" membuka gambar yang isinya masih murni hasil AI. Kerja manusia
    tetap tak tersentuh, karena menyimpan manual membersihkan tanda itu.
    """
    from . import scanner

    kosong = scanner.severity(it) == "stop"
    if sasaran == "belum" or kosong:
        return kosong
    if sasaran == "dicek":
        return bool(it.get("perlu_dicek"))
    return sasaran == "semua"


def gambar_belum_batch(items: list, ds: Path, batch: str,
                       sasaran: str = "belum") -> list:
    """Gambar BELUM teranotasi (severity 'stop') milik satu unggahan/batch.

    Sepasang dengan gambar_konteks_job: keduanya pemilih LINGKUP, dan tinggal
    di modul yang sama supaya setiap jalur auto-label (zero-shot, gabungan,
    pre-label model terlatih) memakai aturan yang sama persis. Sebelumnya ia
    privat di autolabel_zero, sehingga jalur pre-label -- satu-satunya yang
    bisa projek pose -- tak punya cara memakai lingkup batch sama sekali.

    Batch gambar disimpan di .tag.json (lihat services/tag.py), bukan di item
    scanner, jadi dicocokkan lewat kunci gambar. batch '' = unggahan tanpa nama.
    Hak tulis per gambar tetap dijaga pemanggil (tolak_tulis).
    """
    from . import scanner
    from . import tag as _tag
    tdata = _tag.baca(ds)
    batch = str(batch or "")
    sasaran = sasaran if sasaran in SASARAN else "belum"
    out = []
    for it in items:
        if not _boleh_sasaran(it, sasaran):
            continue
        k = _tag.kunci_gambar(ds, it["img"])
        if str(_tag.untuk(tdata, k).get("batch") or "") == batch:
            out.append(it)
    out.sort(key=lambda x: x["img"].name)
    return out


JENIS_ANOTASI = ("poligon", "kotak", "kerangka")

# Batas jumlah keypoint satu template — jauh di atas kebutuhan nyata (COCO
# orang = 17, wajah/tangan ~21, lapangan court ~33), cuma penjaga dari data
# rusak/ekstrem. Jumlah & nama keypoint SELALU ditentukan per projek, bukan
# tetap: tiap objek (botol, kaleng, lapangan, orang) punya kerangkanya sendiri.
MAKS_KEYPOINT = 200


# Jarak maksimum sebuah titik boleh meleset dari posisi cerminnya supaya masih
# disebut pasangan, sebagai pecahan LEBAR susunan. Diukur pada court-badminton:
# pasangan sungguhannya meleset paling jauh 0,0007 dari lebar 0,80 (0,09%),
# jadi 2% lapang tetapi tetap jauh di bawah jarak antar titik terdekat di
# situ. Dipakai flip_dari_tata.
TOLERANSI_CERMIN = 0.02


def flip_dari_tata(tata: list) -> list:
    """
    Pasangan cermin kiri-kanan (flip_idx), DITURUNKAN dari susunan kanonik.

    Tiap template pose sudah menyimpan `tata`, susunan acuan objeknya dalam
    koordinat relatif. Kalau susunan itu simetri kiri-kanan, pasangan
    cerminnya sudah tertulis di sana dan tak perlu diketik ulang per projek:
    cerminkan tiap titik terhadap sumbu tengah susunannya sendiri, lalu cari
    titik yang menempati posisi itu.

    Sumbu diambil dari (min x + maks x) / 2, BUKAN dipatok 0,5. Susunan tak
    harus terpusat di kanvas; pada court-badminton sumbunya 0,48354 sementara
    0,5 akan meleset satu kolom penuh.

    Hasilnya hanya dipakai kalau ia benar-benar pemetaan cermin: tiap titik
    punya padanan dalam toleransi, pemetaannya permutasi (tak ada dua titik
    berebut satu slot), DAN involusi. Kalau salah satu gagal -> [] (objeknya
    dianggap tak simetri). Lebih baik tak ada pasangan, yang berarti flip
    dimatikan, daripada pasangan yang salah -- pasangan yang salah melatih
    kiri sebagai kanan tanpa satu pun tanda.

    Ini tidak menghapus pilihan siapa pun: kalau template sudah punya
    flip_idx, yang tersimpan itulah yang dipakai. Dan yang menentukan flip
    dipakai atau tidak tetap saklar Flip horizontal di resep versi, bukan ada
    atau tidaknya pasangan ini.
    """
    K = len(tata)
    if K < 2:
        return []
    xs = [p[0] for p in tata]
    lebar = max(xs) - min(xs)
    if lebar <= 0:
        return []
    sumbu = (min(xs) + max(xs)) / 2
    batas = TOLERANSI_CERMIN * lebar
    flip = []
    for x, y in tata:
        mx = 2 * sumbu - x
        j, jarak = min(
            ((k, ((tata[k][0] - mx) ** 2 + (tata[k][1] - y) ** 2) ** 0.5)
             for k in range(K)), key=lambda kd: kd[1])
        if jarak > batas:
            return []                       # satu titik tanpa padanan -> batal
        flip.append(j)
    if sorted(flip) != list(range(K)):      # harus permutasi
        return []
    if any(flip[flip[i]] != i for i in range(K)):
        return []
    return flip


def _sah_skeleton(raw) -> dict:
    """Template skeleton yang rapi & aman, dari data mentah .tugas.json.

    Tak pernah melempar: apa pun yang rusak disederhanakan, tak dibuang mentah.
    Dijaga konsisten sendiri — edge hanya menunjuk indeks titik yang ADA, dan
    flip_idx hanya sah kalau panjangnya persis = jumlah titik dengan nilai di
    dalam rentang; kalau tidak, flip_idx dikosongkan (artinya identitas / tanpa
    tukar kiri-kanan saat flip horizontal).

    Bentuknya: {kelas, titik:[nama...], edge:[[i,j]...], flip_idx:[...], warna:[...]}.
    """
    kosong = {"kelas": "", "titik": [], "edge": [], "flip_idx": [], "warna": []}
    if not isinstance(raw, dict):
        return kosong
    # Setiap bidang HARUS list; apa pun selain itu (string, angka, null)
    # diperlakukan kosong — iterasi string diam-diam akan memecah per huruf.
    def _list(x):
        return x if isinstance(x, list) else []
    titik, lihat = [], set()
    for t in _list(raw.get("titik"))[:MAKS_KEYPOINT]:
        nama = " ".join(str(t or "").split())[:40]
        # Nama keypoint harus unik: ia yang memetakan titik ke slot YOLO-pose.
        if nama and nama not in lihat:
            lihat.add(nama)
            titik.append(nama)
    K = len(titik)
    edge = []
    for e in _list(raw.get("edge")):
        try:
            i, j = int(e[0]), int(e[1])
        except (TypeError, ValueError, IndexError):
            continue
        if 0 <= i < K and 0 <= j < K and i != j \
                and [i, j] not in edge and [j, i] not in edge:
            edge.append([i, j])
    try:
        flip = [int(x) for x in _list(raw.get("flip_idx"))]
    except (TypeError, ValueError):
        flip = []
    # flip_idx WAJIB involusi (flip[flip[i]]==i): pemetaan cermin yang bukan
    # involusi (mis. [1,1] atau siklus [1,2,0]) menukar identitas keypoint
    # dengan salah saat flip horizontal -> melatih kiri sebagai kanan tanpa
    # tanda. Yang tak memenuhi dikosongkan (identitas = tanpa tukar).
    if (len(flip) != K or any(not (0 <= x < K) for x in flip)
            or any(flip[flip[i]] != i for i in range(len(flip)))):
        flip = []
    # Warna per keypoint (opsional); dipotong/diisi agar sepanjang titik.
    warna = [str(c)[:9] for c in _list(raw.get("warna"))][:K]
    # Tata letak default (relatif 0..1) untuk "drop-whole": jatuhkan semua K
    # titik sekaligus, lalu labeler menyesuaikan. Hanya sah kalau lengkap K
    # pasangan [x,y] di [0,1]; kalau tidak, dikosongkan (nanti dipola otomatis).
    tata = []
    raw_tata = _list(raw.get("tata"))
    if len(raw_tata) == K:
        ok = True
        for t in raw_tata:
            try:
                x, y = float(t[0]), float(t[1])
            except (TypeError, ValueError, IndexError):
                ok = False
                break
            tata.append([min(1.0, max(0.0, x)), min(1.0, max(0.0, y))])
        if not ok:
            tata = []
    # Pasangan cermin diturunkan dari susunannya kalau template belum punya.
    # Di sinilah tempatnya, bukan hanya saat menyimpan: _sah_skeleton dilewati
    # SETIAP pembacaan .tugas.json, jadi projek pose yang sudah ada ikut
    # mendapatkannya tanpa harus dibuka dan disimpan ulang satu per satu.
    # court-badminton (30 titik) mendapat pasangan yang benar dari sini;
    # sebelumnya kosong, dan jalur build mencerminkan gambarnya tanpa menukar
    # nomor titiknya.
    if not flip and tata:
        flip = flip_dari_tata(tata)
    kelas = " ".join(str(raw.get("kelas") or "").split())[:80]
    return {"kelas": kelas, "titik": titik, "edge": edge,
            "flip_idx": flip, "warna": warna, "tata": tata}


def skeleton_aktif(data: dict) -> bool:
    """Projek ini projek keypoint: punya template skeleton berisi titik."""
    sk = data.get("skeleton") or {}
    return bool(sk.get("titik"))


def _relabel_anotasi(ds: Path, peta: dict[str, str]) -> int:
    """Ganti nama titik pada anotasi labelme (.json) yang SUDAH tersimpan.

    Frame yang masih ekspor YOLO (.txt) menyimpan keypoint secara POSISIONAL —
    namanya diberi template saat dibaca, jadi mengganti nama di template sudah
    cukup. Tapi frame yang pernah disunting disimpan sebagai .json dengan label
    titik tertulis apa adanya; tanpa ini, ganti-nama slot membuat label lama di
    situ tak lagi cocok template dan rangkanya putus di frame-frame itu.

    `peta` = {nama_lama: nama_baru}. Hanya bentuk `point` yang labelnya ada di
    peta yang disentuh (kotak kelas "court" dkk tak tersentuh). Mengembalikan
    jumlah berkas yang berubah.
    """
    from . import scanner
    from .annotations import tulis_aman

    n = 0
    for jp in scanner.anotasi_json(ds):
        try:
            d = json.loads(jp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or not isinstance(d.get("shapes"), list):
            continue
        ubah = False
        for s in d["shapes"]:
            if (isinstance(s, dict) and s.get("shape_type") == "point"
                    and s.get("label") in peta):
                s["label"] = peta[s["label"]]
                ubah = True
        if ubah:
            try:
                tulis_aman(jp, json.dumps(d, ensure_ascii=False))
                n += 1
            except OSError as e:                      # noqa: BLE001
                log.warning("re-label %s gagal: %s", jp.name, e)
    if n:
        log.info("re-label %d berkas anotasi di %s mengikuti ganti nama slot",
                 n, Path(ds).name)
    return n


def set_skeleton(ds: Path, template, pemilik: str = "") -> dict:
    """
    Tetapkan template skeleton projek: nama keypoint, edge, flip_idx (per projek).

    Jumlah & posisi keypoint berbeda tiap projek — inilah tempat owner
    mendefinisikannya sekali, lalu dipakai ulang untuk tiap objek di tiap
    gambar. Template disaring lewat _sah_skeleton sebelum disimpan.
    """
    bersih = _sah_skeleton(template)
    with _kunci:
        data = baca(ds, pemilik)
        # Nama slot LAMA, untuk mendeteksi ganti-nama (K sama, nama beda) supaya
        # anotasi .json yang sudah ada ikut diganti namanya — lihat _relabel.
        lama = list((data.get("skeleton") or {}).get("titik") or [])
        data["pemilik"] = data["pemilik"] or pemilik
        data["skeleton"] = bersih
        # Jenis anotasi diselaraskan: punya titik -> projek kerangka; template
        # dikosongkan -> lepas dari kerangka (kembali ke tebakan otomatis),
        # tapi jangan menimpa kalau owner sudah memilih poligon/kotak.
        if bersih["titik"]:
            data["jenis_anotasi"] = "kerangka"
        elif data.get("jenis_anotasi") == "kerangka":
            data["jenis_anotasi"] = ""
        _tulis(ds, data)
    # Ganti-nama slot (jumlah sama, posisi sama, nama beda): rawat anotasi .json
    # yang sudah tersimpan supaya tak putus. Di luar _kunci — ini I/O berkas
    # anotasi, bukan .tugas.json, dan frame YOLO (.txt) tak perlu disentuh.
    baru = bersih["titik"]
    if lama and len(lama) == len(baru):
        peta = {a: b for a, b in zip(lama, baru) if a != b}
        if peta:
            _relabel_anotasi(ds, peta)
    log.info("skeleton %s: %d titik, %d edge, flip_idx %s", Path(ds).name,
             len(bersih["titik"]), len(bersih["edge"]),
             "ada" if bersih["flip_idx"] else "identitas")
    return {"ok": True, "skeleton": bersih}


# ============================================================
# IMPOR YOLO-POSE  (auto-buat template dari ekspor Roboflow)
# ============================================================

# Warna keluarga cermin untuk template pose hasil impor. Diturunkan dari
# flip_idx, bukan disetel tangan: tiap pasangan involusi (i<j) -> i KIRI (merah),
# j KANAN (teal); titik yang memetakan ke dirinya sendiri (garis tengah/atas/
# bawah court) -> TENGAH (kuning). Ini yang mereproduksi skeleton kiri-merah/
# kanan-teal/tengah-kuning Roboflow otomatis, tanpa satu pun input manual.
WARNA_KIRI = "#ef4444"
WARNA_KANAN = "#14b8a6"
WARNA_TENGAH = "#eab308"

# Preset COCO-17 (pose orang standar COCO/Ultralytics). Dipakai saat impor K=17:
# nama baku + rangka (edge) + flip_idx cermin kiri-kanan, 0-indexed. Urutan slot
# = urutan baku COCO, jadi cocok dengan dataset pose orang mana pun.
_COCO17_NAMA = [
    "nose", "left_eye", "right_eye", "left_ear", "right_ear",
    "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
    "left_wrist", "right_wrist", "left_hip", "right_hip",
    "left_knee", "right_knee", "left_ankle", "right_ankle",
]
_COCO17_FLIP = [0, 2, 1, 4, 3, 6, 5, 8, 7, 10, 9, 12, 11, 14, 13, 16, 15]
_COCO17_EDGE = [
    [15, 13], [13, 11], [16, 14], [14, 12], [11, 12], [5, 11], [6, 12],
    [5, 6], [5, 7], [6, 8], [7, 9], [8, 10], [1, 2], [0, 1], [0, 2],
    [1, 3], [2, 4], [3, 5], [4, 6],
]

# Preset lapangan basket Roboflow (K=33, project basketball-court-detection-2).
# data.yaml pose-nya mengapalkan kpt_shape+flip_idx+nama keypoint, TAPI tidak
# rangka (edge) maupun pose acuan — jadi "drop semua" tanpa ini jatuh ke median
# perspektif yang kusut. Rangka + tata kanonik di sini diturunkan dari
# lable_court.jpg (top-down) dan diverifikasi di tiga arena nyata. Slot 0-32 =
# nomor Roboflow terurut; edge menunjuk indeks slot; tata relatif 0..1 (court
# top-down penuh). Dipakai saat impor yang flip-nya ATAU nama keypoint-nya cocok.
_COURT33_NAMA = ["1", "2", "4", "5", "7", "8", "9", "10", "11", "12", "13",
                 "14", "15", "16", "17", "19", "21", "23", "25", "26", "27",
                 "28", "29", "30", "31", "32", "33", "34", "35", "37", "38",
                 "40", "41"]
_COURT33_FLIP = [27, 28, 29, 30, 31, 32, 26, 24, 25, 21, 22, 23, 18, 19, 20,
                 15, 16, 17, 12, 13, 14, 9, 10, 11, 7, 8, 6, 0, 1, 2, 3, 4, 5]
_COURT33_EDGE = [
    [0, 12], [12, 15], [15, 18], [18, 27], [5, 14], [14, 17], [17, 20],
    [20, 32], [0, 1], [1, 2], [2, 3], [3, 4], [4, 5], [27, 28], [28, 29],
    [29, 30], [30, 31], [31, 32], [15, 16], [16, 17], [1, 7], [7, 13],
    [13, 8], [8, 4], [28, 24], [24, 19], [19, 25], [25, 31], [2, 9], [9, 10],
    [10, 11], [11, 3], [29, 21], [21, 22], [22, 23], [23, 30],
]
_COURT33_TATA = [
    [0.03, 0.09], [0.03, 0.15], [0.03, 0.37], [0.03, 0.63], [0.03, 0.85],
    [0.03, 0.91], [0.07, 0.5], [0.12, 0.15], [0.12, 0.85], [0.21, 0.37],
    [0.21, 0.5], [0.21, 0.63], [0.33, 0.09], [0.3, 0.5], [0.33, 0.91],
    [0.5, 0.09], [0.5, 0.5], [0.5, 0.91], [0.67, 0.09], [0.7, 0.5],
    [0.67, 0.91], [0.79, 0.37], [0.79, 0.5], [0.79, 0.63], [0.88, 0.15],
    [0.88, 0.85], [0.93, 0.5], [0.97, 0.09], [0.97, 0.15], [0.97, 0.37],
    [0.97, 0.63], [0.97, 0.85], [0.97, 0.91],
]


def _warna_cermin(K: int, flip: list) -> list:
    """Warna per keypoint dari keluarga cermin flip_idx (lihat di atas)."""
    if K <= 0:
        return []
    # Tanpa info cermin yang sah (flip kosong / salah panjang) semua jadi tengah:
    # tak ada dasar untuk membedakan kiri dari kanan.
    if not (isinstance(flip, list) and len(flip) == K):
        return [WARNA_TENGAH] * K
    warna = [WARNA_TENGAH] * K
    for i in range(K):
        j = flip[i]
        if not (isinstance(j, int) and 0 <= j < K):
            continue
        # Hanya sisi KECIL pasangan yang mewarnai keduanya; sisi besar (j<i) dan
        # titik swa-peta (j==i) dibiarkan — yang terakhir tetap tengah.
        if i < j:
            warna[i] = WARNA_KIRI
            warna[j] = WARNA_KANAN
    return warna


def template_dari_pose(spec: dict) -> dict:
    """
    Bangun template skeleton dari spek pose data.yaml (scanner.baca_pose_template).

    Nama keypoint = nomor slot 1-based berpad nol ("01".."33"): data.yaml pose
    Roboflow TAK membawa nama keypoint (cuma kpt_shape+flip_idx), jadi nama asli
    tak bisa dipulihkan saat impor murni-YOLO — owner menggantinya belakangan di
    editor #dlg-skel kalau perlu. kelas dari names[0] data.yaml (atau "objek"),
    flip dari berkas (divalidasi ulang sebagai involusi oleh _sah_skeleton),
    warna dari keluarga cermin flip_idx, edge kosong (court Roboflow tak
    mengapalkannya), tata diisi kemudian dari label terimpor (buat_skeleton_dari_pose).

    Dibangun untuk lolos _sah_skeleton apa adanya: ia tetap pintu tunggalnya,
    jadi template ini tak bisa dibedakan dari yang dibuat tangan dan sepenuhnya
    bisa disunting di editor yang sama.
    """
    from . import scanner

    spec = spec if isinstance(spec, dict) else {}
    try:
        K = int(spec.get("K") or 0)
    except (TypeError, ValueError):
        K = 0
    names = spec.get("names") if isinstance(spec.get("names"), dict) else {}
    kelas = " ".join(str(names.get(0) or "").split()) or "objek"
    flip = spec.get("flip_idx") or []
    try:
        flip = ([int(x) for x in flip]
                if isinstance(flip, list) and len(flip) == K else [])
    except (TypeError, ValueError):
        flip = []
    # Nama keypoint dari data.yaml, kalau disediakan: ekspor pose Roboflow court
    # menaruh nama keypoint SESUDAH nama kelas (nc=K+1, names[0]=kelas,
    # names[1..K]=nama keypoint). Dipakai untuk MENGENALI court.
    nama_kp = []
    if len(names) >= K + 1:
        kp = [str(names.get(i + 1) or "").strip() for i in range(K)]
        if all(kp):
            nama_kp = kp

    # Lapangan basket Roboflow (K=33), dikenali dari flip_idx khasnya ATAU nama
    # keypoint-nya ('1','2','4',..'41'). data.yaml-nya tak mengapalkan rangka
    # maupun pose acuan, jadi dipasok dari preset: 36 edge + tata kanonik yang
    # sudah diverifikasi, supaya "drop semua" langsung berbentuk court, bukan
    # median perspektif yang kusut. Nama slot DIKUNCI ke _COURT33_NAMA supaya
    # indeks edge/tata selalu sejajar, berapa pun urutan nama di berkas.
    if K == 33 and (flip == list(_COURT33_FLIP) or nama_kp == list(_COURT33_NAMA)):
        titik = list(_COURT33_NAMA)
        edge = [e[:] for e in _COURT33_EDGE]
        tata = [t[:] for t in _COURT33_TATA]
        if not flip:
            flip = list(_COURT33_FLIP)
    # K=17 hampir pasti pose orang COCO (standar Ultralytics/COCO) — diberi nama,
    # rangka (edge), dan flip_idx yang benar otomatis, bukan slot "01".."17"
    # tanpa rangka. data.yaml YOLO tetap tak membawa nama, tapi K=17 cukup kuat
    # menebak COCO; owner bebas mengubah di #dlg-skel. flip dari berkas tetap
    # diutamakan (otoritatif); COCO dipakai hanya kalau berkas tak menyediakannya.
    elif K == 17:
        titik = list(_COCO17_NAMA)
        edge = [e[:] for e in _COCO17_EDGE]
        if not flip:
            flip = list(_COCO17_FLIP)
        tata = []
    else:
        titik = scanner.nama_slot_keypoint(K)
        edge = []
        tata = []
    return {"kelas": kelas, "titik": titik, "edge": edge,
            "flip_idx": flip, "warna": _warna_cermin(K, flip), "tata": tata}


def _tata_dari_pose(items: list, titik: list) -> list:
    """
    Tata letak default (relatif 0..1 per slot) dari instance pose terimpor.

    data.yaml pose tak membawa pose acuan, jadi "Drop semua" tanpa ini
    menjatuhkan lingkaran yang tak berarti. Di sini tiap titik v>=1 dinormalkan
    ke bbox instance-nya SENDIRI, lalu diambil MEDIAN per slot atas semua instance
    (tahan terhadap satu-dua anotasi meleset). Slot yang tak pernah terlihat
    jatuh ke instance pertama yang punya, lalu [0.5,0.5].
    """
    from statistics import median

    K = len(titik)
    if K == 0:
        return []
    slot = {n: i for i, n in enumerate(titik)}
    kumpul: list = [[] for _ in range(K)]
    pertama: list = [None] * K
    for it in items:
        grup: dict = {}
        for s in it.get("shapes") or []:
            gid = s.get("group_id")
            if gid is None:
                continue
            g = grup.setdefault(gid, {"rect": None, "pts": {}})
            if s.get("type") == "rectangle":
                g["rect"] = s
            elif s.get("type") == "point":
                nm = None if s.get("label") is None else str(s["label"]).strip()
                if nm in slot:
                    g["pts"][slot[nm]] = s
        for g in grup.values():
            rect = g["rect"]
            if rect is None or not g["pts"]:
                continue
            pts = rect["pts"].tolist()
            xs = [q[0] for q in pts]
            ys = [q[1] for q in pts]
            x0, y0 = min(xs), min(ys)
            w = (max(xs) - x0) or 1.0
            h = (max(ys) - y0) or 1.0
            for i, s in g["pts"].items():
                if ((s.get("flags") or {}).get("v") or 0) < 1:
                    continue                      # titik absen tak menata apa pun
                px, py = s["pts"].tolist()[0]
                nx = min(1.0, max(0.0, (px - x0) / w))
                ny = min(1.0, max(0.0, (py - y0) / h))
                kumpul[i].append((nx, ny))
                if pertama[i] is None:
                    pertama[i] = (nx, ny)
    tata = []
    for i in range(K):
        if kumpul[i]:
            tata.append([median(p[0] for p in kumpul[i]),
                         median(p[1] for p in kumpul[i])])
        elif pertama[i] is not None:
            tata.append([pertama[i][0], pertama[i][1]])
        else:
            tata.append([0.5, 0.5])
    return tata


def buat_skeleton_dari_pose(ds: Path, pemilik: str = "") -> dict:
    """
    Auto-buat template skeleton saat dataset YOLO-pose diimpor.

    Hanya kalau (a) ada data.yaml pose (kpt_shape) DAN (b) projek belum punya
    skeleton — idempoten, TAK pernah menimpa template manual owner. Dibangun lalu
    disimpan lewat set_skeleton yang SAMA dengan editor manual, lalu `tata`
    diturunkan dari label terimpor dalam satu pas pindai (scanner.scan jalan
    SETELAH skeleton tersimpan, supaya ia mengelompokkan baris pose dari
    .tugas.json yang baru).

    Dipanggil dari setiap pintu impor (bongkar arsip, buka unggahan, impor/
    tambah dari server). Murah pada panggilan kedua dan seterusnya.
    """
    from . import scanner

    spec = scanner.baca_pose_template(ds)
    if not spec:
        return {"dibuat": False, "alasan": "bukan dataset pose"}
    if skeleton_aktif(baca(ds, pemilik)):
        return {"dibuat": False, "alasan": "sudah punya skeleton"}
    tpl = template_dari_pose(spec)
    if not tpl["titik"]:
        return {"dibuat": False, "alasan": "K tak sah"}
    set_skeleton(ds, tpl, pemilik)
    try:
        # Preset yang sudah membawa tata (court) TIDAK ditimpa median: median
        # perspektif justru yang kusut, dan tata preset sudah kanonik.
        if not tpl.get("tata"):
            items, _ = scanner.scan(ds)
            tata = _tata_dari_pose(items, tpl["titik"])
            if tata:
                set_skeleton(ds, {**tpl, "tata": tata}, pemilik)
    except Exception as e:                        # tata hiasan; jangan gagalkan impor
        log.warning("tata pose %s gagal diturunkan: %s", Path(ds).name, e)
    log.info("skeleton pose auto-dibuat di %s: K=%d, kelas=%r",
             Path(ds).name, len(tpl["titik"]), tpl["kelas"])
    return {"dibuat": True, "K": len(tpl["titik"]), "kelas": tpl["kelas"]}


def _punya_manifes_dataset(ds: Path) -> bool:
    """True kalau `ds` adalah ekspor dataset JADI (Roboflow/YOLO), ditandai
    manifes `data.yaml` — di akar (tempatnya setelah ratakan_split) atau di satu
    folder pembungkus (ekspor tanpa split yang belum diratakan).

    Inilah batas yang memisahkan dua hal yang mudah tertukar: "mengunggah
    dataset jadi" (anotasinya ikut, memang sudah diputuskan masuk) dari "projek
    pelabelan biasa" (anotasinya dibuat di sini, dan yang memutuskan sebuah
    gambar layak masuk dataset adalah orangnya — lewat tombol borongan — bukan
    sistem yang menebak atas namanya). Projek pelabelan tak punya data.yaml,
    jadi gerbang ini membiarkannya persis seperti dulu.
    """
    ds = Path(ds)
    nama = ("data.yaml", "data.yml", "dataset.yaml")

    def ada(folder: Path) -> bool:
        return any((folder / n).is_file() for n in nama)

    try:
        if ada(ds):
            return True
        for sub in ds.iterdir():
            if sub.is_dir() and not sub.name.startswith((".", "_")) and ada(sub):
                return True
    except OSError:
        pass
    return False


def masuk_dataset_berlabel(ds: Path, pemilik: str = "") -> int:
    """
    FILTER otomatis sesudah impor: gambar yang SUDAH berlabel langsung MASUK
    DATASET, tanpa perlu dibagi ke pelabel.

    Kasus utamanya: dataset JADI yang diunggah LENGKAP (ekspor Roboflow/YOLO
    berikut anotasi) — pekerjaannya sudah selesai, jadi membaginya ke pelabel
    tak masuk akal; ia langsung jadi dataset dan ikut versi/latih. Gambar TANPA
    anotasi (unggahan gambar mentah) TIDAK disentuh: ia tinggal di "Belum
    ditugaskan" untuk dilabeli lebih dulu. Satu unggahan CAMPURAN pun terpilah
    sendiri — yang berlabel ke dataset, yang mentah menunggu dilabeli.

    HANYA berlaku untuk ekspor dataset jadi (ada manifes data.yaml). Tanpa
    manifes, ini projek pelabelan biasa: tidak ada yang disentuh, isi dataset
    tetap diputuskan orangnya lewat tombol borongan. Gerbang itu yang membuat
    aturan lama ("tak satu pun rute menyelinapkan gambar ke dataset") tetap utuh
    untuk projek pelabelan, sementara dataset jadi boleh langsung masuk.

    "Berlabel" = severity != "stop", jadi gambar yang sengaja ditandai LATAR
    (tanpa objek) ikut masuk — menandainya sudah keputusan yang diambil.
    Idempoten (yang sudah di dataset dilewati; aman dipanggil ulang tiap impor).
    Mengembalikan jumlah gambar yang BARU dimasukkan.
    """
    from . import scanner
    from . import tag as _tag

    ds = Path(ds)
    # Gerbang manifes: projek pelabelan (tanpa data.yaml) dibiarkan utuh.
    if not _punya_manifes_dataset(ds):
        return 0
    try:
        items, _ = scanner.scan(ds)
    except Exception as e:                            # noqa: BLE001
        log.warning("auto-masuk dataset %s gagal memindai: %s", Path(ds).name, e)
        return 0
    semua, berlabel, batch_dari = set(), set(), {}
    tag_all = _tag.baca(ds)
    for it in items:
        k = _tag.kunci_gambar(ds, it["img"])
        semua.add(k)
        if scanner.severity(it) != "stop":
            berlabel.add(k)
        b = _tag.untuk(tag_all, k)["batch"]
        if b:
            batch_dari[k] = b
    data = baca(ds, pemilik)
    # None = SEMUA (unggahan dataset berlabel ikut masuk apa pun batch-nya).
    kunci = belum_ditugaskan_siap(data, berlabel, semua, None, batch_dari)
    if not kunci:
        return 0
    masukkan(ds, kunci, data["pemilik"] or pemilik)
    log.info("auto-masuk dataset %s: %d gambar berlabel langsung jadi dataset",
             Path(ds).name, len(kunci))
    return len(kunci)


# ============================================================
# KELAS AKSI  (projek VIDEO sub-jenis aksi; padanan skeleton{})
# ============================================================

# Batas jumlah kelas aksi satu projek — jauh di atas kebutuhan nyata (acuan
# basket 6-8 kelas), cuma penjaga dari data rusak/ekstrem. Jumlah & nama kelas
# SELALU ditentukan per projek, bukan tetap: tiap classifier punya daftar
# kelasnya sendiri (basket beda dari daur-ulang).
MAKS_KELAS_AKSI = 200


def _sah_aksi(raw) -> dict:
    """Daftar kelas aksi yang rapi & aman, dari data mentah .tugas.json.

    Tak pernah melempar: apa pun yang rusak disederhanakan, tak dibuang mentah.
    Dijaga konsisten sendiri, persis _sah_skeleton:

      - kelas    : nama UNIK & tak kosong (duplikat/kosong dibuang). Inilah yang
                   memetakan klip ke indeks kelas saat ekspor/latih — nama ganda
                   membuat dua kelas berbeda bertabrakan ke satu indeks.
      - merge    : peta {nama_lama -> nama_kanonik}. TARGET-nya WAJIB salah satu
                   `kelas` yang ada (merge ke kelas yang tak ada = klip hilang
                   ke kelas hantu); sumber == target dibuang (tak ada gunanya).
                   Diport dari MERGE_MAP aug-balance-v4.
      - warna    : per kelas (opsional), dipotong/diisi sepanjang kelas.
      - negatif  : kelas "tanpa-aksi" opsional; WAJIB salah satu `kelas` yang
                   ada, kalau tidak dikosongkan. Label kosong = BELUM dilabeli,
                   BUKAN negatif — negatif adalah kelas eksplisit (rencana G#11,
                   MEMORY "sampel negatif label kosong").

    Bentuk: {kelas:[...], merge:{...}, warna:[...], negatif:"<kelas>"|""}.
    """
    kosong = {"kelas": [], "merge": {}, "warna": [], "negatif": ""}
    if not isinstance(raw, dict):
        return kosong

    def _list(x):
        return x if isinstance(x, list) else []

    def _nama(x):
        return " ".join(str(x or "").split())[:80]

    kelas, lihat = [], set()
    for k in _list(raw.get("kelas"))[:MAKS_KELAS_AKSI]:
        nama = _nama(k)
        if nama and nama not in lihat:
            lihat.add(nama)
            kelas.append(nama)
    kset = set(kelas)

    merge = {}
    raw_merge = raw.get("merge") if isinstance(raw.get("merge"), dict) else {}
    for src, dst in raw_merge.items():
        s, t = _nama(src), _nama(dst)
        # Target WAJIB kelas yang ada; sumber tak boleh == target (lingkar
        # kosong). Sumber sendiri TAK wajib ada di `kelas`: ia nama lama yang
        # DIPETAKAN ke kelas kanonik, dan setelah merge memang tak lagi muncul.
        if s and t and t in kset and s != t:
            merge[s] = t

    warna = [str(c)[:9] for c in _list(raw.get("warna"))][:len(kelas)]

    negatif = _nama(raw.get("negatif"))
    if negatif not in kset:
        negatif = ""

    return {"kelas": kelas, "merge": merge, "warna": warna, "negatif": negatif}


def aksi_aktif(data: dict) -> bool:
    """Projek ini classifier aksi: punya daftar kelas aksi berisi."""
    ak = data.get("aksi") or {}
    return bool(ak.get("kelas"))


def set_aksi(ds: Path, template, pemilik: str = "") -> dict:
    """
    Tetapkan daftar kelas aksi projek (nama kelas + merge + kelas negatif).

    Jumlah & nama kelas berbeda tiap projek — inilah tempat owner
    mendefinisikannya sekali, lalu dipakai ulang untuk tiap klip. Template
    disaring lewat _sah_aksi sebelum disimpan. Padanan set_skeleton; disimpan
    lewat jalur baca/tulis yang sama.
    """
    bersih = _sah_aksi(template)
    with _kunci:
        data = baca(ds, pemilik)
        data["pemilik"] = data["pemilik"] or pemilik
        data["aksi"] = bersih
        _tulis(ds, data)
    log.info("aksi %s: %d kelas, %d merge, negatif %r", Path(ds).name,
             len(bersih["kelas"]), len(bersih["merge"]), bersih["negatif"])
    return {"ok": True, "aksi": bersih}


def set_jenis(ds: Path, jenis: str, pemilik: str = "") -> dict:
    """
    Tetapkan format anotasi yang dituju projek ini: "poligon" atau "kotak".

    Kenapa setelan, bukan tebakan semata. Dulu pembuatan versi memutuskannya
    dengan `any(bentuk bukan rectangle)` atas SELURUH projek, sehingga satu
    poligon nyasar di antara sepuluh ribu kotak membuat kesepuluh ribu kotak
    itu ditulis sebagai poligon empat titik -- mask persegi yang mengajari
    model bahwa objeknya memang berbentuk kotak. Keputusan sebesar itu harus
    terlihat dan bisa dikoreksi orang, bukan disimpulkan dari satu bentuk.

    "" mengembalikannya ke tebakan otomatis.
    """
    j = (jenis or "").strip().lower()
    if j and j not in JENIS_ANOTASI:
        raise ValueError(f"jenis anotasi tidak dikenal: {jenis!r}")
    with _kunci:
        data = baca(ds, pemilik)
        if data["jenis_anotasi"] == j:
            return _tanpa_perubahan(data, {"jenis": j})
        data["jenis_anotasi"] = j
        _tulis(ds, data)
    log.info("jenis anotasi %s -> %r", Path(ds).name, j or "(otomatis)")
    return {"jenis": j}


# Set kelas "starter" siap pakai per domain. Dropdown pelabelan menawarkannya
# sebelum ada objek dilabeli — menghemat mengetik taksonomi dari nol. Basket
# memakai taksonomi "aksi-sebagai-kelas" ala Roboflow (deteksi sekaligus jadi
# sumber event: possession, jump-shot, layup/dunk, shot-block, ball-in-basket).
KELAS_STARTER: dict[str, list[str]] = {
    "basket": ["ball", "ball-in-basket", "basket", "number", "player",
               "player-in-possession", "player-jump-shot", "player-layup-dunk",
               "player-shot-block", "referee"],
}
MAKS_KELAS_AWAL = 100
MAKS_WARNA_KELAS = 500


def _sah_kelas_awal(v) -> list[str]:
    """Daftar nama kelas starter: string tak-kosong, unik (urutan dijaga),
    dibatasi jumlahnya. Apa pun yang aneh -> []."""
    out: list[str] = []
    lihat: set[str] = set()
    for x in (v if isinstance(v, (list, tuple)) else []):
        s = str(x).strip()
        if s and s not in lihat:
            lihat.add(s)
            out.append(s)
        if len(out) >= MAKS_KELAS_AWAL:
            break
    return out


def set_kelas_awal(ds: Path, kelas, pemilik: str = "") -> dict:
    """Tetapkan daftar kelas starter projek (mengganti yang lama). Dipakai
    tombol 'muat set kelas' di pelabelan. [] mengosongkannya kembali."""
    bersih = _sah_kelas_awal(kelas)
    with _kunci:
        data = baca(ds, pemilik)
        if data.get("kelas_awal") == bersih:
            return _tanpa_perubahan(data, {"kelas_awal": bersih})
        data["kelas_awal"] = bersih
        _tulis(ds, data)
    log.info("kelas_awal %s -> %d kelas", Path(ds).name, len(bersih))
    return {"kelas_awal": bersih}


_RE_HEX = re.compile(r"#?([0-9a-fA-F]{6})")


def _norm_hex(v) -> str | None:
    """'#rrggbb' huruf kecil, atau None kalau bukan hex 6 digit."""
    m = _RE_HEX.fullmatch(str(v or "").strip())
    return "#" + m.group(1).lower() if m else None


def _sah_warna_kelas(v) -> dict:
    """{nama: '#rrggbb'}: nama kelas tak-kosong -> hex sah. Entri aneh dibuang,
    jumlah dibatasi. Apa pun yang bukan dict -> {}."""
    out: dict[str, str] = {}
    if not isinstance(v, dict):
        return out
    for nama, hx in v.items():
        n = str(nama).strip()
        h = _norm_hex(hx)
        if n and h:
            out[n] = h
        if len(out) >= MAKS_WARNA_KELAS:
            break
    return out


def set_warna_kelas(ds: Path, nama, warna, pemilik: str = "") -> dict:
    """Tetapkan (atau hapus) warna identitas satu kelas. `warna` hex sah ->
    disetel; "" / None / hex tak sah -> kelas itu dikembalikan ke warna palet
    bawaan. Mengembalikan peta warna lengkap setelah perubahan."""
    n = str(nama or "").strip()
    if not n:
        return {"error": i18n.T("nama kelas kosong")}
    mentah = str(warna or "").strip()
    # Kosong = kembalikan ke warna bawaan. Diisi tapi bukan hex sah = DITOLAK,
    # bukan diam-diam dianggap "kembali ke bawaan" (itu akan menghapus warna
    # yang sudah ada hanya karena salah ketik).
    h = _norm_hex(mentah)
    if mentah and not h:
        return {"error": i18n.T("warna harus hex #rrggbb")}
    with _kunci:
        data = baca(ds, pemilik)
        peta = dict(data.get("kelas_warna") or {})
        if h:
            if len(peta) >= MAKS_WARNA_KELAS and n not in peta:
                return {"error": i18n.T(
                    "maksimal %(a1)s warna kelas",
                    a1=f'{MAKS_WARNA_KELAS}')}
            if peta.get(n) == h:
                return _tanpa_perubahan(data, {"kelas_warna": peta})
            peta[n] = h
        else:
            if n not in peta:
                return _tanpa_perubahan(data, {"kelas_warna": peta})
            peta.pop(n, None)
        data["kelas_warna"] = peta
        _tulis(ds, data)
    log.info("kelas_warna %s: %s -> %s", Path(ds).name, n, h or "(bawaan)")
    return {"kelas_warna": peta}


def jenis_berlaku(data: dict, items: list | None = None) -> str:
    """
    Format yang BERLAKU: setelan projek kalau ada, kalau tidak ditebak dari
    bentuk terbanyak. Tebakannya condong ke "poligon" saat seri, karena
    menurunkan poligon jadi kotak masih masuk akal sedangkan menaikkan kotak
    jadi poligon mengarang mask yang tidak pernah digambar siapa pun.
    """
    if data.get("jenis_anotasi") in JENIS_ANOTASI:
        return data["jenis_anotasi"]
    n_kotak = n_lain = 0
    for it in items or []:
        for s in it.get("shapes") or []:
            if (s.get("type") or "polygon") == "rectangle":
                n_kotak += 1
            else:
                n_lain += 1
    return "kotak" if n_kotak > n_lain else "poligon"


def keluarkan(ds: Path, kunci_daftar: list[str], pemilik: str = "",
              lepas_tugas: bool = True) -> dict:
    """Keluarkan gambar dari dataset; `lepas_tugas` menentukan nasib job-nya.

    DUA KEPUTUSAN YANG BERBEDA, dan karena itu bisa dipilih terpisah.

    Yang pertama kurasi isi ekspor: gambar ini belum pantas ikut versi. Yang
    kedua penugasan: gambar ini bukan lagi jatah siapa pun. Keduanya dulu
    disatukan di satu jalur, dan itu benar untuk grid Dataset ("Kembalikan ke
    Anotasi", yang memang bermaksud melepaskan keduanya) tetapi salah untuk
    halaman job. Di sana orang menarik beberapa gambar keluar dari dataset
    supaya diperiksa lagi oleh pelabel yang SAMA; begitu penugasannya ikut
    lepas, gambarnya keluar dari kartu batch induknya dan jatuh ke "Belum
    ditugaskan", seolah tak pernah ada yang mengerjakannya.

    `lepas_tugas=True` mempertahankan perilaku lama dan tetap dipakai grid
    Dataset. `False` hanya melepas keanggotaan dataset, sehingga gambarnya
    tinggal di job-nya dan kembali terhitung "siap ke dataset".
    """
    with _kunci:
        data = baca(ds, pemilik)
        buang = set(kunci_daftar)

        # 1. Lepas dari dataset (kalau kurasi menyala; kalau belum, tidak ada
        #    yang tercatat masuk sehingga tidak ada yang bisa dikeluarkan).
        n_ds = 0
        if data["kurasi"]:
            sisa = [k for k in data["dataset"] if k not in buang]
            n_ds = len(data["dataset"]) - len(sisa)
            data["dataset"] = sisa
            data["dataset_waktu"] = {k: w for k, w in
                                     (data.get("dataset_waktu") or {}).items()
                                     if k not in buang}

        # 2. Lepas dari SEMUA job -> kembali ke belum ditugaskan. Job yang jadi
        #    kosong dibiarkan apa adanya; membubarkannya diam-diam menghapus
        #    catatan siapa yang pernah mengerjakannya, dan itu keputusan yang
        #    pantas dilihat pemiliknya, bukan efek samping.
        #
        #    Dilewati kalau yang diminta cuma mengeluarkan dari dataset.
        n_unassign = 0
        for job in (data["tugas"].values() if lepas_tugas else ()):
            g = job.get("gambar") or []
            baru = [k for k in g if k not in buang]
            if len(baru) != len(g):
                n_unassign += len(g) - len(baru)
                job["gambar"] = baru

        if not n_ds and not n_unassign:
            return _tanpa_perubahan(data, {"dikeluarkan": 0, "diunassign": 0,
                                           "total": len(data["dataset"])})
        _tulis(ds, data)
    return {"dikeluarkan": n_ds, "diunassign": n_unassign,
            "total": len(data["dataset"])}


def buang_gambar(ds: Path, item_daftar: list[dict], pemilik: str = "") -> dict:
    """Pindahkan gambar + anotasinya ke tempat sampah projek, bisa dipulihkan.

    BUKAN hapus permanen: satu klik keliru di sini berarti jam kerja pelabelan
    hilang, jadi berkasnya dipindahkan ke `<projek>/_sampah-gambar/<cap>/`,
    bukan di-unlink. Sekaligus dilepas dari dataset dan dari semua job, supaya
    tidak ada catatan yang menunjuk ke gambar yang sudah tidak ada.

    `item_daftar` adalah item hasil pindai (punya path berkasnya), karena yang
    dipindah bukan cuma catatannya melainkan berkas di disk.
    """
    from datetime import datetime

    from ..config import IMG_EXT, SAMPAH_GAMBAR

    dsr = Path(ds)
    kotak = dsr / SAMPAH_GAMBAR / datetime.now().strftime("%Y%m%d-%H%M%S")
    dipindah, kunci_buang = 0, set()
    with _kunci:
        data = baca(ds, pemilik)
        for it in item_daftar:
            img = Path(it["img"])
            if not img.is_file():
                continue
            # Gambar dan SEMUA berkas sebelahnya yang menyertainya: .json
            # labelme, .txt YOLO. Dipindah ke bawah sampah dengan tata letak
            # relatif yang sama, jadi memulihkannya cukup memindahnya balik.
            rel = img.resolve().relative_to(dsr.resolve())
            tuju = kotak / rel
            tuju.parent.mkdir(parents=True, exist_ok=True)
            try:
                for berkas in _berkas_menyertai(it):
                    if berkas.is_file():
                        b_rel = berkas.resolve().relative_to(dsr.resolve())
                        b_tuju = kotak / b_rel
                        b_tuju.parent.mkdir(parents=True, exist_ok=True)
                        berkas.replace(b_tuju)
                img.replace(tuju)
            except OSError:
                continue
            dipindah += 1
            kunci_buang.add(kunci_gambar(ds, img))

        if not dipindah:
            return {"dibuang": 0}
        # Bersihkan catatannya: keluar dari dataset dan dari semua job.
        if data["kurasi"]:
            data["dataset"] = [k for k in data["dataset"] if k not in kunci_buang]
            data["dataset_waktu"] = {k: w for k, w in
                                     (data.get("dataset_waktu") or {}).items()
                                     if k not in kunci_buang}
        for job in data["tugas"].values():
            g = job.get("gambar") or []
            job["gambar"] = [k for k in g if k not in kunci_buang]
        _tulis(ds, data)
    # Beri tahu SEMUA sesi bahwa daftar gambar berubah. Tanpa ini, segarkan()
    # (yang dipanggil tiap muat papan/grid) mengandalkan penanda _cap_ubah yang
    # TAK pernah naik saat berkas dipindah ke sampah, sehingga sesi yang tidak
    # memuat ulang sendiri tetap menampilkan kartu batch yang isinya sudah tak
    # ada. gambar=None memaksa pemindaian ulang penuh (perubahan daftar, bukan
    # isi satu berkas). Lihat session.tandai_berubah / segarkan.
    try:
        from ..session import tandai_berubah
        tandai_berubah(ds, None)
    except Exception:                                 # noqa: BLE001
        pass
    log.info("%s gambar dibuang ke sampah di %s", dipindah, dsr.name)
    return {"dibuang": dipindah, "sampah": str(kotak)}


def _berkas_menyertai(it: dict) -> list[Path]:
    """Berkas anotasi yang menempel pada satu gambar (tanpa gambarnya)."""
    keluar = []
    for kunci in ("ann", "labels"):
        p = it.get(kunci)
        if p:
            keluar.append(Path(p))
    # labelme di sebelah gambar, kalau item YOLO pun kadang punya cadangan .json
    keluar.append(Path(it["img"]).with_suffix(".json"))
    # unik, dan bukan gambarnya sendiri
    img = Path(it["img"]).resolve()
    out, lihat = [], set()
    for p in keluar:
        r = p.resolve()
        if r != img and r not in lihat:
            lihat.add(r)
            out.append(p)
    return out


# ============================================================
# ANGGOTA DAN TUGAS
# ============================================================

def undang(ds: Path, pemilik: str, akun: str, peran: str = PERAN_BAWAAN,
           akses: str | None = None, batch=None) -> dict:
    """Tambahkan `akun` sebagai anggota dengan peran & scope-nya.

    Anggota yang SUDAH ada diperbarui peran/scope-nya (bukan dibiarkan) supaya
    satu pintu ini juga jadi cara mengubah hak akses dari UI undang.

    `akses` sengaja OPT-IN: kalau None (undangan polos dari rute lama, tanpa
    pilihan scope), kolom akses TIDAK disetel, dan labeler itu berperilaku
    warisan — hanya gambar yang ditugaskan lewat papan. Scope menyeluruh/
    spesifik hanya berlaku kalau pemilik memang memilihnya. Editor mengabaikan
    akses/batch.
    """
    if not akun or akun == pemilik:
        return {"anggota": []}
    peran = sah_peran(peran)
    with _kunci:
        data = baca(ds, pemilik)
        data["pemilik"] = data["pemilik"] or pemilik
        a = data["anggota"].get(akun) or {
            "sejak": datetime.now().strftime("%Y-%m-%d")}
        a["peran"] = peran
        if peran == "editor":
            # Editor berhak penuh; scope labeler tak relevan — dibuang kalau ada
            # sisa dari peran sebelumnya supaya berkasnya tak menyesatkan.
            a.pop("akses", None)
            a.pop("batch", None)
        elif akses is not None:
            a["akses"] = sah_akses(akses)
            a["batch"] = _bersih_batch(batch) if a["akses"] == "spesifik" else []
        data["anggota"][akun] = a
        _tulis(ds, data)
    log.info("%r diundang/diatur ke projek %s oleh %r (peran %s)",
             akun, Path(ds).name, pemilik, peran)
    return {"anggota": sorted(data["anggota"])}


def atur_anggota(ds: Path, pemilik: str, akun: str, *, peran: str | None = None,
                 akses: str | None = None, batch=None) -> dict:
    """Ubah peran/scope anggota yang sudah ada, tanpa menyentuh yang lain.

    Hanya menyentuh kolom yang diberikan; sisanya dibiarkan. Mengubah peran ke
    Editor membuang scope labeler, dan mengubah akses ke "menyeluruh" membuang
    daftar batch — supaya berkasnya tak menyimpan scope yang tak lagi berlaku.
    """
    with _kunci:
        data = baca(ds, pemilik)
        a = data["anggota"].get(akun)
        if a is None:
            return {"ok": False, "error": i18n.T("orang itu bukan anggota projek ini")}
        if peran is not None:
            a["peran"] = sah_peran(peran)
        if a.get("peran") == "editor":
            a.pop("akses", None)
            a.pop("batch", None)
        else:
            if akses is not None:
                a["akses"] = sah_akses(akses)
            if a.get("akses") == "spesifik":
                if batch is not None:
                    a["batch"] = _bersih_batch(batch)
                a.setdefault("batch", [])
            else:
                a.pop("batch", None)
        data["anggota"][akun] = a
        _tulis(ds, data)
    log.info("anggota %r di %s diatur (peran %s, akses %s) oleh %r",
             akun, Path(ds).name, a.get("peran"), a.get("akses", "-"), pemilik)
    return {"ok": True, "akun": akun, "peran": a.get("peran"),
            "akses": a.get("akses", ""), "batch": a.get("batch", [])}


def undang_email(ds: Path, pemilik: str, email: str, peran: str = PERAN_BAWAAN,
                 akses: str | None = None, batch=None) -> dict:
    """
    Undangan untuk alamat surel, bukan akun.

    Dipakai saat orangnya belum punya akun di sini. Yang dibuat sebuah token
    rahasia; siapa pun yang membukanya sambil masuk sebagai akun mana pun akan
    bergabung ke projek ini. Karena itu ia sekali pakai dan panjang.

    Peran & scope yang dipilih pemilik ikut disimpan di token dan diterapkan
    saat undangannya dipakai — jadi orang yang masuk lewat tautan langsung
    mendapat hak yang benar, bukan selalu labeler menyeluruh.

    Tokennya TIDAK memuat nama projek. Tautan yang menyebut nama projek sudah
    membocorkan isinya sebelum ada yang menerima undangannya.
    """
    peran = sah_peran(peran)
    # akses "" = tak dipilih (undangan polos) -> labeler warisan saat dipakai.
    akses = sah_akses(akses) if (peran == "pelabel" and akses is not None) else ""
    batch_scope = _bersih_batch(batch) if akses == "spesifik" else []
    email = " ".join(str(email or "").split())[:120].strip()
    # Lebih dari sekadar "ada @": '@' sendirian dan '<script>alert(1)</script>@x.com'
    # dulu diterima, lalu tersimpan sebagai undangan yang tidak mungkin sampai
    # ke siapa pun. Diperiksa sekadar bentuknya — ada nama, ada domain
    # bertitik, tanpa spasi dan tanda kurung sudut — bukan sampai RFC.
    if not re.fullmatch(r"[^@\s<>\"'/\\]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+",
                        email):
        raise ValueError("bukan alamat surel")
    token = secrets.token_urlsafe(18)
    with _kunci:
        data = baca(ds, pemilik)
        # Satu alamat, satu tautan hidup. Dulu tiap panggilan membuat token
        # baru tanpa menengok yang masih terbuka, dan panelnya cuma
        # menampilkan alamatnya — tiga baris "h@example.com" tidak bisa
        # dibedakan, jadi pemilik projek mencabut yang satu dan mengira
        # aksesnya tertutup sementara kembarannya masih hidup.
        for tok, u in data["undangan"].items():
            if u.get("email") == email and not u.get("dipakai"):
                return _tanpa_perubahan(data, {
                    "token": tok, "email": email, "sudah_terbuka": True})
        data["pemilik"] = data["pemilik"] or pemilik
        data["undangan"][token] = {
            "email": email, "oleh": pemilik,
            "dibuat": datetime.now().strftime("%Y-%m-%d %H:%M"), "dipakai": "",
            "peran": peran, "akses": akses, "batch": batch_scope,
        }
        _tulis(ds, data)
    log.info("undangan dibuat untuk %r di projek %s", email, Path(ds).name)
    return {"token": token, "email": email}


def pakai_undangan(ds: Path, token: str, akun: str) -> dict:
    """
    Terima undangan sebagai `akun`.

    Sekali pakai: token yang sudah dipakai ditolak, supaya tautan yang
    diteruskan ke orang lain tidak menambah anggota yang tidak diundang.
    """
    with _kunci:
        data = baca(ds)
        u = data["undangan"].get(token)
        if not u:
            return {"ok": False, "error": i18n.T("undangan tidak dikenal")}
        if u.get("dipakai"):
            return {"ok": False, "error": i18n.T(
                "undangan ini sudah dipakai %(a1)s",
                a1=f"{u['dipakai']}")}
        if akun == data["pemilik"]:
            return {"ok": False, "error": i18n.T("akun ini pemilik projek ini")}
        u["dipakai"] = akun
        u["diterima"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        if akun not in data["anggota"]:
            peran = sah_peran(u.get("peran"))
            a = {"peran": peran,
                 "sejak": datetime.now().strftime("%Y-%m-%d"),
                 "lewat": u.get("email", "")}
            # akses hanya disetel kalau pemilik memang memilihnya saat mengundang
            # (token menyimpan "" kalau tidak) — kalau tidak, labeler warisan.
            if peran == "pelabel" and u.get("akses"):
                a["akses"] = sah_akses(u.get("akses"))
                a["batch"] = (_bersih_batch(u.get("batch"))
                              if a["akses"] == "spesifik" else [])
            data["anggota"][akun] = a
        _tulis(ds, data)
    log.info("undangan diterima oleh %r di projek %s", akun, Path(ds).name)
    return {"ok": True, "pemilik": data["pemilik"], "nama": Path(ds).name}


def undangan_terbuka(data: dict) -> list[dict]:
    """Undangan yang belum dipakai, untuk ditampilkan di panel anggota."""
    return [{"token": t, **u} for t, u in data["undangan"].items()
            if not u.get("dipakai")]


def batalkan_undangan(ds: Path, pemilik: str, token: str) -> dict:
    """
    Cabut satu tautan undangan yang belum dipakai.

    Undangan yang SUDAH dipakai tidak bisa dibatalkan, dan itu bukan
    keterbatasan: yang tersisa dari undangan seperti itu cuma catatan "lewat
    surel mana orang ini masuk". Menghapusnya menjawab ok:true dan
    dibatalkan:true — yang terbaca seperti akses dicabut — sementara orangnya
    tetap anggota. Yang dimaksud pada kasus itu adalah mengeluarkan
    anggotanya, dan itu yang disebutkan.
    """
    with _kunci:
        data = baca(ds, pemilik)
        u = data["undangan"].get(token)
        if u is None:
            return _tanpa_perubahan(data, {"dibatalkan": False,
                                           "error": i18n.T("undangan itu tidak ada")})
        if u.get("dipakai"):
            return _tanpa_perubahan(data, {
                "dibatalkan": False,
                "error": i18n.T(
                    "undangan ini sudah dipakai %(a1)s; keluarkan anggotanya kalau mau "
                    "mencabut aksesnya",
                    a1=f"{u['dipakai']}")})
        data["undangan"].pop(token, None)
        _tulis(ds, data)
    return {"dibatalkan": True}


def keluarkan_anggota(ds: Path, pemilik: str, akun: str) -> dict:
    with _kunci:
        data = baca(ds, pemilik)
        punya_job = [t for t, v in data["tugas"].items()
                     if v.get("pelabel") == akun]
        if akun not in data["anggota"] and not punya_job:
            return _tanpa_perubahan(data, {"anggota": sorted(data["anggota"])})
        data["anggota"].pop(akun, None)
        # Tugasnya ikut dibubarkan: job tanpa pelabel yang masih berhak
        # menyunting adalah pekerjaan yang tidak bisa dilanjutkan siapa pun.
        for tid in punya_job:
            data["tugas"].pop(tid, None)
        _tulis(ds, data)
    return {"anggota": sorted(data["anggota"])}


def tugaskan(ds: Path, pemilik: str, pelabel: str, gambar: list[str],
             catatan: str = "", judul: str = "") -> dict:
    """
    Buat satu job: sekumpulan gambar untuk satu orang.

    Gambar yang sudah ditugaskan ke orang lain dilewati, tidak dipindahkan
    diam-diam. Memindahkan pekerjaan yang sedang berjalan tanpa memberi tahu
    keduanya adalah cara tercepat membuat dua orang mengerjakan hal yang sama.
    """
    if not pelabel:
        raise ValueError("pelabel kosong")
    with _kunci:
        data = baca(ds, pemilik)
        data["pemilik"] = data["pemilik"] or pemilik
        sudah = {k for t in data["tugas"].values() for k in (t.get("gambar") or [])}
        milik = [k for k in gambar if k not in sudah]
        # Job tanpa satu pun gambar tidak pernah bisa dikerjakan dan cuma
        # membingungkan (papan menampilkannya sebagai job 0 gambar). Dulu ia
        # tetap terbuat kalau seluruh gambar yang diminta SUDAH ditugaskan ke
        # job lain. Ditolak di sini, sebelum anggota atau job dibuat.
        if not milik:
            return {"id": None, "pelabel": pelabel, "n": 0,
                    "dilewati": len(gambar), "kosong": True}
        if pelabel != data["pemilik"] and pelabel not in data["anggota"]:
            data["anggota"][pelabel] = {
                "peran": "pelabel",
                "sejak": datetime.now().strftime("%Y-%m-%d"),
            }
        tid = "t" + secrets.token_hex(4)
        data["tugas"][tid] = {
            "pelabel": pelabel,
            # Judulnya disimpan saat dibagi, bukan diturunkan tiap kali dibaca:
            # gambar bisa berpindah job, dan judul yang ikut berubah membuat
            # kartu yang sama tampak jadi kartu lain.
            "judul": " ".join((judul or "").split())[:80],
            "dibuat": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "oleh": pemilik,
            "catatan": (catatan or "").strip()[:400],
            "gambar": milik,
        }
        _tulis(ds, data)
    log.info("job %s: %s gambar untuk %r di %s (%s dilewati, sudah ditugaskan)",
             tid, len(milik), pelabel, Path(ds).name, len(gambar) - len(milik))
    return {"id": tid, "pelabel": pelabel, "n": len(milik),
            "dilewati": len(gambar) - len(milik)}


def ubah_job(ds: Path, pemilik: str, tid: str, *, pelabel: str | None = None,
             catatan: str | None = None, judul: str | None = None) -> dict:
    """
    Ubah satu job tanpa membubarkannya.

    Menugaskan ulang lebih baik daripada membubarkan lalu membagi lagi:
    membubarkan mengembalikan gambarnya ke kolom pertama, dan siapa pun bisa
    mengambilnya lebih dulu sebelum pembagian ulangnya sempat dikerjakan.
    """
    with _kunci:
        data = baca(ds, pemilik)
        job = data["tugas"].get(tid)
        if job is None:
            raise KeyError(tid)
        if pelabel:
            job["pelabel"] = pelabel
            if pelabel != data["pemilik"] and pelabel not in data["anggota"]:
                data["anggota"][pelabel] = {
                    "peran": "pelabel",
                    "sejak": datetime.now().strftime("%Y-%m-%d"),
                }
        if catatan is not None:
            job["catatan"] = " ".join(catatan.split())[:400]
        if judul is not None:
            job["judul"] = " ".join(judul.split())[:80]
        _tulis(ds, data)
    log.info("job %s diubah di %s oleh %r", tid, Path(ds).name, pemilik)
    return {"id": tid, "pelabel": job["pelabel"]}


def bubarkan(ds: Path, pemilik: str, tid: str) -> dict:
    with _kunci:
        data = baca(ds, pemilik)
        if tid not in data["tugas"]:
            return _tanpa_perubahan(data, {"dibubarkan": False})
        data["tugas"].pop(tid, None)
        _tulis(ds, data)
    return {"dibubarkan": True}


def buang_job_kosong(ds: Path, pemilik: str) -> int:
    """Buang job yang tidak punya satu pun gambar.

    Job 0 gambar tak bisa dikerjakan dan hanya membingungkan di papan (leftover
    dari membagi gambar yang semuanya sudah ditugaskan). Membuangnya tidak
    menghilangkan pekerjaan apa pun — memang tidak ada. Idempoten dan berkunci,
    jadi aman dipanggil saat papan dibuka walau beberapa sesi sekaligus."""
    with _kunci:
        data = baca(ds, pemilik)
        kosong = [tid for tid, t in data["tugas"].items()
                  if not (t.get("gambar") or [])]
        for tid in kosong:
            data["tugas"].pop(tid, None)
        if kosong:
            _tulis(ds, data)
    if kosong:
        log.info("buang %s job kosong di %s", len(kosong), Path(ds).name)
    return len(kosong)


# ============================================================
# PAPAN
# ============================================================

URUT_PAPAN = {
    "terbaru": "Terbaru dibagi",
    "terlama": "Terlama dibagi",
    "maju": "Paling maju",
    "tertinggal": "Paling tertinggal",
    "terbanyak": "Gambar terbanyak",
    "pelabel": "Nama pelabel",
}


def judul_job(t: dict, kunci_ada, batch_dari: dict[str, str] | None = None) -> str:
    """Judul sebuah job SEPERTI YANG TERTULIS DI KARTUNYA.

    Tiga lapis, dipakai berurutan: judul yang disimpan saat dibagi, lalu nama
    unggahan yang paling banyak menyumbang isinya, lalu tanggalnya. Lapis
    kedua ada karena dua job untuk orang yang sama tanpa judul tampak kembar,
    dan menebak mana yang mana dari tanggalnya saja lebih lambat daripada
    membacanya.

    Berdiri sendiri, bukan tinggal di dalam papan(), karena yang membutuhkannya
    bukan cuma papan. "Kirim ke projek lain" menamai batch di tujuan dengan
    judul job ini, dan dulu ia membaca t["judul"] langsung -- yang KOSONG untuk
    hampir semua job, sebab judul yang terbaca di kartu biasanya datang dari
    lapis kedua. Akibatnya orang mengirim kartu bertuliskan "HI-29Sept-11Nov"
    lalu mencarinya di projek tujuan dengan nama itu, dan yang ada di sana
    bernama "dari-sirsak-general". Dilaporkan 11 Desember 2026.
    """
    judul = (t.get("judul") or "").strip()
    if judul:
        return judul
    bd = batch_dari or {}
    asal: dict[str, int] = {}
    for k in kunci_ada:
        b = bd.get(k)
        if b:
            asal[b] = asal.get(b, 0) + 1
    if asal:
        return max(asal.items(), key=lambda x: x[1])[0]
    return f"Dibagi {t.get('dibuat', '')[:10]}"


def papan(data: dict, berlabel: set[str], semua: set[str],
          batch_dari: dict[str, str] | None = None,
          dicek: set[str] | None = None,
          urut: str = "terbaru", sumber_impor: str = "") -> dict:
    """
    Bahan untuk papan Anotasi: tiga kolom.

    `berlabel` dan `semua` datang dari pemindai, bukan dihitung di sini. Berkas
    tugas menyimpan siapa mengerjakan apa; yang tahu sebuah gambar sudah punya
    objek atau belum cuma pemindainya.
    """
    bd = batch_dari or {}
    dk = dicek or set()
    # Sekali, bukan sekali per gambar per job: lihat set_dimasukkan().
    dimasukkan = set_dimasukkan(data)
    ditugaskan = set()
    kartu = []
    for tid, t in data["tugas"].items():
        g = [k for k in (t.get("gambar") or []) if k in semua]
        ditugaskan.update(g)
        n_label = sum(1 for k in g if k in berlabel)
        # Hasil auto-label di dalam job INI yang belum diperiksa manusia.
        # Dulu hanya kartu BATCH yang menghitungnya, jadi hasil auto-label yang
        # dijalankan atas sebuah job tak punya satu pun jejak di papan: satu-
        # satunya cara menemukannya adalah membuka tiap job lalu kebetulan
        # melihat tab "Belum diverifikasi" di dalamnya.
        n_dicek = sum(1 for k in g if k in dk)
        n_dataset = sum(1 for k in g if k in dimasukkan)
        # SELESAI menuntut seluruhnya sudah DIKERJAKAN, bukan cuma sudah
        # dimasukkan. Memasukkan gambar yang belum dilabeli ke dataset memang
        # bisa — kadang memang itu yang dimaksud — tetapi kartunya lalu pindah
        # ke kolom Dataset dan menyatakan 100% untuk pekerjaan yang 0%
        # dikerjakan, bertentangan dengan halaman rinciannya sendiri.
        keadaan = (SELESAI if g and n_dataset == len(g) and n_label == len(g)
                   else JALAN if n_label else BARU)
        # Judulnya disusun judul_job, bukan di sini: "Kirim ke projek lain"
        # memakai aturan yang sama untuk menamai batch di tujuan, dan dua
        # salinan aturan itu sudah pernah menyimpang.
        judul = judul_job(t, g, bd)
        kartu.append({
            "id": tid, "pelabel": t.get("pelabel", ""),
            # Job yang seluruh gambarnya sudah tidak ada di disk. Ia menetap di
            # kolom "Dikerjakan" selamanya dengan 0 dari 0, dan tidak ada apa
            # pun di kartunya yang menjelaskan kenapa. Disebutkan, bukan
            # disembunyikan: yang menyembunyikannya membuat pemiliknya tidak
            # punya jalan membubarkannya.
            "hilang": bool(t.get("gambar")) and not g,
            "n_asal": len(t.get("gambar") or []),
            "judul": judul,
            "dibuat": t.get("dibuat", ""), "catatan": t.get("catatan", ""),
            "jumlah": len(g), "berlabel": n_label, "dicek": n_dicek,
            "di_dataset": n_dataset, "keadaan": keadaan,
            "persen": round(n_label * 100 / len(g)) if g else 0,
        })
    # Urutan kartu. "terbaru" bawaannya, karena pekerjaan yang baru dibagi
    # itulah yang paling sering dicari sesudah membaginya.
    URUT = {
        "terbaru": (lambda k: k["dibuat"], True),
        "terlama": (lambda k: k["dibuat"], False),
        "maju": (lambda k: k["persen"], True),
        "tertinggal": (lambda k: k["persen"], False),
        "pelabel": (lambda k: k["pelabel"].lower(), False),
        "terbanyak": (lambda k: k["jumlah"], True),
    }
    kunci_urut, turun = URUT.get(urut, URUT["terbaru"])
    kartu.sort(key=kunci_urut, reverse=turun)
    # Belum ditugaskan = belum dibagi ke siapa pun DAN belum masuk dataset.
    # Gambar yang sudah masuk dataset (mis. ekspor Roboflow yang auto-masuk, atau
    # hasil "Masukkan ke dataset") pekerjaannya sudah selesai — tempatnya tab
    # Dataset, bukan antrean "belum ditugaskan". Tanpa syarat kedua, unggahan
    # dataset jadi tetap nangkring di kolom pertama padahal tak perlu dibagi.
    belum = sorted(k for k in (semua - ditugaskan) if k not in dimasukkan)

    # Yang belum ditugaskan dikelompokkan per UNGGAHAN, bukan disebut sebagai
    # satu angka gabungan. Satu angka 378 tidak memberi tahu apa pun tentang
    # asalnya: satu unggahan besar dan lima unggahan kecil terlihat sama, dan
    # keputusan membaginya justru hampir selalu per unggahan.
    kelompok: dict[str, int] = {}
    # Berapa di antaranya yang SUDAH dianotasi tetapi belum dimasukkan. Gambar
    # seperti itu pekerjaannya sudah selesai tetapi tidak pernah lewat job,
    # jadi tidak ada halaman job yang bisa memasukkannya borongan — dan satu
    # per satu pun tidak bisa, karena halaman Dataset justru belum memuatnya.
    #
    # Syaratnya harus sama persis dengan belum_ditugaskan_siap(). Tombol yang
    # menghitung dengan aturan sendiri akan menawarkan "masukkan 2" lalu
    # rutenya menjawab tidak ada apa-apa untuk dimasukkan.
    siap_kelompok: dict[str, int] = {}
    # Berapa di antaranya hasil auto-label yang BELUM diperiksa manusia.
    # Tanpa angka ini, menjalankan "Auto-label semua" pada sebuah unggahan
    # tidak meninggalkan jejak apa pun di kartunya: tak ada yang menunjukkan
    # ada pekerjaan verifikasi yang menunggu, dan tak ada jalan menuju
    # gambar-gambarnya kecuali membaginya jadi job lebih dulu.
    dicek_kelompok: dict[str, int] = {}
    for k in belum:
        b = bd.get(k) or ""
        kelompok[b] = kelompok.get(b, 0) + 1
        if k in berlabel and k not in dimasukkan:
            siap_kelompok[b] = siap_kelompok.get(b, 0) + 1
        if k in dk:
            dicek_kelompok[b] = dicek_kelompok.get(b, 0) + 1
    belum_batch = sorted(
        ({"batch": nama, "n": n, "siap": siap_kelompok.get(nama, 0),
          "dicek": dicek_kelompok.get(nama, 0)}
         for nama, n in kelompok.items()),
        key=lambda x: (x["batch"] == "", -x["n"], x["batch"]))

    # Ringkasan per orang, dan inilah yang paling sering ditanyakan: si aditya
    # sudah berapa persen. Dijumlahkan dari kartunya, bukan dihitung ulang,
    # supaya angka di ringkasan dan angka di kartu tidak pernah berbeda.
    orang: dict[str, dict] = {}
    for k in kartu:
        o = orang.setdefault(k["pelabel"], {"pelabel": k["pelabel"], "job": 0,
                                            "jumlah": 0, "berlabel": 0,
                                            "di_dataset": 0})
        o["job"] += 1
        for f in ("jumlah", "berlabel", "di_dataset"):
            o[f] += k[f]
    for o in orang.values():
        o["persen"] = round(o["berlabel"] * 100 / o["jumlah"]) if o["jumlah"] else 0
    per_pelabel = sorted(orang.values(),
                         key=lambda o: (-o["jumlah"], o["pelabel"]))

    # Anggota yang sudah diterima tetapi belum kebagian satu gambar pun.
    # Mereka tidak muncul di mana-mana sebelumnya: ringkasan orang dirakit
    # dari kartu tugas, dan orang tanpa tugas tidak punya kartu. Akibatnya
    # pemilik projek mengundang seseorang, mengira itu sudah memberinya
    # pekerjaan, dan yang diundang membuka papan yang kosong tanpa satu pun
    # keterangan kenapa.
    punya_tugas = {k["pelabel"] for k in kartu}
    tanpa_tugas = sorted(a for a in data["anggota"] if a not in punya_tugas)

    # Kartu kolom Dataset untuk gambar yang masuk dataset TANPA lewat job: ekspor
    # dataset jadi (Roboflow) yang auto-masuk, atau "Masukkan ke dataset"
    # borongan. Dikelompokkan per UNGGAHAN — judulnya nama sumber datasetnya
    # (dari data.yaml) dengan tanggal/jam unggahannya. Yang lewat job sudah punya
    # kartunya sendiri di kolom ini (keadaan "selesai"), jadi dikecualikan di
    # sini supaya tak dihitung dua kali. Konsepnya sama dengan kartu job, hanya
    # sumbernya unggahan dataset, bukan pembagian tugas.
    ds_batch: dict[str, int] = {}
    # Waktu MASUK dataset yang paling awal per batch (kunci -> "%Y-%m-%d %H:%M"
    # dari data["dataset_waktu"]). Paling awal, bukan terakhir: kartunya
    # menyatakan KAPAN unggahan itu masuk, bukan kapan terakhir disentuh —
    # menambah gambar ke batch yang sama tak menggeser tanggalnya maju. Berkas
    # lama tanpa catatan waktu mengembalikan "" dan kartunya tampil tanpa
    # tanggal, bukan gagal.
    dw = data.get("dataset_waktu") or {}
    ds_waktu: dict[str, str] = {}
    for k in semua:
        if k in ditugaskan or k not in dimasukkan:
            continue
        b = bd.get(k) or ""
        ds_batch[b] = ds_batch.get(b, 0) + 1
        w = dw.get(k)
        if w and (b not in ds_waktu or w < ds_waktu[b]):
            ds_waktu[b] = w
    dataset_kartu = sorted(
        ({"sumber": sumber_impor, "batch": nama, "jumlah": n,
          "dibuat": ds_waktu.get(nama, "")}
         for nama, n in ds_batch.items()),
        key=lambda x: (x["batch"] == "", -x["jumlah"], x["batch"]))

    return {
        "urut": urut if urut in URUT_PAPAN else "terbaru",
        "belum_ditugaskan": len(belum),
        "belum_batch": belum_batch,
        "belum_siap": sum(siap_kelompok.values()),
        "kartu": kartu,
        "dataset_kartu": dataset_kartu,
        "per_pelabel": per_pelabel,
        "tanpa_tugas": tanpa_tugas,
        "n_dataset": sum(1 for k in semua if di_dataset(data, k)),
        "n_semua": len(semua),
        "n_berlabel": len(berlabel & semua),
    }
