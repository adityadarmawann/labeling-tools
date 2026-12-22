"""
Dua bahasa untuk seluruh aplikasi: Indonesia (bawaan) dan Inggris.

CARA KERJANYA, dan kenapa begini.

Kuncinya adalah KALIMAT INDONESIANYA SENDIRI, bukan kode seperti
"tombol.simpan". Ini pola msgid gettext, dan dipakai di sini karena satu
sifatnya: kalau sebuah kalimat belum diterjemahkan, yang muncul adalah
kalimat aslinya, bukan kode mentah. Aplikasi ini dipakai tim sungguhan
pada jam kerja; halaman yang setengah diterjemahkan masih bisa dipakai,
halaman penuh "tombol.simpan" tidak.

  {{ _("Simpan") }}   ->  id: "Simpan"      en: "Save"
  {{ _("Belum ada") }} -> id: "Belum ada"   en: "Belum ada"  (belum ditata)

Katalognya berkas JSON per bahasa di app/locales/<kode>.json, isinya peta
datar kalimat Indonesia -> terjemahannya. Tidak ada langkah kompilasi, jadi
deploy.sh tidak perlu berubah.

KODE BAHASA mengikuti BCP 47 (RFC 5646): "id" dan "en". Kode itu yang
dipasang di <html lang="...">, dipakai pembaca layar untuk memilih suara
dan oleh peramban untuk tanda baca serta pemenggalan kata.

URUTAN PEMILIHAN BAHASA, dari yang paling kuat:
  1. ?bahasa=en di URL      (dipakai saklar bahasa; langsung dikunci cookie)
  2. cookie labelapp_bahasa (pilihan pemakai yang sudah pernah memilih)
  3. header Accept-Language (bawaan peramban, dinegosiasi apa adanya)
  4. "id"                    (bawaan aplikasi)
"""
from __future__ import annotations

import contextvars
import json
import re
from pathlib import Path

KODE_BAWAAN = "id"
# Nama di saklar bahasa ditulis dalam bahasanya sendiri (endonim). Pemakai
# yang tidak mengerti bahasa yang sedang tampil tetap mengenali "English".
BAHASA = {"id": "Bahasa Indonesia", "en": "English"}
# Kode pendek untuk saklar di navbar, tempat nama utuhnya tidak muat. Bukan
# kode BCP 47-nya: "ENG" dipakai karena begitulah situs Indonesia menulisnya,
# dan yang dibaca orang di sini memang labelnya, bukan kodenya. Kode yang
# sebenarnya tetap berjalan di hreflang dan di alamat halaman.
LABEL = {"id": "ID", "en": "ENG"}
NAMA_COOKIE = "labelapp_bahasa"
# Setahun. Pilihan bahasa bukan sesi: pemakai memilih sekali.
UMUR_COOKIE = 60 * 60 * 24 * 365

DIR_LOKAL = Path(__file__).resolve().parent / "locales"

_katalog: dict[str, dict[str, str]] = {}


def muat(paksa: bool = False) -> None:
    """Baca semua katalog ke memori. Dipanggil sekali saat start."""
    global _katalog
    if _katalog and not paksa:
        return
    isi: dict[str, dict[str, str]] = {}
    for kode in BAHASA:
        if kode == KODE_BAWAAN:
            continue
        f = DIR_LOKAL / f"{kode}.json"
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # Katalog hilang atau rusak bukan alasan aplikasi mati. Tanpa
            # katalog, semua kalimat jatuh ke bahasa Indonesia.
            data = {}
        isi[kode] = {k: v for k, v in data.items() if isinstance(v, str) and v}
    _katalog = isi


def terjemah(teks: str, bahasa: str) -> str:
    """Satu kalimat. Tak ada di katalog -> kalimat aslinya."""
    if not teks or bahasa == KODE_BAWAAN:
        return teks
    muat()
    return _katalog.get(bahasa, {}).get(teks, teks)


def katalog(bahasa: str) -> dict[str, str]:
    """Seluruh katalog satu bahasa, untuk dikirim ke JavaScript."""
    if bahasa == KODE_BAWAAN:
        return {}
    muat()
    return _katalog.get(bahasa, {})


