"""
Setelan aplikasi, dibaca dari environment.

Semua konfigurasi lewat environment supaya tiga cara menjalankan aplikasi
memakai sumber yang sama: run.py (yang menerjemahkan argumen CLI menjadi
environment), `uvicorn app.main:app` langsung, dan unit systemd.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from .env import AWALAN, env

IMG_EXT = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")
ANN_EXT = (".json", ".txt")
# Berkas pendamping dataset. `data.yaml` ekspor Roboflow ada di sini — di
# situlah nama kelas disimpan, dan tanpa menerimanya dataset yang diunggah
# tampil dengan kelas "0", "1", "2" alih-alih nama sebenarnya.
META_EXT = (".yaml", ".yml")

# Keranjang gambar yang dibuang lewat "Hapus dari projek" (tugas.buang_gambar
# memindahkan berkasnya ke <projek>/_sampah-gambar/<cap>/). Ia ada DI DALAM
# projek tapi ISINYA BUKAN data projek lagi — sama seperti berkas berawalan
# titik. Namanya berawalan "_" bukan ".", jadi ia harus disebut terpisah di
# mana pun isi projek ditelusuri (scanner maupun sidebar) supaya gambar yang
# sudah dibuang tidak ikut terhitung.
SAMPAH_GAMBAR = "_sampah-gambar"
# Folder internal projek VIDEO (lihat services/klip.py). Sama seperti
# _sampah-gambar: ADA di dalam projek tapi ISINYA BUKAN gambar dataset, jadi
# harus dilewati di SETIAP penghitung gambar (scanner + sidebar) — kalau tidak,
# satu video yang diunggah atau ratusan klip hasil potong terbaca sebagai
# "gambar" di kartu dan lencana sidebar.
#   _sumber/  video mentah hasil unggah (tak diekstrak, tak dihapus)
#   klip/     keluaran potongan per batch; klip/_ditolak hasil filter objek
#   _asli/    klip sebelum dipotong, cadangan tombol "Terapkan potong"
SUMBER_VIDEO = "_sumber"
KLIP = "klip"
ASLI_KLIP = "_asli"              # klip asli sebelum "Terapkan potong" menimpanya
KLIP_DITOLAK = "_ditolak"        # subfolder di dalam klip/ untuk klip tersaring
KLIP_BURUK = "_bad"              # subfolder di dalam _sumber/ untuk klip cacat
# Semua folder internal yang isinya bukan gambar dataset, untuk sekali lewat.
# klip/_ditolak dan _sumber/_bad ikut terlewati karena induknya (klip, _sumber)
# sudah ada di sini — penyaring menelusuri PER KOMPONEN path.
FOLDER_INTERNAL = (SAMPAH_GAMBAR, SUMBER_VIDEO, KLIP, ASLI_KLIP)
# Arsip yang boleh diunggah lalu dibongkar di server.
ARSIP_EXT = (".zip",)
# Video yang boleh diunggah ke projek IMAGE (diekstrak jadi frame lewat
# services/ekstraksi.py; videonya dibuang setelah frame selamat) MAUPUN ke
# projek VIDEO (disimpan utuh di _sumber/, dipotong jadi klip lewat
# services/klip.py; videonya TIDAK dibuang).
VIDEO_EXT = (".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v")

# Dipertahankan sebagai nama lama supaya kode dan uji yang menyebutnya tidak
# pecah; sumber kebenarannya kini app/env.py.
PREFIX = AWALAN


def _get(name: str, default: str = "") -> str:
    return env(name, default).strip()


def _path(name: str, default: Path | None = None) -> Path | None:
    v = _get(name)
    return Path(v).expanduser().resolve() if v else default


def _int(name: str, default: int) -> int:
    try:
        return int(_get(name) or default)
    except ValueError:
        return default


def _bool(name: str, default: bool = False) -> bool:
    v = _get(name)
    return v.lower() in ("1", "true", "yes", "ya", "on") if v else default


def _paths(name: str) -> tuple[Path, ...]:
    """Daftar path dari satu env, dipisah os.pathsep (mis. '/a:/b'). Dipakai
    ANNOTATE_IMPOR_ROOTS. Tiap entri di-resolve; yang kosong dilewati."""
    v = _get(name)
    if not v:
        return ()
    out = []
    for bit in v.split(os.pathsep):
        bit = bit.strip()
        if not bit:
            continue
        try:
            out.append(Path(bit).expanduser().resolve())
        except OSError:
            continue
    return tuple(out)


@dataclass(frozen=True)
class Settings:
    """Setelan yang sama untuk semua akun. Keadaan per akun ada di Session."""

    users_file: Path
    uploads_root: Path
    thumb_root: Path
    datasets_root: Path | None = None
    # Folder foto profil (avatar) tiap akun, satu berkas per akun. Diletakkan
    # DI DALAM uploads_root (berawalan "_", seperti _unggahan/_sampah-gambar),
    # bukan di sebelah users_file: users_file prod/dev berada di folder aplikasi
    # (users.json / users.dev.json), dan menulis avatar di situ mengotori repo
    # sekaligus memicu penjaga folder_aplikasi_tak_berubah tiap kali server
    # sungguhan (yang jalan berdampingan dengan tes) menyimpan satu avatar.
    # uploads_root selalu di luar folder aplikasi (prod) atau di bawah dev-data
    # yang memang diabaikan penjaga (dev) — jadi avatar aman di sana dan tetap
    # bertahan (beda dari thumb_root yang dihapus tiap restart). Nama berawalan
    # "_" membuat projek.daftar tak pernah salah membacanya sebagai projek
    # (penelusurannya menuntut subfolder ber-.tugas.json; _avatar berisi .jpg).
    avatar_root: Path | None = None
    default_src: Path | None = None
    # Akar server tambahan yang boleh jadi SUMBER "Ambil dari folder di server"
    # (survei/impor/salin ke projek). Di luar ruang kerja & dataset bersama,
    # hanya path DI BAWAH salah satu akar ini yang diterima — jadi admin yang
    # menentukan folder server mana boleh dibaca ANNOTATE, tanpa membuka seluruh
    # disk. Dari ANNOTATE_IMPOR_ROOTS (dipisah ':'). Kosong = perilaku lama
    # (hanya ruang kerja & dataset bersama). Projek pribadi akun lain tetap
    # terlindung: ia di bawah uploads_root, diperiksa lebih dulu, bukan di sini.
    impor_roots: tuple[Path, ...] = ()
    max_upload_mb: int = 80
    # Arsip punya batas sendiri: satu ekspor Roboflow bisa lebih dari 1 GB,
    # sementara batas per-gambar sengaja tetap kecil supaya salah seret tidak
    # mengirim berkas raksasa.
    max_zip_mb: int = 4096
    # Video (diekstrak jadi frame) punya batas sendiri: satu klip bisa jauh
    # lebih besar dari satu gambar, tapi tak sebesar ekspor dataset penuh.
    max_video_mb: int = 5120
    # Perlindungan zip bomb: total isi setelah dibongkar dibatasi sekian kali
    # ukuran arsipnya. Ekspor dataset berisi JPEG yang sudah termampatkan,
    # jadi rasionya mendekati 1 — nilai 20 sudah sangat longgar.
    zip_ratio_max: int = 20
    zip_entries_max: int = 200_000
    anylabeling: str = "anylabeling"
    open_mode: str = "file"          # "file" | "dir"
    lock_labels: bool = False
    extra_labels: list[str] = field(default_factory=list)
    # Flag tingkat gambar yang SELALU ditawarkan di tiap gambar, padanan
    # `flags:` di anylabeling_config.yaml (label_widget.py:202-203). Tanpa
    # daftar tetap, nama flag harus diketik ulang persis di tiap gambar.
    flags: list[str] = field(default_factory=list)
    # Nama yang dipakai aplikasi ini menyebut dirinya: judul tab peramban dan
    # kepala halaman. Dev dan prod berjalan bersamaan di mesin yang sama, dan
    # dua tab yang judulnya sama persis adalah cara termudah mengetik di
    # jendela yang salah — karena itu dev menyebut dirinya "ANNOTATE-DEV".
    nama_app: str = "ANNOTATE"
    # Nama akun yang dimasuki otomatis TANPA password. Hanya berlaku untuk
    # permintaan dari mesin itu sendiri — lihat deps.sesi_otomatis.
    autologin: str = ""
    # Domain Google Workspace yang boleh masuk sendiri, mis. "higo.id".
    # Kosong berarti login Google mati. Email di LUAR domain itu hanya boleh
    # kalau sudah didaftarkan admin lewat halaman kelola akun.
    google_domain: str = ""
    # Boleh mendaftar sendiri lewat /daftar. Hasilnya SELALU akun yang
    # menunggu persetujuan admin, tidak pernah langsung bisa masuk.
    daftar_sendiri: bool = True
    # Kalau True, akun hasil pendaftaran mandiri LANGSUNG bisa masuk tanpa
    # menunggu persetujuan. Hanya pantas dinyalakan kalau portnya memang
    # dibatasi ke jaringan tepercaya — periksa `sudo ufw status verbose`,
    # dan pastikan bawaan incoming-nya deny.
    daftar_langsung: bool = False
    # Kalau True, pendaftaran mandiri DITUTUP kecuali lewat tautan undangan
    # bertoken yang sah. Dipakai saat aplikasi dibuka ke internet: siapa pun
    # boleh diundang, tapi tak seorang pun bisa membuat akun (bahkan yang cuma
    # "menunggu") tanpa undangan, jadi daftar tunggu tak terisi spam bot.
    # PENTING: daftar_sendiri HARUS tetap True agar alur undangan jalan --
    # yang diundang pun mendaftar lewat /daftar. Saklar ini yang menyaring,
    # bukan mematikan /daftar. Tautan "Daftar" publik di halaman masuk ikut
    # disembunyikan; undangan tetap lewat tautan token di email.
    daftar_hanya_undangan: bool = False
    # Scraper kata-kunci YouTube (projek video: kata kunci -> unduh massal lewat
    # yt-dlp). MATI secara bawaan — persis seperti daftar_langsung, dan karena
    # alasan yang sama: aplikasi ini ditutup dari internet (ufw membatasi port
    # masuk), tetapi scraper membuka lalu lintas KELUAR ke YouTube dalam jumlah
    # besar — tunduk pada rate-limit/ToS-nya, dan pantas dinyalakan hanya dengan
    # sengaja. Tempel-URL satuan dan unggah berkas tidak tersentuh saklar ini;
    # keduanya selalu boleh (lihat services/video_ingest.scraper_aktif).
    scraper: bool = False
    # ---- Kirim email lewat SMTP pihak ketiga (Brevo/SendGrid/dll) ----
    # Dipakai mengirim link undangan otomatis DAN pemberitahuan hasil training
    # (selesai/gagal) ke email pemilik projek. Kredensialnya (terutama smtp_pass)
    # TIDAK ditaruh di env/*.env yang terlacak git -- setel lewat variabel
    # lingkungan runtime di skrip start/systemd. smtp_host kosong = fitur MATI,
    # undangan jatuh ke "salin link" seperti biasa. smtp_from = alamat pengirim
    # yang sudah diverifikasi di layanannya (mis. aiot@higo.id).
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_pass: str = ""
    smtp_from: str = ""
    # ---- Claude sebagai sumber auto-label (deteksi dari teks) ----
    # Kunci KOSONG = fitur MATI, dan matinya menyeluruh: pilihannya tidak
    # muncul di antarmuka sama sekali, bukan muncul lalu gagal saat ditekan.
    # Itu aturan yang sama dengan model SAM yang tak didukung osam terpasang.
    #
    # Kuncinya TIDAK ditaruh di env/prod.env yang terlacak git. Tempatnya
    # env/rahasia.env (izin 600, tak terlacak), sama seperti smtp_pass.
    #
    # Yang dikerjakannya: menyebut nama kelas, lalu Claude membaca gambar dan
    # mengembalikan kotak beserta kelasnya. Kekuatannya MEMBACA TULISAN pada
    # kemasan (membedakan varian dan ukuran yang bentuknya mirip), bukan
    # ketelitian piksel; kotaknya kira-kira, jadi untuk projek poligon ia
    # dirapikan SAM seperti jalur GroundingDINO.
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5"
    # Sisi terpanjang gambar saat dikirim. Membatasi biaya token sekaligus
    # waktu unggah; 1024 sudah cukup untuk membaca tulisan pada kemasan.
    anthropic_sisi_maks: int = 1024
    # ---- Kaggle sebagai backend training CADANGAN (offload ke GPU gratis) ----
    # Satu server fisik ini hambatannya: training hanya bisa satu pada satu waktu
    # di GPU lokal. Backend Kaggle menambah lajur GPU di LUAR mesin ini — dataset
    # diunggah, kernel GPU dijalankan lewat API, bobotnya ditarik balik. Kuota
    # Kaggle ~30 jam GPU/minggu per akun dan satu run maksimal ~12 jam, jadi
    # training panjang disambung berbilah (leg) dan — kalau kuota satu akun
    # habis — dirotasi ke akun berikutnya di pool.
    #
    # Kredensial TIDAK PERNAH ditaruh di env/*.env (terlacak git). Dua cara:
    #   1. Pool banyak akun: ANNOTATE_KAGGLE_AKUN_FILE -> berkas JSON DI LUAR
    #      repo: [{"user": "...", "token_file": "/path/token"}, ...] (boleh juga
    #      "token" inline). Dipakai untuk rotasi akun saat kuota habis.
    #   2. Satu akun: ANNOTATE_KAGGLE_USER + ANNOTATE_KAGGLE_TOKEN_FILE.
    # Kosong semua = backend Kaggle mati; form training hanya menawarkan "PC ini".
    kaggle_akun_file: Path | None = None
    kaggle_user: str = ""
    kaggle_token_file: Path | None = None
    # Alamat publik tempat ANNOTATE bisa dijangkau dari LUAR mesin (mis.
    # "https://103.182.240.28"). Dipakai QR "unggah dari HP": di balik reverse
    # proxy, uvicorn cuma melihat http://127.0.0.1:PORT, jadi request.base_url
    # tak bisa dipakai menyusun tautan yang ponsel bisa buka. Kosong = jatuh ke
    # request.base_url (benar saat tanpa proxy, mis. dev di localhost).
    basis_publik: str = ""
    # ---- Backend training REMOTE lewat SSH (offload ke GPU mesin LAIN sendiri) ----
    # Selain GPU lokal ("PC ini") dan Kaggle, training bisa dijalankan di server
    # GPU milik sendiri lewat SSH + rsync: dataset versi dikirim ke sana, YOLO
    # jalan di GPU-nya, bobot ditarik balik. ANNOTATE tetap di mesin INI; yang
    # pindah hanya EKSEKUSI training. Kredensial TAK di repo -- host + kunci
    # disetel lewat env runtime (env/prod.env). Kosong = opsi "Server" mati.
    #   remote_ssh : "user@host" (mis. "clvision@103.182.240.30")
    #   remote_key : path kunci privat SSH (mis. "~/.ssh/annotate_remote")
    #   remote_py  : python di remote yang punya ultralytics (bawaan "python3")
    #   remote_py_rfdetr: python di remote (venv terpisah) yang punya rfdetr[train].
    #                     Kosong = server HANYA melayani YOLO; RF-DETR tak ditawarkan.
    #   remote_dir : folder kerja di remote (bawaan "~/annotate-train").
    #                Folder lama "~/higolab-train" di mesin remote tidak
    #                ikut berpindah; isinya cuma sisa kerja per-run yang
    #                memang dibuang, jadi ia boleh dihapus manual.
    #   remote_nama: label singkat di UI (mis. "clvision RTX 3060")
    remote_ssh: str = ""
    remote_key: str = ""
    remote_py: str = "python3"
    remote_py_rfdetr: str = ""
    remote_dir: str = "~/annotate-train"
    remote_nama: str = "Server GPU"

    @property
    def remote_siap(self) -> bool:
        """Backend server-SSH terkonfigurasi (host + kunci privat ada)."""
        return bool(self.remote_ssh.strip()) and bool(self.remote_key.strip()) \
            and Path(self.remote_key).expanduser().is_file()

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def max_zip_bytes(self) -> int:
        return self.max_zip_mb * 1024 * 1024

    @property
    def max_video_bytes(self) -> int:
        return self.max_video_mb * 1024 * 1024

    def batas_untuk(self, nama: str) -> tuple[int, str]:
        """Batas ukuran unggahan untuk sebuah nama berkas -> (byte, keterangan)."""
        sfx = Path(nama).suffix.lower()
        if sfx in ARSIP_EXT:
            return self.max_zip_bytes, f"{self.max_zip_mb} MB (arsip)"
        if sfx in VIDEO_EXT:
            return self.max_video_bytes, f"{self.max_video_mb} MB (video)"
        return self.max_upload_bytes, f"{self.max_upload_mb} MB"


def _read_labels(p: Path | None) -> list[str]:
    if not p or not p.exists():
        return []
    return [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Dibaca sekali per proses. lru_cache membuatnya aman dipakai sebagai
    dependency FastAPI tanpa membaca ulang berkas di setiap permintaan."""
    root = Path(__file__).resolve().parent.parent

    datasets_root = _path("DATASETS_ROOT")
    uploads_root = _path("UPLOADS_ROOT") or (
        datasets_root / "_unggahan" if datasets_root else Path.home() / "labelapp-unggahan")
    thumb_root = _path("THUMB_ROOT") or (
        Path(os.environ.get("TMPDIR", "/tmp")) / f"labelapp_{os.getpid()}")

    uploads_root.mkdir(parents=True, exist_ok=True)
    thumb_root.mkdir(parents=True, exist_ok=True)

    users_file = _path("USERS_FILE") or (root / "users.json")
    # Di bawah uploads_root (di luar folder aplikasi), BUKAN di sebelah
    # users_file yang ada di folder aplikasi — lihat medan avatar_root. Tidak
    # di-mkdir di sini (uploads_root sudah dibuat di atas); folder _avatar-nya
    # dibuat saat avatar pertama ditulis.
    avatar_root = _path("AVATAR_ROOT") or (uploads_root / "_avatar")

    return Settings(
        users_file=users_file,
        uploads_root=uploads_root,
        thumb_root=thumb_root,
        datasets_root=datasets_root,
        avatar_root=avatar_root,
        default_src=_path("DEFAULT_SRC"),
        impor_roots=_paths("IMPOR_ROOTS"),
        max_upload_mb=max(1, _int("MAX_UPLOAD_MB", 80)),
        max_video_mb=max(1, _int("MAX_VIDEO_MB", 5120)),
        max_zip_mb=max(1, _int("MAX_ZIP_MB", 4096)),
        anylabeling=_get("ANYLABELING") or "anylabeling",
        open_mode="dir" if _get("OPEN_MODE") == "dir" else "file",
        lock_labels=_bool("LOCK_LABELS"),
        extra_labels=_read_labels(_path("LABELS_FILE")),
        flags=_read_labels(_path("FLAGS_FILE")),
        nama_app=_get("NAMA") or "ANNOTATE",
        autologin=_get("DEV_AUTOLOGIN"),
        google_domain=_get("GOOGLE_DOMAIN"),
        daftar_sendiri=_bool("DAFTAR_SENDIRI", True),
        daftar_langsung=_bool("DAFTAR_LANGSUNG", False),
        daftar_hanya_undangan=_bool("DAFTAR_HANYA_UNDANGAN", False),
        scraper=_bool("SCRAPER", False),
        smtp_host=_get("SMTP_HOST"),
        smtp_port=_int("SMTP_PORT", 587),
        smtp_user=_get("SMTP_USER"),
        smtp_pass=_get("SMTP_PASS"),
        smtp_from=_get("SMTP_FROM"),
        anthropic_api_key=_get("ANTHROPIC_API_KEY"),
        anthropic_model=_get("ANTHROPIC_MODEL") or "claude-sonnet-5",
        anthropic_sisi_maks=_int("ANTHROPIC_SISI_MAKS", 1024),
        kaggle_akun_file=_path("KAGGLE_AKUN_FILE"),
        kaggle_user=_get("KAGGLE_USER"),
        kaggle_token_file=_path("KAGGLE_TOKEN_FILE"),
        basis_publik=_get("BASIS_PUBLIK"),
        remote_ssh=_get("REMOTE_SSH"),
        remote_key=_get("REMOTE_KEY"),
        remote_py=_get("REMOTE_PY") or "python3",
        remote_py_rfdetr=_get("REMOTE_PY_RFDETR"),
        remote_dir=_get("REMOTE_DIR") or "~/annotate-train",
        remote_nama=_get("REMOTE_NAMA") or "Server GPU",
    )
