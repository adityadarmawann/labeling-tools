"""
Rute halaman Training.

Sama seperti router lain di sini, berkas ini TIDAK memuat logika: ia
menerjemahkan HTTP saja. Yang memutuskan ada di services/latih.py — termasuk
parameter v14 dan sinkronisasi warnanya, yang terlalu mahal untuk tersebar di
dua tempat.
"""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from ..config import Settings, get_settings
from ..deps import bodi_json, current_session, current_session_api
from ..log import catat
from ..services import latih as svc
from ..services import latih_kaggle as svc_kaggle
from ..services import latih_server as svc_server
from ..services import nama_bobot
from ..services import projek, tugas as svc_tugas, versi as svc_versi
from ..security import is_admin, load_users
from ..session import Session
from ..templating import templates
from .. import i18n

router = APIRouter()
_log = catat("labelapp.latih")


class _Tolak(Exception):
    """Dilempar saat aksi khusus-admin diminta non-admin (ditangkap -> {ok:False})."""


def _wajib_admin(sess: Session, settings: Settings) -> None:
    users = load_users(settings.users_file)
    if not is_admin(users, sess.user):
        raise _Tolak("aksi ini hanya untuk admin")


def _apakah_admin(sess: Session, settings: Settings) -> bool:
    return is_admin(load_users(settings.users_file), sess.user)


def _projek(sess: Session, settings: Settings, ds: str) -> Path | None:
    return projek.temukan(settings.uploads_root, sess.user, ds)


@router.get("/latih", response_class=HTMLResponse)
async def halaman(request: Request, ds: str = "",
                  sess: Session = Depends(current_session),
                  settings: Settings = Depends(get_settings)):
    d = _projek(sess, settings, ds)
    if d is None:
        return RedirectResponse("/pilih", status_code=303)
    # Projeknya dibuka di sesi ini, sama seperti /versi. Tanpa ini, masuk ke
    # halaman ini langsung dari sidebar membuat rute lain menjawab "belum ada
    # dataset terbuka" pada projek yang jelas-jelas sedang dilihat.
    if str(sess.src or "") != str(d):
        await asyncio.to_thread(sess.load, d)

    pr = await asyncio.to_thread(projek.konteks, d, settings.uploads_root,
                                 sess.user)
    tdata = svc_tugas.baca_projek(d, settings.uploads_root)
    # Akun Kaggle PER-USER: kesiapan & daftar akun milik user yang login.
    kaggle_siap, _ = svc_kaggle.siap_user(settings, sess.user)
    return templates.TemplateResponse(request, "latih.html", {
        "sess": sess, "projek": pr, "pr": pr, "aktif": "latih",
        "boleh_kelola": svc_tugas.boleh_kelola(tdata, sess.user),
        # Pilihan "Jalankan di: Kaggle" hanya muncul kalau backend terkonfigurasi.
        "kaggle_siap": kaggle_siap,
        "kaggle_akun": svc_kaggle.ringkas_akun_user(settings, sess.user),
        # Pilihan "Jalankan di: Server GPU lain" hanya kalau host+kunci disetel.
        "server_siap": svc.siap_server(settings)[0],
        # Server boleh RF-DETR kalau env rfdetr remote (remote_py_rfdetr) disetel.
        "server_rfdetr_siap": svc.siap_server_rfdetr(settings)[0],
        "server_nama": settings.remote_nama,
        # Panel "Monitor akun (semua user)" hanya untuk admin.
        "admin": _apakah_admin(sess, settings),
    })


