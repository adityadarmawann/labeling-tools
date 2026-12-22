"""Penjaga dua bahasa untuk sisi PERAMBAN.

test_dua_bahasa.py menjaga templat Jinja. Tetapi sebagian besar kalimat
aplikasi ini ditulis JavaScript: isi menu klik kanan di kanvas, teks tombol
yang berubah saat diklik, pesan konfirmasi, status "Menyimpan…". Penjaga
templat tak melihat satu pun dari itu, dan akibatnya nyata: dengan halaman
berbahasa Inggris, menu klik kanan di halaman pelabel masih berbunyi
"Duplikat", "Salin", "Sembunyikan".

Dua hal yang dijaga, dua sebab yang berbeda:

1. Tiap `T("...")` di JavaScript harus punya terjemahan di en.json. Kalau
   tidak, `T` mengembalikan kalimat Indonesianya apa adanya dan tak ada yang
   tahu: tak ada galat, tak ada log, cuma kata Indonesia menyelip di halaman
   Inggris.

2. Kalimat yang JELAS tampil ke pemakai tidak boleh ditulis mentah tanpa
   `T()`. "Jelas tampil" dibatasi pada posisi yang tak mungkin salah tafsir:
   argumen status()/toast()/alert()/confirm(), penetapan textContent/title/
   placeholder, dan baris menu klik kanan. Sengaja TIDAK memakai tebakan
   "kelihatan seperti bahasa Indonesia": 'kotak', 'latar', dan 'Enter' juga
   bahasa Indonesia, tetapi ketiganya kunci data dan membungkusnya dengan
   T() justru merusak aplikasi.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

AKAR = Path(__file__).resolve().parents[1]
STATIK = AKAR / "app" / "static"
KATALOG = AKAR / "app" / "locales" / "en.json"

# Berkas pustaka pihak ketiga tak ikut dijaga, dan i18n.js sendiri memuat
# contoh pemakaian di komentarnya.
LEWAT_BERKAS = {"i18n.js"}

ESC = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "'": "'", "\\": "\\",
       "/": "/", "b": "\b", "f": "\f", "0": "\0"}

# Backtick IKUT: `toast(`${a.nama} dikeluarkan`)` tak terlihat sama sekali
# selama pola ini cuma mengenal dua jenis kutip, dan justru template literal
# yang dipakai setiap kali kalimatnya membawa angka atau nama.
LITERAL = re.compile(r"""(['"`])((?:\\.|(?!\1).)*)\1""")
SEBELUM_T = re.compile(r"\bT\($")

# Posisi yang isinya pasti dibaca orang.
POSISI = (
    r"\bstatus\(", r"\btoast\(", r"\balert\(", r"\bconfirm\(", r"\bprompt\(",
    r"textContent\s*=\s*", r"\.title\s*=\s*", r"placeholder\s*=\s*",
    r"\['aksi',\s*", r"\['judul',\s*", r"\.label\s*=\s*",
)

# Dikecualikan dengan sebab, bukan karena malas:
#   data.yaml   nama berkas, sama di semua bahasa
#   ${T(...)}   sudah diterjemahkan di dalam template literal
DIKECUALIKAN = {
    ("label.js", "data.yaml"),   # nama berkas, sama di semua bahasa
}


def _buka(teks: str) -> str:
    """Buka escape JavaScript, supaya '\\n' jadi baris baru sungguhan.

    Tanpa ini perbandingan ke katalog selalu meleset untuk kalimat berbaris
    banyak: di berkas sumber ia dua huruf, di en.json ia satu baris baru.
    """
    keluar: list[str] = []
    i = 0
    while i < len(teks):
        c = teks[i]
        if c == "\\" and i + 1 < len(teks):
            n = teks[i + 1]
            if n == "u" and i + 5 < len(teks):
                try:
                    keluar.append(chr(int(teks[i + 2:i + 6], 16)))
                    i += 6
                    continue
                except ValueError:
                    pass
            keluar.append(ESC.get(n, n))
            i += 2
            continue
        keluar.append(c)
        i += 1
    return "".join(keluar)


def _tanpa_komentar(s: str) -> str:
    """Buang komentar TANPA mengubah panjang berkas, supaya nomor baris dan
    posisi huruf tetap bisa dipakai untuk menunjuk letak masalah."""
    s = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), s,
               flags=re.S)
    keluar = []
    for baris in s.split("\n"):
        i = baris.find("//")
        while i > 0 and (baris[:i].count("'") % 2 or baris[:i].count('"') % 2
                         or baris[:i].count("`") % 2):
            i = baris.find("//", i + 1)
        keluar.append(baris[:i] + " " * (len(baris) - i) if i >= 0 else baris)
    return "\n".join(keluar)


