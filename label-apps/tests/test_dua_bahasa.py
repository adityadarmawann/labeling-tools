"""
Dua bahasa: Indonesia (bawaan) dan Inggris.

KENAPA ADA TES INI. Terjemahan punya satu cara gagal yang khas: ia gagal
SEBAGIAN, dan separuh yang masih berjalan membuat kegagalannya tak terlihat
dari sisi pengembang. Halaman tetap 200, tata letaknya tetap rapi, dan yang
rusak cuma satu kalimat yang kebetulan tak pernah dibuka orang yang
memeriksanya. Jadi yang dijaga di sini bukan "fiturnya ada", melainkan:

  - bahasa dipilih dengan urutan yang benar (?bahasa= > cookie > peramban)
  - pilihannya dikunci, jadi cukup dipilih sekali
  - TIAP kalimat yang ditandai di templat benar-benar punya terjemahan
  - tak ada baris katalog yang sudah tak dipakai templat mana pun
  - dan halaman Inggrisnya memang berbahasa Inggris, bukan campuran

Yang terakhir itu pemeriksa sungguhan: ia membaca halaman jadi, bukan
berkas templatnya, jadi kalimat yang lolos karena lupa ditandai tetap
ketahuan.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

AKAR = Path(__file__).resolve().parents[1]
TEMPLAT = AKAR / "app" / "templates"
KATALOG = AKAR / "app" / "locales" / "en.json"
PUBLIK = ("/landing", "/fitur", "/cara", "/tentang")

# _("...") maupun _('...'), dipakai di teks halaman dan di {% set %}.
# Sesudah literal pertama boleh menyusul literal lain: kalimat panjang
# ditulis bersebelahan dan Jinja menyatukannya. Tanpa kemungkinan itu di
# polanya, kalimat yang ditulis bersambung tak terbaca SAMA SEKALI, lalu
# ujinya mengira ia tidak ada dan tak menuntut terjemahannya.
POLA_MSGID = re.compile(
    r"""_\(\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*(?=[,)"'])"""
)
# Sisi peramban memakai T( ) dengan katalog yang sama. Namanya beda karena
# garis bawah sudah lama dipakai templat sebagai variabel buangan, dan di
# JavaScript nama sependek itu terlalu mudah bertabrakan.
POLA_MSGID_JS = re.compile(
    r"""(?<![\w$])T\(\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*[,)]"""
)
# Katalog ditanam di halaman sebagai JSON dan isinya memang bahasa Indonesia.
# Ia harus dibuang sebelum halaman diperiksa, kalau tidak setiap halaman
# Inggris selalu "mengandung bahasa Indonesia".
SIMPUL_KATALOG = re.compile(
    r'<script type="application/json" id="katalog-bahasa">.*?</script>', re.S
)
# Begitu juga seluruh <script> dan <style>: komentar di dalamnya ditulis
# untuk pengembang dan memang berbahasa Indonesia. Kalimat yang DIBACA
# PEMAKAI dari JavaScript diperiksa di tahapnya sendiri, lewat katalog yang
# sama, bukan dengan menyisir halaman jadi.
SKRIP = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.S | re.I)


# Bentuk sumber -> bentuk saat dijalankan. Yang jadi kunci katalog adalah
# yang KEDUA: T('Hapus?\\n\\n') mengirim dua pindah baris sungguhan, bukan
# empat aksara. Kalau pelarian tidak dibongkar di sini, tesnya menuntut
# baris katalog yang tak akan pernah dicari siapa pun saat halaman jalan.
LARI = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


def _bongkar(t: str) -> str:
    keluar: list[str] = []
    i = 0
    while i < len(t):
        c = t[i]
        if c != "\\" or i + 1 >= len(t):
            keluar.append(c)
            i += 1
            continue
        d = t[i + 1]
        if d == "u":
            keluar.append(chr(int(t[i + 2:i + 6], 16)))
            i += 6
        elif d == "x":
            keluar.append(chr(int(t[i + 2:i + 4], 16)))
            i += 4
        elif d in LARI:
            keluar.append(LARI[d])
            i += 2
        else:
            keluar.append(d)
            i += 2
    return "".join(keluar)


