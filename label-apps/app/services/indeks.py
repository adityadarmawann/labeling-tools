"""
Indeks metadata projek: fakta tiap gambar di SQLite, bukan ditelusur ulang.

MASALAH YANG DIJAWAB, dengan angkanya.

Membuka projek kini berarti menelusuri folder lalu membaca tiap berkas
anotasi untuk menyusun daftar di memori. Diukur di prod 9 Desember 2026 pada
darma/coca-cola (29.907 gambar, 55.764 berkas):

    buka cache pindai    3,58 dtk
    scanner.scan         4,29 dtk
    bangun peta          0,78 dtk
    sidik_disk           0,16 dtk
    ------------------------------
    total               13,67 dtk, dan daftarnya 866 MB di memori

Ongkos itu tumbuh LURUS dengan jumlah gambar. Dua kali lipat gambar berarti
dua kali lipat waktu buka dan dua kali lipat memori, dan tak ada jumlah RAM
atau GPU yang mengubah sifat itu: yang dikerjakan adalah syscall dan baca
berkas, bukan hitungan yang bisa diparalelkan ke kartu grafis.

Jalan keluarnya sama dengan yang ditempuh CVAT (PostgreSQL) dan Roboflow:
simpan FAKTANYA, jangan turunkan ulang tiap kali. Membuka projek jadi satu
kueri, menyaring dan mengurutkan jadi SQL berindeks, dan halaman cukup
mengambil barisan yang ia tampilkan alih-alih menahan seluruh projek.

TAHAP INI SENGAJA HANYA MENULIS.

Indeksnya dibangun dari hasil pindai yang sudah ada dan belum dibaca siapa
pun. Tujuannya satu: membuktikan ia menghasilkan angka yang SAMA PERSIS
dengan pemindai, sebelum ada satu halaman pun yang bergantung padanya.
Perbandingan itu ada di tests/test_indeks.py.

LETAK BERKASNYA DI LUAR FOLDER PROJEK, dan itu bukan selera.

sidik_disk menghitung jumlah berkas, mtime terbaru, dan total byte folder
projek untuk memutuskan apakah cache pindai masih sah. Indeks yang disimpan
DI DALAM projek akan mengubah ketiganya setiap kali ia ditulis, sehingga
projeknya tampak berubah terus, cache pindainya ditolak terus, dan
pemindaian penuh terjadi setiap kali. Indeksnya duduk di sebelah cache
pindai, di _scan-cache, berkunci hash path yang sama.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from ..log import catat

log = catat("labelapp.indeks")

# Dinaikkan kalau bentuk tabelnya berubah. Indeks versi lama dibuang dan
# dibangun ulang, bukan dibaca dengan bentuk yang salah.
VERSI = 1

SKEMA = """
CREATE TABLE IF NOT EXISTS gambar (
    jalur       TEXT PRIMARY KEY,   -- relatif akar projek
    w           INTEGER NOT NULL,
    h           INTEGER NOT NULL,
    n_bentuk    INTEGER NOT NULL,
    sev         TEXT    NOT NULL,   -- stop / warn / ok, dari scanner.severity
    perlu_dicek INTEGER NOT NULL,   -- hasil auto-label yang belum diperiksa
    kelas       TEXT    NOT NULL    -- kelas unik di gambar ini, dipisah '\\n'
);
CREATE INDEX IF NOT EXISTS i_sev  ON gambar(sev);
CREATE INDEX IF NOT EXISTS i_cek  ON gambar(perlu_dicek);
CREATE TABLE IF NOT EXISTS meta (kunci TEXT PRIMARY KEY, nilai TEXT);
"""


def berkas(uploads_root: Path, src: Path) -> Path:
    """Letak indeks satu projek: di _scan-cache, BUKAN di dalam projeknya."""
    h = hashlib.sha1(str(Path(src)).encode()).hexdigest()[:16]
    return Path(uploads_root) / "_scan-cache" / f"{h}.indeks.sqlite3"


def buka(uploads_root: Path, src: Path) -> sqlite3.Connection:
    p = berkas(uploads_root, src)
    p.parent.mkdir(parents=True, exist_ok=True)
    k = sqlite3.connect(p, timeout=10.0)
    # WAL: pembaca tak memblokir penulis dan sebaliknya. Itu yang membuat satu
    # orang menyimpan anotasi tidak menghentikan sembilan orang yang sedang
    # menggulir grid.
    k.execute("PRAGMA journal_mode=WAL")
    # NORMAL, bukan FULL: isinya bisa dibangun ulang dari disk kapan saja,
    # jadi menunggu fsync tiap tulis itu harga yang tak perlu dibayar.
    k.execute("PRAGMA synchronous=NORMAL")
    k.executescript(SKEMA)
    v = k.execute("SELECT nilai FROM meta WHERE kunci='versi'").fetchone()
    if v is None:
        k.execute("INSERT INTO meta VALUES ('versi', ?)", (str(VERSI),))
        k.commit()
    elif v[0] != str(VERSI):
        # Bentuknya berubah: dibuang dan dibangun ulang, bukan dibaca salah.
        k.executescript("DROP TABLE IF EXISTS gambar; DROP TABLE IF EXISTS meta;")
        k.executescript(SKEMA)
        k.execute("INSERT INTO meta VALUES ('versi', ?)", (str(VERSI),))
        k.commit()
    return k


def _baris(src: Path, it: dict, severity) -> tuple:
    bentuk = it.get("shapes") or []
    kelas = sorted({str(s.get("label") or "") for s in bentuk} - {""})
    try:
        jalur = str(Path(it["img"]).relative_to(src))
    except ValueError:
        jalur = str(it["img"])
    return (jalur, int(it.get("W") or 0), int(it.get("H") or 0), len(bentuk),
            str(severity(it)), 1 if it.get("perlu_dicek") else 0,
            "\n".join(kelas))


def tulis(uploads_root: Path, src: Path, items: list[dict],
          sidik: tuple | None = None) -> int:
    """Tulis seluruh isi projek ke indeks. -> jumlah baris.

    Ditulis borongan dalam satu transaksi: 30 ribu INSERT satu per satu
    berarti 30 ribu commit, dan itu lebih lambat daripada pemindaian yang
    hendak digantikannya.
    """
    from . import scanner
    src = Path(src)
    baris = [_baris(src, it, scanner.severity) for it in items]
    k = buka(uploads_root, src)
    try:
        with k:
            k.execute("DELETE FROM gambar")
            k.executemany(
                "INSERT INTO gambar VALUES (?,?,?,?,?,?,?)", baris)
            if sidik is not None:
                k.execute("INSERT OR REPLACE INTO meta VALUES ('sidik', ?)",
                          (json.dumps(list(sidik)),))
    finally:
        k.close()
    return len(baris)


def ringkas(uploads_root: Path, src: Path) -> dict:
    """Angka ringkas satu projek, dijawab SQL alih-alih perulangan Python."""
    k = buka(uploads_root, src)
    try:
        n = k.execute("SELECT COUNT(*) FROM gambar").fetchone()[0]
        belum = k.execute(
            "SELECT COUNT(*) FROM gambar WHERE sev='stop'").fetchone()[0]
        dicek = k.execute(
            "SELECT COUNT(*) FROM gambar WHERE perlu_dicek=1").fetchone()[0]
        objek = k.execute("SELECT COALESCE(SUM(n_bentuk),0) FROM gambar"
                          ).fetchone()[0]
    finally:
        k.close()
    return {"n": n, "belum": belum, "dicek": dicek, "objek": objek}


def sidik_tersimpan(uploads_root: Path, src: Path):
    """Tanda tangan folder saat indeks ini ditulis, atau None."""
    k = buka(uploads_root, src)
    try:
        r = k.execute("SELECT nilai FROM meta WHERE kunci='sidik'").fetchone()
    finally:
        k.close()
    if not r:
        return None
    try:
        # JSON, bukan eval: isinya datang dari berkas di disk, dan berkas di
        # disk bukan tempat yang pantas dipercaya menjalankan kode.
        return tuple(json.loads(r[0]))
    except Exception:                                    # noqa: BLE001
        return None
