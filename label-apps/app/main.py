"""
Perakitan aplikasi.

Berkas ini sengaja tipis: hanya membuat aplikasi, memasang static, mendaftarkan
router, dan mengurus pembersihan saat berhenti. Semua logika ada di services/,
semua URL ada di routers/.
"""
from __future__ import annotations

import asyncio
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import get_settings
from .log import catat
from .deps import NeedsLogin, current_session, login_redirect
from .session import Session
from .routers import (admin, annotate, autolabel, auth, datasets, latih,
                      prelabel, profil, projek, review, tag, tugas, uploads,
                      video)
from .env import env
from . import i18n

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Permintaan yang lebih lama dari ini dicatat beserta jalurnya. 1,5 detik
# dipilih karena di bawah itu orang tidak menyebutnya lambat, dan di atasnya
# selalu disebut. Ubah lewat ANNOTATE_AMBANG_LAMBAT (detik); 0 mematikannya.
try:
    AMBANG_LAMBAT = float(env("AMBANG_LAMBAT") or 1.5)
except ValueError:
    AMBANG_LAMBAT = 1.5
if AMBANG_LAMBAT <= 0:
    AMBANG_LAMBAT = float("inf")

# Jalur yang lamanya MEMANG pekerjaannya, bukan gejala: mengunggah berkas
# besar, membongkar arsip, mengekstrak video, melatih, membuat versi, dan
# mengunduh. Mencatatnya hanya membuat log penuh tanpa menambah apa pun.
_LATAR = ("/upload", "/tambah", "/unzip", "/gabung-zip", "/ekstrak", "/impor",
          "/latih", "/versi", "/unduh", "/zip", "/api/kaggle", "/api/aksi")


def _latar(jalur: str) -> bool:
    return any(jalur.startswith(x) for x in _LATAR)


_log_lambat = catat("labelapp.lambat")