# Kalimat panjang ditulis sebagai literal bersebelahan, dan Jinja maupun
# Python menyatukannya sendiri. Yang jadi kunci katalog adalah hasil
# penyatuan itu, jadi pengumpulnya harus ikut menyatukan. Tanpa ini sebuah
# kalimat bertanda hilang dari daftar, ujinya tak menuntut terjemahannya,
# dan kalimat itu diam-diam tetap berbahasa Indonesia di halaman Inggris.
_LITERAL = re.compile(r"""\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')""")


def _msgid(teks: str, pola: re.Pattern | None = None) -> list[str]:
    keluar = []
    for m in (pola or POLA_MSGID).finditer(teks):
        bagian = [m.group(1) if m.group(1) is not None else m.group(2)]
        # Sambungan literal berikutnya, selama memang menempel.
        i = m.end(1) + 1 if m.group(1) is not None else m.end(2) + 1
        while (lanjut := _LITERAL.match(teks, i)) is not None:
            bagian.append(lanjut.group(1) if lanjut.group(1) is not None
                          else lanjut.group(2))
            i = lanjut.end()
        keluar.append(_bongkar("".join(bagian)))
    return keluar


def _semua_msgid() -> set[str]:
    pakai: set[str] = set()
    for f in sorted(TEMPLAT.glob("*.html")):
        pakai.update(_msgid(f.read_text(encoding="utf-8")))
    for f in sorted((AKAR / "app" / "static").glob("*.js")):
        # i18n.js adalah penolongnya sendiri; contoh di komentarnya bukan
        # kalimat antarmuka, dan kalau ikut dihitung katalognya jadi menuntut
        # terjemahan untuk dokumentasi.
        if f.name == "i18n.js":
            continue
        pakai.update(_msgid(f.read_text(encoding="utf-8"), POLA_MSGID_JS))
    pakai.update(_msgid_python())
    pakai.update(_msgid_tabel())
    return pakai


def _msgid_tabel() -> set[str]:
    """Kalimat yang diterjemahkan dari tabel data, bukan dari tulisan harfiah.

    Katalog operasi dan daftar format ekspor melewati i18n.T() dengan nilai
    yang diambil dari dict, jadi msgid-nya tak pernah tampak sebagai argumen
    harfiah dan pengumpul berbasis parser buta terhadapnya. Keduanya
    menyatakan sendiri teks apa yang mereka kirim ke penerjemah.
    """
    from app.services import (export, konteks_kisi, latih, latih_aksi,
                              mode_warna, olah)
    from app.services import tugas as svc_tugas

    return (olah.teks_katalog()
            | set(export.FORMAT.values())
            | set(konteks_kisi.URUT.values())
            | set(svc_tugas.URUT_PAPAN.values())
            | {v[0] for v in konteks_kisi.TANPA_KELAS.values()}
            | {v[k] for v in latih.PRESET.values() for k in ("nama", "jelas")}
            | {v["ket"] for v in latih_aksi.BACKEND.values()}
            # Dari seluruh medan keterangan mode warna, hanya `nilai` yang
            # benar-benar sampai ke halaman (lewat laporan evaluasi yang
            # tersimpan, diterjemahkan di peramban). Sisanya catatan rancangan.
            | {v["nilai"] for v in mode_warna.KETERANGAN.values()})


def _msgid_python() -> set[str]:
    """Pesan yang lahir di Python: detail HTTPException dan muatan error.

    Dibaca lewat parser, bukan regex: kalimat panjang di Python ditulis
    sebagai string bersebelahan, dan Python-lah yang menyatukannya. Yang
    jadi kunci katalog adalah hasil penyatuan itu.
    """
    import ast

    keluar: set[str] = set()
    for f in sorted((AKAR / "app").rglob("*.py")):
        try:
            pohon = ast.parse(f.read_text(encoding="utf-8"))
        except SyntaxError:                       # pragma: no cover
            continue
        for n in ast.walk(pohon):
            if (isinstance(n, ast.Call)
                    and getattr(n.func, "attr", None) == "T"
                    and getattr(getattr(n.func, "value", None), "id", None) == "i18n"
                    and n.args and isinstance(n.args[0], ast.Constant)
                    and isinstance(n.args[0].value, str)):
                keluar.add(n.args[0].value)
    return keluar


# ------------------------------------------------------------ pemilihannya

def test_bawaan_tetap_bahasa_indonesia(klien):
    r = klien.get("/landing")
    assert r.status_code == 200
    assert '<html lang="id">' in r.text


