"""
Rute projek VIDEO: memotong video sumber menjadi klip.

Sama seperti router lain, berkas ini TIDAK memuat logika — ia menerjemahkan
HTTP saja. Yang memutuskan ada di services/klip.py (potong, resep, deteksi
ffmpeg). Unggah video sendiri tetap lewat PUT /upload di routers/uploads.py;
video projek VIDEO mendarat utuh di `_sumber/`, dan rute di sini yang kemudian
memotongnya.

Langkah 2 sengaja minimal: UI ingest penuh (dialog resep, filter objek,
kemajuan beruntun) menyusul di Langkah berikutnya. Yang dijaga sekarang: izin
(boleh_unggah) + jenis projek (video) + prasyarat ffmpeg (siap_video).
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import time
import threading
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import (FileResponse, HTMLResponse, RedirectResponse,
                               Response)

from ..config import (ARSIP_EXT, KLIP, KLIP_BURUK, KLIP_DITOLAK, SUMBER_VIDEO,
                      VIDEO_EXT, Settings, get_settings)
from ..deps import bodi_json, current_session, current_session_api
from ..security import is_admin, load_users, safe_relpath, safe_slug
from ..services import (arsip, eval_aksi, export, impor_aksi, klip,
                        klip_filter, klip_olah, klip_scan, klip_tag, latih_aksi,
                        projek, tugas, versi, video_ingest)
from ..session import Session
from ..templating import templates
from .. import i18n

log = logging.getLogger("labelapp.video")


def _apakah_admin(sess: Session, settings: Settings) -> bool:
    return is_admin(load_users(settings.users_file), sess.user)

router = APIRouter(tags=["video"])

# Tipe MIME per ekstensi klip, supaya elemen <video> tahu codec yang disajikan.
# Tanpa Content-Type yang benar, sebagian peramban menolak memutarnya.
KLIP_MIME = {".mp4": "video/mp4", ".webm": "video/webm",
             ".mkv": "video/x-matroska", ".mov": "video/quicktime",
             ".avi": "video/x-msvideo", ".m4v": "video/x-m4v"}

# Ubin klip yang digambar di halaman /aksi/bagi. Lebih kecil dari gambar (400):
# tiap ubin klip memicu satu poster ffmpeg (bukan resize gambar murah), jadi
# membatasi ledakan permintaannya. Yang di luar batas tetap ikut dibagi — slider
# memakai n_belum penuh, bukan jumlah ubin (sama seperti halaman gambar).
MAKS_UBIN_KLIP = 240


def _projek_video(sess: Session, settings: Settings, ds: str):
    """(folder, pesan_error). Gerbang izin + jenis untuk operasi klip.

    Memakai ulang RBAC apa adanya (projek.temukan + tugas.boleh_unggah), sama
    seperti _folder_unggah di routers/uploads.py — yang BUKAN anggota tak
    teratasi temukan sama sekali (None), yang Labeler teratasi tapi gagal
    boleh_unggah. Potong klip menulis media baru, jadi haknya sama dengan
    mengunggah: pemilik atau Editor.
    """
    d = projek.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return None, i18n.T("projek tidak ada atau akun ini bukan anggotanya")
    tdata = tugas.baca_projek(d, settings.uploads_root)
    if not tugas.boleh_unggah(tdata, sess.user):
        return None, i18n.T("tidak berhak mengubah media di projek ini")
    if projek.jenis_projek(d) != "video":
        return None, i18n.T("pemotongan klip hanya untuk projek video")
    return d, ""


@router.post("/api/video/potong")
async def potong(request: Request, ds: str = "", name: str = "",
                 batch: str = "",
                 sess: Session = Depends(current_session_api),
                 settings: Settings = Depends(get_settings)):
    """
    Potong satu video di `_sumber/` menjadi klip di `klip/<batch>/`.

    Resep ingest (fps/slowmo/potong/ukuran/letterbox) dikirim sebagai bodi JSON
    (lihat klip.RESEP_BAWAAN); bodi kosong memakai bawaan. Video sumbernya
    TIDAK dibuang — asetnya memang videonya (rencana G#6).
    """
    siap, alasan = klip.siap_video()
    if not siap:
        return {"ok": False, "error": alasan}

    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}

    # `name` adalah berkas DI DALAM _sumber/. Disterilkan dengan aturan yang
    # sama dengan unggahan, lalu dicari di _sumber/ — bukan di akar projek.
    fn = safe_relpath(name, video=True)
    if not fn or Path(fn).suffix.lower() not in VIDEO_EXT:
        return {"ok": False, "error": i18n.T("yang diminta bukan berkas video")}
    vp = d / SUMBER_VIDEO / Path(fn).name
    if not vp.is_file():
        return {"ok": False, "error": i18n.T("videonya tidak ada di _sumber/")}

    resep = klip.resep_sah(await bodi_json(request))
    nama_batch = safe_slug(batch) or vp.stem

    try:
        hasil = await asyncio.to_thread(
            klip.potong, vp, d, resep, nama_batch=nama_batch, srcid=vp.stem)
    except klip.KlipTolak as e:
        return {"ok": False, "error": str(e)[:160]}
    except Exception as e:                        # noqa: BLE001
        return {"ok": False, "error": i18n.T(
            "gagal memotong: %(a1)s",
            a1=f'{str(e)[:90]}')}

    return {"ok": True, **hasil}


@router.post("/api/video/filter")
async def filter_objek(request: Request, ds: str = "", batch: str = "",
                       pratinjau: bool = True,
                       sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """
    Saring klip `klip/<batch>/` menurut kehadiran OBJEK sasaran (rencana C.3).

    Konfig filter (metode/model/kelas/conf/min_frame/setiap/hsv — lihat
    klip_filter.KONFIG_BAWAAN) dikirim sebagai bodi JSON; bodi kosong memakai
    bawaan (metode "warna", bola oranye). `pratinjau=true` (bawaan) = DRY-RUN:
    hanya menghitung berapa yang lolos, TAK memindah apa pun. `pratinjau=false`
    = TERAPKAN: klip yang ditolak dipindah ke klip/_ditolak/<batch>/ (dipulihkan,
    tak dihapus) dan laporan ditulis ke klip/<batch>/.filter.json.

    Kerja berat (baca frame, inferensi) dilempar ke thread lewat to_thread
    supaya event loop tak membeku. siap_filter diperiksa dulu: metode "yolo"
    tanpa ultralytics/model menjawab pesan jelas, bukan jatuh senyap.
    """
    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}

    konfig = klip_filter.konfig_sah(await bodi_json(request))
    siap, alasan = klip_filter.siap_filter(konfig["metode"], konfig.get("model"))
    if not siap:
        return {"ok": False, "error": alasan}

    try:
        if pratinjau:
            hasil = await asyncio.to_thread(
                klip_filter.pratinjau, d, batch, konfig)
        else:
            hasil = await asyncio.to_thread(
                klip_filter.terapkan, d, batch, konfig)
    except klip_filter.FilterTolak as e:
        return {"ok": False, "error": str(e)[:160]}
    except Exception as e:                        # noqa: BLE001
        return {"ok": False, "error": i18n.T(
            "gagal menyaring: %(a1)s",
            a1=f'{str(e)[:90]}')}

    return hasil


def _kunci_scrape(user: str, ds: str) -> str:
    """Kunci kemajuan scrape, diturunkan dari user+ds — BUKAN dikirim peramban,
    supaya satu sesi tak bisa mengintip kemajuan sesi lain dengan menebak kunci."""
    return f"scrape:{user}:{ds}"


@router.post("/api/video/url")
async def ingest_url(ds: str = "", url: str = "",
                     sess: Session = Depends(current_session_api),
                     settings: Settings = Depends(get_settings)):
    """
    Unduh satu video YouTube ke `_sumber/` projek (tempel-URL, rencana C.1b).

    Selalu tersedia selama siap_ingest() (yt-dlp + ffmpeg ada) — tak tunduk pada
    saklar scraper. Host diverifikasi di services (anti-SSRF). Videonya TIDAK
    dipotong di sini; pemotongan terpisah lewat /api/video/potong.
    """
    siap, alasan = video_ingest.siap_ingest()
    if not siap:
        return {"ok": False, "error": alasan}

    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}

    dest = d / SUMBER_VIDEO
    try:
        hasil = await asyncio.to_thread(video_ingest.dari_url, url, dest)
    except Exception as e:                        # noqa: BLE001
        return {"ok": False, "error": i18n.T(
            "gagal mengunduh: %(a1)s",
            a1=f'{str(e)[:90]}')}
    return hasil


@router.post("/api/video/scrape")
async def ingest_scrape(ds: str = "", query: str = "", maks: int = 10,
                        sess: Session = Depends(current_session_api),
                        settings: Settings = Depends(get_settings)):
    """
    Scrape kata kunci YouTube -> unduh massal ke `_sumber/` (rencana C.1c).

    DIGERBANG saklar scraper (ANNOTATE_SCRAPER, MATI bawaan — lihat MEMORY
    "label-apps tertutup dari internet"): kalau mati, menjawab pesan jelas
    "scraper dimatikan", bukan diam-diam tak melakukan apa-apa. Kalau nyala,
    berjalan di THREAD LATAR (unduh banyak video memakan menit; menahannya di
    event loop membekukan seluruh server) dengan kemajuan yang di-poll lewat
    GET /api/video/kemajuan.
    """
    if not video_ingest.scraper_aktif(settings):
        return {"ok": False, "error": (
            i18n.T(
                "scraper dimatikan di server ini — nyalakan dengan ANNOTATE_SCRAPER=1 "
                "kalau unduh massal dari YouTube memang diinginkan (tempel-URL satuan "
                "dan unggah berkas tetap bisa)"))}
    siap, alasan = video_ingest.siap_ingest()
    if not siap:
        return {"ok": False, "error": alasan}

    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}

    q = " ".join((query or "").split())
    if not q:
        return {"ok": False, "error": i18n.T("kata kunci masih kosong")}
    maks = video_ingest.sah_maks(maks)
    dest = d / SUMBER_VIDEO
    kunci = _kunci_scrape(sess.user, ds)

    projek.bersihkan_maju(kunci)
    projek.catat_maju(kunci, tahap="mulai", persen=0.0)

    def _kerja() -> None:
        try:
            hasil = video_ingest.scrape(
                q, maks, dest,
                maju=lambda info: projek.catat_maju(kunci, **info))
            projek.catat_maju(kunci, tahap="selesai", persen=1.0,
                              **{k: v for k, v in hasil.items() if k != "ok"})
        except Exception as e:                    # noqa: BLE001
            projek.catat_maju(kunci, tahap="gagal", error=str(e)[:120])

    threading.Thread(target=_kerja, daemon=True).start()
    return {"ok": True, "mulai": True, "maks": maks}


@router.get("/api/video/kemajuan")
async def ingest_kemajuan(ds: str = "",
                          sess: Session = Depends(current_session_api),
                          settings: Settings = Depends(get_settings)):
    """Kemajuan scrape yang sedang berjalan untuk projek ini (polling).

    Kuncinya diturunkan dari user+ds di server, jadi satu akun hanya bisa
    menengok kemajuan scrape-nya sendiri."""
    return {"ok": True, **projek.kemajuan(_kunci_scrape(sess.user, ds))}


@router.get("/api/video/siap")
async def video_siap(ds: str = "",
                     sess: Session = Depends(current_session_api),
                     settings: Settings = Depends(get_settings)):
    """Kesiapan alat ingest/potong/filter di server ini, supaya UI bisa
    mematikan kontrol dengan alasan jelas alih-alih gagal saat ditekan.
    Gerbang: anggota yang boleh mengubah media (boleh_unggah)."""
    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    sv, sv_a = klip.siap_video()
    si, si_a = video_ingest.siap_ingest()
    fw, fw_a = klip_filter.siap_filter("warna")
    fy, fy_a = klip_filter.siap_filter("yolo")
    return {"ok": True, "siap": {
        "potong": {"ok": sv, "alasan": sv_a},
        "ingest": {"ok": si, "alasan": si_a},
        "scraper": video_ingest.scraper_aktif(settings),
        "filter_warna": {"ok": fw, "alasan": fw_a},
        "filter_yolo": {"ok": fy, "alasan": fy_a},
    }}


@router.get("/api/video/sumber")
async def video_sumber(ds: str = "",
                       sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """Daftar video sumber di `_sumber/` yang bisa dipotong jadi klip."""
    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    from ..config import SUMBER_VIDEO, VIDEO_EXT
    sdir = d / SUMBER_VIDEO
    out = []
    if sdir.is_dir():
        for p in sorted(sdir.iterdir()):
            if p.is_file() and p.suffix.lower() in VIDEO_EXT:
                try:
                    mb = round(p.stat().st_size / 1048576, 1)
                except OSError:
                    mb = 0
                out.append({"nama": p.name, "mb": mb})
    return {"ok": True, "sumber": out}


# ============================================================
# LANGKAH 6 — PELABELAN KLIP (classifier aksi)
# ============================================================
#
# Klip adalah "gambar"-nya projek video: unitnya kerja, kuncinya nama relatif
# (klip/<batch>/<file>), dan RBAC + kurasi dataset dipakai ulang APA ADANYA
# lewat kunci itu (tugas.boleh_labeli/di_dataset/masukkan). Tidak ada kode RBAC
# baru di sini — hanya terjemahan HTTP, sama seperti router lain.


def _projek_aksi(sess: Session, settings: Settings, ds: str, *,
                 api: bool = True):
    """(folder, data_tugas, pesan_error) untuk operasi pelabelan klip.

    Gerbang BACA, bukan unggah: pelabel berhak melihat & melabeli klip walau
    tak berhak mengunggah, jadi di sini cukup boleh_lihat (RBAC dipakai ulang).
    Yang BUKAN anggota tak teratasi temukan sama sekali (None), persis seperti
    rute gambar. Hak MENULIS label satu klip dicek terpisah per-klip lewat
    tugas.boleh_labeli — karena labeler spesifik berhak atas sebagian klip saja.

    Projek WAJIB video + classifier aksi aktif: tanpa itu tak ada daftar kelas
    untuk melabeli, dan halaman/rutenya tak punya arti.
    """
    d = projek.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return None, None, i18n.T("projek tidak ada atau akun ini bukan anggotanya")
    tdata = tugas.baca_projek(d, settings.uploads_root)
    if not tugas.boleh_lihat(tdata, sess.user):
        return None, None, i18n.T("bukan anggota projek ini")
    if projek.jenis_projek(d) != "video" or not tugas.aksi_aktif(tdata):
        return None, None, i18n.T("projek ini bukan classifier aksi video")
    return d, tdata, ""


def _batch_klip(d, rel: str) -> str:
    """Batch sebuah klip = folder tepat di bawah klip/ (otoritatif dari tata
    letak), dengan .klip.json sebagai cadangan — persis cara klip_scan.pindai.

    Dipakai scope labeler spesifik (tugas.boleh_labeli): tanpa batch yang benar,
    pengecekannya jatuh ke penugasan papan saja dan menolak yang seharusnya boleh.
    """
    from pathlib import Path as _P

    bagian = _P(rel).parts
    if len(bagian) >= 3 and bagian[0] == KLIP:
        return bagian[1]
    return klip_tag.untuk(d, rel).get("batch", "")


def _resolve_klip(d, name: str):
    """(Path|None, pesan_error): selesaikan `name` ke berkas klip DI DALAM
    klip/ projek, dengan aman.

    Setidaknya seketat penyajian gambar: `..`, path absolut, dan apa pun yang
    keluar dari klip/ ditolak lewat resolve()+relative_to. Folder internal
    (_ditolak hasil filter, _bad klip cacat) dan berkas bertitik ditolak juga —
    bawaannya HANYA klip hidup yang disajikan/dilabeli, bukan yang sudah dibuang.
    """
    from pathlib import Path as _P

    rel = (name or "").strip().lstrip("/")
    if not rel:
        return None, i18n.T("klip tidak disebut")
    base = (_P(d) / KLIP).resolve()
    try:
        target = (_P(d) / rel).resolve()
        sisa = target.relative_to(base)
    except (ValueError, OSError):
        return None, i18n.T("klip di luar folder klip projek")
    if any(p.startswith(".") or p in (KLIP_DITOLAK, KLIP_BURUK)
           for p in sisa.parts):
        return None, i18n.T("klip itu tidak tersedia untuk dilabeli")
    if target.suffix.lower() not in VIDEO_EXT:
        return None, i18n.T("yang diminta bukan berkas klip")
    if not target.is_file():
        return None, i18n.T("klipnya tidak ada di projek ini")
    return target, ""


def _range_klip(request: Request, path) -> Response:
    """Sajikan berkas klip dengan dukungan HTTP Range (206) untuk <video>.

    Elemen <video> meminta potongan byte (Range) untuk menyeek/scrub; tanpa 206
    + Content-Range yang benar, bilah geser videonya tak berfungsi dan sebagian
    peramban menolak memutar sama sekali. Permintaan tanpa Range dijawab 200
    tetapi tetap mengiklankan Accept-Ranges supaya peramban tahu seek didukung.
    """
    size = path.stat().st_size
    ctype = KLIP_MIME.get(path.suffix.lower(), "application/octet-stream")
    dasar = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=300"}
    rng = (request.headers.get("range") or "").strip().lower()
    if rng.startswith("bytes="):
        spec = rng.split("=", 1)[1].split(",")[0].strip()
        awal, _, akhir = spec.partition("-")
        try:
            if awal == "":
                # bentuk suffix "bytes=-N": N byte terakhir.
                n = int(akhir)
                start, end = max(0, size - n), size - 1
            else:
                start = int(awal)
                end = int(akhir) if akhir else size - 1
        except ValueError:
            return Response(status_code=416,
                            headers={"Content-Range": f"bytes */{size}"})
        if start >= size or start > end:
            return Response(status_code=416,
                            headers={"Content-Range": f"bytes */{size}"})
        end = min(end, size - 1)
        panjang = end - start + 1
        with open(path, "rb") as f:
            f.seek(start)
            potongan = f.read(panjang)
        return Response(potongan, status_code=206, media_type=ctype,
                        headers={**dasar,
                                 "Content-Range": f"bytes {start}-{end}/{size}",
                                 "Content-Length": str(panjang)})
    return Response(path.read_bytes(), media_type=ctype, headers=dasar)


def _subset_pelabel(d, data: dict, user: str, pindai: dict, *,
                    job: str = "") -> list[dict]:
    """Klip TERURUT yang `user` BOLEH labeli — subset yang dirender halaman aksi.

    RBAC dipakai ulang apa adanya: owner/editor/labeler-menyeluruh dapat semua,
    labeler-spesifik hanya batch dalam scope-nya ATAU klip yang ditugaskan ke
    dia lewat papan (tugas.boleh_labeli dengan kunci klip + batch). `job`
    (opsional) mempersempit ke klip penugasan itu — padanan gambar_konteks_job
    untuk klip, hanya tanpa severity (klip "berlabel" = labelnya tak kosong).
    """
    items = pindai["items"]
    if job:
        j = (data.get("tugas") or {}).get(job)
        punya = set(j.get("gambar") or []) if j else set()
        items = [it for it in items if it["rel"] in punya]
    keluar = []
    for it in items:
        rel, batch = it["rel"], it["batch"]
        if not tugas.boleh_labeli(data, user, rel, batch):
            continue
        keluar.append({"rel": rel, "label": it["label"], "batch": batch,
                       "srcid": it["srcid"], "crop": it.get("crop"),
                       "oleh": it.get("oleh") or "",
                       "pada": it.get("pada") or 0,
                       "di_dataset": tugas.sudah_dimasukkan(data, rel)})
    return keluar


def _versi_aksi(d) -> list[dict]:
    """Versi klip AKSI yang sudah dibangun (hasil.jenis == 'aksi'), untuk daftar
    unduhan di halaman aksi.

    versi.daftar sudah membuang peta/gambar yang bisa puluhan ribu baris; di sini
    tinggal menyaring ke versi aksi saja (versi GAMBAR hidup di .versi/ yang sama
    tapi ber-hasil berbeda) dan hanya membawa medan yang dipakai UI."""
    out = []
    for v in versi.daftar(d):
        if (v.get("hasil") or {}).get("jenis") != "aksi":
            continue
        out.append({"nomor": v.get("nomor"), "n": v.get("n", 0),
                    "kelas": v.get("kelas", 0), "jumlah": v.get("jumlah") or {}})
    return out


def _nama_klip(rel: str) -> str:
    """Nama berkas klip (segmen terakhir rel), untuk pencarian & urut nama."""
    return rel.rsplit("/", 1)[-1]


def _keterangan_aksi(d, data: dict, user: str, pindai: dict, *, job: str = "",
                     saring: str = "semua", dsf: str = "semua",
                     fkelas: str = "", fbatch: str = "", q: str = "",
                     urut: str = "nama", hal: int = 1, per: int = 60,
                     fokus: str = "") -> dict:
    """Bahan render halaman/skrip aksi, DIPAGINASI & disaring DI SERVER.

    Dulu seluruh subset klip ditanam di halaman (dan dikirim utuh tiap
    /keterangan) lalu peramban yang menyaring+memaginasi — untuk projek klip
    besar itu menanam ribuan baris di tiap muat ([[halaman-besar-wajib-paginasi]]).
    Kini penyaringan (status label / status dataset / kelas) dan paginasi
    dilakukan di sini; peramban cuma menerima SATU halaman. Angka ringkas
    (n_total/label/dataset) & hitung-kelas dihitung atas SELURUH subset supaya
    tetap benar di halaman berapa pun — sama polanya dengan job gambar."""
    ak = data.get("aksi") or {}
    subset = _subset_pelabel(d, data, user, pindai, job=job)
    n_total = len(subset)
    n_label = sum(1 for c in subset if c["label"])
    n_dataset = sum(1 for c in subset if c["di_dataset"])

    saring = saring if saring in ("semua", "belum", "sudah") else "semua"
    dsf = dsf if dsf in ("semua", "di", "belum") else "semua"
    # Lingkup dataset dikenakan LEBIH DULU, sendirian, supaya isinya bisa
    # dihitung per keadaan label. Angka itulah yang membuat saringan keadaan
    # jujur: di lingkup "Di dataset" jumlah "Belum dilabeli" hampir selalu nol,
    # sebab klip tanpa label memang ditolak masuk dataset, dan saringan yang
    # tak bisa membelah apa pun tak usah ditawarkan sama sekali. Nolnya tetap
    # dihitung dan bukan diandaikan: label klip yang sudah masuk dataset MASIH
    # bisa dikosongkan dari labelernya, dan justru itu keadaan rusak yang
    # paling perlu ketemu.
    lingkup = subset
    if dsf == "di":
        lingkup = [c for c in lingkup if c["di_dataset"]]
    elif dsf == "belum":
        lingkup = [c for c in lingkup if not c["di_dataset"]]
    n_lingkup = len(lingkup)
    n_lingkup_sudah = sum(1 for c in lingkup if c["label"])
    n_lingkup_belum = n_lingkup - n_lingkup_sudah

    tampil = lingkup
    if saring == "belum":
        tampil = [c for c in tampil if not c["label"]]
    elif saring == "sudah":
        tampil = [c for c in tampil if c["label"]]
    # Cari nama berkas: substring, tak peka huruf besar/kecil. Dikenakan sebelum
    # hitung-kelas/batch supaya angka dropdown mengikuti hasil pencarian.
    q = (q or "").strip().lower()
    if q:
        tampil = [c for c in tampil if q in _nama_klip(c["rel"]).lower()]
    # Hitung-kelas & hitung-batch untuk dropdown dihitung SETELAH saring+dsf+cari
    # tapi SEBELUM filter kelas/batch: opsinya mencerminkan konteks kini dan tak
    # menyusut hanya karena satu nilai dipilih.
    kelas_hitung: dict[str, int] = {}
    batch_hitung: dict[str, int] = {}
    for c in tampil:
        if c["label"]:
            kelas_hitung[c["label"]] = kelas_hitung.get(c["label"], 0) + 1
        b = c.get("batch") or ""
        if b:
            batch_hitung[b] = batch_hitung.get(b, 0) + 1
    if fkelas:
        tampil = [c for c in tampil if c["label"] == fkelas]
    if fbatch:
        tampil = [c for c in tampil if (c.get("batch") or "") == fbatch]

    # Urut: nama A→Z (bawaan, subset sudah terurut rel), nama Z→A, atau per batch
    # lalu nama. Klip tak punya mtime murah, jadi urut berbasis nama/batch saja.
    urut = urut if urut in ("nama", "nama-balik", "batch") else "nama"
    if urut == "nama-balik":
        tampil = sorted(tampil, key=lambda c: _nama_klip(c["rel"]).lower(), reverse=True)
    elif urut == "batch":
        tampil = sorted(tampil, key=lambda c: ((c.get("batch") or "").lower(),
                                               _nama_klip(c["rel"]).lower()))

    n_tampil = len(tampil)
    per = max(6, min(int(per or 60), 200))
    n_hal = max(1, -(-n_tampil // per))
    # `fokus` = kunci klip yang HARUS ikut terkirim. Halaman labeler dibuka dari
    # satu klip tertentu, dan klip itu bisa duduk di halaman berapa pun dalam
    # subset yang sedang disaring. Tanpa ini pemanggil harus menebak halamannya
    # atau menarik seluruh subset, dan subset klip bisa belasan ribu
    # ([[halaman-besar-wajib-paginasi]]).
    fokus_i = -1
    if fokus:
        for i, c in enumerate(tampil):
            if c["rel"] == fokus:
                fokus_i = i
                break
    if fokus_i >= 0:
        hal = fokus_i // per + 1
    else:
        hal = min(max(int(hal or 1), 1), n_hal)
    mulai = (hal - 1) * per
    return {
        "kelas": list(ak.get("kelas") or []),
        "warna": list(ak.get("warna") or []),
        "negatif": ak.get("negatif") or "",
        "klips": tampil[mulai:mulai + per],
        "n_total": n_total,
        "n_label": n_label,
        "n_dataset": n_dataset,
        "n_tampil": n_tampil,
        # Isi LINGKUP yang sedang berlaku, dipilah per keadaan label. Dipakai
        # bilah saringan untuk menyebut angkanya di tombol, sepola dropdown
        # keadaan di kisi gambar, dan untuk menyembunyikan saringan keadaan
        # ketika ia tak bisa membelah apa pun.
        "n_lingkup": n_lingkup,
        "n_lingkup_sudah": n_lingkup_sudah,
        "n_lingkup_belum": n_lingkup_belum,
        "mulai": mulai,
        "hal": hal, "n_hal": n_hal, "per": per,
        "kelas_hitung": dict(sorted(kelas_hitung.items())),
        "batch_hitung": dict(sorted(batch_hitung.items())),
        "saring": saring, "dsf": dsf, "fkelas": fkelas, "fbatch": fbatch,
        "q": q, "urut": urut,
        # Letak klip yang diminta: indeks MUTLAK dalam subset tersaring (bukan
        # dalam halaman), -1 kalau ia tak ada di subset itu.
        "fokus": fokus, "fokus_i": fokus_i,
        "boleh_kelola": tugas.boleh_kelola(data, user),
    }


@router.get("/aksi", response_class=HTMLResponse)
async def halaman_aksi(request: Request, ds: str = "", job: str = "",
                       saring: str = "semua", batch: str = "",
                       dsf: str = "",
                       sess: Session = Depends(current_session),
                       settings: Settings = Depends(get_settings)):
    """
    Halaman pelabelan klip: pemutar <video> + tombol kelas berpintasan angka.

    Pengganti web multi-user dari review_reclassify_v4 (tkinter): putar klip,
    tekan angka kelas / Skip / Hapus-label / Ulang, panah kiri-kanan menyusuri
    subset penugasan ini. Resumable (label tiap klip tampil), aman banyak orang
    (izin dicek per-klip di rute tulis). Klip yang BOLEH dilabeli pemakai ini
    yang dirender (owner/editor/labeler-menyeluruh: semua; labeler-spesifik:
    batch-nya), persis subset yang diizinkan boleh_labeli.
    """
    d = projek.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return RedirectResponse("/pilih", status_code=303)
    tdata = tugas.baca_projek(d, settings.uploads_root)
    # Projek GAMBAR yang nyasar ke sini -> papan anotasi gambar. Tapi projek
    # VIDEO tetap dirender di sini WALAU kelas aksinya belum diset: justru di
    # halaman inilah pemilik menyetel kelasnya (editor "Setel kelas aksi"), dan
    # pelabel melihat pesan menunggu. Dulu video tanpa kelas ikut dialihkan ke
    # /anotasi, sehingga pemilik tak pernah punya tempat mendefinisikan kelas.
    if projek.jenis_projek(d) != "video":
        return RedirectResponse(f"/anotasi?ds={ds}", status_code=303)
    # Projek dibuka di sesi ini supaya sidebar & pencabutan hak selaras dengan
    # halaman lain. Projek video tak punya gambar jadi pemindaiannya nyaris nol.
    if str(sess.src or "") != str(d):
        await asyncio.to_thread(sess.load, d)

    pr = await asyncio.to_thread(projek.konteks, d, settings.uploads_root,
                                 sess.user)
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    # `batch` menyemai saringan unggahan dari URL. Tanpa ini kisi hanya bisa
    # disaring lewat dropdown-nya sendiri, sehingga papan tak punya cara
    # membuka SATU unggahan -- padanan "Labeli sendiri" di papan gambar, yang
    # menautkan ke kisinya dengan bt=<batch>.
    # Lingkup dataset BAWAAN ikut peran halamannya, persis kisi gambar yang
    # membuka tab Dataset pada dsf="di". Tab Dataset dibuka untuk melihat ISI
    # dataset: membukanya pada "Semua" berarti jawaban atas pertanyaan yang tak
    # pernah diajukan, dan angka di kartunya bercampur dengan klip yang justru
    # belum masuk. Dibuka DARI papan (job/batch) halaman ini sedang jadi
    # permukaan pelabelan, dan di sana yang dicari justru yang belum masuk,
    # jadi lingkupnya tetap "Semua". URL yang menyebut dsf sendiri selalu
    # menang atas keduanya.
    dsf0 = "semua" if (job or batch) else "di"
    dsf = dsf if dsf in ("semua", "di", "belum") else dsf0
    awal = {"ds": pr["ds"], "job": job, "batch": batch, "dsf0": dsf0,
            # saring/fbatch IKUT ke muatan pertama, bukan cuma ke muatan
            # berikutnya lewat JS: tanpa itu halaman terbuka memperlihatkan
            # SELURUH projek sekejap (di 11 ribu klip bukan sekejap), lalu
            # berganti sendiri -- dan bilah saringnya sudah menyatakan
            # tersaring sejak awal, jadi yang terbaca berbohong.
            **_keterangan_aksi(d, tdata, sess.user, pindai, job=job, hal=1,
                               saring=saring if saring in ("semua", "belum", "sudah")
                               else "semua",
                               dsf=dsf,
                               fbatch=batch),
            # SESUDAH sebaran: _keterangan_aksi membawa "saring" bawaannya
            # sendiri, dan kalau ditaruh lebih dulu nilainya ditimpa diam-diam
            # -- kisi menyaring "semua" walau URL-nya meminta "belum".
            "saring": saring if saring in ("semua", "belum", "sudah") else "semua",
            "dsf": dsf,
            "versi": await asyncio.to_thread(_versi_aksi, d)}
    return templates.TemplateResponse(request, "aksi.html", {
        "sess": sess, "pr": pr,
        "aktif": "anotasi" if (job or batch) else "dataset",
        "awal": awal,
        "saring": saring if saring in ("semua", "belum", "sudah") else "semua",
        "boleh_kelola": tugas.boleh_kelola(tdata, sess.user),
        "boleh_bagi": tugas.boleh_bagi(tdata, sess.user),
        # Latih model: pemilik/Editor (boleh_unggah), sama dengan membangun versi.
        "boleh_latih": tugas.boleh_unggah(tdata, sess.user),
        # Impor dari path server HANYA admin (membaca path server bebas; prod
        # terbuka ke jaringan, jadi bukan hak yang diberikan ke sembarang Editor).
        "admin": _apakah_admin(sess, settings),
    })


@router.get("/aksi/labeli", response_class=HTMLResponse)
async def halaman_aksi_labeli(request: Request, ds: str = "", klip: str = "",
                              job: str = "", saring: str = "semua",
                              dsf: str = "semua", kelas: str = "",
                              batch: str = "", q: str = "", urut: str = "nama",
                              sess: Session = Depends(current_session),
                              settings: Settings = Depends(get_settings)):
    """
    HALAMAN pelabelan satu klip. Padanan /label (kanvas gambar), untuk klip.

    Dulu pelabelan klip hidup sebagai overlay di atas kisi: pemutarnya kecil,
    terkurung di tengah kisi yang masih terlihat separuh di belakangnya, dan
    tak punya alamat sendiri. Projek gambar tak pernah bekerja begitu, dan
    orang yang berpindah dari sana membacanya sebagai "video dipaksa jadi
    popup". Halaman ini memindahkan SELURUH fungsi overlay itu apa adanya
    (putar berulang, tombol kelas berpintasan angka, maju otomatis sesudah
    melabeli, prev/next yang menembus batas halaman, hapus label) ke permukaan
    yang bentuknya sama dengan labeler gambar.

    Saringan ikut lewat URL supaya prev/next menyusuri SUBSET YANG SAMA dengan
    kisi yang ditinggalkan: membuka klip dari kisi "Belum dilabeli" lalu
    menekan Berikutnya harus sampai di klip berikutnya yang belum dilabeli,
    bukan di klip berikutnya menurut nama.
    """
    d = projek.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return RedirectResponse("/pilih", status_code=303)
    tdata = tugas.baca_projek(d, settings.uploads_root)
    if projek.jenis_projek(d) != "video":
        return RedirectResponse(f"/anotasi?ds={ds}", status_code=303)
    if str(sess.src or "") != str(d):
        await asyncio.to_thread(sess.load, d)

    pr = await asyncio.to_thread(projek.konteks, d, settings.uploads_root,
                                 sess.user)
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    ket = _keterangan_aksi(
        d, tdata, sess.user, pindai, job=job,
        saring=saring if saring in ("semua", "belum", "sudah") else "semua",
        dsf=dsf if dsf in ("semua", "di", "belum") else "semua",
        fkelas=kelas, fbatch=batch, q=q, urut=urut, per=60, fokus=klip)
    # Klip yang diminta tak ada di subset ini: bisa karena baru saja dilabeli
    # orang lain sehingga keluar dari saringan "Belum dilabeli", bisa karena
    # ia memang bukan jatah pemakai ini. Dikembalikan ke kisinya, bukan
    # dirender kosong: halaman labeler tanpa klip tak bisa diperbuat apa-apa.
    if ket["fokus_i"] < 0:
        return RedirectResponse(_kisi_url(pr["ds"], job, saring, dsf, kelas,
                                          batch, q, urut), status_code=303)
    # Membuang media itu pengelolaan, bukan pelabelan: syaratnya sama dengan
    # tong sampah di labeler gambar (pemilik atau Editor), dan tombolnya tidak
    # dirender sama sekali untuk yang lain -- bukan dirender lalu ditolak.
    boleh_buang = tugas.boleh_unggah(tdata, sess.user)
    return templates.TemplateResponse(request, "aksi_labeli.html", {
        "sess": sess, "pr": pr, "boleh_buang": boleh_buang,
        "awal": {"ds": pr["ds"], "klip": klip,
                 "job": job, "boleh_buang": boleh_buang,
                 "kembali": _kisi_url(pr["ds"], job, saring, dsf,
                                      kelas, batch, q, urut), **ket},
    })


def _kisi_url(ds: str, job: str, saring: str, dsf: str, kelas: str,
              batch: str, q: str, urut: str) -> str:
    """Alamat kisi klip dengan saringan yang sama persis.

    Dipakai tombol kembali DAN pengalihan: ke mana pun orang kembali, ia harus
    mendarat di daftar yang sama dengan yang ia tinggalkan, bukan di daftar
    penuh yang harus disaring ulang dengan tangan.
    """
    bagian = [f"ds={quote(ds)}"]
    for nama, nilai, bawaan in (("job", job, ""), ("saring", saring, "semua"),
                                ("dsf", dsf, "semua"), ("kelas", kelas, ""),
                                ("batch", batch, ""), ("q", q, ""),
                                ("urut", urut, "nama")):
        if nilai and nilai != bawaan:
            bagian.append(f"{nama}={quote(nilai)}")
    return "/aksi?" + "&".join(bagian)


@router.get("/aksi/versi", response_class=HTMLResponse)
async def halaman_aksi_versi(request: Request, ds: str = "",
                             sess: Session = Depends(current_session),
                             settings: Settings = Depends(get_settings)):
    """Tab VERSI projek video (padanan /versi gambar, untuk KLIP): daftar versi
    beku yang bisa diunduh + Buat versi (aug/balance) + Impor dataset jadi
    (.zip / path server). Dipisah dari halaman Label Aksi supaya alur video
    bertab seperti image. Projek image dialihkan ke /versi biasa."""
    d = projek.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return RedirectResponse("/pilih", status_code=303)
    if projek.jenis_projek(d) != "video":
        return RedirectResponse(f"/versi?ds={ds}", status_code=303)
    if str(sess.src or "") != str(d):
        await asyncio.to_thread(sess.load, d)
    tdata = await asyncio.to_thread(tugas.baca_projek, d, settings.uploads_root)
    pr = await asyncio.to_thread(projek.konteks, d, settings.uploads_root, sess.user)

    # Estimasi sumber untuk langkah 1 wizard: berapa klip berlabel, sebarannya
    # per kelas, dan dari berapa video sumber (dasar pembelahan 80:20 per video).
    # Dihitung dari pindai yang sama dengan yang dipakai saat membangun versi.
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    berlabel = [it for it in pindai["items"] if it["label"]]
    per_kelas: dict[str, int] = {}
    for it in berlabel:
        per_kelas[it["label"]] = per_kelas.get(it["label"], 0) + 1
    ak = tdata.get("aksi") or {}
    awal = {
        "ds": pr["ds"],
        "versi": await asyncio.to_thread(_versi_aksi, d),
        "estimasi": {"n_berlabel": len(berlabel), "per_kelas": per_kelas,
                     "n_sumber": len({it["srcid"] for it in berlabel if it.get("srcid")})},
        "katalog": klip_olah.katalog_json(),
        "bawaan": klip_olah.resep_sah({}),
        "kelas": list(ak.get("kelas") or []),
        "negatif": ak.get("negatif") or "",
    }
    return templates.TemplateResponse(request, "aksi_versi.html", {
        "sess": sess, "pr": pr, "aktif": "versi", "awal": awal,
        "boleh_kelola": tugas.boleh_kelola(tdata, sess.user),
        "admin": _apakah_admin(sess, settings),
    })


@router.get("/aksi/latih", response_class=HTMLResponse)
async def halaman_aksi_latih(request: Request, ds: str = "",
                             sess: Session = Depends(current_session),
                             settings: Settings = Depends(get_settings)):
    """Tab TRAINING projek video (padanan /latih gambar, untuk KLIP): form latih
    3 backend aksi + run list + Uji produksi (confusion matrix). Dipisah dari
    halaman Label Aksi. Projek image dialihkan ke /latih biasa. Daftar run +
    bahan diisi klien dari /api/aksi/latih/bahan + /kemajuan (rute tak berubah)."""
    d = projek.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return RedirectResponse("/pilih", status_code=303)
    if projek.jenis_projek(d) != "video":
        return RedirectResponse(f"/latih?ds={ds}", status_code=303)
    if str(sess.src or "") != str(d):
        await asyncio.to_thread(sess.load, d)
    tdata = await asyncio.to_thread(tugas.baca_projek, d, settings.uploads_root)
    pr = await asyncio.to_thread(projek.konteks, d, settings.uploads_root, sess.user)
    return templates.TemplateResponse(request, "aksi_latih.html", {
        "sess": sess, "pr": pr, "aktif": "latih", "awal": {"ds": pr["ds"]},
        "boleh_latih": tugas.boleh_unggah(tdata, sess.user),
    })


@router.get("/aksi/dataset")
async def halaman_aksi_dataset(ds: str = ""):
    """PENSIUN: tab Dataset projek video kini kisi klip itu sendiri.

    Halaman ini dulu berdiri sendiri (grid klip yang SUDAH di dataset +
    keluarkan). Kisi klip punya saringan "Di dataset / Belum masuk / Semua"
    yang sama persis, jadi yang dikerjakannya cuma satu saringan yang sudah
    ada -- dengan ongkos: permukaan pelabelan terkubur satu tingkat, dan tab
    Dataset menjadi tempat yang TIDAK bisa melabeli, padahal di projek gambar
    justru di sanalah orang melabeli.

    Dialihkan, bukan dihapus: pranala dan penanda buku yang sudah tersebar
    tetap mendarat di tempat yang benar.
    """
    return RedirectResponse(f"/aksi?ds={quote(ds)}&dsf=di", status_code=303)


@router.get("/aksi/thumb")
async def aksi_thumb(request: Request, ds: str = "", rel: str = "",
                     s: int = 320,
                     sess: Session = Depends(current_session),
                     settings: Settings = Depends(get_settings)):
    """Poster frame-pertama satu klip (JPG) untuk kartu grid — DIAM, bukan
    <video> auto-play. Di-cache lewat klip.poster. 404 kalau bukan anggota /
    klip tak ada / ffmpeg gagal (kartu memakai placeholder)."""
    d = projek.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return Response(status_code=404)
    safe = safe_relpath(rel, video=True)
    if not safe or not safe.startswith(f"{KLIP}/"):
        return Response(status_code=404)
    clip = d / safe
    if not clip.is_file():
        return Response(status_code=404)
    side = max(96, min(int(s or 320), 640))
    # Kartu kisi menampilkan bagian yang BENAR-BENAR dipakai: klip yang sudah
    # diberi kotak potong tampil terpotong di posternya juga. Tanpa ini,
    # memotong tak mengubah apa pun yang bisa dilihat sampai versinya dibangun.
    kotak = (klip_tag.untuk(d, safe) or {}).get("crop")
    pos = await asyncio.to_thread(klip.poster, clip,
                                  settings.thumb_root / "klip", side,
                                  0.0, kotak)
    if pos is None or not pos.is_file():
        return Response(status_code=404)
    # ETag dari (waktu-ubah, ukuran) berkas posternya.
    #
    # Dulu rute ini hanya mengirim `max-age=300` tanpa ETag, dan itu lebih
    # boros daripada tampaknya: begitu lima menit lewat, peramban tidak
    # BERTANYA melainkan MENGUNDUH ULANG seluruh JPEG-nya, untuk tiap klip di
    # kisi, walau tak ada satu pun yang berubah. Dengan ETag ia cukup
    # bertanya dan dijawab 304 tanpa satu byte gambar pun dikirim.
    #
    # Poster hanya berubah kalau klipnya berubah, dan waktu-ubah plus ukuran
    # menangkap itu. Sengaja TIDAK memakai cache panjang seperti /thumb:
    # URL ini belum membawa kunci isi, jadi menyimpannya lama berarti poster
    # basi kalau klipnya diganti. Yang murah dan aman dulu.
    try:
        st = pos.stat()
        etag = f'"{int(st.st_mtime)}-{st.st_size}"'
    except OSError:
        etag = ""
    kepala = {"Cache-Control": "private, max-age=300"}
    if etag:
        kepala["ETag"] = etag
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=kepala)
    return FileResponse(pos, media_type="image/jpeg", headers=kepala)


@router.get("/api/aksi/keterangan")
async def aksi_keterangan(ds: str = "", job: str = "", saring: str = "semua",
                          dsf: str = "semua", kelas: str = "", batch: str = "",
                          q: str = "", urut: str = "nama",
                          hal: int = 1, per: int = 60, fokus: str = "",
                          sess: Session = Depends(current_session_api),
                          settings: Settings = Depends(get_settings)):
    """Satu HALAMAN subset klip pelabel (disaring+dipaginasi di server) + angka
    ringkas + hitung-kelas, sebagai JSON. Dipakai aksi.js untuk memuat grid,
    berpindah halaman/saringan, dan menyegarkan setelah melabeli — tanpa pernah
    menanam seluruh klip di peramban ([[halaman-besar-wajib-paginasi]])."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    return {"ok": True, **_keterangan_aksi(
        d, tdata, sess.user, pindai, job=job, saring=saring, dsf=dsf,
        fkelas=kelas, fbatch=batch, q=q, urut=urut, hal=hal, per=per,
        fokus=fokus)}


