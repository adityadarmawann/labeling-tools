"""
Namanya ANNOTATE, dan lambangnya terpasang di mana orang melihatnya.

Pergantian nama 21 Desember 2026 menyentuh 67 berkas. Yang membuat pergantian
seperti itu bocor bukan berkas besar yang jelas, melainkan satu templat yang
terlewat, satu pesan surel yang jarang dibaca, satu teks tombol di halaman
yang tak sering dibuka. Semuanya tetap hijau di suite biasa, dan baru
ketahuan dari tangkapan layar pemakai berminggu-minggu kemudian.

Uji ini menyapu seluruh repo, bukan satu berkas.
"""
from __future__ import annotations

import pathlib
import re
import subprocess

import pytest

AKAR = pathlib.Path(__file__).resolve().parents[1]

# Yang SENGAJA masih menyebut nama lama, berikut alasannya. Daftar ini
# pendek dengan sendirinya: kalau ia memanjang, pergantiannya tidak selesai.
DIKECUALIKAN = {
    # Kompatibilitas Kaggle: slug dihitung ulang tiap kali dan jadi kunci
    # ledger yang memutuskan dataset perlu diunggah lagi atau tidak. Berhenti
    # mengenali nama lama berarti dataset yang sudah ada di Kaggle (terbesar
    # 7,7 GB) ikut terunggah ulang.
    'AWALAN_SLUG_LAMA = "higolab"',
    'or glob.glob("/kaggle/input/**/higolab_tok.txt", recursive=True))',
    # Catatan insiden 12 Desember 2026. Nama kernel dan dataset di sini
    # adalah yang BENAR-BENAR terjadi; menggantinya memalsukan riwayat.
    '`higolab-coca-cola-l2-leg0` jalan dengan',
    "(`['darmaditya/higolab-frisian-flag-v6']`). Datasetnya 7,7 GB, dan",
    # Nama folder LAMA di mesin remote, disebut supaya orang tahu yang mana
    # yang boleh dihapus. Menggantinya membuat komentarnya membantah diri
    # sendiri: "bawaan ~/annotate-train, folder lama ~/annotate-train".
    'Folder lama "~/higolab-train" di mesin remote tidak',
}

POLA = ("app/**/*.py", "app/**/*.html", "app/**/*.js", "app/**/*.css",
        "tests/**/*.py", "env/*.env", "env/*.contoh", "*.py", "*.sh", "*.md")


def _terlacak() -> set:
    """Berkas yang DILACAK git, sebagai path mutlak.

    Yang disapu di bawah hanya isi repo. Berkas rahasia milik mesin --
    env/rahasia.env, yang memuat kunci SSH dan berkas akun Kaggle -- berada di
    luar git dan nama setelannya memang masih berawalan LABELAPP_, dan itu
    SENGAJA: app/env.py membacanya lewat AWALAN_LAMA, jadi menggantinya di
    mesin yang sedang jalan justru memutus Kaggle dan training remote.

    Tanpa saringan ini tes merek lolos di dev (yang tak punya berkas itu) dan
    gagal di prod (yang punya), sehingga gerbang deploy menolak justru di
    mesin yang paling perlu dideploy.
    """
    r = subprocess.run(["git", "ls-files", "-z"], cwd=AKAR,
                       capture_output=True, text=True)
    if r.returncode != 0:
        return set()
    return {(AKAR / n).resolve() for n in r.stdout.split("\0") if n}


def _berkas():
    sendiri = pathlib.Path(__file__).resolve()
    terlacak = _terlacak()
    assert terlacak, "git ls-files kosong; sapuan merek jadi tak menguji apa pun"
    for pola in POLA:
        for p in AKAR.glob(pola):
            # Berkas ini sendiri dilewati: daftar pengecualian di atas memang
            # memuat nama lama, dan menyapunya hanya menemukan dirinya.
            if p.is_file() and "__pycache__" not in str(p) \
                    and p.resolve() != sendiri \
                    and p.resolve() in terlacak:
                yield p


def test_nama_lama_sudah_habis():
    sisa = []
    for p in _berkas():
        try:
            isi = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, baris in enumerate(isi.splitlines(), 1):
            if "higolab" not in baris.lower():
                continue
            # Dicocokkan sebagai BAGIAN baris, bukan baris utuh: baris yang
            # dikecualikan sering lebih panjang daripada potongan yang
            # menjelaskannya.
            if any(x in baris for x in DIKECUALIKAN):
                continue
            if True:
                sisa.append(f"{p.relative_to(AKAR)}:{n}: {baris.strip()[:90]}")
    assert not sisa, "nama lama masih tersisa:\n  " + "\n  ".join(sisa)


def test_awalan_env_adalah_annotate():
    from app.env import AWALAN, AWALAN_LAMA
    assert AWALAN == "ANNOTATE_"
    assert AWALAN_LAMA == "LABELAPP_", \
        "nama env lama harus tetap dikenali; rahasia.env di server belum pindah"


