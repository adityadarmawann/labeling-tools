"""
Satu instance Jinja2 dipakai semua router.

Dipisah ke modulnya sendiri supaya router tidak saling impor hanya untuk
mendapatkan objek templates, dan supaya filter kustom terdaftar di satu tempat.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi.templating import Jinja2Templates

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