# ---------------------------------------------------------------- papan & bagi
# Paritas penuh dengan alur GAMBAR (/anotasi + /bagi), tetapi unit = KLIP. Papan
# tiga kolom (Belum ditugaskan / Dikerjakan / Dataset) dan pembagian klip ke
# anggota tim. Logika job/RBAC dipakai ulang apa adanya dari services/tugas —
# kunci klip (`klip/<batch>/<file>`) adalah "kunci gambar" bagi mesin itu. Yang
# beda cuma asal kunci: dari klip_scan.pindai, bukan pemindai gambar. Kelola job
# (ubah/bubarkan) & anggota (undang/atur/keluarkan) tetap ke /api/tugas/* yang
# tak menyentuh pemindai gambar; hanya pemilihan "belum ditugaskan" & daftar
# batch yang perlu sadar-klip.

def _belum_ditugaskan_klip(data: dict, pindai: dict, batch: str = "") -> list[str]:
    """Kunci klip yang belum ditugaskan ke siapa pun & belum masuk dataset,
    urut seperti di grid. Padanan tugas._belum_ditugaskan untuk klip.

    Sama seperti gambar: yang sudah masuk dataset dianggap selesai (bukan
    "belum ditugaskan"), jadi dikecualikan — kalau tidak, unggahan dataset
    nangkring di kolom pertama. `batch` (opsional) mempersempit ke satu
    unggahan, karena membagi hampir selalu per unggahan."""
    ditugaskan = {k for t in data["tugas"].values()
                  for k in (t.get("gambar") or [])}
    out = []
    for it in pindai["items"]:
        rel = it["rel"]
        if rel in ditugaskan:
            continue
        if tugas.sudah_dimasukkan(data, rel):
            continue
        if batch and it["batch"] != batch:
            continue
        out.append(rel)
    return out


