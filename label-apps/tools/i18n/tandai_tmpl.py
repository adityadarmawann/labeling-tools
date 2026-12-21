#!/usr/bin/env python3
"""Codemod: ubah templat literal berteks Indonesia jadi T() berpengganti.

KENAPA PERLU SENDIRI. Penanda string biasa (tandai_js.py) cuma melihat
'...' dan "...". Padahal kalimat terpanjang di aplikasi ini justru ditulis
sebagai templat literal `... ${n} ...`, karena memang menyebut angka atau
nama. Kalau yang dibungkus hanya string biasa, satu kalimat bisa jadi
setengah Inggris: potongan tetapnya ikut katalog, bagian ${} tetap
Indonesia. Itu lebih buruk daripada tidak diterjemahkan sama sekali.

Jadi di sini templatnya dipindah utuh ke katalog, dan setiap ${...}
diganti pengganti bernama:

    `${n} dari ${m} gambar belum dianotasi`
    ->  T('%(a1)s dari %(a2)s gambar belum dianotasi', {a1: n, a2: m})

Nama pengganti sengaja urut (a1, a2, ...) dan bukan nama variabelnya,
supaya penerjemah boleh memindahkan urutan kata tanpa menyentuh kode.

Pemindaiannya memakai pelacak keadaan, bukan regex: backtick juga muncul
di dalam komentar dan di dalam string biasa, dan kalau itu ikut terbaca
sebagai templat, hasilnya kode rusak diam-diam.

CARA PAKAI
  python3 tools/i18n/tandai_tmpl.py --periksa app/static/app.js
  python3 tools/i18n/tandai_tmpl.py --tulis   app/static/*.js
  python3 tools/i18n/tandai_tmpl.py --kumpul  app/static/*.js
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

KATA = re.compile(
    r"\b(?:yang|dan|tidak|belum|sudah|untuk|dengan|atau|ini|itu|ada|bisa|"
    r"harus|akan|pada|dari|gambar|klip|projek|kelas|versi|dataset|batch|"
    r"anotasi|dipilih|disimpan|dihapus|dibuat|dikirim|minimal|maksimal|"
    r"jumlah|gagal|berhasil|sedang|masih|hanya|dulu|lagi|kosong|terpilih|"
    r"semua|setiap|tiap|unggah|diunggah|unduh|diunduh|latih|dilatih|objek|"
    r"titik|bentuk|tugas|anggota|pelabel|sumber|hasil|keadaan|halaman|"
    r"tutup|batal|dibatalkan|lanjut|ulang|periksa|tunggu|menunggu|sekarang|"
    r"baru|lama|salah|benar|mohon|silakan|coba|dianotasi|dilabeli|dilewati|"
    r"pindah|masukkan|tekan|klik|kirim|simpan|hapus|buat|nama|pilih)\b", re.I)

IDEN = re.compile(r"[A-Za-z0-9_$)\]]")


# Garis miring juga membuka literal regex, dan di dalam regex sering ada
# kutip: /['"]/. Kalau itu terbaca sebagai pembuka string, seluruh sisa
# berkas jadi salah baca dan tak satu pun templat ditemukan. Pembedanya
# hanya satu: regex cuma boleh di tempat yang menunggu NILAI, bukan di
# belakang nilai lain.
SEBELUM_REGEX = re.compile(
    r"(?:[(,=:\[!&|?{};+\-*%~^<>]|\b(?:return|typeof|case|in|of|new|delete|"
    r"void|do|else|instanceof|yield|await)\s*)$")


def _awal_regex(src: str, i: int) -> bool:
    j = i - 1
    while j >= 0 and src[j] in " \t\n\r":
        j -= 1
    if j < 0:
        return True
    return bool(SEBELUM_REGEX.search(src[max(0, j - 12):j + 1]))


def _lewati_regex(src: str, i: int) -> int:
    """i menunjuk '/'. Kembalikan posisi sesudah regex beserta benderanya."""
    j = i + 1
    kelas = False
    while j < len(src):
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == "\n":
            return i + 1          # bukan regex, jangan terjebak
        if kelas:
            if c == "]":
                kelas = False
        elif c == "[":
            kelas = True
        elif c == "/":
            j += 1
            while j < len(src) and src[j].isalpha():
                j += 1
            return j
        j += 1
    return i + 1


def _berteks(t: str) -> bool:
    """Benarkah templat ini kalimat untuk pemakai, bukan selektor atau kelas."""
    polos = re.sub(r"\$\{[^}]*\}", " ", t)
    polos = re.sub(r"<[^>]*>", " ", polos)
    polos = re.sub(r'\b[a-z-]+="[^"]*"', " ", polos)
    if not KATA.search(polos):
        return False
    # Dua kata berurutan: menyingkirkan "kelas-${x}" dan sejenisnya.
    return bool(re.search(r"[A-Za-z]{3}\s+[A-Za-z]{3}", polos))


# Teks di sini masih bentuk SUMBER: "\\n" di templat literal tetap dua
# aksara. Bentuk itu sah juga di dalam string berkutip tunggal, jadi
# garis miringnya TIDAK boleh digandakan lagi. Yang perlu dilarikan cuma
# kutip tunggalnya sendiri dan pindah baris sungguhan.
def _kutip(t: str) -> str:
    aman = re.sub(r"(?<!\\)((?:\\\\)*)'", lambda m: m.group(1) + "\\'", t)
    return "'" + aman.replace("\n", "\\n").replace("\r", "\\r") + "'"


LARI = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v",
        "0": "\0", "\n": ""}


def bongkar(t: str) -> str:
    """Bentuk sumber -> bentuk saat dijalankan. Dipakai penyusun katalog."""
    keluar: list[str] = []
    i = 0
    while i < len(t):
        c = t[i]
        if c != "\\" or i + 1 >= len(t):
            keluar.append(c)
            i += 1
            continue
        d = t[i + 1]
        if d == "u" and i + 2 < len(t) and t[i + 2] == "{":
            j = t.find("}", i + 3)
            keluar.append(chr(int(t[i + 3:j], 16)))
            i = j + 1
        elif d == "u":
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


def _satu(src: str, i: int) -> tuple[int, list]:
    """Baca SATU templat literal yang dimulai di src[i] == '`'.

    Kembalikan (posisi sesudah backtick penutup, bagian). `bagian` berisi
    string untuk teks apa adanya dan tuple (ekspresi,) untuk tiap ${...}.
    Templat bersarang di dalam ${...} dibaca lewat fungsi ini juga, jadi
    tiap aksara cuma dilewati sekali: dulu sisanya dipindai ulang dari
    awal dan berkas sebesar latih.js praktis tak pernah selesai.
    """
    n = len(src)
    i += 1
    bagian: list = []
    buf: list[str] = []
    while i < n:
        d = src[i]
        if d == "\\":
            buf.append(src[i:i + 2])
            i += 2
            continue
        if d == "`":
            i += 1
            break
        if d == "$" and i + 1 < n and src[i + 1] == "{":
            bagian.append("".join(buf))
            buf = []
            i += 2
            mulai = i
            lv = 1
            while i < n and lv:
                e = src[i]
                if e == "\\":
                    i += 2
                    continue
                if e == "/" and i + 1 < n and src[i + 1] == "/":
                    j = src.find("\n", i)
                    i = n if j < 0 else j + 1
                    continue
                if e == "/" and i + 1 < n and src[i + 1] == "*":
                    j = src.find("*/", i + 2)
                    i = n if j < 0 else j + 2
                    continue
                if e == "/" and _awal_regex(src, i):
                    i = _lewati_regex(src, i)
                    continue
                if e in "'\"":
                    j = i + 1
                    while j < n and src[j] != e:
                        j += 2 if src[j] == "\\" else 1
                    i = j + 1
                    continue
                if e == "`":
                    i, _ = _satu(src, i)
                    continue
                if e == "{":
                    lv += 1
                elif e == "}":
                    lv -= 1
                    if not lv:
                        break
                i += 1
            bagian.append((src[mulai:i],))
            i += 1
            continue
        buf.append(d)
        i += 1
    bagian.append("".join(buf))
    return i, bagian


def _petak(src: str) -> list[tuple[int, int, list, bool]]:
    """Cari templat literal tingkat atas beserta bagian-bagiannya."""
    hasil: list[tuple[int, int, list, bool]] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c == "\\":
            i += 2
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c == "/" and _awal_regex(src, i):
            i = _lewati_regex(src, i)
            continue
        if c in "'\"":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            i = j + 1
            continue
        if c == "`":
            tag = i > 0 and bool(IDEN.match(src[i - 1]))
            awal = i
            i, bagian = _satu(src, i)
            hasil.append((awal, i, bagian, tag))
            continue
        i += 1
    return hasil


# ---------------------------------------------------------------- HTML
# Templat yang isinya markup TIDAK dipindah utuh ke katalog. Kalau satu
# blok <div> empat puluh baris jadi satu msgid, susunan berkasnya ikut
# rata jadi satu baris panjang dan tiap perubahan markup sekecil apa pun
# membatalkan terjemahannya. Jadi yang dibungkus hanya simpul teksnya,
# di tempat: `<h4>${T('Metrik terbaik')}</h4>`.

TAG = re.compile(r"<[^>]*>")
ATRIBUT = re.compile(r'\b(title|aria-label|placeholder|alt)="([^"]*)"')
SENTINEL = re.compile("\x00(\\d+)\x00")


def _layak_teks(inti: str) -> bool:
    # Tanda '<' di simpul teks berarti ada tag yang belum tertutup: potongan
    # templat yang disambung di baris berikutnya. Markup bukan urusan katalog.
    if "<" in inti:
        return False
    bersih = SENTINEL.sub(" ", inti)
    bersih = re.sub(r"&[a-z]+;|&#\d+;", " ", bersih)
    if not re.search(r"[A-Za-z]{3}", bersih):
        return False
    if KATA.search(bersih):
        return True
    # Di dalam markup, dua kata berdampingan praktis selalu kalimat; satu kata
    # bisa saja nama format ("CreateML", "YOLO-seg") yang tak perlu ditata.
    return len(re.findall(r"[A-Za-z]{2,}", bersih)) >= 2


def _jadi_T(inti: str, ekspr: list[str]) -> str:
    """Inti teks (boleh ber-sentinel) -> potongan ${T(...)}."""
    pakai: list[str] = []

    def ganti(m):
        pakai.append(ekspr[int(m.group(1))])
        return f"%(a{len(pakai)})s"

    msgid = SENTINEL.sub(ganti, inti)
    panggil = f"T({_kutip(msgid)}"
    if pakai:
        panggil += ", {" + ", ".join(
            f"a{i + 1}: {olah(e)}" for i, e in enumerate(pakai)) + "}"
    return "${" + panggil + ")}"


def _olah_html(bagian: list, kumpul: list[str] | None) -> str:
    ekspr: list[str] = []
    potong: list[str] = []
    for b in bagian:
        if isinstance(b, str):
            potong.append(b)
        else:
            potong.append(f"\x00{len(ekspr)}\x00")
            ekspr.append(b[0])
    penuh = "".join(potong)

    keluar: list[str] = []
    pos = 0

    pre = "<pre" in penuh or "<textarea" in penuh

    def simpan(inti: str) -> None:
        if not pre:
            inti = re.sub(r"\s+", " ", inti)
        if kumpul is not None:
            jadi = bongkar(SENTINEL.sub(lambda m: "%(a)s", inti))
            if jadi not in kumpul:
                kumpul.append(jadi)
        else:
            keluar.append(_jadi_T(inti, ekspr))

    for m in TAG.finditer(penuh):
        teks = penuh[pos:m.start()]
        inti = teks.strip()
        if inti and _layak_teks(inti):
            a = teks.index(inti)
            keluar.append(teks[:a])
            simpan(inti)
            keluar.append(teks[a + len(inti):])
        else:
            keluar.append(teks)
        # Atribut yang ikut dibaca pemakai, mis. title dan aria-label.
        tag = m.group(0)
        sisa = 0
        for am in ATRIBUT.finditer(tag):
            nilai = am.group(2).strip()
            if not nilai or not _layak_teks(nilai):
                continue
            keluar.append(tag[sisa:am.start(2)])
            simpan(nilai)
            sisa = am.end(2)
        keluar.append(tag[sisa:])
        pos = m.end()
    ekor = penuh[pos:]
    inti = ekor.strip()
    if inti and _layak_teks(inti):
        a = ekor.index(inti)
        keluar.append(ekor[:a])
        simpan(inti)
        keluar.append(ekor[a + len(inti):])
    else:
        keluar.append(ekor)

    hasil = "".join(keluar)
    hasil = SENTINEL.sub(lambda m: "${" + olah(ekspr[int(m.group(1))]) + "}", hasil)
    return "`" + hasil + "`"


def _susun(bagian: list, olah_ekspresi) -> str:
    """Rangkai ulang templat literalnya apa adanya, ekspresinya saja diolah."""
    isi = []
    for b in bagian:
        isi.append(b if isinstance(b, str) else "${" + olah_ekspresi(b[0]) + "}")
    return "`" + "".join(isi) + "`"


def olah(src: str, kumpul: list[str] | None = None) -> str:
    keluar: list[str] = []
    pos = 0
    for awal, akhir, bagian, tag in _petak(src):
        teks = "".join(b if isinstance(b, str) else "${}" for b in bagian)
        if tag or not _berteks(teks):
            # Templat ini bukan kalimat, TETAPI di dalam ${...}-nya bisa ada
            # templat lain yang kalimat. Dulu yang begini dilewati seluruhnya,
            # dan kalimat bersarang jadi tak pernah tersentuh.
            if kumpul is not None:
                for b in bagian:
                    if not isinstance(b, str):
                        olah(b[0], kumpul=kumpul)
                continue
            utuh = _susun(bagian, lambda t: t)
            if utuh != src[awal:akhir]:
                continue            # tak yakin, biarkan apa adanya
            dalam = _susun(bagian, olah)
            if dalam == utuh:
                continue
            keluar.append(src[pos:awal])
            keluar.append(dalam)
            pos = akhir
            continue
        if "<" in teks:
            baru = _olah_html(bagian, kumpul)
            if kumpul is not None or baru == src[awal:akhir]:
                continue
            keluar.append(src[pos:awal])
            keluar.append(baru)
            pos = akhir
            continue
        msgid: list[str] = []
        nilai: list[str] = []
        k = 0
        for b in bagian:
            if isinstance(b, str):
                msgid.append(b)
            else:
                k += 1
                msgid.append(f"%(a{k})s")
                nilai.append(f"a{k}: {olah(b[0])}")
        kalimat = "".join(msgid)
        if kumpul is not None:
            jadi = bongkar(kalimat)
            if jadi not in kumpul:
                kumpul.append(jadi)
            continue
        panggil = f"T({_kutip(kalimat)}"
        if nilai:
            panggil += ", {" + ", ".join(nilai) + "}"
        panggil += ")"
        keluar.append(src[pos:awal])
        keluar.append(panggil)
        pos = akhir
    if kumpul is not None:
        return src
    keluar.append(src[pos:])
    return "".join(keluar)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("berkas", nargs="+")
    ap.add_argument("--tulis", action="store_true")
    ap.add_argument("--kumpul", action="store_true")
    a = ap.parse_args()
    semua: list[str] = []
    for nama in a.berkas:
        p = Path(nama)
        isi = p.read_text(encoding="utf-8")
        if a.kumpul:
            olah(isi, kumpul=semua)
            continue
        baru = olah(isi)
        if baru == isi:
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