def berkas_js() -> list[Path]:
    return [f for f in sorted(STATIK.glob("*.js"))
            if not f.name.endswith(".min.js") and f.name not in LEWAT_BERKAS]


@pytest.fixture(scope="module")
def katalog() -> dict:
    return json.loads(KATALOG.read_text(encoding="utf-8"))


def test_tiap_T_di_javascript_punya_terjemahan(katalog):
    kurang: list[str] = []
    for f in berkas_js():
        s = _tanpa_komentar(f.read_text(encoding="utf-8"))
        for m in LITERAL.finditer(s):
            if not SEBELUM_T.search(s[max(0, m.start() - 2):m.start()]):
                continue
            teks = _buka(m.group(2))
            if teks not in katalog:
                kurang.append(f"{f.name}:{s[:m.start()].count(chr(10)) + 1} {teks!r}")
    assert not kurang, (
        "T() di JavaScript tanpa terjemahan di en.json; dalam mode Inggris "
        "kalimat ini tetap muncul dalam bahasa Indonesia:\n  "
        + "\n  ".join(kurang[:40]))


def test_teks_yang_pasti_dibaca_orang_lewat_T():
    mentah: list[str] = []
    for f in berkas_js():
        s = _tanpa_komentar(f.read_text(encoding="utf-8"))
        for pola in POSISI:
            for m in re.finditer(pola, s):
                if s[m.end():m.end() + 2] == "T(":
                    continue
                lit = LITERAL.match(s[m.end():])
                if not lit:
                    continue
                teks = _buka(lit.group(2))
                if len(teks.strip()) < 2 or not re.search(r"[A-Za-z]", teks):
                    continue
                # Template literal yang isinya sudah diterjemahkan di
                # dalam: placeholder="${T('Cari projek')}". Yang dipasang
                # ke atribut adalah hasil T(), bukan kalimat mentah. Tetapi
                # `Tandai ${n} latar` JUGA mengandung "${", dan dulu ikut
                # lolos lewat celah ini: yang diperiksa kini apa yang TERSISA
                # sesudah penggantinya dibuang, bukan ada-tidaknya "${".
                if "${" in teks and not _berprosa(teks):
                    continue
                if (f.name, teks) in DIKECUALIKAN:
                    continue
                mentah.append(
                    f"{f.name}:{s[:m.end()].count(chr(10)) + 1} {teks!r}")
    assert not mentah, (
        "teks yang pasti dibaca orang ditulis tanpa T(), jadi ia tak pernah "
        "ikut berganti bahasa:\n  " + "\n  ".join(mentah[:40]))


# ---------------------------------------------------------------------------
# Potongan yang DITEMPEL ke hasil T()
# ---------------------------------------------------------------------------
# Kalimat panjang sering dipotong supaya satu kata bisa ditebalkan, atau supaya
# barisnya tidak lewat 100 huruf. Yang terjadi berulang kali: potongan PERTAMA
# dibungkus T(), potongan terakhirnya lupa. Di halaman Indonesia tak ada yang
# tahu, karena T() mengembalikan kalimat Indonesianya apa adanya; di halaman
# Inggris potongan itu berdiri sendirian:
#
#     "Final classes (result) · 5 classes masuk model"
#
# Aturannya sempit dengan sengaja: literal yang BERSEBELAHAN dengan panggilan
# T() lewat `+` di ungkapan yang sama. Kalau tetangganya sudah diterjemahkan,
# potongan di sebelahnya jelas bagian dari kalimat yang sama.

RX_TANPA_PROSA = re.compile(r"<[^>]*>|&[a-z]+;|&#\d+;")
RX_PROSA = re.compile(r"[A-Za-zÀ-ɏ]{3,}")

# Bukan kalimat walau berhuruf: potongan alamat dan atribut HTML.
BUKAN_ALAMAT = re.compile(r"[/=?&]|^[a-z-]+:")