def _klip_bisa_hapus(data: dict, pindai: dict, batch: str,
                     pemilik: str) -> tuple[list[str], int, int]:
    """Klip satu unggahan yang pemilik BOLEH hapus: belum ditugaskan ATAU
    ditugaskan ke PEMILIK sendiri; yang ke labeler LAIN atau sudah di dataset
    DILINDUNGI. Padanan tugas.keys_batch_hapus untuk klip.
    Kembalikan (bisa, n_lindungi_orang_lain, n_lindungi_dataset)."""
    bisa: list[str] = []
    lindungi_lain = 0
    lindungi_ds = 0
    for it in pindai["items"]:
        rel = it["rel"]
        if batch and it["batch"] != batch:
            continue
        if tugas.sudah_dimasukkan(data, rel):
            lindungi_ds += 1
            continue
        pel = tugas.pelabel_gambar(data, rel)      # "" = belum ditugaskan
        if not pel or pel == pemilik:
            bisa.append(rel)
        else:
            lindungi_lain += 1
    return bisa, lindungi_lain, lindungi_ds


def _buang_klip_ke_sampah(d, rels: list[str]) -> int:
    """Pindahkan berkas klip ke keranjang `klip/.sampah/<cap>/` — bisa
    dipulihkan, tak pernah dihapus (sejalan "Hapus batch" gambar yang pindah ke
    _sampah-gambar). Folder berawalan titik, jadi klip_scan melewatinya dan klip
    lenyap dari grid/papan seketika. Mengembalikan jumlah berkas yang dipindah."""
    cap = time.strftime("%Y%m%d-%H%M%S")
    n = 0
    for rel in rels:
        src = d / rel
        if not src.is_file():
            continue
        # rel = klip/<batch>/<file> -> klip/.sampah/<cap>/<batch>/<file>
        sisa = rel[len("klip/"):] if rel.startswith("klip/") else rel
        dst = d / "klip" / ".sampah" / cap / sisa
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(src), str(dst))
            n += 1
        except OSError:
            continue
    return n