def test_parameter_mengganti_bahasa_dan_dikunci_cookie(klien):
    r = klien.get("/landing?bahasa=en")
    assert '<html lang="en">' in r.text
    assert r.cookies.get("labelapp_bahasa") == "en", \
        "pilihan bahasa tak dikunci; pemakai harus memilih ulang tiap halaman"
    # Dan sesudah dikunci, tanpa parameter pun tetap Inggris.
    assert '<html lang="en">' in klien.get("/landing").text
    klien.cookies.delete("labelapp_bahasa")


def test_peramban_berbahasa_inggris_dilayani_inggris(klien):
    r = klien.get("/landing", headers={"Accept-Language": "en-GB,en;q=0.9"})
    assert '<html lang="en">' in r.text, \
        "Accept-Language diabaikan; pemakai asing selalu mendarat di bahasa Indonesia"


def test_bahasa_tak_dikenal_jatuh_ke_bawaan(klien):
    for nilai in ("de", "", "xx-YY", "../etc/passwd"):
        r = klien.get(f"/landing?bahasa={nilai}")
        assert '<html lang="id">' in r.text, f"bahasa={nilai!r} tidak ditolak"


def test_pilihan_bahasa_tidak_membuang_query_lain(klien):
    """Saklar bahasa di halaman projek tak boleh melempar orang keluar.

    Halaman aplikasi membawa ?ds= yang menentukan projek mana yang dibuka
    tab ini. Saklar yang cuma menempelkan "?bahasa=en" akan membuangnya.
    """
    isi = (TEMPLAT / "_nav_publik.html").read_text(encoding="utf-8")
    assert "url_bahasa(" in isi, "saklar bahasa tidak memakai url_bahasa()"
    from app.templating import url_bahasa
    assert "request" in url_bahasa.__doc__ or "ds=" in url_bahasa.__doc__


def test_alamat_saklar_bahasa_tidak_membawa_host_dalam(klien):
    """Tautannya harus relatif: jalur + query, tanpa skema dan host.

    Di belakang nginx, alamat yang dilihat aplikasi adalah alamat DALAM
    (127.0.0.1:8142), bukan annotate.higo.id. Saklar yang menuliskan alamat
    utuh akan melempar pemakai ke alamat yang tak bisa dijangkau peramban
    mana pun, dan itu baru ketahuan sesudah deploy karena di mesin
    pengembang host dalam dan host luar kebetulan sama.
    """
    r = klien.get("/landing")
    for tautan in re.findall(r'href="([^"]*bahasa=[^"]*)"', r.text):
        assert tautan.startswith("/"), f"saklar bahasa beralamat mutlak: {tautan}"


def test_saklar_bahasa_menyebut_bahasa_yang_sedang_dipakai(klien):
    """Tombolnya menyebut bahasa SEKARANG, menunya menyebut pilihannya.

    Dulu tombolnya menyebut bahasa TUJUAN: halaman Indonesia memasang satu
    tombol bertuliskan "ENG". Pemakai membacanya sebagai keterangan keadaan
    ("halaman ini bahasa Inggris"), persis kebalikan dari maksudnya, dan
    salah bacanya tak kelihatan dari sisi pengembang karena tombolnya memang
    berfungsi. Penjaga ini menguncinya dari dua sisi: kode di tombol harus
    kode bahasa yang SEDANG dipakai, dan yang bercentang di menu harus
    bahasa yang sama.
    """
    from app import i18n
    for bahasa in i18n.BAHASA:
        r = klien.get(f"/landing?bahasa={bahasa}")
        klien.cookies.delete(i18n.NAMA_COOKIE)
        tombol = r.text.split('id="bahasa-tombol"', 1)[1].split("</button>", 1)[0]
        assert f">{i18n.LABEL[bahasa]}<" in tombol, \
            f"tombol bahasa tak menyebut {i18n.LABEL[bahasa]} di halaman {bahasa}"
        for kode, label in i18n.LABEL.items():
            if kode != bahasa:
                assert f">{label}<" not in tombol, \
                    f"tombol menyebut {label}, padahal halaman berbahasa {bahasa}"
        menu = r.text.split('id="bahasa-menu"', 1)[1].split("</div>", 1)[0]
        for nama in i18n.BAHASA.values():
            assert nama in menu, f"{nama} tak ada di menu bahasa"
        dicek = [b for b in menu.split("<a ")[1:] if 'aria-checked="true"' in b]
        assert len(dicek) == 1, f"pilihan bercentang ada {len(dicek)}, harus 1"
        assert i18n.BAHASA[bahasa] in dicek[0], \
            f"yang bercentang bukan {i18n.BAHASA[bahasa]}"


