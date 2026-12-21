"""
Dependency bersama untuk semua router.

Tiga hal yang selalu dibutuhkan: setelan, sesi akun yang sedang login, dan
penanda apakah permintaan datang dari mesin server sendiri.
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse

from .config import Settings, get_settings
from .log import catat
from .security import COOKIE_NAME
from .session import Session, store
from . import i18n

log = catat("labelapp.deps")

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


class NeedsLogin(Exception):
    """Halaman HTML tanpa sesi -> dialihkan ke /login (bukan 401 mentah)."""


# Header yang dipasang reverse proxy. Kehadirannya berarti permintaan sudah
# melewati perantara, jadi tidak mungkin benar-benar dari mesin server.
HEADER_PROXY = ("x-forwarded-for", "x-real-ip", "forwarded",
                "x-forwarded-host", "x-forwarded-proto")


def is_local(request: Request) -> bool:
    """
    True kalau permintaan benar-benar dari mesin server sendiri.

    Dua syarat, dan syarat kedua penting:

    1. Alamat soketnya lokal. Sengaja alamat soket, bukan X-Forwarded-For,
       karena header itu bisa dipalsukan klien.
    2. Tidak ada satu pun header proxy. Di belakang nginx pada mesin yang sama,
       SEMUA permintaan datang dari 127.0.0.1 — tanpa syarat ini, tombol yang
       membuka jendela di layar server (AnyLabeling, dialog folder) akan aktif
       untuk siapa saja yang mengakses lewat domain, dan jendelanya muncul di
       monitor fisik server.

    Akibat yang disengaja: kalau kamu sendiri membuka lewat domain, tombol
    desktop juga mati. Untuk memakainya, buka langsung lewat 127.0.0.1 dari
    mesin itu.
    """
    if any(h in request.headers for h in HEADER_PROXY):
        return False
    return bool(request.client) and request.client.host in LOCAL_HOSTS


def sesi_otomatis(request: Request) -> Session | None:
    """
    Login otomatis untuk mode dev, supaya `--reload` tidak memaksa login ulang
    setiap kali kode disentuh.

    Tiga syarat, dan dua terakhir yang membuatnya aman dipasang:

    1. ANNOTATE_DEV_AUTOLOGIN memuat nama akun.
    2. Permintaan datang dari mesin itu sendiri — memakai is_local(), jadi
       permintaan lewat reverse proxy atau dari jaringan tetap ditolak.
    3. Akunnya benar-benar ada di berkas akun.

    Syarat kedua yang penting: kalau setelan ini sampai tersalin ke produksi,
    anggota tim dari jaringan TETAP harus login. Yang bisa memakainya hanya
    orang yang sudah berada di mesin server.
    """
    from .config import get_settings
    from .security import load_users, user_slug

    st = get_settings()
    if not st.autologin or not is_local(request):
        return None
    akun = user_slug(st.autologin)
    if akun not in load_users(st.users_file):
        return None
    sid, sess = store.create(akun, st)
    # Projek yang disebut URL ikut dihormati di sini juga. Tanpa ini, jalur
    # autologin membuat sesi yang belum membuka projek apa pun, lalu rute API
    # menjawab "gambar tidak ada di dataset ini" untuk permintaan yang sudah
    # menyebut projeknya dengan jelas. Terbukti di server dev: halamannya
    # terbuka, tetapi isinya tidak pernah datang.
    ak = store.akun(sid)
    if ak is not None:
        pilih = store.tampilan(sid, ak.kunci_ds(request.query_params.get("ds")))
        if pilih is not None:
            return pilih
    return sess


def _lupakan_kalau_dicabut(sess: Session) -> Session:
    """
    Tutup projek yang HAKNYA sudah dicabut sejak sesi ini memuatnya.

    Hak diperiksa saat projek dibuka, dan sesudah itu tidak pernah lagi:
    seluruh rute bekerja pada `sess.src`/`sess.items` yang sudah tersimpan di
    memori. Sesi tidak punya masa berlaku, jadi mengeluarkan seseorang dari
    projek tidak mengubah apa pun baginya sampai ia menekan keluar sendiri —
    ia tetap bisa membaca, mengunduh ZIP-nya, dan (karena mengeluarkan anggota
    juga membubarkan jobnya, sehingga projeknya kembali tanpa penugasan sama
    sekali) bahkan menulis anotasi ke sana.

    Diperiksa di sini, bukan di tiap rute: rute yang memakai `sess.src` ada
    belasan, dan satu yang lupa memeriksa membuat seluruh pencabutan tidak
    berlaku. Yang dilakukan cuma MELUPAKAN projeknya — rutenya lalu menjawab
    "belum ada dataset terbuka" atau mengalihkan ke daftar projek, sama
    seperti sesi yang memang belum membuka apa-apa.

    Murah untuk projek sendiri: boleh_buka menjawabnya dari bentuk pathnya
    saja, tanpa menyentuh disk.
    """
    # Pulihkan projek yang terbuka tapi hilang dari ingatan: sesudah server
    # dimulai ulang (deploy) sesi dibangun ulang dengan src=None tetapi PATH-nya
    # tersimpan. Dimuat di sini -- murah lewat cache pindai -- supaya halaman
    # yang dibiarkan terbuka melewati deploy tetap bisa menyimpan/membagi/hapus,
    # bukan menjawab "belum ada dataset terbuka". Sekali coba; kalau projeknya
    # sudah tak ada, lupakan stash-nya. Dep ini sync -> jalan di threadpool
    # FastAPI, jadi I/O di sini tidak memblokir event loop.
    if sess.src is None and getattr(sess, "_src_simpan", None):
        from pathlib import Path as _P
        p = _P(sess._src_simpan)
        sess._src_simpan = None
        try:
            if p.is_dir():
                # Pemulihan sesudah restart: sama seperti /setsrc, kalau
                # sesi lain sudah memuat projek ini pakai saja daftarnya.
                sess.load(p, True)
        except Exception:                               # noqa: BLE001
            pass
    if sess.src is None:
        return sess
    from .services.projek import boleh_buka

    st = get_settings()
    try:
        tolak = boleh_buka(sess.src, sess.user, st.uploads_root, st.datasets_root)
    except OSError:
        return sess
    if tolak:
        log.info("projek %s dilupakan dari sesi %s: %s",
                 sess.src, sess.user, tolak)
        sess.src = None
        sess.items = []
    return sess


def _sesi_permintaan(request: Request) -> Session | None:
    """Tampilan projek yang melayani permintaan ini.

    Satu login bisa membuka beberapa projek sekaligus, satu per tab, dan yang
    memilih di antaranya adalah `?ds=` pada URL permintaan. URL yang tidak
    menyebut projek dilayani tampilan yang terakhir dipakai, persis seperti
    perilaku lama, supaya jalur yang belum membawa ds tidak putus.

    Penjagaan hak tidak dipindahkan ke sini: nama yang tak sah atau tak boleh
    dibuka menghasilkan kunci kosong, dan rutenya sendiri yang mengalihkan ke
    /pilih seperti biasa.
    """
    sid = request.cookies.get(COOKIE_NAME)
    ak = store.akun(sid)
    if ak is None:
        return None
    return store.tampilan(sid, ak.kunci_ds(request.query_params.get("ds")))


def current_session(request: Request) -> Session:
    """Sesi akun untuk halaman HTML. Tanpa sesi -> NeedsLogin."""
    sess = _sesi_permintaan(request)
    if sess is None:
        sess = sesi_otomatis(request)
    if sess is None:
        raise NeedsLogin
    return _lupakan_kalau_dicabut(sess)


def current_session_api(request: Request) -> Session:
    """Sesi akun untuk endpoint JSON. Tanpa sesi -> 401 dengan pesan jelas."""
    sess = _sesi_permintaan(request)
    if sess is None:
        sess = sesi_otomatis(request)
    if sess is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            i18n.T("sesi habis — muat ulang halaman lalu masuk lagi"))
    return _lupakan_kalau_dicabut(sess)


def sesi_projek(request: Request, d) -> Session:
    """Tampilan khusus untuk projek `d`, untuk rute yang MEMBUKA projek lewat
    PATH, bukan lewat ?ds=.

    Pemilih projek memanggil /setsrc dengan path, dan URL-nya tidak menyebut
    nama projek apa pun. Tanpa pembantu ini, projek yang baru dipilih dimuat
    ke tampilan yang terakhir dipakai, yaitu tampilan milik TAB LAIN: tab itu
    lalu mendapati projeknya berganti tanpa ia melakukan apa pun, persis
    gejala yang hendak diperbaiki.

    Haknya tetap diperiksa rutenya sendiri (boleh_buka) sebelum dan sesudah
    ini; yang dipilih di sini hanya tampilan mana yang dipakai.
    """
    sess = store.tampilan(request.cookies.get(COOKIE_NAME), str(d))
    return sess if sess is not None else current_session_api(request)


def require_local(request: Request) -> None:
    """Untuk endpoint yang memunculkan jendela di layar server."""
    if not is_local(request):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            i18n.T(
                "hanya bisa dijalankan dari mesin server — jendelanya muncul di layar "
                "server, bukan di layarmu"))


def optional_session(request: Request) -> Session | None:
    """Dipakai rute login/daftar hanya untuk bertanya "sudah login?", jadi
    tampilan mana yang kembali tidak penting di sana."""
    return store.get(request.cookies.get(COOKIE_NAME))


def lewat_https(request: Request) -> bool:
    """
    True kalau permintaan ini sampai lewat HTTPS.

    Di belakang reverse proxy (nginx), uvicorn melihat http di 127.0.0.1; yang
    tahu skema aslinya cuma header X-Forwarded-Proto yang dipasang proxy. Header
    itu hanya bisa dipercaya karena backend di-bind ke 127.0.0.1 (lihat
    env/prod.env): klien luar tak bisa menjangkau uvicorn langsung untuk
    memalsukannya; nginx selalu menimpanya. Dipakai untuk menyetel cookie
    `Secure`: menyetelnya di HTTP polos (dev/lokal) justru membuat peramban
    MEMBUANG cookie-nya, jadi login patah -- karena itu bergantung keadaan.
    """
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    return proto == "https" or request.url.scheme == "https"


def kuki_aman(request: Request) -> bool:
    """Alias niat: cookie sesi dapat bendera Secure hanya saat lewat HTTPS."""
    return lewat_https(request)


def login_redirect(tujuan: str = "") -> RedirectResponse:
    """
    Alihkan ke halaman masuk, membawa tujuan semula.

    Tanpa `next`, tautan undangan lenyap di tengah alurnya sendiri: orang
    menekan tautan dari surel, diminta masuk, lalu mendarat di beranda sebagai
    bukan-anggota — dan tidak ada satu pun layar yang menyebut ada undangan
    tertunda. Ia harus menyalin-tempel tautannya lagi, dan kalau surelnya
    sudah ditutup ia tidak bisa.

    Hanya jalur di dalam aplikasi ini yang dibawa: '//' dan skema apa pun
    dibuang, supaya parameter ini tidak jadi jalan mengarahkan orang ke situs
    lain memakai alamat yang mereka percaya.
    """
    if tujuan.startswith("/") and not tujuan.startswith("//"):
        return RedirectResponse("/login?next=" + quote(tujuan, safe=""),
                                status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)


SettingsDep = Depends(get_settings)
SessionDep = Depends(current_session)
ApiSessionDep = Depends(current_session_api)
LocalOnly = Depends(require_local)

__all__ = ["Settings", "Session", "NeedsLogin", "is_local", "current_session",
           "current_session_api", "sesi_projek", "require_local",
           "optional_session",
           "login_redirect", "SettingsDep", "SessionDep", "ApiSessionDep",
           "LocalOnly"]


async def bodi_json(request) -> dict:
    """
    Bodi JSON sebuah permintaan, selalu berupa dict.

    request.json() melempar kalau bodinya kosong, bukan JSON, atau JSON yang
    sah tetapi bukan objek — misalnya sebuah larik. Dibiarkan, tiap kesalahan
    ketik di sisi pemanggil muncul sebagai 500 Internal Server Error, yang
    membuatnya terlihat seperti server yang rusak alih-alih permintaan yang
    salah bentuk.

    Mengembalikan dict kosong lebih baik daripada melempar: rutenya sudah punya
    pemeriksaan sendiri untuk medan yang hilang, dan pesannya jauh lebih
    menjelaskan daripada "bodi tidak valid".
    """
    try:
        b = await request.json()
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}