@router.get("/aksi/papan", response_class=HTMLResponse)
async def halaman_aksi_papan(request: Request, ds: str = "",
                             urut: str = "terbaru",
                             # Saringan papan, sepadan dengan papan gambar.
                             # Tiga kolom merender SELURUH kartu tanpa paginasi:
                             # pada projek dengan puluhan tugas, satu-satunya
                             # cara mencari pekerjaan seseorang adalah membaca
                             # satu per satu.
                             pelabel_q: str = Query("", alias="pl"),
                             keadaan_q: str = Query("", alias="kd"),
                             cari_q: str = Query("", alias="q"),
                             sess: Session = Depends(current_session),
                             settings: Settings = Depends(get_settings)):
    """Tab ANOTASI projek video (padanan /anotasi gambar, untuk KLIP): papan
    tiga kolom — siapa mengerjakan klip apa, sudah sejauh mana. Dari kartu job
    "Lihat isinya" membuka grid pelabelan tersaring ke job itu (/aksi?job=).
    Projek image dialihkan ke /anotasi. Bahannya dihitung dari klip_scan, lalu
    dirakit kolomnya oleh tugas.papan yang sama dengan gambar."""
    d = projek.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return RedirectResponse("/pilih", status_code=303)
    if projek.jenis_projek(d) != "video":
        return RedirectResponse(f"/anotasi?ds={ds}", status_code=303)
    if str(sess.src or "") != str(d):
        await asyncio.to_thread(sess.load, d)
    data = await asyncio.to_thread(tugas.baca_projek, d, settings.uploads_root)
    # Job 0-klip yang terlanjur ada (mis. klipnya sudah dibuang) dibersihkan,
    # sejalan dengan papan gambar — tak ada kerja yang hilang, memang kosong.
    if any(not (t.get("gambar") or []) for t in data.get("tugas", {}).values()):
        await asyncio.to_thread(tugas.buang_job_kosong, d,
                                data["pemilik"] or sess.user)
        data = await asyncio.to_thread(tugas.baca_projek, d, settings.uploads_root)
    pr = await asyncio.to_thread(projek.konteks, d, settings.uploads_root, sess.user)
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    papan = tugas.papan(data, pindai["berlabel"], pindai["semua"],
                        pindai["batch_dari"], urut)

    # Saringan dipasang SESUDAH kartunya disusun, supaya angka per-orang dan
    # hitungan kolom tetap menghitung keseluruhan, bukan hasil saringan. Daftar
    # pilihan pelabel juga diambil dari kartu yang BELUM disaring: kalau tidak,
    # memilih satu pelabel membuat pelabel lain hilang dari menunya sendiri.
    n_kartu_semua = len(papan["kartu"])
    pelabel_ada = sorted({k["pelabel"] for k in papan["kartu"] if k["pelabel"]})
    pelabel_f = pelabel_q if pelabel_q in pelabel_ada else ""
    keadaan_f = keadaan_q if keadaan_q in (tugas.BARU, tugas.JALAN,
                                           tugas.SELESAI) else ""
    cari_p = (cari_q or "").strip()
    if pelabel_f or keadaan_f or cari_p:
        pola = cari_p.lower()
        papan = dict(papan)
        papan["kartu"] = [
            k for k in papan["kartu"]
            if (not pelabel_f or k["pelabel"] == pelabel_f)
            and (not keadaan_f or k["keadaan"] == keadaan_f)
            and (not pola or pola in str(k["judul"]).lower()
                 or pola in str(k["pelabel"]).lower())]
    return templates.TemplateResponse(request, "aksi_papan.html", {
        "pelabel_ada": pelabel_ada, "pelabel_f": pelabel_f,
        "keadaan_f": keadaan_f, "cari_papan": cari_p,
        "n_kartu_semua": n_kartu_semua,
        "sess": sess, "pr": pr, "aktif": "aksi", "aktif_sub": "papan",
        "boleh_kelola": tugas.boleh_kelola(data, sess.user),
        "boleh_bagi": tugas.boleh_bagi(data, sess.user),
        # Boleh mengerjakan klip yang belum dibagi ke siapa pun. Tanpa ini
        # papan menyembunyikan "Labeli sendiri", dan satu-satunya jalan ke
        # pelabel adalah membagi tugas dulu -- walau kepada diri sendiri.
        "boleh_lepas": tugas.boleh_labeli_lepas(data, sess.user),
        "pemilik": data["pemilik"] or sess.user,
        "aku": sess.user,
        "anggota_semua": set(data["anggota"]),
        "urut_pilihan": i18n.Tpeta(tugas.URUT_PAPAN),
        **papan,
    })