@router.get("/api/latih/bahan")
async def bahan(sess: Session = Depends(current_session_api),
                settings: Settings = Depends(get_settings)):
    """Semua yang dibutuhkan form: versi, bobot, preset, batas.

    Dikirim sekali sebagai satu jawaban, bukan lima permintaan terpisah:
    formnya tidak bisa digambar setengah, dan lima permintaan berarti lima
    kesempatan tampilannya tampil timpang.
    """
    d = sess.src
    if not d:
        return {"ok": False, "error": i18n.T("belum ada projek terbuka")}
    from ..services import buatversi, olah

    daftar_versi = await asyncio.to_thread(svc_versi.daftar, Path(d))
    kat = olah.katalog_json()["aug"]
    versi_siap = []
    for v in daftar_versi:
        n = v.get("nomor")
        penuh = await asyncio.to_thread(svc_versi.baca, Path(d), n) or v
        yaml = buatversi.dir_versi(Path(d), n) / "data.yaml"
        h = penuh.get("hasil") or {}
        versi_siap.append({
            "nomor": n,
            "dibuat": penuh.get("dibuat"),
            "catatan": penuh.get("catatan") or "",
            # Tanpa data.yaml versinya tidak bisa dilatih — biasanya karena
            # dibuat sebelum ekspor YOLO ada, atau berkasnya sudah dibuang.
            "siap": yaml.exists(),
            # Alasannya DIKIRIM, tidak cuma disimpulkan di klien. Versi yang
            # tersaring diam-diam membuat orang mencari versi yang jelas-jelas
            # ada di halaman Versi, lalu menyimpulkan halaman Training rusak.
            # Folder yang berisi tapi tanpa data.yaml = pembuatannya terputus;
            # folder yang tidak ada sama sekali = versi lama yang hanya
            # membekukan pembagian, tanpa berkas hasil.
            "alasan": ("" if yaml.exists() else
                       ("hasilnya tidak lengkap, pembuatannya terputus"
                        if yaml.parent.is_dir() and any(yaml.parent.iterdir())
                        else "tidak punya berkas hasil, hanya membekukan pembagian")),
            "jumlah": h.get("jumlah") or penuh.get("jumlah") or {},
            "kelas": h.get("per_kelas") or {},
            "negatif": h.get("negatif", 0),
            "jenis": h.get("jenis") or "",
            "warna": svc.periksa_warna(penuh, kat),
        })
    siap, alasan = svc.siap_latih()
    # Kesiapan & akun Kaggle PER-USER (milik user yang login).
    kaggle_siap, kaggle_alasan = svc_kaggle.siap_user(settings, sess.user)
    return {"ok": True, "siap": siap, "alasan": alasan,
            # Kesiapan backend Kaggle terpisah: server CPU bisa saja tak bisa
            # melatih lokal (siap=False) tapi tetap boleh offload ke Kaggle.
            "kaggle_siap": kaggle_siap, "kaggle_alasan": kaggle_alasan,
            # Paket kaggle ADA di server (walau user belum punya akun) -> tetap
            # tawarkan panel kelola akun supaya bisa menambah akun pertama.
            "kaggle_mungkin": svc_kaggle.paket_ada(),
            # Backend "Server GPU lain" (offload SSH): siap kalau host+kunci disetel.
            "server_siap": svc.siap_server(settings)[0],
            # Server boleh RF-DETR kalau env rfdetr remote (remote_py_rfdetr) disetel.
            "server_rfdetr_siap": svc.siap_server_rfdetr(settings)[0],
            "server_nama": settings.remote_nama,
            # Admin: boleh membuka panel "Monitor akun (semua user)".
            "admin": _apakah_admin(sess, settings),
            # Status tiap akun milik user ini (jam terpakai 7-hari, sisa, habis,
            # utama, token dimask) — supaya form bisa menampilkannya.
            "kaggle_akun": await asyncio.to_thread(
                svc_kaggle.ringkas_akun_user, settings, sess.user),
            "versi": versi_siap,
            "bobot": await asyncio.to_thread(svc.bobot_tersedia),
            # Registry preset untuk selektor "Jenis preset" di form. `preset`
            # (par bawaan) dipertahankan untuk render awal; `preset_daftar`
            # memberi semua pilihan + penjelasan awam + apakah pakai toggle warna.
            "preset": svc.preset_par(svc.PRESET_BAWAAN),
            "preset_daftar": [
                {"id": k, "nama": i18n.T(v["nama"]),
                 "jelas": i18n.T(v["jelas"]),
                 "warna": v["warna"], "par": v["par"]}
                for k, v in svc.PRESET.items()],
            "preset_bawaan": svc.PRESET_BAWAAN,
            "batas": {k: list(v) for k, v in svc.BATAS.items()},
            "tugas": list(svc.TUGAS),
            # Arsitektur training (YOLO / RF-DETR) + hyperparameter khusus RF-DETR,
            # untuk selektor "Arsitektur" di form (S5).
            "arsitektur": list(svc.ARSITEKTUR),
            "rfdetr_siap": svc.siap_rfdetr()[0],
            "rfdetr_alasan": svc.siap_rfdetr()[1],
            "rfdetr_model": list(svc.RFDETR_MODEL),
            "preset_rfdetr": svc.PRESET_RFDETR,
            "batas_rfdetr": {k: list(v) for k, v in svc.BATAS_RFDETR.items()},
            "maskrcnn_siap": svc.siap_maskrcnn()[0],
            "maskrcnn_alasan": svc.siap_maskrcnn()[1],
            "maskrcnn_model": list(svc.MASKRCNN_MODEL),
            "preset_maskrcnn": svc.PRESET_MASKRCNN,
            "batas_maskrcnn": {k: list(v) for k, v in svc.BATAS_MASKRCNN.items()}}


@router.get("/api/latih/daftar")
async def daftar(sess: Session = Depends(current_session_api)):
    if not sess.src:
        return {"ok": False, "error": i18n.T("belum ada projek terbuka")}
    d = Path(sess.src)
    return {"ok": True,
            "daftar": await asyncio.to_thread(svc.daftar, d),
            "statistik": await asyncio.to_thread(svc.statistik)}


