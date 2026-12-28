"""
Sesi per akun.

Inti dari aplikasi ini dipakai bersama: setiap akun punya folder dataset,
hasil pindai, dan cache thumbnail sendiri. Tanpa pemisahan ini, satu orang
mengganti folder akan mengubah tampilan semua orang.

Sesi disimpan di memori, jadi hilang saat proses restart dan semua orang
login ulang. Itu disengaja — tidak ada sesi menggantung yang tidak bisa
dicabut.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import pickle
import secrets
import shutil
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .config import FOLDER_INTERNAL, Settings
from .env import env
from .log import catat
from .security import safe_slug
from .services import annotations, scanner

log = catat("labelapp.sesi")


# Penanda perubahan isi projek, dipakai BERSAMA oleh semua sesi.
#
# Tiap sesi memindai projek sekali lalu bekerja dari ingatan. Itu benar selama
# satu orang mengerjakan satu projek, dan salah sejak pekerjaannya dibagi:
# anotasi yang dibuat pelabel tidak pernah terlihat oleh pemilik projek —
# papan kemajuannya membeku di angka saat ia membukanya, dan memuat ulang
# halaman tidak menolong karena yang dimuat ulang cuma tampilannya.
#
# Yang disimpan cuma pencacah per folder. Pemindaian ulang mahal (11 ribu
# gambar butuh detik), jadi ia hanya dijalankan kalau pencacahnya benar-benar
# berubah — dan yang menaikkannya cuma penulisan sungguhan.
# Yang dicatat bukan cuma "ada yang berubah", melainkan GAMBAR MANA. Memindai
# ulang seluruh folder tiap kali orang lain menyimpan terdengar sederhana dan
# tidak bisa dipakai: projek produksi terbesar berisi 11.319 gambar dan sekali
# pindai memakan 5,8 detik. Dengan satu tim yang sedang melabeli, itu berarti
# setiap muat halaman menunggu enam detik.
#
# Riwayatnya dibatasi. Kalau sebuah sesi tertinggal lebih jauh daripada yang
# masih diingat, ia memindai ulang seluruhnya — jarang, dan lebih baik
# daripada menebak apa yang terlewat.
_MAKS_RIWAYAT = 4000
# Berapa konteks navigasi labeler yang diingat satu sesi sekaligus.
MAKS_NAV_BEKU = 4
_cap_ubah: dict[str, int] = {}
_riwayat: dict[str, list] = {}
_kunci_cap = threading.Lock()


def tandai_berubah(src, gambar=None) -> None:
    """Catat bahwa anotasi sebuah gambar berubah.

    `gambar` boleh None untuk perubahan yang tidak bisa disebut per berkas —
    itu memaksa pemindaian ulang penuh bagi sesi yang tertinggal.
    """
    k = str(Path(src).resolve())
    with _kunci_cap:
        n = _cap_ubah.get(k, 0) + 1
        _cap_ubah[k] = n
        r = _riwayat.setdefault(k, [])
        r.append((n, str(Path(gambar).resolve()) if gambar else None))
        if len(r) > _MAKS_RIWAYAT:
            del r[:len(r) - _MAKS_RIWAYAT]
    # Menulis anotasi / menandai latar mengubah angka "sudah dilabeli" di kartu
    # & sidebar; buang cache survei projek itu supaya tak tertinggal (lazy impor,
    # projek meng-impor session hanya lazy juga -> tak ada siklus).
    try:
        from .services import projek
        projek.lupakan_survei(src)
    except Exception:                                   # noqa: BLE001
        pass


def cap_sekarang(src) -> int:
    with _kunci_cap:
        return _cap_ubah.get(str(Path(src).resolve()), 0)


def sidik_disk(src) -> tuple[int, int, int]:
    """
    Tanda tangan murah isi folder: (jumlah berkas, mtime terbaru, total byte).

    `_cap_ubah` di atas hanya tahu perubahan yang ditulis APLIKASI INI. Berkas
    yang disunting dari luar — AnyLabeling desktop lewat tombol Desktop di
    kartu, salin-tempel, rsync — tidak menaikkannya sama sekali, jadi
    `segarkan()` melewatinya tanpa sadar. Tanda tangan ini yang menangkapnya.

    Sengaja mencatat mtime DAN ukuran: menyunting anotasi bisa menghasilkan
    berkas yang ukurannya sama persis, dan menyalin berkas bisa
    mempertahankan mtime aslinya. Salah satunya berubah pada hampir semua
    perubahan nyata.

    Terukur 1,5 ms untuk 563 berkas dan 8,7 ms untuk 1.437 -- sekitar 6 mikro-
    detik per berkas, jadi projek produksi terbesar (11.319 gambar, ~22.600
    berkas) berada di kisaran 140 ms. Itu harga satu kali muat halaman, jauh
    di bawah 5,8 detik yang dibutuhkan pemindaian penuh.

    Lingkupnya WAJIB sama dengan lingkup scanner (scanner.tersembunyi): ia
    menjadi kunci cache pindai, jadi apa pun yang dihitung di sini tetapi
    tidak dipindai -- atau sebaliknya -- membuat cache dianggap sah padahal
    isinya sudah lain. Itu bukan soal teori: membuang satu batch MEMINDAHKAN
    berkasnya ke `_sampah-gambar/` di dalam projek yang sama, dan karena
    folder itu dulu ikut terhitung, jumlah berkas, total byte, maupun mtime
    terbaru TAK SATU PUN berubah (memindah mempertahankan mtime). Tanda
    tangannya identik, jalur cepat memakai cache lama apa adanya, dan gambar
    yang sudah dibuang tetap hidup di ingatan sesi -- kartunya menolak hilang
    dari papan, "Hapus batch" menjawab 0 terhapus selamanya, dan menyalakan
    ulang server pun tak menolong karena cachenya ada di disk.
    """
    # os.scandir langsung, BUKAN os.walk + os.stat(path lengkap).
    #
    # os.walk sendiri sudah memanggil scandir, lalu entri hasilnya dibuang dan
    # tiap berkas di-stat ulang memakai jalur lengkap. Itu dua kali kerja untuk
    # jawaban yang sama: stat lewat jalur lengkap menelusuri ulang setiap
    # komponen direktori, sedangkan DirEntry.stat() bertanya relatif terhadap
    # direktori yang sudah terbuka.
    #
    # Lingkup dan hasilnya HARUS tetap sama persis: folder berawalan titik dan
    # FOLDER_INTERNAL dilewati, berkas berawalan titik dilewati, symlink
    # direktori tidak ditelusuri (seperti os.walk dengan followlinks=False).
    n = t = s = 0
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
                            if e.name not in FOLDER_INTERNAL and not e.is_symlink():
                                tumpukan.append(e.path)
                            continue
                        st = e.stat()
                    except OSError:
                        continue
                    n += 1
                    s += st.st_size
                    if st.st_mtime_ns > t:
                        t = st.st_mtime_ns
        except OSError:
            continue
    return n, t, s


# Tanda tangan yang dipakai BERSAMA sebentar, khusus untuk segarkan().
#
# Terukur di prod 1 Desember 2026, projek darma/coca-cola (24.827 gambar,
# 44.679 berkas): satu penelusuran 110 ms, dan /api/label-data datang 2.058
# kali dalam 10 menit. Sebagian besar bukan dari orang yang menekan panah,
# melainkan dari extension yang melabeli satu batch lewat API: alurnya
# memuat label-data tiap gambar, menyimpannya, lalu memuat gambar berikutnya.
# Simpanannya sendiri yang menaikkan penanda perubahan, sehingga pemuatan
# berikutnya SELALU menelusuri ulang seluruh folder. 3,4 x 110 ms = ~37% satu
# inti, dihabiskan menjawab pertanyaan yang jawabannya belum berubah -- dan
# ongkos itu ikut ditanggung orang yang melabeli manual di projek yang sama.
#
# Yang boleh dibagikan HANYA tanda tangan untuk segarkan(), dan alasannya ada
# di segarkan() sendiri: nilai itu sengaja diambil SEBELUM perubahan diproses,
# supaya kesalahannya berpihak pada satu pemindaian berlebih, bukan pada data
# basi. Nilai dari sedetik lalu tetap memenuhi syarat itu, sebab ia lebih tua,
# tak pernah lebih baru.
#
# periksa_disk() TIDAK memakai ini. Ia justru satu-satunya yang menangkap
# berkas yang ditulis di luar aplikasi (AnyLabeling desktop, rsync, frame
# hasil ekstraksi), dan untuk itu tanda tangannya harus menggambarkan disk
# pada detik itu juga.
_sidik_memo: dict[str, tuple[float, tuple[int, int, int]]] = {}
_kunci_sidik = threading.Lock()
UMUR_SIDIK = 1.0                       # detik


def sidik_disk_segar(src, umur: float = UMUR_SIDIK) -> tuple[int, int, int]:
    """sidik_disk yang boleh menjawab dengan hasil berumur <= `umur` detik."""
    k = str(Path(src).resolve())
    sekarang = time.monotonic()
    with _kunci_sidik:
        ada = _sidik_memo.get(k)
        if ada is not None and sekarang - ada[0] <= umur:
            return ada[1]
    nilai = sidik_disk(src)
    with _kunci_sidik:
        _sidik_memo[k] = (sekarang, nilai)
    return nilai


def berubah_sejak(src, cap: int):
    """
    Gambar yang berubah sesudah `cap`, atau None kalau riwayatnya tidak cukup.

    None berarti "pindai ulang seluruhnya": entah ada perubahan yang tidak
    bisa disebut per berkas, entah sesinya tertinggal lebih jauh daripada yang
    masih diingat.
    """
    k = str(Path(src).resolve())
    with _kunci_cap:
        r = _riwayat.get(k) or []
        if not r or r[0][0] > cap + 1:
            return None
        keluar = set()
        for n, jalur in r:
            if n <= cap:
                continue
            if jalur is None:
                return None
            keluar.add(jalur)
        return keluar


# ----------------------------------------------------- cache hasil pindai
#
# Membuka projek besar memindai SEMUA gambar (buka header + baca label +
# inspect) ke memori; pada projek 30rb gambar itu ~10 detik, dan terulang tiap
# kali projek dibuka di sesi baru (login, ganti projek lalu balik, sesudah
# deploy). Hasil pindai itu disimpan ter-gzip ke disk (projek 30rb ~19 MB) dan
# dimuat ~1,2 detik -> ~8x lebih cepat SELAMA isi folder tak berubah sejak
# pindai terakhir.
#
# Kunci validitas: tanda tangan folder (sidik_disk = jumlah berkas, mtime
# terbaru, total byte). Begitu SATU berkas berubah, tanda tangan berbeda, cache
# DITOLAK, dan folder dipindai ulang -> tak pernah menampilkan data basi. Versi
# dinaikkan kalau bentuk item/logika scanner berubah, supaya cache lama tak
# terpakai lintas-deploy.
#
# Isinya pickle struktur milik aplikasi ini sendiri, ditulis & dibaca hanya oleh
# proses ini di folder server (uploads_root/_scan-cache, di luar git, dilewati
# projek.daftar). Bukan masukan pengguna.
# Versi dinaikkan kalau BENTUK item atau logika pindai/sig berubah -> cache lama
# tak terpakai lintas-deploy (mencegah item basi berformat lama).
# 3: item membawa `flag` (flag tingkat gambar). Cache versi 2 tak punya
# kuncinya, dan memakainya apa adanya membuat saringan flag menjawab "tak ada"
# untuk projek yang cachenya masih lama -- salah yang paling buruk bentuknya,
# sebab ia tampak seperti jawaban yang benar.
# 5: cache versi 4 bisa menyimpan `pts: None`. Bentuk item TIDAK berubah di
# versi ini; nomornya dinaikkan semata untuk MEMBUANG berkas v4 yang sudah
# telanjur beracun. Dua projek produksi terukur 99,8% dan 100% bentuknya
# ber-`pts` None, dan selama berkas itu masih ada tiap buka projek memasang
# None itu kembali -- preview di kisi dataset kosong, dan tak ada yang
# memperbaiki dirinya sendiri. Lihat tulis_cache_pindai/_pasang_geometri.
_CACHE_PINDAI_VER = 5
_CACHE_PINDAI_MIN = 2000            # projek kecil: pindai sudah cepat, tak di-cache
_CACHE_PINDAI_MAKS = 48            # paling banyak sekian berkas cache ditahan


# Kunci geometri di dalam sebuah bentuk. `pts` SIAP GAMBAR (rectangle sudah
# mekar jadi 4 sudut, circle jadi poligon), `pts_asli` apa adanya di berkas.
# Keduanya dipisahkan dari cache karena merekalah 97 persen isinya.
#
# Diukur pada cache darma/coca-cola (35.874 gambar, 89.637 bentuk):
#
#   utuh                  61,8 MB   dibongkar 5,99 dtk
#   buang pts saja        34,8 MB   dibongkar 5,94 dtk   <- nyaris tak menolong
#   buang pts + pts_asli   1,5 MB   dibongkar 0,22 dtk   <- 27x lebih cepat
#
# Membuang `pts` saja hampir tak berguna walau ukurannya separuh: ongkos
# pickle ditentukan JUMLAH OBJEK, bukan byte. Satu ndarray murah dibongkar,
# sedangkan `pts_asli` yang list-of-list itu puluhan ribu objek Python.
GEOMETRI = ("pts", "pts_asli")


def _geometri_lengkap(items) -> bool:
    """True kalau SETIAP bentuk di `items` punya geometri yang terpakai.

    Hilangnya geometri tidak boleh diterka dari jalur mana item itu datang.
    `scanner.scan` memakai ulang item dari petanya APA ADANYA, jadi daftar
    hasil pindai bisa bercampur: yang berubah dibaca ulang (bergeometri),
    yang tidak dipakai ulang dari cache ramping (tanpa geometri). Dulu jalur
    itu menandai hasilnya "selalu bergeometri", dan dari situ kesalahannya
    menyebar: cache berikutnya ditulis dari daftar campuran itu, `pts: None`
    ikut tersimpan, dan buka berikutnya memasangnya kembali sebagai kalau ia
    titik yang sah.

    Murah: 89.637 bentuk diperiksa dalam hitungan milidetik, dan berhenti di
    bentuk pertama yang kosong.
    """
    for it in items:
        for s in it.get("shapes") or []:
            if s.get("pts") is None:
                return False
    return True


def _lepas_geometri(items):
    """(items tanpa geometri, geometri terpisah). Item aslinya tak disentuh."""
    ramping, geo = [], []
    for it in items:
        sh = it.get("shapes") or []
        geo.append([[s.get(k) for k in GEOMETRI] for s in sh])
        r = dict(it)
        r["shapes"] = [{k: v for k, v in s.items() if k not in GEOMETRI}
                       for s in sh]
        ramping.append(r)
    return ramping, geo


def _pasang_geometri(items, geo) -> bool:
    """Kembalikan geometri ke item. False kalau tak cocok (jangan dipakai).

    Kecocokannya diperiksa SEBELUM apa pun ditulis: panjang daftar item dan
    panjang tiap daftar bentuk harus sama persis. Cache yang tak sinkron
    lebih baik ditolak seluruhnya daripada memasang titik milik gambar lain.
    """
    if geo is None or len(geo) != len(items):
        return False
    for it, g in zip(items, geo):
        sh = it.get("shapes") or []
        if len(g) != len(sh):
            return False
        # Nilai None DITOLAK, tidak dipasang. Cache v4 bisa memuatnya, dan
        # memasangnya mengubah "geometri belum ada" (yang masih bisa dibaca
        # ulang dari berkasnya) jadi "geometri ada, isinya None" -- yang
        # tampak sah bagi setiap pemeriksaan di hulu lalu meledak jauh di
        # hilir, di `s["pts"] * sc` saat menggambar.
        for nilai in g:
            if any(v is None for v in nilai):
                return False
    for it, g in zip(items, geo):
        for s, nilai in zip(it.get("shapes") or [], g):
            for k, v in zip(GEOMETRI, nilai):
                s[k] = v
    return True


def _dir_cache_pindai(settings: Settings) -> Path:
    return Path(settings.uploads_root) / "_scan-cache"


def _berkas_cache_pindai(settings: Settings, src: Path) -> Path:
    """Nama berkas cache, DENGAN nomor versinya ikut di dalam nama.

    Versinya dulu hanya disimpan DI DALAM berkas, dan itu mahal: membuka
    projek berarti membongkar seluruh berkas lebih dulu, baru ketahuan
    versinya sudah lama dan hasilnya dibuang. Pada darma/coca-cola berkas
    itu 59 MB dan membongkarnya 5,5 detik -- lima setengah detik yang
    dibayar tiap kali projek dibuka, untuk hasil yang langsung dilempar.

    Dengan versinya ada di NAMA, cache versi lama sekadar tidak ditemukan:
    harganya nol. Berkas lamanya tetap tersapu _pangkas_cache_pindai yang
    menyisakan sekian berkas terbaru saja.
    """
    h = hashlib.sha1(str(src).encode()).hexdigest()[:16]
    return _dir_cache_pindai(settings) / f"{h}.v{_CACHE_PINDAI_VER}.pkl.gz"


def baca_cache_pindai(settings: Settings, src: Path):
    """(items, names, sigs) dari cache kalau ada & versinya cocok; None kalau
    tidak. TAK dijaga tanda-tangan-folder: pemanggil (load) merekonsiliasi lewat
    peta -> gambar berubah dibaca ulang, sisanya dipakai ulang. `sigs` =
    {path: sig_item} untuk membangun peta itu."""
    p = _berkas_cache_pindai(settings, src)
    try:
        with gzip.open(p, "rb") as f:
            # SATU pickle.load saja. Berkasnya memuat DUA pickle berurutan:
            # bagian ramping dulu, geometri sesudahnya. Membuka projek hanya
            # membutuhkan yang pertama -- terukur 0,22 detik dibanding 5,99
            # detik kalau geometrinya ikut dibongkar. Yang kedua baru dibaca
            # oleh muat_geometri_pindai(), saat memang ada yang memerlukannya.
            d = pickle.load(f)
    except Exception:                                   # noqa: BLE001  (cache opsional)
        return None
    if not isinstance(d, dict) or d.get("v") != _CACHE_PINDAI_VER:
        return None
    items, names, sigs = d.get("items"), d.get("names"), d.get("sigs")
    if (not isinstance(items, list) or not isinstance(names, dict)
            or not isinstance(sigs, dict)):
        return None
    return items, names, sigs, d.get("sig_folder")


def muat_geometri_pindai(settings: Settings, src: Path, items) -> bool:
    """Isi kembali `pts`/`pts_asli` ke `items` dari cache. True kalau berhasil.

    Dipanggil oleh jalur yang benar-benar MEMBUTUHKAN geometri: ekspor,
    pembuatan versi, dan penggambaran. Jalur halaman tidak memanggilnya sama
    sekali -- kisi hanya memakai nama kelas dan jumlah bentuk, dan keduanya
    ada di bagian ramping.

    Terukur 4,78 detik pada projek 35.874 gambar. Itu dibayar sekali, oleh
    pekerjaan yang memang sudah memakan menit, bukan oleh orang yang sekadar
    membuka halaman.
    """
    p = _berkas_cache_pindai(settings, src)
    try:
        with gzip.open(p, "rb") as f:
            pickle.load(f)                       # lewati bagian ramping
            geo = pickle.load(f)
    except Exception:                            # noqa: BLE001
        return False
    return _pasang_geometri(items, geo)


def tulis_cache_pindai(settings: Settings, src: Path, items, names,
                       sig_folder=None, sigs=None) -> None:
    """Tulis hasil pindai + tanda tangan (per-item DAN folder) ke cache (atomik).
    Projek kecil dilewati (pindai sudah cepat). sig_folder dipakai jalur cepat:
    kalau folder tak berubah sama sekali, buka berikutnya memakai item ini tanpa
    menelusuri apa pun."""
    if len(items) < _CACHE_PINDAI_MIN:
        return
    d = _dir_cache_pindai(settings)
    try:
        # Tanda tangan dari pemanggil kalau ada: pemindai sudah men-stat tiap
        # berkas, jadi menghitungnya lagi di sini berarti menelusuri 57 ribu
        # berkas dua kali (0,98 dtk pada coca-cola) untuk jawaban yang sama.
        if sigs is None:
            sigs = scanner.sigs_pindai(items)
        d.mkdir(parents=True, exist_ok=True)
        p = _berkas_cache_pindai(settings, src)
        tmp = p.with_suffix(".gz.tmp")
        ramping, geo = _lepas_geometri(items)
        # Geometri separuh TIDAK ditulis. Lebih baik berkasnya mengaku tak
        # punya geometri -- pembacanya lalu membaca ulang dari berkas anotasi,
        # lambat tetapi benar -- daripada menyimpan `pts: None` yang oleh
        # pembaca berikutnya tak bisa dibedakan dari titik sungguhan.
        if not _geometri_lengkap(items):
            geo = None
        with gzip.open(tmp, "wb", compresslevel=1) as f:
            pickle.dump({"v": _CACHE_PINDAI_VER, "items": ramping,
                         "names": names, "sigs": sigs,
                         "sig_folder": tuple(sig_folder) if sig_folder else None},
                        f, protocol=5)
            # Geometri ditulis SESUDAHNYA, di berkas yang sama. Satu berkas,
            # bukan dua: penggantian namanya tetap atomik, jadi proses yang
            # mati di tengah jalan tidak bisa meninggalkan bagian ramping yang
            # sah berpasangan dengan geometri milik pindaian yang lain.
            pickle.dump(geo, f, protocol=5)
        tmp.replace(p)
        _pangkas_cache_pindai(d)
    except OSError:
        pass                                            # gagal cache != gagal buka


# ---------------------------------------------------------------- tulis latar
#
# Menulis cache pindai itu 3,15 detik pada darma/coca-cola (47,7 MB terkompresi
# dari 154,5 MB pickle), dan tak ada satu pun permintaan yang membutuhkan
# hasilnya. Gunanya cache cuma satu: pemindaian PERTAMA sesudah proses dimulai
# ulang. Jadi membayarnya di jalur permintaan berarti membuat orang menunggu
# tiga detik demi keuntungan yang baru dipetik entah kapan nanti.
#
# Dipindahkan ke satu utas latar, dan SATU, bukan satu per projek: menulis dua
# berkas 48 MB bersamaan hanya memperebutkan disk yang sama. Permintaan yang
# datang saat tulisan sebelumnya belum selesai menggantikan antrean yang
# tertunda untuk projek itu (yang terbaru yang menang), jadi projek yang
# sedang sibuk dilabeli tidak menumpuk puluhan tulisan.
#
# YANG MEMBUATNYA AMAN: isi item bisa berubah di tengah penulisan, sebab jalur
# melabeli mengubah item di tempat. Akibatnya cache bisa memuat bentuk yang
# lebih baru daripada tanda tangan yang tersimpan di sebelahnya -- dan tanda
# tangan itulah yang diperiksa saat cache dipakai, sehingga gambar yang begitu
# DIBACA ULANG dari disk. Cache yang salah karena itu berujung pada kerja
# berlebih, bukan pada data yang salah. Penulisannya sendiri atomik (tulis ke
# .tmp lalu ganti nama), jadi proses yang mati di tengah jalan meninggalkan
# cache LAMA yang utuh, bukan berkas separuh.
_kolam_tulis_cache: ThreadPoolExecutor | None = None
_kunci_tulis_cache = threading.Lock()
_tertunda_cache: dict[str, tuple] = {}
_sedang_tulis: set[str] = set()


def jadwalkan_cache_pindai(settings: Settings, src: Path, items, names,
                           sig_folder=None, sigs=None) -> None:
    """Titipkan penulisan cache ke utas latar. Kembali seketika."""
    global _kolam_tulis_cache
    if len(items) < _CACHE_PINDAI_MIN:
        return
    kunci = str(src)
    with _kunci_tulis_cache:
        _tertunda_cache[kunci] = (settings, src, items, names, sig_folder, sigs)
        if kunci in _sedang_tulis:
            return                      # yang terbaru menang, tak perlu antre
        _sedang_tulis.add(kunci)
        if _kolam_tulis_cache is None:
            _kolam_tulis_cache = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="cache-pindai")
    _kolam_tulis_cache.submit(_kerjakan_tulis_cache, kunci)


def _kerjakan_tulis_cache(kunci: str) -> None:
    try:
        while True:
            with _kunci_tulis_cache:
                tugas = _tertunda_cache.pop(kunci, None)
                if tugas is None:
                    _sedang_tulis.discard(kunci)
                    return
            settings, src, items, names, sig_folder, sigs = tugas
            try:
                tulis_cache_pindai(settings, src, items, names,
                                   sig_folder=sig_folder, sigs=sigs)
            except Exception:                           # noqa: BLE001
                # WARNING, bukan debug. Kegagalan di sini TIDAK menggagalkan
                # permintaan apa pun, jadi dulu dianggap sepele dan dicatat
                # di tingkat yang tak pernah tampil di prod. Akibatnya mahal:
                # 17 Desember 2026 cache dua projek besar tak pernah selesai
                # ditulis (tertinggal sebagai .tmp 2,0 MB dan 71 KB), sehingga
                # TIAP membuka projek memindai ulang dari nol -- terukur
                # "GET /: 48,89 dtk" -- dan tak ada satu baris pun di log yang
                # menyebutkan sebabnya. Yang diam seperti ini justru yang
                # paling lama tak ketahuan.
                log.warning("cache pindai GAGAL ditulis untuk %s; projek ini "
                            "akan dipindai ulang penuh tiap kali dibuka",
                            src, exc_info=True)
    finally:
        # Penandanya SELALU dilepas, apa pun sebab keluarnya.
        #
        # Dulu baris ini hanya melepas kalau tak ada titipan tertunda, dengan
        # anggapan utas ini masih akan mengerjakannya. Itu benar saat keluar
        # lewat `return` di atas, dan SALAH saat keluar karena galat: utasnya
        # pergi, penandanya tertinggal menyala, dan sejak itu SETIAP
        # jadwalkan_cache_pindai() untuk projek itu berhenti di
        # `if kunci in _sedang_tulis: return`. Cache projek itu tak pernah
        # ditulis lagi seumur hidup proses, dan akibatnya tiap membuka projek
        # memindai ulang dari nol.
        #
        # Terjadi di prod 17 Desember 2026 dan terbukti lewat py-spy: utas
        # "cache-pindai_0" HIDUP tetapi MENGANGGUR, dua berkas .tmp
        # tertinggal terpotong (72 KB dan 2,0 MB), dan "GET /" memakan 48,89
        # detik tiap kali. Tak ada satu baris log pun, sebab galatnya
        # ditelan log.debug.
        #
        # Titipan yang tertunda tidak dibuang: utasnya disulut ulang supaya
        # pekerjaan itu tetap dikerjakan, bukan hilang diam-diam.
        with _kunci_tulis_cache:
            _sedang_tulis.discard(kunci)
            sisa = kunci in _tertunda_cache
            if sisa:
                _sedang_tulis.add(kunci)
        if sisa:
            try:
                _kolam_tulis_cache.submit(_kerjakan_tulis_cache, kunci)
            except Exception:                           # noqa: BLE001
                # Kolamnya rusak atau sudah ditutup. Lepaskan penandanya,
                # kalau tidak kita membuat ulang persis macet yang baru
                # diperbaiki di atas.
                with _kunci_tulis_cache:
                    _sedang_tulis.discard(kunci)
                log.warning("tak bisa menyulut ulang penulis cache untuk %s",
                            kunci, exc_info=True)


def tunggu_cache_pindai(batas: float = 10.0) -> bool:
    """Tunggu sampai tak ada tulisan cache yang tertunda. Untuk uji."""
    habis = time.monotonic() + batas
    while time.monotonic() < habis:
        with _kunci_tulis_cache:
            if not _tertunda_cache and not _sedang_tulis:
                return True
        time.sleep(0.02)
    return False


def _pangkas_cache_pindai(d: Path) -> None:
    """Sisakan N berkas cache terbaru; buang sisanya supaya disk tak menumpuk."""
    try:
        # Penulisan yang mati di tengah jalan (mis. server di-restart saat
        # menulis latar) meninggalkan .tmp yatim yang tak akan terpakai lagi.
        # Disapu di sini supaya tidak menumpuk diam-diam di disk yang sudah
        # sesak.
        for x in d.glob("*.gz.tmp"):
            try:
                if time.time() - x.stat().st_mtime > 3600:
                    x.unlink()
            except OSError:
                pass
        berkas = sorted(d.glob("*.pkl.gz"),
                        key=lambda x: x.stat().st_mtime, reverse=True)
    except OSError:
        return
    for x in berkas[_CACHE_PINDAI_MAKS:]:
        try:
            x.unlink()
        except OSError:
            pass


class Bersama:
    """Keadaan yang milik AKUN, bukan milik projek yang sedang dilihat.

    Satu akun kini bisa membuka beberapa projek sekaligus, satu per tab, dan
    tiap projek punya objek Session sendiri (lihat Akun di bawah). Yang tidak
    boleh ikut tergandakan dikumpulkan di sini:

    - Nama tampil, foto, dan peran admin. Kalau tergandakan, menyimpan profil
      di satu tab akan membuat tab lain tetap menampilkan nama lama sampai
      login ulang.
    - Bendera pembatalan. Pembuatan versi dilaporkan kemajuannya dengan kunci
      AKUN (datasets.py, kunci=akun) dan rute pembatalnya tidak membawa nama
      projek, jadi bendera yang tergandakan berarti tombol Batal menekan
      bendera yang tidak sedang dibaca siapa pun.
    """

    def __init__(self, user: str):
        # Peran dibaca sekali saat sesi dibuat. Membacanya ulang di tiap
        # permintaan berarti membuka users.json puluhan kali per halaman.
        self.admin = False
        # Nama tampil dan foto profil dibaca SEKALI saat sesi dibuat, dengan
        # alasan yang sama seperti `admin`: kepala halaman menampilkannya di
        # SETIAP halaman. Keduanya disegarkan di tempat oleh rute profil saat
        # pemiliknya menyimpan, bukan dibaca ulang dari berkas. Bawaannya nama
        # = slug akun (kepala tetap menampilkan sesuatu walau akunnya belum
        # punya nama tampil).
        self.nama = user
        self.foto = ""
        self.split_batal = False
        # Ditekan lewat /api/versi/batal, dibaca thread pembuat versi.
        # Terpisah dari split_batal: keduanya bisa berjalan bersamaan,
        # dan satu bendera untuk dua pekerjaan berarti menghentikan yang
        # satu diam-diam menghentikan yang lain.
        self.versi_batal = False
        self.projek_batal = False


class PindaiProjek:
    """Hasil pindai SATU projek: daftar gambarnya beserta indeks dan capnya.

    Dipisahkan dari Session dengan satu alasan yang terukur. Daftar ini milik
    PROJEK, bukan milik orang yang kebetulan membukanya: isinya diturunkan
    dari disk, dan disk sama untuk semua orang. Tetapi dulu ia disimpan di
    Session, dan Session itu satu per login per projek, sehingga tiga orang
    yang membuka projek yang sama menyimpan tiga salinan identik.

    Diukur di prod 9 Desember 2026, projek darma/coca-cola (29.907 gambar):

        satu salinan             866 MB
        buka pertama kali       12,8 dtk  (tanda tangan folder tak cocok)
        buka dengan cache segar  5,4 dtk

    Dengan enam akun, rumus memorinya jadi perkalian tiga faktor: jumlah akun
    kali projek terbuka tiap akun kali ukuran projek. Proses prod menumpuk
    sampai 10,6 GB dalam lima hari lalu menghabiskan swap, dan halaman yang
    biasanya 12 detik jadi 47 sampai 73 detik.

    LANGKAH INI BELUM MEMBAGIKANNYA. Ia hanya memindahkan keadaannya keluar
    dari Session supaya pembagiannya bisa dipasang terpisah dan diuji
    sendiri; tiap Session masih memegang satu objek ini sendiri, jadi
    perilakunya persis sama seperti sebelumnya.

    Kuncinya tetap threading.Lock, BUKAN RLock, walau objek ini akan dipakai
    bersama. Dua alasan. Pertama, tak ada jalan yang mengambil kunci ini dua
    kali dalam satu utas; yang ditambahkan pembagian hanyalah perebutan
    ANTAR utas, dan Lock biasa menanganinya. Kedua, RLock di Python 3.13
    belum punya locked(), dan locked() itu yang dipakai menjaga kejadian
    termahal di repo ini: kunci sesi yang ditahan melewati `await` pernah
    membekukan seluruh server di 0% CPU sampai direstart. Menukar penjaga itu
    demi reentrancy yang tak dibutuhkan bukan pertukaran yang sepadan.
    """

    # __slots__ ini BUKAN kerapian: tanpa dict per objek, satu projek
    # 29.907 gambar hemat ratusan MB. Konsekuensinya atribut baru HARUS
    # didaftarkan di sini -- lupa sekali, dan tiap pembuatan objeknya melempar
    # AttributeError. Terjadi 17 Desember 2026: `geo_dimuat` ditambahkan tanpa
    # didaftarkan, dan 677 tes gagal sekaligus.
    __slots__ = ("src", "items", "_by_path", "cap", "_sidik", "names",
                 "skeleton", "labelfile", "lock", "disentuh",
                 "kunci_muat", "dimuat_pada", "kunci", "batch", "batch_tanda",
                 "sigs", "geo_dimuat", "_geo_jalan")

    def __init__(self, src: Path | None = None):
        self.src = src
        self.items: list[dict] = []
        # Indeks path->item, dibangun sekali per pemindaian. find() dipanggil
        # sekali PER thumbnail, dan halaman job memuat 11.409 thumbnail dalam
        # satu kali buka; find() yang menyapu seluruh daftar (masing-masing
        # dengan .resolve() = syscall) berarti O(n) per gambar, O(n^2) per
        # halaman, di event loop. Terukur: 90 find() 4,7 dtk, 11.409 find()
        # sekitar 10 menit, dan itulah "loading setengah jam" yang dilaporkan.
        self._by_path: dict[str, dict] = {}
        # Apakah `pts`/`pts_asli` sudah ada di tiap bentuk.
        #
        # Item hasil PINDAI selalu lengkap, jadi bawaannya True. Yang bisa
        # datang tanpa geometri hanyalah item dari cache: sejak cache versi 4
        # geometrinya disimpan terpisah supaya membuka projek tak perlu
        # membongkarnya (0,22 detik, bukan 5,99). Lihat pastikan_geometri.
        self.geo_dimuat = True
        # Sedang diisi utas latar? Didaftarkan di __slots__ dan diberi nilai
        # awal di sini: getattr(..., False) akan selalu menjawab False pada
        # objek ber-__slots__ yang belum pernah menulisinya, sehingga dua utas
        # bisa sama-sama merasa gilirannya.
        self._geo_jalan = False
        # Nilai penanda perubahan saat isi ini dipindai. Lihat _cap_ubah.
        self.cap = 0
        # Tanda tangan folder saat isi ini terakhir dibaca. Lihat sidik_disk:
        # ini yang menangkap perubahan dari LUAR aplikasi, yang tidak pernah
        # menaikkan `cap`.
        self._sidik: tuple[int, int, int] | None = None
        self.names: dict[int, str] = {}
        # Template skeleton projek, dibaca sekali per load(). muat_ulang_item
        # memakainya (lewat kpt_sesi) untuk membaca ulang SATU berkas pose:
        # read_yolo butuh K + nama slot untuk mengelompokkan titiknya.
        self.skeleton: dict = {}
        self.labelfile: Path | None = None
        self.lock = threading.Lock()
        self.disentuh = time.monotonic()
        # Kunci PEMINDAIAN, terpisah dari kunci isi di atas. Gunanya satu:
        # kalau beberapa orang membuka projek dingin yang sama pada saat yang
        # sama, cukup SATU yang memindai dan sisanya memakai hasilnya. Tanpa
        # ini tiga orang membayar 13 detik masing-masing untuk pekerjaan yang
        # identik, dan ketiganya membebani disk bersamaan.
        #
        # Harus kunci yang BERBEDA dari self.lock. segarkan() dan
        # periksa_disk() memanggil load() sambil memegang self.lock; kalau
        # load() mengambil kunci yang sama, utasnya menggantung tanpa pesan.
        # Tidak ada siklus: load() tak pernah mengambil self.lock, jadi
        # urutannya selalu isi -> muat, tak pernah sebaliknya.
        self.kunci_muat = threading.Lock()
        # Kapan pemindaian terakhir SELESAI. Dipakai utas yang baru keluar
        # dari antrean kunci untuk tahu apakah orang di depannya sudah
        # mengerjakan pekerjaan yang ia datang untuk kerjakan.
        self.dimuat_pada = 0.0
        # {path gambar: tanda tangan isi} dari pemindaian terakhir.
        #
        # Inilah yang membuat pemindaian ulang tak perlu menyentuh cache di
        # disk sama sekali selama projeknya masih termuat. Terukur pada
        # darma/coca-cola (29.907 gambar, 57.264 berkas):
        #
        #     baca cache pindai 48 MB      4,46 dtk
        #     sigs_pindai() terpisah       0,98 dtk
        #     scan(peta) inkremental       3,50 dtk
        #     tulis cache pindai           3,15 dtk
        #     sidik_disk                   0,17 dtk
        #                                 ---------
        #     satu pemindaian ulang       12,26 dtk
        #
        # Dua baris teratas membeli apa yang sudah ada di memori: `items` itu
        # HASIL pindai, dan tanda tangannya dihitung di sepanjang pindai.
        # Dengan keduanya disimpan di sini, yang tersisa cuma telusur disk.
        #
        # Basi di sini tidak pernah berarti salah, dan itu yang membuatnya
        # aman: tanda tangan yang tak cocok membuat gambarnya DIBACA ULANG
        # dari disk. Jadi kesalahan apa pun di peta ini berujung pada kerja
        # berlebih, bukan pada data yang salah.
        self.sigs: dict = {}
        # {id(item): kunci gambar}. Kunci gambar itu jalur relatif akar
        # projek, dan untuk satu hasil pindai ia TIDAK PERNAH berubah --
        # tetapi dulu dihitung ulang atas seluruh isi projek di tiap render
        # halaman Anotasi. Terukur pada coca-cola (29.907 gambar): 501,9 ms
        # dari 612,2 ms persiapan halaman itu, dibayar oleh setiap orang,
        # setiap kali. Dikosongkan tiap kali daftar itemnya diganti.
        self.kunci: dict[int, str] = {}
        # {kunci gambar: nama batch}, dan tanda berkas tag saat ia dibangun.
        # Petanya diturunkan dari DUA hal yang jarang berubah: daftar item
        # dan berkas tag. Dulu disusun ulang atas seluruh projek di tiap
        # render; terukur 29,9 ms pada coca-cola, dibayar setiap orang.
        self.batch: dict[str, str] = {}
        self.batch_tanda: tuple | None = None


# Hasil pindai yang DIPAKAI BERSAMA, berkunci path projek yang diselesaikan.
#
# Inilah yang mengubah rumus memorinya. Sebelum ini: jumlah akun kali projek
# terbuka tiap akun kali ukuran projek. Sesudah: jumlah projek terbuka kali
# ukuran projek, ditambah keadaan per-sesi yang cuma hitungan KB (filter,
# posisi, snapshot navigasi). Orang kedua sampai keenam yang membuka projek
# yang sama tidak menambah memori dan tidak memindai apa pun.
#
# Aman karena daftar itu diturunkan dari DISK, dan disk sama untuk semua
# orang. Seluruh titik yang mengubah isinya (it["shapes"], it["issues"] di
# session, scanner, dan annotations) menuliskan keadaan disk, bukan pendapat
# satu pemakai. Malah ada bug yang hilang sendiri: dulu kalau satu orang
# menandai gambar jadi latar, salinan sesi lain tetap basi sampai mereka
# menyegarkan sendiri.
_pindai: dict[str, PindaiProjek] = {}
_kunci_pindai = threading.Lock()
# Berapa lama hasil pindai boleh menganggur sebelum dibuang. Satu projek
# 29.907 gambar itu 866 MB; tanpa batas waktu, satu orang yang membukanya
# lalu pergi menahannya sampai server dimulai ulang. Di prod itu menumpuk
# jadi 10,6 GB dalam lima hari lalu menghabiskan swap.
# 0 mematikan penyapu sama sekali (perilaku sebelum penyapu ada).
UMUR_PINDAI = float(env("UMUR_PINDAI") or 900.0)      # 15 menit
JEDA_SAPU = float(env("JEDA_SAPU") or 300.0)          # diperiksa tiap 5 menit


def pindai_bersama(src: Path) -> PindaiProjek:
    """Hasil pindai projek `src`, dibuat kalau belum ada."""
    k = str(Path(src).resolve())
    with _kunci_pindai:
        p = _pindai.get(k)
        if p is None:
            p = _pindai[k] = PindaiProjek(Path(k))
        p.disentuh = time.monotonic()
        return p


def buang_pindai_menganggur(umur: float = UMUR_PINDAI,
                            dipakai: set[str] | None = None) -> list[str]:
    """Buang hasil pindai yang tak disentuh selama `umur` detik.

    `dipakai` adalah path yang MASIH dipegang sesi hidup; yang ada di sana
    tak pernah dibuang betapapun lama menganggurnya, sebab membuangnya
    berarti sesi itu memindai ulang 12 detik pada permintaan berikutnya.
    """
    batas = time.monotonic() - umur
    hilang = []
    with _kunci_pindai:
        for k, p in list(_pindai.items()):
            if p.disentuh >= batas:
                continue
            if dipakai is not None and k in dipakai:
                continue
            _pindai.pop(k, None)
            hilang.append(k)
    return hilang


class Session:
    """Keadaan satu PROJEK yang sedang dibuka oleh satu akun.

    Dulu satu objek per akun. Kini satu objek per (akun, projek), supaya dua
    tab bisa membuka projek berbeda tanpa saling menggeser; yang memilih
    objek mana yang melayani sebuah permintaan adalah `?ds=` di URL-nya
    (lihat deps.current_session dan SessionStore.tampilan).
    """

    def __init__(self, user: str, settings: Settings,
                 bersama: "Bersama | None" = None):
        self.user = user
        self.settings = settings
        # Keadaan milik akun, DIBAGI dengan tampilan projek lain milik akun
        # yang sama. Medan di bawahnya (admin, nama, foto, dan tiga bendera
        # batal) hanyalah jendela ke objek ini.
        self._bersama = bersama if bersama is not None else Bersama(user)
        self.src: Path | None = None
        # PATH projek yang terbuka, DISIMPAN untuk pulih sesudah server dimulai
        # ulang (deploy): sesi dibangun ulang dengan src=None, lalu dimuat lagi
        # LAZY di permintaan pertama (deps._lupakan_kalau_dicabut). Supaya rute
        # mutasi tak menjawab "belum ada dataset terbuka" pada halaman terbuka.
        self._src_simpan: str | None = None
        # SessionStore pemilik sesi ini (diisi _bangun), supaya load() menyimpan
        # path projek baru tanpa mengikat ke store global (ramah uji).
        self._store = None
        # Akun pemilik tampilan ini, diisi Akun._baru. Dipakai load() untuk
        # memindahkan tampilan ini ke kunci projek yang baru dibukanya.
        self._akun = None
        # Keadaan yang milik PROJEK, bukan milik pemakainya. Lihat
        # PindaiProjek: items, indeks path, cap, tanda tangan folder, daftar
        # kelas, skeleton, berkas label, dan kuncinya semua di sana, dan medan
        # dengan nama yang sama di Session hanyalah jendela ke objek itu.
        self._p = PindaiProjek(None)
        # Snapshot navigasi labeler yang DIBEKUKAN saat masuk dari papan/job.
        # Panah kiri/kanan menyusuri daftar ini, tetap walau gambar dilabeli dan
        # keluar dari filter (mis. "belum dianotasi") -- jadi jumlah tak menyusut
        # dan posisi tak hilang di tengah kerja. Disegarkan saat masuk ulang
        # (keluar ke papan lalu buka lagi). {kunci, nama[], paths[]}. Lihat
        # routers/annotate._nav.
        #
        # BEBERAPA snapshot sekaligus, berkunci konteksnya, bukan satu slot.
        # Dulu satu. Terukur di prod 2 Desember 2026: extension auto-label
        # mengerjakan DUA job bergantian, dan 346 dari 500 permintaan
        # /api/label-data (69%) berganti job dari permintaan sebelumnya.
        # Dengan satu slot, tiap pergantian membuang snapshot yang BARU SAJA
        # dipakai lalu membangunnya ulang atas 24.827 gambar -- terbaca
        # sebagai /api/label-data 2,2 detik, 4.072 kali tercatat lambat.
        # Empat cukup: satu orang jarang memegang lebih dari beberapa
        # konteks, dan tiap entri cuma dua daftar string.
        self._nav_beku: OrderedDict[str, dict] = OrderedDict()
        self.thumbdir = settings.thumb_root / safe_slug(user)
        self.thumbdir.mkdir(parents=True, exist_ok=True)
        self._penempat = None
        # Rencana pembelahan train/valid/test terakhir, beserta diagnosanya.
        # Disimpan supaya lima format ekspor memakai pembelahan yang sama
        # persis, dan supaya dHash yang mahal itu tidak dihitung ulang tiap
        # kali tombol ekspor ditekan.
        self.rencana_split: dict | None = None

    # -- keadaan milik akun --
    #
    # Jendela ke Bersama, bukan salinan. Ditulis sebagai properti supaya 240
    # tempat yang sudah memakai sess.nama / sess.versi_batal / sess.admin
    # tidak perlu diubah satu per satu, dan supaya tidak ada jalur yang
    # diam-diam menulis ke salinan yang tak dibaca siapa pun.

    @property
    def admin(self) -> bool:
        return self._bersama.admin

    @admin.setter
    def admin(self, v) -> None:
        self._bersama.admin = bool(v)

    @property
    def nama(self) -> str:
        return self._bersama.nama

    @nama.setter
    def nama(self, v) -> None:
        self._bersama.nama = v

    @property
    def foto(self) -> str:
        return self._bersama.foto

    @foto.setter
    def foto(self, v) -> None:
        self._bersama.foto = v

    @property
    def split_batal(self) -> bool:
        return self._bersama.split_batal

    @split_batal.setter
    def split_batal(self, v) -> None:
        self._bersama.split_batal = bool(v)

    @property
    def versi_batal(self) -> bool:
        return self._bersama.versi_batal

    @versi_batal.setter
    def versi_batal(self, v) -> None:
        self._bersama.versi_batal = bool(v)

    @property
    def projek_batal(self) -> bool:
        return self._bersama.projek_batal

    @projek_batal.setter
    def projek_batal(self, v) -> None:
        self._bersama.projek_batal = bool(v)

    # -- dataset --

    # ---------------------------------------------------------- jendela
    # Nama-nama ini dipertahankan apa adanya supaya 107 pemanggil `sess.items`,
    # `sess.names`, `sess.lock`, dan seterusnya tidak perlu diubah satu pun.
    # Yang berubah cuma tempat keadaannya disimpan.

    @property
    def items(self) -> list[dict]:
        return self._p.items

    @items.setter
    def items(self, v) -> None:
        self._p.items = v
        # Peta kunci milik DAFTAR yang lama. Membiarkannya berbahaya, bukan
        # sekadar basi: kuncinya id(item), dan id objek yang sudah dibuang
        # bisa dipakai ulang objek baru.
        self._p.kunci = {}

    @property
    def names(self) -> dict:
        return self._p.names

    @names.setter
    def names(self, v) -> None:
        self._p.names = v

    @property
    def cap(self) -> int:
        return self._p.cap

    @cap.setter
    def cap(self, v) -> None:
        self._p.cap = v

    @property
    def _sidik(self):
        return self._p._sidik

    @_sidik.setter
    def _sidik(self, v) -> None:
        self._p._sidik = v

    @property
    def _by_path(self) -> dict:
        return self._p._by_path

    @_by_path.setter
    def _by_path(self, v) -> None:
        self._p._by_path = v

    @property
    def skeleton(self) -> dict:
        return self._p.skeleton

    @skeleton.setter
    def skeleton(self, v) -> None:
        self._p.skeleton = v

    @property
    def labelfile(self):
        return self._p.labelfile

    @labelfile.setter
    def labelfile(self, v) -> None:
        self._p.labelfile = v

    @property
    def lock(self):
        """Kunci isi projek, bukan kunci sesi.

        Begitu PindaiProjek dipakai bersama, kunci inilah yang membuat dua
        orang tak membaca daftar yang sedang ditulis separuh. Sebelum itu pun
        tidak ada ruginya: satu sesi tetap punya satu kunci.
        """
        return self._p.lock

    def load(self, src: Path, pakai_yang_ada: bool = False) -> list[dict]:
        """Pindai folder baru dan buang cache thumbnail folder sebelumnya.

        `pakai_yang_ada` hanya untuk jalur MEMBUKA projek (/setsrc dan
        pemulihan sesudah restart). Di sana, kalau sesi lain sudah memuat
        projek itu, daftarnya dipakai apa adanya tanpa memindai: isinya sama
        karena sama-sama diturunkan dari disk, dan halaman yang merendernya
        memanggil segarkan()/periksa_disk() yang menyusulkan perubahan.

        Bawaannya False, dan itu penting. load() juga berarti "pindai ULANG":
        ia dipanggil /rescan lewat reload(), dan oleh segarkan()/periksa_disk()
        ketika mereka menyimpulkan daftar lamanya tak bisa diselamatkan.
        Memakai daftar yang ada di jalur itu membuat /rescan berhenti melihat
        berkas baru, dan itu persis yang ditangkap
        test_pindai_ulang_menangkap_berkas_baru.
        """
        _src_lama = str(self.src) if self.src else ""
        self.src = Path(src).resolve()
        # Sandarkan ke hasil pindai BERSAMA projek ini. Kalau sesi lain sudah
        # memuatnya, tak ada yang perlu dipindai: daftarnya sudah ada, dan ia
        # sama untuk semua orang karena diturunkan dari disk. Yang tetap
        # dikerjakan di bawah hanyalah bagian per-sesi.
        #
        # TIDAK mengambil kunci di sini, dan itu disengaja. segarkan() dan
        # periksa_disk() memanggil load() SAMBIL memegang kunci yang sama;
        # mengambilnya lagi di sini membuat utasnya menggantung tanpa pesan
        # apa pun. Akibat terburuk tanpa kunci cuma dua orang yang kebetulan
        # membuka projek yang sama pada detik yang persis sama memindai dua
        # kali, dan hasil keduanya identik.
        self._p = pindai_bersama(self.src)
        if pakai_yang_ada and self._p.items and self._p.src == self.src:
            self._lanjutkan_setelah_muat(_src_lama)
            return self.items
        # SATU yang memindai, sisanya memakai hasilnya.
        #
        # `tiba` dicatat SEBELUM mengantre. Kalau saat giliran kita tiba
        # ternyata ada pemindaian yang SELESAI sesudah kita datang, orang di
        # depan sudah mengerjakan persis pekerjaan yang kita antre untuk
        # kerjakan -- hasilnya sama segarnya dengan kalau kita mengulanginya.
        # Ini berlaku juga untuk pindai ULANG: /rescan yang menunggu di
        # belakang /rescan lain tak perlu menelusuri disk dua kali.
        tiba = time.monotonic()
        with self._p.kunci_muat:
            if self._p.dimuat_pada > tiba and self._p.src == self.src:
                self._lanjutkan_setelah_muat(_src_lama)
                return self.items
            return self._muat_sungguhan(_src_lama)

    def _muat_sungguhan(self, _src_lama: str) -> list[dict]:
        """Pemindaian yang sebenarnya. Dipanggil dari load() di bawah
        kunci_muat, jadi hanya satu utas yang menjalankannya per projek."""
        # Dicatat SEBELUM memindai: perubahan yang datang di tengah pemindaian
        # lebih baik memicu satu pemindaian berlebih daripada terlewat.
        self.cap = cap_sekarang(self.src)
        # Tanda tangan folder dihitung LEBIH DULU: dipakai dua kali, sebagai
        # kunci cache pindai DAN sebagai self._sidik di bawah -- satu telusur
        # murah (~0,4 dtk utk 30rb) menggantikan dua. Cache memulihkan hasil
        # pindai ~8x lebih cepat selama folder tak berubah; begitu ada yang
        # berubah, tanda tangan beda -> cache ditolak -> pindai ulang (tak
        # pernah basi). Lihat baca_cache_pindai.
        sig = sidik_disk(self.src)
        # Cache di disk dibaca HANYA kalau projek ini belum ada di memori.
        #
        # Gunanya cache itu satu: menyelamatkan pemindaian pertama sesudah
        # proses dimulai ulang. Selama projeknya masih termuat, `items` di
        # memori adalah hasil pindai yang sama dan tanda tangannya sudah
        # tersimpan di `sigs` -- membaca ulang 48 MB dari disk untuk
        # mendapatkan kembali apa yang sudah dipegang hanya menambah 4,46
        # detik ke tiap pemindaian ulang, dan selama itu orang menunggu.
        # `_by_path` ikut disyaratkan: peta pindai dibangun DARINYA, jadi
        # jalur hangat tanpa indeks bukan jalur hangat.
        hangat = bool(self._p.items and self._p.sigs and self._p._by_path
                      and self._p.src == self.src)
        cache = None if hangat else baca_cache_pindai(self.settings, self.src)
        if cache is not None and tuple(cache[3] or ()) == tuple(sig):
            # JALUR CEPAT: folder tak berubah sejak cache -> pakai item cache apa
            # adanya, tanpa menelusuri/stat ulang (sudah tersortir + terapkan_
            # jenis saat di-cache). ~8x lebih cepat. Dipakai saat buka projek
            # stabil: sesudah restart/deploy tanpa edit, meninjau, atau pindah
            # projek lalu balik.
            items, names = cache[0], cache[1]
            sigs = dict(cache[2])
            # Item ini datang dari cache versi 4: bentuknya lengkap kecuali
            # geometri. Ditandai supaya jalur yang memerlukannya tahu harus
            # memanggil pastikan_geometri() lebih dulu.
            geo_ada = False
        else:
            # Berubah (sedang dilabeli) atau belum ada cache: pindai dengan PETA
            # dari cache -> item tak berubah dipakai ulang, hanya yang berubah/
            # baru dibaca ulang; yang terhapus hilang sendiri (enumerasi dari
            # disk tetap otoritatif). Hasilnya identik dengan pindai penuh.
            peta = None
            if hangat:
                # PETA DARI MEMORI, dan dari indeks path->item yang sudah ada,
                # bukan dengan menyelesaikan 29.907 jalur sekali lagi (itu
                # 1,19 detik sendiri). Nilainya item yang sedang terpakai; yang
                # tanda tangannya masih cocok dipakai ulang apa adanya, yang
                # berubah dibaca ulang jadi objek baru. Pembaca yang sedang
                # memegang daftar lama karena itu tak pernah melihat isi
                # sebuah gambar berubah di bawah tangannya.
                # Geometri dipastikan ADA di item memori sebelum ia jadi
                # peta, dengan alasan yang sama seperti cabang cache di bawah.
                #
                # Kasusnya nyata: projek dibuka lewat jalur cepat, jadi item
                # memori ramping dan `geo_dimuat` masih False. Kalau ada yang
                # menyimpan sebuah gambar beberapa detik kemudian -- sebelum
                # utas latar selesai -- rekonsiliasi ini memakai ulang item
                # ramping itu, dan cache yang ditulis sesudahnya kehilangan
                # geometrinya.
                #
                # Sesudah perbaikan hari ini kehilangan itu tak lagi MERUSAK:
                # cachenya mengaku tak punya geometri, bukan menyimpan None.
                # Tetapi ia tetap mahal, dan memelihara dirinya sendiri:
                # projek 32 ribu gambar lalu membaca 32 ribu berkas tiap kali
                # ekspor atau pembuatan versi meminta geometri, berulang
                # sampai ada yang memindai penuh. Satu pemasangan murah di
                # sini menghentikannya.
                if not self._p.geo_dimuat and muat_geometri_pindai(
                        self.settings, self.src, self._p.items):
                    self._p.geo_dimuat = True
                sigs_lama = self._p.sigs
                peta = {k: (sigs_lama.get(k), it)
                        for k, it in self._p._by_path.items()}
            elif cache is not None:
                # Geometri dipasang ke item cache SEBELUM item itu dijadikan
                # peta. Tanpa ini item yang dipakai ulang masuk ke daftar baru
                # tanpa `pts`, dan karena daftar itu pula yang dituliskan jadi
                # cache berikutnya, kehilangannya jadi ABADI: sekali sebuah
                # projek lewat jalur ini, tiap gambar yang tak berubah
                # kehilangan previewnya untuk seterusnya.
                #
                # Ongkosnya 4,78 detik pada projek 35.874 gambar, dan hanya di
                # jalur ini -- jalur yang memang sudah menelusuri seluruh
                # folder. Jalur cepat (folder tak berubah) tak menyentuhnya,
                # jadi buka projek yang stabil tetap 0,22 detik.
                muat_geometri_pindai(self.settings, self.src, cache[0])
                sigs_lama = cache[2]
                peta = {}
                for it in cache[0]:
                    k = scanner.rp(it)
                    peta[k] = (sigs_lama.get(k), it)
            # Tanda tangan diambil DARI pemindaiannya, bukan dihitung ulang
            # sesudahnya: pemindai sudah men-stat tiap berkas untuk
            # membandingkannya, jadi sigs_pindai() terpisah berarti menelusuri
            # 57 ribu berkas dua kali untuk jawaban yang sama.
            sigs = {}
            items, names = scanner.scan(self.src, peta=peta, sigs_keluar=sigs)
            # DIPERIKSA, bukan diasumsikan. scan() memakai ulang item dari
            # `peta` apa adanya, jadi kelengkapan geometri hasilnya sama
            # dengan kelengkapan petanya -- dan peta bisa datang dari cache
            # ramping. Baris ini dulu berbunyi `geo_ada = True` dengan alasan
            # "hasil pindai selalu bergeometri", dan itulah sumber preview
            # kosong di kisi dataset.
            geo_ada = _geometri_lengkap(items)
            jadwalkan_cache_pindai(self.settings, self.src, items,
                                   names, sig_folder=sig, sigs=sigs)
        # Template skeleton projek untuk pembacaan-ulang per-item (pose). scan()
        # di atas sudah mengelompokkan baris pose sendiri (membaca .tugas.json),
        # jadi ini HANYA untuk jalur muat_ulang_item/annotate yang memanggil
        # read_yolo langsung. Gagal baca = projek biasa, bukan keypoint.
        try:
            from .services import tugas
            skeleton = (tugas.baca_projek(self.src, self.settings.uploads_root)
                        .get("skeleton") or {})
        except Exception:
            skeleton = {}
        # Semua di atas dikerjakan DI LUAR kunci data; yang di bawah ini saja
        # yang memegangnya, dan hanya untuk memasang hasilnya.
        #
        # Inilah yang membuat satu orang memindai tidak lagi membekukan
        # seluruh tim di projek yang sama. Pemindaian 30 ribu gambar makan
        # ~10 detik; memasang hasilnya makan mikrodetik. Keduanya dulu berada
        # di dalam kunci yang sama, jadi tiap pembaca -- setiap /api/label-data,
        # setiap /api/simpan, setiap muat halaman -- menunggu sepanjang
        # pemindaiannya.
        #
        # Dipasang BERSAMAAN, bukan satu-satu. `items` dan `names` saling
        # bergantung: nama kelas dibaca lewat indeks ke `names`, jadi pembaca
        # yang kebetulan menangkap items baru dengan names lama akan
        # menampilkan kelas yang salah pada gambar yang benar.
        with self.lock:
            self.items, self.names = items, names
            # Dipasang bersama items: penanda ini harus selalu menggambarkan
            # DAFTAR YANG SEDANG DIPEGANG, bukan daftar sebelumnya. Item hasil
            # pindai lengkap; item dari jalur cepat cache belum bergeometri.
            self._p.geo_dimuat = geo_ada
            self._p.sigs = sigs
            perlu_geo = not geo_ada
            self.skeleton = skeleton
            self._bangun_indeks()
            # Tanda tangan yang SAMA dengan kunci cache di atas: "isi folder
            # saat items terakhir dibaca". Tak dihitung ulang -- sig di atas
            # sudah itu.
            self._sidik = sig
            # Ditandai SESUDAH daftarnya lengkap: utas yang menunggu di antrean
            # hanya boleh memakai hasil yang sudah jadi.
            self._p.dimuat_pada = time.monotonic()
        # DI LUAR kunci: utasnya hanya membaca `items` dan menulis ke dalam
        # bentuk yang sudah ada, jadi ia tak perlu kunci ini -- dan menyulut
        # utas sambil memegang kunci sesi adalah cara termudah membekukan
        # server, yang di repo ini pernah terjadi.
        if perlu_geo:
            self._isi_geometri_di_latar()
        self._lanjutkan_setelah_muat(_src_lama)
        return self.items

    def _lanjutkan_setelah_muat(self, _src_lama: str) -> None:
        """Bagian load() yang milik SESI INI, bukan milik projeknya.

        Dipanggil kedua jalur: sesudah memindai, dan sesudah menyandar ke
        hasil pindai yang sudah dimuat sesi lain. Isinya harus tetap
        dikerjakan di jalur kedua -- menyandar ke daftar orang lain tidak
        berarti mewarisi penempat, snapshot navigasi, atau rencana split
        mereka.
        """
        # Penempat memegang jumlah gambar per split saat ia dibuat. Setelah
        # pemindaian ulang angka itu sudah usang, jadi dibuang — kalau tidak,
        # penambahan berikutnya membagi berdasarkan keadaan yang sudah lewat.
        self._penempat = None
        # Projek baru -> konteks navigasi labeler lama tak berlaku.
        self.nav_lupakan()
        # Rencana split dibuang HANYA saat projeknya berganti, bukan di setiap
        # pemindaian ulang.
        #
        # Dulu dibuang di sini tanpa syarat, dengan alasan "rencana lama
        # menyebut nama berkas yang mungkin sudah tidak ada". Alasan itu tidak
        # bertahan: export.bagi_split mencari `peta.get(nama)` per gambar yang
        # ADA, jadi nama yang sudah lenyap tidak pernah ditanyakan, dan gambar
        # yang belum tercakup jatuh ke aturan cadangan dengan sendirinya.
        #
        # Harganya nyata dan terukur. periksa_disk memanggil load() setiap kali
        # tanda tangan folder bergerak, dan di projek yang sedang dilabeli satu
        # tim itu terjadi berkali-kali dalam semenit. Akibatnya: splitting
        # anti-bocor yang baru saja dijalankan hilang hanya karena halaman
        # Versi dimuat ulang, wizard melaporkan "belum dijalankan", dan
        # pemeriksaan isi 35 ribu gambar harus diulang dari nol untuk hasil
        # yang sama persis. Yang hilang bukan cuma waktu: orang yang sudah dua
        # kali mengulangnya akan memilih "Acak cepat", dan kebocoran yang
        # ditutup splitting itu terbuka lagi.
        #
        # Berapa gambar yang belum tercakup dilaporkan ke wizard lewat
        # /api/split/rencana, jadi rencana yang tertinggal di belakang
        # datasetnya tetap kelihatan -- bukan diam-diam dipakai.
        if str(self.src) != _src_lama:
            self.rencana_split = None
        self.reset_thumbs()
        annotations.write_label_file(self)
        # Projek sudah dimuat -> stash tak perlu lagi. Dan kalau projeknya BEDA
        # dari sebelumnya, catat ke penyimpanan sesi supaya sesudah restart
        # ingat projek yang terbuka. Hanya saat BERUBAH: muat ulang projek yang
        # sama (segarkan) tak perlu menulis _sesi.json.
        self._src_simpan = None
        if str(self.src) != _src_lama:
            # Kunci tampilan mengikuti projek yang kini dibukanya, dikerjakan
            # SEBELUM dicatat ke disk supaya yang tersimpan adalah keadaan
            # sesudah perpindahan.
            if self._akun is not None:
                try:
                    self._akun.kunci_ulang(self)
                except Exception:                          # noqa: BLE001
                    pass
            if self._store is not None:
                try:
                    self._store.catat()
                except Exception:                          # noqa: BLE001
                    pass

    def segarkan(self) -> bool:
        """
        Susulkan perubahan yang ditulis sesi lain sejak pemindaian terakhir.

        Dipanggil setiap halaman yang menampilkan isi anotasi: papan, rincian
        job, halaman bagi, grid, kanvas, dan halaman Lihat.

        Yang dibaca ulang HANYA gambar yang benar-benar berubah. Memindai
        seluruh folder tiap kali terdengar sederhana dan tidak bisa dipakai:
        projek produksi terbesar berisi 11.319 gambar, sekali pindai 5,8
        detik, dan dengan satu tim yang sedang melabeli itu berarti setiap
        muat halaman menunggu enam detik.

        Mengembalikan True kalau ada yang disusulkan.
        """
        if self.src is None:
            return False
        cap = cap_sekarang(self.src)
        if self.cap == cap:
            return False
        berubah = berubah_sejak(self.src, self.cap)
        # Sidik diambil SEBELUM perubahan diproses, bukan sesudah. Diambil
        # sesudah, ia merekam keadaan disk yang mungkin memuat perubahan yang
        # TIDAK ikut disusulkan di sini -- mis. ratusan berkas yang ditulis
        # jalur lain di antaranya -- dan periksa_disk() lalu menyimpulkan
        # foldernya tak berubah sehingga pemindaian penuh dilewati dan berkas
        # itu basi di sesi ini selamanya. Diambil lebih dulu, kesalahannya
        # berpihak pada sekali pindai berlebih, bukan pada data yang hilang.
        sidik_awal = sidik_disk_segar(self.src)
        # Jalur murah (membaca ulang gambar yang berubah) memang mengubah isi
        # item DI TEMPAT, jadi ia tetap di dalam kunci. Jalur PENUH tidak:
        # pemindaiannya lama dan tak boleh menahan pembaca, jadi ia ditandai
        # di sini dan dijalankan di luar.
        penuh = False
        with self.lock:
            # `cap` juga milik projek, jadi sesi yang mengantre di belakang
            # sesi lain sering mendapati pekerjaannya SUDAH dikerjakan. Tanpa
            # pemeriksaan ini, tiap penunggu mengulang penyusulan yang sama --
            # dan kalau riwayat tak bisa menjawab (`berubah is None`, persis
            # keadaan sesudah operasi borongan seperti 650 gambar masuk
            # dataset), yang diulang itu pemindaian PENUH, satu per sesi.
            # Lihat catatan panjang di periksa_disk().
            if self.cap >= cap:
                return True
            if berubah is None:
                penuh = True
            else:
                peta = self._p._by_path
                for jalur in berubah:
                    it = peta.get(jalur)
                    if it is None:
                        # Berkas baru atau terhapus: itu perubahan daftar,
                        # bukan isi, dan cuma pemindaian ulang yang tahu
                        # bentuknya.
                        penuh = True
                        break
                    self.muat_ulang_item(it)
                else:
                    self.cap = cap
                    # Perubahan ini ditulis aplikasi sendiri dan sudah
                    # disusulkan, jadi tanda tangannya ikut disegarkan. Tanpa
                    # baris ini periksa_disk() akan melihat folder yang
                    # "berbeda" sesudah tiap kali melabeli, lalu memicu
                    # pemindaian penuh untuk perubahan yang baru saja diproses
                    # dengan cara murah.
                    self._sidik = sidik_awal
        if penuh:
            self.load(self.src)
        return True

    def kunci_peta(self) -> dict[int, str]:
        """{id(item): kunci gambar} untuk seluruh isi projek.

        Dihitung SEKALI per hasil pindai lalu dipakai ulang. Halaman Anotasi,
        papan, dan pembagian tugas masing-masing membangun peta ini sendiri
        di tiap render; pada coca-cola itu 501,9 ms sekali render, dan ia
        tidak pernah berbeda selama daftar itemnya sama.
        """
        p = self._p
        if not p.kunci and p.items:
            from .services import tag as _tag
            akar = p.src or self.src
            p.kunci = {id(it): _tag.kunci_gambar(akar, it["img"])
                       for it in p.items}
        return p.kunci

    def batch_peta(self) -> dict[str, str]:
        """{kunci gambar: nama batch} untuk seluruh isi projek.

        Dibangun ulang hanya kalau daftar itemnya atau berkas tagnya berubah.
        Tandanya memakai (mtime, ukuran) berkas tag, jumlah item, DAN
        pencacah tulis tag. Tiga yang pertama menangkap perubahan dari luar
        aplikasi; yang keempat menangkap tulisan kita sendiri, dan itu bukan
        pengaman berlebih. Mengganti nama batch "pagi" jadi "sore" tidak
        mengubah ukuran berkas, dan granularitas mtime bisa lebih kasar
        daripada jarak dua penulisan -- tanpa pencacah itu, papan Anotasi
        menampilkan nama batch LAMA sesudah diganti. Terbukti di uji.
        """
        from .services import tag as _tag
        p = self._p
        akar = p.src or self.src
        try:
            st = (_tag._p(akar)).stat()
            tanda = (st.st_mtime_ns, st.st_size, len(p.items),
                     _tag.versi_tulis(akar))
        except OSError:
            tanda = (0, 0, len(p.items), _tag.versi_tulis(akar))
        if p.batch_tanda == tanda:
            return p.batch
        tg = _tag.baca_cepat(akar)
        kd = self.kunci_peta()
        peta: dict[str, str] = {}
        if tg["gambar"]:
            for it in p.items:
                k = kd[id(it)]
                b = _tag.untuk(tg, k)["batch"]
                if b:
                    peta[k] = b
        p.batch, p.batch_tanda = peta, tanda
        return peta

    def kpt_sesi(self) -> dict | None:
        """kpt {K,titik} untuk read_yolo dari template skeleton sesi; None kalau
        projek ini bukan keypoint (lalu read_yolo berperilaku seperti biasa)."""
        t = (self.skeleton or {}).get("titik") or []
        return {"K": len(t), "titik": list(t)} if t else None

    def _isi_geometri_di_latar(self) -> None:
        """Mulai mengisi geometri di utas latar, lalu kembali seketika.

        KENAPA DI LATAR, bukan dibiarkan malas sampai ada yang meminta.
        Geometri dibaca dari 23 tempat di aplikasi ini, dan menambal satu per
        satu berarti cepat atau lambat ada yang terlewat -- lalu jalur itu
        menerima bentuk tanpa titik. Dengan diisi di latar, SETIAP pemanggil
        tetap melihat item yang lengkap beberapa detik kemudian, tanpa satu
        baris pun di sisi mereka yang perlu diubah.

        Yang tetap cepat adalah yang penting: halamannya sendiri. Kisi hanya
        memakai nama kelas dan jumlah bentuk, dan keduanya sudah ada di bagian
        ramping, jadi halaman tampil tanpa menunggu utas ini sama sekali.

        Yang BUTUH kepastian memanggil pastikan_geometri(), yang menunggu
        sampai pengisian ini selesai.
        """
        p = self._p
        if p.geo_dimuat or p._geo_jalan:
            return
        p._geo_jalan = True
        st, src, items = self.settings, self.src, p.items

        def kerja():
            try:
                if muat_geometri_pindai(st, src, items):
                    p.geo_dimuat = True
                    return
                # Cache tak terpakai (hilang, tak sinkron, atau geometrinya
                # kosong). Dulu utas ini berhenti di sini dan `geo_dimuat`
                # tinggal False selamanya -- tak ada yang mencoba lagi, jadi
                # kegagalan sesaat jadi kerusakan tetap. Sekarang dibaca ulang
                # dari berkasnya: lambat, di latar, dan sesudahnya setiap
                # jalur melihat item yang lengkap.
                log.warning("geometri cache tak terpakai untuk %s; dibaca "
                            "ulang dari berkasnya satu per satu", src)
                self._baca_ulang_yang_tak_bergeometri(items)
                p.geo_dimuat = True
            except Exception:                           # noqa: BLE001
                log.warning("gagal mengisi geometri di latar untuk %s", src,
                            exc_info=True)
            finally:
                p._geo_jalan = False

        threading.Thread(target=kerja, daemon=True,
                         name="geo-pindai").start()

    def pastikan_geometri(self, settings) -> None:
        """Pastikan tiap bentuk punya `pts`/`pts_asli`, muat kalau belum.

        WAJIB dipanggil oleh jalur yang membaca geometri untuk BANYAK item
        sekaligus: ekspor, pembuatan versi, pembagian tugas. Jalur halaman
        tidak perlu, dan memang tidak boleh -- kisi hanya memakai nama kelas
        dan jumlah bentuk, dan itulah sebabnya membuka projek jadi cepat.

        Aman dipanggil berkali-kali: sesudah berhasil sekali ia tak berbuat
        apa-apa lagi.

        Kalau cache-nya hilang atau tak cocok, item dibaca ulang dari
        berkasnya satu per satu. Lebih lambat, tetapi TIDAK PERNAH memasang
        geometri yang salah, dan itu urutan prioritas yang benar di sini.
        """
        p = self._p
        if p.geo_dimuat:
            return
        if muat_geometri_pindai(settings, self.src, p.items):
            p.geo_dimuat = True
            return
        log.warning("geometri cache tak terpakai untuk %s; dibaca ulang dari "
                    "berkasnya satu per satu", self.src)
        self._baca_ulang_yang_tak_bergeometri()
        p.geo_dimuat = True

    def pastikan_geometri_item(self, it: dict) -> None:
        """Pastikan SATU item punya geometri. Murah, dan boleh dipanggil selalu.

        Pasangan `pastikan_geometri()` untuk jalur yang hanya menggambar satu
        gambar: kanvas labeler. Jalur itu TIDAK boleh menunggu seluruh projek
        -- 4,78 detik pada projek 35.874 gambar -- tetapi ia juga tidak boleh
        bergantung pada utas latar yang mungkin belum selesai, atau yang sudah
        selesai dengan hasil tak cocok dan tak akan pernah mencoba lagi.

        Itulah yang terjadi sejak deploy 18 Desember 2026: orang menekan
        "Perbaiki", sampai di kanvas beberapa ratus milidetik kemudian,
        mendapat bentuk tanpa `pts`, dan `bentuk_untuk_kanvas` melempar
        KeyError -- 1.520 kali, semuanya terlihat sebagai "Internal Server
        Error" di layar orang yang sedang bekerja.

        Ongkosnya nol kalau geometrinya sudah ada, dan satu berkas kalau
        belum. Dibaca dari berkasnya, bukan dari cache: untuk satu gambar itu
        justru lebih murah daripada membongkar geometri seluruh projek, dan ia
        tetap benar walau cachenya hilang atau tak sinkron.
        """
        if any(s.get("pts") is None for s in (it.get("shapes") or [])):
            self.muat_ulang_item(it)

    def _baca_ulang_yang_tak_bergeometri(self, items=None) -> None:
        """Baca ulang dari berkasnya tiap item yang bentuknya tak bergeometri.

        Jalan terakhir, dipakai saat cache tak bisa dipercaya. Lambat (satu
        berkas per gambar), tetapi tak pernah salah: titiknya datang dari
        berkas anotasi gambar itu sendiri.

        Diperiksa dengan `is None`, bukan `not in`. Cache versi 4 menyimpan
        `pts: None` untuk bentuk yang geometrinya hilang, jadi kuncinya ADA
        sementara isinya tidak -- dan pemeriksaan "kuncinya ada" menyatakan
        item seperti itu sudah beres, lalu melepasnya ke penggambar yang
        mengalikan None dengan skala.
        """
        # Daftarnya boleh diberikan pemanggil. Utas latar memegang daftar
        # yang berlaku saat ia disulut; kalau sementara itu ada pemindaian
        # ulang yang mengganti `self._p.items`, yang harus diisi tetap daftar
        # yang dipegang utas itu -- bukan daftar baru yang bukan urusannya.
        for it in (self._p.items if items is None else items):
            if any(s.get("pts") is None for s in (it.get("shapes") or [])):
                self.muat_ulang_item(it)

    def muat_ulang_item(self, it: dict) -> None:
        """Baca ulang anotasi SATU gambar dari disk.

        `perlu_dicek` ikut disegarkan, dan itu bukan kerapian. Nilai keempat
        dari read_json dulu dibuang ke `_`, sehingga menyimpan sebuah gambar
        membersihkan tandanya DI BERKAS tetapi tidak di ingatan sesi. Dari
        layar: spanduk berubah jadi "Terverifikasi" begitu disimpan, lalu
        kembali jadi "belum diverifikasi" begitu orangnya pindah gambar dan
        kembali lagi, karena jalur pindah gambar membaca ingatan sesi itu.
        Pekerjaannya tidak hilang, tetapi tak ada yang bisa mempercayai
        tandanya.

        Label YOLO (.txt) tak punya tempat menyimpan tanda ini sama sekali,
        jadi di cabang itu ia selalu False, sama seperti saat dipindai.
        """
        try:
            if it.get("yolo"):
                sh = scanner.read_yolo(it["labels"], it["W"], it["H"],
                                       self.names, kpt=self.kpt_sesi())
                _, fl = scanner._gabung_cadangan(it["img"], sh)
                it["shapes"] = sh
                it["issues"] = scanner.inspect(sh, it["W"], it["H"], True)
                it["perlu_dicek"] = False
                # Flag gambar ikut disegarkan. Tanpa ini, menyalakan sebuah
                # flag di kanvas tidak mengubah apa pun di kisi sampai projek
                # dipindai ulang -- saringannya lalu menjawab keadaan lama.
                it["flag"] = fl
            else:
                sh, W, H, pd, fl = scanner.read_json(it["img"].with_suffix(".json"))
                it["shapes"] = sh
                it["issues"] = scanner.inspect(sh, W or it["W"], H or it["H"], True)
                it["perlu_dicek"] = bool(pd)
                it["flag"] = fl
        except Exception:
            it["issues"] = ["berkas anotasi rusak"]
        # Tanda tangan item ini ikut disegarkan. Tanpa ini, pemindaian ulang
        # berikutnya membandingkan berkas yang BARU dengan tanda tangan yang
        # LAMA, menyimpulkan ia berubah, dan membacanya ulang sekali lagi.
        # Akibatnya cuma kerja berlebih untuk satu gambar, bukan data yang
        # salah -- tetapi gambar yang sedang dilabeli justru yang paling
        # sering lewat sini, jadi kerja berlebihnya terus-menerus.
        try:
            self._p.sigs[scanner.rp(it)] = scanner.sig_item(it)
        except (OSError, ValueError, KeyError):
            pass
        self.drop_thumbs_for(it)

    def penempat_tambah(self):
        """
        Penentu letak berkas baru, dipakai bersama sepanjang satu batch.

        Satu seretan folder mengirim ratusan permintaan terpisah. Membuat
        penempat baru di tiap permintaan berarti tiap berkas dibagi seolah ia
        satu-satunya yang ditambahkan, dan seluruhnya akan mendarat di split
        yang sama.
        """
        from .services import tambah
        if self._penempat is None or self._penempat.src != self.src:
            self._penempat = tambah.Penempat(self.src)
        return self._penempat

    def reload(self) -> list[dict]:
        if self.src is None:
            return []
        return self.load(self.src)

    def periksa_disk(self) -> bool:
        """
        Susulkan perubahan, TERMASUK yang ditulis di luar aplikasi.

        Ini yang membuat memuat ulang halaman di peramban setara dengan tombol
        "Pindai ulang" yang dulu ada di atas grid. Tombol itu dibuang karena
        menekan sebuah tombol untuk melihat keadaan yang sebenarnya adalah
        pekerjaan yang tidak perlu diminta ke orang — tetapi membuangnya hanya
        benar kalau memuat ulang halaman memang menggantikannya, dan sebelum
        ini tidak.

        Dua jalur, murah dulu. `segarkan()` menangani yang ditulis aplikasi ini
        sendiri dan cuma membaca ulang gambar yang berubah. Yang tersisa —
        berkas yang disunting AnyLabeling desktop, disalin, atau di-rsync —
        tidak menaikkan `cap` sama sekali, dan itu ditangkap tanda tangan
        folder lalu dijawab dengan pemindaian penuh.
        """
        if self.src is None:
            return False
        berubah = self.segarkan()
        sidik_lama = self._sidik
        sidik = sidik_disk(self.src)
        if sidik == sidik_lama:
            return berubah
        if True:
            # Diperiksa ULANG sebelum memindai, dan ini bukan kehati-
            # hatian berlebih melainkan perbaikan atas kemacetan nyata.
            #
            # Tanda tangan di atas diambil SEBELUM mengantre, sedangkan
            # `_sidik` dan `items` milik PROJEK, bukan sesi ini. Kalau delapan
            # sesi memeriksa projek yang sama dan satu berkas berubah, semuanya
            # melihat tanda tangan yang beda, semuanya mengantre, dan tanpa
            # pemeriksaan ini semuanya memindai ulang -- delapan pemindaian
            # untuk satu perubahan, berurutan, masing-masing memegang kunci
            # yang sama. Terukur di prod 10 Desember 2026: projek 29.907
            # gambar, sekali pemindaian ulang ~7 detik hanya untuk cachenya,
            # dan permintaan yang mengantre mencapai 90 detik.
            #
            # Dua tingkat, murah dulu. `_sidik` yang sudah sama dengan yang
            # kita ambil berarti orang di depan memuat persis isi ini: tak ada
            # yang perlu dikerjakan, tanpa menyentuh disk sama sekali. Kalau
            # ia berbeda TETAPI sudah bergerak sejak kita mengantre, satu
            # telusur murah (~0,15 dtk) menentukan apakah disk memang berubah
            # lagi atau hasil orang di depan sudah menggambarkan keadaan
            # sekarang. Yang tak pernah dilewatkan: kalau tak ada yang memuat
            # apa pun selama kita menunggu, pemindaiannya tetap dijalankan.
            if self._sidik == sidik:
                return berubah
            if self._sidik != sidik_lama and sidik_disk(self.src) == self._sidik:
                return True
        # load() TIDAK dipanggil sambil memegang kunci data, dan itu pokok
        # perbaikannya. Pemindaian 30 ribu gambar makan ~10 detik; selama itu
        # pemegang kunci data membekukan SETIAP pembaca di projek yang sama.
        # Yang menjaga agar tak ada dua pemindaian serentak bukan kunci ini
        # melainkan `kunci_muat` di dalam load(), yang memang untuk itu:
        # orang kedua menunggu di sana lalu memakai hasil orang pertama tanpa
        # memindai ulang. Harganya, dan ini disengaja: halaman yang dirender
        # tepat selama pemindaian berlangsung menampilkan daftar sebelum
        # pemindaian itu. Satu permintaan agak basi jauh lebih baik daripada
        # seluruh tim berhenti sepuluh detik, dan permintaan berikutnya sudah
        # melihat yang baru.
        self.load(self.src)
        return True

    def _bangun_indeks(self) -> None:
        """Petakan path-terselesaikan -> item, sekali per pemindaian.

        muat_ulang_item mengubah isi item DI TEMPAT (objeknya tetap), jadi
        indeks ini tidak basi saat anotasi berubah; hanya penambahan atau
        penghapusan gambar yang mengubah daftar, dan keduanya lewat load()
        penuh yang membangunnya ulang.
        """
        peta: dict[str, dict] = {}
        for it in self.items:
            try:
                peta[scanner.rp(it)] = it
            except (OSError, ValueError):
                continue
        self._by_path = peta

    def nav_ambil(self, kunci: str) -> dict | None:
        """Snapshot navigasi untuk konteks `kunci`, atau None kalau belum ada."""
        b = self._nav_beku.get(kunci)
        if b is not None:
            self._nav_beku.move_to_end(kunci)
        return b

    def nav_simpan(self, kunci: str, beku: dict | None) -> None:
        """Simpan snapshot; `None` membuang yang tersimpan untuk kunci itu."""
        if beku is None:
            self._nav_beku.pop(kunci, None)
            return
        self._nav_beku[kunci] = beku
        self._nav_beku.move_to_end(kunci)
        while len(self._nav_beku) > MAKS_NAV_BEKU:
            self._nav_beku.popitem(last=False)

    def nav_lupakan(self) -> None:
        """Buang semua snapshot (projek berganti)."""
        self._nav_beku.clear()

    def find(self, path: str) -> dict | None:
        """
        Cari item berdasarkan path. Hanya berkas yang ada di dataset yang
        sedang dibuka akun ini yang bisa ditemukan — inilah yang mencegah
        satu akun membaca berkas sembarangan di disk server.

        Lewat indeks path->item, bukan sapuan linear: rute /thumb memanggil
        ini sekali per gambar, dan satu halaman job bisa memuat sebelas ribu
        thumbnail sekaligus.
        """
        try:
            rp = str(Path(path).resolve())
        except (OSError, ValueError):
            return None
        it = self._by_path.get(rp)
        if it is not None:
            return it
        # Jaring pengaman: indeks dibangun di load(), dan kalau suatu jalur
        # menyisipkan item tanpa lewat sana, sapuan lama tetap menemukannya
        # daripada mengembalikan "tidak ada" yang keliru.
        for cand in self.items:
            try:
                if scanner.rp(cand) == rp:
                    self._by_path[rp] = cand
                    return cand
            except (OSError, ValueError):
                continue
        return None

    # -- berkas milik akun --

    def reset_thumbs(self) -> None:
        """Kosongkan berkas milik akun ini.

        Thumbnail SENDIRI tidak lagi di sini — ia dipakai bersama semua akun
        (lihat render.dir_bersama) dan tidak boleh dihapus hanya karena satu
        orang berpindah dataset. Yang tinggal di folder akun cuma labels.txt.
        """
        # Dihapus hanya berkas label milik projek yang sedang ditinggalkan,
        # bukan seluruh isi folder: folder ini milik AKUN, dan sejak satu akun
        # bisa membuka beberapa projek sekaligus, menyapu semuanya berarti
        # membuang daftar kelas projek yang masih terbuka di tab lain.
        self.thumbdir.mkdir(parents=True, exist_ok=True)
        if self.labelfile:
            try:
                Path(self.labelfile).unlink(missing_ok=True)
            except OSError:
                pass
        self.labelfile = None

    def drop_thumbs_for(self, item: dict) -> None:
        """Sapu thumbnail lama sebuah gambar dari cache bersama.

        Ini BUKAN lagi yang membuat cache-nya benar: kunci thumbnail
        diturunkan dari waktu-ubah dan ukuran berkasnya, jadi anotasi yang
        berubah sudah otomatis menghasilkan nama baru dan yang lama tidak
        akan pernah terbaca lagi. Yang dikerjakan di sini cuma membereskan
        berkas yatimnya, supaya ia tidak menumpuk selama server hidup.
        """
        from .services import render

        for f in render.dir_bersama().glob(f"{scanner.item_key(item)}_*.jpg"):
            f.unlink(missing_ok=True)

    def upload_dir(self, ds: str) -> Path:
        """Folder projek tujuan unggahan.

        Nama projeknya dibersihkan dengan aturan yang SAMA seperti halaman
        projek (services.projek.bersihkan_nama), bukan safe_slug. Keduanya
        berbeda pada spasi: safe_slug menggantinya dengan tanda hubung. Projek
        bernama "Coba Alur Baru" karena itu menerima unggahannya ke folder lain
        bernama "Coba-Alur-Baru", dan di halaman projek keduanya muncul sebagai
        dua kartu terpisah tanpa ada yang salah di layar mana pun.

        Nama akun tetap memakai safe_slug: akun memang selalu berupa slug.
        """
        from .services.projek import bersihkan_nama, temukan

        # Nama boleh berbentuk "pemilik/projek" untuk projek yang mengundang
        # akun ini. Tanpa itu, mengunggah dari halaman projek tamu dijawab
        # berhasil tetapi berkasnya mendarat di projek SENDIRI yang kebetulan
        # bernama sama, dan tidak ada satu layar pun yang menyebutkannya.
        # Bentuk "pemilik/projek" hanya sah kalau pemiliknya memang akun ini.
        # Mengunggah berarti mengubah isi projek, dan itu pengelolaan — tamu
        # yang diundang boleh melabeli, tidak boleh menambah gambar. Dulu
        # bentuk ini diterima apa adanya, sehingga tamu menulis berkas ke
        # projek pemiliknya padahal /api/simpan menolaknya untuk gambar yang
        # sama.
        if "/" in (ds or ""):
            pemilik, _, nama = ds.partition("/")
            if bersihkan_nama(pemilik) != safe_slug(self.user):
                # Diarahkan ke nama yang jelas bukan projek siapa pun, supaya
                # kegagalannya terlihat alih-alih mendarat diam-diam di projek
                # lain milik pengunggahnya sendiri.
                return (self.settings.uploads_root / safe_slug(self.user)
                        / bersihkan_nama(ds.replace("/", "-")))
            ds = nama
        return (self.settings.uploads_root / safe_slug(self.user)
                / bersihkan_nama(ds))


# Sesi BERTAHAN melewati restart PROSES (deploy), tetapi dibuang saat mesin
# REBOOT (hard restart). Keduanya dibedakan dari waktu-boot mesin: kalau sesi
# ditulis pada boot yang BERBEDA dari boot sekarang, mesin sudah reboot sejak
# itu -> buang semua (orang login ulang + mendarat di landing). Deploy (ganti
# proses tanpa reboot) -> boot sama -> sesi dipulihkan -> tak perlu login lagi.
#
# Dulu sesi murni di memori (hilang tiap restart). Itu disengaja demi keamanan:
# tak ada sesi menggantung yang tak bisa dicabut. Properti itu DIPERTAHANKAN,
# cuma pemicunya dipindah dari "restart apa pun" ke "reboot mesin" (+ TTL +
# ANNOTATE_SESI_RESET untuk mencabut manual tanpa reboot).
_SESI_TTL_HARI = 30


def _btime() -> int:
    """Waktu-boot mesin (epoch) dari /proc/stat. 0 kalau tak terbaca -> sesi
    tak dipulihkan (aman: jatuh ke perilaku lama, login ulang)."""
    try:
        for baris in Path("/proc/stat").read_text().splitlines():
            if baris.startswith("btime "):
                return int(baris.split()[1])
    except Exception:                                   # noqa: BLE001
        pass
    return 0


# Berapa projek boleh termuat sekaligus untuk satu login. Tiap tampilan
# memegang daftar gambarnya sendiri, jadi angkanya membatasi ingatan, bukan
# jumlah tab: tab ke-lima tetap bekerja, hanya projeknya dipindai ulang (lewat
# cache pindai) karena tampilan yang paling lama tak dipakai sudah dilepas.
MAKS_TAMPILAN = 4


class Akun:
    """Satu login: keadaan akunnya, plus projek-projek yang sedang dibukanya.

    Dulu satu login = satu Session = satu projek, dan di situlah dua tab
    saling menggeser: membuka projek lain di tab kedua mengganti projek yang
    sedang dipakai tab pertama, sehingga tab pertama ditolak dengan "berkas
    tidak dikenal di dataset ini" begitu ia bekerja lagi.

    `tampilan` dikunci dengan PATH projek, dan urutannya adalah urutan
    pemakaian: yang terakhir dipakai berada di ujung. Kunci "" adalah
    tampilan yang belum menyebut projek apa pun, yaitu sesi yang baru login
    dan permintaan lama yang tidak membawa ?ds= di URL-nya.
    """

    def __init__(self, user: str, settings: Settings, bersama: Bersama,
                 ts: float | None = None):
        self.user = user
        self.settings = settings
        self.bersama = bersama
        self._ts = ts or time.time()
        self.tampilan: "OrderedDict[str, Session]" = OrderedDict()
        # Memo "nama projek di URL -> path", beserta waktu penyelesaiannya.
        #
        # Tanpa memo, tiap permintaan ber-?ds= harus menyelesaikan namanya
        # lewat projek.temukan, yang menyentuh disk dan untuk projek undangan
        # juga membaca berkas tugas. Satu halaman job memuat sebelas ribu
        # thumbnail, masing-masing satu permintaan, jadi itu sebelas ribu
        # pembacaan tambahan untuk jawaban yang sama persis.
        #
        # Diselesaikan ulang sesudah TTL supaya projek yang diganti nama,
        # dipindah, atau dicabut haknya tidak terus dilayani dari ingatan.
        self._peta_ds: dict[str, tuple[float, str]] = {}

    TTL_PETA_DS = 60.0

    def kunci_ds(self, ds: str | None) -> str:
        """Path projek yang disebut `ds`, atau "" kalau tak ada/tak sah.

        Penolakan TIDAK dikerjakan di sini. Kalau namanya tak sah, hasilnya
        "" dan permintaan dilayani tampilan terakhir, persis seperti dulu;
        rutenya sendiri yang mengalihkan ke /pilih. Dengan begitu kekeliruan
        di lapisan ini tak pernah berubah menjadi akses yang terbuka.
        """
        ds = (ds or "").strip().strip("/")
        if not ds:
            return ""
        kini = time.time()
        memo = self._peta_ds.get(ds)
        if memo is not None and kini - memo[0] < self.TTL_PETA_DS:
            return memo[1]
        from .services.projek import temukan
        try:
            d = temukan(self.settings.uploads_root, self.user, ds)
        except Exception:                                  # noqa: BLE001
            d = None
        kunci = str(d) if d else ""
        self._peta_ds[ds] = (kini, kunci)
        if len(self._peta_ds) > 32:                        # jangan tumbuh terus
            self._peta_ds.pop(next(iter(self._peta_ds)), None)
        return kunci

    def _baru(self, store: "SessionStore", kunci: str = "",
              src: str | None = None) -> Session:
        sess = Session(self.user, self.settings, self.bersama)
        sess._src_simpan = (src or "").strip() or None
        sess._store = store
        sess._akun = self
        self.tampilan[kunci] = sess
        return sess

    def pakai(self, store: "SessionStore", kunci: str) -> Session:
        """Tampilan untuk kunci itu, dibuat kalau belum ada, lalu ditandai
        baru saja dipakai.

        Kunci "" berarti "projeknya tidak disebut": dilayani tampilan yang
        TERAKHIR dipakai, persis seperti perilaku lama. Itu yang membuat
        jalur yang belum sempat membawa ?ds= tidak putus.
        """
        if not kunci:
            if self.tampilan:
                k = next(reversed(self.tampilan))
                self.tampilan.move_to_end(k)
                return self.tampilan[k]
            return self._baru(store)
        sess = self.tampilan.get(kunci)
        if sess is None:
            # Kuncinya ADALAH path projeknya, jadi tampilan baru lahir sambil
            # menitipkan path itu sebagai "projek yang harus dipulihkan".
            # Jalur pemulihannya sudah ada dan dipakai sesudah deploy
            # (deps._lupakan_kalau_dicabut), berjalan di luar kunci store.
            #
            # Tanpa titipan ini, rute API yang datang ke tampilan yang masih
            # kosong akan menjawab "gambar tidak ada di dataset ini": hanya
            # rute HALAMAN yang memanggil sess.load, dan tampilan bisa kosong
            # bukan cuma di awal, melainkan juga sesudah dilepas karena
            # MAKS_TAMPILAN terlampaui.
            sess = self._baru(store, kunci, kunci)
        else:
            self.tampilan.move_to_end(kunci)
        while len(self.tampilan) > MAKS_TAMPILAN:
            # Yang dilepas hanya DAFTAR GAMBARNYA. Pekerjaan latar yang sedang
            # berjalan memegang objeknya sendiri sehingga tetap selesai, dan
            # bendera batalnya milik akun (lihat Bersama), bukan milik
            # tampilan, jadi tombol Batal tetap sampai.
            self.tampilan.popitem(last=False)
        return sess

    def kunci_ulang(self, sess: Session) -> None:
        """Pindahkan sebuah tampilan ke kunci projek yang baru dimuatnya.

        Tanpa ini, membuka projek lewat /setsrc (yang menyebut PATH, bukan
        nama projek) lalu masuk ke halamannya lewat ?ds= akan menghasilkan
        DUA tampilan untuk satu projek yang sama: yang satu sudah terpindai,
        yang satu kosong dan harus memindai ulang.
        """
        baru = str(sess.src) if sess.src else ""
        if not baru:
            return
        for k, v in list(self.tampilan.items()):
            if v is sess and k != baru:
                del self.tampilan[k]
                lain = self.tampilan.get(baru)
                if lain is not None and lain is not sess:
                    del self.tampilan[baru]
                self.tampilan[baru] = sess
                return
        if baru in self.tampilan and self.tampilan[baru] is sess:
            self.tampilan.move_to_end(baru)

    def srcs(self) -> list[str]:
        """Path projek yang terbuka (atau tersimpan menunggu dimuat), urut
        dari yang paling lama tak dipakai."""
        out = []
        for s in self.tampilan.values():
            sp = str(s.src) if s.src else (s._src_simpan or "")
            if sp and sp not in out:
                out.append(sp)
        return out


class SessionStore:
    """Peta sid (dari cookie) -> Akun, aman dipakai dari banyak thread.

    Satu Akun memegang beberapa Session, satu per projek yang sedang dibuka;
    yang memilih di antaranya adalah `?ds=` pada URL permintaan (lihat
    deps.current_session).

    Dipersistenkan ke berkas (lihat siapkan()) supaya bertahan melewati restart
    proses, kecuali mesin reboot.
    """

    def __init__(self):
        self._data: dict[str, Akun] = {}
        self._lock = threading.Lock()
        self._berkas: Path | None = None

    def _bangun(self, user: str, settings: Settings, ts: float | None = None,
                src: str | None = None,
                srcs: list[str] | None = None) -> Akun:
        # users.json dibaca SEKALI untuk ketiga medan yang dititipkan ke sesi
        # (peran, nama tampil, foto). Akun yang sudah tak ada -> tolak: jangan
        # pulihkan sesi untuk akun yang dihapus.
        from .security import is_admin, load_users
        users = load_users(settings.users_file)
        if user not in users:
            raise ValueError(f"akun {user!r} tidak ada")
        rec = users[user]
        bersama = Bersama(user)
        bersama.admin = is_admin(users, user)
        bersama.nama = (rec.get("nama") or "").strip() or user
        bersama.foto = rec.get("foto") or ""
        ak = Akun(user, settings, bersama, ts)
        # Stash path projek yang terbuka saat sesi ini terakhir disimpan; dimuat
        # LAZY di permintaan pertama (deps._lupakan_kalau_dicabut), bukan di sini
        # -- memuat semua projek saat startup bisa lambat, dan sebagian sesi tak
        # akan pernah dipakai lagi.
        simpan = [x for x in (srcs or []) if (x or "").strip()]
        if (src or "").strip() and src not in simpan:
            simpan.append(src)
        for sp in simpan[-MAKS_TAMPILAN:]:
            ak._baru(self, sp.strip(), sp.strip())
        if not ak.tampilan:
            ak._baru(self)
        return ak

    def siapkan(self, settings: Settings, reset: bool = False) -> None:
        """Dipanggil SEKALI saat startup. Memulihkan sesi yang bertahan dari
        restart proses; mengosongkannya kalau mesin reboot (boot berubah) atau
        `reset` (ANNOTATE_SESI_RESET) diminta -> login ulang + landing."""
        self._berkas = Path(settings.uploads_root) / "_sesi.json"
        if reset:
            self._hapus_berkas()
            return
        try:
            data = json.loads(self._berkas.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or data.get("boot") != _btime():
            self._hapus_berkas()                        # reboot / berkas aneh
            return
        batas = time.time() - _SESI_TTL_HARI * 86400
        pulih: dict[str, Akun] = {}
        for sid, rec in (data.get("sesi") or {}).items():
            if not isinstance(rec, dict) or (rec.get("ts") or 0) < batas:
                continue
            try:
                # `srcs` (banyak projek, satu per tab) ditulis versi ini;
                # `src` (satu projek) ditulis versi sebelumnya dan tetap
                # dibaca supaya deploy tidak memutus sesi yang sedang hidup.
                daftar = rec.get("srcs")
                pulih[sid] = self._bangun(
                    rec.get("user") or "", settings, rec.get("ts"),
                    rec.get("src"),
                    list(daftar) if isinstance(daftar, list) else None)
            except Exception:                           # noqa: BLE001
                continue                                # akun hilang/rusak
        with self._lock:
            self._data.update(pulih)
        if len(pulih) != len(data.get("sesi") or {}):
            self._tulis()                               # buang yang kedaluwarsa

    def _hapus_berkas(self) -> None:
        if self._berkas:
            try:
                self._berkas.unlink(missing_ok=True)
            except OSError:
                pass

    def catat(self) -> None:
        """Simpan keadaan sesi ke disk (dipanggil saat sebuah sesi membuka
        projek baru, supaya PATH-nya ikut bertahan melewati restart). Publik
        karena Session.load memanggilnya; isinya sama dengan _tulis."""
        self._tulis()

    def _tulis(self) -> None:
        """Tulis peta sid->akun ke disk, atomik, chmod 600. sid + akun + waktu,
        PLUS path projek yang terbuka (`src`) -- bukan items (mahal; dipindai
        ulang lewat cache saat dipakai). `src` dipakai memulihkan projek yang
        terbuka sesudah restart supaya rute mutasi tak putus (lihat
        deps._lupakan_kalau_dicabut)."""
        if not self._berkas:
            return
        with self._lock:
            sesi = {}
            for sid, ak in self._data.items():
                rec = {"user": ak.user, "ts": getattr(ak, "_ts", 0) or time.time()}
                # Seluruh projek yang terbuka (atau tersimpan menunggu dimuat),
                # supaya tiap tab menemukan projeknya kembali sesudah deploy.
                daftar = ak.srcs()
                if daftar:
                    rec["srcs"] = daftar
                    # `src` tetap ditulis, berisi yang terakhir dipakai. Ia
                    # satu-satunya yang dimengerti versi sebelumnya, jadi
                    # kembali ke versi lama tidak membuat sesi hilang projek.
                    rec["src"] = daftar[-1]
                sesi[sid] = rec
        # Nama tmp UNIK per penulisan (pid + acak): catat() kini dipanggil tiap
        # sesi BERPINDAH projek, bukan cuma login/logout, jadi dua utas bisa
        # menulis berbarengan. Tmp bersama ".json.tmp" bisa saling menimpa
        # sebelum replace -> _sesi.json korup. Replace-nya tetap atomik.
        tmp = (self._berkas.parent
               / f"{self._berkas.name}.{os.getpid()}-{secrets.token_hex(4)}.tmp")
        try:
            self._berkas.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"boot": _btime(), "sesi": sesi}),
                           encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(self._berkas)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)             # jangan tinggalkan tmp yatim
            except OSError:
                pass
            # gagal persist != gagal login

    def create(self, user: str, settings: Settings) -> tuple[str, Session]:
        sid = secrets.token_urlsafe(32)
        ak = self._bangun(user, settings)
        with self._lock:
            self._data[sid] = ak
            sess = ak.pakai(self, "")
        self._tulis()                                   # di luar lock
        return sid, sess

    def akun(self, sid: str | None) -> Akun | None:
        if not sid:
            return None
        with self._lock:
            return self._data.get(sid)

    def tampilan(self, sid: str | None, kunci: str = "") -> Session | None:
        """Tampilan projek yang melayani sebuah permintaan.

        `kunci` adalah path projek yang disebut URL-nya (dari ?ds=). Kosong
        berarti URL-nya tidak menyebut projek, dan itu dilayani tampilan yang
        terakhir dipakai, sama seperti sebelum satu akun bisa membuka
        beberapa projek sekaligus.
        """
        if not sid:
            return None
        with self._lock:
            ak = self._data.get(sid)
            if ak is None:
                return None
            return ak.pakai(self, kunci or "")

    def get(self, sid: str | None) -> Session | None:
        """Tampilan yang terakhir dipakai. Dipertahankan untuk pemanggil yang
        memang tidak punya URL (uji, dan pemeriksaan "sudah login" di rute
        login/daftar)."""
        return self.tampilan(sid, "")

    def drop(self, sid: str | None) -> None:
        if not sid:
            return
        with self._lock:
            ak = self._data.pop(sid, None)
        if ak:
            # Thumbnail milik AKUN, bukan milik tampilan: satu folder untuk
            # semua projek yang dibuka akun itu, jadi dihapus sekali.
            shutil.rmtree(Path(ak.settings.thumb_root) / safe_slug(ak.user),
                          ignore_errors=True)
            self._tulis()

    def users(self) -> list[str]:
        with self._lock:
            return sorted({a.user for a in self._data.values()})

    def srcs_terbuka(self) -> set[str]:
        """Path projek yang SEDANG dipegang sebuah tampilan, akun mana pun.

        Dipakai penyapu hasil pindai sebagai daftar "jangan disentuh".
        Projek yang ada di sini tak pernah dibuang betapapun lama menganggur,
        sebab membuangnya berarti orang yang masih membukanya memindai ulang
        pada permintaan berikutnya -- persis kebalikan dari yang diinginkan.
        """
        out: set[str] = set()
        with self._lock:
            akun = list(self._data.values())
        for a in akun:
            for sp in a.srcs():
                try:
                    out.add(str(Path(sp).resolve()))
                except OSError:
                    out.add(sp)
        return out


store = SessionStore()
