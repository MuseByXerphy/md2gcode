import os
import tempfile
import unittest

from md2gcode.transcript_alignment import (
    ScanWord, ScanLine,
    from_segmented_page,
    align_lines,
    corrected_transcript,
    eligible_bigrams,
    save_alignment_report, load_alignment_report,
    save_corrected_transcript, load_corrected_transcript,
)


# --------------------------------------------------------------------------
# Helpers de datos sintéticos
# --------------------------------------------------------------------------
def make_word(line_idx, word_idx, chars, xh=20.0):
    """WordBox con ancho y componentes coherentes con 'chars' estimados."""
    width = chars * 0.6 * xh
    return ScanWord(
        line_index=line_idx, word_index=word_idx,
        bbox=(0, 0, int(round(width)), int(xh)),
        n_components=int(round(chars)) if chars >= 1 else 1,
        width_px=width, x_height=xh,
    )


def make_line(idx, chars_per_word, xh=20.0):
    words = [make_word(idx, wi, c, xh)
             for wi, c in enumerate(chars_per_word)]
    return ScanLine(
        index=idx, bbox=(0, 0, 200, int(xh)),
        baseline_y=xh, x_height=xh, words=words,
    )


class _FakeWord:
    def __init__(self, bbox, components):
        self.bbox = bbox
        self.components = components


class _FakeLine:
    def __init__(self, bbox, baseline_y, x_height, words):
        self.bbox = bbox
        self.baseline_y = baseline_y
        self.x_height = x_height
        self.words = words


class _FakePage:
    def __init__(self, lines):
        self.lines = lines