@router.post("/api/latih/mulai")
async def mulai(request: Request,
                sess: Session = Depends(current_session_api),
                settings: Settings = Depends(get_settings)):
    if not sess.src:
        return {"ok": False, "error": i18n.T("belum ada projek terbuka")}
    d = Path(sess.src)
    tdata = svc_tugas.baca_projek(d, settings.uploads_root)
    if not svc_tugas.boleh_kelola(tdata, sess.user):
        return {"ok": False, "error": i18n.T("hanya pemilik projek yang boleh melatih")}

    body = await bodi_json(request)
    # DI MANA dijalankan. "kaggle" meng-offload ke GPU Kaggle lewat API — maka
    # server ini TIDAK perlu ultralytics/GPU lokal; yang diperiksa justru apakah
    # akun Kaggle terkonfigurasi. "lokal" (bawaan) tetap menuntut siap_latih().
    backend = str(body.get("backend") or "lokal").strip().lower()
    if backend not in ("lokal", "kaggle", "server"):
        backend = "lokal"
    # Preset (resep augmentasi+hyperparameter): "rvm" (SmartBin) / "olahraga"
    # (Basket). Berlaku untuk seluruh kiriman; divalidasi di siapkan().
    preset = svc.preset_sah(str(body.get("preset") or "rvm").strip().lower())
    # Arsitektur: "yolo" (default) / "rfdetr". RF-DETR hanya LOKAL untuk sekarang
    # (Kaggle-RF-DETR menyusul); gerbang kesiapannya pun beda (butuh paket rfdetr).
    arsitektur = svc.arsitektur_sah(str(body.get("arsitektur") or "yolo").strip().lower())
    rfdetr_model = str(body.get("rfdetr_model") or "").strip().lower()
    rfdetr_multigpu = bool(body.get("rfdetr_multigpu"))   # saklar T4x2 (Kaggle), default mati
    maskrcnn_model = str(body.get("maskrcnn_model") or "").strip().lower()
    if backend == "server":
        # Offload ke GPU server LAIN lewat SSH. Server ini tak perlu GPU lokal --
        # yang diperiksa konfigurasi remote. Remote melayani YOLO, dan RF-DETR
        # kalau env rfdetr-nya disetel (remote_py_rfdetr). Mask R-CNN remote belum.
        if arsitektur == "maskrcnn":
            return {"ok": False,
                    "error": i18n.T(
                        "backend Server mendukung YOLO dan RF-DETR; pilih PC ini untuk "
                        "Mask R-CNN")}
        if arsitektur == "rfdetr":
            siap, alasan = svc.siap_server_rfdetr(settings)
        else:
            siap, alasan = svc.siap_server(settings)
    elif backend == "kaggle":
        # RF-DETR di Kaggle: kernelnya pip-install rfdetr sendiri, jadi server
        # ini TIDAK perlu rfdetr lokal — cukup akun Kaggle user ini terkonfigurasi.
        siap, alasan = svc_kaggle.siap_user(settings, sess.user)
    elif arsitektur == "rfdetr":
        siap, alasan = svc.siap_rfdetr()
    elif arsitektur == "maskrcnn":
        siap, alasan = svc.siap_maskrcnn()
    else:
        siap, alasan = svc.siap_latih()
    if not siap:
        return {"ok": False, "error": alasan}

    nomor_versi = int(body.get("versi") or 0)
    v = await asyncio.to_thread(svc_versi.baca, d, nomor_versi)
    if v is None:
        return {"ok": False, "error": i18n.T(
            "versi v%(a1)s tidak ada",
            a1=f'{nomor_versi}')}

    from ..services import buatversi, olah

    if not (buatversi.dir_versi(d, nomor_versi) / "data.yaml").exists():
        return {"ok": False,
                "error": i18n.T(
                    "versi v%(a1)s tidak punya data.yaml, jadi tidak bisa dilatih",
                    a1=f'{nomor_versi}')}

    # BATCH: satu permintaan boleh membawa beberapa training sekaligus, dan
    # semuanya masuk antrean yang sama. Itu yang membuat "coba tiga setelan
    # lalu bandingkan" bisa ditinggal semalam.
    antrian = body.get("batch") or [body]
    if not isinstance(antrian, list) or not antrian:
        return {"ok": False, "error": i18n.T("daftar batch kosong")}
    if len(antrian) > 12:
        return {"ok": False, "error": i18n.T("maksimal 12 training sekali kirim")}

    kat = olah.katalog_json()["aug"]
    dibuat = []
    for satu in antrian:
        # Mode boleh ditentukan per percobaan — itu yang membuat satu antrean
        # bisa membandingkan "bergantung warna" lawan "tidak" dari versi yang
        # sama. Kalau tidak disebut, dipakai mode versinya.
        from ..services import mode_warna as mw

        minta_mode = (satu.get("mode_warna") or "").strip().lower()
        warna = svc.periksa_warna(v, kat)
        if minta_mode in mw.MODE and minta_mode != warna.get("mode"):
            warna = {**warna, "mode": minta_mode,
                     "saran": mw.par_latih(minta_mode),
                     "asal_versi": warna.get("mode"),
                     "pesan": warna.get("pesan", "")}
        try:
            isi = await asyncio.to_thread(
                svc.siapkan, d,
                nama=str(satu.get("nama") or ""),
                versi_nomor=nomor_versi,
                tugas=str(satu.get("tugas") or "segment"),
                bobot=str(satu.get("bobot") or ""),
                par=satu.get("par") or {},
                oleh=sess.user,
                catatan=str(satu.get("catatan") or ""),
                warna=warna, backend=backend, preset=preset,
                arsitektur=arsitektur,
                rfdetr_model=str(satu.get("rfdetr_model") or rfdetr_model),
                rfdetr_multigpu=rfdetr_multigpu,
                maskrcnn_model=str(satu.get("maskrcnn_model") or maskrcnn_model))
        except ValueError as e:
            return {"ok": False, "error": str(e), "dibuat": dibuat}
        try:
            await asyncio.to_thread(svc.jalankan, d, isi["nomor"])
        except Exception as e:                   # noqa: BLE001
            _log.exception("gagal meluncurkan training")
            await asyncio.to_thread(svc.perbarui, d, isi["nomor"],
                                    keadaan="gagal", galat=str(e)[:200])
            return {"ok": False, "error": str(e)[:200], "dibuat": dibuat}
        dibuat.append(isi["nomor"])
    return {"ok": True, "dibuat": dibuat}


