"""Test vector export and GPU fallback with generated notation and an offline stub."""

import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

import mido

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "Scorework"))
import engine
import platform_support as host


def notation(tmp):
    doc = ET.Element("score-partwise", version="4.0")
    ET.SubElement(ET.SubElement(doc, "work"), "work-title").text = "Local score check"
    part = ET.SubElement(ET.SubElement(doc, "part-list"), "score-part", id="P1")
    ET.SubElement(part, "part-name").text = "Piano"
    p = ET.SubElement(doc, "part", id="P1")
    for bar in range(120):
        measure = ET.SubElement(p, "measure", number=str(bar + 1))
        if not bar:
            info = ET.SubElement(measure, "attributes")
            ET.SubElement(info, "divisions").text = "1"
            meter = ET.SubElement(info, "time")
            ET.SubElement(meter, "beats").text = "4"
            ET.SubElement(meter, "beat-type").text = "4"
        for name in "CDEG":
            note = ET.SubElement(measure, "note")
            pitch = ET.SubElement(note, "pitch")
            ET.SubElement(pitch, "step").text = name
            ET.SubElement(pitch, "octave").text = "4"
            ET.SubElement(note, "duration").text = "1"
            ET.SubElement(note, "type").text = "quarter"
    xml, dest = tmp / "test.musicxml", tmp / "check.pdf"
    xml.write_bytes(ET.tostring(doc))
    engine.pdf(xml, dest)
    assert dest.read_bytes().startswith(b"%PDF-")
    if host.WINDOWS:
        from PyQt6.QtPdf import QPdfDocument

        doc = QPdfDocument(None)
        try:
            doc.load(str(dest))
            assert doc.metaData(QPdfDocument.MetaDataField.Title) == "Local score check"
            pages = [doc.getAllText(i).text() for i in range(doc.pageCount())]
        finally:
            doc.close()
    else:
        details = subprocess.check_output(["pdfinfo", dest], text=True)
        assert "Local score check" in details and "Scorework" in details
        pages = subprocess.check_output(["pdftotext", dest, "-"], text=True).strip().split("\f")
    assert len(pages) >= 2
    for i, page in enumerate(pages, start=1):
        assert f"{i}/{len(pages)}" in "".join(page.split())


def fallback(tmp):
    audio = tmp / "Input.wav"
    runtime = tmp / "runtime"
    runtime.mkdir()
    (runtime / host.executable("audiocpp_cli")).touch()
    (tmp / "models").mkdir()
    (tmp / "models/sheetsage2-orig.gguf").touch()
    attempts = []

    def stub(args, folder):
        program = Path(args[0]).stem
        if program == "audiocpp_cli":
            assert "--device-name" not in args
            device = args[args.index("--backend") + 1]
            attempts.append(device)
            if device == "vulkan":
                raise RuntimeError("No compatible device")
            (folder / "score.abc").write_text("X:1\nT:\nM:4/4\nK:C\nCDEF|\n")
        if program == "abc2midi":
            m = mido.MidiFile()
            m.add_track().append(mido.Message("note_on", note=60))
            m.save(folder / "score.mid")
        if program == "abcm2ps":
            raise RuntimeError("PDF test failure")
        return ""

    with patch.object(engine, "SAGE", tmp), patch.object(engine, "call", stub):
        warnings = []
        info = engine.lead(audio, tmp, {"backend": "auto"}, warnings)
        assert attempts == ["vulkan", "cpu"] and info["notes"] == 1
        assert "T:Input" in (tmp / "Lead sheet.abc").read_text()
        assert (
            (tmp / "Lead sheet.mid").is_file()
            and warnings
            and not (tmp / "Lead sheet.pdf").exists()
        )
        attempts.clear()
        try:
            engine.lead(audio, tmp, {"backend": "vulkan"})
        except RuntimeError as err:
            assert "No compatible" in str(err)
        else:
            raise AssertionError("Forced GPU should not use the CPU")
        assert attempts == ["vulkan"]


with tempfile.TemporaryDirectory() as name:
    notation(Path(name))
    fallback(Path(name))
print("Multi-page score, page numbering, SheetSage2 fallback and partial exports passed")
