"""Memilih dataset: daftar dari folder induk, path bebas, atau dialog desktop."""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, Response

from ..config import Settings, get_settings
from ..deps import (bodi_json, current_session, current_session_api,
                    is_local, require_local, sesi_projek)
from ..log import catat
from ..services import (anylabeling, buatversi, export, riwayat, scanner, split,
                        tugas, versi)
from ..services import latar as svc_latar
from ..services import tag as svc_tag
from ..services import mode_warna, warna_gerbang

_log = catat("labelapp.split")
from ..session import Session
from ..templating import templates
from .. import i18n

router = APIRouter(tags=["datasets"])


def picker_context(request: Request, sess: Session, settings: Settings,
                   error: str | None = None) -> dict:
    return {
        "sess": sess,
        "local": is_local(request),
        "error": error,
        "datasets": scanner.list_dirs(settings.datasets_root),
        "unggahan": scanner.list_dirs(settings.uploads_root / sess.user),
        "datasets_root": settings.datasets_root,
        "max_upload_mb": settings.max_upload_mb,
        "max_zip_mb": settings.max_zip_mb,
        "riwayat": riwayat.baca(settings, sess.user),
    }


@router.get("/pilih", response_class=HTMLResponse)
async def picker(request: Request,
                 sess: Session = Depends(current_session),
                 settings: Settings = Depends(get_settings)):
    return templates.TemplateResponse(request, "pick.html",
                                      picker_context(request, sess, settings))


def boleh_buka(d: Path, sess: Session, settings: Settings) -> str:
    """Pembungkus tipis; aturannya ada di services.projek.boleh_buka."""
    from ..services.projek import boleh_buka as aturan

    return aturan(d, sess.user, settings.uploads_root, settings.datasets_root)


@router.post("/setsrc")
async def set_source(request: Request, path: str = "",
                     sess: Session = Depends(current_session_api),
                     settings: Settings = Depends(get_settings)):
    raw = (path or "").strip()
    if not raw:
        return {"ok": False, "error": i18n.T("path masih kosong")}
    d = Path(raw).expanduser()
    if not d.is_dir():
        return {"ok": False, "error": i18n.T("folder tidak ada di server")}
    tolak = await asyncio.to_thread(boleh_buka, d, sess, settings)
    if tolak:
        return {"ok": False, "error": tolak}
    # Projeknya dimuat ke TAMPILAN MILIK PROJEK ITU, bukan ke tampilan yang
    # kebetulan terakhir dipakai: yang terakhir dipakai bisa milik tab lain.
    sess = sesi_projek(request, d)
    # pakai_yang_ada: membuka projek yang sudah dimuat sesi lain tak perlu
    # memindai ulang 12 detik. Perubahan yang datang sesudahnya tetap
    # disusulkan segarkan()/periksa_disk() saat halamannya dirender.
    n = len(await asyncio.to_thread(sess.load, d, True))
    # Projek KOSONG (0 gambar) tetap boleh dibuka. Projek yang baru dibuat memang
    # belum berisi apa pun, dan membukanya justru LANGKAH MENUJU "Unggah data" —
    # bukan kesalahan. boleh_buka di atas sudah memastikan folder ini sah (projek
    # milik akun ini / undangan / dataset bersama), jadi 0 gambar bukan alasan
    # menolak. Dulu ditolak di sini, sehingga kartu projek yang tampil "0 gambar"
    # gagal saat diklik dengan "tidak ada gambar terbaca" — padahal projek itulah
    # yang mau diisi dataset.
    riwayat.catat(settings, sess.user, d.resolve(), "buka")
    # `nama` ikut dijawab, dan itu bukan kerapian. Pemanggilnya berpindah
    # halaman sesudah ini, dan halaman yang dituju harus membawa ?ds= supaya
    # TAB ITU punya projeknya sendiri. Tanpa nama di sini, satu-satunya yang
    # dipegang peramban adalah path server, yang bukan bentuk yang dipakai
    # ?ds=. Lihat catatan panjang di app.js (setsrc).
    return {"ok": True, "dir": str(d.resolve()), "nama": d.resolve().name, "n": n}


