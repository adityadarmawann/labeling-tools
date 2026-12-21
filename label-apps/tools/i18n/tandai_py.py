#!/usr/bin/env python3
"""Codemod: bungkus pesan Python yang dibaca pemakai dengan i18n.T().

APA YANG DIBUNGKUS. Hanya kalimat yang benar-benar sampai ke layar:

  - detail HTTPException, yang muncul sebagai pesan galat di peramban
  - nilai {"error": ...} / {"pesan": ...} / {"galat": ...}, yang dipasang
    JavaScript ke toast atau dialog

Catatan log dan keluaran konsol TIDAK disentuh. Pembacanya operator server,
bukan pemakai aplikasi, dan menerjemahkannya hanya mempersulit penelusuran.

KENAPA AST, BUKAN REGEX. Kalimat panjang di Python ditulis sebagai string
bersebelahan:

    {"error": "belum ada satu pun instance lengkap "
              "untuk dijadikan template"}

Regex cuma melihat potongan pertama, dan msgid yang lahir dari situ separuh
kalimat. Parser Python menyatukannya lebih dulu, jadi yang masuk katalog
adalah kalimat utuh seperti yang dibaca orang.

f-string dipecah jadi pengganti bernama, sama seperti di JavaScript:

    f"set kelas '{nama}' tak dikenal"
    ->  i18n.T("set kelas '%(a1)s' tak dikenal", a1=nama)

CARA PAKAI
  python3 tools/i18n/tandai_py.py --periksa app/routers/tugas.py
  python3 tools/i18n/tandai_py.py --tulis   app/routers/*.py
  python3 tools/i18n/tandai_py.py --kumpul  app/**/*.py
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

KUNCI = {"error", "pesan", "galat", "detail"}
DUA_KATA = re.compile(r"[A-Za-z]{3}\s+[A-Za-z]{2}")


def _kalimat(teks: str) -> bool:
    return bool(DUA_KATA.search(teks))


# col_offset dari ast dihitung dalam BYTE UTF-8, bukan aksara. Di berkas yang
# memuat "—" atau "…" selisihnya nyata, dan penggantian yang memakai posisi
# aksara memakan tanda kurung penutup di sebelahnya. Jadi seluruh penggantian
# dikerjakan di atas byte, lalu didekode sekali di akhir.
def _awal_baris(bita: bytes) -> list[int]:
    awal = [0]
    for i, c in enumerate(bita):
        if c == 0x0A:
            awal.append(i + 1)
    return awal


def _simpul_pesan(pohon: ast.AST):
    """Hasilkan simpul nilai yang isinya pesan untuk pemakai."""
    for n in ast.walk(pohon):
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if (isinstance(k, ast.Constant) and k.value in KUNCI
                        and isinstance(v, (ast.Constant, ast.JoinedStr))):
                    yield v
        elif isinstance(n, ast.Call):
            nama = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
            if nama != "HTTPException":
                continue
            calon = []
            if len(n.args) >= 2:
                calon.append(n.args[1])
            for kw in n.keywords:
                if kw.arg == "detail":
                    calon.append(kw.value)
            for v in calon:
                if isinstance(v, (ast.Constant, ast.JoinedStr)):
                    yield v


LOG = {"debug", "info", "warning", "error", "exception", "critical",
       "print", "log"}


def _simpul_balik(pohon: ast.AST):
    """Pesan yang pulang sebagai NILAI, bukan sebagai isi dict.

    Pola yang sering dipakai di router: penolong mengembalikan
    `(None, "belum ada dataset terbuka")`, dan pemanggilnya yang
    membungkusnya jadi {"error": ...}. Dari sisi pemakai pesan itu
    sama persis dengan yang lain, jadi ia juga harus ikut katalog.

    Yang berada di dalam panggilan log DILEWATI: pembacanya operator
    server. Begitu pula operan '+': potongan seperti " tidak ada"
    hanya bermakna bersama nama di depannya, dan penggabungan semacam
    itu lebih baik dikerjakan di tangan jadi pengganti bernama.
    """
    aman: set[int] = set()
    operan: set[int] = set()
    for n in ast.walk(pohon):
        if isinstance(n, ast.Call):
            nama = getattr(n.func, "attr", None) or getattr(n.func, "id", None)
            if nama == "T" or nama in LOG:
                for d in ast.walk(n):
                    if isinstance(d, ast.Constant):
                        aman.add(id(d))
        elif isinstance(n, ast.BinOp):
            for d in (n.left, n.right):
                if isinstance(d, (ast.Constant, ast.JoinedStr)):
                    operan.add(id(d))
    for n in ast.walk(pohon):
        if not isinstance(n, ast.Return) or n.value is None:
            continue
        calon = (list(n.value.elts) if isinstance(n.value, ast.Tuple)
                 else [n.value])
        for v in calon:
            if (isinstance(v, (ast.Constant, ast.JoinedStr))
                    and id(v) not in aman and id(v) not in operan):
                yield v


def _rakit(v: ast.AST, src: str) -> tuple[str, list[str]] | None:
    """Simpul -> (msgid, daftar 'aN=ekspresi'). None kalau bukan kalimat."""
    if isinstance(v, ast.Constant):
        if not isinstance(v.value, str) or not _kalimat(v.value):
            return None
        return v.value, []
    bagian: list[str] = []
    nilai: list[str] = []
    for p in v.values:
        if isinstance(p, ast.Constant) and isinstance(p.value, str):
            bagian.append(p.value)
        elif isinstance(p, ast.FormattedValue):
            nama = f"a{len(nilai) + 1}"
            bagian.append(f"%({nama})s")
            # Lebar dan presisi ikut terbawa: f"{x:.1f}" tetap satu desimal.
            nilai.append(f"{nama}={ast.unparse(ast.JoinedStr(values=[p]))}")
        else:
            return None
    utuh = "".join(bagian)
    if not _kalimat(re.sub(r"%\([a-z0-9_]+\)s", " ", utuh)):
        return None
    return utuh, nilai


def _kutip(t: str) -> str:
    if '"' in t and "'" not in t:
        return "'" + t.replace("\\", "\\\\").replace("\n", "\\n") + "'"
    badan = (t.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n"))
    return '"' + badan + '"'


LEBAR = 88


def _potong(teks: str, lebar: int) -> list[str]:
    """Pecah kalimat di batas kata supaya muat selebar kolom.

    Potongannya disambung lagi oleh Python sebagai string bersebelahan,
    jadi msgid-nya tetap satu kalimat utuh. Yang dijaga di sini cuma lebar
    berkasnya: aslinya memang ditulis terpotong agar muat, dan codemod ini
    tak pantas membuat berkasnya jadi lebih sulit dibaca.
    """
    if len(teks) <= lebar:
        return [teks]
    kata = re.split(r"(?<= )", teks)          # spasi ikut kata di depannya
    keluar: list[str] = []
    baris = ""
    for k in kata:
        if baris and len(baris) + len(k) > lebar:
            keluar.append(baris)
            baris = k
        else:
            baris += k
    if baris:
        keluar.append(baris)
    return keluar


def _panggilan(msgid: str, nilai: list[str], kolom: int, ekor: int,
               rata: int) -> str:
    """Bentuk i18n.T(...) yang muat di kolom, satu baris kalau cukup."""
    satu = f"i18n.T({_kutip(msgid)}"
    if nilai:
        satu += ", " + ", ".join(nilai)
    satu += ")"
    if kolom + len(satu) + ekor <= LEBAR:
        return satu
    # Sambungannya dirata-kan dari awal pernyataan, bukan dari kolom tempat
    # nilainya kebetulan berada; yang kedua membuat lekukannya menjorok jauh.
    dalam = " " * (rata + 4)
    potong = _potong(msgid, LEBAR - len(dalam) - 2)
    badan = ("\n" + dalam).join(_kutip(x) for x in potong)
    hasil = "i18n.T(\n" + dalam + badan
    if nilai:
        gabung = ", ".join(nilai)
        if len(dalam) + len(gabung) + 1 <= LEBAR:
            hasil += ",\n" + dalam + gabung
        else:
            hasil += ",\n" + (",\n".join(dalam + v for v in nilai))
    return hasil + ")"


def _import(src: str, berkas: Path) -> str:
    if re.search(r"^from \.+ import .*\bi18n\b|^from \.+i18n import", src, re.M):
        return src
    titik = ".." if berkas.parent.name in {"routers", "services"} else "."
    baris = src.split("\n")
    akhir = 0
    for i, b in enumerate(baris[:80]):
        if re.match(r"^(from|import)\s", b):
            akhir = i
    baris.insert(akhir + 1, f"from {titik} import i18n")
    return "\n".join(baris)


def olah(src: str, berkas: Path, kumpul: list[str] | None = None,
         balik: bool = False) -> str:
    try:
        pohon = ast.parse(src)
    except SyntaxError:
        return src
    bita = src.encode("utf-8")
    awal = _awal_baris(bita)
    tukar: list[tuple[int, int, bytes]] = []
    simpul = (_simpul_balik(pohon) if balik else _simpul_pesan(pohon))
    for v in simpul:
        hasil = _rakit(v, src)
        if hasil is None:
            continue
        msgid, nilai = hasil
        if kumpul is not None:
            if msgid not in kumpul:
                kumpul.append(msgid)
            continue
        a = awal[v.lineno - 1] + v.col_offset
        b = awal[v.end_lineno - 1] + v.end_col_offset
        if bita[a:b].lstrip().startswith(b"i18n.T("):
            continue
        mulai = bita.rfind(b"\n", 0, a) + 1
        akhir = bita.find(b"\n", b)
        ekor = (akhir if akhir >= 0 else len(bita)) - b
        kolom = len(bita[mulai:a].decode("utf-8"))
        depan = bita[mulai:a].decode("utf-8")
        rata = len(depan) - len(depan.lstrip(" "))
        tukar.append((a, b,
                      _panggilan(msgid, nilai, kolom, ekor, rata).encode("utf-8")))
    if kumpul is not None or not tukar:
        return src
    # Satu simpul bisa terbaca dua kali (HTTPException(400, detail=...)), dan
    # satu pesan bisa memuat pesan lain di dalam f-string-nya. Keduanya
    # membuat penggantiannya saling menimpa dan berkasnya rusak, jadi yang
    # bertumpuk disaring dulu: yang terluar menang.
    tukar.sort(key=lambda t: (t[0], -t[1]))
    bersih: list[tuple[int, int, bytes]] = []
    for a, b, ganti in tukar:
        if bersih and a < bersih[-1][1]:
            continue
        if bersih and (a, b) == bersih[-1][:2]:
            continue
        bersih.append((a, b, ganti))
    tukar = bersih
    for a, b, ganti in sorted(tukar, reverse=True):
        bita = bita[:a] + ganti + bita[b:]
    return _import(bita.decode("utf-8"), berkas)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("berkas", nargs="+")
    ap.add_argument("--tulis", action="store_true")
    ap.add_argument("--kumpul", action="store_true")
    ap.add_argument("--balik", action="store_true",
                    help="pesan yang pulang sebagai nilai, bukan isi dict")
    a = ap.parse_args()
    semua: list[str] = []
    for nama in a.berkas:
        p = Path(nama)
        isi = p.read_text(encoding="utf-8")
        if a.kumpul:
            olah(isi, p, kumpul=semua, balik=a.balik)
            continue
        baru = olah(isi, p, balik=a.balik)
        if baru == isi:
            continue
        try:
            ast.parse(baru)
        except SyntaxError as e:
            print(f"LEWAT {p}: hasilnya tak bisa diurai ({e})")
            continue
        if a.tulis:
            p.write_text(baru, encoding="utf-8")
            print(f"ubah  {p}")
        else:
            print(f"akan berubah  {p}")
    if a.kumpul:
        print(json.dumps(semua, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