def _dari_header(nilai: str) -> str | None:
    """Accept-Language -> kode bahasa yang didukung, atau None.

    Dinegosiasi apa adanya: urutan q diikuti, subtag wilayah dibuang
    ("en-GB" dihitung "en"), dan bahasa yang tidak didukung dilewati.
    """
    if not nilai:
        return None
    pilihan: list[tuple[float, str]] = []
    for bagian in nilai.split(","):
        potong = bagian.strip().split(";")
        kode = potong[0].strip().lower().split("-")[0]
        bobot = 1.0
        for p in potong[1:]:
            p = p.strip()
            if p.startswith("q="):
                try:
                    bobot = float(p[2:])
                except ValueError:
                    bobot = 0.0
        if kode in BAHASA and bobot > 0:
            pilihan.append((bobot, kode))
    if not pilihan:
        return None
    return max(pilihan, key=lambda x: x[0])[1]


def pilih(request) -> str:
    """Bahasa untuk satu permintaan. Lihat urutan di kepala modul."""
    q = (request.query_params.get("bahasa") or "").strip().lower()
    if q in BAHASA:
        return q
    c = (request.cookies.get(NAMA_COOKIE) or "").strip().lower()
    if c in BAHASA:
        return c
    return _dari_header(request.headers.get("accept-language", "")) or KODE_BAWAAN


# ---------------------------------------------------------------- sisi server
#
# Sebagian kalimat yang dibaca pemakai lahir di Python, bukan di templat:
# detail HTTPException dan muatan {"error": ...} yang dipasang JavaScript ke
# layar. Kalimat itu tidak lewat Jinja, jadi penerjemahnya tak bisa membaca
# `request` seperti global templat.
#
# Menyalurkan `request` ke ratusan tempat berarti mengubah tanda tangan fungsi
# yang sebagian tak pernah menyentuh HTTP sama sekali. Jadi bahasanya
# dititipkan ke konteks permintaan: middleware menaruhnya sekali, dan T()
# membacanya dari mana pun ia dipanggil dalam permintaan yang sama.
#
# Yang di luar permintaan (pekerjaan latar, skrip) membaca nilai bawaan,
# yaitu bahasa Indonesia. Itu memang yang diinginkan: catatan server dan
# surel bukan milik satu pemakai.
bahasa_kini: contextvars.ContextVar[str] = contextvars.ContextVar(
    "bahasa_kini", default=KODE_BAWAAN
)

_PENGGANTI = re.compile(r"%\(([A-Za-z_][A-Za-z0-9_]*)\)s")


def T(teks: str, **nilai: object) -> str:
    """Terjemahkan kalimat untuk permintaan yang sedang berjalan.

    Penggantinya bernama (%(a1)s), bukan operator %, karena kalimat
    antarmuka sering memuat tanda persen sungguhan ("50% dari train").
    Dengan operator % kalimat itu melempar ValueError justru pada hari
    angkanya kebetulan ditampilkan.
    """
    return isi(terjemah(teks, bahasa_kini.get()), **nilai)


def isi(teks: str, **nilai: object) -> str:
    """Isikan pengganti bernama ke kalimat yang SUDAH diterjemahkan.

    Dipisah dari T() karena Jinja punya jalurnya sendiri: di templat bahasa
    diambil dari konteks permintaan, bukan dari contextvar, jadi `_()` di
    templating.py menerjemahkan sendiri lalu memanggil fungsi ini.
    """
    if not nilai:
        return teks
    return _PENGGANTI.sub(
        lambda m: str(nilai[m.group(1)]) if m.group(1) in nilai else m.group(0),
        teks,
    )


def Tpeta(d: dict[str, str]) -> dict[str, str]:
    """Terjemahkan nilai sebuah tabel pilihan, kuncinya dibiarkan.

    Tabel seperti URUT dan URUT_PAPAN memakai kuncinya di URL dan nilainya
    sebagai label menu. Kunci TIDAK boleh ikut diterjemahkan: ia bagian dari
    alamat, dan menerjemahkannya berarti tautan lama berhenti bekerja.

    Msgid tabel seperti ini tak pernah tampak sebagai argumen harfiah, jadi
    tabelnya harus ikut didaftarkan di uji dua bahasa (lihat _msgid_tabel).
    """
    return {k: T(v) for k, v in d.items()}