class TestTranscriptAlignment(unittest.TestCase):

    # -------- 1. Exacta sin cambios --------
    def test_exact_no_changes(self):
        source = ["hello world"]
        scan = [make_line(0, [5, 5])]
        result = align_lines(source, scan)
        self.assertEqual(result.counts.get('exacto', 0), 2)
        self.assertEqual(result.counts.get('omitido', 0), 0)
        self.assertEqual(len(result.records), 2)

    # -------- 2. Omisión de palabra: "ejemplo resuelto" -> "ejemplo" --------
    def test_omission_word(self):
        source = ["ejemplo resuelto"]
        scan = [make_line(0, [7])]
        result = align_lines(source, scan)
        self.assertEqual(result.counts.get('exacto', 0), 1)
        self.assertEqual(result.counts.get('omitido', 0), 1)
        omitted = [r for r in result.records if r.state == 'omitido']
        self.assertEqual(omitted[0].source_text, 'resuelto')

    # -------- 3. Abreviatura por prefijo --------
    def test_abbreviation_prefix(self):
        source = ["resuelto"]
        scan = [make_line(0, [3])]
        result = align_lines(source, scan)
        self.assertEqual(result.counts.get('abreviado', 0), 1)
        abr = [r for r in result.records if r.state == 'abreviado'][0]
        self.assertEqual(abr.estimated_text, 'res')
        self.assertEqual(abr.omitted_chars, [3, 4, 5, 6, 7])

    # -------- 4. Renglón fuente omitido entero --------
    def test_line_omitted(self):
        source = ["hello", "world"]
        scan = [make_line(0, [5])]
        result = align_lines(source, scan)
        states = [r.state for r in result.records]
        self.assertIn('exacto', states)
        self.assertIn('omitido', states)
        omitted = [r for r in result.records if r.state == 'omitido']
        self.assertEqual(omitted[0].source_text, 'world')

    # -------- 5. Palabra extra en escaneo --------
    def test_extra_word(self):
        source = ["hello"]
        scan = [make_line(0, [5, 5])]
        result = align_lines(source, scan)
        self.assertEqual(result.counts.get('extra', 0), 1)
        self.assertEqual(result.counts.get('exacto', 0), 1)

    # -------- 6. Palabra fusionada (2 fuente -> 1 escaneo) --------
    def test_merged_word(self):
        source = ["a b"]
        scan = [make_line(0, [2])]
        result = align_lines(source, scan)
        self.assertEqual(result.counts.get('fusionado', 0), 1)
        fused = [r for r in result.records if r.state == 'fusionado'][0]
        self.assertEqual(fused.source_text, "ab")

    # -------- 7. Palabra partida (1 fuente -> 2 escaneo) --------
    def test_split_word(self):
        source = ["hello"]
        scan = [make_line(0, [2.5, 2.5])]
        result = align_lines(source, scan)
        self.assertEqual(result.counts.get('partido', 0), 2)

    # -------- 8. Normalización de acentos --------
    def test_normalization_accents(self):
        source = ["canción"]
        scan = [make_line(0, [7])]
        result = align_lines(source, scan)
        self.assertEqual(result.counts.get('exacto', 0), 1)

    # -------- 9. Normalización de puntuación de borde --------
    def test_normalization_punctuation(self):
        source = ["hello,"]
        scan = [make_line(0, [5])]
        result = align_lines(source, scan)
        self.assertEqual(result.counts.get('exacto', 0), 1)

    # -------- 10. Transcripción corregida excluye omitidos --------
    def test_corrected_transcript_excludes_omitted(self):
        source = ["ejemplo resuelto"]
        scan = [make_line(0, [7])]
        result = align_lines(source, scan)
        corrected = corrected_transcript(result, n_scan_lines=1)
        self.assertEqual(corrected, [["ejemplo"]])

    # -------- 11. Bigramas solo dentro de lo escrito --------
    def test_bigrams_within_written(self):
        source = ["resuelto"]
        scan = [make_line(0, [3])]
        result = align_lines(source, scan)
        corrected = corrected_transcript(result, n_scan_lines=1)
        bigrams = eligible_bigrams(corrected)
        self.assertEqual(len(bigrams), 2)
        self.assertEqual(bigrams[0][0], "re")
        self.assertEqual(bigrams[1][0], "es")

    # -------- 12. JSON ida y vuelta del reporte --------
    def test_json_round_trip(self):
        source = ["hello world"]
        scan = [make_line(0, [5, 5])]
        result = align_lines(source, scan)
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            save_alignment_report(result, path)
            loaded = load_alignment_report(path)
            self.assertEqual(len(loaded.records), len(result.records))
            self.assertEqual(loaded.counts, result.counts)
            self.assertEqual(loaded.version, result.version)
        finally:
            os.unlink(path)

    # -------- 13. JSON ida y vuelta de transcripción corregida --------
    def test_corrected_transcript_json(self):
        corrected = [["hello"], ["world", "foo"]]
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            save_corrected_transcript(corrected, path)
            loaded = load_corrected_transcript(path)
            self.assertEqual(loaded, corrected)
        finally:
            os.unlink(path)

    # -------- 14. Caso ambiguo con confianza baja / dudoso --------
    def test_ambiguous_low_confidence(self):
        source = ["example"]
        # est=5 vs L=7: ratio 0.71 > 0.7 (no abreviado) y |5-7|=2 > tol(1)
        scan = [make_line(0, [5])]
        result = align_lines(source, scan)
        self.assertEqual(result.counts.get('dudoso', 0), 1)
        dudoso = [r for r in result.records if r.state == 'dudoso'][0]
        self.assertLess(dudoso.confidence, 0.5)
        self.assertIsNone(dudoso.estimated_text)

    # -------- 15. Adaptador desde SegmentedPage con getattr --------
    def test_from_segmented_page_adapter(self):
        w0 = _FakeWord(bbox=(10, 0, 70, 20), components=[1])
        w1 = _FakeWord(bbox=(80, 0, 140, 20), components=[2])
        line = _FakeLine(bbox=(0, 0, 200, 20), baseline_y=20,
                         x_height=20.0, words=[w0, w1])
        page = _FakePage(lines=[line])
        scan_lines = from_segmented_page(page)
        self.assertEqual(len(scan_lines), 1)
        self.assertEqual(len(scan_lines[0].words), 2)
        sw0 = scan_lines[0].words[0]
        self.assertEqual(sw0.width_px, 60)
        self.assertEqual(sw0.n_components, 1)
        self.assertEqual(sw0.line_index, 0)
        self.assertEqual(sw0.word_index, 0)


if __name__ == "__main__":
    unittest.main()