@asynccontextmanager
async def lifespan(app: FastAPI):
    st = get_settings()
    # flush eksplisit: aplikasi ini sering dijalankan dengan stdout diarahkan
    # ke berkas log, dan baris-baris ini yang dipakai untuk memastikan
    # konfigurasi yang benar-benar terbaca.
    print(f"  Akun      : {st.users_file}", flush=True)
    print(f"  Daftar dari: {st.datasets_root or '(ANNOTATE_DATASETS_ROOT tidak diisi)'}", flush=True)
    print(f"  Unggahan  : {st.uploads_root}  (maks {st.max_upload_mb} MB/berkas)", flush=True)
    print(f"  Thumbnail : {st.thumb_root}  (dipakai bersama semua akun, "
          f"dihapus saat berhenti)", flush=True)
    if st.autologin:
        print(f"  AUTOLOGIN : '{st.autologin}' — masuk tanpa password, HANYA dari\n"
              f"              mesin ini. Permintaan dari jaringan tetap harus login.",
              flush=True)

    # Batas utas dipasang SEKALI di sini, bukan di tiap pekerjaan. cv2 dan
    # torch masing-masing mengambil sebanyak-banyaknya utas kalau dibiarkan,
    # dan keduanya tidak tahu satu sama lain — dengan dua pembuatan versi
    # berjalan bersamaan, jumlah utas yang diminta melewati jumlah inti dan
    # hasilnya bukan lebih cepat melainkan lebih lambat untuk semua orang.
    from .services.buatversi import batasi_utas
    _b = batasi_utas()
    print(f"  Beban     : {_b['inti']} inti · maksimum {_b['serentak']} "
          f"pembuatan versi serentak · {_b['utas_per_pekerjaan']} utas tiap "
          f"pekerjaan\n"
          f"              ubah lewat ANNOTATE_VERSI_SERENTAK dan ANNOTATE_UTAS",
          flush=True)

    # Kolam utas web, dinaikkan dari bawaan Python dengan sengaja.
    #
    # Hampir seluruh pekerjaan berkas di aplikasi ini dijalankan lewat
    # asyncio.to_thread (341 titik panggilan), dan semuanya berbagi SATU kolam
    # bawaan sebesar min(32, jumlah inti + 4) -- 16 utas di mesin 12 inti ini.
    # Angka itu cukup selama tiap pekerjaan singkat, dan berhenti cukup begitu
    # ada yang MENUNGGU: pada 10 Desember 2026 belasan permintaan menunggu
    # kunci satu projek besar, kolamnya habis, dan permintaan projek LAIN ikut
    # mengantre sampai 90 detik meski projeknya senggang. Dalam log itu
    # terlihat sebagai permintaan yang dimulai pada detik berbeda tetapi
    # selesai pada detik yang sama.
    #
    # Menaikkannya tidak menambah pekerjaan CPU: utas yang menunggu kunci atau
    # disk tidak memakai inti. Yang dibeli hanyalah projek yang senggang tetap
    # bisa dilayani saat projek lain sedang sibuk. Batas pekerjaan yang benar-
    # benar memakai CPU tetap dijaga di tempatnya sendiri (batasi_utas di atas
    # untuk cv2/torch, dan antrean SAM di autolabel).
    import anyio.to_thread
    utas_web = int(env("UTAS_WEB") or 0) \
        or max(32, _b["inti"] * 4)
    asyncio.get_running_loop().set_default_executor(
        ThreadPoolExecutor(max_workers=utas_web, thread_name_prefix="web"))
    # Titik akhir yang ditulis `def` biasa (bukan `async def`) tidak lewat
    # kolam di atas melainkan kolam anyio, yang punya batasnya sendiri. Dua
    # batas untuk satu gejala yang sama, jadi keduanya disetel.
    anyio.to_thread.current_default_thread_limiter().total_tokens = utas_web
    print(f"  Utas web  : {utas_web} (bawaan Python {min(32, _b['inti'] + 4)}; "
          f"ubah lewat ANNOTATE_UTAS_WEB)", flush=True)

    # Selalu ada sekurang-kurangnya satu admin, dan haknya DITULIS ke berkas.
    # Menyimpulkannya saat dibaca tidak cukup: aturan apa pun yang bergantung
    # pada isi berkas bisa gugur begitu isinya berubah, dan yang berubah di
    # sini adalah orang lain mendaftar.
    from .security import pastikan_ada_admin
    diangkat = pastikan_ada_admin(st.users_file)
    if diangkat:
        print(f"  ADMIN     : '{diangkat}' diangkat jadi admin karena belum ada\n"
              f"              satu pun. Ubah lewat halaman /akun.", flush=True)

    # Pulihkan sesi yang bertahan dari restart proses (deploy) -> tak perlu login
    # ulang. Dibuang kalau mesin reboot (boot berubah) atau ANNOTATE_SESI_RESET.
    from .session import store
    reset = (env("SESI_RESET") or "").strip().lower() \
        in ("1", "true", "ya", "yes")
    store.siapkan(st, reset=reset)
    print("  SESI      : " + ("direset — semua login ulang" if reset else
          f"{len(store.users())} akun dipulihkan (bertahan deploy; "
          "reboot mesin = logout)"), flush=True)

    # Projek yang lahir sebelum alur "Tambahkan ke dataset" ada tidak pernah
    # melewati tombol itu sekali pun, dan tanpa ini ia memakai aturan warisan
    # selamanya: seluruh isinya terhitung dataset, termasuk gambar yang belum
    # dilabeli. Yang dinyalakan cuma penandanya — tidak satu gambar pun
    # dimasukkan atas nama pemiliknya. Isinya dimasukkan pemiliknya sendiri,
    # sekali klik, lewat tombol borongan di kolom "Belum ditugaskan".
    from .services.tugas import kurasi_projek_lama
    lama = kurasi_projek_lama(st.uploads_root)
    if lama:
        print(f"  KURASI    : {len(lama)} projek lama mulai memakai aturan "
              f"dataset ({', '.join(r['projek'] for r in lama[:4])}"
              f"{', ...' if len(lama) > 4 else ''}). Isinya menunggu di Anotasi "
              f"sampai pemiliknya memasukkannya.", flush=True)
    # Penyapu hasil pindai yang menganggur.
    #
    # Hasil pindai sebuah projek tinggal di memori proses, dan sampai sekarang
    # TAK PERNAH keluar lagi: buang_pindai_menganggur() sudah ada lengkap
    # dengan alasannya, tetapi tak punya satu pun pemanggil di app/ -- hanya
    # tes yang memanggilnya. Akibatnya pemakaian memori naik searah dengan
    # jumlah projek yang pernah dibuka sejak proses dimulai, dan tak pernah
    # turun. Terukur di prod 21 Desember 2026: 2.025 MB sesudah 38 menit.
    #
    # Yang membuat ini AMAN untuk kecepatan buka projek adalah daftar
    # `dipakai`: projek yang masih dipegang sebuah tampilan tak pernah
    # dibuang, betapapun lama ia menganggur. Yang dilepas hanyalah projek yang
    # sudah dilepas juga oleh MAKS_TAMPILAN -- yaitu yang hari ini pun sudah
    # tidak punya pemilik -- dan hanya sesudah menganggur UMUR_PINDAI.
    #
    # Dimatikan dengan ANNOTATE_UMUR_PINDAI=0.
    from .session import (JEDA_SAPU, UMUR_PINDAI, buang_pindai_menganggur,
                          store as _store)
    _log = catat("sapu-pindai")

    async def _sapu_pindai():
        while True:
            await asyncio.sleep(JEDA_SAPU)
            try:
                hilang = await asyncio.to_thread(
                    buang_pindai_menganggur, UMUR_PINDAI,
                    _store.srcs_terbuka())
            except Exception:                              # noqa: BLE001
                _log.warning("penyapu pindai gagal", exc_info=True)
                continue
            if hilang:
                _log.info("pindai dilepas (menganggur > %.0f dtk): %s",
                          UMUR_PINDAI, ", ".join(Path(h).name for h in hilang))

    tugas_sapu = None
    if UMUR_PINDAI > 0:
        tugas_sapu = asyncio.create_task(_sapu_pindai())
        print(f"  Penyapu   : hasil pindai dilepas sesudah menganggur "
              f"{UMUR_PINDAI:.0f} dtk (diperiksa tiap {JEDA_SAPU:.0f} dtk; "
              f"projek yang masih dibuka tak pernah dilepas)", flush=True)
    else:
        print("  Penyapu   : MATI (ANNOTATE_UMUR_PINDAI=0)", flush=True)

    yield
    if tugas_sapu is not None:
        tugas_sapu.cancel()
    # Cache thumbnail bersifat sementara: dibuang saat proses berhenti supaya
    # /tmp tidak menumpuk sisa dari sesi-sesi lama.
    shutil.rmtree(st.thumb_root, ignore_errors=True)


