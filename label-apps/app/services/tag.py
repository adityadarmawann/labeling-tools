"""
Tag dan nama unggahan untuk tiap gambar.

DI MANA DISIMPAN, DAN KENAPA DI SITU
------------------------------------
Satu berkas pendamping `.tag.json` di akar tiap projek, bukan di dalam berkas
anotasi. Tiga alasan, dan ketiganya soal tidak merusak yang sudah ada:

1. Gambar yang belum dilabeli TIDAK punya berkas anotasi sama sekali. Padahal
   justru gambar itulah yang paling perlu ditandai saat diunggah, supaya nanti
   bisa dicari kembali.

2. Berkas `.json` labelme juga ditulis oleh AnyLabeling desktop. Menaruh
   kunci kita sendiri di situ berarti menaruhnya di tempat yang ditulis ulang
   oleh program lain yang tidak tahu kunci itu ada.

3. Menandai seribu gambar berarti menulis seribu berkas kalau disimpan
   per-gambar. Di sini satu tulis saja.

Kuncinya nama berkas RELATIF terhadap akar projek, memakai garis miring maju.
Dataset YOLO menyimpan gambarnya di `images/train/`, jadi nama telanjang saja
bisa bertabrakan antar split.

YANG DISADARI SEJAK AWAL
------------------------
Karena kuncinya nama berkas, mengganti nama gambar di luar aplikasi ini
memutus tautannya. Aplikasi ini sendiri tidak pernah mengganti nama gambar;
yang dipindahkan hanya seluruh foldernya, dan berkas pendamping ini ikut
terbawa karena letaknya di dalam folder itu.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from ..log import catat

log = catat("labelapp.tag")

BERKAS = ".tag.json"
VERSI = 1

# Panjang nama tag dibatasi supaya tidak ada yang menempelkan satu paragraf ke
# dalam kolom yang nanti dirender sebagai pil kecil di grid.
MAKS_TAG = 40
MAKS_TAG_PER_GAMBAR = 20

_kunci = threading.Lock()


def bersihkan_tag(s: str) -> str:
    """Rapikan satu nama tag. Kosong berarti tidak sah."""
    s = " ".join(str(s or "").split())[:MAKS_TAG].strip()
    # Koma dipakai sebagai pemisah di tempat lain (tags.csv saat ekspor), jadi
    # membiarkannya di dalam nama tag membuat berkas itu tidak bisa dibaca lagi.
    return s.replace(",", " ").replace(";", " ").strip()


def _p(ds: Path) -> Path:
    return Path(ds) / BERKAS


def baca(ds: Path) -> dict:
    """Isi berkas pendamping, selalu berbentuk lengkap walau berkasnya rusak."""
    kosong = {"versi": VERSI, "gambar": {}}
    p = _p(ds)
    if not p.is_file():
        return kosong
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # Berkas rusak tidak boleh menggagalkan pembukaan dataset. Tag itu
        # keterangan tambahan; kehilangannya jauh lebih ringan daripada
        # membuat seluruh projek tidak bisa dibuka.
        log.warning("berkas tag rusak, diabaikan: %s", p)
        return kosong
    if not isinstance(d, dict) or not isinstance(d.get("gambar"), dict):
        return kosong
    return {"versi": d.get("versi", VERSI), "gambar": d["gambar"]}


# Simpanan isi berkas tag, berkunci (jalur, mtime, ukuran).
#
# baca() mem-parse JSON penuh tiap dipanggil, dan pada projek prod
# darma/coca-cola berkas itu 3,45 MB. Terukur 55,1 ms sekali baca, dan
# halaman Anotasi memanggilnya di tiap render, dibayar setiap orang.
#
# DUA lapis pembatalan, dan keduanya perlu.
#
# Lapis pertama kunci (mtime, ukuran) berkas: perubahan dari LUAR aplikasi
# tertangkap sendiri tanpa ada yang perlu mengingat membatalkannya.
#
# Lapis kedua pembatalan eksplisit di _tulis. Itu bukan pengaman berlebih:
# granularitas mtime sistem berkas bisa lebih kasar daripada jarak dua
# penulisan, sehingga dua tulis beruntun yang ukurannya kebetulan sama
# menghasilkan (mtime, ukuran) yang IDENTIK -- dan pembacanya menyajikan
# nama batch yang sudah diganti. Terbukti di uji: pasang "pagi" lalu
# "sore" dibaca kembali sebagai "pagi".
_cache: dict[str, tuple[int, int, dict]] = {}
_kunci_cache = threading.Lock()
# Pencacah tulis per projek, dinaikkan tiap _tulis.
#
# (mtime, ukuran) TIDAK cukup sebagai tanda perubahan untuk tulisan kita
# sendiri: mengganti nama batch "pagi" jadi "sore" tak mengubah ukuran, dan
# granularitas mtime bisa lebih kasar daripada jarak dua penulisan. Pemakai
# yang menyimpan petanya sendiri (session.batch_peta) butuh tanda yang PASTI
# berubah, dan ini dia. Terbukti perlu: tanpa ini papan Anotasi menampilkan
# nama batch lama sesudah diganti.
_versi: dict[str, int] = {}


def versi_tulis(ds: Path) -> int:
    """Berapa kali berkas tag projek ini ditulis sejak proses hidup."""
    return _versi.get(str(_p(ds)), 0)
# Beberapa projek sekaligus cukup; tiap entri sebesar berkas tagnya.
MAKS_CACHE = 8


def baca_cepat(ds: Path) -> dict:
    """baca() yang boleh menjawab dari simpanan. HANYA UNTUK MEMBACA.

    Yang dikembalikan objek yang DIPAKAI BERSAMA. Mengubahnya berarti
    mengubah apa yang dilihat pemanggil lain, dan kalau penulisannya lalu
    gagal, simpanannya memegang keadaan yang tidak pernah ada di disk.
    Jalur yang menulis (pasang, rapikan) memakai baca() biasa.
    """
    p = _p(ds)
    try:
        st = p.stat()
        k = str(p)
        tanda = (st.st_mtime_ns, st.st_size)
    except OSError:
        return baca(ds)
    with _kunci_cache:
        ada = _cache.get(k)
        if ada is not None and (ada[0], ada[1]) == tanda:
            return ada[2]
    d = baca(ds)
    with _kunci_cache:
        if len(_cache) >= MAKS_CACHE:
            _cache.clear()
        _cache[k] = (tanda[0], tanda[1], d)
    return d


def _tulis(ds: Path, data: dict) -> None:
    p = _p(ds)
    # Lapis kedua pembatalan: tulisan KITA SENDIRI tak boleh bersandar pada
    # mtime, yang granularitasnya bisa lebih kasar daripada jarak dua tulis.
    with _kunci_cache:
        _cache.pop(str(p), None)
        _versi[str(p)] = _versi.get(str(p), 0) + 1
    tmp = p.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(p)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def kunci_gambar(ds: Path, gambar: Path) -> str:
    """Nama gambar relatif terhadap akar projek, dengan garis miring maju.

    Dipanggil sekali PER GAMBAR di banyak halaman — papan anotasi memanggilnya
    berkali-kali atas seluruh isi projek. Pada projek 11.000 gambar `.resolve()`
    (satu syscall per panggilan) menjadikannya 0,5 detik yang ikut tiap muat
    halaman. Karena `ds` dari sesi dan `gambar` dari pemindaian sudah absolut
    dan sekanonik itu, relative_to langsung hampir selalu berhasil dan memberi
    kunci yang sama; resolve hanya perlu sebagai jaring pengaman saat path
    datang dari luar (mis. symlink), dan itu jarang.
    """
    g, d = Path(gambar), Path(ds)
    try:
        return g.relative_to(d).as_posix()
    except ValueError:
        try:
            return g.resolve().relative_to(d.resolve()).as_posix()
        except ValueError:
            return g.name


def untuk(data: dict, kunci: str) -> dict:
    r = data["gambar"].get(kunci) or {}
    return {"batch": str(r.get("batch") or ""),
            "tag": [t for t in (r.get("tag") or []) if t]}


def pasang(ds: Path, kunci_gambar_daftar: list[str], *, tambah=(), buang=(),
           batch: str | None = None) -> dict:
    """
    Tambah atau buang tag pada sekumpulan gambar sekaligus.

    Satu operasi untuk banyak gambar, bukan satu per satu: menandai hasil satu
    unggahan berarti menyentuh ribuan gambar, dan seribu tulis berkas untuk
    satu klik bukan sesuatu yang pantas.
    """
    tambah = [t for t in (bersihkan_tag(x) for x in tambah) if t]
    buang = {t for t in (bersihkan_tag(x) for x in buang) if t}
    with _kunci:
        data = baca(ds)
        g = data["gambar"]
        for k in kunci_gambar_daftar:
            rec = dict(g.get(k) or {})
            tag = [t for t in (rec.get("tag") or []) if t not in buang]
            for t in tambah:
                if t not in tag:
                    tag.append(t)
            rec["tag"] = tag[:MAKS_TAG_PER_GAMBAR]
            if batch is not None:
                rec["batch"] = bersihkan_tag(batch)
            # Entri yang tidak memuat apa-apa lagi dibuang, supaya berkasnya
            # tidak tumbuh menyimpan barisan kosong selamanya.
            if rec["tag"] or rec.get("batch"):
                g[k] = rec
            else:
                g.pop(k, None)
        _tulis(ds, data)
    return {"n": len(kunci_gambar_daftar), "tag": tambah, "batch": batch}


def saring_buang(data: dict, items: list, ds, *,
                 batch_buang=(), tag_buang=()) -> tuple[list, int]:
    """Buang item yang batch-nya termasuk `batch_buang` ATAU punya salah satu
    `tag_buang`. Dipakai version builder untuk mengecualikan foto web/katalog
    tanpa menyentuh dataset sumber — filter cuma berlaku untuk versi itu.

    Kembalikan (item_tersisa, jumlah_dibuang). Tanpa kriteria apa pun, item
    dikembalikan apa adanya."""
    bb = {str(b) for b in batch_buang if str(b).strip()}
    tb = {bersihkan_tag(t) for t in tag_buang if bersihkan_tag(t)}
    if not bb and not tb:
        return items, 0
    tersisa, dibuang = [], 0
    for it in items:
        r = untuk(data, kunci_gambar(ds, it["img"]))
        if r["batch"] in bb or (tb & set(r["tag"])):
            dibuang += 1
            continue
        tersisa.append(it)
    return tersisa, dibuang


def hitung_untuk_items(data: dict, items: list, ds) -> dict:
    """Sama seperti hitung(), tetapi HANYA menghitung gambar yang ada di
    `items` (isi dataset), bukan seluruh yang pernah ditandai. Itu yang benar
    untuk panel filter version builder: batch/tag yang ditawarkan harus yang
    memang ada di kumpulan yang akan jadi versi."""
    tag: dict[str, int] = {}
    batch: dict[str, int] = {}
    for it in items:
        r = untuk(data, kunci_gambar(ds, it["img"]))
        if r["batch"]:
            batch[r["batch"]] = batch.get(r["batch"], 0) + 1
        for t in r["tag"]:
            tag[t] = tag.get(t, 0) + 1
    return {"tag": dict(sorted(tag.items())),
            "batch": dict(sorted(batch.items()))}


def hitung(data: dict) -> dict:
    """Berapa gambar per tag dan per nama unggahan, untuk saringan di grid."""
    tag: dict[str, int] = {}
    batch: dict[str, int] = {}
    for rec in data["gambar"].values():
        for t in rec.get("tag") or []:
            tag[t] = tag.get(t, 0) + 1
        b = rec.get("batch")
        if b:
            batch[b] = batch.get(b, 0) + 1
    return {"tag": dict(sorted(tag.items())),
            "batch": dict(sorted(batch.items()))}


def rapikan(ds: Path, kunci_yang_ada: set[str]) -> int:
    """
    Buang catatan milik gambar yang berkasnya sudah tidak ada DI DISK.

    Dipanggil saat memindai ulang. Tanpa ini, gambar yang dihapus meninggalkan
    tagnya selamanya, dan angka di saringan menghitung gambar yang tidak bisa
    ditampilkan sama sekali.

    YANG MEMUTUSKAN DISK, bukan `kunci_yang_ada`. Dulu sebaliknya: setiap
    catatan yang tak ada di daftar hasil pindai langsung dibuang, dan daftar
    itu bisa tertinggal (ada cache pindai, ada sesi yang memuat pada saat yang
    keliru, ada kemungkinan berbarengan dengan penyalinan berkas). Akibatnya
    nyata dan permanen: di projek coca-cola, 1.420 gambar yang baru masuk
    pukul 09:41 sampai 09:46 kehilangan nama batchnya pukul 10:18 begitu papan
    Anotasi dibuka, dan log hanya mencatat "1420 catatan tanpa gambar
    dibuang". Tak ada cadangan, tak ada cara mengembalikannya. Empat projek
    terkena, 4.141 gambar.

    `kunci_yang_ada` tetap dipakai, tetapi hanya sebagai PENYARING MURAH:
    catatan yang ada di daftar pasti selamat tanpa menyentuh disk. Sisanya
    yang sedikit itu ditanyakan ke disk satu per satu. Pada keadaan normal
    jumlahnya nol, jadi harganya tidak berubah.
    """
    akar = Path(ds)
    with _kunci:
        data = baca(ds)
        curiga = [k for k in data["gambar"] if k not in kunci_yang_ada]
        if not curiga:
            return 0
        hilang = [k for k in curiga if not (akar / k).exists()]
        selamat = len(curiga) - len(hilang)
        if hilang:
            for k in hilang:
                data["gambar"].pop(k, None)
            _tulis(ds, data)
    if selamat:
        # Inilah kejadian yang dulu menghapus data orang. Dicatat sebagai
        # peringatan supaya kalau daftar pindai tertinggal lagi, kita tahu
        # tanpa harus membandingkan isi disk dengan berkas tag.
        log.warning("tag: %s catatan DIPERTAHANKAN, berkasnya ada di disk "
                    "walau tak ada di daftar pindai", selamat)
    if not hilang:
        return 0
    # Contohnya ikut dicatat: tanpa itu kejadian seperti di coca-cola hanya
    # meninggalkan satu angka, dan menelusurinya jadi mahal sekali.
    log.info("tag dirapikan: %s catatan tanpa gambar dibuang (contoh: %s)",
             len(hilang), ", ".join(hilang[:3]))
    return len(hilang)
