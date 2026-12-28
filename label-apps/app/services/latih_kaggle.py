"""
Backend training KEDUA: menjalankan training YOLO di Kaggle lewat API resmi,
sebagai CADANGAN GPU di luar satu-satunya mesin ini.

    python -m app.services.latih_kaggle <folder-projek> <nomor>

Dipanggil latih.jalankan() sebagai subproses terlepas — SAMA seperti
latih_jalan.py (jalur lokal) — jadi seluruh mesin status()/hidup(pid) yang
sudah ada berlaku tanpa diubah: selama poller ini hidup, keadaan "jalan"; saat
ia menulis best.pt + results.csv ke .latih/L<n>/ lalu keluar, status() membaca
hasilnya persis seperti training lokal. Bedanya dengan jalur lokal:

  * TIDAK memakai GPU lokal dan TIDAK mengambil flock GPU -> training Kaggle
    bisa berjalan BERSAMAAN dengan training lokal. Itulah gunanya: satu mesin
    fisik tak lagi jadi satu-satunya lajur.

  * Kaggle membatasi satu run ~12 jam dan ~30 jam GPU/minggu per akun. Maka satu
    training panjang dijalankan BERBILAH (leg): tiap leg berhenti rapi sebelum
    batas waktu (callback wall-clock), menyimpan last.pt, lalu leg berikutnya
    MELANJUTKAN dari bobot itu. Kalau kuota satu akun menipis, poller berpindah
    ke akun berikutnya di pool (rotasi). Satu subproses ini mengorkestrasi
    seluruh rantai dan tahan restart server.

Semua sentuhan jaringan lewat satu fungsi _kg(); tesnya memalsukan itu sehingga
suite tak pernah menyentuh Kaggle.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import latih, sehat
from ..env import env

# Batas waktu satu leg (jam). Di bawah batas keras Kaggle (~12 jam) supaya
# training berhenti rapi dan last.pt sempat tersimpan sebelum kernel dibunuh.
BATAS_JAM = float(env("KAGGLE_BATAS_JAM", "11") or 11)
# Anggaran kuota GPU per akun per 7 hari (jam). Akun dilewati kalau pemakaian
# 7-harinya + satu leg akan menembus ini. Konservatif terhadap batas resmi ~30.
KUOTA_MINGGU_JAM = float(env("KAGGLE_KUOTA_JAM", "28") or 28)
# GPU yang diminta, ditulis ke medan `machine_shape` di kernel-metadata.json.
#
# "NvidiaTeslaT4" adalah T4 x2: Kaggle hanya menyediakan satu opsi T4, dan opsi
# itu memberi dua kartu. Nilainya bukan tebakan -- ia dibaca balik dari server
# lewat `kernels pull -m` pada kernel yang sedang berjalan, dan server menjawab
# persis string ini. Huruf N-nya besar; konstanta lama menulis "nvidiaTeslaT4"
# dengan n kecil.
#
# Dulu konstanta ini MATI: didefinisikan tapi tidak pernah dipakai, dan
# metadata hanya mengirim `enable_gpu: True` sehingga jenis akselerator
# diserahkan ke bawaan Kaggle. Kebetulan bawaannya sama dengan yang
# diinginkan, jadi tidak ada yang rusak. Tetapi menggantungkan pilihan
# perangkat pada bawaan pihak lain berarti ia bisa berubah sepihak tanpa satu
# baris pun di sini ikut berubah, dan tidak ada cara menyetelnya kalau nanti
# perlu perangkat lain.
AKSELERATOR = env("KAGGLE_GPU", "NvidiaTeslaT4") or "NvidiaTeslaT4"
# Kernel Kaggle sesekali ERROR karena sebab sesaat (blip infra, init DDP di
# T4x2) lalu sukses saat diulang dengan konfigurasi yang SAMA — terbukti saat
# uji. Maka satu leg yang gagal TANPA kemajuan dan BUKAN karena kuota dicoba
# ulang beberapa kali dulu sebelum dinyatakan gagal. (Kegagalan kuota tidak
# ikut dihitung di sini — itu memicu rotasi akun, bukan coba-ulang.)
MAKS_COBA_LEG = max(1, int(env("KAGGLE_COBA", "3") or 3))
# Batas "gagal cepat". Leg yang BERJALAN lebih lama dari ini lalu tetap nol
# epoch tidak dianggap kegagalan sesaat, jadi tidak diulang: ulangan hanya
# membakar jam GPU untuk hasil yang sama. Dihitung dari waktu RUNNING, bukan
# waktu mengantre.
MAKS_SIA_SIA_DETIK = int(
    env("KAGGLE_MAKS_SIA_SIA", "1800") or 1800)
# Batas KERAS durasi run kernel (detik), dipasang di `kernels push --timeout`.
# Jaring pengaman: kalau kernel MACET sebelum/di luar training (mis. pip install
# menggantung, dataset tak terbaca), Kaggle memaksa berhenti — jadi tak ada
# skenario kuota GPU terbakar tanpa progres. Di atas BATAS_JAM plus kelonggaran
# untuk pip install + scan dataset + validasi/simpan setelah stop wall-clock;
# Kaggle sendiri tak akan melewati batas globalnya (~12 jam).
TIMEOUT_KERNEL = int(BATAS_JAM * 3600 + 1800)
# Kaggle memproses dataset yang baru diunggah secara ASINKRON: `datasets create`
# balik begitu byte-nya terkirim, sesudah itu Kaggle masih membongkar dan
# mengindeks isinya, dan selama itu dataset BELUM bisa dilampirkan ke kernel.
# Lamanya sebanding ukuran: versi coca-cola v3 berukuran 7,7 GB. Jadi anggaran
# tunggunya ikut ukuran paket, bukan angka tetap.
TUNGGU_SIAP_DASAR = int(env("KAGGLE_TUNGGU_DASAR", "600") or 600)
# Per GB paket. 7,7 GB -> 600 + 7,7*900 = sekitar 2 jam.
TUNGGU_SIAP_PER_GB = int(env("KAGGLE_TUNGGU_PER_GB", "900") or 900)
TUNGGU_SIAP_MAKS = int(env("KAGGLE_TUNGGU_MAKS", "14400") or 14400)


def _sekarang() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# ============================================================
# AKUN & KREDENSIAL
# ============================================================
#
# Token TIDAK PERNAH ada di repo. Diambil dari berkas di luar repo (token_file)
# atau — hanya untuk pool yang ditulis admin sendiri — inline "token".

def _baca_token_file(p: Path) -> str:
    """Baris pertama yang tampak seperti token Kaggle dari sebuah berkas.
    Berkas catatan boleh berisi teks lain; yang diambil token 'KGAT_...' atau,
    kalau tak ada pola itu, baris tak-kosong pertama."""
    try:
        teks = Path(p).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for ln in teks.splitlines():
        ln = ln.strip()
        if ln.startswith("KGAT_") or re.fullmatch(r"[A-Za-z0-9_\-]{20,}", ln):
            return ln
    for ln in teks.splitlines():
        if ln.strip():
            return ln.strip()
    return ""


def _token_dari_spec(spec: dict) -> str:
    if not isinstance(spec, dict):
        return ""
    if spec.get("token"):
        return str(spec["token"]).strip()
    tf = spec.get("token_file")
    return _baca_token_file(Path(tf).expanduser()) if tf else ""


def akun_pool(settings) -> list[dict]:
    """Daftar akun Kaggle [{user, token}] yang bisa dipakai, token sudah
    diselesaikan. Dari AKUN_FILE (pool untuk rotasi) atau USER+TOKEN_FILE (satu
    akun). Entri tanpa user/token dibuang. [] = backend Kaggle mati."""
    out: list[dict] = []
    f = getattr(settings, "kaggle_akun_file", None)
    if f and Path(f).exists():
        try:
            data = json.loads(Path(f).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = []
        for spec in data if isinstance(data, list) else []:
            user = str((spec or {}).get("user") or "").strip()
            tok = _token_dari_spec(spec or {})
            if user and tok:
                out.append({"user": user, "token": tok})
    # Akun tunggal (dipakai kalau pool tidak ada / kosong).
    if not out:
        user = str(getattr(settings, "kaggle_user", "") or "").strip()
        tf = getattr(settings, "kaggle_token_file", None)
        tok = _baca_token_file(Path(tf).expanduser()) if tf else ""
        if user and tok:
            out.append({"user": user, "token": tok})
    # Buang duplikat user (akun yang sama disebut dua kali), pertahankan urutan.
    unik, lihat = [], set()
    for a in out:
        if a["user"] not in lihat:
            lihat.add(a["user"])
            unik.append(a)
    return unik


def siap(settings) -> tuple[bool, str]:
    """Backend Kaggle bisa dipakai dari server ini atau tidak, beserta alasannya.
    Dipakai router untuk memutuskan menawarkan pilihan "Kaggle" di form atau
    tidak — dan untuk menolak lebih awal dengan pesan yang jelas."""
    import importlib.util
    if importlib.util.find_spec("kaggle") is None:
        return False, ("Paket 'kaggle' belum terpasang di venv server ini. "
                       "Pasang dengan: pip install kaggle")
    if not akun_pool(settings):
        return False, ("Belum ada akun Kaggle terkonfigurasi. Set "
                       "ANNOTATE_KAGGLE_AKUN_FILE (pool) atau ANNOTATE_KAGGLE_USER "
                       "+ ANNOTATE_KAGGLE_TOKEN_FILE.")
    return True, ""


# ============================================================
# SEAM JARINGAN — satu-satunya tempat kaggle CLI dipanggil
# ============================================================

def _kaggle_bin() -> str:
    """Executable kaggle di venv yang menjalankan server ini (tempat ia
    dipasang), dengan cadangan PATH."""
    kandidat = Path(sys.executable).with_name("kaggle")
    if kandidat.exists():
        return str(kandidat)
    return shutil.which("kaggle") or "kaggle"


def _kg(args: list[str], token: str, timeout: int = 1800,
        masuk: str | None = None) -> tuple[int, str]:
    """Jalankan satu perintah kaggle CLI dengan token akun ybs di env. Satu-
    satunya sentuhan jaringan — tes memalsukan fungsi INI, bukan di bawahnya."""
    env = dict(os.environ)
    if token:
        env["KAGGLE_API_TOKEN"] = token
    try:
        p = subprocess.run([_kaggle_bin(), *args], input=masuk,
                           capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as e:
        return 124, f"timeout: {e}"
    return p.returncode, _tanpa_bising((p.stdout or "") + (p.stderr or ""))


# Baris yang SELALU dicetak kaggle CLI dan tidak pernah berhubungan dengan
# perintah yang dijalankan. Dibuang di satu tempat, yaitu tepat di mulut CLI,
# supaya ia tidak ikut mengalir ke pesan galat maupun ke medan "Status remote"
# di layar.
#
# Kenapa ini bukan sekadar kerapian: keluaran `kernels status` dimulai dengan
# peringatan ini, lalu `lapor(out.strip()[:200])` menaruh potongan itu apa
# adanya ke rekaman. Akibatnya layar menampilkan "Looks like you're using an
# outdated kaggle version" di tempat yang seharusnya berbunyi RUNNING atau
# ERROR. Pada kegagalan logo-v1 (12 Des 2026) pesan galatnya pun jadi
# peringatan versi itu, sedangkan sebab sungguhannya tidak kelihatan sama
# sekali -- dan itu memakan waktu user sehari penuh.
_BISING_CLI = ("outdated `kaggle` version", "please consider upgrading")


def _tanpa_bising(teks: str) -> str:
    if not teks:
        return teks
    sisa = [b for b in teks.splitlines()
            if not any(x in b for x in _BISING_CLI)]
    return "\n".join(sisa).strip()


def _tidur(detik: float) -> None:
    """Dibungkus supaya tes bisa mem-patch jadi no-op."""
    time.sleep(detik)


# ============================================================
# LEDGER KUOTA — GLOBAL lintas-projek (<uploads_root>/_kaggle)
# ============================================================
#
# Kuota Kaggle (~30 jam GPU/minggu) milik AKUN, bukan projek. Maka ledgernya
# satu untuk seluruh instalasi — bukan per-projek — supaya "akun mana yang masih
# punya jatah minggu ini" menghitung SEMUA training akun itu, tidak buta pada
# projek lain. Fungsi-fungsinya menerima `basis` (folder ledger) agar mudah
# diuji; produksi memakai basis_ledger(settings).

def basis_ledger(settings) -> Path:
    """Folder ledger kuota global: <uploads_root>/_kaggle."""
    return Path(settings.uploads_root) / "_kaggle"


def _ledger_path(basis) -> Path:
    return Path(basis) / "kaggle-pakai.json"


def _baca_ledger(basis) -> dict:
    p = _ledger_path(basis)
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except (OSError, ValueError):
        return {}


def _tulis_ledger(basis, data: dict) -> None:
    p = _ledger_path(basis)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, p)


# ============================================================
# KUOTA NYATA DARI KAGGLE
# ============================================================
#
# Ledger di bawah ini tebakan ANNOTATE sendiri: ia menjumlahkan lama tiap leg
# yang pernah dijalankannya. Itu TIDAK sama dengan yang dihitung Kaggle, dan
# selisihnya besar. Terukur 14 Desember 2026:
#
#   akun               Kaggle   ledger ANNOTATE   kelebihan
#   adityadarmawannn   11,51j   20,03j           +8,52j
#   babangboboboy       0,01j    3,86j           +3,85j
#
# babangboboboy cuma terpakai 36 DETIK (kernelnya mati di detik 14,65), tapi
# ledger menagihnya 3,86 jam, lalu `_pilih_akun` memensiunkan akun itu. Jadi
# tebakan yang meleset bukan sekadar angka salah di layar: ia membuang akun
# yang sebenarnya masih penuh jatahnya.
#
# `kaggle quota` memberi angka sebenarnya, jadi itulah yang dipakai. Ledger
# tetap ada sebagai cadangan kalau panggilannya gagal, sebab kehilangan akses
# ke angka kuota tidak boleh membuat training berhenti sama sekali.
_CACHE_KUOTA: dict[str, tuple[float, dict]] = {}
UMUR_CACHE_KUOTA = float(env("KAGGLE_KUOTA_CACHE", "120") or 120)


def _jam(nilai) -> float | None:
    """'11.51h' -> 11.51. None kalau tidak terbaca."""
    try:
        return float(str(nilai).strip().rstrip("hH"))
    except (TypeError, ValueError):
        return None


def kuota_gpu(akun: dict, paksa: bool = False) -> dict | None:
    """Kuota GPU SEBENARNYA dari Kaggle untuk satu akun, atau None.

    {"pakai": jam, "sisa": jam, "total": jam, "segar": unix}. None berarti
    tidak bisa ditanyakan sekarang (jaringan, token, versi CLI tanpa perintah
    `quota`) -- pemanggil harus jatuh ke tebakan ledger, BUKAN menganggap
    kuotanya nol.
    """
    user = str(akun.get("user") or "")
    if not user:
        return None
    simpan = _CACHE_KUOTA.get(user)
    if simpan and not paksa and time.time() - simpan[0] < UMUR_CACHE_KUOTA:
        return simpan[1]
    rc, out = _kg(["quota", "--format", "json"], akun.get("token") or "",
                  timeout=60)
    if rc != 0:
        return None
    try:
        baris = json.loads(out)
        gpu = next(b for b in baris
                   if str(b.get("resource", "")).upper() == "GPU")
    except (ValueError, StopIteration, TypeError):
        return None
    pakai, sisa, total = (_jam(gpu.get("used")), _jam(gpu.get("remaining")),
                          _jam(gpu.get("total")))
    if sisa is None and None not in (total, pakai):
        sisa = max(0.0, total - pakai)
    if sisa is None:
        return None
    hasil = {"pakai": pakai, "sisa": sisa, "total": total,
             "segar": time.time(), "refresh": gpu.get("refreshAt") or ""}
    _CACHE_KUOTA[user] = (time.time(), hasil)
    return hasil


def _pakai_7hari(ledger: dict, user: str) -> float:
    """Jumlah jam GPU yang terpakai akun ini dalam 7 hari terakhir."""
    now = time.time()
    tot = 0.0
    for e in (ledger.get("pakai") or []):
        if e.get("user") != user:
            continue
        if now - float(e.get("ts") or 0) <= 7 * 86400:
            tot += float(e.get("jam") or 0)
    return tot


def _catat_pakai(basis, user: str, jam: float) -> None:
    led = _baca_ledger(basis)
    led.setdefault("pakai", []).append(
        {"user": user, "ts": time.time(), "jam": round(float(jam), 3)})
    # Pangkas entri lebih tua dari 14 hari supaya berkas tidak tumbuh selamanya.
    batas = time.time() - 14 * 86400
    led["pakai"] = [e for e in led["pakai"] if float(e.get("ts") or 0) >= batas]
    _tulis_ledger(basis, led)


def _tandai_habis(basis, user: str) -> None:
    """Tandai akun kehabisan kuota sampai jendela 7-hari bergeser (reaktif:
    dipakai saat kernel gagal dengan galat kuota)."""
    led = _baca_ledger(basis)
    led.setdefault("habis", {})[user] = time.time()
    _tulis_ledger(basis, led)


def _akun_habis(basis, user: str) -> bool:
    led = _baca_ledger(basis)
    ts = (led.get("habis") or {}).get(user)
    return bool(ts and time.time() - float(ts) < 7 * 86400)


def reset_habis(basis) -> None:
    """Hapus penanda 'kuota habis' semua akun. Dipakai saat orang menekan
    'Lanjutkan di Kaggle' pada job yang tertunda: itu permintaan eksplisit untuk
    MENCOBA LAGI SEKARANG. Kalau kuotanya memang masih habis, kernel akan gagal
    lagi dengan galat kuota dan penandanya dipasang ulang — jadi aman."""
    led = _baca_ledger(basis)
    if led.get("habis"):
        led["habis"] = {}
        _tulis_ledger(basis, led)


def _pilih_akun(basis, pool: list[dict]) -> dict | None:
    """Akun pertama yang (a) tidak ditandai habis dan (b) masih menyisakan
    ruang untuk satu leg. None kalau semua mentok.

    Yang menentukan SISA NYATA dari Kaggle. Tebakan ledger hanya dipakai kalau
    kuotanya tidak bisa ditanyakan, sebab kehilangan akses ke angka itu tidak
    boleh membuat training berhenti sama sekali. Lihat `kuota_gpu`: tebakan
    ledger pernah memensiunkan akun yang sebenarnya baru terpakai 36 detik.
    """
    led = _baca_ledger(basis)
    for a in pool:
        if _akun_habis(basis, a["user"]):
            continue
        q = kuota_gpu(a)
        if q is not None:
            if q["sisa"] >= BATAS_JAM:
                return a
            continue                      # angka nyata bilang tidak muat
        if _pakai_7hari(led, a["user"]) + BATAS_JAM <= KUOTA_MINGGU_JAM:
            return a
    return None


def _baris_kuota(a: dict, led: dict, basis) -> dict:
    """Satu baris status kuota untuk UI, dengan ASAL ANGKANYA disebutkan.

    `sumber` "kaggle" berarti angka sebenarnya; "perkiraan" berarti tebakan
    ledger ANNOTATE karena Kaggle tidak bisa ditanya saat itu. Dua angka yang
    tampil mirip tapi artinya berbeda jauh harus bisa dibedakan di layar,
    kalau tidak orang mengambil keputusan dari angka yang salah.
    """
    q = kuota_gpu(a)
    if q is not None:
        return {
            "user": a["user"],
            "pakai_jam": round(q["pakai"] if q["pakai"] is not None else 0.0, 2),
            "kuota_jam": round(q["total"] or 0.0, 2) or KUOTA_MINGGU_JAM,
            "sisa_jam": round(q["sisa"], 2),
            "habis": _akun_habis(basis, a["user"]),
            "sumber": "kaggle",
            "kuota_segar": q.get("refresh") or "",
        }
    pakai = round(_pakai_7hari(led, a["user"]), 1)
    return {
        "user": a["user"],
        "pakai_jam": pakai,
        "kuota_jam": KUOTA_MINGGU_JAM,
        "sisa_jam": round(max(0.0, KUOTA_MINGGU_JAM - pakai), 1),
        "habis": _akun_habis(basis, a["user"]),
        "sumber": "perkiraan",
        "kuota_segar": "",
    }


def ringkas_akun(settings) -> list[dict]:
    """Status tiap akun di pool: jam GPU terpakai 7 hari, sisa perkiraan, dan
    apakah sedang ditandai habis. Dipakai UI supaya terlihat akun mana yang
    masih punya jatah minggu ini — inti dari rotasi multi-akun."""
    basis = basis_ledger(settings)
    led = _baca_ledger(basis)
    return [_baris_kuota(a, led, basis) for a in akun_pool(settings)]


# ============================================================
# AKUN PER-USER (tiap user ANNOTATE punya akun Kaggle sendiri)
# ============================================================
#
# Berbeda dari pool server lama (kaggle_akun_file, dipakai semua). Di sini tiap
# user ANNOTATE menyimpan akun Kaggle MILIKNYA; training Kaggle-nya memakai akun
# itu. Store: <uploads_root>/_kaggle/akun-user.json (di luar git, chmod 600):
#   {"<user_annotate>": [{"user": "<kaggle>", "token"|"token_file": ..., "verified_at": ...}]}
# Urutan daftar = prioritas (elemen[0] = utama). TIDAK jatuh ke pool server
# supaya akun antar-user terisolasi. Token TAK PERNAH dikirim balik ke browser;
# yang keluar hanya mask.

def _bersih_token(teks: str, token: str) -> str:
    """Buang token dari teks (mis. pesan galat) supaya tak pernah ter-log."""
    return teks.replace(token, "<token>") if token else teks


def _hash_token(tok: str) -> str:
    return hashlib.sha256((tok or "").encode("utf-8")).hexdigest()


def _akun_user_path(basis) -> Path:
    return Path(basis) / "akun-user.json"


def _baca_akun_user(basis) -> dict:
    p = _akun_user_path(basis)
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _tulis_akun_user(basis, data: dict) -> None:
    """Tulis store akun per-user secara atomik + chmod 600 (berisi token)."""
    p = _akun_user_path(basis)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1))
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def _spec_list_user(basis, u: str) -> list[dict]:
    return [s for s in (_baca_akun_user(basis).get(u) or [])
            if isinstance(s, dict) and str(s.get("user") or "").strip()]


def akun_pool_user(settings, u: str) -> list[dict]:
    """Akun [{user, token}] milik user ANNOTATE `u` (token diselesaikan), urut
    prioritas (elemen[0] utama). Tak jatuh ke pool server -> isolasi antar-user."""
    basis = basis_ledger(settings)
    out, lihat = [], set()
    for spec in _spec_list_user(basis, u):
        user = str(spec.get("user") or "").strip()
        tok = _token_dari_spec(spec)
        if user and tok and user not in lihat:
            lihat.add(user)
            out.append({"user": user, "token": tok})
    return out


def paket_ada() -> bool:
    """True kalau paket `kaggle` terpasang di venv server ini. Dipakai UI untuk
    MENAWARKAN pengelolaan akun (tambah akun pertama) walau user belum punya akun
    -> `siap_user` masih False, tapi panel akunnya tetap muncul."""
    import importlib.util
    return importlib.util.find_spec("kaggle") is not None


def siap_user(settings, u: str) -> tuple[bool, str]:
    """Backend Kaggle bisa dipakai oleh user `u` atau tidak, beserta alasan."""
    if not paket_ada():
        return False, "Paket 'kaggle' belum terpasang di venv server ini."
    if not akun_pool_user(settings, u):
        return False, ("Belum ada akun Kaggle. Tambah lewat '+ Tambah akun' di "
                       "form training lalu tekan Test.")
    return True, ""


def ringkas_akun_user(settings, u: str) -> list[dict]:
    """Status akun milik `u` TANPA token (hanya mask): user, pakai/sisa jam,
    habis, utama (elemen[0]), token_mask, verified_at."""
    basis = basis_ledger(settings)
    led = _baca_ledger(basis)
    spec = {s["user"]: s for s in _spec_list_user(basis, u)}
    out = []
    for i, a in enumerate(akun_pool_user(settings, u)):
        baris = _baris_kuota(a, led, basis)
        out.append({
            **baris,
            "utama": i == 0,
            # TOKEN TIDAK PERNAH keluar ke klien — cukup username. Dulu sempat
            # ada prefix ter-mask; itu pun bocoran, jadi dibuang total.
            "verified_at": (spec.get(a["user"]) or {}).get("verified_at", ""),
        })
    return out


def ringkas_semua_akun(settings) -> list[dict]:
    """Untuk MONITOR ADMIN: tiap user ANNOTATE + akun Kaggle-nya (dimask) + status.
    Token tak pernah ikut."""
    basis = basis_ledger(settings)
    d = _baca_akun_user(basis)
    return [{"pemilik": u, "akun": ringkas_akun_user(settings, u)}
            for u in sorted(d.keys()) if _spec_list_user(basis, u)]


def tambah_akun_user(settings, u: str, kaggle_user: str, token: str) -> None:
    """Simpan/segarkan akun Kaggle milik `u` (token INLINE, store chmod 600).
    Dedup per kaggle_user; akun baru jadi UTAMA (ditaruh paling depan)."""
    kaggle_user = str(kaggle_user or "").strip()
    token = str(token or "").strip()
    if not kaggle_user or not token:
        raise ValueError("username Kaggle dan API token wajib diisi")
    basis = basis_ledger(settings)
    d = _baca_akun_user(basis)
    sisa = [s for s in (d.get(u) or []) if isinstance(s, dict)
            and str(s.get("user") or "").strip() != kaggle_user]
    d[u] = [{"user": kaggle_user, "token": token, "verified_at": _sekarang()}] + sisa
    _tulis_akun_user(basis, d)


def hapus_akun_user(settings, u: str, kaggle_user: str) -> bool:
    """Hapus satu akun Kaggle milik `u`. True kalau ada yang terhapus."""
    kaggle_user = str(kaggle_user or "").strip()
    basis = basis_ledger(settings)
    d = _baca_akun_user(basis)
    lama = d.get(u) or []
    baru = [s for s in lama if isinstance(s, dict)
            and str(s.get("user") or "").strip() != kaggle_user]
    if len(baru) == len(lama):
        return False
    d[u] = baru
    _tulis_akun_user(basis, d)
    return True


def set_primer_user(settings, u: str, kaggle_user: str) -> bool:
    """Jadikan `kaggle_user` akun utama milik `u` (pindah ke depan)."""
    kaggle_user = str(kaggle_user or "").strip()
    basis = basis_ledger(settings)
    d = _baca_akun_user(basis)
    lst = d.get(u) or []
    depan = [s for s in lst if isinstance(s, dict)
             and str(s.get("user") or "").strip() == kaggle_user]
    if not depan:
        return False
    sisa = [s for s in lst if isinstance(s, dict)
            and str(s.get("user") or "").strip() != kaggle_user]
    d[u] = depan + sisa
    _tulis_akun_user(basis, d)
    return True


# ------------------------------------------------------------
# VERIFIKASI "Test": dorong kernel uji KECIL GPU+internet ke akun, buktikan
# akun benar-benar verified & bisa T4. Jalan async (thread) karena ~menit.
# ------------------------------------------------------------

_SKRIP_VERIF = (
    "import sys\n"
    "try:\n"
    "    import torch; ng = torch.cuda.device_count()\n"
    "except Exception as e:\n"
    "    print('NO_TORCH', str(e)[:80], flush=True); ng = 0\n"
    "print('N_GPU', ng, flush=True)\n"
    "try:\n"
    "    import urllib.request\n"
    "    urllib.request.urlopen('https://pypi.org/simple/', timeout=20)\n"
    "    print('INTERNET_OK', flush=True)\n"
    "except Exception as e:\n"
    "    print('INTERNET_FAIL', str(e)[:80], flush=True)\n"
    "print('VERIF_DONE', flush=True)\n"
)


def verif_akun(kaggle_user: str, token: str, *, batas_detik: float = 360.0) -> tuple[bool, str]:
    """Dorong kernel uji kecil GPU+internet ke akun, tunggu selesai, cek
    N_GPU>=1, lalu HAPUS kernelnya. (True,'') kalau akun benar-benar bisa
    T4+internet; (False, alasan) kalau tidak. Lewat seam _kg (tes mem-patch-nya),
    jadi suite tak menyentuh jaringan. Pesan galat dibersihkan dari token."""
    kaggle_user = str(kaggle_user or "").strip()
    token = str(token or "").strip()
    if not kaggle_user or not token:
        return False, "username Kaggle / API token kosong"
    slug = f"{AWALAN_SLUG}-verif-" + uuid.uuid4().hex[:10]
    kid = f"{kaggle_user}/{slug}"
    meta = {"id": kid, "title": slug[:50], "code_file": "main.py",
            "language": "python", "kernel_type": "script", "is_private": True,
            "enable_gpu": True, "enable_tpu": False, "enable_internet": True,
            "machine_shape": AKSELERATOR,
            "keywords": [], "dataset_sources": [], "kernel_sources": [],
            "competition_sources": [], "model_sources": []}
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "main.py").write_text(_SKRIP_VERIF)
        (d / "kernel-metadata.json").write_text(json.dumps(meta))
        rc, out = _kg(["kernels", "push", "-p", str(d)], token, timeout=300)
    if rc != 0:
        return False, _bersih_token(
            "gagal mendorong kernel uji (cek username & API token benar): "
            + out.strip()[-180:], token)
    t0, hasil = time.time(), "timeout"
    while time.time() - t0 < batas_detik:
        _tidur(20)
        low = _kg(["kernels", "status", kid], token, timeout=120)[1].lower()
        if "complete" in low:
            hasil = "complete"
            break
        if "error" in low or "cancel" in low:
            hasil = "error"
            break
    teks = ""
    with tempfile.TemporaryDirectory() as tmp:
        _kg(["kernels", "output", kid, "-p", tmp], token, timeout=300)
        for lg in list(Path(tmp).rglob("*.log")) + list(Path(tmp).rglob("*.txt")):
            try:
                teks += Path(lg).read_text(errors="replace")
            except OSError:
                pass
    _kg(["kernels", "delete", kid, "-y"], token, timeout=120)   # bersih-bersih
    ng = 0
    for m in re.finditer(r"N_GPU\D{0,4}(\d+)", teks):
        ng = max(ng, int(m.group(1)))
    if hasil != "complete":
        return False, ("kernel uji tak selesai (" + hasil + "). Akun mungkin "
                       "belum 'verified' di Kaggle (GPU+internet butuh verifikasi "
                       "nomor telepon).")
    if ng < 1:
        return False, ("kernel jalan tapi GPU tak terbaca. Pastikan akun sudah "
                       "'verified' untuk GPU di Kaggle.")
    return True, ""


def _verif_dir(settings) -> Path:
    return basis_ledger(settings) / "verif"


def mulai_verif(settings, kaggle_user: str, token: str) -> str:
    """Mulai job verifikasi di thread latar; kembalikan id. Token TAK ditulis ke
    disk (hanya hash, untuk mencocokkan saat simpan) -> dilindungi."""
    jid = uuid.uuid4().hex[:12]
    vdir = _verif_dir(settings)
    vdir.mkdir(parents=True, exist_ok=True)
    jp = vdir / (jid + ".json")

    def _tulis(obj):
        tmp = jp.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(obj))
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, jp)

    _tulis({"keadaan": "pending", "kaggle_user": kaggle_user,
            "tok_hash": _hash_token(token), "ts": time.time()})

    def _jalan():
        try:
            ok, alasan = verif_akun(kaggle_user, token)
        except Exception as e:                      # pragma: no cover
            ok, alasan = False, _bersih_token(str(e)[:180], token)
        _tulis({"keadaan": "berhasil" if ok else "gagal", "alasan": alasan,
                "kaggle_user": kaggle_user, "tok_hash": _hash_token(token),
                "ts": time.time()})

    threading.Thread(target=_jalan, daemon=True).start()
    return jid


def status_verif(settings, jid: str) -> dict:
    """Baca status job verifikasi (tanpa token/tok_hash yang keluar ke klien)."""
    jid = re.sub(r"[^A-Za-z0-9]", "", str(jid or ""))[:32]
    jp = _verif_dir(settings) / (jid + ".json")
    try:
        d = json.loads(jp.read_text())
    except (OSError, ValueError):
        return {"keadaan": "tak-ada"}
    return {"keadaan": d.get("keadaan", "tak-ada"), "alasan": d.get("alasan", ""),
            "kaggle_user": d.get("kaggle_user", "")}


def verif_lolos(settings, kaggle_user: str, token: str, *, maks_umur: float = 3600.0) -> bool:
    """True kalau ada job verifikasi BERHASIL baru-baru ini untuk (user, token)
    ini -> syarat sebelum 'Simpan'. Mencocokkan hash token, bukan tokennya."""
    kaggle_user = str(kaggle_user or "").strip()
    th = _hash_token(token)
    vdir = _verif_dir(settings)
    if not vdir.exists():
        return False
    for jp in vdir.glob("*.json"):
        try:
            d = json.loads(jp.read_text())
        except (OSError, ValueError):
            continue
        if (d.get("keadaan") == "berhasil"
                and d.get("kaggle_user") == kaggle_user
                and d.get("tok_hash") == th
                and time.time() - float(d.get("ts") or 0) <= maks_umur):
            return True
    return False


# ============================================================
# NAMA & METADATA (murni — diuji tanpa jaringan)
# ============================================================

def _slug(s: str, maks: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")
    return (s or "x")[:maks].strip("-") or "x"


# Awalan slug Kaggle. Namanya berganti 21 Desember 2026, dan nama LAMA masih
# dicari karena slug ini bukan sekadar label: ia dihitung ulang tiap kali, dan
# dipakai sebagai kunci ledger yang memutuskan sebuah dataset perlu diunggah
# lagi atau tidak. Kalau yang lama berhenti dikenali, dataset yang sudah ada
# di Kaggle jadi tak terlihat dan ikut terunggah ulang; yang terbesar sejauh
# ini 7,7 GB.
AWALAN_SLUG = "annotate"
AWALAN_SLUG_LAMA = "higolab"


def nama_dataset(ds, versi: int, arsitektur: str = "yolo",
                 lama: bool = False) -> str:
    # RF-DETR memakai dataset COCO (beda isi dari YOLO) -> slug beda supaya reuse
    # ledger tak keliru memakai dataset YOLO untuk RF-DETR pada versi yang sama.
    sfx = "-coco" if arsitektur == "rfdetr" else ""
    awal = AWALAN_SLUG_LAMA if lama else AWALAN_SLUG
    return _slug(f"{awal}-{Path(ds).name}-v{int(versi)}{sfx}")


def nama_kernel(ds, nomor: int, leg: int, lama: bool = False) -> str:
    awal = AWALAN_SLUG_LAMA if lama else AWALAN_SLUG
    return _slug(f"{awal}-{Path(ds).name}-l{int(nomor)}-leg{int(leg)}")


def _meta_dataset(user: str, slug: str, judul: str) -> dict:
    return {"title": judul[:50], "id": f"{user}/{slug}",
            "licenses": [{"name": "CC0-1.0"}]}


def _meta_kernel(user: str, slug: str, code_file: str,
                 dataset_sources: list[str]) -> dict:
    return {
        "id": f"{user}/{slug}", "title": slug[:50], "code_file": code_file,
        "language": "python", "kernel_type": "script", "is_private": True,
        "enable_gpu": True, "enable_tpu": False, "enable_internet": True,
        # Diminta EKSPLISIT, tidak diserahkan ke bawaan Kaggle.
        "machine_shape": AKSELERATOR,
        "keywords": [], "dataset_sources": list(dataset_sources),
        "kernel_sources": [], "competition_sources": [], "model_sources": [],
    }


# Skrip yang BENAR-BENAR melatih di sisi Kaggle. Dibuat dari templat dengan
# penggantian token (bukan .format) supaya kurung di dalam kode Python tidak
# bentrok. Guard augmentasi pose MENYALIN latih_jalan.py: flip vertikal mati,
# flip horizontal hanya kalau flip_idx bukan identitas, mosaic dijepit <=0.5.
# Stop wall-clock lewat callback: training berhenti rapi sebelum batas Kaggle.
_SNIPPET_SIAPKAN = '''# --- SALIN DATASET KE DISK LOKAL SEBELUM MELATIH ---------------------------
# /kaggle/input itu filesystem jaringan read-only, dan biayanya LATENSI per
# berkas, bukan lebar pita. Ultralytics memindai tiap gambar+label satu per satu
# dengan kolam utas sebesar jumlah CPU (di Kaggle cuma 4), jadi pada dataset
# berisi ratusan ribu berkas kecil pemindaiannya merangkak.
#
# Terukur pada coca-cola L2 "logo-v1": 183.338 gambar latih dipindai dengan laju
# 5,3 berkas/detik, baru 69% sesudah 6 jam 57 menit, dan epoch pertama tidak
# pernah tercapai. Tiga percubaan menghabiskan 11 jam 31 menit kuota GPU untuk
# NOL bobot, dengan GPU menganggur sepanjang waktu itu.
#
# Karena hambatannya latensi, menaikkan jumlah utas menolong jauh lebih banyak
# daripada mengurangi pekerjaan per berkas. Maka dataset disalin dulu ke disk
# lokal dengan kolam utas besar, lalu Ultralytics memindai dari disk lokal.
#
# ABORT-NYA TIDAK MEMAKAI BATAS WAKTU KARANGAN
# --------------------------------------------
# Penyiapan yang lama belum tentu salah: dataset besar memang perlu waktu. Yang
# dibandingkan proyeksi penyalinan dengan SISA JATAH kernel ini sendiri. Selama
# masih menyisakan ruang untuk melatih, ia diteruskan berapa pun lamanya. Yang
# dihentikan hanya yang secara aritmetika tidak mungkin sempat, dan dihentikan
# AWAL -- sesudah mencicipi beberapa ribu berkas, bukan sesudah berjam-jam.
def _salin_ke_lokal(src, sisa_detik, utas=64, cicip=2000):
    import concurrent.futures as _cf
    if not src.startswith("/kaggle/input"):
        return src                       # sudah di disk lokal (mis. hasil unzip)
    tujuan = "/kaggle/working/ds-lokal"
    pasang = []
    for akar, _d, nama in os.walk(src):
        rel = os.path.relpath(akar, src)
        os.makedirs(os.path.join(tujuan, rel), exist_ok=True)
        for n in nama:
            pasang.append((os.path.join(akar, n), os.path.join(tujuan, rel, n)))
    n_tot = len(pasang)
    if not n_tot:
        return src
    bebas = shutil.disk_usage("/kaggle/working").free
    print("SIAPKAN_LOKAL", n_tot, "berkas, ruang bebas",
          round(bebas / 1024 ** 3, 1), "GB", flush=True)
    t_salin = time.time()

    def _satu(ab):
        shutil.copyfile(ab[0], ab[1])

    with _cf.ThreadPoolExecutor(max_workers=utas) as ex:
        tugas = [ex.submit(_satu, ab) for ab in pasang]
        diperiksa = False
        for i, f in enumerate(_cf.as_completed(tugas), 1):
            f.result()                   # lempar kalau ada yang gagal
            if not diperiksa and i >= min(cicip, n_tot):
                diperiksa = True
                laju = i / max(time.time() - t_salin, 1e-6)
                proyeksi = n_tot / max(laju, 1e-6)
                print("SIAPKAN_LAJU", round(laju, 1), "berkas/dtk, proyeksi",
                      round(proyeksi / 3600, 2), "jam, sisa jatah",
                      round(sisa_detik / 3600, 2), "jam", flush=True)
                if proyeksi > sisa_detik:
                    for t in tugas:
                        t.cancel()
                    raise RuntimeError(
                        "menyiapkan dataset butuh sekitar %.1f jam pada laju %.1f "
                        "berkas/detik, sedangkan sisa jatah kernel ini cuma %.1f "
                        "jam. Dihentikan sekarang supaya jam GPU tidak terbakar "
                        "tanpa menghasilkan satu epoch pun. Perkecil jumlah gambar "
                        "versi ini, atau latih di backend lain."
                        % (proyeksi / 3600, laju, sisa_detik / 3600))
            if i % 20000 == 0:
                print("SIAPKAN", i, "/", n_tot, flush=True)
    print("SIAPKAN_SELESAI", n_tot, "berkas dalam",
          round(time.time() - t_salin, 1), "dtk", flush=True)
    return tujuan'''


_SKRIP_TEMPLAT = '''
import os, sys, glob, subprocess, zipfile, json, time, shutil, threading
print("== pasang ultralytics ==", flush=True)
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "ultralytics"], check=True)
import torch
print("CUDA_TERSEDIA", torch.cuda.is_available(), "N_GPU", torch.cuda.device_count(), flush=True)

# Waktu mulai KERNEL, bukan waktu mulai training. Kaggle membunuh kernel pada
# batas kerasnya terhitung sejak kernel menyala, jadi segala yang terjadi
# sebelum epoch pertama (menyiapkan dataset, memindai label) memakan jatah yang
# sama.
T_MULAI = time.time()

PAR   = json.loads(r"""__PAR_JSON__""")
TUGAS = "__TUGAS__"
BOBOT = "__BOBOT__"
RUN   = "__RUN__"
BATAS_DETIK = float(__BATAS_JAM__) * 3600.0
RESUME = __RESUME__
PROG_ID = "__PROG_ID__"          # user/slug dataset progres; "" = fitur mati

# --- kredensial untuk MENERBITKAN progres (epoch live + unduh bobot kapan saja).
#     Token KGAT dibaca dari dataset privat yang di-mount, dipakai HANYA lewat env
#     KAGGLE_API_TOKEN, TAK PERNAH dicetak ke log maupun ditulis ke /kaggle/working
#     (jadi tak ikut ter-commit ke output). Semua langkah best-effort: gagal
#     menerbitkan TIDAK boleh mengganggu training. ---
_TOK = ""
if PROG_ID:
    try:
        # Nama lama ikut dicari. Berkas ini TERTANAM di dataset kredensial
        # yang sudah terlanjur terbit di Kaggle, dan dataset itu tidak ikut
        # berubah saat kodenya berganti nama; tanpa ini progres live mati
        # diam-diam pada tiap run yang memakai kredensial lama.
        _tf = (glob.glob("/kaggle/input/**/annotate_tok.txt", recursive=True)
               or glob.glob("/kaggle/input/**/higolab_tok.txt", recursive=True))
        if _tf:
            _TOK = open(_tf[0]).read().strip()
            os.environ["KAGGLE_API_TOKEN"] = _TOK
            subprocess.run([sys.executable, "-m", "pip", "install", "-q",
                            "--upgrade", "kaggle"], check=False)
    except Exception:
        _TOK = ""

# --- REKAMAN KEADAAN MESIN KERNEL (padanan services/sehat.py di mesin lokal).
#     Perintahnya disuntik dari sehat.perintah() yang SAMA dengan yang dipakai
#     backend Server dan lokal, jadi catatan ketiganya bisa dibandingkan
#     langsung. Hasilnya menumpuk ke /kaggle/working/_sehat.log dan ikut
#     diterbitkan oleh _terbitkan, sebab keluaran kernel yang sedang BERJALAN
#     tak bisa dibuka dari luar -- dataset progres satu-satunya jalan keluar.
#
#     Yang dijawabnya di Kaggle bukan cuma OOM. Pada paragon pernah 11 jam 31
#     menit kuota GPU terbakar tanpa menghasilkan satu bobot pun, dan tak ada
#     satu angka pun untuk menunjukkan ke mana jam-jam itu pergi.
_POTRET_CMD = r"""__POTRET_CMD__"""
_SEHAT_T = [0.0]

def _potret(sebab):
    try:
        r = subprocess.run(["/bin/sh", "-c", _POTRET_CMD], capture_output=True,
                           text=True, errors="replace", timeout=60)
        with open("/kaggle/working/_sehat.log", "a") as f:
            print("===== %s · %s · kaggle =====" % (
                time.strftime("%Y-%m-%d %H:%M:%S"), sebab), file=f)
            print(r.stdout.strip() or "(tak terbaca)", file=f)
            print("", file=f)
        _SEHAT_T[0] = time.time()
    except Exception as e:
        print("POTRET_SKIP", str(e)[:60], flush=True)

def _pantau():
    # Tiap jam. Callback epoch saja buta terhadap babak TERPANJANG di Kaggle:
    # menyalin dan memindai dataset dari /kaggle/input, yang pernah berjalan
    # berjam-jam sebelum epoch pertama.
    while True:
        time.sleep(300)
        if time.time() - _SEHAT_T[0] >= 3600:
            _potret("berkala")

_potret("kernel menyala")
threading.Thread(target=_pantau, daemon=True).start()

_last_terbit = [0.0]
def _terbitkan(force=False):
    if not (PROG_ID and _TOK):
        return
    try:
        now = time.time()
        if not force and now - _last_terbit[0] < 180.0:   # rate-limit ~3 mnt
            return
        st = "/kaggle/working/_prog"
        shutil.rmtree(st, ignore_errors=True)
        os.makedirs(st, exist_ok=True)
        base = "/kaggle/working/" + RUN
        if os.path.exists(base + "/results.csv"):
            shutil.copy(base + "/results.csv", st + "/results.csv")
        # Catatan kesehatan ikut, dan ikut SEJAK AWAL: run yang mati sebelum
        # epoch pertama justru yang paling tak punya penjelasan, dan dulu
        # terbitan hanya terjadi kalau results.csv sudah ada.
        if os.path.exists("/kaggle/working/_sehat.log"):
            shutil.copy("/kaggle/working/_sehat.log", st + "/sehat.log")
        for w in ("last.pt", "best.pt"):
            if os.path.exists(base + "/weights/" + w):
                shutil.copy(base + "/weights/" + w, st + "/" + w)
        if not os.listdir(st):
            return
        json.dump({"title": PROG_ID.split("/")[-1][:50], "id": PROG_ID,
                   "licenses": [{"name": "CC0-1.0"}]},
                  open(st + "/dataset-metadata.json", "w"))
        r = subprocess.run(["kaggle", "datasets", "status", PROG_ID],
                           capture_output=True, text=True)
        ada = "ready" in (r.stdout + r.stderr).lower()
        cmd = (["kaggle", "datasets", "version", "-p", st, "-m", "live",
                "-r", "zip", "-q"] if ada else
               ["kaggle", "datasets", "create", "-p", st, "-r", "zip", "-q"])
        subprocess.run(cmd, capture_output=True, text=True)
        _last_terbit[0] = now
    except Exception as e:
        print("TERBIT_SKIP", str(e)[:60], flush=True)   # tak pernah cetak token

# --- temukan dataset (data.yaml) di /kaggle/input, apa pun kedalamannya ---
ys = glob.glob("/kaggle/input/**/data.yaml", recursive=True)
if not ys:
    for z in glob.glob("/kaggle/input/**/*.zip", recursive=True):
        try: zipfile.ZipFile(z).extractall("/kaggle/working/ds")
        except Exception as e: print("gagal unzip", z, e, flush=True)
    ys = glob.glob("/kaggle/working/**/data.yaml", recursive=True)
assert ys, "data.yaml tak ketemu di /kaggle/input"
SRC = os.path.dirname(sorted(ys, key=len)[0])
print("DATASET_DI", SRC, flush=True)

__SIAPKAN__

SRC = _salin_ke_lokal(SRC, BATAS_DETIK - (time.time() - T_MULAI))
print("DATASET_DIPAKAI", SRC, flush=True)

import yaml
y = yaml.safe_load(open(os.path.join(SRC, "data.yaml")))
y["path"] = SRC
for k in ("train", "val", "test"):
    sub = {"val": "valid/images"}.get(k, k + "/images")
    if os.path.isdir(os.path.join(SRC, os.path.dirname(sub))):
        y[k] = sub
DATA_YAML = "/kaggle/working/data.yaml"
yaml.safe_dump(y, open(DATA_YAML, "w"), sort_keys=False, allow_unicode=True)

# --- guard augmentasi khusus pose (menyalin latih_jalan.py) ---
if TUGAS == "pose":
    PAR["flipud"] = 0.0
    fi = (y.get("flip_idx") or [])
    if not fi or list(fi) == list(range(len(fi))):
        PAR["fliplr"] = 0.0
    if PAR.get("mosaic", 0.0) > 0.5:
        PAR["mosaic"] = 0.5

# --- bobot awal: leg lanjutan mulai dari last.pt yang dibawa dari leg sebelum ---
mula = BOBOT
if RESUME:
    ck = glob.glob("/kaggle/input/**/last.pt", recursive=True) or \\
         glob.glob("/kaggle/input/**/best.pt", recursive=True)
    assert ck, "RESUME tapi checkpoint (last.pt) tak ketemu di input"
    mula = sorted(ck, key=len)[0]
    print("LANJUT_DARI", mula, flush=True)

from ultralytics import YOLO
DEV = "0,1" if torch.cuda.device_count() >= 2 else 0
print("DEVICE", DEV, "BATAS_JAM", __BATAS_JAM__, "RESUME", RESUME, flush=True)

# Diukur sejak KERNEL menyala, bukan sejak training mulai: menyiapkan dataset
# memakan jatah yang sama, dan Kaggle membunuh kernel terhitung sejak ia
# menyala. Tanpa ini, penyiapan yang lama membuat penghentian rapi datang
# terlambat dan bobot akhir hilang karena keburu dibunuh.
t0 = T_MULAI

# JANGAN MULAI EPOCH YANG TIDAK AKAN MUAT
# ---------------------------------------
# Kaggle membatasi satu sesi 12 jam dan membunuh kernel di situ. ANNOTATE
# mendorong kernel dengan --timeout 11,5 jam dan menyuruh training berhenti
# rapi di 11 jam, supaya ada setengah jam untuk validasi akhir, menyimpan
# bobot, dan membiarkan Kaggle meng-commit keluarannya.
#
# Pemeriksaan lama hanya membandingkan waktu BERJALAN dengan 11 jam, di akhir
# tiap epoch. Jadi epoch yang berakhir di jam ke-10:55 lolos, lalu epoch baru
# dimulai; kalau satu epoch makan 40 menit ia berakhir di jam ke-11:35,
# melewati batas keras, dan kernel dibunuh SEBELUM sempat menyimpan. Bobot
# leg itu hilang.
#
# Maka syaratnya bukan "belum lewat 11 jam", melainkan "masih cukup untuk SATU
# EPOCH LAGI", memakai lama epoch yang BARU SAJA terukur. Tidak ada margin
# karangan: sisa waktu antara 11 jam dan batas keras itulah cadangan untuk
# menyimpan.
_ep_mulai = [time.time()]

def _awal_epoch(trainer):
    _ep_mulai[0] = time.time()

def _tiap_epoch(trainer):
    if time.time() - _SEHAT_T[0] >= 60:
        _potret("epoch %d" % (int(getattr(trainer, "epoch", 0)) + 1))
    # Terbitkan progres DULU (results.csv + bobot terbaru sudah ditulis
    # Ultralytics untuk epoch ini) supaya epoch yang baru selesai langsung bisa
    # dilihat/diunduh dari ANNOTATE, lalu periksa batas waktu.
    _terbitkan()
    kini = time.time()
    lama_epoch = max(0.0, kini - _ep_mulai[0])
    sisa = BATAS_DETIK - (kini - t0)
    if sisa <= 0 or sisa < lama_epoch:
        print("BATAS_WAKTU berhenti rapi: sisa %.1f mnt, satu epoch %.1f mnt"
              % (sisa / 60.0, lama_epoch / 60.0), flush=True)
        trainer.stop = True

model = YOLO(mula)
model.add_callback("on_train_epoch_start", _awal_epoch)
model.add_callback("on_fit_epoch_end", _tiap_epoch)
try:
    model.train(data=DATA_YAML, task=TUGAS, project="/kaggle/working", name=RUN,
                exist_ok=True, device=DEV, **PAR)
    _potret("berakhir selesai")
except BaseException:
    # Potret DULU, baru dilempar ulang: sesudah kernel mati tak ada lagi yang
    # bisa ditanya, dan keluaran kernel yang dibunuh Kaggle tidak selalu
    # terbaca. BaseException supaya penghentian keras pun ikut tercatat.
    _potret("berakhir gagal")
    _terbitkan(force=True)
    raise
_terbitkan(force=True)        # terbitan terakhir: hasil final leg ini

import pandas as pd
rp = "/kaggle/working/" + RUN + "/results.csv"
EP = 0
if os.path.exists(rp):
    try: EP = len(pd.read_csv(rp))
    except Exception: EP = 0
bp = "/kaggle/working/" + RUN + "/weights/best.pt"
print("EPOCH_LEG", EP, flush=True)
print("BEST_EXISTS", os.path.exists(bp), (os.path.getsize(bp) if os.path.exists(bp) else 0), flush=True)
'''


def skrip_latih(tugas: str, bobot: str, par: dict, *, run: str,
                batas_jam: float, resume: bool, prog_id: str = "") -> str:
    """Rakit skrip kernel. Murni -> diuji tanpa jaringan.

    prog_id (user/slug dataset progres) mengaktifkan penerbitan epoch-live +
    unduh bobot. Kosong = fitur mati, skrip identik perilaku lamanya."""
    return (_SKRIP_TEMPLAT
            .replace("__SIAPKAN__", _SNIPPET_SIAPKAN)
            .replace("__PAR_JSON__", json.dumps(par))
            .replace("__TUGAS__", str(tugas))
            .replace("__BOBOT__", str(bobot))
            .replace("__RUN__", str(run))
            .replace("__BATAS_JAM__", repr(float(batas_jam)))
            .replace("__RESUME__", "True" if resume else "False")
            .replace("__PROG_ID__", str(prog_id or ""))
            # Perintah potret disuntik dari modul yang sama dengan backend lain:
            # satu sumber kebenaran, tak ada tiga versi yang pelan-pelan beda.
            .replace("__POTRET_CMD__", sehat.perintah("/kaggle/working")))


# Skrip kernel RF-DETR: pip install rfdetr sendiri (nol dampak lokal), cari
# dataset COCO di /kaggle/input, RFDETR<ukuran>(resolution kelipatan-56).train(),
# simpan checkpoint terbaik ke /kaggle/working/<run>. Augmentasi internal rfdetr.
#
# RESUME BERBILAH (seperti YOLO): kalau RESUME, utamakan last.ckpt (state PENUH
# PyTorch-Lightning: optimizer+epoch) dari /kaggle/input; epochs = TOTAL target,
# Lightning melanjutkan current_epoch -> max_epochs, BUKAN mengulang dari 0.
#
# STOP WALL-CLOCK: rfdetr membangun Trainer sendiri tanpa jalur max_time, jadi
# callback stop DISUNTIK lewat monkeypatch pl.Trainer.__init__ (terbukti di
# spike lokal). Stateless -> tiap leg dapat jatah segar, tak bentrok resume.
# Berhenti RAPI di batas epoch sebelum batas keras Kaggle -> last.ckpt tersimpan
# -> Kaggle commit output -> leg berikutnya lanjut dari situ (bukan di-kill, yang
# mungkin tak menyimpan output).
_SKRIP_RFDETR = '''
import os, sys, glob, json, csv, time, subprocess
print("== pasang rfdetr ==", flush=True)
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "rfdetr[train]"], check=True)
import torch
print("CUDA_TERSEDIA", torch.cuda.is_available(), "N_GPU", torch.cuda.device_count(), flush=True)

# Waktu mulai KERNEL. Lihat catatan di templat YOLO: Kaggle membunuh kernel
# terhitung sejak ia menyala, jadi menyiapkan dataset memakan jatah yang sama.
T_MULAI = time.time()
PAR = json.loads(r"""__PAR_JSON__""")
MODEL = "__MODEL__"
RUN = "__RUN__"
RESUME = __RESUME__
BATAS_DETIK = float(__BATAS_JAM__) * 3600.0

# Suntik stop wall-clock ke SETIAP Trainer yang dibangun rfdetr. Callback tanpa
# state -> tak di-restore saat resume, jadi tiap leg mulai hitung dari 0 lagi
# (tepat: tiap kernel punya ~11 jam sendiri).
import pytorch_lightning as pl
from pytorch_lightning.callbacks import Callback
class _StopJam(Callback):
    # Lihat catatan panjang di templat YOLO: syaratnya bukan "belum lewat 11
    # jam", melainkan "masih cukup untuk SATU EPOCH LAGI", memakai lama epoch
    # yang baru saja terukur. Epoch yang dimulai padahal tidak muat membuat
    # kernel dibunuh Kaggle sebelum sempat menyimpan bobot.
    def on_fit_start(self, trainer, pl_module):
        # Sejak KERNEL menyala, bukan sejak fit mulai: menyiapkan dataset sudah
        # memakan jatah, dan Kaggle membunuh kernel terhitung dari awal.
        self._t0 = T_MULAI
        self._ep = time.time()
    def on_train_epoch_start(self, trainer, pl_module):
        self._ep = time.time()
    def on_train_epoch_end(self, trainer, pl_module):
        kini = time.time()
        lama_epoch = max(0.0, kini - getattr(self, "_ep", kini))
        sisa = BATAS_DETIK - (kini - getattr(self, "_t0", kini))
        if sisa <= 0 or sisa < lama_epoch:
            print("STOP_WAKTU epoch %s: sisa %.1f mnt, satu epoch %.1f mnt"
                  % (trainer.current_epoch, sisa / 60.0, lama_epoch / 60.0),
                  flush=True)
            trainer.should_stop = True
_orig_init = pl.Trainer.__init__
def _init(self, *a, **k):
    cbs = list(k.get("callbacks") or [])
    cbs.append(_StopJam())
    k["callbacks"] = cbs
    return _orig_init(self, *a, **k)
pl.Trainer.__init__ = _init

cand = glob.glob("/kaggle/input/**/train/_annotations.coco.json", recursive=True)
assert cand, "dataset COCO (train/_annotations.coco.json) tak ketemu di input"
DS = os.path.dirname(os.path.dirname(sorted(cand, key=len)[0]))
print("DATASET_DI", DS, flush=True)

__SIAPKAN__

DS = _salin_ke_lokal(DS, BATAS_DETIK - (time.time() - T_MULAI))
print("DATASET_DIPAKAI", DS, flush=True)
import rfdetr
KELAS = {"nano": "RFDETRNano", "small": "RFDETRSmall", "medium": "RFDETRMedium", "large": "RFDETRLarge"}
Model = getattr(rfdetr, KELAS.get(MODEL, "RFDETRNano"))
res = max(56, round(float(PAR.get("resolution", 560)) / 56) * 56)
OUT = "/kaggle/working/" + RUN
kw = dict(dataset_dir=DS, output_dir=OUT, epochs=int(PAR.get("epochs", 100)),
          batch_size=int(PAR.get("batch_size", 4)),
          grad_accum_steps=int(PAR.get("grad_accum_steps", 4)),
          lr=float(PAR.get("lr", 1e-4)), lr_encoder=float(PAR.get("lr_encoder", 1.5e-4)),
          warmup_epochs=float(PAR.get("warmup_epochs", 0.0)),
          early_stopping=bool(PAR.get("early_stopping", False)))
if RESUME:
    # Utamakan last.ckpt (state PTL penuh: optimizer+scheduler+epoch) supaya
    # resume MELANJUTKAN; baru .pth (bobot+epoch saja) sebagai cadangan.
    ck = (sorted(glob.glob("/kaggle/input/**/last.ckpt", recursive=True), key=len)
          or sorted(glob.glob("/kaggle/input/**/checkpoint_best_total.pth", recursive=True), key=len)
          or sorted(glob.glob("/kaggle/input/**/*.pth", recursive=True), key=len))
    if ck:
        kw["resume"] = ck[0]; print("RESUME_DARI", ck[0], flush=True)
# 2-GPU (T4 x2) OPSIONAL — DEFAULT MATI. Kalau dinyalakan DAN ada >=2 GPU:
# DDP lewat launcher SUBPROCESS Lightning (strategy "ddp"): skrip dijalankan
# ULANG sekali per rank, bukan spawn. rfdetr MENULIS-ULANG "ddp_spawn"/
# "ddp_notebook" jadi spawn, dan spawn di kernel Kaggle menuntut guard __main__
# lalu tetap rekursif (worker mengulang seluruh skrip) -> gagal. "ddp" lolos
# murni ke launcher subprocess; terbukti di smoke akun 058: 2xT4 jalan paralel,
# TANPA rekursi, checkpoint+metrics tertulis. grad_accum DIBAGI jumlah GPU supaya
# batch efektif (batch x n_gpu x accum) TETAP 16. Mati -> jalur 1-GPU terbukti.
MULTIGPU = __MULTIGPU__
if MULTIGPU and torch.cuda.device_count() >= 2:
    NG = torch.cuda.device_count()
    kw["devices"] = NG
    kw["strategy"] = "ddp"
    ga = int(kw.get("grad_accum_steps", 1))
    kw["grad_accum_steps"] = max(1, ga // NG)
    print("MULTI_GPU AKTIF", NG, "GPU · grad_accum", ga, "->", kw["grad_accum_steps"],
          "(batch efektif tetap)", flush=True)
else:
    print("MULTI_GPU nonaktif — 1 GPU", flush=True)
print("MODEL", MODEL, "res", res, "epochs", kw["epochs"], "resume", RESUME, flush=True)
# GUARD __main__ WAJIB: launcher DDP subprocess menjalankan ULANG skrip ini untuk
# rank>0, jadi .train() harus di dalam guard. Tanpa guard tiap worker mengulang
# seluruh skrip (pip, dataset, train) -> rekursi. Di 1-GPU guard selalu True
# (satu proses), jadi jalur terbukti itu tak berubah.
if __name__ == "__main__":
    Model(resolution=res).train(**kw)
    # Pasca-latih HANYA di rank 0: di DDP rank>0 ikut berlatih tapi tak perlu
    # melapor, dan checkpoint ditulis rank 0 ke OUT yang sama. LOCAL_RANK tak ada
    # di 1-GPU -> dianggap 0 -> tetap melapor seperti biasa.
    if int((os.environ.get("LOCAL_RANK") or os.environ.get("RANK") or "0")) == 0:
        # Epoch KUMULATIF global dari metrics.csv (CSVLogger PTL melanjutkan
        # penomoran epoch lintas-resume), supaya orkestrator tahu sudah berapa
        # epoch keseluruhan.
        mc = sorted(glob.glob(OUT + "/**/metrics.csv", recursive=True), key=len)
        gmax = -1
        if mc:
            for row in csv.DictReader(open(mc[0])):
                e = row.get("epoch")
                if e not in (None, ""):
                    try: gmax = max(gmax, int(float(e)))
                    except ValueError: pass
        best = (glob.glob(OUT + "/**/checkpoint_best_total.pth", recursive=True)
                or glob.glob(OUT + "/**/*best*.pth", recursive=True) or glob.glob(OUT + "/**/*.pth", recursive=True))
        last = glob.glob(OUT + "/**/last.ckpt", recursive=True)
        print("EPOCH_GLOBAL", gmax + 1, flush=True)
        print("LAST_CKPT", bool(last), flush=True)
        print("BEST_EXISTS", bool(best), (os.path.getsize(best[0]) if best else 0), flush=True)
'''


def skrip_rfdetr(model: str, par: dict, *, run: str, resume: bool = False,
                 batas_jam: float = BATAS_JAM, multigpu: bool = False) -> str:
    """Rakit skrip kernel RF-DETR. Murni -> diuji tanpa jaringan.

    multigpu=True -> pakai SEMUA GPU (T4 x2) lewat DDP (launcher subprocess
    Lightning, strategy "ddp" + guard __main__), grad_accum dibagi jumlah GPU
    agar batch efektif tetap 16. Default False (1-GPU terbukti)."""
    return (_SKRIP_RFDETR
            .replace("__SIAPKAN__", _SNIPPET_SIAPKAN)
            .replace("__PAR_JSON__", json.dumps(par))
            .replace("__MODEL__", str(model))
            .replace("__RUN__", str(run))
            .replace("__BATAS_JAM__", repr(float(batas_jam)))
            .replace("__MULTIGPU__", "True" if multigpu else "False")
            .replace("__RESUME__", "True" if resume else "False"))


# ============================================================
# SERAP KELUARAN (murni) — salin hasil kernel ke .latih/L<n>/
# ============================================================

def _epoch_csv(d: Path) -> int:
    """Berapa baris data di results.csv (0 kalau tak ada)."""
    return latih.baca_hasil_csv(Path(d)).get("epoch") or 0


def serap_keluaran(out_dir: Path, run: str, dir_latih: Path) -> int:
    """Pindahkan isi folder run hasil kernel (<out>/<run>/*) ke dir_latih,
    datar seperti training lokal: results.csv, weights/, grafik PNG. Kembalikan
    jumlah epoch yang terbaca dari results.csv setelah penyerapan."""
    out_dir, dir_latih = Path(out_dir), Path(dir_latih)
    sumber = out_dir / run
    if not sumber.is_dir():
        # Kadang Kaggle meratakan output; cari results.csv di mana pun.
        kandidat = list(out_dir.rglob("results.csv"))
        sumber = kandidat[0].parent if kandidat else out_dir
    dir_latih.mkdir(parents=True, exist_ok=True)
    for p in sumber.rglob("*"):
        if p.is_dir():
            continue
        rel = p.relative_to(sumber)
        tuju = dir_latih / rel
        tuju.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(p, tuju)
        except OSError:
            pass
    return _epoch_csv(dir_latih)


def _epoch_map_metrics(out_dir: Path) -> tuple[int, float | None]:
    """Baca metrics.csv RF-DETR (CSVLogger PTL): kembalikan (jumlah_epoch_global,
    mAP_terakhir|None). Epoch rfdetr 0-indexed dan BERLANJUT lintas-resume, jadi
    max(epoch)+1 = jumlah epoch yang sudah diselesaikan keseluruhan."""
    mc = sorted(Path(out_dir).rglob("metrics.csv"), key=lambda p: len(str(p)))
    if not mc:
        return 0, None
    import csv as _csv
    emax = -1
    mp = None
    try:
        for row in _csv.DictReader(open(mc[0], encoding="utf-8")):
            e = row.get("epoch")
            if e not in (None, ""):
                try:
                    emax = max(emax, int(float(e)))
                except ValueError:
                    pass
            # kolom mAP rfdetr bervariasi (val/ema_map, metrics/mAP50-95, …) —
            # ambil nilai map apa pun yang terisi, yang terakhir menang.
            for kcol, v in row.items():
                if kcol and "map" in kcol.lower() and v not in (None, ""):
                    try:
                        mp = float(v)
                    except ValueError:
                        pass
    except OSError:
        return 0, None
    return (emax + 1 if emax >= 0 else 0), mp


def _serap_rfdetr(out_dir: Path, dir_latih: Path) -> int:
    """Serap hasil kernel RF-DETR ke .latih/L<n>/ untuk jalur Kaggle berbilah:
    - checkpoint_best_total.pth -> weights/best.pt (deliverable; punya_bobot/unduh)
    - last.ckpt -> rfdetr/last.ckpt (STATE PENUH untuk resume leg berikutnya)
    - PNG grafik -> kartu; results.csv minimal dari epoch+mAP metrics.csv
    Kembalikan jumlah epoch GLOBAL (kumulatif lintas-leg)."""
    out_dir, dir_latih = Path(out_dir), Path(dir_latih)
    (dir_latih / "weights").mkdir(parents=True, exist_ok=True)
    (dir_latih / "rfdetr").mkdir(parents=True, exist_ok=True)
    best = (sorted(out_dir.rglob("checkpoint_best_total.pth"))
            or sorted(out_dir.rglob("*best*.pth")) or sorted(out_dir.rglob("*.pth")))
    if best:
        shutil.copy2(best[0], dir_latih / "weights" / "best.pt")
    last = sorted(out_dir.rglob("last.ckpt"))
    if last:
        shutil.copy2(last[0], dir_latih / "rfdetr" / "last.ckpt")
    for png in out_dir.rglob("*.png"):
        try:
            shutil.copy2(png, dir_latih / png.name)
        except OSError:
            pass
    ep, mp = _epoch_map_metrics(out_dir)
    rp = dir_latih / "results.csv"
    if mp is not None:
        rp.write_text(f"epoch,metrics/mAP50-95(B)\n{ep},{mp}\n")
    elif ep:
        rp.write_text(f"epoch\n{ep}\n")
    return latih.baca_hasil_csv(dir_latih).get("epoch") or ep


# ============================================================
# OPERASI JARINGAN (tipis di atas _kg)
# ============================================================

def _anggaran_siap(versi_dir: Path) -> int:
    """Berapa lama boleh menunggu Kaggle selesai memproses paket sebesar ini."""
    try:
        byte = sum(f.stat().st_size for f in versi_dir.rglob("*") if f.is_file())
    except OSError:
        byte = 0
    gb = byte / 1024 ** 3
    return int(min(TUNGGU_SIAP_MAKS, TUNGGU_SIAP_DASAR + gb * TUNGGU_SIAP_PER_GB))


def _siap_dataset(akun: dict, dsid: str, batas: int, lapor=None) -> bool:
    """True hanya kalau Kaggle MENYATAKAN dataset ini 'ready'.

    `datasets status` mengembalikan rc 0 untuk dataset yang ADA tapi masih
    diproses, jadi rc saja bukan jawaban: yang menentukan teks statusnya.
    """
    token = akun["token"]
    jeda = 20.0
    # Dua batas sekaligus, dan yang mana pun habis duluan menghentikan: jam
    # dinding supaya penantiannya sepanjang yang dijanjikan, dan cacah poll
    # supaya ia tetap berhingga kalau `_tidur` tidak benar-benar menidurkan
    # (di uji) atau jam sistem melompat. Cacahnya dilonggarkan sedikit supaya
    # bukan dia yang biasanya mengikat.
    maks_poll = max(2, int(batas / jeda) + 5)
    t0 = time.time()
    for _ in range(maks_poll):
        rc, out = _kg(["datasets", "status", dsid], token, timeout=120)
        low = (out or "").lower()
        if rc == 0 and "ready" in low:
            return True
        if rc == 0 and "error" in low:
            return False                     # tak akan berubah, jangan ditunggu
        sisa = batas - (time.time() - t0)
        if sisa <= 0:
            return False
        if lapor:
            lapor(pesan=f"menunggu Kaggle memproses dataset "
                        f"({int(time.time() - t0) // 60} dari "
                        f"{int(batas) // 60} menit)…")
        _tidur(min(jeda, max(5.0, sisa)))
    return False


def _unggah_dataset(basis, versi_dir: Path, akun: dict, slug: str,
                    judul: str, lapor=None, slug_lama: str = "") -> str:
    """Pastikan versi ada sebagai dataset milik akun ini DAN sudah 'ready';
    kembalikan 'user/slug'. Reuse: versi itu beku, jadi kalau dataset sudah ada
    di akun ini ia dipakai ulang tanpa unggah lagi (ditandai di ledger global
    per akun).

    SIAP ITU SYARAT, BUKAN HARAPAN
    ------------------------------
    Kaggle memproses unggahan secara asinkron, dan dataset yang belum selesai
    diproses TIDAK bisa dilampirkan ke kernel. Yang terjadi bukan penolakan
    push: Kaggle menerima kernelnya lalu MENGOSONGKAN daftar sumber datanya,
    jadi kernel menyala tanpa dataset apa pun dan gagal di tempat lain.

    Terukur pada coca-cola L2 "logo-v1" (12 Desember 2026): kernel
    `higolab-coca-cola-l2-leg0` jalan dengan `dataset_sources: ['']` dan mati
    di `AssertionError: data.yaml tak ketemu di /kaggle/input`, sedangkan
    kernel yang berhasil menyimpan slug aslinya
    (`['darmaditya/higolab-frisian-flag-v6']`). Datasetnya 7,7 GB, dan
    penantian lama di sini cuma 40 x 6 detik = 4 menit lalu JATUH TEMBUS tanpa
    mengeluh. Lebih buruk lagi, ledger tetap ditulis sesudah penantian yang
    gagal itu, jadi dua percubaan ulang berikutnya mengambil jalur reuse,
    tidak memeriksa apa pun, dan mendorong kernel yang sama rusaknya.
    """
    user, token = akun["user"], akun["token"]
    dsid = f"{user}/{slug}"
    batas = _anggaran_siap(versi_dir)
    led = _baca_ledger(basis)
    sudah = (led.get("dataset") or {}).get(f"{user}:{slug}")
    if sudah and _siap_dataset(akun, dsid, batas, lapor):
        return dsid                          # sudah ada, milik kita, DAN siap
    # Dataset yang diunggah SEBELUM pergantian nama masih sah: isinya versi
    # beku yang sama persis, hanya slugnya yang beda. Memakainya ulang
    # menghemat unggahan yang bisa belasan gigabita.
    if slug_lama and slug_lama != slug:
        dsid_lama = f"{user}/{slug_lama}"
        if ((led.get("dataset") or {}).get(f"{user}:{slug_lama}")
                and _siap_dataset(akun, dsid_lama, batas, lapor)):
            return dsid_lama
    with tempfile.TemporaryDirectory() as tmp:
        paket = Path(tmp) / "ds"
        shutil.copytree(versi_dir, paket)
        (paket / "dataset-metadata.json").write_text(
            json.dumps(_meta_dataset(user, slug, judul), indent=2))
        rc, out = _kg(["datasets", "status", dsid], token, timeout=120)
        if rc == 0:                          # sudah ada -> versi baru
            rc, out = _kg(["datasets", "version", "-p", str(paket), "-r", "zip",
                           "-m", AWALAN_SLUG, "-q"], token, timeout=3600)
        else:                                # belum ada -> buat
            rc, out = _kg(["datasets", "create", "-p", str(paket), "-r", "zip", "-q"],
                          token, timeout=3600)
        if rc != 0:
            raise RuntimeError(f"unggah dataset gagal: {out[-300:]}")
    if not _siap_dataset(akun, dsid, batas, lapor):
        # Ledger SENGAJA tidak ditulis: dataset yang tak pernah dinyatakan siap
        # bukan dataset yang boleh dipakai ulang tanpa diperiksa lagi.
        raise RuntimeError(
            f"Kaggle belum selesai memproses dataset {dsid} sesudah "
            f"{batas // 60} menit, jadi ia belum bisa dilampirkan ke kernel. "
            f"Training tidak dijalankan supaya kuota GPU tidak terbakar "
            f"percuma. Coba lagi nanti, atau naikkan "
            f"ANNOTATE_KAGGLE_TUNGGU_MAKS.")
    led = _baca_ledger(basis)
    led.setdefault("dataset", {})[f"{user}:{slug}"] = dsid
    _tulis_ledger(basis, led)
    return dsid


def _unggah_checkpoint(ds, dir_latih: Path, akun: dict, slug: str) -> str:
    """Kemas folder run (last.pt + results.csv) jadi dataset kecil untuk leg
    lanjutan. Selalu versi baru karena bobotnya berubah tiap leg."""
    user, token = akun["user"], akun["token"]
    dsid = f"{user}/{slug}"
    with tempfile.TemporaryDirectory() as tmp:
        paket = Path(tmp) / "ck"
        (paket / "weights").mkdir(parents=True)
        for f in ("weights/last.pt", "weights/best.pt", "results.csv", "args.yaml"):
            src = Path(dir_latih) / f
            if src.exists():
                shutil.copy2(src, paket / f)
        (paket / "dataset-metadata.json").write_text(
            json.dumps(_meta_dataset(user, slug, slug), indent=2))
        rc, out = _kg(["datasets", "status", dsid], token, timeout=120)
        if rc == 0:
            rc, out = _kg(["datasets", "version", "-p", str(paket), "-r", "zip",
                           "-m", "leg", "-q"], token, timeout=600)
        else:
            rc, out = _kg(["datasets", "create", "-p", str(paket), "-r", "zip", "-q"],
                          token, timeout=600)
        if rc != 0:
            raise RuntimeError(f"unggah checkpoint gagal: {out[-300:]}")
    for _ in range(30):
        _tidur(5)
        rc, out = _kg(["datasets", "status", dsid], token, timeout=120)
        if "ready" in out.lower():
            break
    return dsid


def _unggah_checkpoint_rfdetr(ds, dir_latih: Path, akun: dict, slug: str) -> str:
    """Kemas last.ckpt RF-DETR (state PENUH PTL: optimizer+scheduler+epoch) jadi
    dataset kecil untuk leg lanjutan. Selalu versi baru (checkpoint berubah tiap
    leg). Kernel me-resume dari last.ckpt ini -> MELANJUTKAN, bukan dari nol."""
    user, token = akun["user"], akun["token"]
    dsid = f"{user}/{slug}"
    with tempfile.TemporaryDirectory() as tmp:
        paket = Path(tmp) / "ck"
        paket.mkdir(parents=True)
        src = Path(dir_latih) / "rfdetr" / "last.ckpt"
        if not src.exists():
            raise FileNotFoundError("last.ckpt RF-DETR tak ada untuk disambung")
        shutil.copy2(src, paket / "last.ckpt")
        (paket / "dataset-metadata.json").write_text(
            json.dumps(_meta_dataset(user, slug, slug), indent=2))
        rc, out = _kg(["datasets", "status", dsid], token, timeout=120)
        if rc == 0:
            rc, out = _kg(["datasets", "version", "-p", str(paket), "-r", "zip",
                           "-m", "leg", "-q"], token, timeout=600)
        else:
            rc, out = _kg(["datasets", "create", "-p", str(paket), "-r", "zip", "-q"],
                          token, timeout=600)
        if rc != 0:
            raise RuntimeError(f"unggah checkpoint RF-DETR gagal: {out[-300:]}")
    for _ in range(30):
        _tidur(5)
        rc, out = _kg(["datasets", "status", dsid], token, timeout=120)
        if "ready" in out.lower():
            break
    return dsid


def _pastikan_sumber_terpasang(akun: dict, kid: str, diminta: list[str]) -> None:
    """Pastikan kernel yang BARU didorong benar-benar membawa dataset latihnya.

    Push yang sukses bukan jaminan. Kaggle menerima kernel yang menyebut
    dataset yang belum bisa dilampirkan, lalu menyimpannya dengan daftar sumber
    KOSONG, dan kernelnya menyala tanpa data. Yang dilihat orang cuma galat di
    tempat lain: "data.yaml tak ketemu di /kaggle/input".

    Pemeriksaan ini sengaja tidak menuduh kalau ia tidak bisa memastikan:
    tarikan metadata yang gagal atau tanpa medan `dataset_sources` dianggap
    "tak terperiksa" dan dibiarkan lewat. Yang digagalkan hanya daftar yang
    JELAS ada tapi tidak memuat dataset yang diminta, sebab di situ kernelnya
    pasti gagal dan membakar antrean GPU tanpa guna.
    """
    inti = [d for d in (diminta or []) if d]
    if not inti:
        return
    try:
        with tempfile.TemporaryDirectory() as tmp:
            rc, _ = _kg(["kernels", "pull", kid, "-p", tmp, "-m"],
                        akun["token"], timeout=300)
            f = Path(tmp) / "kernel-metadata.json"
            if rc != 0 or not f.exists():
                return                       # tak terperiksa, bukan tertuduh
            meta = json.loads(f.read_text(encoding="utf-8"))
    except Exception:                        # noqa: BLE001
        return                               # tak terperiksa, bukan tertuduh
    if "dataset_sources" not in meta:
        return
    punya = {str(x).strip() for x in (meta.get("dataset_sources") or []) if str(x).strip()}
    kurang = [d for d in inti if d not in punya]
    if kurang:
        raise RuntimeError(
            f"Kaggle menerima kernel {kid} tetapi TIDAK melampirkan dataset "
            f"{', '.join(kurang)} (sumber yang tercatat: "
            f"{sorted(punya) or 'kosong'}). Kernel tanpa dataset pasti gagal "
            f"dengan 'data.yaml tak ketemu', jadi ia tidak dijalankan. "
            f"Biasanya ini berarti dataset belum selesai diproses Kaggle.")


def _push_kernel(akun: dict, slug: str, skrip: str,
                 dataset_sources: list[str]) -> tuple[str, str]:
    """Push satu kernel GPU; kembalikan (kernel_id, url)."""
    user, token = akun["user"], akun["token"]
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "main.py").write_text(skrip)
        (d / "kernel-metadata.json").write_text(
            json.dumps(_meta_kernel(user, slug, "main.py", dataset_sources), indent=2))
        # --timeout: batas keras durasi run di sisi Kaggle (jaring pengaman
        # anti-macet). `timeout=600` di _kg hanya untuk perintah push-nya, bukan
        # run kernelnya — maka keduanya perlu.
        rc, out = _kg(["kernels", "push", "-p", str(d),
                       "--timeout", str(TIMEOUT_KERNEL)], token, timeout=600)
    if rc != 0:
        raise RuntimeError(f"push kernel gagal: {out[-300:]}")
    kid = f"{user}/{slug}"
    _pastikan_sumber_terpasang(akun, kid, dataset_sources)
    return kid, f"https://www.kaggle.com/code/{kid}"


_KATA_KUOTA = ("quota", "exceeded", "limit", "no gpu", "gpu is not available")


def _sedang_jalan(status: str) -> bool:
    """Kernel benar-benar memakai mesin, bukan sedang mengantre."""
    return "running" in (status or "").lower()


def _poll_kernel(akun: dict, kid: str, lapor, ukur: dict | None = None
                 ) -> tuple[str, str]:
    """Poll status sampai selesai. `lapor(status)` dipanggil tiap perubahan.
    Kembalikan (hasil, teks_status_terakhir) di mana hasil ∈ {complete, error,
    timeout}.

    `ukur` (kalau diberikan) diisi `detik_jalan`: berapa lama kernel berada di
    keadaan RUNNING. Itu yang mendekati jam GPU yang ditagih Kaggle; waktu
    mengantre TIDAK ditagih. Lihat `_catat_pakai`.
    """
    token = akun["token"]
    t0 = time.time()
    batas = BATAS_JAM * 3600 + 3600         # beri kelonggaran di atas batas leg
    terakhir = ""
    jalan = 0.0
    t_akhir = t0
    while time.time() - t0 < batas:
        _tidur(20)
        rc, out = _kg(["kernels", "status", kid], token, timeout=120)
        low = out.lower()
        kini = time.time()
        # Selang ini dihitung memakai mesin kalau pada AKHIR selang statusnya
        # running. Perkiraan, tapi kesalahannya paling besar satu selang poll.
        if _sedang_jalan(low):
            jalan += kini - t_akhir
        t_akhir = kini
        if ukur is not None:
            ukur["detik_jalan"] = jalan
        if low != terakhir:
            terakhir = low
            lapor(out.strip()[:200])
        if "complete" in low:
            return "complete", out
        if "error" in low or "cancel" in low:
            return "error", out
    return "timeout", terakhir


def _poll_progres(akun: dict, kid: str, prog_id: str, dl: Path, run: str,
                  base_ep: int, target: int, lapor,
                  ukur: dict | None = None) -> tuple[str, str, int]:
    """Seperti _poll_kernel, tapi tiap ~60 dtk juga menarik dataset progres:
    epoch dilaporkan LIVE (base_ep + epoch leg ini) dan bobot terbaru di-cache ke
    .latih. Kembalikan (hasil, teks, live_ep) — live_ep = epoch leg ini yang
    terlihat dari progres (0 kalau tak ada). Best-effort: kalau progres gagal,
    ia tetap berperilaku seperti _poll_kernel biasa."""
    token = akun["token"]
    t0 = time.time()
    batas = BATAS_JAM * 3600 + 3600
    terakhir = ""
    t_prog = 0.0
    live_ep = 0
    jalan = 0.0
    t_akhir = t0
    while time.time() - t0 < batas:
        _tidur(20)
        rc, out = _kg(["kernels", "status", kid], token, timeout=120)
        low = out.lower()
        now = time.time()
        if _sedang_jalan(low):                        # antre tidak ditagih
            jalan += now - t_akhir
        t_akhir = now
        if ukur is not None:
            ukur["detik_jalan"] = jalan
        if low != terakhir:
            terakhir = low
            lapor(remote=out.strip()[:200])
        if now - t_prog >= 60.0:                      # tarik progres tiap ~1 mnt
            t_prog = now
            ep = _serap_progres(akun, prog_id, dl, run)
            if ep > live_ep:
                live_ep = ep
                lapor(epochs_done=base_ep + live_ep,
                      pesan=f"epoch {base_ep + live_ep}/{target} (live dari Kaggle)")
        if "complete" in low:
            return "complete", out, live_ep
        if "error" in low or "cancel" in low:
            return "error", out, live_ep
    return "timeout", terakhir, live_ep


def sebab_dari_log(dl: Path) -> str:
    """Baris galat SUNGGUHAN dari log kernel Kaggle, kalau ada.

    Kenapa ini perlu. Status yang dikembalikan `kernels status` cuma
    "KernelWorkerStatus.ERROR", dan teks CLI-nya diawali peringatan yang sama
    sekali tak ada hubungannya ("Looks like you're using an outdated `kaggle`
    version"). Pesan gagal lama memotong 200 karakter terakhir dari teks itu,
    jadi yang sampai ke layar persis dua hal yang tidak menjelaskan apa pun,
    sementara sebab aslinya duduk di log kernel.

    Terukur pada coca-cola L2 "logo-v1": yang terbaca orang adalah soal versi
    `kaggle` yang usang, padahal log kernelnya berbunyi "AssertionError:
    data.yaml tak ketemu di /kaggle/input". Sehari penuh habis untuk pesan
    yang menunjuk ke arah yang salah.

    Log kernel Kaggle berbentuk senarai JSON {stream_name, time, data}. Yang
    diambil baris stderr terakhir yang bukan peringatan bawaan Kaggle.
    """
    buang = ("nbconvertapp", "syntaxwarning", "deprecationwarning",
             "userwarning", "futurewarning", "invalid escape sequence",
             "outdated `kaggle`", "warning:")
    try:
        log = max(Path(dl).glob("*.log"), key=lambda f: f.stat().st_mtime)
        butir = json.loads(log.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return ""
    baris = []
    for b in butir if isinstance(butir, list) else []:
        if not isinstance(b, dict) or b.get("stream_name") != "stderr":
            continue
        baku = str(b.get("data") or "")
        t = baku.strip()
        # Baris berindentasi itu bingkai traceback dan gema kode sumber, dan
        # baris sesudah sebuah peringatan adalah gema sumber peringatan itu —
        # dua-duanya tidak menyebut APA yang salah.
        if not t or baku[:1].isspace() or any(x in t.lower() for x in buang):
            continue
        baris.append(t)
    # Yang paling menjelaskan: baris pengecualian Python yang terakhir.
    salah = [t for t in baris
             if re.match(r"^[A-Za-z_][\w.]*(Error|Exception|Interrupt)\b", t)]
    if salah:
        return salah[-1][:300]
    return " | ".join(baris[-2:])[:300]


def _tarik_keluaran(akun: dict, kid: str, tujuan: Path) -> Path:
    token = akun["token"]
    Path(tujuan).mkdir(parents=True, exist_ok=True)
    rc, out = _kg(["kernels", "output", kid, "-p", str(tujuan)], token, timeout=1800)
    if rc != 0:
        raise RuntimeError(f"tarik output gagal: {out[-300:]}")
    return Path(tujuan)


# ============================================================
# PROGRES LIVE (epoch-live + unduh bobot kapan saja) — ter-guard flag.
# Kernel menerbitkan results.csv + last/best ke sebuah dataset PROGRES privat;
# orkestrator menariknya saat poll -> epoch live, cache bobot ke .latih (tombol
# unduh existing langsung berlaku), dan PULIH saat kuota putus (lanjut dari
# terbitan terakhir, bukan kehilangan seluruh leg).
# ============================================================
# Dimatikan -> jalur Kaggle lama PERSIS, tanpa dataset kredensial/progres apa pun.
_LIVE_PROGRES = env("KAGGLE_LIVE_PROGRES", "1") \
    not in ("0", "false", "no", "")


def _unggah_kredensial(akun: dict) -> str:
    """Dataset PRIVAT slug-acak berisi SATU berkas (token KGAT akun), untuk
    di-mount ke kernel supaya kernel bisa menerbitkan progres. Slug tak bisa
    ditebak, dataset privat, token TAK PERNAH masuk sumber/log kernel, dan
    dataset ini DIHAPUS di akhir tiap leg (window eksposur sempit)."""
    user, token = akun["user"], akun["token"]
    slug = _slug(f"{AWALAN_SLUG}-kg-{uuid.uuid4().hex[:8]}")
    dsid = f"{user}/{slug}"
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "cred"
        p.mkdir()
        (p / "annotate_tok.txt").write_text(token)     # token saja, tak ada lain
        (p / "dataset-metadata.json").write_text(
            json.dumps(_meta_dataset(user, slug, slug)))
        # Kaggle `datasets create` -> PRIVAT secara bawaan (tanpa --public).
        rc, out = _kg(["datasets", "create", "-p", str(p), "-q"], token, timeout=300)
    if rc != 0:
        raise RuntimeError(f"buat dataset kredensial gagal: {_bersih_token(out[-200:], token)}")
    for _ in range(30):
        _tidur(5)
        if "ready" in _kg(["datasets", "status", dsid], token, 120)[1].lower():
            break
    return dsid


def _hapus_dataset(akun: dict, dsid: str) -> None:
    """Best-effort: hapus dataset (mis. kredensial/progres). Tak pernah melempar."""
    if not dsid:
        return
    try:
        _kg(["datasets", "delete", dsid, "-y"], akun["token"], 120)
    except Exception:                                 # noqa: BLE001
        pass


def _prog_id(akun: dict, nomor: int, leg: int) -> str:
    """Slug dataset progres untuk SATU leg (user/slug), deterministik supaya
    orkestrator bisa menariknya tanpa menebak."""
    return f"{akun['user']}/{_slug(f'{AWALAN_SLUG}-prog-l{nomor}-leg{leg}')}"


# Byte catatan kesehatan kernel yang SUDAH diserap, per dataset progres.
_SEHAT_DISERAP: dict = {}


def _serap_sehat(src: Path, dl: Path, kunci: str) -> None:
    """Tambahkan bagian BARU dari catatan kesehatan kernel ke sehat.log lokal.

    Berkas di kernel menumpuk dan ditarik ulang tiap menit, jadi menyalinnya
    bulat-bulat akan menggandakan blok yang sama puluhan kali dalam satu run.
    Yang disalin hanya byte yang belum pernah diambil. Kuncinya memuat nomor
    leg, jadi leg berikutnya mulai dari nol lagi tanpa ikut terpotong.
    """
    try:
        sudah = _SEHAT_DISERAP.get(kunci, 0)
        ukuran = src.stat().st_size
        if ukuran < sudah:
            # Berkasnya MENGECIL: satu-satunya cara itu terjadi adalah kernel
            # yang dibuat ulang (leg diulang sesudah datasetnya dihapus). Offset
            # lama tak berlaku lagi, dan memakainya akan memotong justru bagian
            # awal catatan baru -- bagian paling berharga pada run yang gagal
            # sebelum epoch pertama.
            sudah = 0
        if ukuran <= sudah:
            return                                    # belum ada yang baru
        with src.open("rb") as f:
            f.seek(sudah)
            baru = f.read().decode("utf-8", "replace")
        dl.mkdir(parents=True, exist_ok=True)
        with (dl / "sehat.log").open("a", encoding="utf-8") as g:
            g.write(baru)
        _SEHAT_DISERAP[kunci] = ukuran
    except OSError:
        pass


def _serap_progres(akun: dict, prog_id: str, dl: Path, run: str) -> int:
    """Tarik dataset progres (kalau sudah ada), simpan results.csv + bobot ke
    .latih/L<n>/ supaya tombol unduh existing menyajikan yang TERBARU. Kembalikan
    jumlah epoch leg ini menurut results.csv (0 kalau belum ada). Best-effort:
    gagal menarik -> 0, tak melempar."""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rc, _ = _kg(["datasets", "download", prog_id, "-p", str(t),
                         "--unzip"], akun["token"], timeout=300)
            if rc != 0:
                return 0
            ep = 0
            rc_csv = next(iter(t.rglob("results.csv")), None)
            if rc_csv:
                (dl / "weights").mkdir(parents=True, exist_ok=True)
                shutil.copy2(rc_csv, dl / "results.csv")
                try:
                    ep = max(0, sum(1 for _ in rc_csv.open()) - 1)
                except OSError:
                    ep = 0
            sp = next(iter(t.rglob("sehat.log")), None)
            if sp:
                _serap_sehat(sp, dl, prog_id)
            for w in ("last.pt", "best.pt"):
                wp = next(iter(t.rglob(w)), None)
                if wp:
                    (dl / "weights").mkdir(parents=True, exist_ok=True)
                    shutil.copy2(wp, dl / "weights" / w)
            return ep
    except Exception:                                 # noqa: BLE001
        return 0


def _galat_kuota(teks: str) -> bool:
    low = (teks or "").lower()
    return any(k in low for k in _KATA_KUOTA)


def _token_untuk(settings, kaggle_user: str) -> str:
    """Cari token untuk sebuah username KAGGLE, baik di pool server lama MAUPUN
    di store per-user mana pun (username Kaggle unik lintas-user ANNOTATE)."""
    kaggle_user = str(kaggle_user or "").strip()
    if not kaggle_user:
        return ""
    for a in akun_pool(settings):
        if a["user"] == kaggle_user:
            return a["token"]
    # Store per-user (butuh uploads_root). Best-effort: settings tanpa uploads_root
    # (atau store tak terbaca) tak boleh menggagalkan pembatalan -> lewati saja.
    try:
        d = _baca_akun_user(basis_ledger(settings))
    except Exception:                                # noqa: BLE001
        return ""
    for lst in d.values():
        for spec in (lst or []):
            if isinstance(spec, dict) and str(spec.get("user") or "").strip() == kaggle_user:
                tok = _token_dari_spec(spec)
                if tok:
                    return tok
    return ""


def batalkan_remote(settings, kernel_id: str, akun_user: str) -> tuple[bool, str]:
    """Best-effort: HAPUS kernel yang sedang jalan di Kaggle supaya kuota GPU tak
    terus terpakai setelah orang menekan Hentikan. `kernels delete` terbukti
    melenyapkan kernel yang RUNNING (run ikut dibatalkan). Butuh token akun
    pemilik kernel. TIDAK PERNAH melempar — pembatalan lokal tetap berlaku
    walau langkah ini gagal."""
    if not kernel_id or not akun_user:
        return False, "tak ada kernel/akun untuk dibatalkan"
    tok = _token_untuk(settings, akun_user)
    if not tok:
        return False, f"token akun {akun_user} tak tersedia"
    try:
        rc, out = _kg(["kernels", "delete", kernel_id], tok, timeout=120,
                      masuk="yes\nyes\n")
    except Exception as e:                       # noqa: BLE001
        return False, str(e)[:160]
    return (rc == 0), out.strip()[-160:]


# ============================================================
# JALUR RF-DETR DI KAGGLE (single-run; reuse helper + ledger)
# ============================================================
#
# Terpisah dari loop YOLO berbilah supaya jalur YOLO-Kaggle yang sudah terbukti
# TAK tersentuh. RF-DETR: unggah dataset COCO (bukan YOLO), kernel pip-install
# rfdetr sendiri, satu run (bukan berbilah — rfdetr nano/small lazim muat dalam
# 12 jam; resume berbilah menyusul). Retry transient + rotasi akun saat kuota
# habis tetap berlaku. Dipanggil dari main() -> ikut except->gagal di sana.

def _rfdetr_kaggle(ds: Path, nomor: int, isi: dict, settings, basis, pool) -> int:
    from . import buatversi, ekspor_coco

    versi = int(isi["versi"])
    versi_dir = buatversi.dir_versi(ds, versi)
    if not (versi_dir / "data.yaml").exists():
        raise FileNotFoundError(
            f"versi v{versi} belum punya data.yaml — tak bisa diekspor ke COCO")
    par = dict(isi.get("par") or {})
    model = isi.get("rfdetr_model") or "nano"
    multigpu = bool(isi.get("rfdetr_multigpu"))   # saklar 2-GPU (T4x2); default mati
    target = int(par.get("epochs") or 0)
    dl = latih.dir_latih(ds, nomor)
    (dl / "weights").mkdir(parents=True, exist_ok=True)

    kag = dict(isi.get("kaggle") or {})
    leg = int(kag.get("leg") or 0)
    # Epoch KUMULATIF lintas-leg dari rekaman (fallback results.csv). Beda dari
    # YOLO: rfdetr me-resume dengan last.ckpt (state penuh), jadi penomoran epoch
    # BERLANJUT — _serap_rfdetr mengembalikan epoch GLOBAL, bukan per-leg.
    epochs_done = int(kag.get("epochs_done") or 0) or _epoch_csv(dl)

    def lapor(**kv):
        kag.update(kv)
        latih.perbarui(ds, nomor, kaggle=dict(kag))

    latih.perbarui(ds, nomor, keadaan="jalan", mulai_pada=_sekarang(),
                   pid=os.getpid(), galat="")
    lapor(leg=leg, epochs_done=epochs_done, pesan="menyiapkan RF-DETR di Kaggle…")

    coco_root = Path(tempfile.mkdtemp(prefix=f"{AWALAN_SLUG}-coco-"))
    try:
        sumber_coco = coco_root / "coco"
        ekspor_coco.versi_ke_coco(versi_dir, sumber_coco)   # YOLO versi -> COCO
        ds_slug = nama_dataset(ds, versi, "rfdetr")
        ds_slug_lama = nama_dataset(ds, versi, "rfdetr", lama=True)
        judul = f"ANNOTATE {Path(ds).name} v{versi} (COCO)"
        run = f"run-l{nomor}"
        percubaan = 0
        while epochs_done < target:
            akun = _pilih_akun(basis, pool)
            if akun is None:
                latih.perbarui(ds, nomor, keadaan="tertunda", selesai_pada=_sekarang(),
                               galat="kuota semua akun Kaggle menipis — "
                                     "training bisa dilanjutkan nanti atau tambah akun")
                lapor(pesan="tertunda: kuota semua akun menipis")
                return 0

            # Resume kalau leg sebelumnya meninggalkan last.ckpt (state penuh).
            resume = epochs_done > 0 and (dl / "rfdetr" / "last.ckpt").exists()
            par_leg = dict(par)
            par_leg["epochs"] = target        # TOTAL — Lightning lanjut ke max_epochs
            slug_k = nama_kernel(ds, nomor, leg)
            lapor(akun=akun["user"], leg=leg,
                  pesan=f"unggah dataset COCO ke {akun['user']}…")

            dsid = _unggah_dataset(basis, sumber_coco, akun, ds_slug, judul,
                                   lapor, slug_lama=ds_slug_lama)
            sumber = [dsid]
            if resume:
                ck_slug = _slug(f"{AWALAN_SLUG}-ckdetr-l{nomor}")
                ckid = _unggah_checkpoint_rfdetr(ds, dl, akun, ck_slug)
                sumber.append(ckid)

            skrip = skrip_rfdetr(model, par_leg, run=run, resume=resume,
                                 batas_jam=BATAS_JAM, multigpu=multigpu)
            kid, url = _push_kernel(akun, slug_k, skrip, sumber)
            lapor(kernel=kid, kernel_url=url, remote="queued",
                  pesan=f"RF-DETR {model} leg {leg+1} di Kaggle ({akun['user']})")

            t0 = time.time()
            ukur: dict = {}
            hasil, teks = _poll_kernel(akun, kid, lambda s: lapor(remote=s),
                                       ukur)
            _catat_pakai(basis, akun["user"],
                         float(ukur.get("detik_jalan") or 0.0) / 3600.0)

            # Tarik hasil leg; _serap_rfdetr -> epoch GLOBAL + simpan last.ckpt
            # ke dl/rfdetr/ untuk leg berikutnya, best.pt ke weights/.
            ep_global = epochs_done
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    _tarik_keluaran(akun, kid, Path(tmp))
                    ep_global = _serap_rfdetr(Path(tmp), dl)
                except Exception:                           # noqa: BLE001
                    if hasil == "complete":
                        raise
                    ep_global = epochs_done

            if ep_global > epochs_done:                     # leg maju -> lanjut
                epochs_done = ep_global
                leg += 1
                percubaan = 0
                lapor(leg=leg, epochs_done=epochs_done,
                      pesan=f"leg {leg} selesai. {epochs_done}/{target} epoch")
                continue

            if _galat_kuota(teks):
                _tandai_habis(basis, akun["user"])
                lapor(pesan=f"akun {akun['user']} kehabisan kuota. Rotasi ke akun berikut")
                continue
            percubaan += 1
            if percubaan >= MAKS_COBA_LEG:
                raise RuntimeError(f"RF-DETR di Kaggle gagal {percubaan}x: {teks[-200:]}")
            lapor(pesan=f"gagal (mungkin sesaat). Coba ulang {percubaan}/{MAKS_COBA_LEG-1}")

        latih.perbarui(ds, nomor, keadaan="selesai", selesai_pada=_sekarang())
        lapor(epochs_done=epochs_done,
              pesan=f"selesai. RF-DETR {model}, {epochs_done} epoch dalam {leg} leg")
        return 0
    finally:
        shutil.rmtree(coco_root, ignore_errors=True)


# ============================================================
# ORKESTRATOR BERBILAH
# ============================================================

def main() -> int:
    if len(sys.argv) < 3:
        print("pemakaian: latih_kaggle <folder-projek> <nomor>", file=sys.stderr)
        return 2
    ds, nomor = Path(sys.argv[1]), int(sys.argv[2])

    isi = latih.baca(ds, nomor)
    if isi is None:
        print(f"training L{nomor} tidak ada di {ds}", file=sys.stderr)
        return 2

    from ..config import get_settings
    settings = get_settings()
    # Akun Kaggle milik PEMBUAT training (per-user): field `oleh` = user ANNOTATE
    # yang meluncurkan. Rekaman lama tanpa `oleh` jatuh ke pool server lama ->
    # training yang sudah berjalan tak terganggu.
    pemilik = str(isi.get("oleh") or "").strip()
    pool = akun_pool_user(settings, pemilik) if pemilik else akun_pool(settings)
    # Akun pilihan dari "Lanjutkan di Kaggle" (pemilih akun): ditaruh DI DEPAN
    # supaya _pilih_akun memakainya lebih dulu. SOFT-preference: kalau kuotanya
    # habis, rotasi ke akun lain tetap jalan -> run panjang tetap selesai.
    pilih = str((isi.get("kaggle") or {}).get("akun_pilihan") or "").strip()
    if pilih and pool:
        pool = sorted(pool, key=lambda a: a.get("user") != pilih)
    if not pool:
        latih.perbarui(ds, nomor, keadaan="gagal",
                       galat=("akun Kaggle milik user ini belum ada — tambahkan "
                              "lewat '+ Tambah akun' di form training"
                              if pemilik else "tidak ada akun Kaggle terkonfigurasi"),
                       selesai_pada=_sekarang())
        return 1
    basis = basis_ledger(settings)          # ledger kuota GLOBAL, bukan per-projek

    try:
        # RF-DETR punya jalur sendiri (dataset COCO, kernel rfdetr); jalur YOLO
        # berbilah di bawah tak tersentuh.
        if isi.get("arsitektur") == "rfdetr":
            return _rfdetr_kaggle(ds, nomor, isi, settings, basis, pool)
        from . import buatversi
        versi = int(isi["versi"])
        versi_dir = buatversi.dir_versi(ds, versi)
        if not (versi_dir / "data.yaml").exists():
            raise FileNotFoundError(
                f"versi v{versi} belum punya data.yaml — tak bisa diunggah ke Kaggle")

        par = dict(isi.get("par") or {})
        target = int(par.get("epochs") or 0)
        tugas = isi.get("tugas") or "segment"
        bobot = isi.get("bobot") or "yolov8n.pt"
        dl = latih.dir_latih(ds, nomor)
        (dl / "weights").mkdir(parents=True, exist_ok=True)

        kag = dict(isi.get("kaggle") or {})
        leg = int(kag.get("leg") or 0)
        # Epoch KUMULATIF lintas-leg dipegang di rekaman, BUKAN dibaca dari
        # results.csv: tiap leg lanjutan "mulai dari bobot" memulai penomoran
        # epoch dari 1 lagi (optimizer di-strip, resume murni mustahil — temuan
        # dari kernel resume paragon), jadi results.csv hanya mencatat leg
        # TERAKHIR. Fallback ke results.csv untuk run yang belum mencatat.
        epochs_done = int(kag.get("epochs_done") or 0) or _epoch_csv(dl)

        def lapor(**kv):
            kag.update(kv)
            latih.perbarui(ds, nomor, kaggle=dict(kag))

        # galat="" membersihkan pesan error dari percobaan sebelumnya saat job
        # ini disambung lagi — supaya kartu tak memamerkan galat basi selagi
        # jalan atau setelah akhirnya selesai.
        latih.perbarui(ds, nomor, keadaan="jalan", mulai_pada=_sekarang(),
                       pid=os.getpid(), galat="")
        lapor(leg=leg, epochs_done=epochs_done,
              pesan="menyiapkan training di Kaggle…")

        ds_slug = nama_dataset(ds, versi)
        ds_slug_lama = nama_dataset(ds, versi, lama=True)
        judul_ds = f"ANNOTATE {Path(ds).name} v{versi}"

        percubaan = 0            # berapa kali leg saat ini gagal transient
        while epochs_done < target:
            akun = _pilih_akun(basis, pool)
            if akun is None:
                latih.perbarui(
                    ds, nomor, keadaan="tertunda", selesai_pada=_sekarang(),
                    galat="kuota semua akun Kaggle menipis minggu ini — "
                          "training bisa dilanjutkan nanti atau tambah akun")
                lapor(pesan="tertunda: kuota semua akun menipis")
                return 0

            resume = epochs_done > 0
            sisa = max(1, target - epochs_done)
            par_leg = dict(par)
            par_leg["epochs"] = sisa
            run = f"run-l{nomor}"
            slug_k = nama_kernel(ds, nomor, leg)
            lapor(akun=akun["user"], leg=leg,
                  pesan=f"unggah dataset ke akun {akun['user']}…")

            dsid = _unggah_dataset(basis, versi_dir, akun, ds_slug, judul_ds,
                                   lapor, slug_lama=ds_slug_lama)
            sumber = [dsid]
            if resume:
                ck_slug = _slug(f"{AWALAN_SLUG}-ck-l{nomor}")
                ckid = _unggah_checkpoint(ds, dl, akun, ck_slug)
                sumber.append(ckid)

            # Progres live (epoch-live + unduh bobot kapan saja): kernel menulis
            # ke dataset PROGRES; token akun di-mount via dataset KREDENSIAL privat
            # slug-acak. Keduanya best-effort — gagal menyiapkan = jatuh ke jalur
            # lama tanpa menggagalkan leg. Kredensial & progres dihapus di finally.
            prog_id, cred_id = "", ""
            if _LIVE_PROGRES:
                try:
                    cred_id = _unggah_kredensial(akun)
                    sumber.append(cred_id)
                    prog_id = _prog_id(akun, nomor, leg)
                    _hapus_dataset(akun, prog_id)        # buang sisa senama bila ada
                    # Datasetnya baru saja dihapus, jadi catatan sehat berikutnya
                    # mulai dari kosong: offset lama harus ikut dilupakan.
                    _SEHAT_DISERAP.pop(prog_id, None)
                except Exception as e:                   # noqa: BLE001
                    cred_id = prog_id = ""
                    lapor(pesan=f"progres live nonaktif (siapkan gagal): {str(e)[:80]}")

            ep_leg = 0
            try:
                skrip = skrip_latih(tugas, bobot, par_leg, run=run,
                                    batas_jam=BATAS_JAM, resume=resume,
                                    prog_id=prog_id)
                kid, url = _push_kernel(akun, slug_k, skrip, sumber)
                lapor(kernel=kid, kernel_url=url, remote="queued",
                      pesan=f"leg {leg+1} berjalan di Kaggle (akun {akun['user']})")

                t0 = time.time()
                ukur: dict = {}
                live_ep = 0
                if prog_id:
                    hasil, teks, live_ep = _poll_progres(
                        akun, kid, prog_id, dl, run, epochs_done, target,
                        lapor, ukur)
                else:
                    hasil, teks = _poll_kernel(
                        akun, kid, lambda s: lapor(remote=s), ukur)
                detik_jalan = float(ukur.get("detik_jalan") or 0.0)
                _catat_pakai(basis, akun["user"], detik_jalan / 3600.0)

                # Tarik hasil leg ini. ep_leg = epoch yang DISELESAIKAN leg ini
                # (penomoran leg sendiri), ditambahkan ke kumulatif. best.pt/
                # last.pt/results.csv terbaru mendarat di .latih/L<n>/ — jadi leg
                # berikutnya melanjutkan dari sana dan status()/unduh tetap jalan.
                with tempfile.TemporaryDirectory() as tmp:
                    try:
                        _tarik_keluaran(akun, kid, Path(tmp))
                        ep_leg = serap_keluaran(Path(tmp), run, dl)
                    except Exception:                    # noqa: BLE001
                        if hasil == "complete":
                            raise                        # sukses tapi output tak terbaca -> nyata gagal
                        ep_leg = 0                       # leg tak sukses: tak apa kosong
                # Kuota putus di tengah leg -> output kernel TAK ter-commit, tapi
                # progres live sempat menerbitkan results.csv + bobot (sudah di-
                # cache ke .latih oleh _poll_progres). Pakai itu supaya epoch yang
                # sudah dilatih TIDAK hilang — persis masalah leg yang terputus.
                if ep_leg <= 0 and live_ep > 0:
                    ep_leg = live_ep
            finally:
                _hapus_dataset(akun, cred_id)            # window token sesempit leg
                _hapus_dataset(akun, prog_id)

            if ep_leg > 0:                               # leg maju -> lanjut/selesai
                epochs_done += ep_leg
                leg += 1
                percubaan = 0
                lapor(leg=leg, epochs_done=epochs_done,
                      pesan=f"leg {leg} selesai. {epochs_done}/{target} epoch")
                continue

            # Tak ada kemajuan. Kuota habis -> rotasi akun (bukan coba-ulang).
            if _galat_kuota(teks):
                _tandai_habis(basis, akun["user"])
                lapor(pesan=f"akun {akun['user']} kehabisan kuota. "
                            "Rotasi ke akun berikutnya")
                continue
            # COBA-ULANG CUMA UNTUK KEGAGALAN YANG MASUK AKAL SESAAT
            # -------------------------------------------------------
            # Kernel Kaggle sesekali gagal karena blip infra, dan itu gagal
            # CEPAT: beberapa menit, lalu sukses saat diulang. Kegagalan yang
            # datang sesudah kernel BERJALAN berjam-jam tanpa menghasilkan satu
            # epoch pun bukan hal sesaat, melainkan tanda ada yang salah di
            # susunan pekerjaannya sendiri. Mengulangnya cuma membakar jam GPU
            # lagi untuk hasil yang sama.
            #
            # Terukur pada coca-cola L2 "logo-v1": tiap percubaan menghabiskan
            # berjam-jam memindai 183.338 label dari /kaggle/input (5,3
            # berkas/detik, 69% sesudah 6 jam 57 menit), tidak pernah mencapai
            # epoch pertama, lalu diulang. Tiga percubaan menghabiskan 11 jam
            # 31 menit kuota GPU dan menghasilkan NOL bobot.
            if detik_jalan > MAKS_SIA_SIA_DETIK:
                sebab = sebab_dari_log(dl)
                raise RuntimeError(
                    f"leg {leg+1} berjalan {detik_jalan / 3600:.1f} jam di "
                    f"Kaggle tanpa menyelesaikan satu epoch pun, jadi TIDAK "
                    f"diulang: mengulangnya hanya membakar jam GPU lagi untuk "
                    f"hasil yang sama. "
                    + (sebab or teks[-200:]))
            # Selain kuota: anggap sesaat, coba ulang leg yang SAMA beberapa kali.
            percubaan += 1
            if percubaan >= MAKS_COBA_LEG:
                sebab = sebab_dari_log(dl)
                raise RuntimeError(
                    f"leg {leg+1} gagal {percubaan}x berturut di Kaggle: "
                    + (sebab or teks[-200:]))
            lapor(pesan=f"leg {leg+1} gagal (mungkin sesaat). Coba ulang "
                        f"{percubaan}/{MAKS_COBA_LEG-1}")
            continue

        latih.perbarui(ds, nomor, keadaan="selesai", selesai_pada=_sekarang())
        lapor(epochs_done=epochs_done,
              pesan=f"selesai. {epochs_done} epoch dalam {leg} leg")
        return 0
    except Exception as e:                       # noqa: BLE001
        latih.perbarui(ds, nomor, keadaan="gagal", galat=str(e)[:300],
                       selesai_pada=_sekarang())
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
