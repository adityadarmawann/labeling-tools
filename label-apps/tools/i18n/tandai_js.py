#!/usr/bin/env python3
"""
Codemod: bungkus kalimat Indonesia di JavaScript dengan T("...").

KENAPA BEDA DARI PENANDA TEMPLAT. Di templat, teks dan kode terpisah rapi:
yang di antara dua tag pasti teks. Di JavaScript tidak ada batas semacam itu.
Satu berkas yang sama memuat kalimat untuk pemakai, selektor CSS, nama kelas,
kunci JSON, dan potongan HTML, semuanya sebagai string biasa. Menebak dengan
"ini string, berarti teks" akan merusak selektor dan menerjemahkan nama kelas.

Jadi penanda ini SENGAJA PENAKUT. Ia hanya membungkus string yang:

  - memuat setidaknya satu kata Indonesia dari daftar di bawah, dan
  - tidak memuat tanda kurung sulur templat ${...}, dan
  - tidak memuat '<' (potongan HTML), dan
  - bukan argumen pertama querySelector/getElementById/classList/dsb.

Sisanya TIDAK disentuh, melainkan dilaporkan lewat --sisa supaya dikerjakan
di tangan. Potongan HTML dan templat literal memang harus dipecah manusia:
yang perlu diterjemahkan cuma teksnya, bukan markup atau nama variabelnya.

CARA PAKAI
  python3 tandai_js.py --periksa app/static/app.js
  python3 tandai_js.py --tulis   app/static/app.js
  python3 tandai_js.py --sisa    app/static/app.js   (yang dilewati)
  python3 tandai_js.py --kumpul  app/static/*.js     (cetak msgid)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Kata yang hampir tak pernah muncul di selektor, nama kelas, atau kunci JSON,
# tetapi hampir selalu muncul di kalimat untuk pemakai.
KATA_ID = r"""(?:yang|dan|tidak|belum|sudah|untuk|dengan|atau|ini|itu|ada|bisa|
harus|akan|pada|dari|ke|di|gambar|klip|projek|kelas|versi|dataset|batch|label|
anotasi|pilih|dipilih|simpan|disimpan|hapus|dihapus|tambah|ditambah|buat|
dibuat|kirim|dikirim|minimal|maksimal|nama|jumlah|gagal|berhasil|sedang|
masih|cuma|hanya|dulu|lagi|kosong|terpilih|semua|setiap|tiap|per|unggah|
diunggah|unduh|diunduh|latih|dilatih|training|objek|titik|bentuk|kotak|
poligon|latar|tugas|anggota|pelabel|sumber|hasil|keadaan|saringan|halaman|
tutup|batal|dibatalkan|lanjut|ulang|periksa|diperiksa|tunggu|menunggu|
sekarang|baru|lama|besar|kecil|salah|benar|mohon|silakan|coba)"""
POLA_ID = re.compile(r"\b" + KATA_ID + r"\b", re.I | re.X)

LIT = re.compile(r"""(?<![\w$])(['"])((?:(?!\1)[^\\\n]|\\.)*)\1""")
# Pemanggilan yang argumennya PASTI bukan kalimat.
PANGGIL_KODE = re.compile(
    r"\b(?:querySelector(?:All)?|getElementById|getElementsByClassName|"
    r"closest|matches|classList\.(?:add|remove|toggle|contains)|"
    r"setAttribute|getAttribute|removeAttribute|addEventListener|"
    r"removeEventListener|createElement|localStorage\.(?:getItem|setItem|removeItem)|"
    r"JSON\.parse|fetch|URL|new URLSearchParams)\s*\(\s*$"
)
SUDAH = re.compile(r"T\(\s*$")


# Daftar kata saja tidak cukup. Kelas CSS memuat kata Indonesia juga
# ("bg-tambah-orang"), begitu pula alamat ("/api/tugas/batalkan-undangan"),
# dan nilai saringan ("semua"). Ketiganya kalau diterjemahkan membuat
# halamannya rusak diam-diam, bukan cuma salah kata. Jadi disaring lagi.
KELAS_CSS = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)+$")
ALAMAT = re.compile(r"^[./]|[?&=]|^https?:")
SATU_KATA_UI = re.compile(r"^[A-Z][A-Za-z]+[.:!?]?$")


def _layak(teks: str) -> bool:
    t = teks.strip()
    if len(t) < 3:
        return False
    if "<" in t or "${" in t or "\\n" in t:
        return False
    if ALAMAT.search(t):
        return False
    if not POLA_ID.search(t):
        return False
    if " " not in t:
        # Satu kata: hanya yang berbentuk kata UI berhuruf besar di awal.
        # Nilai saringan dan kunci JSON ditulis huruf kecil semua, jadi
        # aturan ini menyingkirkan mereka tanpa daftar pengecualian.
        return bool(SATU_KATA_UI.match(t))
    kata = t.split()
    if all(KELAS_CSS.match(k) for k in kata):
        return False
    # Daftar kelas CSS yang mencampur awalan pendek dengan kelas bertanda
    # hubung, mis. "chip ak-unduh" atau "pr pr-pilih". Semuanya huruf kecil,
    # tanpa tanda baca, dan pendek. Kalimat untuk pemakai yang sependek itu
    # praktis selalu punya huruf besar atau tanda baca.
    if (len(kata) <= 4
            and not re.search(r"[.,:;!?()\u2013\u2014]", t)
            and t == t.lower()
            and any("-" in k for k in kata)
            and all(re.fullmatch(r"[a-z0-9-]+", k) for k in kata)):
        return False
    return True


def olah(isi: str, kumpul: list[str] | None = None,
         sisa: list[str] | None = None) -> str:
    keluar: list[str] = []
    pos = 0
    for m in LIT.finditer(isi):
        sebelum = isi[:m.start()]
        teks = m.group(2)
        lewat = (PANGGIL_KODE.search(sebelum[-60:]) is not None
                 or SUDAH.search(sebelum[-4:]) is not None)
        if not lewat and _layak(teks):
            if kumpul is not None:
                if teks not in kumpul:
                    kumpul.append(teks)
                continue
            keluar.append(isi[pos:m.start()])
            keluar.append(f"T({m.group(1)}{teks}{m.group(1)})")
            pos = m.end()
        elif sisa is not None and not lewat and POLA_ID.search(teks):
            if teks not in sisa:
                sisa.append(teks)
    if kumpul is not None or sisa is not None:
        return isi
    keluar.append(isi[pos:])
    return "".join(keluar)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("berkas", nargs="+")
    ap.add_argument("--tulis", action="store_true")
    ap.add_argument("--kumpul", action="store_true")
    ap.add_argument("--sisa", action="store_true")
    a = ap.parse_args()

    semua: list[str] = []
    lewat: list[str] = []
    for nama in a.berkas:
        p = Path(nama)
        isi = p.read_text(encoding="utf-8")
        if a.kumpul:
            olah(isi, kumpul=semua)
            continue
        if a.sisa:
            olah(isi, sisa=lewat)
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
    if a.sisa:
        print(json.dumps(lewat, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