@router.post("/api/latih/lanjut")
async def lanjut(request: Request,
                 sess: Session = Depends(current_session_api),
                 settings: Settings = Depends(get_settings)):
    """Training LANJUTAN: mulai training baru dengan bobot awal dari best.pt /
    last.pt sebuah training yang sudah ada, mewarisi seluruh setelannya (versi,
    tugas, hsv, mode warna) dan hanya mengganti jumlah epoch.

    Titik awalnya bobot training sumber di projek ini sendiri — bukan path bebas
    dari klien — jadi tak ada berkas .pt sembarang yang bisa dimuat lewat sini.
    """
    if not sess.src:
        return {"ok": False, "error": i18n.T("belum ada projek terbuka")}
    d = Path(sess.src)
    tdata = svc_tugas.baca_projek(d, settings.uploads_root)
    if not svc_tugas.boleh_kelola(tdata, sess.user):
        return {"ok": False, "error": i18n.T("hanya pemilik projek yang boleh melatih")}
    body = await bodi_json(request)
    dari = int(body.get("dari") or 0)
    jenis = "last" if str(body.get("jenis") or "best").lower() == "last" else "best"
    epochs = int(body.get("epochs") or 0)

    from ..services import buatversi

    sumber = await asyncio.to_thread(svc.baca, d, dari)
    if sumber is None:
        return {"ok": False, "error": i18n.T(
            "training L%(a1)s tidak ada",
            a1=f'{dari}')}
    # Versi sumbernya harus masih bisa dilatih (data.yaml-nya ada) — kelasnya
    # harus cocok dengan model yang dilanjutkan.
    versi_nomor = int(sumber.get("versi") or 0)
    if not (buatversi.dir_versi(d, versi_nomor) / "data.yaml").exists():
        return {"ok": False,
                "error": i18n.T(
                    "versi v%(a1)s (sumber L%(a2)s) tak punya data.yaml, jadi tak bisa "
                    "dilanjutkan",
                    a1=f'{versi_nomor}', a2=f'{dari}')}
    arsitektur = svc.arsitektur_sah(sumber.get("arsitektur") or "yolo")

    # ---- RF-DETR: lanjut = RESUME SEJATI dari last.ckpt sumber (state penuh:
    # optimizer+scheduler+epoch). epochs = TOTAL baru (> epoch sumber); Lightning
    # melanjutkan current_epoch -> max_epochs. Inherit backend sumbernya supaya
    # model yang dilatih di Kaggle dilanjutkan di Kaggle, yang lokal di lokal. --
    if arsitektur == "rfdetr":
        backend = sumber.get("backend") or "lokal"
        if backend == "kaggle":
            siap, alasan = svc_kaggle.siap_user(settings, sess.user)
        else:
            siap, alasan = svc.siap_rfdetr()
        if not siap:
            return {"ok": False, "error": alasan}
        src_ckpt = svc.dir_latih(d, dari) / "rfdetr" / "last.ckpt"
        if not src_ckpt.exists():
            return {"ok": False,
                    "error": i18n.T(
                        "training L%(a1)s belum punya checkpoint penuh "
                        "(rfdetr/last.ckpt) untuk dilanjutkan",
                        a1=f'{dari}')}
        src_epochs = int((sumber.get("par") or {}).get("epochs") or 0)
        if epochs <= src_epochs:
            return {"ok": False,
                    "error": i18n.T(
                        "epoch lanjutan (%(a1)s) harus lebih besar dari epoch sumber "
                        "(%(a2)s) — RF-DETR melanjutkan sampai total epoch ini, bukan "
                        "menambah dari awal",
                        a1=f'{epochs}', a2=f'{src_epochs}')}
        par = dict(sumber.get("par") or {})
        par["epochs"] = epochs
        nama = str(body.get("nama") or "").strip() \
            or f"{sumber.get('nama') or f'L{dari}'} lanjutan"
        catatan = str(body.get("catatan") or "").strip() \
            or f"Lanjutan RF-DETR dari L{dari} (resume, {src_epochs} -> {epochs} epoch)"
        try:
            isi = await asyncio.to_thread(
                svc.siapkan, d, nama=nama, versi_nomor=versi_nomor,
                tugas="detect", bobot="", par=par, oleh=sess.user, catatan=catatan,
                warna={}, lanjut_dari=dari, preset=sumber.get("preset") or "rvm",
                arsitektur="rfdetr", rfdetr_model=sumber.get("rfdetr_model") or "nano",
                backend=backend)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        # Semai checkpoint penuh + epoch kumulatif supaya worker (lokal maupun
        # Kaggle) MELANJUTKAN dari sini, bukan dari nol.
        new_dl = svc.dir_latih(d, isi["nomor"])

        def _semai():
            (new_dl / "rfdetr").mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_ckpt, new_dl / "rfdetr" / "last.ckpt")

        await asyncio.to_thread(_semai)
        await asyncio.to_thread(svc.perbarui, d, isi["nomor"],
                                kaggle={"epochs_done": src_epochs, "leg": 0})
        try:
            await asyncio.to_thread(svc.jalankan, d, isi["nomor"])
        except Exception as e:                       # noqa: BLE001
            _log.exception("gagal meluncurkan lanjutan RF-DETR")
            await asyncio.to_thread(svc.perbarui, d, isi["nomor"],
                                    keadaan="gagal", galat=str(e)[:200])
            return {"ok": False, "error": str(e)[:200]}
        return {"ok": True, "nomor": isi["nomor"], "dari": dari}

    # ---- Mask R-CNN: resume SEJATI dari maskrcnn/last.ckpt (model+optimizer+
    # epoch). epochs = TOTAL baru (> epoch sumber). Lokal saja untuk sekarang. --
    if arsitektur == "maskrcnn":
        siap, alasan = svc.siap_maskrcnn()
        if not siap:
            return {"ok": False, "error": alasan}
        src_ckpt = svc.dir_latih(d, dari) / "maskrcnn" / "last.ckpt"
        if not src_ckpt.exists():
            return {"ok": False,
                    "error": i18n.T(
                        "training L%(a1)s belum punya checkpoint penuh "
                        "(maskrcnn/last.ckpt) untuk dilanjutkan",
                        a1=f'{dari}')}
        src_epochs = int((sumber.get("par") or {}).get("epochs") or 0)
        if epochs <= src_epochs:
            return {"ok": False,
                    "error": i18n.T(
                        "epoch lanjutan (%(a1)s) harus lebih besar dari epoch sumber "
                        "(%(a2)s) — Mask R-CNN melanjutkan sampai total epoch ini, "
                        "bukan menambah dari awal",
                        a1=f'{epochs}', a2=f'{src_epochs}')}
        par = dict(sumber.get("par") or {})
        par["epochs"] = epochs
        nama = str(body.get("nama") or "").strip() \
            or f"{sumber.get('nama') or f'L{dari}'} lanjutan"
        catatan = str(body.get("catatan") or "").strip() \
            or f"Lanjutan Mask R-CNN dari L{dari} ({src_epochs} -> {epochs} epoch)"
        try:
            isi = await asyncio.to_thread(
                svc.siapkan, d, nama=nama, versi_nomor=versi_nomor,
                tugas="segment", bobot="", par=par, oleh=sess.user, catatan=catatan,
                warna={}, lanjut_dari=dari, preset=sumber.get("preset") or "rvm",
                arsitektur="maskrcnn",
                maskrcnn_model=sumber.get("maskrcnn_model") or "r50v2",
                backend="lokal")
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        new_dl = svc.dir_latih(d, isi["nomor"])

        def _semai_mr():
            (new_dl / "maskrcnn").mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_ckpt, new_dl / "maskrcnn" / "last.ckpt")

        await asyncio.to_thread(_semai_mr)
        try:
            await asyncio.to_thread(svc.jalankan, d, isi["nomor"])
        except Exception as e:                       # noqa: BLE001
            _log.exception("gagal meluncurkan lanjutan Mask R-CNN")
            await asyncio.to_thread(svc.perbarui, d, isi["nomor"],
                                    keadaan="gagal", galat=str(e)[:200])
            return {"ok": False, "error": str(e)[:200]}
        return {"ok": True, "nomor": isi["nomor"], "dari": dari}

    # ---- YOLO: warm-start dari best.pt/last.pt (perilaku lama, tak berubah) ----
    siap, alasan = svc.siap_latih()
    if not siap:
        return {"ok": False, "error": alasan}
    bobot = await asyncio.to_thread(svc.bobot_training, d, dari, jenis)
    if bobot is None:
        return {"ok": False,
                "error": i18n.T(
                    "training L%(a1)s belum punya %(a2)s.pt untuk dilanjutkan",
                    a1=f'{dari}', a2=f'{jenis}')}
    # Warisi par sumber apa adanya, ganti hanya epochs. Semua yang lain —
    # imgsz, lr, hsv, batch — dibiarkan sama supaya lanjutan benar-benar
    # menyambung setelan yang sama, bukan training baru yang menyaru.
    par = dict(sumber.get("par") or {})
    if epochs:
        par["epochs"] = epochs
    nama = str(body.get("nama") or "").strip() or f"{sumber.get('nama') or f'L{dari}'} lanjutan"
    catatan = str(body.get("catatan") or "").strip() \
        or f"Lanjutan dari L{dari} ({jenis}.pt, epoch {sumber.get('par',{}).get('epochs','?')})"
    try:
        isi = await asyncio.to_thread(
            svc.siapkan, d, nama=nama, versi_nomor=versi_nomor,
            tugas=str(sumber.get("tugas") or "segment"), bobot=str(bobot),
            par=par, oleh=sess.user, catatan=catatan,
            warna=sumber.get("warna") or {}, lanjut_dari=dari,
            preset=sumber.get("preset") or "rvm")
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    try:
        await asyncio.to_thread(svc.jalankan, d, isi["nomor"])
    except Exception as e:                           # noqa: BLE001
        _log.exception("gagal meluncurkan training lanjutan")
        await asyncio.to_thread(svc.perbarui, d, isi["nomor"],
                                keadaan="gagal", galat=str(e)[:200])
        return {"ok": False, "error": str(e)[:200]}
    return {"ok": True, "nomor": isi["nomor"], "dari": dari}


