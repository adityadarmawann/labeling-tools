"""Permintaan yang lama harus meninggalkan jejak, lengkap dengan jalurnya.

Dilaporkan 1 Desember 2026: "perpindahan dari image ke kiri atau ke kanan
cenderung lama", lalu "sekitar 11 detik per request". Tak satu pun bisa
dibuktikan atau dibantah saat itu: nginx di depan memakai format bawaan yang
tidak mencatat $request_time, dan aplikasinya sendiri tidak mencatat apa pun.
Yang tersisa hanyalah menebak di antara beberapa kemungkinan, dan menebak
bukan diagnosis.
"""
from __future__ import annotations

import logging

from app import main as m


def test_ambang_masuk_akal():
    assert 0 < m.AMBANG_LAMBAT <= 5, m.AMBANG_LAMBAT


def test_ambang_bisa_diatur_lewat_env(monkeypatch):
    """Termasuk dimatikan: 0 berarti tak ada yang dicatat."""
    import importlib
    monkeypatch.setenv("LABELAPP_AMBANG_LAMBAT", "3.5")
    assert importlib.reload(m).AMBANG_LAMBAT == 3.5
    monkeypatch.setenv("LABELAPP_AMBANG_LAMBAT", "0")
    assert importlib.reload(m).AMBANG_LAMBAT == float("inf")
    monkeypatch.setenv("LABELAPP_AMBANG_LAMBAT", "bukan-angka")
    assert importlib.reload(m).AMBANG_LAMBAT == 1.5
    monkeypatch.delenv("LABELAPP_AMBANG_LAMBAT")
    importlib.reload(m)


def test_pekerjaan_latar_dikecualikan():
    """Lamanya training atau unggahan memang pekerjaannya, bukan gejala.
    Mencatatnya hanya membuat log penuh tanpa menambah keterangan apa pun."""
    for jalur in ("/upload", "/tambah", "/ekstrak", "/latih/mulai",
                  "/versi/hasil", "/unzip", "/impor"):
        assert m._latar(jalur) is True, jalur
    for jalur in ("/api/label-data", "/api/simpan", "/anotasi", "/api/sam",
                  "/lihat", "/bagi"):
        assert m._latar(jalur) is False, jalur


def test_permintaan_lambat_dicatat(klien, monkeypatch, caplog):
    """Dibuktikan lewat permintaan sungguhan, bukan lewat membaca kodenya."""
    monkeypatch.setattr(m, "AMBANG_LAMBAT", 0.0001)
    with caplog.at_level(logging.WARNING, logger="labelapp.lambat"):
        klien.get("/masuk")
    baris = [r.getMessage() for r in caplog.records]
    assert any("/masuk" in b and "dtk" in b for b in baris), baris


def test_yang_cepat_tak_mengotori_log(klien, monkeypatch, caplog):
    monkeypatch.setattr(m, "AMBANG_LAMBAT", 60.0)
    with caplog.at_level(logging.WARNING, logger="labelapp.lambat"):
        klien.get("/masuk")
    assert not [r for r in caplog.records if "dtk" in r.getMessage()]