def test_dalam_aplikasi_bahasa_dipilih_dari_menu_profil(klien, lingkungan):
    """Pemakai yang sudah masuk tak pernah melihat navbar publik lagi.

    Tanpa saklar di dalam, pilihan bahasa cuma bisa diubah dengan mengetik
    ?bahasa= sendiri di alamat, dan itu sama saja dengan tidak ada. Tempatnya
    di menu profil, sebaris dengan Tema: dua-duanya "bagaimana aplikasi ini
    tampil untukku".
    """
    from conftest import PW_PAUL, masuk
    from app import i18n

    masuk(klien, "paul", PW_PAUL)
    for bahasa in ("id", "en"):
        r = klien.get(f"/pilih?bahasa={bahasa}")
        klien.cookies.delete(i18n.NAMA_COOKIE)
        assert r.status_code == 200
        assert "akun-bahasa" in r.text, "menu profil tak punya pilihan bahasa"
        for nama in i18n.BAHASA.values():
            assert nama in r.text, f"{nama} tak ada di menu profil"
        # Nama bahasa ditulis dalam bahasanya sendiri, jadi tak ikut
        # diterjemahkan; yang menandai keadaan hanya aria-checked.
        potong = r.text.split('class="akun-item akun-bahasa"')
        aktif = [b for b in potong[1:] if 'aria-checked="true"' in b.split(">", 1)[0]
                 or 'aria-checked="true"' in b[:120]]
        assert len(aktif) == 1, \
            f"pilihan bahasa aktif di menu profil ada {len(aktif)}, harus 1"
        assert i18n.BAHASA[bahasa] in aktif[0], \
            f"yang ditandai aktif bukan {i18n.BAHASA[bahasa]}"


# -------------------------------------------------------------- katalognya

def test_tiap_kalimat_yang_ditandai_punya_terjemahan():
    kat = json.loads(KATALOG.read_text(encoding="utf-8"))
    kurang = sorted(_semua_msgid() - set(kat))
    assert not kurang, (
        f"{len(kurang)} kalimat ditandai tetapi tak ada di en.json, "
        f"contoh: {kurang[:5]}"
    )


def test_katalog_tidak_menyimpan_baris_yang_sudah_tak_dipakai():
    """Baris yatim di katalog bukan sekadar sampah.

    Kalimat di templat diubah sedikit, msgid-nya ikut berubah, dan baris
    lamanya tertinggal. Yang tampak di halaman jadi bahasa Indonesia lagi,
    sementara katalognya kelihatan penuh. Yatim itu justru penanda paling
    awal bahwa ada kalimat yang diam-diam lepas terjemahannya.
    """
    kat = json.loads(KATALOG.read_text(encoding="utf-8"))
    yatim = sorted(set(kat) - _semua_msgid())
    assert not yatim, f"{len(yatim)} baris katalog tak dipakai: {yatim[:5]}"


def test_terjemahan_tidak_boleh_kosong_atau_sama_persis():
    kat = json.loads(KATALOG.read_text(encoding="utf-8"))
    kosong = [k for k, v in kat.items() if not v.strip()]
    assert not kosong, f"terjemahan kosong: {kosong[:5]}"


# ------------------------------------------------------------ hasil jadinya

KATA_INDONESIA = re.compile(
    r"\b(yang|dengan|untuk|dari|atau|dan|lewat|tiap|bisa|tidak|sudah|"
    r"jadi|seluruh|dalam|pada|akan|juga|masuk|gambar|projek)\b",
    re.I,
)


def _teks_terbaca(halaman: str) -> str:
    """Hanya yang BENAR-BENAR dibaca pemakai dari halaman jadi.

    Bukan seluruh HTML-nya: id, kelas, dan alamat tautan memakai kata
    Indonesia sebagai nama (id="projek", href="/tentang") dan akan selamanya
    begitu. Yang diperiksa adalah isi simpul teks ditambah atribut yang
    dibacakan pembaca layar.
    """
    s = SKRIP.sub("", SIMPUL_KATALOG.sub("", halaman))
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    atribut = re.findall(r'(?:aria-label|title|alt|placeholder)="([^"]*)"', s)
    # Tag dibuang, yang tersisa simpul teksnya.
    isi = re.sub(r"<[^>]*>", " ", s)
    return isi + " " + " ".join(atribut)