@router.post("/api/latih/sambung-server")
async def sambung_server(nomor: int = 0,
                         sess: Session = Depends(current_session_api),
                         settings: Settings = Depends(get_settings)):
    """Tempel kembali ke training SERVER yang masih berjalan di mesin remote.

    Training di backend ini dijalankan di GPU mesin lain; yang ada di sini
    hanya penarik yang menyalin results.csv dan bobot tiap 15 detik. Kalau
    penarik itu mati -- mesin dimulai ulang, prosesnya terbunuh, atau jaringan
    putus lebih dari sepuluh menit -- training di sana JALAN TERUS sementara
    di sini runnya tertulis "hilang". Sebelum ada rute ini, hasilnya hanya
    bisa diambil manual lewat SSH, padahal lokasinya sudah tercatat rapi.

    Beda dari /lanjut yang membuat training BARU dari bobot: ini tidak melatih
    apa pun, ia cuma mulai mendengarkan lagi.
    """
    if not sess.src:
        return {"ok": False, "error": i18n.T("belum ada projek terbuka")}
    d = Path(sess.src)
    tdata = svc_tugas.baca_projek(d, settings.uploads_root)
    if not svc_tugas.boleh_kelola(tdata, sess.user):
        return {"ok": False, "error": i18n.T("hanya pemilik projek yang boleh")}
    rek = await asyncio.to_thread(svc.baca, d, nomor)
    if rek is None:
        return {"ok": False, "error": i18n.T(
            "training L%(a1)s tidak ada",
            a1=f'{nomor}')}
    if rek.get("backend") != "server":
        return {"ok": False,
                "error": i18n.T("hanya training di server yang bisa disambung begini")}
    # Masih hidup = tak ada yang perlu disambung. Menjalankan penarik KEDUA
    # untuk run yang sama membuat dua proses menarik ke folder yang sama.
    if rek.get("keadaan") in svc.BERJALAN and svc.hidup(rek.get("pid")):
        return {"ok": False, "error": i18n.T("penariknya masih berjalan")}
    rr = rek.get("remote_run") or {}
    if not rr.get("dir") or not rr.get("host"):
        return {"ok": False,
                "error": i18n.T(
                    "catatan training ini tak menyebut lokasi run di server, jadi tak "
                    "ada yang bisa disambung")}
    try:
        await asyncio.to_thread(svc.jalankan, d, nomor, True)
    except Exception as e:                           # noqa: BLE001
        _log.exception("gagal menyambung training server")
        return {"ok": False, "error": str(e)[:200]}
    return {"ok": True, "nomor": nomor, "dir": rr.get("dir")}