@router.get("/aksi/bagi", response_class=HTMLResponse)
async def halaman_aksi_bagi(request: Request, ds: str = "", batch: str = "",
                            sess: Session = Depends(current_session),
                            settings: Settings = Depends(get_settings)):
    """Tab BAGI projek video (padanan /bagi gambar, untuk KLIP): bagi klip yang
    belum ditugaskan ke anggota + kelola anggota/peran/scope. Projek image
    dialihkan ke /bagi. Ubin memakai poster DIAM (/aksi/thumb), bukan <video>.
    Kelola anggota tetap lewat /api/tugas/* (tak menyentuh pemindai gambar);
    pembagian klip lewat /api/aksi/bagi yang memilih dari klip_scan."""
    d = projek.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return RedirectResponse("/pilih", status_code=303)
    if projek.jenis_projek(d) != "video":
        return RedirectResponse(f"/bagi?ds={ds}", status_code=303)
    if str(sess.src or "") != str(d):
        await asyncio.to_thread(sess.load, d)
    data = await asyncio.to_thread(tugas.baca_projek, d, settings.uploads_root)
    pr = await asyncio.to_thread(projek.konteks, d, settings.uploads_root, sess.user)
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    rel_dari = {it["rel"]: it for it in pindai["items"]}
    belum = [rel_dari[r] for r in _belum_ditugaskan_klip(data, pindai, batch)]
    # Hanya rel + nama + batch yang dipakai ubin; path objek tak bisa di-JSON.
    ubin = [{"rel": it["rel"], "nama": Path(it["rel"]).name, "batch": it["batch"]}
            for it in belum[:MAKS_UBIN_KLIP]]
    return templates.TemplateResponse(request, "aksi_bagi.html", {
        "sess": sess, "pr": pr, "aktif": "aksi", "aktif_sub": "bagi",
        "boleh_bagi": tugas.boleh_bagi(data, sess.user),
        # Kelola anggota (undang/atur/keluarkan) HANYA pemilik: aksi_bagi.js
        # memakainya untuk menyembunyikan tombolnya, bukan sekadar hiasan.
        "boleh_kelola": tugas.boleh_kelola(data, sess.user),
        "pemilik": data["pemilik"] or sess.user,
        "batch": batch,
        "belum": ubin,
        "n_belum": len(belum),
        "n_dipotong": max(0, len(belum) - MAKS_UBIN_KLIP),
    })


