"""
Satu instance Jinja2 dipakai semua router.

Dipisah ke modulnya sendiri supaya router tidak saling impor hanya untuk
mendapatkan objek templates, dan supaya filter kustom terdaftar di satu tempat.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

import jinja2
from markupsafe import Markup
from fastapi.templating import Jinja2Templates

from . import i18n
from .services import scanner
from .services.render import warna_kelas

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))


STATIC_DIR = Path(__file__).resolve().parent / "static"


def statik(nama: str) -> str:
    """
    URL berkas static beserta cap versinya, mis. `/static/label.js?v=1a2b3c4d`.

    Berkas static dikirim tanpa header Cache-Control, jadi peramban menebak
    sendiri berapa lama ia boleh menyimpannya — dan tebakannya sering "lama".
    Akibatnya halaman memuat HTML terbaru bersama JavaScript LAMA: tombol baru
    muncul tetapi diam saja saat diklik, dan satu-satunya jalan keluar adalah
    menyuruh setiap pemakai menekan Ctrl+Shift+R. Itu menambal gejalanya.

    Dengan cap versi dari waktu-ubah berkasnya, URL-nya berubah sendiri setiap
    kali berkasnya berubah, sehingga peramban wajib mengambil yang baru — dan
    selama berkasnya TIDAK berubah, ia tetap boleh memakai salinan cache-nya.
    """
    f = STATIC_DIR / nama
    try:
        cap = f"{int(f.stat().st_mtime):x}"
    except OSError:
        cap = "0"
    return f"/static/{nama}?v={cap}"


def imgpath(item: dict) -> str:
    """Path absolut gambar, sudah di-quote untuk dipakai di QUERY STRING."""
    return quote(scanner.rp(item))


def pathmentah(item: dict) -> str:
    """
    Path absolut gambar apa adanya, untuk atribut HTML seperti data-path.

    imgpath TIDAK boleh dipakai di sini. Nilainya sudah di-quote untuk query
    string, dan JavaScript yang membacanya lewat dataset mengirimkannya mentah
    di dalam bodi JSON — tidak ada yang meng-unquote-nya lagi. Projek bernama
    "Rantai 171819" karena itu mengirim path berisi %20, dan server menjawab
    "tidak satu pun gambar itu ada di projek ini" untuk gambar yang jelas ada.

    Terungkap hanya karena projek ujinya bernama dengan spasi; seluruh projek
    tanpa spasi melewati jalur yang sama tanpa gejala apa pun.
    """
    return scanner.rp(item)


_BULAN_SINGKAT = ("", "Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
                  "Jul", "Agu", "Sep", "Okt", "Nov", "Des")


def waktusingkat(epoch) -> str:
    """Epoch detik -> "28 Okt 14:30" (waktu lokal server). "" kalau 0/kosong,
    supaya ubin tanpa jejak edit tidak menampilkan label apa pun."""
    try:
        e = int(epoch or 0)
    except (TypeError, ValueError):
        return ""
    if e <= 0:
        return ""
    import datetime as _dt
    t = _dt.datetime.fromtimestamp(e)
    return f"{t.day} {_BULAN_SINGKAT[t.month]} {t.hour:02d}:{t.minute:02d}"


def thumbv(item) -> str:
    """Kunci isi untuk URL /thumb. Lihat render.kunci_cache_thumb."""
    try:
        from .services.render import kunci_cache_thumb
        return kunci_cache_thumb(item)
    except Exception:                                   # noqa: BLE001
        # Tanpa kunci, rutenya jatuh ke perilaku lama (no-cache). Pelan,
        # tetapi tidak pernah salah -- dan itu urutan prioritas yang benar.
        return ""


templates.env.filters["thumbv"] = thumbv
templates.env.filters["imgpath"] = imgpath
templates.env.filters["pathmentah"] = pathmentah
templates.env.filters["waktusingkat"] = waktusingkat
# Identitas objek item, dipakai templat grid untuk mencari penugasan gambar itu
# di peta yang dihitung router. Memakai id() daripada path supaya tidak ada
# pembentukan string ribuan kali per halaman.
templates.env.filters["id"] = id
templates.env.filters["urlquote"] = quote
# Dipakai sebagai fungsi di templat: {{ statik("label.js") }}
templates.env.globals["statik"] = statik
# Warna kelas di templat, rumusnya sama dengan kanvas dan thumbnail.
templates.env.filters["warnakelas"] = warna_kelas


def nama_app() -> str:
    """
    Nama aplikasi untuk judul tab dan kepala halaman.

    Global, bukan medan konteks yang dititipkan tiap router: judulnya ada di
    base.html yang dipakai SEMUA halaman, dan satu router yang lupa
    mengirimkannya akan menghasilkan tab tanpa nama — tanpa ada yang gagal.
    """
    from .config import get_settings
    return get_settings().nama_app


templates.env.globals["nama_app"] = nama_app


@jinja2.pass_context
def nama_tab(ctx) -> str:
    """Judul tab peramban: nama aplikasi, lalu projek yang sedang dibuka.

    Satu akun membuka beberapa projek sekaligus, satu per tab, dan tab yang
    semuanya berbunyi "ANNOTATE" tidak bisa dibedakan satu pun -- yang
    membedakan justru bagian yang dulu sengaja tidak ditulis. ANNOTATE vs
    ANNOTATE-DEV tetap terbaca lebih dulu karena keduanya memang dibuka
    berdampingan.

    Namanya ditulis APA ADANYA, sama persis dengan yang tertera di sidebar.
    Mempercantiknya (coca-cola -> Coca-Cola) berarti tab dan halaman menyebut
    projek yang sama dengan dua ejaan berbeda, dan nama seperti "pet-v3" ikut
    terseret jadi "Pet-V3".

    Sumbernya dua, dan urutannya penting: konteks `pr` kalau routernya
    mengirimkannya, kalau tidak ?ds= pada URL. Halaman kanvas label tidak
    pernah mengirim `pr`, padahal justru di sanalah orang paling lama berada.
    """
    app = nama_app()
    pr = ctx.get("pr")
    nama = pr.get("nama") if isinstance(pr, dict) else None
    if not nama:
        req = ctx.get("request")
        ds = (req.query_params.get("ds") or "").strip() if req is not None else ""
        # Awalan pemilik dibuang: "darma/coca-cola" di tab cuma memakan lebar
        # yang justru paling langka di sana.
        nama = ds.rsplit("/", 1)[-1]
    return f"{app} - {nama}" if nama else app


templates.env.globals["nama_tab"] = nama_tab


# --------------------------------------------------------------- dua bahasa
#
# Fungsi di bawah ini TIDAK menerima bahasa sebagai argumen, melainkan
# membacanya sendiri dari request di konteks render. Alasannya praktis: ada 38
# pemanggilan TemplateResponse yang tersebar di 15 router, dan satu saja yang
# lupa mengoper bahasanya akan menghasilkan halaman separuh Indonesia tanpa
# ada yang gagal. Jinja menyediakan pass_context persis untuk ini.


@jinja2.pass_context
def bahasa(ctx) -> str:
    """Kode bahasa permintaan ini, mis. "id" atau "en". Dipakai <html lang>."""
    req = ctx.get("request")
    if req is None:
        return i18n.KODE_BAWAAN
    # Dihitung sekali per permintaan lalu disimpan di request.state: satu
    # halaman memanggil _() ribuan kali, dan negosiasi Accept-Language tak
    # perlu diulang sebanyak itu.
    nilai = getattr(req.state, "bahasa", None)
    if nilai is None:
        nilai = i18n.pilih(req)
        req.state.bahasa = nilai
    return nilai


@jinja2.pass_context
def _(ctx, teks: str, **nilai: object) -> str:
    """Terjemahan satu kalimat; kalau belum ada, kalimat Indonesianya.

    Pengganti bernama boleh ikut: {{ _("%(a1)s gambar", a1=n) }}. Itu untuk
    kalimat yang di HTML-nya terpotong oleh sebuah nilai. Ditulis terpotong,
    yang diterjemahkan hanya kepingannya, dan susunan kalimat bahasa lain
    yang berbeda urutannya tidak pernah bisa diikuti.
    """
    return i18n.isi(i18n.terjemah(teks, bahasa(ctx)), **nilai)


@jinja2.pass_context
def katalog_bahasa(ctx) -> str:
    """Katalog bahasa ini sebagai JSON, untuk ditanam ke halaman.

    JavaScript sisi peramban memegang kalimatnya sendiri (pesan galat, teks
    tombol yang berubah, konfirmasi) dan tidak lewat Jinja sama sekali, jadi
    ia butuh katalognya sendiri. Dikirim bersama halaman supaya tak ada
    permintaan tambahan dan tak pernah ketinggalan versi.
    """
    import json
    teks = json.dumps(i18n.katalog(bahasa(ctx)), ensure_ascii=False,
                      separators=(",", ":"))
    # Dua hal sekaligus di baris terakhir ini.
    #
    # Pertama, "<" dilolosokan. Kalimat yang kebetulan memuat "</script>"
    # akan memutus simpul yang menampungnya dan sisanya terbaca sebagai
    # HTML. Itu satu-satunya jalan keluar dari simpul ini, jadi menutupnya
    # menutup seluruhnya.
    #
    # Kedua, hasilnya ditandai Markup. Tanpa itu Jinja mengubah tiap tanda
    # kutip jadi &#34; -- dan isi <script> TIDAK pernah diterjemahkan balik
    # dari entitas HTML oleh peramban, jadi yang sampai ke JSON.parse adalah
    # {&#34;Beranda&#34;:...} yang gagal diurai. Akibatnya seluruh kalimat
    # sisi peramban diam-diam balik ke bahasa Indonesia, sementara
    # halamannya tetap 200 tanpa galat apa pun di server.
    return Markup(teks.replace("<", "\\u003c"))


templates.env.globals["_"] = _
templates.env.globals["bahasa"] = bahasa
templates.env.globals["katalog_bahasa"] = katalog_bahasa
templates.env.globals["BAHASA"] = i18n.BAHASA
templates.env.globals["LABEL_BAHASA"] = i18n.LABEL


@jinja2.pass_context
def url_bahasa(ctx, kode: str) -> str:
    """Alamat halaman YANG SEDANG DIBUKA dalam bahasa lain.

    Bukan sekadar menempelkan "?bahasa=en" di belakang path: halaman aplikasi
    membawa query sendiri (?ds= menentukan projek mana yang dibuka tab ini),
    dan membuangnya akan melempar pemakai keluar dari projeknya hanya karena
    ia mengganti bahasa.
    """
    req = ctx.get("request")
    if req is None:
        return f"?bahasa={kode}"
    u = req.url.replace_query_params(**{**dict(req.query_params), "bahasa": kode})
    # Jalur + query saja, TANPA skema dan host. Di belakang nginx alamat yang
    # dilihat aplikasi adalah http://127.0.0.1:8142, dan menuliskannya utuh
    # berarti saklar bahasa menyeret pemakai keluar dari annotate.higo.id ke
    # alamat dalam yang tak bisa dijangkau peramban mana pun.
    return u.path + (f"?{u.query}" if u.query else "")


templates.env.globals["url_bahasa"] = url_bahasa


@jinja2.pass_context
def angka(ctx, teks) -> str:
    """Pemisah ribuan dan desimal mengikuti bahasa halaman.

    Bukan pekerjaan katalog, melainkan pemformatan: "0,96" dan "0.96" adalah
    angka yang sama ditulis dua cara, dan menaruh tiap angka di katalog
    terjemahan berarti menata ulang ribuan baris yang isinya cuma digit.

    Indonesia menulis 1.284 dan 0,96; Inggris menulis 1,284 dan 0.96. Jadi
    yang dilakukan hanyalah menukar kedua tanda itu sekaligus.
    """
    teks = str(teks)
    if bahasa(ctx) == i18n.KODE_BAWAAN:
        return teks
    return teks.replace(".", "\x00").replace(",", ".").replace("\x00", ",")


templates.env.filters["angka"] = angka