def test_env_lama_masih_terbaca_tetapi_yang_baru_menang(monkeypatch):
    """rahasia.env (SMTP, kunci SSH, token Kaggle) TIDAK dilacak git, jadi ia
    tetap bernama lama di server sesudah deploy. Tanpa cadangan ini, undangan
    lewat surel berhenti terkirim dan tak ada uji yang bisa menangkapnya."""
    from app.env import env

    monkeypatch.setenv("LABELAPP_UJI_MEREK", "lama")
    assert env("UJI_MEREK") == "lama"
    monkeypatch.setenv("ANNOTATE_UJI_MEREK", "baru")
    assert env("UJI_MEREK") == "baru", "yang baru harus menang"


def test_berkas_env_yang_dilacak_sudah_memakai_nama_baru():
    """Yang ikut berpindah saat deploy harus sudah bernama baru; kalau tidak,
    cadangan di atas jadi satu-satunya yang menahan, dan itu bukan rencana."""
    for nama in ("env/dev.env", "env/prod.env"):
        isi = (AKAR / nama).read_text(encoding="utf-8")
        assert "LABELAPP_" not in isi, f"{nama} masih memakai awalan lama"
        assert "ANNOTATE_" in isi


# ------------------------------------------------------------------
# Lambang
# ------------------------------------------------------------------

BERKAS_LOGO = ("favicon.ico", "logo-32.png", "logo-180.png", "logo-192.png",
               "logo-512.png")


@pytest.mark.parametrize("nama", BERKAS_LOGO)
def test_berkas_lambang_ada_dan_tidak_kosong(nama):
    p = AKAR / "app" / "static" / nama
    assert p.is_file(), f"{nama} hilang"
    assert p.stat().st_size > 500, f"{nama} terlalu kecil untuk benar"


def test_lambang_berlatar_tembus_pandang():
    """Logo asal berlatar tekstur abu. Kalau latar itu ikut terbawa, ikonnya
    jadi kotak abu di tab gelap maupun terang, dan terbaca sebagai gambar
    yang salah pasang."""
    PIL = pytest.importorskip("PIL.Image")
    im = PIL.open(AKAR / "app" / "static" / "logo-192.png").convert("RGBA")
    assert im.getchannel("A").getextrema()[0] == 0, \
        "tak ada piksel tembus pandang; latarnya ikut terbawa"
    assert im.getpixel((1, 1))[3] == 0, "pojoknya tidak tembus pandang"


def test_setiap_halaman_berkepala_sendiri_punya_ikon_tab():
    """Halaman yang menulis <head>-nya sendiri tidak mewarisi dari base.html.
    Satu yang terlewat tampak sebagai tab tanpa ikon, dan tak ada yang
    melaporkannya."""
    for p in (AKAR / "app" / "templates").glob("*.html"):
        isi = p.read_text(encoding="utf-8")
        if "<title>" not in isi:
            continue
        assert 'rel="icon"' in isi, f"{p.name} punya <title> tetapi tanpa ikon tab"


def test_nama_aplikasi_di_halaman_memakai_lambang():
    """Nama aplikasi muncul di delapan belas halaman. Semuanya lewat satu
    include supaya lambangnya tak bisa terpasang di sebagian saja."""
    merek = (AKAR / "app" / "templates" / "_merek.html").read_text(encoding="utf-8")
    assert "nama_app()" in merek and "logo-192.png" in merek

    telanjang = [p.name for p in (AKAR / "app" / "templates").glob("*.html")
                 if "<h1>{{ nama_app() }}</h1>" in p.read_text(encoding="utf-8")]
    assert not telanjang, f"masih menulis judul sendiri tanpa lambang: {telanjang}"


def test_lambang_benar_benar_DILACAK_git():
    """Ada di disk tidak cukup.

    .gitignore mengabaikan *.png menyeluruh. Lambang yang tak dikecualikan
    tetap tampak baik di mesin ini, lolos seluruh uji, lalu hilang di
    checkout lain: HTML menunjuk logo-192.png, berkasnya tak pernah ikut, dan
    yang terlihat cuma gambar rusak di tiap halaman. Jebakan yang sama pernah
    menelan pelat latar RVM dan baru ketahuan saat deploy prod gagal.

    Diuji dengan `git ls-files`, BUKAN `git check-ignore`. check-ignore
    melewati berkas yang sudah masuk indeks, jadi ia menjawab "tidak
    diabaikan" bahkan sesudah pengecualiannya dicabut, dan penjaga yang
    memakainya tidak menjaga apa pun. Yang menentukan memang cuma satu hal:
    berkasnya dilacak atau tidak.
    """
    import subprocess

    berkas = [f"app/static/{n}" for n in BERKAS_LOGO] + ["merek/logo-asal.png"]
    q = subprocess.run(["git", "ls-files", "--error-unmatch", *berkas],
                       cwd=AKAR, capture_output=True, text=True)
    assert q.returncode == 0, (
        "lambang tidak dilacak git, jadi tidak akan ikut ke checkout lain: "
        f"{q.stderr.strip()[:200]}")