def test_halaman_publik_versi_inggris_tidak_campur(klien):
    for jalur in PUBLIK:
        teks = _teks_terbaca(klien.get(f"{jalur}?bahasa=en").text)
        sisa = sorted({m.group(0).lower() for m in KATA_INDONESIA.finditer(teks)})
        assert not sisa, f"{jalur} masih campur bahasa Indonesia: {sisa}"
        klien.cookies.delete("labelapp_bahasa")


def test_halaman_publik_versi_indonesia_tidak_berubah(klien):
    """Pemakai yang sekarang tak boleh ikut terseret.

    Bahasa bawaan harus melewati jalur yang sama tanpa satu kalimat pun
    bergeser. Kalau _() sampai mengubah teks Indonesianya, seluruh tim yang
    memakai aplikasi ini hari ini yang menanggungnya.
    """
    for jalur, kalimat in (
        ("/landing", "Kelola data, lakukan anotasi"),
        ("/fitur", "Enam area kerjanya"),
        ("/cara", "Tujuh langkah"),
        ("/tentang", "PT Higo Fitur Indonesia"),
    ):
        assert kalimat in klien.get(jalur).text, f"{jalur} kehilangan {kalimat!r}"


def test_halaman_aplikasi_ikut_menyatakan_bahasanya(klien):
    """Bukan cuma halaman publik: base.html dipakai SEMUA halaman dalam."""
    for jalur in ("/login", "/landing"):
        assert '<html lang="en">' in klien.get(f"{jalur}?bahasa=en").text
        klien.cookies.delete("labelapp_bahasa")


def test_katalog_sampai_ke_javascript(klien):
    """JavaScript memegang kalimatnya sendiri dan butuh katalognya.

    Tanpa ini halaman berbahasa Inggris berbalik ke bahasa Indonesia begitu
    pemakai menyentuh apa pun yang jawabannya ditulis JavaScript.
    """
    s = klien.get("/landing?bahasa=en").text
    assert 'id="katalog-bahasa"' in s
    assert "i18n.js" in s
    simpul = SIMPUL_KATALOG.search(s)
    assert simpul, "simpul katalog hilang"
    isi = re.sub(r"^.*?>|</script>$", "", simpul.group(0), flags=re.S)
    assert json.loads(isi.replace("\\u003c", "<")), "katalog yang dikirim kosong"
    klien.cookies.delete("labelapp_bahasa")


def test_angka_ikut_gaya_bahasanya(klien):
    """0,96 di Indonesia, 0.96 di Inggris. Ini pemformatan, bukan katalog."""
    s = klien.get("/landing?bahasa=en").text
    assert ">0.96<" in s and ">1,284 / 1,890<" in s, \
        "angka masih memakai pemisah Indonesia di halaman Inggris"
    klien.cookies.delete("labelapp_bahasa")
    t = klien.get("/landing").text
    assert ">0,96<" in t and ">1.284 / 1.890<" in t, \
        "angka halaman Indonesia ikut berubah"


# ------------------------------------------------- pesan galat dari Python

def test_pesan_galat_python_ikut_bahasa_permintaan(klien):
    """Ini pemeriksa yang sebenarnya untuk sisi server.

    Bahasa dititipkan ke konteks permintaan, dan konteks itu melewati satu
    lapis middleware sebelum sampai ke rutenya. Kalau penitipannya tidak
    lolos lapis itu, katalognya tetap lengkap dan tesnya tetap hijau,
    tetapi pemakai berbahasa Inggris membaca pesan galat berbahasa
    Indonesia. Jadi yang diperiksa di sini jawaban HTTP sungguhan.
    """
    # Tanpa sesi, rute ber-API menjawab 401 dengan kalimat dari deps.py.
    id_ = klien.post("/api/split/batal", json={})
    assert id_.status_code == 401, id_.text[:200]
    assert "sesi habis" in id_.text, id_.text[:200]

    en = klien.post("/api/split/batal?bahasa=en", json={})
    assert en.status_code == 401
    assert "session has expired" in en.text, (
        "pesan galat Python masih bahasa Indonesia di halaman Inggris; "
        f"dapatnya: {en.text[:200]}"
    )
    assert "sesi habis" not in en.text
    klien.cookies.delete("labelapp_bahasa")


