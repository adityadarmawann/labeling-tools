"""
Penugasan pelabelan: mengundang anggota, membagi gambar, menyatakan selesai.

Semua rute di sini bekerja pada dataset yang SEDANG dibuka sesi, sama seperti
rute tag. Itu disengaja: kunci gambar dihitung relatif terhadap akar projek,
dan menerima path bebas berarti menerima kunci yang tidak pernah bisa
diverifikasi ada di projek itu.

Yang boleh apa diputuskan services/tugas.py, bukan di sini. Rute ini hanya
menerjemahkan HTTP.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ..config import Settings, get_settings
from ..deps import current_session, current_session_api, bodi_json
from ..services import tag as svc_tag
from ..services import projek as svc_projek
from ..services import tugas as svc
from ..services import konteks_kisi
from ..services import surel
from ..session import Session
from ..templating import templates
from .. import i18n

# Batas satu permintaan borongan, sama dengan di rute tag. Bukan penjagaan
# keamanan — penjaganya per gambar — melainkan supaya satu permintaan tidak
# menahan proses selama menit.
MAKS_SEKALI = 50_000

router = APIRouter(tags=["tugas"])

# Ubin yang digambar sekaligus di halaman bagi. Di atas ini daftarnya
# dipotong dan sisanya cukup disebut angkanya: dua puluh ribu ubin
# membuat halaman berat padahal yang diputuskan cuma berapa banyak dan
# untuk siapa.
MAKS_UBIN = 400


def _siap(sess: Session) -> tuple[dict | None, str]:
    if sess.src is None:
        return None, i18n.T("belum ada dataset terbuka")
    return svc.baca_projek(sess.src, get_settings().uploads_root), ""


def _paths(nilai):
    """
    Daftar path dari bodi. None kalau bentuknya bukan larik atau teks.

    Dibedakan dari daftar kosong dengan sengaja: yang kosong itu permintaan
    tanpa isi, yang salah bentuk itu permintaan yang keliru, dan keduanya
    pantas dijawab berbeda.
    """
    if nilai is None:
        return []
    if isinstance(nilai, (list, tuple)):
        return [str(x) for x in nilai]
    return [str(nilai)] if isinstance(nilai, str) else None


def _akun_sah(nama: str, settings: Settings) -> str:
    """
    Pesan penolakan kalau `nama` bukan akun terdaftar, atau "".

    Sebelumnya nama apa pun diterima: yang tidak terdaftar, yang 300 karakter,
    bahkan "../../etc/passwd". Job untuk pelabel hantu mengunci gambarnya —
    tidak ada yang bisa menyuntingnya lagi kecuali pemilik projek, dan tidak
    ada satu pun layar yang menjelaskan kenapa.
    """
    from ..security import load_users

    if not nama:
        return i18n.T("belum memilih pelabelnya")
    if nama not in load_users(settings.users_file):
        return (i18n.T(
            "akun '%(a1)s' tidak terdaftar; buatkan akunnya dulu di halaman Kelola "
            "akun, atau undang lewat alamat surel",
            a1=f'{nama[:40]}'))
    return ""


def _kunci(sess: Session, paths: list[str]) -> tuple[list[str], int]:
    """
    Path dari peramban -> kunci projek, hanya yang benar-benar ada.

    Mengembalikan juga berapa yang TIDAK dikenal. Dulu path asing dibuang
    diam-diam, jadi "dilewati" pada balasan pembagian tidak pernah
    menghitungnya: enam path masuk, satu terbagi, dua dilaporkan dilewati, dan
    tiga sisanya tidak disebut di mana pun.

    Ganda dibuang. Antarmukanya sendiri tidak bisa menghasilkan path ganda,
    tetapi rutenya menyimpannya apa adanya dan papan lalu mempercayainya
    selamanya: satu gambar dikirim tiga kali menjadi "3 gambar, 0 dikerjakan".
    """
    out, tidak_dikenal = [], 0
    terlihat = set()
    for p in paths[:200_000]:
        it = sess.find(p)
        if it is None:
            tidak_dikenal += 1
            continue
        k = svc_tag.kunci_gambar(sess.src, it["img"])
        if k not in terlihat:
            terlihat.add(k)
            out.append(k)
    return out, tidak_dikenal


def _belum_ditugaskan(sess: Session, d, data: dict, batch: str = "") -> list[str]:
    """
    Kunci gambar yang belum ditugaskan ke siapa pun, urut seperti di halaman.

    Dipakai halaman /bagi DAN rute pembaginya, supaya keduanya tidak pernah
    berbeda pendapat tentang apa yang sedang dibagikan.
    """
    ditugaskan = {k for x in data["tugas"].values() for k in (x.get("gambar") or [])}
    dimasukkan = svc.set_dimasukkan(data)      # himpunan, lihat set_dimasukkan()
    tdata_tag = svc_tag.baca_cepat(d)
    out = []
    for it in sess.items:
        k = svc_tag.kunci_gambar(d, it["img"])
        if k in ditugaskan:
            continue
        # Sudah masuk dataset = sudah selesai, bukan "belum ditugaskan" (sejalan
        # dengan papan Anotasi). Tanpa ini, unggahan dataset jadi muncul lagi di
        # /bagi dan ikut terbagi ke pelabel padahal sudah jadi dataset.
        if k in dimasukkan:
            continue
        # Dibatasi ke satu unggahan kalau diminta: membagi biasanya dilakukan
        # per unggahan, dan menyodorkan seluruh sisa projek saat yang dimaksud
        # satu folder membuat slidernya menunjuk kumpulan yang salah.
        if batch and svc_tag.untuk(tdata_tag, k)["batch"] != batch:
            continue
        out.append(k)
    return out


@router.get("/anotasi", response_class=HTMLResponse)
async def halaman_papan(request: Request, ds: str = "", urut: str = "terbaru",
                        # Saringan papan. Tiga kolom merender SELURUH kartu
                        # tanpa paginasi dan tanpa saringan apa pun: pada
                        # projek dengan 40 tugas, satu-satunya cara mencari
                        # pekerjaan seseorang adalah membaca satu per satu.
                        # CVAT dan Label Studio sama-sama punya saringan
                        # assignee dan state di papan pekerjaannya.
                        pelabel_q: str = Query("", alias="pl"),
                        keadaan_q: str = Query("", alias="kd"),
                        cari_q: str = Query("", alias="q"),
                        sess: Session = Depends(current_session),
                        settings: Settings = Depends(get_settings)):
    """
    Papan anotasi: siapa mengerjakan apa, dan sudah sejauh mana.

    Tiga kolom, sepadan dengan papan Roboflow. Yang menggerakkan kolomnya bukan
    tombol melainkan keadaan: sebuah job pindah ke Dikerjakan begitu ada satu
    gambarnya berlabel, dan ke Selesai begitu seluruhnya masuk dataset.
    """
    from ..services import projek as sp
    from ..services import scanner

    d = sp.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return RedirectResponse("/pilih", status_code=303)
    if str(sess.src or "") != str(d):
        await asyncio.to_thread(sess.load, d)
    else:
        # periksa_disk, BUKAN segarkan: halaman ini menampilkan DAFTAR gambar,
        # dan frame hasil ekstraksi video (atau gambar yang dibuang) ditulis ke
        # disk tanpa menaikkan penanda in-app, jadi segarkan() melewatkannya dan
        # papan/pembagian tampak KOSONG padahal gambarnya ada. periksa_disk
        # menangkapnya lewat tanda tangan folder, sama seperti grid Dataset.
        await asyncio.to_thread(sess.periksa_disk)

    data = svc.baca_projek(d, settings.uploads_root)
    # Bersihkan job 0 gambar yang terlanjur ada (leftover dari membagi gambar
    # yang semuanya sudah ditugaskan). Tidak ada pekerjaan yang hilang — memang
    # kosong — dan sesudahnya papan tidak lagi menampilkan job yang membingungkan.
    if any(not (t.get("gambar") or []) for t in data.get("tugas", {}).values()):
        await asyncio.to_thread(svc.buang_job_kosong, d, data["pemilik"] or sess.user)
        data = svc.baca_projek(d, settings.uploads_root)
    pr = await asyncio.to_thread(sp.konteks, d, settings.uploads_root, sess.user)

    with sess.lock:
        items = list(sess.items)
    # Kunci tiap gambar dihitung SEKALI PER PINDAI, bukan sekali per render.
    # Dulu dihitung ulang di tiap muat halaman; terukur pada coca-cola
    # (29.907 gambar) 501,9 ms dari 612,2 ms persiapan halaman ini, dibayar
    # setiap orang setiap kali, untuk peta yang isinya tidak pernah berbeda
    # selama daftar itemnya sama. Kini disimpan di hasil pindai bersama.
    kunci_dari = sess.kunci_peta()
    semua = set(kunci_dari.values())
    # Bersihkan catatan tag milik gambar yang sudah TAK ADA (mis. sesudah hapus
    # batch): kalau tidak, nama batch-nya menetap sebagai "scope" hantu di
    # pemilih /bagi dan menggelembungkan hitungan. rapikan() menulis HANYA kalau
    # memang ada yang yatim, jadi murah saat bersih. Padanan klip_tag.rapikan.
    await asyncio.to_thread(svc_tag.rapikan, d, semua)
    # "Sudah dikerjakan" berarti punya berkas anotasi, TERMASUK yang ditandai
    # latar. Menandai gambar sebagai tanpa objek adalah keputusan yang sudah
    # diambil; menghitungnya sebagai belum dikerjakan membuat kemajuan pelabel
    # yang datasetnya banyak latar tampak macet.
    berlabel = {kunci_dari[id(it)] for it in items
                if scanner.severity(it) != "stop"}
    # Hasil auto-label yang belum diperiksa manusia, per gambar. Dari field
    # item pemindai (ikut cache, jadi gratis) -> kartu batch bisa menyebut
    # berapa yang menunggu verifikasi tanpa membaca satu .json pun lagi.
    dicek = {kunci_dari[id(it)] for it in items
             if scanner.severity(it) != "stop" and it.get("perlu_dicek")}

    # Nama unggahan tiap gambar, dipakai mengelompokkan kolom pertama.
    # Disusun sekali lalu dipakai ulang sampai daftar item atau berkas tagnya
    # berubah; dulu disusun ulang atas seluruh projek di tiap render, 29,9 ms
    # pada coca-cola, dibayar setiap orang setiap kali.
    batch_dari = sess.batch_peta()

    # Nama sumber dataset (data.yaml ekspor Roboflow) buat menamai kartu kolom
    # Dataset — unggahan dataset jadi yang auto-masuk tampil sebagai kartu.
    sumber_impor = scanner.nama_sumber_dataset(d)
    papan = svc.papan(data, berlabel, semua, batch_dari, dicek, urut,
                      sumber_impor)

    # Saringan papan, dipasang SESUDAH kartunya disusun supaya angka per-orang
    # dan hitungan kolom tetap menghitung keseluruhan, bukan hasil saringan.
    # Daftar pilihannya juga diambil dari kartu yang BELUM disaring, kalau
    # tidak memilih satu pelabel akan membuat pelabel lain hilang dari menu.
    n_kartu_semua = len(papan["kartu"])      # SEBELUM disaring
    pelabel_ada = sorted({k["pelabel"] for k in papan["kartu"] if k["pelabel"]})
    pelabel_f = pelabel_q if pelabel_q in pelabel_ada else ""
    keadaan_f = keadaan_q if keadaan_q in (svc.BARU, svc.JALAN,
                                           svc.SELESAI) else ""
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
    return templates.TemplateResponse(request, "anotasi.html", {
        "pelabel_ada": pelabel_ada, "pelabel_f": pelabel_f,
        "keadaan_f": keadaan_f, "cari_papan": cari_p,
        "n_kartu_semua": n_kartu_semua,
        "sess": sess, "pr": pr, "aktif": "anotasi",
        "boleh_kelola": svc.boleh_kelola(data, sess.user),
        "boleh_bagi": svc.boleh_bagi(data, sess.user),
        # Boleh mengerjakan gambar yang belum ditugaskan ke siapa pun. Lebih
        # longgar dari boleh_bagi: Labeler berakses "semua" ikut, karena
        # haknya memang berlaku untuk gambar apa pun di projek ini.
        "boleh_lepas": svc.boleh_labeli_lepas(data, sess.user),
        "pemilik": data["pemilik"] or sess.user,
        "aku": sess.user,
        # Dipakai kolom "Dikerjakan" yang kosong untuk membedakan anggota yang
        # menunggu dibagi dari orang yang kebetulan lewat.
        "anggota_semua": set(data["anggota"]),
        "urut_pilihan": i18n.Tpeta(svc.URUT_PAPAN),
        # Format anotasi yang dituju projek. `jenis` kosong berarti belum
        # ditentukan orang; `jenis_efektif` yang benar-benar dipakai, ditebak
        # dari bentuk terbanyak. Keduanya dikirim supaya layar bisa membedakan
        # "otomatis (poligon)" dari "poligon" yang dipilih sengaja.
        "jenis": data.get("jenis_anotasi") or "",
        "jenis_efektif": svc.jenis_berlaku(data, items),
        "jenis_pilihan": svc.JENIS_ANOTASI,
        **papan,
    })


@router.post("/api/tugas/jenis")
async def set_jenis(ds: str = "", jenis: str = "",
                    sess: Session = Depends(current_session_api),
                    settings: Settings = Depends(get_settings)):
    """
    Tetapkan format anotasi yang dituju projek: "poligon", "kotak", atau ""
    untuk kembali ke tebakan otomatis.

    Hanya pemilik/pengelola. Setelan ini menentukan bentuk mana yang dianggap
    tidak sesuai, dan bentuk tak sesuai dikembalikan ke antrean kerja saat
    versi dibuat -- jadi ia mengubah pekerjaan orang lain, bukan cuma tampilan.
    """
    d = svc_projek.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return {"ok": False, "error": i18n.T("projek tidak ada")}
    data = await asyncio.to_thread(svc.baca_projek, d, settings.uploads_root)
    if not svc.boleh_kelola(data, sess.user):
        return {"ok": False, "error": i18n.T("hanya pemilik projek yang mengubah ini")}
    try:
        r = await asyncio.to_thread(svc.set_jenis, d, jenis, sess.user)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, **r}


@router.get("/api/tugas/skeleton")
async def get_skeleton(ds: str = "", sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """Template skeleton (keypoint) projek — untuk kanvas & editor template.

    Boleh dilihat SIAPA PUN anggota (pelabel perlu tahu nama/urutan keypoint
    agar bisa melabeli), tapi hanya pemilik yang mengubahnya (POST)."""
    # ds kosong = projek yang SEDANG dibuka (dipakai dari kanvas /label).
    d = svc_projek.temukan(settings.uploads_root, sess.user, ds) if ds else sess.src
    if d is None:
        return {"ok": False, "error": i18n.T(
            "projek tidak ada / belum ada yang dibuka")}
    data = await asyncio.to_thread(svc.baca_projek, d, settings.uploads_root)
    if not svc.boleh_lihat(data, sess.user):
        return {"ok": False, "error": i18n.T("bukan anggota projek ini")}
    return {"ok": True, "skeleton": data.get("skeleton"),
            "jenis": data.get("jenis_anotasi", ""),
            "boleh_ubah": svc.boleh_kelola(data, sess.user)}


@router.get("/api/tugas/tata-contoh")
async def tata_contoh(ds: str = "",
                      sess: Session = Depends(current_session_api),
                      settings: Settings = Depends(get_settings)):
    """Tata letak keypoint contoh, diambil dari anotasi projek yang sudah ada.

    Dipakai "Drop semua" ketika projek belum pernah menyimpan tata letak
    default. Membaca saja: siapa pun yang boleh membuka projeknya boleh
    memintanya, sama seperti ia boleh melihat anotasi yang jadi sumbernya.
    """
    d = svc_projek.temukan(settings.uploads_root, sess.user, ds) if ds else sess.src
    if d is None:
        return {"ok": False, "error": i18n.T(
            "projek tidak ada / belum ada yang dibuka")}
    data = await asyncio.to_thread(svc.baca_projek, d, settings.uploads_root)
    titik = ((data.get("skeleton") or {}).get("titik")) or []
    if not titik:
        return {"ok": False, "error": i18n.T(
            "projek ini belum punya template keypoint")}
    r = await asyncio.to_thread(svc.tata_contoh, d, titik)
    if not r:
        return {"ok": False, "error": i18n.T(
            "belum ada satu pun instance lengkap untuk dicontoh")}
    return {"ok": True, **r}


@router.post("/api/tugas/skeleton")
async def post_skeleton(request: Request, ds: str = "",
                        sess: Session = Depends(current_session_api),
                        settings: Settings = Depends(get_settings)):
    """Tetapkan template skeleton projek (nama keypoint + edge + flip_idx).

    Hanya pemilik. Jumlah & posisi keypoint ditentukan PER PROJEK di sini —
    court 33 titik, botol 4 titik, dst. Menyimpan template berisi otomatis
    menandai projek sebagai jenis 'kerangka'."""
    d = svc_projek.temukan(settings.uploads_root, sess.user, ds) if ds else sess.src
    if d is None:
        return {"ok": False, "error": i18n.T(
            "projek tidak ada / belum ada yang dibuka")}
    data = await asyncio.to_thread(svc.baca_projek, d, settings.uploads_root)
    if not svc.boleh_kelola(data, sess.user):
        return {"ok": False, "error": i18n.T("hanya pemilik projek yang mengubah ini")}
    body = await bodi_json(request)
    template = body.get("skeleton") if isinstance(body.get("skeleton"), dict) else body
    r = await asyncio.to_thread(svc.set_skeleton, d, template, sess.user)
    return {"ok": True, **r}


@router.post("/api/tugas/kelas-starter")
async def post_kelas_starter(request: Request, ds: str = "",
                             sess: Session = Depends(current_session_api),
                             settings: Settings = Depends(get_settings)):
    """Muat/ganti daftar kelas STARTER projek — nama kelas yang muncul di
    dropdown pelabelan SEBELUM ada objek dilabeli. Body: {"set": "basket"}
    (dari registri KELAS_STARTER) ATAU {"kelas": ["a","b"]} eksplisit; []
    mengosongkan. Hanya pemilik — ini taksonomi tingkat projek."""
    d = svc_projek.temukan(settings.uploads_root, sess.user, ds) if ds else sess.src
    if d is None:
        return {"ok": False, "error": i18n.T(
            "projek tidak ada / belum ada yang dibuka")}
    data = await asyncio.to_thread(svc.baca_projek, d, settings.uploads_root)
    if not svc.boleh_kelola(data, sess.user):
        return {"ok": False, "error": i18n.T("hanya pemilik projek yang mengubah ini")}
    body = await bodi_json(request)
    nama_set = str(body.get("set") or "").strip().lower()
    if nama_set:
        kelas = svc.KELAS_STARTER.get(nama_set)
        if kelas is None:
            return {"ok": False, "error": i18n.T(
                "set kelas '%(a1)s' tak dikenal",
                a1=f'{nama_set}')}
    else:
        kelas = body.get("kelas") or []
    r = await asyncio.to_thread(svc.set_kelas_awal, d, kelas, sess.user)
    return {"ok": True, **r}


@router.post("/api/tugas/warna-kelas")
async def post_warna_kelas(request: Request, ds: str = "",
                           sess: Session = Depends(current_session_api),
                           settings: Settings = Depends(get_settings)):
    """Tetapkan/hapus warna identitas satu kelas. Body: {"nama": "...",
    "warna": "#rrggbb"} (warna "" / tak sah -> kembali ke warna palet bawaan).
    Warna identitas itu keputusan tingkat projek, jadi hanya pemilik atau Editor
    yang boleh mengubahnya; pelabel ikut melihat hasilnya."""
    d = svc_projek.temukan(settings.uploads_root, sess.user, ds) if ds else sess.src
    if d is None:
        return {"ok": False, "error": i18n.T(
            "projek tidak ada / belum ada yang dibuka")}
    data = await asyncio.to_thread(svc.baca_projek, d, settings.uploads_root)
    if not svc.boleh_bagi(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau Editor yang bisa mengubah warna kelas")}
    body = await bodi_json(request)
    r = await asyncio.to_thread(svc.set_warna_kelas, d, body.get("nama"),
                                body.get("warna"), data["pemilik"])
    if r.get("error"):
        return {"ok": False, "error": r["error"]}
    return {"ok": True, **r}


@router.get("/api/tugas/aksi")
async def get_aksi(ds: str = "", sess: Session = Depends(current_session_api),
                   settings: Settings = Depends(get_settings)):
    """Daftar kelas aksi projek (projek VIDEO sub-jenis aksi).

    Sama bentuk izinnya dengan /api/tugas/skeleton: SIAPA PUN anggota boleh
    melihat (pelabel perlu tahu daftar kelas untuk melabeli klip), hanya pemilik
    yang mengubah (POST)."""
    d = svc_projek.temukan(settings.uploads_root, sess.user, ds) if ds else sess.src
    if d is None:
        return {"ok": False, "error": i18n.T(
            "projek tidak ada / belum ada yang dibuka")}
    data = await asyncio.to_thread(svc.baca_projek, d, settings.uploads_root)
    if not svc.boleh_lihat(data, sess.user):
        return {"ok": False, "error": i18n.T("bukan anggota projek ini")}
    return {"ok": True, "aksi": data.get("aksi"),
            "boleh_ubah": svc.boleh_kelola(data, sess.user)}


@router.post("/api/tugas/aksi")
async def post_aksi(request: Request, ds: str = "",
                    sess: Session = Depends(current_session_api),
                    settings: Settings = Depends(get_settings)):
    """Tetapkan daftar kelas aksi projek (nama kelas + merge + kelas negatif).

    Hanya pemilik. Jumlah & nama kelas ditentukan PER PROJEK di sini — bebas,
    bukan daftar tetap. Padanan POST /api/tugas/skeleton (owner-only write,
    members read)."""
    d = svc_projek.temukan(settings.uploads_root, sess.user, ds) if ds else sess.src
    if d is None:
        return {"ok": False, "error": i18n.T(
            "projek tidak ada / belum ada yang dibuka")}
    data = await asyncio.to_thread(svc.baca_projek, d, settings.uploads_root)
    if not svc.boleh_kelola(data, sess.user):
        return {"ok": False, "error": i18n.T("hanya pemilik projek yang mengubah ini")}
    body = await bodi_json(request)
    template = body.get("aksi") if isinstance(body.get("aksi"), dict) else body
    r = await asyncio.to_thread(svc.set_aksi, d, template, sess.user)
    return {"ok": True, **r}


@router.get("/tugas/{tid}", response_class=HTMLResponse)
async def halaman_job(request: Request, tid: str, ds: str = "",
                      saring_q: str = Query("semua", alias="saring"),
                      dsf_q: str = Query("semua", alias="dsf"),
                      kelas_q: list[str] = Query([], alias="c"),
                      latar_q: int = Query(0, alias="bg"),
                      per_q: int = Query(0, alias="per"),
                      hal_q: int = Query(1, alias="hal"),
                      dari_q: int = Query(0, alias="dari"),
                      # Cari nama berkas dan urutan. Halaman INILAH yang bisa
                      # berisi 11 ribu gambar, dan sampai sekarang ia satu-
                      # satunya kisi tanpa keduanya: urutannya dipaku nama naik
                      # dan Ctrl+F peramban cuma mengenai 50 ubin yang tampil.
                      cari_q: str = Query("", alias="q"),
                      urut_q: str = Query("nama", alias="s"),
                      # Tag dan unggahan, kosakata yang SAMA dengan kisi
                      # Dataset (tg/bt) supaya satu tautan berlaku di kedua
                      # halaman dan label.js tak perlu daftar kunci kedua.
                      tag_q: list[str] = Query([], alias="tg"),
                      flag_q: list[str] = Query([], alias="fl"),
                      batch_q: str = Query("", alias="bt"),
                      sess: Session = Depends(current_session),
                      settings: Settings = Depends(get_settings)):
    """
    Rincian satu job: apa saja isinya, mana yang sudah dikerjakan, dan mana
    yang sudah dinyatakan masuk dataset.

    Di sinilah pekerjaan yang sudah selesai dipindahkan ke dataset. Melabeli
    dan menyatakan selesai sengaja dua tindakan terpisah: yang pertama
    dilakukan berkali-kali sambil ragu, yang kedua sekali dan berakibat.

    Saringan (tab dan kelas) dan paginasi dikerjakan DI SERVER, sama seperti
    grid Dataset. Dulu seluruh isi job dirender sekali jalan lalu disaring di
    peramban: job produksi berisi 11.409 gambar berarti 11.409 kartu, HTML
    15,8 MB, dan setiap muat halaman menembakkan 11.409 permintaan thumbnail.
    Menyaring di peramban tidak menolong — kartunya tetap harus dikirim dan
    dibangun dulu sebelum ada yang bisa disembunyikan.
    """
    from ..routers.review import (PER_BAWAAN, PER_PILIHAN,
                                per_efektif, simpan_per)
    from ..services import projek as sp
    from ..services import scanner

    d = sp.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return RedirectResponse("/pilih", status_code=303)
    if str(sess.src or "") != str(d):
        await asyncio.to_thread(sess.load, d)
    else:
        # Isi projek dipindai sekali lalu dipakai dari ingatan. Sejak
        # pekerjaannya dibagi, anotasi yang dibuat pelabel tidak pernah
        # terlihat oleh pemilik projek — papan kemajuannya membeku di angka
        # saat ia membukanya, dan memuat ulang halaman tidak menolong.
        # periksa_disk (bukan segarkan) supaya gambar yang ditambah/ dibuang di
        # disk (mis. frame ekstraksi) ikut tertangkap, seperti grid Dataset.
        await asyncio.to_thread(sess.periksa_disk)

    data = svc.baca_projek(d, settings.uploads_root)
    job = data["tugas"].get(tid)
    if job is None:
        return RedirectResponse(f"/anotasi?ds={ds}", status_code=303)

    pr = await asyncio.to_thread(sp.konteks, d, settings.uploads_root, sess.user)

    with sess.lock:
        items = list(sess.items)
    punya = set(job.get("gambar") or [])
    # Kelas objek skeleton projek, dipakai melipat instance pose jadi satu
    # objek alih-alih 33 "kelas" bernama slot titik.
    skel_kelas = str(((data.get("skeleton") or {}).get("kelas") or "")).strip()
    dimasukkan = svc.set_dimasukkan(data)      # himpunan, lihat set_dimasukkan()
    isi = []
    for it in items:
        k = svc_tag.kunci_gambar(d, it["img"])
        if k not in punya:
            continue
        sev = scanner.severity(it)
        # Objek per kelas gambar ini, dengan instance pose dilipat. Dihitung
        # SEKALI lalu dipakai dua kali (daftar kelas + jumlah objek).
        per_kelas, _ = scanner.objek_per_kelas(it, skel_kelas)
        isi.append({
            "it": it, "kunci": k,
            # Latar TERMASUK sudah dianotasi. Menandai gambar tanpa objek
            # adalah keputusan yang sudah diambil, bukan pekerjaan yang belum
            # dikerjakan, dan memisahkannya jadi kolom sendiri membuat angka
            # "sudah dianotasi" mengecil setiap kali seseorang menyelesaikan
            # satu contoh negatif.
            "berlabel": sev != "stop",
            "latar": sev == "bg",
            # Hasil auto-label yang belum diverifikasi manusia. Dari item scan
            # (gratis, ikut cache) -> badge + tab + hitungan tanpa baca .json lagi.
            "perlu_dicek": (sev != "stop") and bool(it.get("perlu_dicek")),
            # Kelas yang ADA di gambar ini, dan berapa OBJEK tiap kelasnya.
            # Aturan pelipatan instance pose sama dengan kisi Dataset dan
            # halaman Lihat (scanner.objek_per_kelas): tanpa itu satu gambar
            # court berisi satu objek mendaftar 33 "kelas" bernama slot titik.
            "kelas": sorted(per_kelas),
            "objek": per_kelas,
            "di_dataset": k in dimasukkan,
        })
    # Urutan dasar yang stabil sebelum disaring. Kuncinya SAMA dengan kunci
    # nama milik konteks_kisi.urutkan (huruf dikecilkan dulu): dua kunci nama
    # yang berbeda di satu halaman adalah persis yang membuat nomor "642 /
    # 1217" muncul di kanvas saat yang diklik gambar pertama.
    isi.sort(key=lambda x: x["it"]["img"].name.lower())

    # Angka tab dan bilah kemajuan dihitung dari SELURUH isi job, bukan dari
    # halaman yang sedang tampil: "Belum dianotasi 86" harus tetap 86 di
    # halaman berapa pun.
    n_semua = len(isi)
    n_label = sum(1 for x in isi if x["berlabel"])
    n_latar = sum(1 for x in isi if x["latar"])
    n_ds = sum(1 for x in isi if x["di_dataset"])
    n_dicek = sum(1 for x in isi if x["perlu_dicek"])
    n_verif = sum(1 for x in isi if x["berlabel"] and not x["perlu_dicek"])
    # Tahap alur kerja "sudah dilabeli, belum di dataset": gambar yang
    # pekerjaannya selesai tapi belum dikumpulkan. Dihitung langsung, bukan
    # n_label - n_ds: tidak semua yang di dataset harus berlabel, jadi selisih
    # itu bisa meleset. Inilah angka tahap ke-3 di baris alur job.html.
    n_label_belum_ds = sum(1 for x in isi if x["berlabel"] and not x["di_dataset"])
    # Kelas yang benar-benar dipakai DI JOB INI, bukan seluruh projek: saringan
    # yang menawarkan kelas yang tidak ada isinya selalu memberi nol, dan yang
    # membacanya menyangka jatahnya kosong.
    kelas_hitung: dict[str, int] = {}
    kelas_objek: dict[str, int] = {}
    for x in isi:
        for k2 in x["kelas"]:
            kelas_hitung[k2] = kelas_hitung.get(k2, 0) + 1
            kelas_objek[k2] = kelas_objek.get(k2, 0) + x["objek"].get(k2, 0)

    # -- saringan, DI SERVER (dulu di job.js) --------------------------------
    saring = (saring_q if saring_q in ("semua", "belum", "sudah", "dicek",
                                       "verif") else "semua")
    # Latar termasuk "sudah dianotasi": menandai gambar tanpa objek adalah
    # keputusan yang sudah diambil, bukan pekerjaan yang belum dikerjakan.
    if saring == "belum":
        tampil = [x for x in isi if not x["berlabel"]]
    elif saring == "sudah":
        tampil = [x for x in isi if x["berlabel"]]
    elif saring == "dicek":
        # Hasil auto-label yang BELUM diverifikasi manusia (field item dari scan,
        # gratis). "berlabel" sudah tercakup di perlu_dicek, tetapi dibiarkan
        # eksplisit agar niatnya jelas.
        tampil = [x for x in isi if x["perlu_dicek"]]
    elif saring == "verif":
        # Sudah dilabeli DAN sudah dilewati manusia. Pasangan dari "dicek":
        # tanpa dia, "sudah" mencampur hasil AI mentah dengan yang benar-benar
        # selesai diperiksa, dan tidak ada cara melihat kemajuan verifikasi.
        tampil = [x for x in isi if x["berlabel"] and not x["perlu_dicek"]]
    else:
        tampil = list(isi)
    # Saringan status dataset — terpisah dari status anotasi. Pada projek besar
    # gambar yang SUDAH dianotasi tapi BELUM dimasukkan ke dataset tersebar di
    # antara ribuan yang sudah masuk, dan tanpa saringan ini tidak ada cara
    # menemukan mana yang tinggal dimasukkan. Justru inilah yang dihitung
    # lencana Anotasi di sidebar.
    dsf = dsf_q if dsf_q in ("semua", "di", "belum") else "semua"
    if dsf == "di":
        tampil = [x for x in tampil if x["di_dataset"]]
    elif dsf == "belum":
        tampil = [x for x in tampil if not x["di_dataset"]]
    # Kelas yang tidak dikenal DI JOB INI tetap dipertahankan, aturan yang
    # SAMA dengan kisi Dataset. Membuangnya membuat saringan diam-diam tidak
    # berlaku: halaman ini lalu menampilkan SELURUH isi job seolah tak ada
    # saringan, sementara kanvas -- yang tak pernah membuangnya -- menyusuri
    # nol gambar. Terukur pada job t10e745f4 (1.217 gambar): menyaring kelas
    # yang tak ada di job itu memberi 1.217 di grid dan 0 di kanvas untuk
    # saringan yang sama persis.
    # Tag dan unggahan yang benar-benar dipakai DI JOB INI, bukan di seluruh
    # projek: daftar yang menawarkan tag tanpa isi selalu memberi nol, dan yang
    # membacanya menyangka jatahnya kosong. Aturan yang sama dengan daftar
    # kelas di atas.
    tdata_tag = svc_tag.baca_cepat(sess.src)
    tag_hitung: dict[str, int] = {}
    flag_hitung: dict[str, int] = {}
    batch_hitung: dict[str, int] = {}
    ket_per_gambar: dict[int, dict] = {}
    for x in isi:
        ket = svc_tag.untuk(tdata_tag, x["kunci"])
        ket_per_gambar[id(x["it"])] = ket
        for t in ket["tag"]:
            tag_hitung[t] = tag_hitung.get(t, 0) + 1
        for t in (x["it"].get("flag") or ()):
            flag_hitung[t] = flag_hitung.get(t, 0) + 1
        if ket["batch"]:
            batch_hitung[ket["batch"]] = batch_hitung.get(ket["batch"], 0) + 1
    tag_hitung = dict(sorted(tag_hitung.items()))
    flag_hitung = dict(sorted(flag_hitung.items()))
    batch_hitung = dict(sorted(batch_hitung.items()))

    # Tak dikenal tetap dipertahankan, alasan yang sama seperti kelas di bawah.
    tag_pilih = [t for t in dict.fromkeys(tag_q) if t]
    flag_pilih = [t for t in dict.fromkeys(flag_q) if t]
    batch_pilih = str(batch_q or "")
    if tag_pilih:
        tp = set(tag_pilih)
        tampil = [x for x in tampil
                  if tp & set(ket_per_gambar[id(x["it"])]["tag"])]
    if batch_pilih:
        tampil = [x for x in tampil
                  if ket_per_gambar[id(x["it"])]["batch"] == batch_pilih]
    if flag_pilih:
        fp = set(flag_pilih)
        tampil = [x for x in tampil if fp & set(x["it"].get("flag") or ())]

    kelas_pilih = [k for k in dict.fromkeys(kelas_q) if k]
    latar_pilih = bool(latar_q)
    if kelas_pilih or latar_pilih:
        # "Punya salah satu", sama seperti di grid: "botol atau latar" adalah
        # satu pertanyaan, dan menuntut keduanya sekaligus hampir tidak pernah
        # yang dimaksud.
        kpset = set(kelas_pilih)
        tampil = [x for x in tampil
                  if (latar_pilih and x["latar"])
                  or (kpset & set(x["kelas"]))]

    # Cari nama berkas. Dipasang SESUDAH saringan lain, sama seperti di kisi
    # Dataset, supaya "cari" selalu berarti "di antara yang sedang tampil".
    cari = (cari_q or "").strip()
    if cari:
        pola = cari.lower()
        tampil = [x for x in tampil if pola in x["it"]["img"].name.lower()]

    # Urutan. Memakai daftar dan fungsi yang SAMA dengan kisi Dataset, bukan
    # daftar kedua: dua daftar urutan pasti berbeda suatu saat, dan halaman
    # yang menawarkan "Objek terbanyak" lalu mengurutkan nama adalah bug yang
    # tak menyalakan alarm apa pun.
    urut = urut_q if urut_q in konteks_kisi.URUT else konteks_kisi.URUT_BAWAAN
    # SELALU lewat urutkan(), termasuk untuk urutan bawaan, dan itu perbaikan
    # atas kesalahan yang persis diperingatkan catatan di atas.
    #
    # Dulu baris ini dilewati saat urut == "nama", dengan anggapan isi.sort di
    # atas sudah menghasilkan urutan yang sama. Tidak sama: isi.sort memakai
    # `name` apa adanya (peka huruf besar-kecil), urutkan() memakai
    # `name.lower()`. Di ASCII, huruf besar mendahului huruf kecil, jadi
    # "detection_NOT_DETECTED_..." berdiri di depan "detection_botol_..." di
    # kisi tetapi di tengah-tengah di snapshot navigasi kanvas.
    #
    # Dilaporkan 11 Desember 2026 pada job t10e745f4 (sirsak-general, 1.217
    # gambar): mengklik gambar PERTAMA di kisi membuka kanvas bertuliskan
    # "642 / 1217". Gambarnya benar, nomornya yang bohong -- dan panah
    # kiri/kanan sesudahnya menyusuri urutan yang bukan urutan di layar.
    pos = {id(it): i for i, it in
           enumerate(konteks_kisi.urutkan([x["it"] for x in tampil], urut))}
    tampil.sort(key=lambda x: pos.get(id(x["it"]), 0))

    # -- paginasi, pola sama persis dengan grid Dataset ----------------------
    per = per_efektif(per_q, request)
    n_tampil = len(tampil)
    n_hal = max(1, -(-n_tampil // per))
    hal = (dari_q - 1) // per + 1 if dari_q > 0 else hal_q
    hal = min(max(hal, 1), n_hal)
    mulai_i = (hal - 1) * per
    halaman = tampil[mulai_i:mulai_i + per]
    # "Diedit <kapan> oleh <siapa>" per ubin — dibaca HANYA untuk halaman yang
    # tampil (bukan seluruh isi job) supaya murah pada projek puluhan ribu.
    for x in halaman:
        x["meta"] = scanner.meta_simpan(x["it"])

    resp = templates.TemplateResponse(request, "job.html", {
        "cari": cari, "urut": urut,
        "urut_pilihan": i18n.Tpeta(konteks_kisi.URUT),
        "tag_hitung": tag_hitung, "batch_hitung": batch_hitung,
        "flag_hitung": flag_hitung, "flag_pilih": flag_pilih,
        "tag_pilih": tag_pilih, "batch_pilih": batch_pilih,
        "sess": sess, "pr": pr, "aktif": "anotasi", "aku": sess.user,
        "tid": tid, "job": job, "isi": halaman,
        "n": n_semua, "n_label": n_label, "n_latar": n_latar,
        "n_dataset": n_ds, "n_dicek": n_dicek, "n_verif": n_verif,
        "kelas_hitung": dict(sorted(kelas_hitung.items())),
        # Pasangan satuannya: kelas_hitung = GAMBAR, kelas_objek = OBJEK.
        "kelas_objek": kelas_objek,
        # Warna kelas pilihan projek untuk swatch di menu saringan kelas.
        "warna_peta": data.get("kelas_warna") or {},
        "persen": round(n_label * 100 / n_semua) if n_semua else 0,
        # Keadaan saringan, supaya tab dan menu kelas tahu yang sedang aktif.
        "saring": saring,
        "dsf": dsf,
        "n_belum_ds": n_semua - n_ds,
        "n_label_belum_ds": n_label_belum_ds,
        "kelas_aktif": set(kelas_pilih),
        "latar_aktif": latar_pilih,
        # Paginasi. `mulai`/`akhir` 1-berbasis untuk "1–50 dari 86".
        "per": per, "per_pilihan": PER_PILIHAN, "per_bawaan": PER_BAWAAN,
        "hal": hal, "n_hal": n_hal, "n_tampil": n_tampil,
        "mulai": mulai_i + 1 if n_tampil else 0,
        "akhir": mulai_i + len(halaman),
        # Yang boleh memindahkan ke dataset: pelabel job ini sendiri, pemilik,
        # atau Editor (yang berhak melabeli SEMUA). Diselaraskan dengan rute
        # /api/tugas/dataset supaya tombolnya tidak tersembunyi dari orang yang
        # rutenya memang mengizinkan.
        "boleh_ubah": (sess.user == job.get("pelabel")
                       or svc.boleh_unggah(data, sess.user)),
        # "Keluarkan dari dataset" & "Hapus dari projek" adalah PENGELOLAAN
        # media: rutenya (ke_dataset-keluarkan, hapus-gambar) menuntut
        # boleh_unggah (pemilik/Editor), BUKAN sekadar pelabel job ini. Dikirim
        # terpisah supaya tombolnya tak muncul untuk pelabel biasa yang pasti
        # ditolak rutenya.
        "boleh_unggah": svc.boleh_unggah(data, sess.user),
    })
    simpan_per(resp, per_q)
    return resp


@router.get("/bagi", response_class=HTMLResponse)
async def halaman_bagi(request: Request, ds: str = "", batch: str = "",
                       sess: Session = Depends(current_session),
                       settings: Settings = Depends(get_settings)):
    """
    Bagi gambar yang belum ditugaskan ke anggota tim.

    Inilah yang menggantikan "langsung ke grid" setelah unggah. Unggahan yang
    selesai lalu mendarat di grid tidak menjawab pertanyaan berikutnya, yaitu
    siapa yang mengerjakan ini; halaman ini yang menjawabnya.
    """
    from ..services import projek as sp

    d = sp.temukan(settings.uploads_root, sess.user, ds)
    if d is None:
        return RedirectResponse("/pilih", status_code=303)
    if str(sess.src or "") != str(d):
        await asyncio.to_thread(sess.load, d)
    else:
        # periksa_disk, BUKAN segarkan: halaman ini menampilkan DAFTAR gambar,
        # dan frame hasil ekstraksi video (atau gambar yang dibuang) ditulis ke
        # disk tanpa menaikkan penanda in-app, jadi segarkan() melewatkannya dan
        # papan/pembagian tampak KOSONG padahal gambarnya ada. periksa_disk
        # menangkapnya lewat tanda tangan folder, sama seperti grid Dataset.
        await asyncio.to_thread(sess.periksa_disk)

    data = svc.baca_projek(d, settings.uploads_root)
    pr = await asyncio.to_thread(sp.konteks, d, settings.uploads_root, sess.user)

    kunci_belum = _belum_ditugaskan(sess, d, data, batch)
    punya = set(kunci_belum)
    belum = [it for it in sess.items
             if svc_tag.kunci_gambar(d, it["img"]) in punya]

    return templates.TemplateResponse(request, "bagi.html", {
        "sess": sess, "pr": pr, "aktif": "anotasi",
        "boleh_kelola": svc.boleh_kelola(data, sess.user),
        "boleh_bagi": svc.boleh_bagi(data, sess.user),
        "pemilik": data["pemilik"] or sess.user,
        "anggota": sorted(data["anggota"]),
        "undangan": svc.undangan_terbuka(data),
        "batch": batch,
        "belum": belum[:MAKS_UBIN],
        "n_belum": len(belum),
        "n_dipotong": max(0, len(belum) - MAKS_UBIN),
    })


@router.get("/api/tugas/calon")
async def calon(sess: Session = Depends(current_session_api),
                settings: Settings = Depends(get_settings)):
    """
    Akun yang bisa ditugaskan.

    Hanya untuk pemilik projek. Daftar akun adalah keterangan tentang orang;
    membukanya ke siapa pun yang punya sesi berarti siapa pun bisa menyusun
    daftar seluruh anggota tim.
    """
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_bagi(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau editor yang bisa membagi tugas")}
    from ..security import load_users
    users = load_users(settings.users_file)
    # Alamat surel hanya untuk orang yang MEMANG sudah di projek ini. Daftar
    # akun sendiri perlu ditampilkan — itu yang dipakai memilih pelabel — tapi
    # alamat surelnya tidak: setiap pengguna terdaftar adalah pemilik
    # projeknya sendiri, jadi "hanya pemilik projek" tidak menyaring siapa pun,
    # dan rute ini sempat menyerahkan seluruh alamat surel tim ke akun mana pun
    # yang membuat satu projek kosong.
    out = []
    for a, r in sorted(users.items()):
        anggota = a in data["anggota"] or a == data["pemilik"]
        info = data["anggota"].get(a) or {}
        # Peran & scope ikut supaya panel bisa menampilkan dan menyuntingnya.
        peran = ("pemilik" if a == data["pemilik"]
                 else svc.sah_peran(info.get("peran")) if a in data["anggota"]
                 else "")
        out.append({"akun": a, "nama": (r.get("nama") or a),
                    "email": (r.get("email") or "") if anggota else "",
                    "anggota": anggota, "peran": peran,
                    "akses": info.get("akses", ""),
                    "batch_scope": info.get("batch", [])})
    # Daftar batch yang ada di projek ini, untuk memilih scope Labeler spesifik.
    # Projek VIDEO: unit kerjanya KLIP, bukan gambar — batch-nya datang dari
    # klip_scan (folder di bawah klip/ + sidecar), bukan dari tag gambar yang
    # memang kosong. Tanpa cabang ini, panel "Bagi tugas" klip menawarkan scope
    # kosong padahal projeknya penuh batch klip.
    if svc_projek.jenis_projek(sess.src) == "video":
        from ..services import klip_scan
        batches = sorted({b for b in
                          klip_scan.pindai(sess.src)["batch_dari"].values() if b})
    else:
        batches = sorted(svc_tag.hitung(svc_tag.baca(sess.src))["batch"].keys())
    return {"ok": True, "akun": out, "pemilik": data["pemilik"],
            "anggota": sorted(data["anggota"]),
            "batch_tersedia": batches,
            # Undangan yang belum dipakai ikut, supaya panelnya bisa
            # menampilkan dan membatalkannya. Tautan yang tidak bisa dicabut
            # berlaku selamanya, dan itu bukan yang dimaksud saat mengundang.
            "undangan": svc.undangan_terbuka(data)}


@router.get("/api/tugas/periksa-akun")
async def periksa_akun(q: str = "", sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """Periksa SATU username/email, untuk dialog "Tugaskan ulang".

    Mengembalikan info akun itu saja kalau ada -- bukan seluruh daftar akun
    (apalagi email tim), supaya tak membocorkan siapa pun. Kalau tak ada dan yang
    diketik sebuah email, `email` ikut dikembalikan supaya bisa dibuatkan
    undangan.
    """
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_bagi(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau editor yang bisa menugaskan")}
    s = (q or "").strip()
    if not s:
        return {"ok": False, "error": i18n.T("isi username ANNOTATE atau email dulu")}
    from ..security import load_users
    users = load_users(settings.users_file)
    low = s.lower()
    ketemu = None
    for akun, rec in users.items():
        surel = str(rec.get("email") or "").strip().lower()
        if akun.lower() == low or (surel and surel == low):
            ketemu = (akun, rec)
            break
    if not ketemu:
        return {"ok": True, "ada": False, "email": s if "@" in s else ""}
    akun, rec = ketemu
    anggota = akun in data["anggota"] or akun == data["pemilik"]
    info = data["anggota"].get(akun) or {}
    peran = ("pemilik" if akun == data["pemilik"]
             else svc.sah_peran(info.get("peran")) if akun in data["anggota"]
             else "")
    return {"ok": True, "ada": True, "akun": akun,
            "nama": rec.get("nama") or akun, "anggota": anggota, "peran": peran}


async def _email_ditambahkan(settings, request, akun: str, projek_nama: str) -> bool:
    """Beri tahu lewat email anggota yang AKUNNYA SUDAH ADA bahwa ia baru
    ditambahkan ke sebuah projek. Diam kalau SMTP mati / akun tak punya email;
    tak pernah menggagalkan undangan. True kalau terkirim."""
    try:
        if not surel.aktif(settings):
            return False
        from ..security import load_users, email_akun
        ke = email_akun(load_users(settings.users_file), akun)
        if not ke:
            return False
        base = (settings.basis_publik
                or (str(request.base_url).rstrip("/") if request else "")).rstrip("/")
        tautan = (base + "/") if base else ""
        return await asyncio.to_thread(surel.kirim_ditambahkan, settings, ke,
                                       projek_nama or "ANNOTATE", tautan)
    except Exception:                                 # noqa: BLE001
        return False


async def _email_ditugaskan(settings, request, akun: str, projek_nama: str,
                            jumlah: int = 0, judul: str = "",
                            satuan: str = "gambar") -> bool:
    """Beri tahu lewat email pelabel bahwa sebuah batch/job baru ditugaskan
    kepadanya. Diam kalau SMTP mati / akun tak punya email; tak pernah
    menggagalkan pembagian. True kalau terkirim."""
    try:
        if not surel.aktif(settings):
            return False
        from ..security import load_users, email_akun
        ke = email_akun(load_users(settings.users_file), akun)
        if not ke:
            return False
        base = (settings.basis_publik
                or (str(request.base_url).rstrip("/") if request else "")).rstrip("/")
        tautan = (base + "/") if base else ""
        return await asyncio.to_thread(surel.kirim_ditugaskan, settings, ke,
                                       projek_nama or "ANNOTATE", jumlah, judul,
                                       tautan, satuan)
    except Exception:                                 # noqa: BLE001
        return False


@router.post("/api/tugas/undang")
async def undang(akun: str = "", peran: str = "pelabel", akses: str = "",
                 batch: str = "", request: Request = None,
                 sess: Session = Depends(current_session_api),
                 settings: Settings = Depends(get_settings)):
    """Undang akun yang sudah ada, dengan peran & scope-nya.

    `peran` = "editor" | "pelabel"; untuk pelabel, `akses` = "semua" |
    "spesifik" dan `batch` daftar nama batch (dipisah koma) untuk scope
    spesifik. `akses` kosong = undangan polos (labeler warisan, lihat service).
    """
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_kelola(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik projek yang bisa mengundang")}
    tolak = _akun_sah(akun, settings)
    if tolak:
        return {"ok": False, "error": tolak}
    if akun == data["pemilik"]:
        # Dulu dijawab ok:true dengan daftar anggota KOSONG — bukan sekadar
        # "tidak berubah", tapi keadaan yang salah — lalu layarnya menoast
        # "X jadi anggota" padahal tidak terjadi apa-apa.
        return {"ok": False, "error": i18n.T("pemilik projek ini tidak perlu diundang")}
    # Sudah anggota SEBELUM ini? Kalau ya, undang() cuma memperbarui peran/
    # scope-nya -> JANGAN kirim ulang email "kamu ditambahkan" (dulu tiap atur
    # ulang lewat kotak Undang memicu email duplikat).
    sudah_anggota = akun in (data.get("anggota") or {})
    r = await asyncio.to_thread(svc.undang, sess.src, data["pemilik"], akun,
                                peran, akses or None, batch)
    # Beri tahu anggota lewat email bahwa ia BARU ditambahkan (kalau SMTP aktif &
    # akunnya punya email). Tak menggagalkan undangan kalau email mati/gagal.
    terkirim = False
    if not sudah_anggota:
        terkirim = await _email_ditambahkan(settings, request, akun,
                                            sess.src.name if sess.src else "")
    return {"ok": True, "email_terkirim": terkirim, **r}


@router.post("/api/tugas/keluarkan-anggota")
async def keluarkan_anggota(akun: str = "",
                            sess: Session = Depends(current_session_api)):
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_kelola(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik projek yang bisa mengeluarkan")}
    # Dulu rute ini menjawab ok:true untuk apa pun — nama hantu, nama kosong,
    # akun yang memang bukan anggota — sehingga salah ketik tidak pernah
    # kelihatan. Dan akun pemilik sendiri diterima, lalu membubarkan job
    # miliknya sendiri sambil melaporkan daftar anggota yang tidak berubah.
    if not akun:
        return {"ok": False, "error": i18n.T("belum memilih siapa yang dikeluarkan")}
    if akun == data["pemilik"]:
        return {"ok": False, "error": i18n.T(
            "pemilik projek tidak bisa dikeluarkan dari projeknya sendiri")}
    if akun not in data["anggota"]:
        return {"ok": False, "error": i18n.T(
            "'%(a1)s' bukan anggota projek ini",
            a1=f'{akun[:40]}')}
    r = await asyncio.to_thread(svc.keluarkan_anggota, sess.src,
                                data["pemilik"], akun)
    return {"ok": True, **r}


@router.post("/api/tugas/atur-anggota")
async def atur_anggota(akun: str = "", peran: str = "", akses: str = "",
                       batch: str = "",
                       sess: Session = Depends(current_session_api)):
    """Ubah peran/scope anggota yang sudah ada. Hanya pemilik projek.

    `peran` kosong = jangan ubah peran; `akses` kosong = jangan ubah akses.
    `batch` (dipisah koma) hanya berlaku saat aksesnya spesifik.
    """
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_kelola(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik projek yang bisa mengatur anggota")}
    if akun == data["pemilik"]:
        return {"ok": False, "error": i18n.T(
            "pengaturan ini untuk anggota, bukan pemilik")}
    if akun not in data["anggota"]:
        return {"ok": False, "error": i18n.T(
            "'%(a1)s' bukan anggota projek ini",
            a1=f'{akun[:40]}')}
    return await asyncio.to_thread(
        svc.atur_anggota, sess.src, data["pemilik"], akun,
        peran=peran or None, akses=akses or None, batch=batch)


@router.post("/api/tugas/undang-email")
async def undang_email(email: str = "", peran: str = "pelabel", akses: str = "",
                       batch: str = "", request: Request = None,
                       sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """
    Undangan untuk orang yang belum punya akun di sini.

    Yang dikembalikan sebuah tautan untuk disalin. Pengirimannya lewat surel
    menyusul; yang dibuat di sini tetap sama persis, jadi menambahkan pengirim
    nanti tidak mengubah apa pun yang sudah terlanjur dibagikan.
    """
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_kelola(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik projek yang bisa mengundang")}

    # Kalau alamat itu sudah dipakai sebuah akun, langsung jadikan anggota:
    # menyuruh orang yang sudah punya akun menerima tautan undangan cuma
    # menambah satu langkah yang tidak menghasilkan apa-apa.
    alamat = (email or "").strip()
    if not alamat:
        return {"ok": False, "error": i18n.T("alamat surel masih kosong")}

    from ..security import load_users
    from ..config import get_settings as _gs
    users = load_users(_gs().users_file)
    for akun, rec in users.items():
        # `or None` penting: akun tanpa email punya kolom kosong, dan
        # membandingkannya dengan alamat kosong membuat orang pertama yang
        # kebetulan belum mengisi email jadi anggota tanpa pernah diundang.
        surel_akun = str(rec.get("email") or "").strip().lower()
        if surel_akun and surel_akun == alamat.lower():
            # Sama seperti /undang: kalau SUDAH anggota, ini cuma memperbarui
            # peran/scope -> jangan kirim ulang email "kamu ditambahkan".
            sudah_anggota = akun in (data.get("anggota") or {})
            r = await asyncio.to_thread(svc.undang, sess.src, sess.user, akun,
                                        peran, akses or None, batch)
            # Akun sudah ada -> bukan tautan, tapi tetap diberi tahu lewat email.
            terkirim = False
            if not sudah_anggota:
                terkirim = await _email_ditambahkan(
                    settings, request, akun, sess.src.name if sess.src else "")
            return {"ok": True, "akun": akun, "sudah_terdaftar": True,
                    "email_terkirim": terkirim, **r}

    try:
        r = await asyncio.to_thread(svc.undang_email, sess.src, sess.user,
                                    alamat, peran, akses or None, batch)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    asal = str(request.base_url).rstrip("/") if request else ""
    tautan = f"{asal}/undangan/{r['token']}"
    # Kirim otomatis kalau SMTP dikonfigurasi; kalau tidak (atau gagal), link
    # tetap dikembalikan supaya bisa dibagikan manual -- undangan tak hilang.
    terkirim = False
    if surel.aktif(settings):
        # Nama projek SEBENARNYA yang ditampilkan ANNOTATE = nama folder projek
        # (projek.ringkas/daftar semuanya memakai d.name). Diambil adaptif dari
        # projek yang sedang dibuka, bukan nilai tetap.
        projek = sess.src.name if sess.src else "ANNOTATE"
        terkirim = await asyncio.to_thread(surel.kirim_undangan, settings,
                                           r["email"], tautan, projek)
    return {"ok": True, "sudah_terdaftar": False, "email": r["email"],
            "tautan": tautan, "terkirim": terkirim}


@router.post("/api/tugas/batalkan-undangan")
async def batalkan_undangan(token: str = "",
                            sess: Session = Depends(current_session_api)):
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_kelola(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik projek yang bisa membatalkan")}
    r = await asyncio.to_thread(svc.batalkan_undangan, sess.src,
                                data["pemilik"], token)
    # ok mengikuti apa yang benar-benar terjadi. Dulu selalu True, dan layarnya
    # menoast "Undangan dibatalkan" untuk token ngawur maupun untuk undangan
    # yang sudah dipakai.
    return {"ok": bool(r.get("dibatalkan")), **r}


@router.get("/undangan/{token}", response_class=HTMLResponse)
async def halaman_undangan(request: Request, token: str,
                           sess: Session = Depends(current_session),
                           settings: Settings = Depends(get_settings)):
    """
    Menerima undangan. Butuh sesi, jadi yang belum punya akun dialihkan ke
    halaman masuk lebih dulu lalu kembali ke sini.
    """
    d = await asyncio.to_thread(svc_projek.cari_undangan,
                                settings.uploads_root, token)
    if d is None:
        return templates.TemplateResponse(request, "undangan.html", {
            "sess": sess, "galat": i18n.T(
                "Undangan ini tidak dikenal atau sudah dibatalkan."), "pr": None})
    hasil = await asyncio.to_thread(svc.pakai_undangan, d, token, sess.user)
    if not hasil.get("ok"):
        return templates.TemplateResponse(request, "undangan.html", {
            "sess": sess, "galat": hasil["error"], "pr": None})
    return templates.TemplateResponse(request, "undangan.html", {
        "sess": sess, "galat": "",
        "pr": {"nama": hasil["nama"], "pemilik": hasil["pemilik"],
               "ds": f"{hasil['pemilik']}/{hasil['nama']}"}})


@router.post("/api/tugas/bagi")
async def bagi(request: Request, sess: Session = Depends(current_session_api),
               settings: Settings = Depends(get_settings)):
    """Buat satu job: sekumpulan gambar untuk satu pelabel."""
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_bagi(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau editor yang bisa membagi tugas")}
    body = await bodi_json(request)
    pelabel = str(body.get("pelabel") or "").strip()
    tolak = _akun_sah(pelabel, settings)
    if tolak:
        return {"ok": False, "error": tolak}
    # Dua cara menyebut apa yang dibagikan.
    #
    # `n` menyerahkan pemilihannya ke server, dan itu yang dipakai halaman
    # /bagi. Sebelumnya peramban yang mengirim daftar path — padahal halaman
    # itu hanya menggambar 400 ubin, sementara slidernya memakai jumlah penuh.
    # Meminta 410 menghasilkan 400 terbagi dan 10 tertinggal diam-diam, dengan
    # kalimat di kepala halaman yang justru berjanji sebaliknya.
    #
    # `gambar` tetap diterima untuk pemilihan yang benar-benar disebut satu per
    # satu, dan untuk pemanggil di luar halaman itu.
    tidak_dikenal = 0
    if body.get("gambar") is None and body.get("n") is not None:
        try:
            n = int(body.get("n"))
        except (TypeError, ValueError):
            return {"ok": False, "error": i18n.T("jumlah gambar harus angka")}
        semua = _belum_ditugaskan(sess, sess.src, data,
                                  str(body.get("batch") or ""))
        if not semua:
            return {"ok": False, "error": i18n.T(
                "tidak ada gambar yang belum ditugaskan")}
        n = max(1, min(n, len(semua)))
        if body.get("acak"):
            # Diacak di server dengan alasan yang sama seperti di layar: nama
            # berkas berurutan hampir selalu berarti waktu pemotretan
            # berurutan, dan membagi berurutan memberi satu orang seluruh sesi
            # pagi. Sebelumnya pengacakan hanya berjalan atas 400 ubin pertama,
            # jadi sisanya tidak pernah punya peluang terpilih.
            import random
            semua = random.sample(semua, len(semua))
        kunci = semua[:n]
    else:
        minta = _paths(body.get("gambar"))
        if minta is None:
            return {"ok": False, "error": i18n.T("daftar gambar harus berupa larik")}
        if not minta:
            return {"ok": False, "error": i18n.T("belum memilih gambar yang dibagikan")}
        kunci, tidak_dikenal = _kunci(sess, minta)
        if not kunci:
            return {"ok": False, "error": i18n.T(
                "tidak satu pun gambar itu ada di projek ini")}
    r = await asyncio.to_thread(svc.tugaskan, sess.src, data["pemilik"], pelabel,
                                kunci, str(body.get("catatan") or ""),
                                str(body.get("judul") or ""))
    if r.get("kosong"):
        return {"ok": False, "error": i18n.T(
            "semua gambar itu sudah ditugaskan ke job lain — tidak ada job baru dibuat")}
    # Path yang tidak dikenal ikut dihitung dilewati: dulu ia dibuang sebelum
    # tugaskan() sempat melihatnya, jadi enam path masuk dan balasannya
    # menyebut satu terbagi, dua dilewati, tanpa menyinggung tiga sisanya.
    r["dilewati"] = r.get("dilewati", 0) + tidak_dikenal
    # Beri tahu pelabel lewat email bahwa ada tugas baru (kecuali kalau ia
    # membagikan ke dirinya sendiri). Tak menggagalkan pembagian kalau email
    # mati/gagal.
    terkirim = False
    if pelabel and pelabel != sess.user:
        terkirim = await _email_ditugaskan(
            settings, request, pelabel,
            sess.src.name if sess.src else "",
            r.get("n", 0), r.get("judul") or str(body.get("judul") or ""))
    return {"ok": True, "email_terkirim": terkirim, **r}


@router.post("/api/tugas/ubah")
async def ubah(id: str = "", pelabel: str = "", catatan: str | None = None,
               judul: str | None = None, request: Request = None,
               sess: Session = Depends(current_session_api),
               settings: Settings = Depends(get_settings)):
    """Tugaskan ulang, ubah catatan, atau ganti judul job."""
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_bagi(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau editor yang bisa mengubah tugas")}
    if pelabel:
        tolak = _akun_sah(pelabel, settings)
        if tolak:
            return {"ok": False, "error": tolak}
    # Keadaan SEBELUM diubah: untuk tahu apakah job benar-benar dipindah ke orang
    # baru (biar notifikasi email hanya terkirim saat penugasan ulang, bukan saat
    # cuma mengganti catatan/judul).
    job_lama = (data.get("tugas") or {}).get(id) or {}
    pelabel_lama = str(job_lama.get("pelabel") or "")
    n_job = len(job_lama.get("gambar") or [])
    try:
        r = await asyncio.to_thread(svc.ubah_job, sess.src, sess.user, id,
                                    pelabel=pelabel or None,
                                    catatan=catatan, judul=judul)
    except KeyError:
        return {"ok": False, "error": i18n.T("tugas %(a1)s tidak ada", a1=f'{id}')}
    # Penugasan ulang ke ORANG BARU -> beri tahu dia lewat email, konsisten
    # dengan /api/tugas/bagi (dulu reassign tak pernah mengirim apa pun).
    terkirim = False
    if pelabel and pelabel != pelabel_lama and pelabel != sess.user:
        terkirim = await _email_ditugaskan(
            settings, request, pelabel, sess.src.name if sess.src else "",
            n_job, r.get("judul") or job_lama.get("judul") or "")
    return {"ok": True, "email_terkirim": terkirim, **r}


@router.post("/api/tugas/bubarkan")
async def bubarkan(id: str = "", sess: Session = Depends(current_session_api)):
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_bagi(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau editor yang bisa membubarkan")}
    r = await asyncio.to_thread(svc.bubarkan, sess.src, sess.user, id)
    return {"ok": True, **r}


def _punya_alur_dataset(data: dict) -> str:
    """
    Pesan penolakan kalau folder ini bukan projek, atau "".

    Folder dataset BERSAMA tidak punya pemilik: ia dibuka lewat path server,
    dipakai beberapa orang, dan tidak punya alur unggah-tugas-dataset sama
    sekali. Tanpa penjagaan ini, boleh_labeli menjawab ya untuk siapa pun di
    sana — tidak ada tugas dan tidak ada anggota — dan satu klik "Tambahkan ke
    dataset" menulis .tugas.json ke folder itu, menyalakan kurasi, lalu
    MENGECILKAN ekspor folder itu untuk semua orang. Terbukti: ekspor turun
    dari 3 gambar jadi 1, dan satu-satunya cara memulihkannya adalah menghapus
    berkasnya dari disk.
    """
    if not data["pemilik"]:
        return (i18n.T(
            "folder dataset bersama tidak punya alur dataset. Salin dulu ke ruang "
            "kerja sendiri lewat halaman Unggah"))
    return ""


@router.post("/api/latar")
async def tandai_latar(request: Request,
                       sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """
    Tandai sekumpulan gambar sebagai latar, atau lepaskan tandanya.

    Latar adalah gambar yang sengaja dinyatakan tidak berisi objek apa pun:
    contoh negatif, dan ia ikut terekspor sebagai berkas label kosong. Itu
    keputusan yang diambil, bukan pekerjaan yang belum dikerjakan.

    Ada versi satu-gambar di /markbg sejak lama, tetapi hanya bisa dijangkau
    dari grid dan halaman Lihat — dan sejak halaman Dataset cuma memuat isi
    dataset, dua-duanya tidak lagi memuat gambar yang justru paling sering
    perlu ditandai latar: yang baru dibagikan dan belum dikerjakan.

    Menandai latar MENULIS berkas anotasi, jadi tiap gambar tunduk pada
    penjaga yang sama dengan menyimpan bentuk. Diperiksa satu per satu, bukan
    sekali di depan: satu daftar bisa memuat gambar milik dua pelabel.
    """
    from ..services import annotations

    if sess.src is None:
        return {"ok": False, "error": i18n.T("belum ada dataset terbuka")}
    body = await bodi_json(request)
    minta = _paths(body.get("gambar"))
    if minta is None:
        return {"ok": False, "error": i18n.T("daftar gambar harus berupa larik")}
    lepas = bool(body.get("lepas"))

    berhasil, tolak = 0, 0
    diubah = []
    with sess.lock:
        for jalur in minta[:MAKS_SEKALI]:
            it = sess.find(jalur)
            if it is None:
                tolak += 1
                continue
            if svc.tolak_tulis(sess.src, sess.user, it["img"]):
                tolak += 1
                continue
            try:
                if lepas:
                    annotations.unmark_background(it)
                else:
                    annotations.mark_background(it)
            except (OSError, annotations.Menolak):
                tolak += 1
                continue
            berhasil += 1
            diubah.append(it["img"])
    if diubah:
        # Sesi LAIN memegang salinan isi projek ini. Tanpa penanda, papan
        # kemajuan mereka membeku di angka sebelum perubahan ini. Gambarnya
        # disebutkan satu per satu supaya mereka cukup membaca ulang yang itu.
        from ..session import tandai_berubah
        for q in diubah:
            tandai_berubah(sess.src, q)
    if not berhasil:
        return {"ok": False,
                "error": i18n.T("tidak satu pun gambar itu bisa diubah")}
    return {"ok": True, "n": berhasil, "ditolak": tolak, "lepas": lepas}


@router.post("/api/tugas/dataset-siap")
async def dataset_siap(request: Request,
                       sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """
    Masukkan borongan gambar yang sudah dianotasi tetapi belum ditugaskan.

    Gambar seperti ini tidak punya jalan lain sama sekali. Halaman job hanya
    memuat yang sudah dibagi, dan halaman Dataset justru belum memuatnya —
    jadi tanpa rute ini satu-satunya cara memasukkannya adalah membagikannya
    lebih dulu ke seseorang, padahal pekerjaannya sudah selesai.

    Yang dimasukkan dipilih di server, bukan dikirim peramban: daftar path dari
    luar bisa memuat gambar yang sedang dikerjakan orang lain.
    """
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    galat = _punya_alur_dataset(data)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_bagi(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau editor yang bisa memasukkan gambar yang belum "
            "ditugaskan")}
    from ..services import scanner

    body = await bodi_json(request)
    # `semua` True = tombol "Masukkan semua" (semua batch). Tanpa itu, `batch`
    # dipakai TEGAS -- termasuk "" untuk kelompok "Tanpa nama unggahan", yang
    # dulu keliru memasukkan seluruh batch.
    batch = None if body.get("semua") else str(body.get("batch") or "")

    with sess.lock:
        items = list(sess.items)
    semua, berlabel, batch_dari = set(), set(), {}
    tdata_tag = svc_tag.baca_cepat(sess.src)
    for it in items:
        k = svc_tag.kunci_gambar(sess.src, it["img"])
        semua.add(k)
        if scanner.severity(it) != "stop":
            berlabel.add(k)
        b = svc_tag.untuk(tdata_tag, k)["batch"]
        if b:
            batch_dari[k] = b

    kunci = svc.belum_ditugaskan_siap(data, berlabel, semua, batch, batch_dari)
    if not kunci:
        return {"ok": False, "error": i18n.T(
            "tidak ada gambar yang sudah dianotasi dan belum ditugaskan di sini")}
    r = await asyncio.to_thread(svc.masukkan, sess.src, kunci, data["pemilik"])
    return {"ok": True, **r}


@router.post("/api/tugas/buang-ai")
async def buang_ai(request: Request,
                   sess: Session = Depends(current_session_api),
                   settings: Settings = Depends(get_settings)):
    """
    Singkirkan hasil auto-label yang BELUM diverifikasi dalam satu lingkup.

    Lingkupnya sama persis dengan yang dipakai auto-label sendiri
    (tugas.target_autolabel dengan sasaran "dicek"), jadi yang dibuang memang
    yang tadi ditulisnya, bukan tebakan lain yang kebetulan mirip.

    Membuang anotasi orang lain adalah pengelolaan, bukan pelabelan, jadi
    haknya sama dengan hapus batch: pemilik atau Editor.
    """
    body = await bodi_json(request)
    ds = str(body.get("ds") or "")
    if ds:
        d0 = svc_projek.temukan(settings.uploads_root, sess.user, ds)
        if d0 is not None and str(sess.src or "") != str(d0):
            await asyncio.to_thread(sess.load, d0)
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_unggah(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau Editor yang bisa membuang hasil AI")}

    tid = str(body.get("job") or "") or None
    batch = body.get("batch")
    batch = None if batch is None else str(batch)
    if tid is None and batch is None:
        return {"ok": False, "error": i18n.T("lingkupnya belum disebut")}

    with sess.lock:
        items = list(sess.items)
    target = svc.target_autolabel(items, data, sess.src, tid=tid, batch=batch,
                                  sasaran="dicek")
    if target is None:
        return {"ok": False, "error": i18n.T("tugas tak dikenal")}

    r = await asyncio.to_thread(svc.buang_hasil_ai, sess.src, target)
    if not r["dibuang"]:
        return {"ok": False,
                "error": i18n.T("tidak ada hasil AI yang belum diverifikasi di sini")}
    # Berkasnya sudah pindah; pindai ulang supaya sesi ini tidak lagi menunjuk
    # anotasi yang tak ada, dan buang cache survei supaya angka di kartu dan
    # sidebar ikut segar.
    await asyncio.to_thread(sess.load, sess.src)
    svc_projek.lupakan_survei(sess.src)
    return {"ok": True, **r}


@router.post("/api/tugas/hapus-batch")
async def hapus_batch(request: Request,
                      sess: Session = Depends(current_session_api),
                      settings: Settings = Depends(get_settings)):
    """
    Buang SEMUA gambar satu batch yang masih "Belum ditugaskan" ke tempat sampah
    projek, bisa dipulihkan.

    Lingkupnya = kartu batch di papan (b.n): gambar batch yang sudah dibagi ke
    orang atau sudah masuk dataset TIDAK ikut — itu ada di kolom lain. Daftarnya
    dihitung di SERVER, bukan dikirim peramban: daftar dari luar bisa memuat
    gambar yang justru sedang dikerjakan orang lain.

    Menghapus MEDIA adalah pengelolaan, bukan pelabelan — jadi hanya pemilik atau
    Editor (boleh_unggah), sama seperti /api/tugas/hapus-gambar.
    """
    body = await bodi_json(request)
    # Tahan banting terhadap RESTART server (mis. sehabis deploy): restart
    # mengosongkan projek yang terbuka di sesi (status di memori), jadi papan
    # yang sudah terbuka lalu menekan "Hapus batch" tanpa ini dijawab "belum ada
    # dataset terbuka" dan batchnya tampak tak terhapus. `ds` dari peramban
    # membuka ulang projeknya lebih dulu.
    ds = str(body.get("ds") or "")
    if ds:
        d0 = svc_projek.temukan(settings.uploads_root, sess.user, ds)
        if d0 is not None and str(sess.src or "") != str(d0):
            await asyncio.to_thread(sess.load, d0)
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_unggah(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau Editor yang bisa menghapus batch")}
    batch = str(body.get("batch") or "")

    with sess.lock:
        items = list(sess.items)
    semua, batch_dari, peta = set(), {}, {}
    tdata_tag = svc_tag.baca_cepat(sess.src)
    for it in items:
        k = svc_tag.kunci_gambar(sess.src, it["img"])
        semua.add(k)
        peta[k] = it
        b = svc_tag.untuk(tdata_tag, k)["batch"]
        if b:
            batch_dari[k] = b

    # Pemilik boleh membuang batch-nya sendiri walau sudah DITUGASKAN KE DIRINYA
    # (unggahan kini auto-ditugaskan ke pemilik, jadi tanpa ini batch baru pun tak
    # bisa dihapus). Yang ditugaskan ke labeler LAIN atau sudah di dataset tetap
    # dilindungi. Gambar yang boleh dibuang dilepas dari job pemilik lebih dulu.
    kunci, lindungi_lain, lindungi_ds = svc.keys_batch_hapus(
        data, semua, batch, batch_dari, data["pemilik"])
    boleh = [peta[k] for k in kunci if k in peta]
    if not boleh:
        pesan = i18n.T("tidak ada gambar di batch itu yang bisa kamu hapus")
        tambahan = []
        if lindungi_lain:
            tambahan.append(f"{lindungi_lain} sudah ditugaskan ke orang lain")
        if lindungi_ds:
            tambahan.append(f"{lindungi_ds} sudah masuk dataset")
        if tambahan:
            pesan += " (" + ", ".join(tambahan) + ")"
        return {"ok": False, "error": pesan}
    await asyncio.to_thread(svc.lepas_dari_job_pemilik, sess.src,
                            data["pemilik"], kunci)
    r = await asyncio.to_thread(svc.buang_gambar, sess.src, boleh, data["pemilik"])
    # Berkasnya sudah pindah dari disk; pindai ulang supaya sesi ini tidak lagi
    # menunjuk gambar yang tak ada, dan buang cache survei supaya kartu/sidebar
    # (yang membaca survei, bukan sess.items) ikut segar -- tanpa ini angka
    # "Belum ditugaskan" di sidebar tetap memuat gambar yang sudah dibuang.
    await asyncio.to_thread(sess.load, sess.src)
    svc_projek.lupakan_survei(sess.src)
    # Menghapus batch = beres, jadi spanduk status ekstraksi video yang SUDAH
    # kelar untuk projek ini ikut dibersihkan. User tak perlu menekan tombol x
    # terpisah: sekali klik "Hapus batch", notifikasinya langsung hilang juga.
    # Ekstraksi yang MASIH berjalan tak tersentuh (dijaga _status_hapus).
    try:
        from .uploads import _status_hapus
        await asyncio.to_thread(_status_hapus, sess.src, None)
    except Exception:                                 # noqa: BLE001
        pass
    return {"ok": True, **r, "batch": batch,
            "dilindungi": lindungi_lain + lindungi_ds}


@router.post("/api/tugas/kirim-ke-projek")
async def kirim_ke_projek(request: Request,
                          sess: Session = Depends(current_session_api),
                          settings: Settings = Depends(get_settings)):
    """
    Salin gambar satu job ke projek LAIN milik sendiri. Sumber tak berubah;
    gambar mendarat di "Belum ditugaskan" tujuan, ditandai batch senama judul
    job supaya jadi satu kartu di sana.

    Body `label` menentukan anotasinya ikut atau tidak. Bawaannya TIDAK ikut,
    sama seperti perilaku lama, supaya pemanggil lama tak berubah artinya.

    Mengelola media = pemilik atau Editor (boleh_unggah), dan harus boleh_unggah
    juga di projek TUJUAN. Kemajuan dilaporkan lewat /api/impor/kemajuan.
    """
    body = await bodi_json(request)
    # Tahan banting terhadap restart (sama seperti hapus-batch): `ds` membuka
    # ulang projek sumber kalau sesi kehilangannya sesudah deploy.
    ds = str(body.get("ds") or "")
    if ds:
        d0 = svc_projek.temukan(settings.uploads_root, sess.user, ds)
        if d0 is not None and str(sess.src or "") != str(d0):
            await asyncio.to_thread(sess.load, d0)
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_unggah(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau Editor yang bisa mengirim gambar ke projek lain")}

    job_id = str(body.get("job") or "")
    job = (data.get("tugas") or {}).get(job_id)
    if not job:
        return {"ok": False, "error": i18n.T("job tidak ditemukan")}

    tujuan_nama = svc_projek.bersihkan_nama(str(body.get("tujuan") or ""))
    if not tujuan_nama:
        return {"ok": False, "error": i18n.T("projek tujuan belum dipilih")}
    d_tujuan = svc_projek.temukan(settings.uploads_root, sess.user, tujuan_nama)
    if d_tujuan is None or not d_tujuan.is_dir():
        return {"ok": False, "error": i18n.T(
            "projek tujuan '%(a1)s' tidak ada",
            a1=f'{tujuan_nama}')}
    if str(d_tujuan) == str(sess.src):
        return {"ok": False, "error": i18n.T("projek sumber dan tujuan sama")}
    tdata = await asyncio.to_thread(svc.baca_projek, d_tujuan,
                                    settings.uploads_root)
    if not svc.boleh_unggah(tdata, sess.user):
        return {"ok": False, "error": i18n.T(
            "kamu tak punya hak unggah di projek tujuan")}

    # Kunci job -> berkas nyata lewat peta sesi sumber.
    with sess.lock:
        items = list(sess.items)
    kd = sess.kunci_peta()
    peta = {kd[id(it)]: it["img"] for it in items}
    gambar = [peta[k] for k in (job.get("gambar") or []) if k in peta]
    if not gambar:
        return {"ok": False,
                "error": i18n.T(
                    "job ini tak punya gambar yang masih ada untuk disalin")}

    # Nama batch di tujuan = judul job SEPERTI YANG TERTULIS DI KARTUNYA.
    #
    # Dulu baris ini membaca job["judul"] langsung, dan itu KOSONG untuk hampir
    # semua job: judul yang terbaca di kartu biasanya datang dari lapis kedua,
    # yaitu nama unggahan yang paling banyak menyumbang isinya. Akibatnya orang
    # mengirim kartu bertuliskan "HI-29Sept-11Nov" lalu mencarinya di projek
    # tujuan dengan nama itu, dan yang ada di sana bernama
    # "dari-sirsak-general". Dilaporkan 11 Desember 2026, 1.700 gambar.
    batch_nama = svc.judul_job(job, [k for k in (job.get("gambar") or [])
                                     if k in peta],
                               sess.batch_peta()) or f"dari-{sess.src.name}"
    # Projek tujuan tunduk aturan dataset dulu (sama dgn gabung): gambar dari
    # projek lain itu baru -- belum ditugaskan, belum diperiksa, belum masuk dataset.
    await asyncio.to_thread(svc.mulai_kurasi, d_tujuan,
                            svc_projek.pemilik_dari(settings.uploads_root, d_tujuan))
    try:
        hasil = await asyncio.to_thread(
            svc_projek.salin_gambar_ke_projek, d_tujuan, gambar, batch_nama,
            kunci=sess.user, label=bool(body.get("label")),
            sumber=sess.src)
    except svc_projek.Tolak as e:
        return {"ok": False, "error": str(e)}

    if sess.src and str(sess.src) == str(d_tujuan):
        await asyncio.to_thread(sess.reload)   # tujuan kebetulan sedang dibuka
    return {"ok": True, **hasil}


@router.post("/api/tugas/dataset")
async def ke_dataset(request: Request,
                     sess: Session = Depends(current_session_api)):
    """
    Masukkan atau keluarkan gambar dari dataset.

    Inilah yang menentukan isi ekspor, splitting, dan versi. Yang boleh
    memasukkan hanya pemilik projek dan pelabel gambar itu sendiri: menyatakan
    pekerjaan orang lain selesai bukan keputusan yang pantas diambil diam-diam.
    """
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    galat = _punya_alur_dataset(data)
    if galat:
        return {"ok": False, "error": galat}
    body = await bodi_json(request)
    minta = _paths(body.get("gambar"))
    if minta is None:
        return {"ok": False, "error": i18n.T("daftar gambar harus berupa larik")}
    kunci, _ = _kunci(sess, minta)
    if not kunci:
        return {"ok": False, "error": i18n.T(
            "tidak satu pun gambar itu ada di projek ini")}

    # Pemiliknya diambil dari data yang sudah dibaca lewat letak folder, bukan
    # dari akun pemanggil. Rute inilah satu-satunya penulis berkas tugas yang
    # penjaganya bukan boleh_kelola, jadi tanpa ini folder dataset bersama yang
    # belum berpemilik mencatat pemanggil pertamanya sebagai pemilik.
    pemilik = data["pemilik"]
    keluarkan = bool(body.get("keluarkan"))

    if keluarkan:
        # MENGELUARKAN dari dataset itu kurasi, bukan pelabelan, jadi hanya
        # pemilik atau Editor — bukan setiap pelabel yang kebetulan berhak
        # menyunting gambarnya. Tanpa batas ini, labeler menyeluruh bisa
        # menarik gambar keluar dari job orang lain se-projek.
        if not svc.boleh_unggah(data, sess.user):
            return {"ok": False, "error": i18n.T(
                "hanya pemilik atau Editor yang bisa mengeluarkan gambar dari dataset")}
        # Apakah penugasannya ikut dilepas DIPILIH pemanggil, sebab itu
        # keputusan yang berbeda. Grid Dataset ("Kembalikan ke Anotasi")
        # memang bermaksud melepas keduanya dan mengatakannya di konfirmasi.
        # Halaman job tidak: di sana orang menarik gambar keluar dari dataset
        # supaya diperiksa lagi oleh pelabel yang SAMA, dan melepas
        # penugasannya membuat gambar itu keluar dari kartu batch induknya
        # lalu jatuh ke "Belum ditugaskan" seolah tak pernah dikerjakan.
        # Bawaannya True supaya pemanggil lama tak berubah perilakunya.
        lepas_tugas = bool(body.get("lepas_tugas", True))
        ditolak = 0
        r = await asyncio.to_thread(svc.keluarkan, sess.src, kunci, pemilik,
                                    lepas_tugas)
    else:
        # MEMASUKKAN gambar yang sudah dilabeli adalah bagian dari pelabelan,
        # jadi pelabel boleh memasukkan gambar yang BERHAK ia sunting — dicek
        # per gambar DENGAN batch-nya, persis penjaga simpan (tolak_tulis), biar
        # labeler spesifik tak salah ditolak atas gambar dalam scope-nya.
        # Diperiksa per gambar supaya "pilih semua" di halaman seorang pelabel
        # tidak jatuh ke nol gara-gara gambar orang lain.
        tagdata = await asyncio.to_thread(svc_tag.baca, sess.src)
        boleh = [k for k in kunci
                 if svc.boleh_labeli(data, sess.user, k,
                                     svc_tag.untuk(tagdata, k).get("batch", ""))]
        ditolak = len(kunci) - len(boleh)
        if not boleh:
            return {"ok": False, "error": i18n.T(
                "%(a1)s gambar bukan jatah sendiri; hanya pelabelnya atau pemilik "
                "projek yang bisa memasukkannya ke dataset",
                a1=f'{ditolak}')}
        kunci = boleh
        # Hanya gambar yang SUDAH dianotasi — berlabel ATAU ditandai latar —
        # yang boleh masuk dataset. Yang belum dianotasi (severity "stop")
        # disingkirkan di sini, bukan sekadar ditanyakan di peramban: konfirmasi
        # peramban bisa dilewati, dan satu gambar tanpa label yang lolos ke
        # dataset ikut terekspor lalu mengajari model sebuah contoh yang tak
        # punya jawaban. Latar TERMASUK dianotasi (menandai gambar tanpa objek
        # adalah keputusan yang sudah diambil).
        from ..services import scanner
        with sess.lock:
            items = list(sess.items)
        sev_dari = {svc_tag.kunci_gambar(sess.src, it["img"]): scanner.severity(it)
                    for it in items}
        berlabel = [k for k in kunci if sev_dari.get(k) != "stop"]
        belum = len(kunci) - len(berlabel)
        if not berlabel:
            return {"ok": False, "ditolak": ditolak, "belum_dianotasi": belum,
                    "error": i18n.T(
                        "%(a1)s gambar belum dianotasi. Hanya gambar yang sudah "
                        "dianotasi (berlabel atau ditandai latar) yang bisa masuk "
                        "dataset",
                        a1=f'{belum}')}
        kunci = berlabel
        r = await asyncio.to_thread(svc.masukkan, sess.src, kunci, pemilik)
        r["belum_dianotasi"] = belum
    r["ditolak"] = ditolak

    # `total` dihitung ulang atas gambar yang BENAR-BENAR ada di dataset
    # sekarang. Angka mentah dari berkasnya ikut menghitung catatan milik
    # gambar yang berkasnya sudah dibuang, dan angka yang lebih besar daripada
    # isi ZIP-nya membuat orang mengira ekspornya kehilangan sesuatu.
    with sess.lock:
        items = list(sess.items)
    kd = sess.kunci_peta()
    ada = {kd[id(it)] for it in items}
    data = await asyncio.to_thread(svc.baca, sess.src, sess.user)
    r["total"] = sum(1 for k in data["dataset"] if k in ada)
    return {"ok": True, **r}


@router.post("/api/tugas/hapus-gambar")
async def hapus_gambar(request: Request,
                       sess: Session = Depends(current_session_api),
                       settings: Settings = Depends(get_settings)):
    """
    Buang sekumpulan gambar dari projek ke tempat sampah, bisa dipulihkan.

    Destruktif walau ke sampah: berkasnya benar-benar pindah dari folder yang
    dipindai, jadi ia hilang dari grid, job, dan dataset seketika. Menghapus
    MEDIA adalah pengelolaan, bukan pelabelan — jadi hanya pemilik atau Editor,
    bukan setiap pelabel yang kebetulan bisa menyunting label gambar itu. Labeler
    yang "cuma label" tidak menghapus gambar orang (apalagi se-projek).
    """
    data, galat = _siap(sess)
    if galat:
        return {"ok": False, "error": galat}
    if not svc.boleh_unggah(data, sess.user):
        return {"ok": False, "error": i18n.T(
            "hanya pemilik atau Editor yang bisa menghapus gambar dari projek")}
    body = await bodi_json(request)
    minta = _paths(body.get("gambar"))
    if minta is None:
        return {"ok": False, "error": i18n.T("daftar gambar harus berupa larik")}

    # Path -> item hasil pindai (yang memegang letak berkasnya di disk). Yang
    # tak ada di projek dihitung ditolak, bukan menggagalkan seluruh daftar.
    boleh, ditolak = [], 0
    for p in minta:
        it = sess.find(p)
        if it is None:
            ditolak += 1
            continue
        boleh.append(it)
    if not boleh:
        return {"ok": False,
                "error": i18n.T("tidak satu pun gambar itu ada di projek ini")}

    r = await asyncio.to_thread(svc.buang_gambar, sess.src, boleh, data["pemilik"])
    # Berkasnya sudah pindah dari disk; pindai ulang supaya sesi ini tidak lagi
    # menunjuk gambar yang tak ada, dan indeks find()-nya ikut segar.
    await asyncio.to_thread(sess.load, sess.src)
    r["ditolak"] = ditolak
    return {"ok": True, **r}