@router.post("/api/latih/sambung-kaggle")
async def sambung_kaggle(nomor: int = 0, akun: str = "",
                         sess: Session = Depends(current_session_api),
                         settings: Settings = Depends(get_settings)):
    """Lanjutkan sebuah training Kaggle yang BERHENTI di tengah (tertunda karena
    kuota semua akun menipis, atau gagal) — TANPA kehilangan kemajuan. Worker
    Kaggle melanjutkan dari bobot (last.pt) + epoch kumulatif yang sudah tercatat
    di .latih/L<n>/; penanda 'kuota habis' dibersihkan dulu supaya ini benar-
    benar mencoba lagi sekarang (kalau masih habis, ia tertunda lagi, bukan
    rusak). Beda dari /lanjut yang membuat training BARU dari bobot."""
    if not sess.src:
        return {"ok": False, "error": i18n.T("belum ada projek terbuka")}
    d = Path(sess.src)
    tdata = svc_tugas.baca_projek(d, settings.uploads_root)
    if not svc_tugas.boleh_kelola(tdata, sess.user):
        return {"ok": False, "error": i18n.T("hanya pemilik projek yang boleh")}
    rek = await asyncio.to_thread(svc.baca, d, nomor)
    if rek is None:
        return {"ok": False, "error": i18n.T(
            "training L%(a1)s tidak ada",
            a1=f'{nomor}')}
    if rek.get("backend") != "kaggle":
        return {"ok": False, "error": i18n.T(
            "hanya training Kaggle yang bisa disambung begini")}
    if rek.get("keadaan") in svc.BERJALAN:
        return {"ok": False, "error": i18n.T("training itu masih berjalan")}
    # Akun Kaggle milik PEMBUAT training (field `oleh`), bukan si penyambung.
    oleh = rek.get("oleh") or sess.user
    siap, alasan = svc_kaggle.siap_user(settings, oleh)
    if not siap:
        return {"ok": False, "error": alasan}
    # Pemilih akun (opsional): user memilih akun Kaggle mana yang melanjutkan.
    # Divalidasi terhadap akun milik PEMBUAT training, lalu ditulis ke rekaman;
    # orkestrator mengutamakannya (soft -> tetap rotasi bila kuotanya habis).
    if akun:
        milik = {a.get("user") for a in
                 svc_kaggle.ringkas_akun_user(settings, oleh)}
        if akun not in milik:
            return {"ok": False,
                    "error": i18n.T(
                        "akun Kaggle '%(a1)s' bukan milik pembuat training ini",
                        a1=f'{akun}')}
        kag = dict(rek.get("kaggle") or {})
        kag["akun_pilihan"] = akun
        await asyncio.to_thread(svc.perbarui, d, nomor, kaggle=kag)
    await asyncio.to_thread(svc_kaggle.reset_habis,
                            svc_kaggle.basis_ledger(settings))
    try:
        await asyncio.to_thread(svc.jalankan, d, nomor)
    except Exception as e:                           # noqa: BLE001
        _log.exception("gagal menyambung training Kaggle")
        return {"ok": False, "error": str(e)[:200]}
    return {"ok": True, "nomor": nomor}


@router.post("/api/latih/batal")
async def batal(nomor: int = 0, sess: Session = Depends(current_session_api),
                settings: Settings = Depends(get_settings)):
    if not sess.src:
        return {"ok": False, "error": i18n.T("belum ada projek terbuka")}
    d = Path(sess.src)
    tdata = svc_tugas.baca_projek(d, settings.uploads_root)
    if not svc_tugas.boleh_kelola(tdata, sess.user):
        return {"ok": False, "error": i18n.T("hanya pemilik projek yang boleh")}
    # Baca rekaman DULU (untuk info kernel Kaggle), lalu hentikan poller lokal.
    rek = await asyncio.to_thread(svc.baca, d, nomor)
    await asyncio.to_thread(svc.batalkan, d, nomor)
    # Backend offload: mematikan penarik lokal TIDAK menghentikan yang sudah
    # telanjur jalan di sana. Best-effort, dan kegagalannya tak pernah
    # membatalkan pembatalan lokal yang sudah berlaku di atas.
    catatan = ""
    if rek and rek.get("backend") == "kaggle":
        kag = rek.get("kaggle") or {}
        if kag.get("kernel"):
            await asyncio.to_thread(svc_kaggle.batalkan_remote, settings,
                                    kag["kernel"], kag.get("akun"))
    # Jalur server dulu luput dari sini, dan luputnya tidak kelihatan dari
    # layar sebab GPU yang terus terpakai bukan milik mesin ini. Training
    # coca-cola v2 akan memegang GPU remote 38 hari sesudah orang menekan
    # Hentikan, dan run server berikutnya hanya akan menunggu kunci GPU lalu
    # gagal sesudah TUNGGU_LOCK.
    elif rek and rek.get("backend") == "server":
        ok, pesan = await asyncio.to_thread(svc_server.batalkan_remote,
                                            settings, rek)
        catatan = pesan
        (_log.info if ok else _log.warning)("batal L%s di remote: %s",
                                            nomor, pesan)
    return {"ok": True, "catatan": catatan}


