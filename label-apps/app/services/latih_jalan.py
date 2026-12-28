"""
Proses yang benar-benar melatih. Dijalankan latih.jalankan() sebagai
SUBPROSES TERLEPAS, bukan sebagai thread di dalam server.

    python -m app.services.latih_jalan <folder-projek> <nomor>

Kenapa berkas tersendiri, bukan fungsi biasa:

  1. Ia harus hidup melewati matinya server. Training memakan berjam-jam,
     sedangkan server dev menyalakan ulang dirinya tiap kali ada berkas
     berubah. Subproses dengan sesi sendiri tidak ikut terbawa.

  2. Namanya muncul di /proc/<pid>/cmdline, dan latih.hidup() memakainya untuk
     memastikan pid yang tercatat memang masih proses training kita — bukan
     proses lain yang kebetulan mendapat nomor pid yang sama sesudah yang asli
     mati. Tanpa pemeriksaan itu, training yang sudah lama berhenti bisa
     terlihat "berjalan" selamanya di layar.

  3. Ultralytics mengimpor torch, matplotlib, dan lainnya seberat beberapa
     detik. Menaruhnya di proses terpisah membuat server tidak pernah
     membayar ongkos itu.

SATU TRAINING PADA SATU WAKTU
Kuncinya berkas (flock), bukan variabel di memori — justru karena prosesnya
terpisah dan bisa hidup melewati server. Satu training YOLO mengisi hampir
seluruh VRAM; dua sekaligus di kartu 8 GB bukan dua kali lebih cepat melainkan
dua-duanya gagal kehabisan memori. Yang tidak kebagian menunggu, dan selama
menunggu statusnya "antre" supaya terlihat di layar.
"""
from __future__ import annotations

import fcntl
import json
import os
import sys
import tempfile
import time
import traceback
from datetime import datetime
from pathlib import Path

# Dijalankan sebagai modul dengan cwd di akar aplikasi, jadi impor relatif
# paket tetap berlaku.
from . import latih
from . import gpu_sinyal
from . import sehat

KUNCI_GPU = Path(tempfile.gettempdir()) / "labelapp-latih-gpu.lock"


def _sekarang() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# REKAMAN KEADAAN MESIN (logikanya di services/sehat.py, dipakai bersama
# backend Server dan Kaggle).
#
# Training LOKAL berbagi RAM dengan ANNOTATE dan SAM. Pada 14 Desember 2026
# kombinasi itu menghabiskan RAM server paul: kernel membunuh proses ber-RSS
# 10,6 GB jam 09:32:31 dan SELURUH server tak bisa diakses. _jaga_ram di bawah
# lahir dari kejadian itu dan MENCEGAH pengulangannya, tetapi ia tidak pernah
# MENCATAT: sesudah kejadian tak ada satu angka pun yang bisa ditunjuk untuk
# menjawab "seberapa dekat tadi". Di sini keadaannya direkam.
#
# Statusnya di tingkat modul, bukan di dalam main(): proses ini satu run, dan
# blok `except` di main() harus bisa memotret walau kegagalannya terjadi
# sebelum baris yang mendefinisikan apa pun di dalam try.
_SEHAT = {"t": 0.0, "eks": {}}


def _potret(ds, nomor: int, sebab: str, kernel: bool = False) -> None:
    """Satu potret keadaan mesin INI -> .latih/L<n>/sehat.log. Tak melempar."""
    try:
        dl = latih.dir_latih(ds, nomor)
        _SEHAT["eks"] = sehat.rekam(sehat.sh, dl, ds, nomor, sebab,
                                    _SEHAT["eks"], akar=str(dl),
                                    pid=os.getpid(), kernel=kernel,
                                    mesin="lokal")
        _SEHAT["t"] = time.time()
    except Exception:                                   # noqa: BLE001
        pass                                            # pemantauan tak boleh menggagalkan training