def create_app() -> FastAPI:
    # Halaman dokumentasi bawaan FastAPI dimatikan lalu dipasang ulang dengan
    # penjaga sesi. Bawaannya terbuka untuk siapa saja yang bisa menjangkau
    # portnya: /openapi.json menyebutkan SETIAP rute beserta nama parameternya,
    # termasuk rute kelola akun, tanpa perlu login sama sekali. Aplikasinya
    # sendiri tidak memakai halaman itu; yang memakainya cuma kita saat
    # mengembangkan, dan kita memang punya akun.
    app = FastAPI(title="ANNOTATE — papan periksa anotasi",
                  description="Papan periksa anotasi untuk dataset "
                              "AnyLabeling / labelme / YOLO-seg, dipakai bersama satu tim.",
                  version="0.1.0",
                  docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)

    @app.get("/openapi.json", include_in_schema=False)
    async def _openapi(sess: Session = Depends(current_session)):
        return app.openapi()

    @app.get("/docs", include_in_schema=False)
    async def _docs(sess: Session = Depends(current_session)):
        return get_swagger_ui_html(openapi_url="/openapi.json",
                                   title="Labeling Tools — API")

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # Kompresi gzip untuk semua jawaban teks yang cukup besar. Halaman kanvas
    # sebuah projek 11.000 gambar mengirim daftar berkasnya sebagai HTML 1,4 MB
    # — nama dan path yang berulang-ulang — dan itulah yang paling lama sampai
    # ke peramban walau internetnya kencang. Ter-gzip ia jadi ~70 KB (20x),
    # jadi bukan cuma kanvas: papan, grid, dan tiap jawaban JSON besar ikut
    # lebih ringan, tanpa satu baris pun berubah di sisi peramban.
    #
    # Dipasang PALING LUAR (sesudah semua middleware lain didaftarkan, jadi
    # dijalankan lebih dulu) supaya ia membungkus jawaban yang sudah jadi.
    # minimum_size menahan gzip dari jawaban kecil yang overhead-nya tak
    # terbayar.
    from starlette.middleware.gzip import GZipMiddleware
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.middleware("http")
    async def _catat_lambat(request: Request, panggil):
        """Permintaan yang lama DICATAT, lengkap dengan jalurnya.

        Dilaporkan 1 Desember 2026: "perpindahan dari image ke kiri atau ke
        kanan cenderung lama", lalu "sekitar 11 detik per request". Tak satu
        pun dari itu bisa dibuktikan atau dibantah saat itu, sebab nginx di
        depan tidak mencatat waktu dan aplikasi tidak mencatat apa pun.
        Diagnosisnya jadi menebak di antara beberapa kemungkinan, dan menebak
        bukan diagnosis.

        Ambangnya longgar supaya log tidak penuh: yang dicatat hanya yang
        memang terasa oleh orangnya. Pekerjaan latar yang panjang (training,
        pembuatan versi, ekstraksi) dikecualikan, sebab lamanya memang
        pekerjaannya, bukan gejala.
        """
        import time as _t
        t0 = _t.perf_counter()
        r = await panggil(request)
        lama = _t.perf_counter() - t0
        if lama >= AMBANG_LAMBAT and not _latar(request.url.path):
            _log_lambat.warning("%s %s: %.2f dtk", request.method,
                                request.url.path, lama)
        return r

    @app.middleware("http")
    async def _halaman_jangan_dicache(request: Request, panggil):
        """
        Halaman HTML selalu diambil ulang; berkas static tetap boleh di-cache.

        Berkas static sudah punya cap versi dari mtime (lihat templating.statik),
        jadi peramban aman menyimpannya. Halamannya sendiri tidak punya cap
        seperti itu, dan tanpa header ini peramban menebak sendiri — akibatnya
        teks yang sudah diubah di server masih tampil versi lama berjam-jam,
        dan itu terbaca seolah perubahannya tidak pernah dikerjakan.
        """
        r = await panggil(request)
        if "text/html" in r.headers.get("content-type", ""):
            r.headers["Cache-Control"] = "no-cache, must-revalidate"
        return r

    @app.middleware("http")
    async def _kunci_pilihan_bahasa(request: Request, panggil):
        """?bahasa=en di URL dikunci jadi cookie, supaya cukup dipilih sekali.

        Saklar bahasa hanya menambahkan ?bahasa= pada alamat halaman yang
        sedang dibuka. Tanpa middleware ini pilihannya hilang pada klik
        berikutnya, dan pemakai harus memilih ulang di setiap halaman.

        Ditulis di sini, bukan di tiap router: pilihan bahasa berlaku untuk
        SELURUH aplikasi, termasuk jawaban JSON dan unduhan, jadi tempatnya
        memang satu lapis di atas semua rute.
        """
        from . import i18n
        # Dititipkan SEBELUM rutenya jalan, supaya pesan galat yang lahir di
        # Python ikut berbahasa pilihan pemakai. Sesudah panggil() nilainya
        # tak berguna lagi: jawabannya sudah jadi.
        i18n.bahasa_kini.set(i18n.pilih(request))
        r = await panggil(request)
        minta = (request.query_params.get("bahasa") or "").strip().lower()
        if minta in i18n.BAHASA and request.cookies.get(i18n.NAMA_COOKIE) != minta:
            r.set_cookie(
                i18n.NAMA_COOKIE, minta,
                max_age=i18n.UMUR_COOKIE, path="/",
                httponly=False,   # saklar bahasa sisi peramban ikut membacanya
                samesite="lax",
            )
        return r

    @app.middleware("http")
    async def _header_keamanan(request: Request, panggil):
        """
        Header keamanan dasar untuk SETIAP jawaban — penting begitu aplikasi ini
        dijangkau dari internet (lihat deploy/ reverse-proxy HTTPS).

        - nosniff: peramban tidak menebak-nebak tipe isi, jadi berkas yang
          diunggah dan disajikan apa adanya tak bisa 'berubah' jadi HTML/JS.
        - X-Frame-Options SAMEORIGIN: halaman tak bisa ditanam di iframe situs
          lain (anti clickjacking), tapi iframe sesama aplikasi tetap boleh.
        - Referrer-Policy: alamat internal tak bocor ke situs luar lewat Referer.
        - HSTS: HANYA saat permintaan sudah lewat HTTPS, supaya di HTTP polos
          (dev/lokal) tak ada efek. SENGAJA tanpa includeSubDomains/preload:
          server ini dipakai bergiliran oleh beberapa aplikasi lain yang mungkin
          masih HTTP, jadi HSTS di sini hanya mengikat host aplikasi ini sendiri,
          tidak memaksa domain/aplikasi lain ikut HTTPS.
        """
        from .deps import lewat_https
        r = await panggil(request)
        r.headers.setdefault("X-Content-Type-Options", "nosniff")
        r.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        r.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        # CSP yang SENGAJA sempit cakupannya: tiga arahan yang tidak menyentuh
        # script-src sama sekali, jadi tak ada satu pun halaman yang berisiko
        # patah karena skrip sebaris, sementara tiga lubang nyata tertutup.
        #
        # - frame-ancestors: penerus X-Frame-Options yang dimengerti peramban
        #   modern. Dipasang berdampingan, bukan menggantikan, karena peramban
        #   lama hanya mengerti yang lama.
        # - form-action 'self': form di halaman ini tak bisa dibelokkan
        #   mengirim isian ke situs lain. Ini yang menjaga kalau suatu saat ada
        #   celah penyisipan HTML: form masuk palsu tetap tak bisa mengirim
        #   sandi ke luar.
        # - base-uri 'self': tag <base> sisipan tak bisa membelokkan SEMUA
        #   alamat relatif halaman ke server penyerang sekaligus.
        r.headers.setdefault(
            "Content-Security-Policy",
            "frame-ancestors 'self'; form-action 'self'; base-uri 'self'")
        # Kamera DIIZINKAN untuk halaman ini sendiri: unggah lewat ponsel
        # memakainya. Mikrofon dan lokasi tak pernah dipakai, jadi ditutup.
        r.headers.setdefault(
            "Permissions-Policy",
            "camera=(self), microphone=(), geolocation=(), interest-cohort=()")
        if lewat_https(request):
            r.headers.setdefault("Strict-Transport-Security", "max-age=15552000")
        return r

    @app.exception_handler(NeedsLogin)
    async def _needs_login(request: Request, exc: NeedsLogin):
        """Halaman HTML tanpa sesi dialihkan ke /login, tidak menampilkan 401.

        Kecuali AKAR situs: pengunjung anonim ke "/" melihat LANDING (wajah
        aplikasi), bukan langsung form login — tombol "Masuk" di landing yang
        membawanya ke /login. Halaman lain tetap dialihkan seperti biasa."""
        if request.url.path == "/":
            from .templating import templates
            return templates.TemplateResponse(request, "landing.html", {})
        jalur = request.url.path
        if request.url.query:
            jalur += "?" + request.url.query
        return login_redirect(jalur)

    @app.exception_handler(404)
    async def _not_found(request: Request, exc):
        if request.url.path.startswith(("/api", "/upload")):
            return JSONResponse({"ok": False, "error": i18n.T(
                "rute itu tidak ada")}, status_code=404)
        return JSONResponse({"ok": False, "error": i18n.T(
            "halaman tidak ada")}, status_code=404)

    app.include_router(auth.router)
    app.include_router(datasets.router)
    app.include_router(uploads.router)
    app.include_router(video.router)
    app.include_router(projek.router)
    app.include_router(tag.router)
    app.include_router(tugas.router)
    app.include_router(admin.router)
    app.include_router(profil.router)
    app.include_router(latih.router)
    app.include_router(prelabel.router)
    app.include_router(autolabel.router)
    app.include_router(annotate.router)
    app.include_router(review.router)      # paling akhir: memegang "/"
    return app


app = create_app()
