"""
Checkpoint tiap epoch harus selamat dari server yang mati mendadak.

MASALAHNYA. torch.save menulis LANGSUNG ke berkas tujuannya. last.ckpt Mask
R-CNN itu 366 MB, jadi jendela penulisannya bukan sekejap. Kalau mesin mati
di tengah jendela itu (listrik padam, OOM killer, reboot), dua hal terjadi
sekaligus: berkasnya tinggal separuh, DAN checkpoint epoch sebelumnya sudah
terlanjur tertimpa. Yang hilang bukan satu epoch, melainkan seluruh training
yang sudah berjam-jam berjalan, sebab "Lanjutkan" tak bisa memuat berkas
terpotong.

YANG DIJAGA UJI INI adalah sifat yang tak bisa dilihat dari membaca kode:
sesudah kegagalan di tengah penulisan, yang LAMA masih utuh dan masih bisa
dimuat. `simpan` dioper sebagai argumen justru supaya kegagalan itu bisa
disuntikkan di sini, tanpa torch dan tanpa GPU.
"""
from __future__ import annotations

import os
import pickle

import pytest

from app.services import latih


def _simpan(obj, fh) -> None:
    """Pengganti torch.save: menulis utuh."""
    pickle.dump(obj, fh)


def test_menulis_isi_yang_benar(tmp_path):
    p = tmp_path / "last.ckpt"
    latih.simpan_atomik(_simpan, {"epoch": 3}, p)
    assert pickle.loads(p.read_bytes()) == {"epoch": 3}


def test_tak_meninggalkan_berkas_sementara(tmp_path):
    p = tmp_path / "last.ckpt"
    latih.simpan_atomik(_simpan, {"epoch": 1}, p)
    assert [f.name for f in tmp_path.iterdir()] == ["last.ckpt"]


def test_mati_DI_TENGAH_tak_merusak_checkpoint_lama(tmp_path):
    """Inti ujinya.

    Epoch 7 tersimpan, lalu epoch 8 mati separuh jalan. Sesudahnya epoch 7
    harus MASIH ADA dan MASIH UTUH, sebab itulah satu-satunya yang membuat
    "Lanjutkan" mungkin.
    """
    p = tmp_path / "last.ckpt"
    latih.simpan_atomik(_simpan, {"epoch": 7}, p)
    lama = p.read_bytes()

    def mati_separuh(obj, fh):
        fh.write(b"\x80\x05separuh")        # sudah menulis sebagian...
        raise OSError("listrik padam")      # ...lalu mesinnya mati

    with pytest.raises(OSError):
        latih.simpan_atomik(mati_separuh, {"epoch": 8}, p)

    assert p.read_bytes() == lama, "checkpoint epoch 7 ikut rusak"
    assert pickle.loads(p.read_bytes()) == {"epoch": 7}
    assert [f.name for f in tmp_path.iterdir()] == ["last.ckpt"], \
        "berkas .tmp tertinggal jadi sampah"


def test_mati_saat_checkpoint_pertama_tak_meninggalkan_berkas_palsu(tmp_path):
    """Belum ada yang lama. Maka jangan sampai ADA berkas tujuan sama sekali:
    berkas separuh yang bernama benar lebih buruk daripada tidak ada, sebab
    pemuatnya akan mencobanya."""
    p = tmp_path / "last.ckpt"

    def mati(obj, fh):
        fh.write(b"separuh")
        raise OSError("mati")

    with pytest.raises(OSError):
        latih.simpan_atomik(mati, {"epoch": 1}, p)
    assert not p.exists()
    assert list(tmp_path.iterdir()) == []


def test_isinya_dipaksa_turun_ke_disk_sebelum_ganti_nama(tmp_path, monkeypatch):
    """Tanpa fsync, penggantian nama bisa mendarat di disk lebih dulu
    daripada isinya, dan sesudah listrik padam namanya benar tetapi isinya
    kosong. Urutannya yang dijaga: fsync HARUS sebelum replace."""
    urut: list[str] = []
    fsync_asli = os.fsync
    replace_asli = os.replace

    monkeypatch.setattr(os, "fsync",
                        lambda fd: (urut.append("fsync"), fsync_asli(fd))[1])
    monkeypatch.setattr(os, "replace",
                        lambda a, b: (urut.append("replace"),
                                      replace_asli(a, b))[1])
    latih.simpan_atomik(_simpan, {"epoch": 1}, tmp_path / "x.pt")
    assert urut == ["fsync", "replace"], urut


def test_folder_dibuat_kalau_belum_ada(tmp_path):
    p = tmp_path / "belum" / "ada" / "last.ckpt"
    latih.simpan_atomik(_simpan, {"epoch": 1}, p)
    assert p.is_file()


def test_nama_sementara_unik_per_proses(tmp_path):
    """Dua training yang memakai nama tmp yang sama lalu os.replace akan
    menerbitkan isi campur-aduk. Pelajaran yang sama sudah dibayar sekali di
    tulis_rekam (satu record pernah tinggal 60 byte)."""
    terlihat: list[str] = []

    def catat(obj, fh):
        terlihat.append(os.path.basename(fh.name))
        _simpan(obj, fh)

    latih.simpan_atomik(catat, {"epoch": 1}, tmp_path / "last.ckpt")
    assert terlihat and str(os.getpid()) in terlihat[0], terlihat


def test_semua_jalur_training_memakainya():
    """Empat modul menulis checkpoint dengan torch.save. Satu saja yang
    terlewat berarti satu arsitektur tetap bisa kehilangan seluruh
    trainingnya, dan tak ada uji lain yang akan menangkapnya."""
    import pathlib
    akar = pathlib.Path(latih.__file__).parent
    for nama in ("latih_maskrcnn", "latih_aksi_slowfast",
                 "latih_aksi_videomae", "latih_aksi_posec3d"):
        src = (akar / f"{nama}.py").read_text(encoding="utf-8")
        telanjang = [b for b in src.splitlines()
                     if "torch.save(" in b and "simpan_atomik" not in b
                     and not b.lstrip().startswith("#")]
        assert not telanjang, f"{nama}: torch.save tanpa pengaman: {telanjang}"