def _data_yaml(ds: Path, nomor_versi: int) -> Path:
    """data.yaml milik versi yang dipakai sebagai sumber."""
    from . import buatversi

    d = buatversi.dir_versi(ds, nomor_versi)
    p = d / "data.yaml"
    if not p.exists():
        raise FileNotFoundError(
            f"versi v{nomor_versi} belum punya data.yaml di {d} — "
            "versinya mungkin dihapus atau dibuat sebelum ekspor YOLO ada")
    return p


def main() -> int:
    if len(sys.argv) < 3:
        print("pemakaian: latih_jalan <folder-projek> <nomor>", file=sys.stderr)
        return 2
    ds, nomor = Path(sys.argv[1]), int(sys.argv[2])

    isi = latih.baca(ds, nomor)
    if isi is None:
        print(f"training L{nomor} tidak ada di {ds}", file=sys.stderr)
        return 2

    try:
        yaml = _data_yaml(ds, int(isi["versi"]))
    except Exception as e:                       # noqa: BLE001
        latih.perbarui(ds, nomor, keadaan="gagal", galat=str(e)[:300],
                       selesai_pada=_sekarang())
        latih.beritahu_hasil(ds, nomor)
        print(f"GAGAL sebelum mulai: {e}", file=sys.stderr)
        return 1

    # ---- antre: satu training pada satu waktu ----
    KUNCI_GPU.touch(exist_ok=True)
    f = open(KUNCI_GPU, "r+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print("  giliran langsung didapat")
    except OSError:
        print("  menunggu giliran — ada training lain yang memakai GPU")
        # Keadaan "antre" sudah terlihat di layar sebagai lencana sendiri,
        # tetapi tidak menyebut SEBAB antrenya. "Antre" yang tak berkesudahan
        # tanpa alasan sama membingungkannya dengan bilah 0% yang diam.
        #
        # MESINNYA IKUT DISEBUT. ANNOTATE menjalankan training di tiga tempat
        # (GPU server ini, GPU clvision lewat SSH, GPU Kaggle) dan dua di
        # antaranya punya antreannya sendiri. "Menunggu giliran GPU" tanpa
        # menyebut yang mana membuat orang mencari masalah di mesin yang salah.
        latih.perbarui(ds, nomor, keadaan="antre",
                       tahap="menunggu training lain selesai memakai GPU "
                             "server ini",
                       terdengar=_sekarang())
        fcntl.flock(f, fcntl.LOCK_EX)            # menunggu sampai dapat
        print("  giliran didapat")

    # GPU kini dipegang training ini. Tandai supaya SAM di proses app memilih CPU
    # selama training, tak merebut VRAM. Penanda dilepas di blok finally.
    #
    # PID-NYA WAJIB DISEBUT. Pemanggilan tanpa argumen ditolak oleh penjaga di
    # gpu_sinyal (lihat alasannya di sana), jadi penegasan ulang sesudah flock
    # ini dulu tidak pernah benar-benar terjadi: yang tercatat di log tiap
    # training hanyalah "tandai_latih dipanggil tanpa pid; penanda TIDAK
    # ditulis". Di sini os.getpid() memang proses training, bukan proses
    # aplikasi, jadi inilah satu-satunya tempat yang boleh memakainya.
    gpu_sinyal.tandai_latih(os.getpid())
    t0 = time.time()
    # Babak sebelum epoch pertama: memuat model lalu menelusuri dan memeriksa
    # seluruh label dataset. Pada versi puluhan ribu gambar itu beberapa menit
    # tanpa satu pun angka -- bilah di kartu diam di 0% dan tak ada yang
    # memberi tahu bahwa ia sedang bekerja. Dikosongkan di epoch pertama.
    latih.perbarui(ds, nomor, keadaan="jalan", mulai_pada=_sekarang(),
                   pid=os.getpid(), terdengar=_sekarang(),
                   tahap="memuat model dan memeriksa label dataset")
    # Potret DASAR, diambil sebelum model dimuat. Tanpa sampel "sebelum",
    # sampel saat gagal tak punya pembanding dan angkanya tak bisa dibaca.
    _potret(ds, nomor, "mulai")
    try:
        os.environ.setdefault("YOLO_VERBOSE", "False")
        from ultralytics import YOLO

        par = dict(isi.get("par") or {})
        keluar = latih.dir_latih(ds, nomor)

        print(f"  model  : {isi['bobot']}")
        print(f"  data   : {yaml}")
        print(f"  tugas  : {isi['tugas']}  | epochs {par.get('epochs')}  "
              f"batch {par.get('batch')}  imgsz {par.get('imgsz')}")
        print(f"  warna  : hsv_h={par.get('hsv_h')} hsv_s={par.get('hsv_s')} "
              f"bgr={par.get('bgr')}")
        sys.stdout.flush()

        model = YOLO(isi["bobot"])

        # Ultralytics dimatikan verbose-nya di atas — kalau tidak, bilah tqdm
        # per-batch membanjiri log 400 epoch. Sebagai gantinya kita tulis SATU
        # baris ringkas TIAP epoch (loss latih + mAP val + menit berjalan),
        # supaya panel Log menampilkan kemajuan sungguhan, bukan diam di baris
        # pembuka. Callback ditulis defensif: satu galat pelaporan tidak boleh
        # menjatuhkan training yang sudah berjalan berjam-jam.
        def _lapor_epoch(trainer):
            try:
                ep = int(getattr(trainer, "epoch", 0)) + 1
                tot = int(getattr(trainer, "epochs", 0) or 0)
                # Ultralytics memanggil sekali lagi untuk validasi akhir setelah
                # epoch terakhir (ep = tot+1); jangan cetak baris "epoch 401/400".
                if tot and ep > tot:
                    return
                bagian = [f"epoch {ep}/{tot}"]
                try:
                    li = (trainer.label_loss_items(trainer.tloss)
                          if getattr(trainer, "tloss", None) is not None else {})
                    pendek = {"box_loss": "box", "seg_loss": "seg", "cls_loss": "cls"}
                    los = [f"{pendek[n]} {float(v):.3f}"
                           for k, v in (li or {}).items()
                           for n in [k.split("/")[-1]] if n in pendek]
                    if los:
                        bagian.append("loss " + " ".join(los))
                except Exception:                       # noqa: BLE001
                    pass
                try:
                    m = trainer.metrics or {}

                    def amb(*nama):
                        for x in nama:
                            if m.get(x) is not None:
                                return float(m[x])
                        return None
                    map50 = amb("metrics/mAP50(M)", "metrics/mAP50(B)")
                    map5095 = amb("metrics/mAP50-95(M)", "metrics/mAP50-95(B)")
                    mt = []
                    if map50 is not None:
                        mt.append(f"mAP50 {map50:.3f}")
                    if map5095 is not None:
                        mt.append(f"mAP50-95 {map5095:.3f}")
                    if mt:
                        bagian.append("· " + " ".join(mt))
                except Exception:                       # noqa: BLE001
                    pass
                bagian.append(f"· {int(time.time() - t0) // 60}m")
                print("  " + "  ".join(bagian), flush=True)
            except Exception:                           # noqa: BLE001
                pass

        def _tahap_bersih(_trainer):
            """Epoch pertama selesai: kalimat tahap tak diperlukan lagi.

            Dipasang sebagai callback terpisah, bukan disisipkan ke
            _lapor_epoch, supaya satu-satunya tugasnya terbaca dari namanya
            dan kegagalan di salah satunya tak menyeret yang lain."""
            try:
                if (latih.baca(ds, nomor) or {}).get("tahap"):
                    latih.perbarui(ds, nomor, tahap="", terdengar=_sekarang())
            except Exception:                           # noqa: BLE001
                pass

        # PENJAGA RAM, DIPERIKSA TIAP EPOCH
        # ---------------------------------
        # Pemakaian memori training merayap naik berjam-jam, dan orang masih
        # memakai ANNOTATE selagi ia berjalan. Pada 14 Desember 2026 kombinasi
        # itu menghabiskan RAM mesin: kernel mencatat `global_oom` jam
        # 09:32:31, membunuh proses ber-RSS 10,6 GB, dan SELURUH server tidak
        # bisa diakses -- bukan cuma trainingnya yang mati.
        #
        # Perkiraan di awal tidak bisa menangkap ini; satu-satunya cara jujur
        # adalah melihat RAM yang benar-benar tersisa, berulang. Berhenti
        # sendiri selagi masih sempat menyimpan bobot jauh lebih baik daripada
        # dibunuh kernel, yang tidak menyisakan apa pun.
        def _jaga_ram(trainer):
            try:
                kritis, kata = gpu_sinyal.ram_kritis()
            except Exception:                           # noqa: BLE001
                return
            if not kritis:
                return
            print(f"\n  BERHENTI RAPI: {kata}", flush=True)
            try:
                latih.perbarui(ds, nomor, tahap=kata, terdengar=_sekarang())
            except Exception:                           # noqa: BLE001
                pass
            trainer.stop = True

        def _potret_epoch(trainer):
            ep = int(getattr(trainer, "epoch", 0)) + 1
            if sehat.saatnya(time.time() - _SEHAT["t"], True):
                _potret(ds, nomor, f"epoch {ep}")

        model.add_callback("on_fit_epoch_end", _potret_epoch)
        model.add_callback("on_fit_epoch_end", _lapor_epoch)
        model.add_callback("on_fit_epoch_end", _tahap_bersih)
        model.add_callback("on_fit_epoch_end", _jaga_ram)
        if isi["tugas"] == "pose":
            # Augmentasi aman-pose. flip VERTIKAL tak pernah aman untuk keypoint
            # (tak ada padanan flip_idx vertikal) -> DIPAKSA mati. PRESET_V14
            # sudah mengisi flipud=0.3, jadi harus di-ASSIGN, bukan setdefault
            # (setdefault jadi no-op dan model dilatih terbalik ~30% augmentasi).
            par["flipud"] = 0.0
            # flip HORIZONTAL hanya aman kalau template punya pasangan cermin
            # SUNGGUHAN (flip_idx bukan identitas); kalau identitas/kosong,
            # mirror akan menukar kiri<->kanan tanpa menukar identitas keypoint,
            # jadi fliplr dimatikan. YOLO memakai flip_idx dari data.yaml.
            try:
                import yaml as _yaml
                _fi = (_yaml.safe_load(Path(yaml).read_text()) or {}).get("flip_idx") or []
                if not _fi or _fi == list(range(len(_fi))):
                    par["fliplr"] = 0.0
            except Exception:                           # noqa: BLE001
                par["fliplr"] = 0.0                      # ragu -> aman
            # mosaic penuh merusak keypoint; preset v14 (0.3) sudah di bawah
            # 0.5, biarkan — tapi jangan biarkan melebihi 0.5 kalau disetel.
            if par.get("mosaic", 0.0) > 0.5:
                par["mosaic"] = 0.5
        # JUMLAH WORKER DIPILIH DARI RAM, BUKAN DIPATOK
        # ---------------------------------------------
        # Tiap worker dataloader PyTorch adalah proses sendiri, dan
        # refcounting Python mewujudkan salinan copy-on-write label induknya.
        # Label diukur ~11 KB per gambar (detect v5 61.749 gambar -> 0,71 GB;
        # segment v4 83.490 -> 0,83 GB), jadi 8 worker pada 83 ribu gambar
        # berarti sekitar 8 GB hanya untuk label. Itulah setelan yang jalan
        # saat server hang.
        # CATATAN YANG DIBAYAR MAHAL: JANGAN mengimpor gpu_sinyal di sini.
        #
        # `from . import gpu_sinyal` di dalam main() membuat Python
        # memperlakukan nama itu sebagai variabel LOKAL untuk seluruh fungsi,
        # termasuk pemakaian di baris-baris jauh di atasnya. Akibatnya
        # `gpu_sinyal.tandai_latih(...)` di awal main() mati dengan
        # UnboundLocalError, dan training lokal gagal SEBELUM mulai. Modul ini
        # sudah mengimpornya di tingkat modul (baris 45); pakai yang itu.
        try:
            _n = sum(1 for _ in (Path(yaml).parent / "train" / "images").iterdir()) \
                if (Path(yaml).parent / "train" / "images").is_dir() else 0
            _minta = int(par.get("workers") or 8)
            _muat = gpu_sinyal.workers_muat(_n, _minta)
            if _muat < _minta:
                print(f"  workers {_minta} -> {_muat} (menyesuaikan RAM "
                      f"tersedia untuk {_n:,} gambar)", flush=True)
                par["workers"] = _muat
        except Exception:                               # noqa: BLE001
            pass                                        # ragu -> biarkan apa adanya

        # Pemantau berkala: epoch coca-cola v2 memakan 2,3 jam, jadi callback
        # epoch saja membuat jam-jam paling rawan (cache dataset, worker
        # bercabang) tak terekam sama sekali.
        henti_pantau = sehat.mulai_pemantau(
            lambda sebab: _potret(ds, nomor, sebab))
        model.train(
            data=str(yaml),
            task=isi["tugas"],
            # project/name diarahkan supaya keluarannya mendarat tepat di
            # .latih/L<n>/, tempat yang dibaca latih.baca_hasil_csv().
            project=str(keluar.parent),
            name=keluar.name,
            exist_ok=True,
            device=0,
            **par,
        )
        _potret(ds, nomor, "berakhir selesai")
        latih.perbarui(ds, nomor, keadaan="selesai", selesai_pada=_sekarang(),
                       detik_total=round(time.time() - t0, 1))
        print(f"\n  SELESAI dalam {int(time.time() - t0)} detik")
        print(f"  bobot terbaik: {keluar / 'weights' / 'best.pt'}")
        return 0
    except KeyboardInterrupt:
        _potret(ds, nomor, "berakhir batal")
        latih.perbarui(ds, nomor, keadaan="batal", selesai_pada=_sekarang())
        return 130
    except Exception as e:                       # noqa: BLE001
        # Log kernel ikut ditarik HANYA di sini: run yang berakhir tidak wajar
        # adalah satu-satunya tempat OOM jadi tertuduh.
        _potret(ds, nomor, "berakhir gagal", kernel=True)
        # Pesannya dipendekkan untuk layar, jejak lengkapnya tetap masuk log.
        latih.perbarui(ds, nomor, keadaan="gagal", galat=str(e)[:300],
                       selesai_pada=_sekarang())
        traceback.print_exc()
        return 1
    finally:
        # Hanya penanda MILIK SENDIRI yang dilepas: kalau training berikutnya
        # sudah menulis penandanya sambil menunggu flock, penanda itu bukan
        # milik kita dan tidak boleh ikut terhapus.
        try:
            henti_pantau()
        except NameError:
            pass                                  # gagal sebelum pemantau menyala
        gpu_sinyal.lepas_latih(os.getpid())   # GPU dilepas -> SAM boleh GPU lagi
        try:
            fcntl.flock(f, fcntl.LOCK_UN)
            f.close()
        except OSError:
            pass
        # Keadaan akhir (selesai/gagal/batal) sudah tercatat di atas; kabari
        # pemiliknya lewat email. Idempoten & menelan galatnya sendiri, jadi aman
        # di finally dan tak akan mengubah kode keluar proses.
        latih.beritahu_hasil(ds, nomor)


if __name__ == "__main__":
    raise SystemExit(main())