# ============================================================
# AKUN KAGGLE PER-USER — dikelola dari form Setup Training
# ============================================================
# Tiap user ANNOTATE menyimpan akun Kaggle-nya SENDIRI; training Kaggle-nya pakai
# akun itu. Token MASUK lewat BODY JSON (bukan query -> tak bocor ke log/URL/
# riwayat), disimpan server-side (chmod 600, di luar git), dan TAK PERNAH dikirim
# balik ke browser kecuali dimask. Tidak butuh projek terbuka (level user).

@router.get("/api/latih/akun")
async def akun_saya(sess: Session = Depends(current_session_api),
                    settings: Settings = Depends(get_settings)):
    """Akun Kaggle milik user yang login + statusnya (token dimask)."""
    return {"ok": True, "admin": _apakah_admin(sess, settings),
            "akun": await asyncio.to_thread(
                svc_kaggle.ringkas_akun_user, settings, sess.user)}


@router.post("/api/latih/akun/test")
async def akun_test(request: Request,
                    sess: Session = Depends(current_session_api),
                    settings: Settings = Depends(get_settings)):
    """Mulai verifikasi PENUH (dorong kernel uji GPU+internet ke akun). Async ->
    kembalikan id; klien poll /akun/test-status untuk Berhasil/Gagal. Token lewat
    BODY (tak ter-log)."""
    body = await bodi_json(request)
    kaggle_user = str(body.get("kaggle_user") or "").strip()
    token = str(body.get("token") or "").strip()
    if not kaggle_user or not token:
        return {"ok": False, "error": i18n.T(
            "username Kaggle dan API token wajib diisi")}
    jid = await asyncio.to_thread(svc_kaggle.mulai_verif, settings,
                                  kaggle_user, token)
    return {"ok": True, "id": jid}


@router.get("/api/latih/akun/test-status")
async def akun_test_status(id: str = "",
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    return {"ok": True, "status": await asyncio.to_thread(
        svc_kaggle.status_verif, settings, id)}


@router.post("/api/latih/akun/simpan")
async def akun_simpan(request: Request,
                      sess: Session = Depends(current_session_api),
                      settings: Settings = Depends(get_settings)):
    """Simpan akun ke user yang login. SYARAT: ada hasil Test BERHASIL baru-baru
    ini untuk (username, token) ini (dicocokkan lewat hash, bukan token)."""
    body = await bodi_json(request)
    kaggle_user = str(body.get("kaggle_user") or "").strip()
    token = str(body.get("token") or "").strip()
    if not kaggle_user or not token:
        return {"ok": False, "error": i18n.T(
            "username Kaggle dan API token wajib diisi")}
    if not await asyncio.to_thread(svc_kaggle.verif_lolos, settings,
                                   kaggle_user, token):
        return {"ok": False,
                "error": i18n.T(
                    "Tekan Test dulu dan pastikan BERHASIL sebelum menyimpan")}
    try:
        await asyncio.to_thread(svc_kaggle.tambah_akun_user, settings,
                                sess.user, kaggle_user, token)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "akun": await asyncio.to_thread(
        svc_kaggle.ringkas_akun_user, settings, sess.user)}


@router.post("/api/latih/akun/hapus")
async def akun_hapus(request: Request,
                     sess: Session = Depends(current_session_api),
                     settings: Settings = Depends(get_settings)):
    body = await bodi_json(request)
    kaggle_user = str(body.get("kaggle_user") or "").strip()
    ok = await asyncio.to_thread(svc_kaggle.hapus_akun_user, settings,
                                 sess.user, kaggle_user)
    return {"ok": True, "terhapus": ok, "akun": await asyncio.to_thread(
        svc_kaggle.ringkas_akun_user, settings, sess.user)}


@router.post("/api/latih/akun/utama")
async def akun_utama(request: Request,
                     sess: Session = Depends(current_session_api),
                     settings: Settings = Depends(get_settings)):
    body = await bodi_json(request)
    kaggle_user = str(body.get("kaggle_user") or "").strip()
    ok = await asyncio.to_thread(svc_kaggle.set_primer_user, settings,
                                 sess.user, kaggle_user)
    return {"ok": ok, "error": ("" if ok else i18n.T("akun tak ditemukan")),
            "akun": await asyncio.to_thread(
                svc_kaggle.ringkas_akun_user, settings, sess.user)}


@router.get("/api/latih/akun/semua")
async def akun_semua(sess: Session = Depends(current_session_api),
                     settings: Settings = Depends(get_settings)):
    """MONITOR ADMIN: semua user ANNOTATE + akun Kaggle-nya (dimask) + status."""
    try:
        _wajib_admin(sess, settings)
    except _Tolak as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "semua": await asyncio.to_thread(
        svc_kaggle.ringkas_semua_akun, settings)}


@router.post("/api/latih/hapus")
async def hapus(nomor: int = 0, sess: Session = Depends(current_session_api),
                settings: Settings = Depends(get_settings)):
    if not sess.src:
        return {"ok": False, "error": i18n.T("belum ada projek terbuka")}
    d = Path(sess.src)
    tdata = svc_tugas.baca_projek(d, settings.uploads_root)
    if not svc_tugas.boleh_kelola(tdata, sess.user):
        return {"ok": False, "error": i18n.T("hanya pemilik projek yang boleh")}
    try:
        ok = await asyncio.to_thread(svc.buang, d, nomor)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": ok}