@router.post("/api/aksi/bagi")
async def aksi_bagi(request: Request, ds: str = "",
                    sess: Session = Depends(current_session_api),
                    settings: Settings = Depends(get_settings)):
    """Buat satu job klip: sekumpulan klip untuk satu pelabel. Padanan
    /api/tugas/bagi untuk klip — memilih dari klip yang BELUM ditugaskan (via
    klip_scan), bukan dari pemindai gambar. `n` menyerahkan pemilihan ke server
    (dipakai halaman), `acak` mengacak dulu."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    if not tugas.boleh_bagi(tdata, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau editor yang bisa membagi tugas")}
    body = await bodi_json(request)
    pelabel = str(body.get("pelabel") or "").strip()
    if not pelabel or pelabel not in load_users(settings.users_file):
        return {"ok": False, "error": i18n.T(
            "akun '%(a1)s' tidak terdaftar",
            a1=f'{pelabel[:40]}')} \
            if pelabel else {"ok": False, "error": i18n.T("belum memilih pelabelnya")}
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    semua = _belum_ditugaskan_klip(tdata, pindai, str(body.get("batch") or ""))
    if not semua:
        return {"ok": False, "error": i18n.T("tidak ada klip yang belum ditugaskan")}
    try:
        n = int(body.get("n"))
    except (TypeError, ValueError):
        return {"ok": False, "error": i18n.T("jumlah klip harus angka")}
    n = max(1, min(n, len(semua)))
    if body.get("acak"):
        import random
        semua = random.sample(semua, len(semua))
    kunci = semua[:n]
    r = await asyncio.to_thread(tugas.tugaskan, d, tdata["pemilik"], pelabel,
                                kunci, str(body.get("catatan") or ""),
                                str(body.get("judul") or ""))
    if r.get("kosong"):
        return {"ok": False, "error": i18n.T(
            "semua klip itu sudah ditugaskan ke job lain — tidak ada job baru dibuat")}
    # Beri tahu pelabel lewat email bahwa ada tugas klip baru (kecuali kalau ia
    # membagikan ke dirinya sendiri). Tak menggagalkan pembagian kalau email
    # mati/gagal.
    terkirim = False
    if pelabel and pelabel != sess.user:
        from .tugas import _email_ditugaskan
        terkirim = await _email_ditugaskan(
            settings, request, pelabel, d.name,
            r.get("n", 0), r.get("judul") or str(body.get("judul") or ""),
            satuan="klip")
    return {"ok": True, "email_terkirim": terkirim, **r}


@router.get("/klip")
async def sajikan_klip(request: Request, ds: str = "", name: str = "",
                       sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """
    Sajikan byte satu klip dari klip/<batch>/..., dengan dukungan Range (206).

    Digerbang persis seperti penyajian gambar: projek diselesaikan lewat temukan
    (bukan anggota -> None) lalu boleh_lihat. Path diselesaikan AMAN di dalam
    klip/ (menolak `..`, absolut, _ditolak/_bad). Dikembalikan Response, bukan
    JSON {ok:false}: ini media untuk elemen <video>, galatnya kode status.
    """
    d = projek.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return Response(status_code=404)
    tdata = tugas.baca_projek(d, settings.uploads_root)
    if not tugas.boleh_lihat(tdata, sess.user):
        return Response(status_code=403)
    target, err = _resolve_klip(d, name)
    if err:
        return Response(status_code=404)
    return _range_klip(request, target)


@router.post("/api/aksi/label")
async def label_klip(ds: str = "", klip: str = "", label: str = "",
                     sess: Session = Depends(current_session_api),
                     settings: Settings = Depends(get_settings)):
    """
    Tetapkan label satu klip (atau "" untuk menghapusnya).

    Penjaga sama persis dengan menyimpan anotasi gambar: izin dicek PER-KLIP
    (tugas.alasan_tolak dengan kunci klip + batch-nya), jadi labeler spesifik
    hanya bisa menulis batch dalam scope-nya dan tak bisa menimpa kerja orang.
    `label` wajib salah satu kelas aksi projek; "" mengosongkan (klip kembali
    belum-dilabeli, batch/srcid tetap — itu metadata asal, bukan keputusan).
    """
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    # Klip WAJIB benar-benar ada di klip/ projek: tanpa ini rute jadi jalan
    # menulis kunci sembarang ke .klip.json (persis alasan tag.py menyaring
    # lewat sess.find). _resolve_klip juga menolak _ditolak/_bad & `..`.
    target, err = _resolve_klip(d, klip)
    if err:
        return {"ok": False, "error": err}
    rel = klip_tag.kunci_klip(d, target)
    batch = _batch_klip(d, rel)

    lab = " ".join((label or "").split())
    kelas = (tdata.get("aksi") or {}).get("kelas") or []
    if lab and lab not in kelas:
        return {"ok": False,
                "error": i18n.T(
                    "'%(a1)s' bukan kelas aksi projek ini",
                    a1=f'{lab[:40]}')}

    tolak = tugas.alasan_tolak(tdata, sess.user, rel, batch)
    if tolak:
        return {"ok": False, "error": tolak}

    # srcid dipertahankan: dari sidecar kalau ada, kalau tidak ditebak dari nama
    # (`<slug>_<srcid>_tNNNN`) — dipakai pembelahan anti-bocor per sumber nanti.
    srcid = (klip_tag.untuk(d, rel).get("srcid")
             or klip_scan._srcid_dari_nama(target.stem) or None)
    r = await asyncio.to_thread(klip_tag.set_label, d, rel, lab,
                                batch=batch or None, srcid=srcid,
                                oleh=sess.user)
    h = await asyncio.to_thread(klip_scan.hitung, d)
    # Angka proyek diberi nama tersendiri supaya tak menimpa "klip"/"berlabel"
    # milik balasan ini (hitung() mengembalikan dua kunci bernama sama).
    return {"ok": True, "klip": rel, "label": lab, "berlabel": r["berlabel"],
            "oleh": r.get("oleh", ""), "pada": r.get("pada", 0),
            "n_klip": h["klip"], "n_berlabel": h["berlabel"]}


@router.post("/api/aksi/crop")
async def crop_klip(ds: str = "", klip: str = "", x: int = 0, y: int = 0,
                    w: int = 0, h: int = 0, hapus: int = 0,
                    sess: Session = Depends(current_session_api),
                    settings: Settings = Depends(get_settings)):
    """
    Catat kotak crop satu klip, dalam PIKSEL VIDEO ASLI. `hapus=1` membuangnya.

    Dicatat, bukan dipotongkan: berkas klipnya tak disentuh, jadi kotaknya bisa
    diubah atau dibatalkan kapan saja, dan satu klip bisa masuk dua versi
    dengan kotak berbeda. Penjaganya sama persis dengan menulis label, karena
    hak yang dipakai memang hak yang sama: siapa boleh menyunting klip ini.
    """
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    target, err = _resolve_klip(d, klip)
    if err:
        return {"ok": False, "error": err}
    rel = klip_tag.kunci_klip(d, target)
    tolak = tugas.alasan_tolak(tdata, sess.user, rel, _batch_klip(d, rel))
    if tolak:
        return {"ok": False, "error": tolak}
    kotak = None if hapus else (x, y, w, h)
    r = await asyncio.to_thread(klip_tag.set_crop, d, rel, kotak)
    return r


@router.post("/api/aksi/crop/terapkan")
async def crop_terapkan(ds: str = "", klip: str = "",
                        sess: Session = Depends(current_session_api),
                        settings: Settings = Depends(get_settings)):
    """
    Potong BERKAS klipnya sekarang juga menurut kotak yang tercatat.

    Aslinya tidak dihapus: ia dipindah ke `_asli/<batch>/<nama>` lebih dulu,
    jadi crop yang terlalu rapat masih bisa ditarik kembali. Sesudah berhasil,
    catatan cropnya dibuang -- berkasnya sudah berisi hasilnya, dan kotak yang
    tertinggal akan dipotongkan DUA KALI saat versi dibangun.
    """
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    target, err = _resolve_klip(d, klip)
    if err:
        return {"ok": False, "error": err}
    rel = klip_tag.kunci_klip(d, target)
    tolak = tugas.alasan_tolak(tdata, sess.user, rel, _batch_klip(d, rel))
    if tolak:
        return {"ok": False, "error": tolak}
    kotak = (klip_tag.untuk(d, rel) or {}).get("crop")
    if not kotak:
        return {"ok": False, "error": i18n.T("klip ini belum punya kotak potong")}
    try:
        hasil = await asyncio.to_thread(klip_olah.terapkan_crop, d, target,
                                        tuple(kotak))
    except klip.KlipTolak as e:
        return {"ok": False, "error": str(e)}
    await asyncio.to_thread(klip_tag.set_crop, d, rel, None)
    return {"ok": True, "klip": rel, **hasil}


@router.post("/api/aksi/hapus-klip")
async def aksi_hapus_klip(ds: str = "", klip: str = "",
                          sess: Session = Depends(current_session_api),
                          settings: Settings = Depends(get_settings)):
    """Buang SATU klip ke keranjang sampah klip, dari halaman labeler.

    Padanan tong sampah di labeler gambar, dan ada karena alasan yang sama:
    pelabel menemukan klip yang jelas tak terpakai (gelap, salah potong) dan
    satu-satunya jalan membuangnya adalah keluar ke kisi, mencarinya lagi di
    antara ratusan kartu, mencentangnya, lalu menekan Hapus.

    Yang dilindungi sama dengan hapus-batch: klip yang sudah masuk dataset dan
    klip yang sedang ditugaskan ke orang lain tidak boleh hilang dari bawah
    kaki mereka. Berkasnya dipindah, tak pernah dihapus.
    """
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    if not tugas.boleh_unggah(tdata, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau Editor yang bisa membuang klip")}
    target, err = _resolve_klip(d, klip)
    if err:
        return {"ok": False, "error": err}
    rel = klip_tag.kunci_klip(d, target)
    if tugas.sudah_dimasukkan(tdata, rel):
        return {"ok": False, "error": i18n.T(
            "klip ini sudah masuk dataset, keluarkan dulu dari dataset")}
    pel = tugas.pelabel_gambar(tdata, rel)
    if pel and pel != tdata["pemilik"] and pel != sess.user:
        return {"ok": False, "error": i18n.T(
            "klip ini sedang ditugaskan ke %(a1)s", a1=pel)}
    await asyncio.to_thread(tugas.lepas_dari_job_pemilik, d,
                            tdata["pemilik"], [rel])
    n = await asyncio.to_thread(_buang_klip_ke_sampah, d, [rel])
    if not n:
        return {"ok": False, "error": i18n.T("berkas klipnya tak bisa dipindah")}
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    await asyncio.to_thread(klip_tag.rapikan, d, pindai["semua"])
    return {"ok": True, "klip": rel, "dibuang": n}


@router.post("/api/aksi/dataset")
async def aksi_ke_dataset(request: Request, ds: str = "",
                          sess: Session = Depends(current_session_api),
                          settings: Settings = Depends(get_settings)):
    """
    Masukkan borongan klip yang SUDAH dilabeli ke dataset (tombol "Tambah ke
    dataset" di halaman aksi).

    Memakai ulang tugas.masukkan apa adanya (kunci klip = kunci gambar). Yang
    dimasukkan DISARING di server, bukan dipercaya dari peramban: tiap klip
    harus benar-benar ada, sudah berlabel, dan BOLEH disunting pemakai ini
    (boleh_labeli per-klip) — supaya "pilih semua" seorang pelabel tak menyeret
    klip orang lain, dan klip belum-berlabel tak diam-diam masuk dataset.
    """
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    # Folder dataset bersama tak punya pemilik/alur dataset — tapi projek video
    # selalu di ruang unggahan (berpemilik), jadi ini sekadar jaga-jaga selaras
    # dengan rute gambar.
    if not tdata["pemilik"]:
        return {"ok": False, "error": i18n.T("projek ini tak punya alur dataset")}

    body = await bodi_json(request)
    minta = body.get("klip")
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    # "Tambah semua berlabel": peramban dipaginasi, jadi tak punya daftar lengkap
    # rel-nya. Server yang menyusun — SEMUA klip subset pemakai ini (opsional
    # dibatasi ke satu job) yang berlabel & belum di dataset — lalu lewat
    # penyaring boleh_labeli yang sama di bawah. Cermin tombol "Masukkan semua
    # yang sudah dianotasi" di papan gambar, untuk klip.
    if body.get("semua_berlabel"):
        subset = _subset_pelabel(d, tdata, sess.user, pindai,
                                 job=str(body.get("job") or ""))
        minta = [c["rel"] for c in subset if c["label"] and not c["di_dataset"]]
        if not minta:
            return {"ok": False, "error": i18n.T(
                "tidak ada klip berlabel yang belum masuk dataset")}
    elif not isinstance(minta, list) or not minta:
        return {"ok": False, "error": i18n.T("belum memilih klip yang dimasukkan")}

    label_dari = {it["rel"]: it["label"] for it in pindai["items"]}
    batch_dari = pindai["batch_dari"]
    boleh, lihat = [], set()
    for k in minta[:200_000]:
        k = str(k)
        if k in lihat or k not in label_dari or not label_dari[k]:
            continue
        if tugas.boleh_labeli(tdata, sess.user, k, batch_dari.get(k, "")):
            lihat.add(k)
            boleh.append(k)
    if not boleh:
        return {"ok": False, "error": i18n.T(
            "tidak ada klip berlabel milik sendiri yang bisa dimasukkan di sini")}
    r = await asyncio.to_thread(tugas.masukkan, d, boleh, tdata["pemilik"])
    h = await asyncio.to_thread(klip_scan.hitung, d)
    return {"ok": True, **r, **h}


@router.post("/api/aksi/dataset-siap")
async def aksi_dataset_siap(request: Request, ds: str = "",
                            sess: Session = Depends(current_session_api),
                            settings: Settings = Depends(get_settings)):
    """Masukkan borongan klip yang BELUM ditugaskan tetapi SUDAH dilabeli ke
    dataset, dari papan Anotasi (tombol "Masukkan N yang sudah dilabeli").

    Padanan /api/tugas/dataset-siap gambar, untuk klip: klip semacam ini sudah
    selesai dikerjakan tetapi tak pernah lewat job, jadi tak ada halaman job
    yang memasukkannya borongan. `batch` (opsional) mempersempit ke satu
    unggahan. Hanya pemilik/Editor (boleh_bagi). Syaratnya sama persis dengan
    `siap` yang dihitung tugas.papan (belum ditugaskan + berlabel + belum di
    dataset), supaya tombol "Masukkan N" tak pernah menawarkan angka kosong."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    if not tugas.boleh_bagi(tdata, sess.user):
        return {"ok": False, "error": i18n.T(
            "tidak berhak mengelola dataset projek ini")}
    if not tdata["pemilik"]:
        return {"ok": False, "error": i18n.T("projek ini tak punya alur dataset")}
    body = await bodi_json(request)
    batch = str(body.get("batch") or "")
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    # _belum_ditugaskan_klip sudah membuang yang di dataset; sisakan yang berlabel.
    minta = [k for k in _belum_ditugaskan_klip(tdata, pindai, batch)
             if k in pindai["berlabel"]]
    if not minta:
        return {"ok": False, "error": i18n.T(
            "tidak ada klip berlabel yang belum ditugaskan untuk dimasukkan")}
    r = await asyncio.to_thread(tugas.masukkan, d, minta, tdata["pemilik"])
    h = await asyncio.to_thread(klip_scan.hitung, d)
    return {"ok": True, **r, **h}


@router.post("/api/aksi/hapus-batch")
async def aksi_hapus_batch(request: Request, ds: str = "",
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """Buang SEMUA klip satu unggahan yang masih "Belum ditugaskan" ke keranjang
    sampah klip (bisa dipulihkan). Padanan /api/tugas/hapus-batch gambar.

    Lingkupnya = kartu batch di papan: klip yang sudah dibagi ke orang atau
    sudah masuk dataset TIDAK ikut (ada di kolom lain). Daftarnya dihitung di
    server. Menghapus media itu pengelolaan, jadi hanya pemilik/Editor
    (boleh_unggah)."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    if not tugas.boleh_unggah(tdata, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau Editor yang bisa menghapus batch")}
    body = await bodi_json(request)
    batch = str(body.get("batch") or "")
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    # Pemilik boleh membuang batch yang ditugaskan ke DIRINYA (unggahan kini
    # auto-ditugaskan), labeler lain & dataset dilindungi -- paritas gambar.
    rels, lindungi_lain, lindungi_ds = _klip_bisa_hapus(tdata, pindai, batch,
                                                        tdata["pemilik"])
    if not rels:
        pesan = i18n.T("tidak ada klip di unggahan itu yang bisa kamu hapus")
        tambahan = []
        if lindungi_lain:
            tambahan.append(f"{lindungi_lain} sudah ditugaskan ke orang lain")
        if lindungi_ds:
            tambahan.append(f"{lindungi_ds} sudah masuk dataset")
        if tambahan:
            pesan += " (" + ", ".join(tambahan) + ")"
        return {"ok": False, "error": pesan}
    await asyncio.to_thread(tugas.lepas_dari_job_pemilik, d, tdata["pemilik"], rels)
    n = await asyncio.to_thread(_buang_klip_ke_sampah, d, rels)
    # Rapikan tag sidecar supaya tak menunjuk klip yang sudah pindah.
    pindai2 = await asyncio.to_thread(klip_scan.pindai, d)
    await asyncio.to_thread(klip_tag.rapikan, d, pindai2["semua"])
    return {"ok": True, "dibuang": n, "batch": batch,
            "dilindungi": lindungi_lain + lindungi_ds}


@router.post("/api/aksi/dataset/keluarkan")
async def aksi_keluar_dataset(request: Request, ds: str = "",
                              sess: Session = Depends(current_session_api),
                              settings: Settings = Depends(get_settings)):
    """Keluarkan borongan klip DARI dataset (tab Dataset klip). Cermin
    /api/aksi/dataset tapi memakai tugas.keluarkan; tak menuntut klip berlabel
    (mengeluarkan boleh klip apa pun yang ada), tetap disaring boleh_labeli
    per-klip supaya pelabel tak menyentuh klip orang lain."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    if not tdata["pemilik"]:
        return {"ok": False, "error": i18n.T("projek ini tak punya alur dataset")}
    body = await bodi_json(request)
    minta = body.get("klip")
    if not isinstance(minta, list) or not minta:
        return {"ok": False, "error": i18n.T("belum memilih klip yang dikeluarkan")}
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    batch_dari = pindai["batch_dari"]
    ada = {it["rel"] for it in pindai["items"]}
    boleh, lihat = [], set()
    for k in minta[:200_000]:
        k = str(k)
        if k in lihat or k not in ada:
            continue
        if tugas.boleh_labeli(tdata, sess.user, k, batch_dari.get(k, "")):
            lihat.add(k)
            boleh.append(k)
    if not boleh:
        return {"ok": False,
                "error": i18n.T("tidak ada klip milik sendiri yang bisa dikeluarkan")}
    r = await asyncio.to_thread(tugas.keluarkan, d, boleh, tdata["pemilik"])
    h = await asyncio.to_thread(klip_scan.hitung, d)
    return {"ok": True, **r, **h}


# ============================================================
# LANGKAH 7 — AUGMENTASI + BALANCER + PEMBEKUAN VERSI KLIP
# ============================================================
#
# Padanan /api/versi/mulai gambar, untuk klip. POST hanya MEMULAI (build bisa
# berjam-jam pada ribuan klip; tak ada peramban/proxy yang menunggu selama itu),
# lalu peramban memantau lewat GET /api/aksi/versi/kemajuan. Build jalan di
# thread latar di bawah Giliran — sama polanya dengan scrape di berkas ini.


def _kunci_versi_aksi(user: str, ds: str) -> str:
    """Kunci kemajuan build versi klip, diturunkan dari user+ds DI SERVER —
    bukan dikirim peramban, supaya satu sesi tak mengintip build sesi lain."""
    return f"aksi-versi:{user}:{ds}"


@router.post("/api/aksi/versi/mulai")
async def aksi_versi_mulai(request: Request, ds: str = "", catatan: str = "",
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """
    Mulai membangun satu versi klip beku (aug + balance) ke `.versi/vN/`.

    Digerbang persis seperti operasi klip lain: boleh_unggah (pemilik/Editor) +
    jenis video + classifier aksi aktif. Parameter aug/balance (varian, rasio_val,
    cap, fps, ukuran) dikirim sebagai bodi JSON di bawah kunci "resep"; kosong
    memakai bawaan (lihat klip_olah.resep_sah). Prasyarat ffmpeg diperiksa dulu.
    """
    siap, alasan = klip.siap_video()
    if not siap:
        return {"ok": False, "error": alasan}

    # _projek_video sudah menjaga boleh_unggah + jenis video. Classifier aksi
    # harus aktif: tanpa daftar kelas tak ada yang bisa dibekukan jadi versi.
    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    tdata = await asyncio.to_thread(tugas.baca_projek, d, settings.uploads_root)
    if not tugas.aksi_aktif(tdata):
        return {"ok": False, "error": i18n.T(
            "projek ini belum punya daftar kelas aksi")}

    kunci = _kunci_versi_aksi(sess.user, ds)
    if klip_olah.kemajuan(kunci).get("jalan"):
        return {"ok": False, "error": i18n.T("masih ada pembuatan versi yang berjalan")}

    resep = (await bodi_json(request)).get("resep") or {}
    pindai = await asyncio.to_thread(klip_scan.pindai, d)
    items = pindai["items"]
    if not any(it["label"] for it in items):
        return {"ok": False, "error": (
            i18n.T("belum ada klip berlabel — labeli klip dulu sebelum membuat versi"))}

    nomor = await asyncio.to_thread(versi.nomor_berikut, d)
    aksi = tdata.get("aksi") or {}
    oleh = sess.user

    def _kerja():
        klip_olah.jalankan_versi(d, nomor, items, aksi, resep,
                                 kunci=kunci, oleh=oleh, catatan=catatan)

    threading.Thread(target=_kerja, daemon=True).start()
    return {"ok": True, "nomor": nomor, "mulai": True}


@router.get("/api/aksi/versi/kemajuan")
async def aksi_versi_kemajuan(ds: str = "",
                              sess: Session = Depends(current_session_api),
                              settings: Settings = Depends(get_settings)):
    """Kemajuan build versi klip untuk projek ini (polling). Kuncinya
    diturunkan dari user+ds di server, jadi hanya build sendiri yang terlihat."""
    return {"ok": True, **klip_olah.kemajuan(_kunci_versi_aksi(sess.user, ds))}


@router.post("/api/aksi/versi/batal")
async def aksi_versi_batal(ds: str = "",
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """Hentikan build versi klip yang sedang berjalan (keluaran setengah jadi
    dibuang oleh pekerjaannya sendiri)."""
    klip_olah.minta_batal(_kunci_versi_aksi(sess.user, ds))
    return {"ok": True}


@router.get("/api/aksi/versi/isi")
async def aksi_versi_isi(ds: str = "", nomor: int = 0,
                         sess: Session = Depends(current_session_api),
                         settings: Settings = Depends(get_settings)):
    """Rincian satu versi klip untuk panel detail di tab Versi (padanan
    /api/versi/isi gambar). Gerbang BACA (anggota boleh), seperti unduh.

    Hanya medan yang dipakai UI yang dikembalikan; `peta`/`gambar` penuh (bisa
    ribuan baris) diringkas jadi pembagian + contoh nama saja."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    m = await asyncio.to_thread(versi.baca, d, int(nomor))
    if not m or (m.get("hasil") or {}).get("jenis") != "aksi":
        return {"ok": False, "error": i18n.T("versi tidak ada")}
    hasil = m.get("hasil") or {}
    contoh = (m.get("gambar") or [])[:12]
    return {"ok": True, "versi": {
        "nomor": m.get("nomor"), "dibuat": m.get("dibuat"), "oleh": m.get("oleh"),
        "catatan": m.get("catatan") or "", "rasio": m.get("rasio") or "",
        "n": hasil.get("n") or m.get("n") or 0,
        "jumlah": hasil.get("jumlah") or m.get("jumlah") or {},
        "kelas": hasil.get("kelas") or m.get("kelas") or 0,
        "per_kelas": hasil.get("per_kelas") or {},
        "resep": m.get("resep") or {},
        "diimpor": bool((m.get("resep") or {}).get("impor")),
        "contoh": contoh,
    }}


# ============================================================
# IMPOR dataset klip JADI (.zip) -> versi siap-latih
# ============================================================
# Kadang klip sudah dipotong+dilabeli+di-split+di-augmentasi DI LUAR ANNOTATE.
# Alih-alih menempel path server mentah (rawan), user mengunggah .zip berisi
# train/ + val|valid/ folder-per-kelas; dibongkar (arsip.bongkar, berbatas
# byte/entri) lalu didaftarkan apa adanya sebagai satu versi (impor_aksi) tanpa
# proses ulang. Digerbang seperti build versi: pemilik/Editor + projek video.


def _kunci_impor_aksi(user: str, ds: str) -> str:
    return f"aksi-impor:{user}:{ds}"


def _impor_zip_kerja(d: Path, zpath: Path, tmp_dir: Path, kunci: str, oleh: str,
                     kelas, negatif: str, maks_byte: int, maks_entri: int) -> None:
    """Bongkar zip di thread latar -> temukan train/val -> daftarkan versi.
    Kemajuan & galat ditulis ke _maju lewat `kunci` (dipoll peramban)."""
    try:
        staging = tmp_dir / "isi"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        arsip.bongkar(zpath, staging, maks_byte=maks_byte, maks_entri=maks_entri,
                      video=True)
        pair = impor_aksi.temukan_dataset(staging)
        if pair is None:
            raise impor_aksi.ImporTolak(
                "zip tak berisi folder train/ + val|valid/ berisi subfolder "
                "kelas .mp4")
        tr, va = pair
        klip_olah.catat_maju(kunci, jalan=True, persen=45,
                             fase_nama="Menyalin + mendaftarkan versi")
        r = impor_aksi.impor(d, tr, va, oleh=oleh, kelas=kelas, negatif=negatif)
        klip_olah.catat_maju(kunci, jalan=False, selesai=True,
                             nomor=r["nomor"], ringkas=r)
    except (impor_aksi.ImporTolak, arsip.ArsipTolak) as e:
        klip_olah.catat_maju(kunci, jalan=False, galat=str(e)[:200])
    except Exception as e:                           # noqa: BLE001
        log.exception("impor aksi zip gagal")
        klip_olah.catat_maju(kunci, jalan=False, galat=str(e)[:200])
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)   # buang zip + staging


@router.post("/api/aksi/impor")
async def aksi_impor(request: Request, ds: str = "", kelas: str = "",
                     negatif: str = "",
                     sess: Session = Depends(current_session_api),
                     settings: Settings = Depends(get_settings)):
    """Impor dataset klip jadi dari unggahan .zip sebagai versi siap-latih.

    Body = berkas .zip (dialirkan langsung ke disk, tak ditahan di memori).
    `kelas` (csv) opsional override; kosong = auto (kelas yang ada di train &
    val). Digerbang pemilik/Editor + video (_projek_video). Zip dibongkar +
    diimpor di thread latar; kemajuan di-poll lewat /api/aksi/impor/kemajuan."""
    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    kunci = _kunci_impor_aksi(sess.user, ds)
    if klip_olah.kemajuan(kunci).get("jalan"):
        return {"ok": False, "error": i18n.T("masih ada impor yang berjalan")}

    tmp_dir = d / "_impor_tmp"
    shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    zpath = tmp_dir / "impor.zip"
    maks = settings.max_zip_bytes
    size = 0
    try:
        with open(zpath, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > maks:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    return {"ok": False, "error": (
                        i18n.T(
                            "arsip terlalu besar (maks %(a1)s MB)",
                            a1=f'{settings.max_zip_mb}'))}
                f.write(chunk)
    except Exception:                                # noqa: BLE001
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    if size == 0:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return {"ok": False, "error": i18n.T("tak ada data terkirim")}

    oleh = sess.user
    kl = [k.strip() for k in kelas.split(",") if k.strip()] or None
    neg = negatif.strip()
    maks_byte = settings.max_zip_bytes * settings.zip_ratio_max
    maks_entri = settings.zip_entries_max

    def _kerja():
        _impor_zip_kerja(d, zpath, tmp_dir, kunci, oleh, kl, neg,
                         maks_byte, maks_entri)

    klip_olah.bersihkan_maju(kunci)
    klip_olah.catat_maju(kunci, jalan=True, persen=10,
                         fase_nama="Membongkar arsip")
    threading.Thread(target=_kerja, daemon=True).start()
    return {"ok": True, "mulai": True}


@router.get("/api/aksi/impor/kemajuan")
async def aksi_impor_kemajuan(ds: str = "",
                              sess: Session = Depends(current_session_api),
                              settings: Settings = Depends(get_settings)):
    """Kemajuan impor .zip untuk projek ini (polling). Kunci diturunkan dari
    user+ds di server, jadi hanya impor sendiri yang terlihat."""
    return {"ok": True, **klip_olah.kemajuan(_kunci_impor_aksi(sess.user, ds))}


def _impor_path_kerja(d: Path, sumber: Path, kunci: str, oleh: str, kelas,
                      negatif: str, maks_byte: int, maks_entri: int) -> None:
    """Impor dari PATH server: `sumber` sebuah .zip (dibongkar ke staging) atau
    folder (dicari train/val langsung). Folder sumber TAK PERNAH dihapus — itu
    data milik user di luar projek; hanya staging hasil bongkar yang dibersihkan."""
    staging = None
    try:
        if sumber.is_file() and sumber.suffix.lower() in ARSIP_EXT:
            staging = d / "_impor_tmp"
            shutil.rmtree(staging, ignore_errors=True)
            (staging / "isi").mkdir(parents=True, exist_ok=True)
            klip_olah.catat_maju(kunci, jalan=True, persen=25,
                                 fase_nama="Membongkar arsip")
            arsip.bongkar(sumber, staging / "isi", maks_byte=maks_byte,
                          maks_entri=maks_entri, video=True)
            cari = staging / "isi"
        else:
            cari = sumber
        pair = impor_aksi.temukan_dataset(cari)
        if pair is None:
            raise impor_aksi.ImporTolak(
                "di path itu tak ada folder train/ + val|valid/ berisi "
                "subfolder kelas .mp4")
        tr, va = pair
        klip_olah.catat_maju(kunci, jalan=True, persen=55,
                             fase_nama="Menyalin + mendaftarkan versi")
        r = impor_aksi.impor(d, tr, va, oleh=oleh, kelas=kelas, negatif=negatif)
        klip_olah.catat_maju(kunci, jalan=False, selesai=True,
                             nomor=r["nomor"], ringkas=r)
    except (impor_aksi.ImporTolak, arsip.ArsipTolak) as e:
        klip_olah.catat_maju(kunci, jalan=False, galat=str(e)[:200])
    except Exception as e:                           # noqa: BLE001
        log.exception("impor aksi path gagal")
        klip_olah.catat_maju(kunci, jalan=False, galat=str(e)[:200])
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)


@router.post("/api/aksi/impor-path")
async def aksi_impor_path(request: Request, ds: str = "",
                          sess: Session = Depends(current_session_api),
                          settings: Settings = Depends(get_settings)):
    """Impor dataset dari PATH di server (ADMIN saja). Body JSON {path, kelas?,
    negatif?}: `path` = folder berisi train/val ATAU sebuah .zip di server.

    Karena datanya sudah ada di mesin server, menunjuk path jauh lebih ringkas
    daripada mengunggah ratusan MB lewat peramban. Membaca path server bebas =
    hak admin (prod terbuka ke jaringan). Jalan di thread latar; kemajuan dipoll
    di /api/aksi/impor/kemajuan (kunci yang sama dengan impor .zip)."""
    if not _apakah_admin(sess, settings):
        return {"ok": False,
                "error": i18n.T("hanya admin yang boleh impor dari path server")}
    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}

    body = await bodi_json(request)
    raw = str(body.get("path") or "").strip()
    if not raw:
        return {"ok": False, "error": i18n.T("path kosong")}
    sumber = Path(raw).expanduser()
    # Toleran: kalau menunjuk langsung ke folder train/val, pakai induknya
    # (dataset ada di sampingnya).
    if sumber.is_dir() and sumber.name in ("train", "val", "valid"):
        sumber = sumber.parent
    if not sumber.exists():
        return {"ok": False, "error": i18n.T(
            "path tak ada di server: %(a1)s",
            a1=f'{raw}')}
    if sumber.is_file() and sumber.suffix.lower() not in ARSIP_EXT:
        return {"ok": False,
                "error": i18n.T("berkas harus .zip, atau tunjuk sebuah folder dataset")}

    kunci = _kunci_impor_aksi(sess.user, ds)
    if klip_olah.kemajuan(kunci).get("jalan"):
        return {"ok": False, "error": i18n.T("masih ada impor yang berjalan")}

    oleh = sess.user
    kl = [k.strip() for k in str(body.get("kelas") or "").split(",")
          if k.strip()] or None
    neg = str(body.get("negatif") or "").strip()
    maks_byte = settings.max_zip_bytes * settings.zip_ratio_max
    maks_entri = settings.zip_entries_max

    def _kerja():
        _impor_path_kerja(d, sumber, kunci, oleh, kl, neg, maks_byte, maks_entri)

    klip_olah.bersihkan_maju(kunci)
    klip_olah.catat_maju(kunci, jalan=True, persen=5, fase_nama="Menyiapkan impor")
    threading.Thread(target=_kerja, daemon=True).start()
    return {"ok": True, "mulai": True}


# ============================================================
# LANGKAH 8 — EKSPOR (unduh versi klip yang sudah dibangun)
# ============================================================
#
# Padanan /ekspor gambar, untuk klip. Versi beku .versi/vN/ (dibangun Langkah 7)
# dibungkus jadi arsip folder-per-kelas lewat export.zip_aksi. Tak ada splitting/
# augmentasi di sini — semua sudah dibekukan saat build, jadi ekspor cuma
# membungkus apa adanya (anti-bocor + valid-bersih ikut terbawa).


@router.get("/api/aksi/versi/unduh")
async def aksi_versi_unduh(ds: str = "", nomor: int = 0,
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """
    Unduh satu versi klip aksi yang sudah dibangun sebagai arsip ZIP
    (folder-per-kelas, train/valid) — Langkah 8.

    Gerbang BACA, bukan unggah: ANGGOTA boleh mengunduh keluaran latih/ekspor
    (pemilik "biarkan terbuka"), jadi _projek_aksi (boleh_lihat) yang dipakai —
    bukan boleh_unggah seperti rute membangun versi. Bukan anggota ditolak.
    Dikembalikan Response (bukan JSON {ok}): ini unduhan berkas, galatnya kode
    status + teks — unduhan lampiran biasa (bukan sandbox artifact, ini aplikasi).
    """
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return Response(err, status_code=403,
                        media_type="text/plain; charset=utf-8")
    if nomor <= 0:
        return Response(i18n.T("nomor versi tidak sah"), status_code=404,
                        media_type="text/plain; charset=utf-8")
    # Versi harus TERDAFTAR dan memang versi AKSI: versi GAMBAR hidup di .versi/
    # yang sama tetapi tata letaknya berbeda — menolaknya di sini (bukan di
    # zip_aksi saja) memberi pesan yang jelas, bukan "MANIFES tak ada".
    v = await asyncio.to_thread(versi.baca, d, nomor)
    if v is None:
        return Response(i18n.T("versi v%(a1)s tidak ada", a1=nomor),
                        status_code=404,
                        media_type="text/plain; charset=utf-8")
    if (v.get("hasil") or {}).get("jenis") != "aksi":
        return Response(i18n.T("versi v%(a1)s bukan dataset klip aksi", a1=nomor),
                        status_code=404, media_type="text/plain; charset=utf-8")

    try:
        data = await asyncio.to_thread(export.zip_aksi,
                                       klip_olah.dir_versi(d, nomor))
    except ValueError as e:
        # Terdaftar tetapi berkas hasilnya hilang (mis. sudah dibuang di disk).
        return Response(str(e), status_code=404,
                        media_type="text/plain; charset=utf-8")

    berkas = f"{safe_slug(d.name) or 'projek'}-aksi-v{nomor}.zip"
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{berkas}"',
        "Content-Length": str(len(data)),
    })


# ============================================================
# LANGKAH 9 — PELATIHAN CLASSIFIER AKSI (3 backend)
# ============================================================
#
# Padanan routers/latih.py, untuk klip. Logikanya di services/latih_aksi.py +
# latih_aksi_jalan.py (registri + subproses terlepas + kunci GPU TERPISAH +
# kemajuan dibaca dari disk). Di sini hanya terjemahan HTTP + gerbang:
#   * MULAI/BATAL: boleh_unggah (pemilik/Editor) + jenis video + aksi aktif +
#     backend yang pustakanya ADA (siap_latih_aksi) — persis seperti build versi.
#   * KEMAJUAN/DAFTAR/UNDUH BOBOT: boleh_lihat — anggota boleh menengok & mengunduh
#     keluaran latih (pemilik "biarkan terbuka"), bukan cuma pemilik.


@router.get("/api/aksi/latih/bahan")
async def aksi_latih_bahan(ds: str = "",
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """Semua bahan form latih aksi sekaligus: versi aksi yang siap, backend yang
    terpasang (+ alasan yang tidak), dan parameter bawaan per backend.

    Dikirim sekali, bukan tiga permintaan: form tak bisa digambar setengah, dan
    menampilkan backend yang pustakanya kurang hanya menuntun orang ke kegagalan
    beberapa detik kemudian — siap_latih_aksi memutuskannya di sini."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    daftar_versi = await asyncio.to_thread(_versi_aksi, d)
    siap = await asyncio.to_thread(latih_aksi.siap_latih_aksi)
    return {"ok": True, "versi": daftar_versi, "backend": siap,
            "batas": {k: list(v) for k, v in latih_aksi.BATAS.items()},
            "boleh_latih": tugas.boleh_unggah(tdata, sess.user)}


@router.get("/api/aksi/latih/daftar")
async def aksi_latih_daftar(ds: str = "",
                            sess: Session = Depends(current_session_api),
                            settings: Settings = Depends(get_settings)):
    """Semua training aksi projek ini + statistik GPU/RAM (render awal + poll)."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True,
            "daftar": await asyncio.to_thread(latih_aksi.daftar, d),
            "statistik": await asyncio.to_thread(latih_aksi.statistik)}


# Padanan poll ringkas; namanya cocok dengan rencana C.9 ("kemajuan"). Isinya
# sama dengan daftar (status dibaca dari disk, jadi satu sumber), supaya peramban
# cukup memanggil satu rute selama training berjalan.
@router.get("/api/aksi/latih/kemajuan")
async def aksi_latih_kemajuan(ds: str = "",
                              sess: Session = Depends(current_session_api),
                              settings: Settings = Depends(get_settings)):
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True,
            "daftar": await asyncio.to_thread(latih_aksi.daftar, d),
            "statistik": await asyncio.to_thread(latih_aksi.statistik)}


@router.get("/api/aksi/latih/rincian")
async def aksi_latih_rincian(ds: str = "", nomor: int = 0,
                             sess: Session = Depends(current_session_api),
                             settings: Settings = Depends(get_settings)):
    """Rincian satu run training aksi untuk panel detail: status + kurva akurasi
    per-epoch (results.csv) + ekor log. Gerbang baca (anggota), padanan panel
    Rincian training gambar."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    st = await asyncio.to_thread(latih_aksi.status, d, int(nomor))
    if not st:
        return {"ok": False, "error": i18n.T("training tidak ada")}
    rundir = latih_aksi.dir_latih(d, int(nomor))
    csv = await asyncio.to_thread(latih_aksi.baca_hasil_csv, rundir)
    log = await asyncio.to_thread(latih_aksi.ekor_log, d, int(nomor), 150)
    return {"ok": True, "rincian": {**st, "kurva": csv.get("kurva") or [], "log": log}}


@router.post("/api/aksi/latih/mulai")
async def aksi_latih_mulai(request: Request, ds: str = "",
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """
    Mulai satu training classifier aksi (subproses terlepas, lajur GPU sendiri).

    Bodi JSON: {versi, backend: videomae|slowfast|posec3d, par: {epochs, batch}}.
    Gerbang: boleh_unggah (pemilik/Editor, lewat _projek_video) + aksi aktif +
    backend yang pustakanya ADA. Versi WAJIB sudah terbangun. Penjaga mulai-ganda
    menolak kalau masih ada training aksi berjalan — satu kartu, satu lajur.
    """
    # boleh_unggah + jenis video.
    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    tdata = await asyncio.to_thread(tugas.baca_projek, d, settings.uploads_root)
    if not tugas.aksi_aktif(tdata):
        return {"ok": False, "error": i18n.T(
            "projek ini belum punya daftar kelas aksi")}

    body = await bodi_json(request)
    backend = str(body.get("backend") or "").strip().lower()
    if backend not in latih_aksi.BACKEND:
        return {"ok": False,
                "error": i18n.T(
                    "backend harus salah satu dari %(a1)s",
                    a1=f'{tuple(latih_aksi.BACKEND)}')}
    # Kesiapan backend diperiksa DULU: tolak sebelum registri dibuat, bukan
    # setelah subprosesnya jatuh di baris import (folder .latih tak terisi
    # training yang tak pernah bisa jalan).
    siap = await asyncio.to_thread(latih_aksi.siap_latih_aksi)
    if not siap[backend]["siap"]:
        return {"ok": False, "error": siap[backend]["alasan"]}

    nomor_versi = int(body.get("versi") or 0)
    v = await asyncio.to_thread(versi.baca, d, nomor_versi)
    if v is None or (v.get("hasil") or {}).get("jenis") != "aksi":
        return {"ok": False, "error": i18n.T(
            "versi v%(a1)s bukan dataset klip aksi yang terbangun",
            a1=f'{nomor_versi}')}
    if not await asyncio.to_thread(latih_aksi.versi_aksi_siap, d, nomor_versi):
        return {"ok": False,
                "error": i18n.T(
                    "versi v%(a1)s belum terbangun (aksi.yaml / klip train tak ada). "
                    "Bangun dulu versinya",
                    a1=f'{nomor_versi}')}

    if await asyncio.to_thread(latih_aksi.ada_yang_jalan, d):
        return {"ok": False, "error": i18n.T(
            "masih ada training aksi yang berjalan. Tunggu atau hentikan dulu")}

    try:
        isi = await asyncio.to_thread(
            latih_aksi.siapkan, d, versi_nomor=nomor_versi, backend=backend,
            par=body.get("par") or {}, oleh=sess.user,
            nama=str(body.get("nama") or ""), catatan=str(body.get("catatan") or ""))
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    try:
        await asyncio.to_thread(latih_aksi.jalankan, d, isi["nomor"])
    except Exception as e:                        # noqa: BLE001
        await asyncio.to_thread(latih_aksi.perbarui, d, isi["nomor"],
                                keadaan="gagal", galat=str(e)[:200])
        return {"ok": False, "error": str(e)[:200]}
    return {"ok": True, "nomor": isi["nomor"], "backend": backend}


@router.post("/api/aksi/latih/batal")
async def aksi_latih_batal(ds: str = "", nomor: int = 0,
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """Hentikan satu training aksi. Hak sama dengan memulainya (pemilik/Editor)."""
    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    await asyncio.to_thread(latih_aksi.batalkan, d, nomor)
    return {"ok": True}


@router.get("/aksi/latih/bobot")
async def aksi_latih_bobot(ds: str = "", nomor: int = 0, jenis: str = "best",
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """Unduh best.pt / last.pt satu training aksi.

    Gerbang BACA (anggota boleh — "biarkan terbuka"), bukan unggah: pola yang
    sama dengan unduh versi. Dikembalikan Response (unduhan lampiran), galatnya
    kode status."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return Response(status_code=403)
    if jenis not in ("best", "last"):
        return Response(status_code=400)
    p = latih_aksi.dir_latih(d, nomor) / "weights" / f"{jenis}.pt"
    if not p.exists():
        return Response(status_code=404)
    isi = await asyncio.to_thread(p.read_bytes)
    nama = f"A{nomor}-{jenis}.pt"
    return Response(isi, media_type="application/octet-stream",
                    headers={"Content-Disposition":
                             f'attachment; filename="{nama}"'})


# ============================================================
# LANGKAH 10 — EVALUASI CLASSIFIER AKSI (confusion matrix + metrik)
# ============================================================
#
# Padanan /api/latih/evaluasi untuk klip. Logikanya di services/eval_aksi.py +
# eval_aksi_jalan.py (prediksi valid -> metrik murni numpy -> metrik.json +
# confusion.png, subproses terlepas di LAJUR GPU AKSI yang sama dengan training).
# Gerbang di sini:
#   * MULAI: boleh_unggah (pemilik/Editor) — menjalankan kerja GPU, sama hak
#     dengan memulai training. Menuntut training yang SUDAH punya best.pt.
#   * KEMAJUAN/HASIL/GAMBAR: boleh_lihat — anggota boleh menengok hasil ukur
#     (pemilik "biarkan terbuka"), seperti unduh bobot/versi.


@router.post("/api/aksi/eval/mulai")
async def aksi_eval_mulai(ds: str = "", nomor: int = 0,
                          sess: Session = Depends(current_session_api),
                          settings: Settings = Depends(get_settings)):
    """Mulai evaluasi satu training aksi (subproses terlepas, lajur GPU aksi).

    Hak sama dengan memulai training (boleh_unggah lewat _projek_video): eval
    memakai GPU. Training WAJIB sudah selesai (punya best.pt). Penjaga mulai-ganda
    menolak kalau evaluasi untuk nomor ini masih berjalan."""
    d, err = _projek_video(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    tdata = await asyncio.to_thread(tugas.baca_projek, d, settings.uploads_root)
    if not tugas.aksi_aktif(tdata):
        return {"ok": False, "error": i18n.T(
            "projek ini belum punya daftar kelas aksi")}
    if await asyncio.to_thread(latih_aksi.baca, d, nomor) is None:
        return {"ok": False, "error": i18n.T(
            "training A%(a1)s tidak ada",
            a1=f'{nomor}')}
    try:
        await asyncio.to_thread(eval_aksi.jalankan, d, nomor)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:                        # noqa: BLE001
        return {"ok": False, "error": str(e)[:200]}
    return {"ok": True, "nomor": nomor}


@router.get("/api/aksi/eval/kemajuan")
async def aksi_eval_kemajuan(ds: str = "", nomor: int = 0,
                             sess: Session = Depends(current_session_api),
                             settings: Settings = Depends(get_settings)):
    """Keadaan + hasil evaluasi satu training (status dibaca dari disk)."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True,
            "eval": await asyncio.to_thread(eval_aksi.status, d, nomor)}


@router.get("/api/aksi/eval/hasil")
async def aksi_eval_hasil(ds: str = "", nomor: int = 0,
                          sess: Session = Depends(current_session_api),
                          settings: Settings = Depends(get_settings)):
    """Metrik evaluasi mentah (sama isinya dengan kemajuan, dinamai eksplisit
    seperti kontrak Langkah 10 — satu sumber, status dari disk)."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True,
            "eval": await asyncio.to_thread(eval_aksi.status, d, nomor)}


@router.get("/aksi/eval/gambar")
async def aksi_eval_gambar(ds: str = "", nomor: int = 0,
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """Sajikan confusion.png satu evaluasi. Gerbang BACA (anggota boleh —
    "biarkan terbuka"), seperti /latih/grafik. Response gambar, galatnya kode
    status."""
    d, tdata, err = _projek_aksi(sess, settings, ds)
    if err:
        return Response(status_code=403)
    p = latih_aksi.dir_latih(d, nomor) / "confusion.png"
    if not p.exists():
        return Response(status_code=404)
    isi = await asyncio.to_thread(p.read_bytes)
    return Response(isi, media_type="image/png",
                    headers={"Cache-Control": "no-store"})