@router.post("/lupakan-path")
async def lupakan_path(path: str = "",
                       sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """Buang satu baris dari riwayat. Hanya catatannya — foldernya tidak
    disentuh sama sekali, dan itu perlu dinyatakan supaya tombolnya tidak
    terbaca sebagai 'hapus dataset'."""
    riwayat.lupakan(settings, sess.user, (path or "").strip())
    return {"ok": True}


@router.post("/rescan")
async def rescan(sess: Session = Depends(current_session_api)):
    if sess.src is None:
        return {"ok": False, "error": i18n.T("belum ada dataset yang dibuka")}
    n = len(await asyncio.to_thread(sess.reload))
    # Rescan dipakai tepat saat isi folder berubah dari luar (gambar dihapus/
    # ditambah di disk) -> buang cache survei agar kartu/sidebar ikut segar.
    # Impor lazy: dataset.py mengimpor projek per-fungsi, bukan di tingkat modul.
    from ..services import projek as _projek
    _projek.lupakan_survei(sess.src)
    return {"ok": True, "n": n}


@router.post("/pickdir", dependencies=[Depends(require_local)])
async def pick_dir(request: Request,
                   sess: Session = Depends(current_session_api),
                   settings: Settings = Depends(get_settings)):
    """Dialog folder milik sistem — hanya untuk akses dari mesin server."""
    start = str(sess.src or Path.home())
    path, err = await asyncio.to_thread(anylabeling.pick_dir, start)
    if not path:
        return {"ok": False, "error": err or "dibatalkan"}
    d = Path(path)
    if not d.is_dir():
        return {"ok": False, "error": i18n.T("bukan folder")}
    # Dialognya memang dibuka dari mesin server, tetapi yang memilih tetap
    # sebuah akun, dan aturan folder mana yang boleh dibuka tidak berubah
    # hanya karena pemilihnya memakai jendela alih-alih kotak isian.
    tolak = await asyncio.to_thread(boleh_buka, d, sess, settings)
    if tolak:
        return {"ok": False, "error": tolak}
    sess = sesi_projek(request, d)      # alasannya sama seperti /setsrc
    # pakai_yang_ada: membuka projek yang sudah dimuat sesi lain tak perlu
    # memindai ulang 12 detik. Perubahan yang datang sesudahnya tetap
    # disusulkan segarkan()/periksa_disk() saat halamannya dirender.
    n = len(await asyncio.to_thread(sess.load, d, True))
    return {"ok": True, "dir": str(d), "nama": Path(d).name, "n": n}


def _rencana(sess, belah: str):
    """
    Rencana split anti-bocor yang BERLAKU untuk permintaan ini.

    Dulu selalu `sess.rencana_split`, dan itu membuat radio "Acak cepat /
    Anti-bocor" di wizard tidak mengendalikan apa pun: nilainya tidak pernah
    dibaca siapa pun, sementara yang benar-benar menentukan adalah ada atau
    tidaknya rencana di sesi. Orang bisa memilih Anti-bocor, menyelesaikan
    wizard, dan mendapat pembagian berdasarkan nama berkas tanpa satu pun
    peringatan -- persis kebalikan dari yang ia pilih.

    `belah` sengaja hanya mengenali "cepat" secara eksplisit. Permintaan lama
    yang tidak mengirim parameter ini berperilaku persis seperti sebelumnya.
    """
    if (belah or "").strip().lower() == "cepat":
        return None
    return sess.rencana_split


@router.post("/api/versi/buat")
async def versi_buat(split: str = "", catatan: str = "", belah: str = "",
                     sess: Session = Depends(current_session_api),
                     settings: Settings = Depends(get_settings)):
    """
    Bekukan pembagian yang berlaku sekarang jadi satu versi.

    Yang dibekukan petanya, bukan rasionya: rasio yang sama pada dataset yang
    sudah bertambah menghasilkan pembagian yang lain, dan versi yang isinya
    berubah bukan versi.
    """
    if sess.src is None:
        return {"ok": False, "error": i18n.T("belum ada dataset terbuka")}
    # Versi adalah keputusan tentang isi projek, bukan tentang satu job.
    # Pemilik projek yang memutuskannya. Sebelumnya tombolnya cuma
    # disembunyikan lewat boleh_kelola, dan rutenya menerima siapa saja:
    # anggota biasa bisa MENGHAPUS PERMANEN versi milik pemiliknya, dan versi
    # tidak masuk sampah.
    #
    # Pemiliknya dibaca dari LETAK folder, bukan dari akun pemanggil. baca()
    # memakai argumen keduanya sebagai pemilik cadangan, jadi di folder
    # dataset BERSAMA — yang memang tidak punya berkas tugas — pemanggil
    # siapa pun tercatat sebagai pemiliknya sendiri dan boleh_kelola selalu
    # menjawab ya. Terbukti: dua akun biasa membuat versi di folder bersama,
    # lalu yang satu menghapus permanen versi buatan yang lain.
    tdata = await asyncio.to_thread(tugas.baca_projek, sess.src,
                                    settings.uploads_root)
    if not tugas.boleh_kelola(tdata, sess.user):
        return {"ok": False, "error": (
            i18n.T("hanya pemilik projek yang mengurus versi")
            if tdata["pemilik"] else
            i18n.T("folder dataset bersama tidak punya pemilik, jadi versinya "
                   "tidak bisa diurus dari sini — salin dulu ke ruang kerja "
                   "sendiri"))}
    # Geometri WAJIB lengkap sebelum ini. Cache pindai sengaja tak memuatnya
    # (buka projek jadi 27x lebih cepat) dan utas latar yang mengisinya bisa
    # belum selesai -- atau sudah selesai dengan hasil tak cocok, dan dalam
    # keadaan itu tak ada yang mencoba lagi. Bentuk tanpa `pts` di sini tidak
    # meledak, ia DILEWATI diam-diam (buatversi: `if pts is None: continue`),
    # jadi versinya jadi dengan label kosong dan tak ada yang tahu. Ongkosnya
    # 4,78 detik sekali, dibayar pekerjaan yang memang bermenit-menit.
    await asyncio.to_thread(sess.pastikan_geometri, settings)
    with sess.lock:
        items = list(sess.items)
        names = dict(sess.names)
    items, hitung = await asyncio.to_thread(tugas.saring_dataset, items,
                                            sess.src, settings.uploads_root)
    if not items:
        return {"ok": False, "error": (
            i18n.T(
                "belum ada gambar yang dimasukkan ke dataset. Versi dibuat dari isi "
                "dataset, bukan dari seluruh gambar yang diunggah."))}

    rasio = split or "8:1:1"
    rencana = _rencana(sess, belah)
    bagian = await asyncio.to_thread(export.bagi_split, items,
                                     export.baca_rasio(rasio), rencana)
    peta = {it["img"].name: s for s, daftar in bagian.items() for it in daftar}
    r = await asyncio.to_thread(export.ringkasan, items, True,
                                export.baca_rasio(rasio), names, rencana)
    hasil = await asyncio.to_thread(
        lambda: versi.buat(sess.src, sess.user, rasio,
                           [it["img"].name for it in items], peta, r, catatan,
                           berencana=bool(rencana)))
    return {"ok": True, **hasil, **hitung,
            # Rencana anti-bocor ikut dicatat ADA atau tidak: versi yang dibuat
            # tanpa memeriksa isi gambar tidak boleh terlihat sama dengan yang
            # sudah diperiksa.
            "berencana": bool(rencana)}


# ===================================================== wizard "Buat versi"
#
# Berbeda dari splitting anti-bocor, pembuatan versi TIDAK menggantung
# permintaan POST-nya. Pada projek 11.319 gambar pekerjaan ini berjam-jam, dan
# tidak ada peramban maupun reverse proxy yang menunggu selama itu: sambungan
# putus di tengah jalan, pekerjaannya tetap berjalan tanpa ada yang memantau,
# dan pemakainya tidak pernah tahu hasilnya. Jadi POST hanya MEMULAI, lalu
# klien memantau lewat /api/versi/kemajuan.

_tugas_versi: dict[str, object] = {}


async def _muat_bahan(sess, settings):
    """items + names + peta split + rencana, dengan seluruh penjagaannya."""
    if sess.src is None:
        return None, {"ok": False, "error": i18n.T("belum ada dataset terbuka")}
    tdata = await asyncio.to_thread(tugas.baca_projek, sess.src,
                                    settings.uploads_root)
    if not tugas.boleh_kelola(tdata, sess.user):
        return None, {"ok": False, "error": (
            i18n.T("hanya pemilik projek yang mengurus versi")
            if tdata["pemilik"] else
            i18n.T("folder dataset bersama tidak punya pemilik, jadi versinya "
                   "tidak bisa diurus dari sini — salin dulu ke ruang kerja "
                   "sendiri"))}
    with sess.lock:
        items = list(sess.items)
        names = dict(sess.names)
    items, hitung = await asyncio.to_thread(tugas.saring_dataset, items,
                                            sess.src, settings.uploads_root)
    if not items:
        return None, {"ok": False, "error": (
            i18n.T(
                "belum ada gambar yang dimasukkan ke dataset. Versi dibuat dari isi "
                "dataset, bukan dari seluruh gambar yang diunggah."))}
    return (items, names, hitung), None


def _saring_sumber(items, ds, resep):
    """Terapkan filter batch/tag dari resep['sumber'] ke daftar item.

    Ini yang membuang foto web/katalog untuk versi TERTENTU tanpa mengubah
    dataset: filternya hidup di resep versi, bukan di berkas sumber. Kembalikan
    (items, dibuang)."""
    s = (resep or {}).get("sumber") or {}
    bb = s.get("batch_buang") or []
    tb = s.get("tag_buang") or []
    buang_kat = bool(s.get("buang_katalog"))
    dibuang = 0
    if bb or tb:
        data = svc_tag.baca(ds)
        items, n = svc_tag.saring_buang(data, items, ds, batch_buang=bb,
                                        tag_buang=tb)
        dibuang += n
    if buang_kat:
        from ..services import katalog
        items, n = katalog.buang_katalog(items)
        dibuang += n
    return items, dibuang


@router.get("/api/versi/sumber")
async def versi_sumber(sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """Batch & tag yang ADA di isi dataset — untuk panel filter di wizard versi.
    Cuma yang benar-benar ada di kumpulan versi, bukan semua yang pernah ditandai."""
    bahan, galat = await _muat_bahan(sess, settings)
    if galat:
        return galat
    items, _, _ = bahan
    data = await asyncio.to_thread(svc_tag.baca, sess.src)
    ringkas = await asyncio.to_thread(svc_tag.hitung_untuk_items, data, items,
                                      sess.src)
    return {"ok": True, "total": len(items), **ringkas}


@router.get("/api/versi/katalog")
async def versi_katalog(sess: Session = Depends(current_session_api)):
    """Daftar operasi untuk kedua popup. Dibaca sekali saat wizard dibuka."""
    return {"ok": True, **buatversi.olah.katalog_json()}


async def _projek_sendiri(sess: Session, settings: Settings):
    """(tdata, galat) — latar adalah setelan projek, jadi aturannya sama
    dengan versi: yang mengurusnya pemilik projek."""
    if sess.src is None:
        return None, {"ok": False, "error": i18n.T("belum ada dataset terbuka")}
    tdata = await asyncio.to_thread(tugas.baca_projek, sess.src,
                                    settings.uploads_root)
    if not tugas.boleh_kelola(tdata, sess.user):
        return None, {"ok": False, "error": (
            i18n.T("hanya pemilik projek yang mengurus foto latar")
            if tdata["pemilik"] else
            i18n.T("folder dataset bersama tidak punya pemilik — salin dulu ke "
                   "ruang kerja sendiri"))}
    return tdata, None


@router.get("/api/latar")
async def latar_ringkas(sess: Session = Depends(current_session_api),
                        settings: Settings = Depends(get_settings)):
    """Foto latar ruang detektor milik projek ini, untuk menggambar formulir."""
    if sess.src is None:
        return {"ok": False, "error": i18n.T("belum ada dataset terbuka")}
    r = await asyncio.to_thread(svc_latar.ringkas, sess.src)
    return {"ok": True, "n_bawaan": len(buatversi.olah.muat_pelat()), **r}


@router.put("/api/latar")
async def latar_tambah(request: Request, name: str = "", mode: str = "netral",
                       sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """
    Unggah satu foto ruang detektor KOSONG.

    Dikirim mentah lewat PUT, sama seperti /upload: satu berkas per permintaan,
    jadi kegagalan satu foto tidak menjatuhkan yang lain, dan tidak perlu
    menyusun multipart untuk satu berkas.
    """
    _tdata, galat = await _projek_sendiri(sess, settings)
    if galat:
        return galat
    data = await request.body()
    if not data:
        return {"ok": False, "error": i18n.T("berkasnya kosong")}
    if len(data) > settings.max_upload_bytes:
        return {"ok": False,
                "error": i18n.T(
                    "berkasnya lebih besar dari %(a1)s MB",
                    a1=f'{settings.max_upload_mb}')}
    return await asyncio.to_thread(svc_latar.tambah, sess.src, name, data, mode)


@router.post("/api/latar/buang")
async def latar_buang(nama: str = "",
                      sess: Session = Depends(current_session_api),
                      settings: Settings = Depends(get_settings)):
    _tdata, galat = await _projek_sendiri(sess, settings)
    if galat:
        return galat
    return await asyncio.to_thread(svc_latar.buang, sess.src, nama)


@router.get("/api/latar/pratinjau")
async def latar_pratinjau(nama: str = "",
                          sess: Session = Depends(current_session_api),
                          settings: Settings = Depends(get_settings)):
    """Satu pelat JADI, supaya orang melihat hasil olahannya — bukan fotonya.

    Yang perlu dinilai mata bukan foto yang tadi diunggah, melainkan pelat
    yang benar-benar dipakai augmentasi: bantalannya sudah terbuang, warnanya
    sudah dinetralkan, dan terangnya sudah divariasikan. Kalau yang ditunjukkan
    fotonya sendiri, kekeliruan di ketiga langkah itu tidak pernah terlihat.
    """
    if sess.src is None:
        return Response(status_code=404)
    pelat = await asyncio.to_thread(svc_latar.daftar_pelat, sess.src)
    batang = Path(nama).stem
    cocok = [p for p in pelat if p.stem.startswith(batang + "_p")] or pelat
    if not cocok:
        return Response(status_code=404)
    return Response(cocok[len(cocok) // 2].read_bytes(), media_type="image/png",
                    headers={"Cache-Control": "no-store"})


@router.post("/api/versi/estimasi")
async def versi_estimasi(request: Request, split: str = "", belah: str = "",
                         sess: Session = Depends(current_session_api),
                         settings: Settings = Depends(get_settings)):
    """Berapa gambar dan berapa besar, SEBELUM apa pun ditulis."""
    bahan, galat = await _muat_bahan(sess, settings)
    if galat:
        return galat
    items, names, _ = bahan
    resep = (await bodi_json(request)).get("resep") or {}
    items, dibuang_saring = await asyncio.to_thread(_saring_sumber, items,
                                                    sess.src, resep)
    if not items:
        return {"ok": False,
                "error": i18n.T(
                    "filter batch/tag membuang semua gambar. Longgarkan filternya")}
    rasio = split or "8:1:1"
    rencana = _rencana(sess, belah)
    bagian = await asyncio.to_thread(export.bagi_split, items,
                                     export.baca_rasio(rasio), rencana)
    peta = {it["img"].name: s for s, d in bagian.items() for it in d}
    # Rasio yang diketik orang itu janji, dan janji dipertanggungjawabkan
    # dengan angka yang BENAR-BENAR terjadi pada gambar sumber -- bukan
    # dengan satu kalimat tetap tentang augmentasi, yang pada angka sumber
    # tidak berlaku sama sekali.
    rasio_banding = export.bandingkan_rasio(
        export.baca_rasio(rasio),
        {s: len(bagian.get(s) or []) for s in export.SPLIT}, rencana,
        disaring=dibuang_saring)
    # Jenis projek dibaca SEBELUM perkiraan, bukan sesudah: perkiraan projek
    # kerangka memakai rumus lain (jalur _bangun_pose tak punya fase lanjutan).
    _td = await asyncio.to_thread(tugas.baca_projek, sess.src,
                                  settings.uploads_root)
    kerangka = _td.get("jenis_anotasi") == "kerangka"
    e = await asyncio.to_thread(buatversi.perkirakan, items, names, resep, peta,
                                kerangka)

    # Daftar kelas FINAL (hasil) persis seperti yang akan ditulis ke data.yaml:
    # sesudah Modify Classes (buang -> latar, gabung, ganti nama) dan dipadatkan.
    # Jalur yang SAMA dengan build (export.peta_kelas + buatversi.rencana_kelas),
    # jadi yang ditampilkan di pratinjau identik dengan isi model nantinya.
    def _kelas_final():
        pk = export.peta_kelas(items, names)          # nama -> indeks
        _, nm = buatversi.rencana_kelas(
            {i: n for n, i in pk.items()}, len(pk), resep)
        return nm
    kelas_final = await asyncio.to_thread(_kelas_final)

    kosong = shutil.disk_usage(sess.src).free
    return {"ok": True, **e, "berencana": bool(rencana),
            "kelas_final": kelas_final,
            # Projek kerangka -> versi pose: wizard sembunyikan pemilih format
            # kotak/poligon (tak berlaku), dan build dipaksa kerangka di
            # versi_mulai. Satu sumber kebenaran: jenis_anotasi projek.
            "kerangka": kerangka,
            # Punya pasangan cermin kiri-kanan? Tanpa itu flip horizontal
            # DIMATIKAN jalur pose (olah.p_flip_pose), dan wizard harus
            # mengatakannya -- saklar yang menyala tapi diam adalah justru
            # yang membuat orang mengira datanya sudah tercermin.
            "flip_pasangan": bool((_td.get("skeleton") or {}).get("flip_idx")),
            "dibuang_saring": dibuang_saring,
            "rasio_pesan": export.periksa_rasio(rasio),
            "rasio_banding": rasio_banding,
            "nomor_berikut": await asyncio.to_thread(versi.nomor_berikut, sess.src),
            "disk_kosong": kosong,
            # Ruang disk diperiksa DI SINI, bukan saat berkas ke-40.000 gagal
            # ditulis dan setengah versi tertinggal.
            "cukup": kosong > e["byte"] * 1.3 + 2_000_000_000}


def _ukur_warna_band(items, margin_deg, n_warna, maks=60):
    """Ukur warna diterima per kelas + warna salah, dari CONTOH gambar berlabel.

    Dibatasi `maks` gambar: ini pratinjau, bukan pengukuran versi -- yang sah
    diukur ulang dari SELURUH gambar saat versi dibangun (fase_pra). Cukup untuk
    orang memeriksa bahwa warna salahnya benar beda dari produk asli.
    """
    hist: dict[str, object] = {}
    dipakai = 0
    for it in items:
        if dipakai >= maks:
            break
        img, label = buatversi._baca_item(it)
        if img is None or not label:
            continue
        per: dict[str, list] = {}
        for nama, poly in label:
            per.setdefault(nama, []).append(poly)
        ada = False
        for nama, polys in per.items():
            h = warna_gerbang.hist_rona_objek(img, polys)
            if h.sum() <= 0:
                continue
            hist[nama] = hist.get(nama, 0) + h
            ada = True
        if ada:
            dipakai += 1
    hist = {k: v for k, v in hist.items() if v.sum() > 0}
    kelas = [{"nama": nama,
              "rona": [warna_gerbang.hue_ke_hex(d)
                       for d in warna_gerbang.swatch_diterima(h, 3)]}
             for nama, h in hist.items()]
    salah = []
    if hist:
        terl = warna_gerbang.rona_terlarang(hist, margin_deg)
        salah = [warna_gerbang.hue_ke_hex(t, target=True)
                 for t in warna_gerbang.hue_negatif(terl, n_warna)]
    return {"kelas": kelas, "salah": salah, "contoh": dipakai,
            "cukup": bool(hist) and bool(salah)}


@router.post("/api/versi/warna-band")
async def versi_warna_band(request: Request,
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """Pratinjau gerbang warna: warna yang DITERIMA tiap kelas (diukur dari
    anotasi) dan contoh warna yang akan DITOLAK.

    Gunanya menjaga akurasi: orang bisa memeriksa DULU bahwa warna-salahnya
    benar-benar beda dari produk asli. Gerbang yang warna salahnya menabrak
    warna produk sah justru menurunkan akurasi, dan di sinilah itu ketahuan
    sebelum versi dibangun."""
    bahan, galat = await _muat_bahan(sess, settings)
    if galat:
        return galat
    items, _, _ = bahan
    resep = (await bodi_json(request)).get("resep") or {}
    items, _ = await asyncio.to_thread(_saring_sumber, items, sess.src, resep)
    resep_g = {**resep, "warna": {**(resep.get("warna") or {}),
                                  "mode": "color-gated"}}
    par = mode_warna.par_gerbang(resep_g)
    hasil = await asyncio.to_thread(_ukur_warna_band, items,
                                    par["margin_deg"], par["n_warna"])
    return {"ok": True, "ketat": par["ketat"], **hasil}


@router.post("/api/versi/mulai")
async def versi_mulai(request: Request, split: str = "", catatan: str = "",
                      belah: str = "",
                      sess: Session = Depends(current_session_api),
                      settings: Settings = Depends(get_settings)):
    # Ditandai SEKETIKA, bukan sesudah persiapan selesai: persiapan di bawah
    # memakan 30-40 detik pada dataset puluhan ribu gambar, dan selama itu
    # setiap klik berikutnya ikut lolos penjaganya. Lihat buatversi.mulai_sekali.
    if not buatversi.mulai_sekali(sess.user):
        return {"ok": False, "error": i18n.T("masih ada pembuatan versi yang berjalan")}
    try:
        return await _versi_mulai(request, split, catatan, belah, sess, settings)
    except Exception:
        buatversi.bersihkan_maju(sess.user)
        raise


async def _versi_mulai(request: Request, split: str, catatan: str, belah: str,
                       sess: Session, settings: Settings):
    """Isi /api/versi/mulai. Dipisah supaya setiap jalan keluar lebih awal
    melepaskan tanda "sedang berjalan" lewat satu pintu, bukan tersebar."""
    def tolak(pesan):
        buatversi.bersihkan_maju(sess.user)
        return pesan if isinstance(pesan, dict) else {"ok": False, "error": pesan}

    bahan, galat = await _muat_bahan(sess, settings)
    if galat:
        return tolak(galat)
    items, names, hitung = bahan
    resep = (await bodi_json(request)).get("resep") or {}
    items, _dibuang = await asyncio.to_thread(_saring_sumber, items,
                                              sess.src, resep)
    if not items:
        return tolak(i18n.T(
            "filter batch/tag membuang semua gambar. Longgarkan filternya"))
    rasio = split or "8:1:1"
    rencana = _rencana(sess, belah)
    # Belah berdasarkan kelas yang BERTAHAN di Tahap 2, bukan objek mentah:
    # gambar yang semua objeknya dibuang (mis. non-ff jadi latar) terlihat
    # negatif saat dibelah -> dipaksa ke train, dan jatah valid/test jatuh ke
    # gambar yang benar-benar berisi objek terlatih. Pekerjaan tetap memakai
    # `items` utuh; yang berubah cuma PETA splitnya.
    items_split = await asyncio.to_thread(buatversi.saring_untuk_split,
                                          items, names, resep)
    bagian = await asyncio.to_thread(export.bagi_split, items_split,
                                     export.baca_rasio(rasio), rencana)
    peta = {it["img"].name: s for s, d in bagian.items() for it in d}
    ringkas = await asyncio.to_thread(export.ringkasan, items_split, True,
                                      export.baca_rasio(rasio), names, rencana)
    # Nomornya DIPESAN, bukan cuma dibaca: nomor_berikut melihat vN.json yang
    # baru ada sesudah pekerjaannya selesai, jadi dua pekerjaan yang dimulai
    # berdekatan sama-sama melihat nomor yang sama masih kosong.
    nomor = await asyncio.to_thread(
        lambda: buatversi.pesan_nomor(sess.src, versi.nomor_berikut(sess.src)))
    # Format keluaran: PILIHAN PER-VERSI (resep.format) kalau ada, kalau tidak
    # setelan projek, kalau tidak ditebak dari bentuk TERBANYAK. Per-versi lebih
    # diutamakan supaya satu projek bercampur polygon+kotak bisa dibangun jadi
    # versi deteksi (semua jadi kotak) TANPA mengubah setelan projek. Dihitung
    # di sini supaya pekerjaan latar tidak perlu membaca berkas tugas lagi.
    _td = await asyncio.to_thread(tugas.baca_projek, sess.src,
                                  settings.uploads_root)
    if _td.get("jenis_anotasi") == "kerangka":
        # Projek kerangka (keypoint/pose) SELALU dibangun sebagai pose: yang
        # menentukan template skeleton projek, bukan pemilih format per-versi.
        # kotak/poligon tak berlaku untuk pose dan diam-diam membuang keypoint
        # (court jadi satu kotak, 33 titik hilang). Build-nya lewat _bangun_pose
        # (kpt_shape+flip_idx+label pose). Lihat buatversi.Pekerjaan.pose.
        jenis_ds = "kerangka"
    else:
        _fmt = str(resep.get("format") or "").strip().lower()
        # "campuran" = format khusus Mask R-CNN (poligon produk + kotak logo dalam
        # satu versi). Bukan jenis anotasi projek, jadi diterima terpisah di sini.
        jenis_ds = (_fmt if _fmt in tugas.JENIS_ANOTASI or _fmt == "campuran"
                    else tugas.jenis_berlaku(_td, items))
    # Guard "tolak campuran": versi segmentasi tak boleh memuat kelas yang
    # didominasi kotak (mis. logo) -- kotak tidak bisa jadi mask. Ditolak di sini
    # dengan menyebut kelasnya, bukan diam-diam memulangkan semua gambarnya.
    if jenis_ds == "poligon":
        blok = await asyncio.to_thread(buatversi.kelas_tak_bisa_poligon,
                                       items, names, resep)
        if blok:
            buatversi.lepas_nomor(sess.src, nomor)
            buatversi.buang_hasil(sess.src, nomor)
            return tolak(i18n.T(
                "Kelas %(a1)s didominasi kotak dan tidak bisa jadi mask "
                "segmentasi. Pilih format Deteksi (kotak) supaya semua objek "
                "jadi kotak, atau gambar ulang kotaknya jadi polygon.",
                a1=", ".join(blok)))

    ds, akun = sess.src, sess.user
    sess.versi_batal = False
    # Tanda "jalan" sudah dipasang mulai_sekali di pintu masuk; di sini hanya
    # nomornya yang ditambahkan. Membersihkan lalu memasang ulang di sini akan
    # membuka kembali celah yang penjaga itu tutup.
    buatversi.catat_maju(akun, nomor=nomor)

    def kerja():
        # Giliran ditunggu DI DALAM thread ini, bukan di rutenya. Rutenya harus
        # tetap menjawab seketika supaya tombolnya berhenti berputar, dan yang
        # sedang antre melihat "Menunggu giliran" di panel kemajuan yang sama
        # dengan pekerjaan yang sedang berjalan — pekerjaan yang tampak macet
        # padahal cuma antre itu yang membuat orang menekan tombolnya lagi.
        # Pesanan nomornya dilepas pada SEMUA jalan keluar: batal, gagal,
        # maupun selesai. Pesanan yang tertinggal membuat nomor itu dilewati
        # selamanya oleh pembuatan versi berikutnya.
        try:
            with buatversi.Giliran(akun):
                if sess.versi_batal:        # dihentikan selagi masih antre
                    buatversi.buang_hasil(ds, nomor)
                    buatversi.catat_maju(akun, jalan=False, batal=True)
                    return
                job = buatversi.Pekerjaan(ds, nomor, items, names, resep, peta,
                                          kunci=akun, batal=lambda: sess.versi_batal,
                                          jenis=jenis_ds, pemilik=sess.user,
                                          skeleton=_td.get("skeleton"),
                                          dipesan=True)
                try:
                    hasil = job.jalankan(catatan)
                except buatversi.Dibatalkan:
                    buatversi.catat_maju(akun, jalan=False, batal=True)
                    return
                except Exception as e:             # noqa: BLE001
                    _log.exception("pembuatan versi gagal")
                    buatversi.buang_hasil(ds, nomor)
                    buatversi.catat_maju(akun, jalan=False, galat=str(e)[:200])
                    return
                versi.buat(ds, akun, rasio, [it["img"].name for it in items], peta,
                           ringkas, catatan, resep=resep, berencana=bool(rencana),
                           nomor=nomor, hasil=hasil)
                buatversi.catat_maju(akun, jalan=False, selesai=True, nomor=nomor)
        finally:
            buatversi.lepas_nomor(ds, nomor)
            # Utas ini bisa keluar lewat jalan yang tidak terduga (mis. proses
            # dihentikan paksa saat pekerjaannya di tengah). Tanda "jalan" yang
            # tertinggal berarti akun itu tidak bisa membangun versi lagi sampai
            # servernya direstart, jadi dipastikan mati di sini.
            if buatversi.kemajuan(akun).get("jalan"):
                buatversi.catat_maju(akun, jalan=False)

    _tugas_versi[akun] = asyncio.create_task(asyncio.to_thread(kerja))
    return {"ok": True, "nomor": nomor, **hitung, "berencana": bool(rencana)}


@router.get("/api/versi/kemajuan")
async def versi_kemajuan(sess: Session = Depends(current_session_api)):
    return buatversi.kemajuan(sess.user)


@router.post("/api/versi/batal")
async def versi_batal(sess: Session = Depends(current_session_api)):
    sess.versi_batal = True
    return {"ok": True}


@router.get("/api/versi/isi")
async def versi_isi(nomor: int = 0,
                    sess: Session = Depends(current_session_api)):
    """Rincian satu versi untuk panel detail di sebelah kanan daftar."""
    if sess.src is None:
        return {"ok": False, "error": i18n.T("belum ada dataset terbuka")}
    v = await asyncio.to_thread(versi.baca, sess.src, nomor)
    if v is None:
        return {"ok": False, "error": i18n.T("versi v%(a1)s tidak ada", a1=f'{nomor}')}
    isi = await asyncio.to_thread(buatversi.isi_versi, sess.src, nomor)
    # Rasio yang diminta vs yang benar-benar terjadi pada gambar SUMBER.
    # `v["jumlah"]` memang jumlah sumber, bukan jumlah hasil -- panel detail
    # dulu menampilkan angka ini lalu menerangkan selisihnya dengan
    # "augmentasi hanya menyentuh train", padahal augmentasi tidak menyentuh
    # angka ini sama sekali.
    banding = export.bandingkan_rasio(export.baca_rasio(v.get("rasio") or ""),
                                      v.get("jumlah") or {})
    v.pop("peta", None)
    v.pop("gambar", None)
    return {"ok": True, "versi": v, "isi": isi, "rasio_banding": banding}


@router.get("/versi/gambar")
async def versi_gambar(nomor: int = 0, nama: str = "", s: int = 200,
                       label: int = 0,
                       sess: Session = Depends(current_session)):
    """
    Satu gambar hasil versi, diperkecil. `label=1` menggambar anotasinya.

    Tidak lewat /thumb: rute itu melayani `sess.items`, dan berkas hasil versi
    memang SENGAJA tidak ada di sana — kalau ada, satu versi yang dibuat akan
    terbaca sebagai puluhan ribu gambar baru di projeknya sendiri.

    Anotasinya digambar DI SERVER, bukan dilapiskan di peramban. Kartunya
    memakai object-fit yang memotong gambar, jadi lapisan sisi-peramban harus
    menirukan potongan itu per gambar supaya tidak meleset; dibakar ke
    thumbnailnya, posisinya pasti benar apa pun gaya kartunya.
    """
    if sess.src is None:
        return Response(status_code=404)
    p = await asyncio.to_thread(buatversi.berkas_versi, sess.src, nomor, nama)
    if p is None:
        return Response(status_code=404)

    def kecilkan():
        import cv2
        sisi = min(max(s, 64), 640)
        if label:
            from ..services import olah, render
            lp = p.parent.parent / "labels" / f"{p.stem}.txt"
            bentuk = olah.baca_bentuk(lp, buatversi.kpt_versi(sess.src, nomor))
            if bentuk:
                im = render.gambar_versi(p, sisi, bentuk,
                                         buatversi.kelas_versi(sess.src, nomor))
                if im is not None:
                    ok, buf = cv2.imencode(".jpg", im,
                                           [int(cv2.IMWRITE_JPEG_QUALITY), 82])
                    return buf.tobytes() if ok else None
        im = cv2.imread(str(p))
        if im is None:
            return None
        h, w = im.shape[:2]
        f = sisi / max(h, w)
        if f < 1:
            im = cv2.resize(im, (max(1, int(w * f)), max(1, int(h * f))),
                            interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", im, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        return buf.tobytes() if ok else None

    data = await asyncio.to_thread(kecilkan)
    if data is None:
        return Response(status_code=404)
    return Response(data, media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=300"})


@router.post("/api/versi/hapus")
async def versi_hapus(nomor: int = 0,
                      sess: Session = Depends(current_session_api),
                      settings: Settings = Depends(get_settings)):
    if sess.src is None:
        return {"ok": False, "error": i18n.T("belum ada dataset terbuka")}
    # Versi adalah keputusan tentang isi projek, bukan tentang satu job.
    # Pemilik projek yang memutuskannya. Sebelumnya tombolnya cuma
    # disembunyikan lewat boleh_kelola, dan rutenya menerima siapa saja:
    # anggota biasa bisa MENGHAPUS PERMANEN versi milik pemiliknya, dan versi
    # tidak masuk sampah.
    #
    # Pemiliknya dibaca dari LETAK folder, bukan dari akun pemanggil. baca()
    # memakai argumen keduanya sebagai pemilik cadangan, jadi di folder
    # dataset BERSAMA — yang memang tidak punya berkas tugas — pemanggil
    # siapa pun tercatat sebagai pemiliknya sendiri dan boleh_kelola selalu
    # menjawab ya. Terbukti: dua akun biasa membuat versi di folder bersama,
    # lalu yang satu menghapus permanen versi buatan yang lain.
    tdata = await asyncio.to_thread(tugas.baca_projek, sess.src,
                                    settings.uploads_root)
    if not tugas.boleh_kelola(tdata, sess.user):
        return {"ok": False, "error": (
            i18n.T("hanya pemilik projek yang mengurus versi")
            if tdata["pemilik"] else
            i18n.T("folder dataset bersama tidak punya pemilik, jadi versinya "
                   "tidak bisa diurus dari sini — salin dulu ke ruang kerja "
                   "sendiri"))}
    # Berkas hasilnya ikut dibuang. Tanpa ini, menghapus versi hanya
    # menghilangkan kartunya dari layar sementara gigabyte gambar hasil
    # tetap memakan disk, tanpa satu pun jalan untuk menemukannya lagi.
    await asyncio.to_thread(buatversi.buang_hasil, sess.src, nomor)
    ok = await asyncio.to_thread(versi.hapus, sess.src, nomor)
    return {"ok": ok,
            "error": "" if ok else i18n.T("versi v%(a1)s tidak ada", a1=nomor)}


@router.get("/api/ekspor/ringkasan")
async def ekspor_ringkasan(format: str = "yolo-seg", split: str = "",
                           belah: str = "",
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """Angka yang ditampilkan sebelum orang menekan unduh."""
    if sess.src is None:
        return {"ok": False, "error": i18n.T("belum ada dataset terbuka")}
    if format not in export.FORMAT:
        return {"ok": False, "error": i18n.T(
            "format '%(a1)s' tidak dikenal",
            a1=f'{format}')}
    # Kuncinya HANYA menyelimuti penyalinan daftarnya, tidak sampai ke await.
    #
    # sess.lock adalah threading.Lock, dan menahannya melewati await mematikan
    # seluruh server: permintaan kedua memanggil acquire() di thread event loop,
    # thread itu berhenti, dan pemegang kuncinya tidak akan pernah bisa
    # dilanjutkan untuk melepasnya — karena yang melanjutkannya adalah event
    # loop yang sudah berhenti itu. Servernya membeku di 0% CPU sampai
    # direstart. Cukup dua permintaan ringkasan bertumpang, misalnya karena
    # kotak rasio diubah selagi hitungan pertama masih jalan.
    #
    # `sess.names` dibawa serta supaya indeks kelas mengikuti urutan data.yaml
    # dataset sumbernya, bukan diturunkan ulang dari label yang kebetulan ada
    # di seleksi ini.
    with sess.lock:
        items = list(sess.items)
        names = dict(sess.names)
    # Yang diekspor HANYA yang sudah dinyatakan masuk dataset. Lihat
    # tugas.saring_dataset; projek yang belum pernah dibagi tidak terpengaruh.
    items, hitung = await asyncio.to_thread(tugas.saring_dataset, items,
                                            sess.src, settings.uploads_root)
    rencana = _rencana(sess, belah)
    r = await asyncio.to_thread(export.ringkasan, items, format == "yolo-seg",
                                export.baca_rasio(split), names, rencana)
    return {"ok": True, "format": i18n.T(export.FORMAT[format]),
            "rencana": ringkas_rencana(rencana), **hitung, **r,
            # Rasio yang tidak bisa dibaca tetap jatuh ke bawaan, tetapi
            # keluhannya ikut supaya panelnya bisa MENGATAKANNYA. Diam-diam
            # memakai 80/10/10 sementara orang mengetik yang lain adalah cara
            # sebuah kekeliruan bertahan berbulan-bulan.
            "rasio_pesan": export.periksa_rasio(split),
            # Dan rasio yang terbaca pun tetap harus dipertanggungjawabkan:
            # yang diminta dibandingkan dengan yang benar-benar terjadi.
            "rasio_banding": export.bandingkan_rasio(
                export.baca_rasio(split), r.get("split") or {}, rencana)}


@router.get("/ekspor")
async def ekspor(format: str = "yolo-seg", gambar: int = 1, split: str = "",
                 tanda: str = "", nomor: int = 0, belah: str = "",
                 sess: Session = Depends(current_session),
                 settings: Settings = Depends(get_settings)):
    """
    Unduh dataset sebagai ZIP bertata letak ultralytics.

    Dibuat di memori lalu dikirim sekali jalan: dataset tim ini ukurannya
    ribuan gambar, bukan ratusan ribu, jadi tidak perlu berkas sementara di
    disk yang harus dibersihkan.
    """
    if sess.src is None:
        return Response(i18n.T("belum ada dataset terbuka"), status_code=400,
                        media_type="text/plain; charset=utf-8")
    if format not in export.FORMAT:
        return Response(i18n.T("format tidak dikenal"), status_code=400,
                        media_type="text/plain; charset=utf-8")
    nama = sess.src.name
    # Lihat versi_buat: jalur ini menulis berkas label dari `pts`, dan tanpa
    # jaminan ini ia bisa menerima bentuk tanpa titik sama sekali.
    await asyncio.to_thread(sess.pastikan_geometri, settings)
    with sess.lock:
        items = list(sess.items)
        names = dict(sess.names)
    # Isi ZIP-nya harus sama persis dengan yang dihitung ringkasan di panelnya.
    # Kalau ringkasan menyaring dan unduhan tidak, angka yang dibaca sebelum
    # menekan tombol bukan angka yang diterima sesudahnya.
    # Urutannya penting. Versi disaring LEBIH DULU, baru isi dataset — dan
    # untuk versi, saringan dataset tidak dipakai sama sekali. Kalau
    # dibalik, gambar yang dikeluarkan dari dataset sesudah versinya dibuat
    # ikut hilang dari versi itu: kartunya bilang 4 gambar, ZIP-nya berisi 2,
    # dan versi yang isinya bisa berubah bukan versi.
    rencana_dipakai = _rencana(sess, belah)
    if nomor:
        v = await asyncio.to_thread(versi.baca, sess.src, nomor)
        if v is None:
            return Response(f"versi v{nomor} tidak ada", status_code=404,
                            media_type="text/plain; charset=utf-8")
        if await asyncio.to_thread(buatversi.ada_hasil, sess.src, nomor):
            # Versi ini punya berkas hasilnya sendiri — gambar yang sudah
            # dipreprocessing dan diaugmentasi. Itulah yang diunduh, bukan
            # gambar sumbernya: kalau yang dikirim gambar sumber, seluruh
            # resep yang dijalankan berjam-jam itu tidak pernah sampai ke
            # siapa pun.
            items, names_v, peta_v = await asyncio.to_thread(
                buatversi.items_hasil, sess.src, nomor)
            if names_v:
                names = names_v
            rencana_dipakai = {"peta": peta_v, "versi": nomor}
        else:
            # Versi lama: hanya pembagiannya yang dibekukan, gambarnya masih
            # gambar sumber.
            punya = set(v.get("gambar") or [])
            items = [it for it in items if it["img"].name in punya]
            rencana_dipakai = {"peta": v.get("peta") or {}, "versi": nomor}
        split = v.get("rasio") or split
        nama = f"{nama}-v{nomor}"
    else:
        items, _ = await asyncio.to_thread(tugas.saring_dataset, items,
                                           sess.src, settings.uploads_root)

    if not items:
        # Ditolak dengan sebabnya, bukan ZIP kosong yang baru ketahuan salah
        # setelah diunduh dan dibuka.
        return Response(
            i18n.T("belum ada gambar yang dimasukkan ke dataset. Buka Anotasi, "
                   "pilih gambar yang sudah selesai, lalu tekan Tambahkan ke "
                   "dataset."),
            status_code=409, media_type="text/plain; charset=utf-8")
    # Tag ikut sebagai berkas terpisah: tidak satu pun format dataset punya
    # tempat untuknya, dan menyembunyikannya berarti keterangan yang sudah
    # dipasang orang hilang begitu datanya keluar dari aplikasi ini.
    tdata_tag = await asyncio.to_thread(svc_tag.baca, sess.src)
    tag_peta = {}
    for it in items:
        r = svc_tag.untuk(tdata_tag, svc_tag.kunci_gambar(sess.src, it["img"]))
        if r["tag"] or r["batch"]:
            tag_peta[it["img"].name] = r

    # Template keypoint projek untuk ekspor YOLO-pose (diabaikan format lain).
    skeleton = None
    if format == "yolo-pose":
        tdata_sk = await asyncio.to_thread(tugas.baca_projek, sess.src,
                                           settings.uploads_root)
        skeleton = tdata_sk.get("skeleton")

    try:
        data = await asyncio.to_thread(
            export.zip_dataset, items, nama, format, bool(gambar),
            export.baca_rasio(split), names, rencana_dipakai, tag_peta, skeleton)
    except ValueError as e:
        return Response(str(e), status_code=409,
                        media_type="text/plain; charset=utf-8")
    berkas = f"{nama}-{format}.zip"
    r = Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{berkas}"',
        "Content-Length": str(len(data)),
    })
    # Penanda "byte-nya sudah mulai mengalir", dibaca browser lewat cookie.
    #
    # Unduhan lewat <a href> tidak punya kejadian yang bisa ditunggu JS: begitu
    # diklik, tidak ada apa pun yang memberi tahu bahwa servernya sedang
    # bekerja. Padahal ZIP paragon 1,27 GB butuh 33 detik untuk dibentuk, dan
    # dataset 11 ribu gambar sekitar 13 menit. Selama itu tombolnya tampak
    # rusak. Cookie ini menandai balasannya sudah dikirim, sehingga JS bisa
    # berhenti menampilkan "menyiapkan".
    if tanda:
        r.set_cookie("unduh_siap", str(tanda), max_age=120, path="/",
                     samesite="lax")
    return r


@router.get("/api/ekspor/asli")
async def ekspor_asli_ringkasan(sess: Session = Depends(current_session_api),
                                settings: Settings = Depends(get_settings)):
    """Angka untuk dibaca SEBELUM unduhannya dimulai.

    Yang paling perlu diketahui lebih dulu adalah berapa banyak yang TIDAK
    ikut: pada dataset yang diunggah dalam keadaan sudah ber-aug-bal, foto
    aslinya bisa tinggal seperlima isi folder, dan angka itu terbaca sebagai
    kehilangan kalau baru ditemukan sesudah ZIP-nya dibuka.
    """
    if sess.src is None:
        return {"ok": False, "error": i18n.T("belum ada dataset yang dibuka")}
    with sess.lock:
        items = list(sess.items)
    items, _ = await asyncio.to_thread(tugas.saring_dataset, items, sess.src,
                                       settings.uploads_root)
    asli, sisa = export.pisah_turunan(items)
    return {"ok": True, "n": len(asli), "aug": sisa["aug"], "bal": sisa["bal"],
            "n_obj": sum(len(it["shapes"]) for it in asli)}


@router.get("/ekspor/asli")
async def ekspor_asli(tanda: str = "",
                      sess: Session = Depends(current_session),
                      settings: Settings = Depends(get_settings)):
    """
    Unduh dataset ASLI: satu ZIP datar berisi images/ + labels/.

    Terpisah dari /ekspor dan memang tidak diberi satu pun pilihan. /ekspor
    melayani halaman Versi, tempat orang memilih format, rasio split, dan resep
    augmentasi; yang keluar dari sana adalah HASIL pilihan-pilihan itu. Rute
    ini menjawab pertanyaan yang berlawanan — "kembalikan dataset saya seperti
    sebelum semua itu" — dan setiap pilihan yang ditambahkan di sini justru
    menjauhkannya dari jawaban itu.
    """
    if sess.src is None:
        return Response(i18n.T("belum ada dataset terbuka"), status_code=400,
                        media_type="text/plain; charset=utf-8")
    nama = sess.src.name
    with sess.lock:
        items = list(sess.items)
        names = dict(sess.names)
    items, _ = await asyncio.to_thread(tugas.saring_dataset, items, sess.src,
                                       settings.uploads_root)
    items, sisa = export.pisah_turunan(items)
    if not items:
        return Response(
            i18n.T("tidak ada foto asli yang bisa diunduh. Seluruh isi dataset "
                   "ini hasil augmentasi atau penyeimbangan — foto sumbernya "
                   "ada di tempat lain."), status_code=409,
            media_type="text/plain; charset=utf-8")
    data = await asyncio.to_thread(export.zip_asli, items, nama,
                                   names=names, sisa=sisa)
    r = Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{nama}-asli.zip"',
        "Content-Length": str(len(data)),
    })
    if tanda:
        r.set_cookie("unduh_siap", str(tanda), max_age=120, path="/",
                     samesite="lax")
    return r


# ============================================================
# PEMBELAHAN TRAIN / VALID / TEST
# ============================================================
#
# Dijalankan sebagai langkah tersendiri, bukan diam-diam saat mengunduh.
# Dua alasan. Pertama, membaca isi tiap gambar memakan waktu — diukur 56 ms
# per gambar, jadi satu juta gambar berarti berjam-jam; itu tidak boleh
# menggantung di dalam satu permintaan HTTP. Kedua, dan lebih penting:
# pembelahan yang tidak bisa diperiksa lebih dulu adalah pembelahan yang
# tidak bisa dipercaya. Angkanya harus bisa dibaca SEBELUM ZIP puluhan
# gigabyte dibuat.


def ringkas_rencana(r: dict | None) -> dict | None:
    """Rencana tanpa `peta`-nya.

    Petanya bisa memuat sejuta nama berkas; mengirimnya ke browser di setiap
    pembaruan ringkasan akan menghabiskan memori di kedua sisi tanpa ada yang
    membacanya.
    """
    if not r:
        return None
    return {k: v for k, v in r.items() if k != "peta"}


@router.post("/api/split/jalankan")
async def split_jalankan(split_q: str = Query("", alias="split"),
                         sess: Session = Depends(current_session_api),
                         settings: Settings = Depends(get_settings)):
    if sess.src is None:
        return {"ok": False, "error": i18n.T("belum ada dataset terbuka")}
    # Splitting memeriksa isi tiap gambar; pada dataset sebesar sebelas ribu
    # foto itu menit-menit CPU. Hasilnya cuma menempel di sesi pemanggilnya,
    # jadi ini bukan soal merusak data orang lain — melainkan soal siapa yang
    # boleh memicu pekerjaan seberat itu berkali-kali.
    tdata = await asyncio.to_thread(tugas.baca_projek, sess.src,
                                    settings.uploads_root)
    if tdata["pemilik"] and not tugas.boleh_kelola(tdata, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik projek yang bisa menjalankan splitting")}
    # TANPA pastikan_geometri di sini, dan itu disengaja: splitting tak
    # membaca satu titik pun (app/services/split.py nol kemunculan `pts`), ia
    # membagi per gambar. Memasangnya di sini cuma menambah tunggu 4,78 detik
    # pada projek besar untuk hasil yang sama persis.
    with sess.lock:
        items = list(sess.items)
    items, hitung = await asyncio.to_thread(tugas.saring_dataset, items,
                                            sess.src, settings.uploads_root)
    if not items:
        return {"ok": False, "error": (
            i18n.T(
                "belum ada gambar yang dimasukkan ke dataset. Splitting bekerja pada "
                "isi dataset, bukan pada seluruh gambar yang diunggah."))}

    sess.split_batal = False
    split.bersihkan_maju(sess.user)
    _log.info("permintaan splitting dari %r untuk %s", sess.user, sess.src)
    rasio = export.baca_rasio(split_q)
    try:
        r = await asyncio.to_thread(
            split.rencanakan, items, rasio,
            kunci=sess.user, batal=lambda: sess.split_batal)
    except split.Dibatalkan:
        split.bersihkan_maju(sess.user)
        _log.warning("splitting dihentikan oleh %r", sess.user)
        return {"ok": False, "batal": True, "error": "dihentikan"}
    except Exception:
        # Dicatat lengkap dengan jejaknya. Tanpa ini, satu-satunya jejak
        # kegagalan adalah bilah progres yang berhenti di tengah, dan tidak
        # ada yang bisa dibaca sesudahnya.
        split.bersihkan_maju(sess.user)
        _log.exception("splitting GAGAL untuk %s", sess.src)
        raise
    # Rasionya ikut disimpan DI DALAM rencananya. Satu rencana hanya sah
    # untuk rasio yang memesannya: petanya sudah berisi keputusan train/valid/
    # test per berkas, dan mengganti angka rasio sesudahnya tidak menggeser
    # satu pun di antaranya. Tanpa catatan ini wizard tidak punya cara tahu
    # bahwa yang terpasang sudah bukan jawaban atas pertanyaan yang sekarang.
    r["rasio"] = [round(x, 6) for x in rasio]
    sess.rencana_split = r
    return {"ok": True, **ringkas_rencana(r)}


@router.get("/api/split/rencana")
async def split_rencana(sess: Session = Depends(current_session_api),
                        settings: Settings = Depends(get_settings)):
    """
    Rencana anti-bocor yang SEDANG tersimpan di sesi ini, kalau ada.

    Rencananya hidup di sesi server, bukan di halaman. Sebelum ada endpoint
    ini penandanya cuma satu variabel JavaScript: memuat ulang halaman Versi
    membuat wizard lupa, menampilkan "pemeriksaan isi gambarnya belum
    dijalankan", dan mengunci tombol Lanjut -- padahal rencananya masih utuh
    di server. Satu-satunya jalan keluar yang kelihatan adalah mengulang
    splitting yang di projek besar makan menit-menit CPU untuk hasil yang
    sama persis.

    `baru` dihitung di sini dan bukan di klien, karena cuma di sini petanya
    bisa dibaca tanpa mengirim sejuta nama berkas ke browser. Gambar yang
    belum ada saat rencana dibuat tidak ikut dijaga rencana itu: ia jatuh ke
    aturan cadangan berbasis hash nama berkas (export.bagi_split), jadi
    diam-diam kehilangan perlindungan yang justru diminta.
    """
    r = sess.rencana_split
    if not r:
        return {"ok": True, "ada": False}
    baru = 0
    if sess.src is not None:
        with sess.lock:
            items = list(sess.items)
        items, _ = await asyncio.to_thread(tugas.saring_dataset, items,
                                           sess.src, settings.uploads_root)
        peta = r.get("peta") or {}
        baru = sum(1 for it in items if it["img"].name not in peta)
    return {"ok": True, "ada": True, "baru": baru, **ringkas_rencana(r)}


@router.get("/api/split/kemajuan")
async def split_kemajuan(sess: Session = Depends(current_session_api)):
    """Ditanyakan berkala selagi /api/split/jalankan masih menggantung."""
    k = split.kemajuan(sess.user)
    return {"ok": True, "fase_nama": split.FASE.get(k.get("fase"), ""), **k}


@router.post("/api/split/batal")
async def split_batal(sess: Session = Depends(current_session_api)):
    sess.split_batal = True
    return {"ok": True}


@router.post("/api/split/lupakan")
async def split_lupakan(sess: Session = Depends(current_session_api)):
    """Kembali ke pembelahan cepat berbasis nama berkas."""
    sess.rencana_split = None
    split.bersihkan_maju(sess.user)
    return {"ok": True}