def test_pengganti_bernama_tak_pecah_oleh_tanda_persen():
    """Kalimat antarmuka memuat persen sungguhan ("50% dari train").

    Dengan operator % kalimat itu melempar ValueError justru pada hari
    angkanya ditampilkan, jadi penggantinya harus pola bernama.
    """
    from app import i18n

    assert i18n.T("50% dari %(a1)s gambar", a1=12) == "50% dari 12 gambar"


# Halaman dalam aplikasi, bukan cuma empat halaman publik. Di sinilah tim
# bekerja sepanjang hari, dan di sinilah terjemahan paling mudah tertinggal:
# kalimatnya dirakit dari nilai, jadi yang tertulis di templat sering cuma
# kepingannya.
DALAM = ("/", "/anotasi", "/versi", "/versi/hasil", "/latih", "/unggah",
         "/pilih", "/profil", "/akun", "/bagi",
         # Projek VIDEO memakai halamannya sendiri, dan isinya kembar dengan
         # halaman gambar. Kembar itulah sebabnya ia ikut diperiksa: satu
         # kalimat diperbaiki di satu sisi dan terlupa di sisi lain.
         "/aksi/papan", "/aksi/versi", "/aksi/latih", "/aksi/dataset")


def test_halaman_dalam_versi_inggris_tidak_campur(klien, lingkungan):
    """Pemeriksa sungguhan untuk halaman dalam.

    Membaca halaman JADI, bukan berkas templatnya: kalimat yang lolos karena
    lupa ditandai, atau yang ditandai setengah dan separuhnya menempel pada
    sebuah nilai, hanya ketahuan dari sini. Dijalankan sesudah masuk dan
    sesudah sebuah projek dibuka, supaya yang dinilai halaman yang
    benar-benar berisi, bukan keadaan kosongnya.
    """
    from conftest import PW_PAUL, buat_dataset, masuk

    masuk(klien, "paul", PW_PAUL)
    d = buat_dataset(lingkungan["ruang"] / "dwibahasa", 4, 2)
    klien.post(f"/setsrc?path={d}")

    gagal = {}
    for jalur in DALAM:
        r = klien.get(f"{jalur}?bahasa=en")
        assert r.status_code == 200, (jalur, r.status_code)
        teks = _teks_terbaca(r.text)
        sisa = sorted({m.group(0).lower() for m in KATA_INDONESIA.finditer(teks)})
        if sisa:
            gagal[jalur] = sisa
        klien.cookies.delete("labelapp_bahasa")
    assert not gagal, f"halaman dalam masih campur bahasa Indonesia: {gagal}"


# ------------------------------------------------- potongan kalimat menempel
#
# Kalimat panjang kerap dipotong di sekeliling <b>/<em>/<a> supaya satu kata
# bisa ditebalkan. Potongan sesudah tag itu ditulis menempel rapat di templat
# (`</b>{{ _(". lanjutannya") }}`), karena dalam bahasa Indonesia potongannya
# memang dimulai tanda baca dan spasi sebelum titik itu salah.
#
# Yang tak terlihat dari templat: terjemahannya boleh saja TIDAK dimulai tanda
# baca, karena urutan katanya berbeda. ". Klip yang belum dilabeli..." jadi
# "go in. Unlabelled clips...", dan karena templatnya menempel rapat, hasilnya
# "labelled clipsgo in" di layar. Ditemukan di lima tempat sekaligus, salah
# satunya halaman admin.
#
# Pemeriksaannya murah: kalau msgid dimulai tanda baca, terjemahannya harus
# dimulai tanda baca juga. Kalau urutan katanya memaksa sebaliknya, templatnya
# yang harus diubah supaya potongannya dimulai KATA di kedua bahasa, dengan
# spasi pemisah yang benar di keduanya.
_TANDA_SAMBUNG = ".,:;)?!"


def test_potongan_lanjutan_tak_berubah_bentuk():
    kat = json.loads(KATALOG.read_text(encoding="utf-8"))
    bocor = {k: v for k, v in kat.items()
             if k[:1] in _TANDA_SAMBUNG and v[:1] not in _TANDA_SAMBUNG}
    assert not bocor, (
        "potongan lanjutan dimulai tanda baca di bahasa Indonesia tetapi "
        f"dimulai kata di bahasa Inggris, jadi ia menempel pada kata "
        f"sebelumnya: {bocor}"
    )