# Kata yang EJAANNYA sama di kedua bahasa, jadi membungkusnya dengan T() cuma
# menambah baris katalog yang terjemahannya identik -- dan itu ditolak
# test_terjemahan_tidak_boleh_kosong_atau_sama_persis. Potongan yang SELURUH
# katanya ada di sini dianggap bukan kalimat. Daftarnya sempit dengan sengaja:
# tiap kata di sini benar-benar dipakai apa adanya di halaman Inggris.
NETRAL = {
    "selected", "checked", "disabled", "hidden", "px", "em", "rem", "mono",
    "halus", "email", "fps", "aug", "cap", "keypoint", "occluded", "visible",
    "train", "valid", "test", "admin", "epoch", "log", "split", "batch",
}


def _ujung_panggilan(s: str, i: int) -> int:
    """Posisi sesudah ')' penutup panggilan yang '(' -nya ada di s[i]."""
    dalam = 0
    kutip = ""
    while i < len(s):
        c = s[i]
        if kutip:
            if c == "\\":
                i += 2
                continue
            if c == kutip:
                kutip = ""
        elif c in "'\"`":
            kutip = c
        elif c == "(":
            dalam += 1
        elif c == ")":
            dalam -= 1
            if dalam == 0:
                return i + 1
        i += 1
    return -1


def _tanpa_pengganti(teks: str) -> str:
    """Buang `${...}` berikut isinya, termasuk kurung kurawal bersarang.

    Regex sederhana `\\$\\{[^{}]*\\}` menyerah pada `${T('x', {a1: y})}`,
    dan itu justru bentuk yang paling sering dipakai: potongan yang sudah
    diterjemahkan DI DALAM template literal.
    """
    keluar: list[str] = []
    i = 0
    while i < len(teks):
        if teks.startswith("${", i):
            dalam = 1
            i += 2
            while i < len(teks) and dalam:
                if teks[i] == "{":
                    dalam += 1
                elif teks[i] == "}":
                    dalam -= 1
                i += 1
            keluar.append(" ")
            continue
        keluar.append(teks[i])
        i += 1
    return "".join(keluar)


def _berprosa(teks: str) -> bool:
    # Tag dan pengganti dibuang DULU: '</div>' mengandung garis miring, dan
    # kalau BUKAN_KALIMAT diperiksa lebih dahulu maka tiap potongan yang
    # kebetulan menutup sebuah tag ikut lolos -- persis kasus
    # "masuk model</div>" yang jadi sebab aturan ini ada.
    sisa = RX_TANPA_PROSA.sub(" ", _tanpa_pengganti(teks))
    if BUKAN_ALAMAT.search(sisa):
        return False
    kata = RX_PROSA.findall(sisa)
    return any(k.lower() not in NETRAL for k in kata)


def test_potongan_yang_ditempel_ke_T_ikut_diterjemahkan():
    mentah: list[str] = []
    for f in berkas_js():
        s = _tanpa_komentar(f.read_text(encoding="utf-8"))
        for m in re.finditer(r"\bT\(", s):
            ujung = _ujung_panggilan(s, m.end() - 1)
            if ujung < 0:
                continue
            # Sesudah penutup: `) + 'potongan'`
            lanjut = re.match(r"\s*\+\s*(['\"`])((?:\\.|(?!\1).)*)\1",
                              s[ujung:])
            if (lanjut and _berprosa(_buka(lanjut.group(2)))
                    and (f.name, _buka(lanjut.group(2))) not in DIKECUALIKAN):
                mentah.append(f"{f.name}:{s[:ujung].count(chr(10)) + 1} "
                              f"{_buka(lanjut.group(2))!r}")
            # Sebelum pembuka: `'potongan' + T(`
            awal = re.search(r"(['\"`])((?:\\.|(?!\1).)*)\1\s*\+\s*$",
                             s[:m.start()])
            if (awal and _berprosa(_buka(awal.group(2)))
                    and (f.name, _buka(awal.group(2))) not in DIKECUALIKAN):
                mentah.append(f"{f.name}:{s[:m.start()].count(chr(10)) + 1} "
                              f"{_buka(awal.group(2))!r}")
    assert not mentah, (
        "potongan kalimat ditempel ke hasil T() tanpa ikut diterjemahkan, "
        "jadi di halaman Inggris ia berdiri sendirian dalam bahasa "
        "Indonesia:\n  " + "\n  ".join(sorted(set(mentah))[:40]))