@router.get("/api/latih/rincian")
async def rincian(nomor: int = 0, sess: Session = Depends(current_session_api)):
    if not sess.src:
        return {"ok": False, "error": i18n.T("belum ada projek terbuka")}
    d = Path(sess.src)
    s = await asyncio.to_thread(svc.status, d, nomor)
    if not s:
        return {"ok": False, "error": i18n.T("training itu tidak ada")}
    csv = await asyncio.to_thread(svc.baca_hasil_csv, svc.dir_latih(d, nomor))
    # Rincian dataset yang dilatih: versi MANA + catatannya + pembagiannya.
    # Training membeku ke SATU versi (s["versi"]); rinciannya hidup di berkas
    # versi, bukan di entri training, jadi diambil di sini supaya panel bisa
    # menyebut "dilatih dari versi vN (<catatan>)" bukan cuma "vN". Versinya
    # bisa sudah DIHAPUS sesudah training — kalau tak terbaca, versi_meta None
    # dan panel mengatakannya apa adanya, bukan menyembunyikan.
    vm = await asyncio.to_thread(svc_versi.baca, d, int(s.get("versi") or 0))
    versi_meta = None
    if vm:
        versi_meta = {
            "nomor": vm.get("nomor"),
            "catatan": vm.get("catatan") or "",
            "dibuat": vm.get("dibuat") or "",
            "oleh": vm.get("oleh") or "",
            "n": vm.get("n") or 0,
            "jumlah": vm.get("jumlah") or {},      # {train,valid,test}
            "kelas": vm.get("kelas") or 0,
            "rasio": vm.get("rasio") or "",
            "berencana": bool(vm.get("berencana")),  # True = split anti-bocor
        }
    return {"ok": True, "latih": s, "versi_meta": versi_meta,
            "kurva": csv.get("kurva") or [],
            "evaluasi": await asyncio.to_thread(svc.hasil_evaluasi, d, nomor),
            "gambar": await asyncio.to_thread(svc.gambar_hasil, d, nomor),
            "log": await asyncio.to_thread(svc.ekor_log, d, nomor, 60)}


@router.post("/api/latih/evaluasi")
async def mulai_evaluasi(nomor: int = 0,
                         sess: Session = Depends(current_session_api),
                         settings: Settings = Depends(get_settings)):
    """Uji produksi satu model: akurasi, ketergantungan warna, kelas default."""
    if not sess.src:
        return {"ok": False, "error": i18n.T("belum ada projek terbuka")}
    d = Path(sess.src)
    tdata = svc_tugas.baca_projek(d, settings.uploads_root)
    if not svc_tugas.boleh_kelola(tdata, sess.user):
        return {"ok": False, "error": i18n.T("hanya pemilik projek yang boleh")}
    try:
        await asyncio.to_thread(svc.jalankan_evaluasi, d, nomor)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:                       # noqa: BLE001
        _log.exception("gagal meluncurkan evaluasi")
        return {"ok": False, "error": str(e)[:200]}
    return {"ok": True}


@router.get("/latih/bobot")
async def unduh_bobot(nomor: int = 0, jenis: str = "best",
                      sess: Session = Depends(current_session_api)):
    """Unduh best.pt atau last.pt satu training."""
    if not sess.src:
        return Response(status_code=404)
    if jenis not in ("best", "last"):
        return Response(status_code=400)
    p = svc.dir_latih(Path(sess.src), nomor) / "weights" / f"{jenis}.pt"
    if not p.exists():
        return Response(status_code=404)
    isi = await asyncio.to_thread(p.read_bytes)
    # Nama yang membawa keterangannya sendiri: mesin, nama training, epoch,
    # dan apakah ia potret di tengah jalan. Lihat services/nama_bobot.py.
    #
    # Dibungkus try: penamaan ini KENYAMANAN, sedangkan unduhannya yang
    # penting. Kalau membaca results.csv atau rekamannya gagal karena apa pun,
    # berkasnya tetap turun dengan nama lama, bukan gagal diunduh.
    nama = f"L{nomor}-{jenis}.pt"
    try:
        rekam = await asyncio.to_thread(svc.baca, Path(sess.src), nomor)
        nama = nama_bobot.nama_unduhan(
            rekam or {}, jenis, nomor,
            svc.dir_latih(Path(sess.src), nomor), get_settings())
    except Exception:                               # noqa: BLE001
        catat("labelapp.latih").warning(
            "gagal menyusun nama unduhan L%s, memakai nama lama",
            nomor, exc_info=True)
    return Response(isi, media_type="application/octet-stream",
                    headers={"Content-Disposition":
                             f'attachment; filename="{nama}"'})


@router.get("/latih/grafik")
async def grafik(nomor: int = 0, nama: str = "results.png",
                 sess: Session = Depends(current_session_api)):
    """Gambar yang digambar Ultralytics sendiri (kurva, confusion matrix)."""
    if not sess.src:
        return Response(status_code=404)
    # Nama berkas dibatasi ke satu segmen: tanpa ini, "../.." di parameternya
    # membuat rute ini bisa membaca berkas mana pun yang bisa dijangkau proses.
    if "/" in nama or "\\" in nama or nama.startswith("."):
        return Response(status_code=404)
    p = svc.dir_latih(Path(sess.src), nomor) / nama
    if not p.exists() or p.suffix.lower() not in (".png", ".jpg"):
        return Response(status_code=404)
    isi = await asyncio.to_thread(p.read_bytes)
    return Response(isi, media_type="image/png",
                    headers={"Cache-Control": "no-store"})
