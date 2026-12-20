import os
import tempfile
import unittest

from md2gcode.transcript_alignment import (
    ScanWord, ScanLine,
    from_segmented_page,
    align_lines, align_document,
    corrected_transcript, eligible_bigrams,
    document_corrected_transcript, document_eligible_bigrams,
    save_alignment_report, load_alignment_report,
    save_corrected_transcript, load_corrected_transcript,
    save_document_report, load_document_report,
)


# --------------------------------------------------------------------------
# Helpers de datos sintéticos
# --------------------------------------------------------------------------
def make_word(line_idx, word_idx, chars, xh=20.0):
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


def make_sheet_from_chars(lines_chars, xh=20.0):
    """lines_chars: list[list[int]]. Cada lista interna = nº chars de cada
    palabra de esa línea."""
    scan_lines = []
    for li, chars_list in enumerate(lines_chars):
        words = [make_word(li, wi, c, xh)
                 for wi, c in enumerate(chars_list)]
        scan_lines.append(ScanLine(
            index=li, bbox=(0, 0, 200, int(xh)),
            baseline_y=xh, x_height=xh, words=words))
    return scan_lines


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

    # -------- 2. Omisión de palabra --------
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

    # -------- 6. Palabra fusionada --------
    def test_merged_word(self):
        source = ["a b"]
        scan = [make_line(0, [2])]
        result = align_lines(source, scan)
        self.assertEqual(result.counts.get('fusionado', 0), 1)
        fused = [r for r in result.records if r.state == 'fusionado'][0]
        self.assertEqual(fused.source_text, "ab")

    # -------- 7. Palabra partida --------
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

    # ======================================================================
    # Tests de documento (cursor monótono entre hojas)
    # ======================================================================

    # -------- 16. Tres hojas consumen en orden sin omisión masiva --------
    def test_doc_three_sheets_consume_in_order(self):
        source = ["a1 a2", "b1 b2", "c1 c2"]
        sheet1 = make_sheet_from_chars([[2, 2]])
        sheet2 = make_sheet_from_chars([[2, 2]])
        sheet3 = make_sheet_from_chars([[2, 2]])
        doc = align_document(source, [sheet1, sheet2, sheet3])
        self.assertEqual(len(doc.sheets), 3)
        self.assertEqual(doc.sheets[0].cursor_inicial, 0)
        self.assertEqual(doc.sheets[0].cursor_final, 1)
        self.assertEqual(doc.sheets[1].cursor_inicial, 1)
        self.assertEqual(doc.sheets[1].cursor_final, 2)
        self.assertEqual(doc.sheets[2].cursor_inicial, 2)
        self.assertEqual(doc.sheets[2].cursor_final, 3)
        self.assertEqual(doc.total_consumed, 3)
        self.assertEqual(doc.total_not_covered, 0)

    # -------- 17. La hoja 2 empieza donde terminó la 1 --------
    def test_doc_sheet2_starts_where_sheet1_ended(self):
        source = ["x y", "z w"]
        sheet1 = make_sheet_from_chars([[1, 1]])
        sheet2 = make_sheet_from_chars([[1, 1]])
        doc = align_document(source, [sheet1, sheet2])
        self.assertEqual(doc.sheets[0].cursor_final, 1)
        self.assertEqual(doc.sheets[1].cursor_inicial,
                         doc.sheets[0].cursor_final)
        self.assertEqual(doc.sheets[1].cursor_inicial, 1)
        self.assertEqual(doc.sheets[1].cursor_final, 2)

    # -------- 18. Omisión real dentro de la hoja 2 --------
    def test_doc_real_omission_inside_sheet2(self):
        source = ["a1", "a2", "b1", "b2longword", "b3"]
        sheet1 = make_sheet_from_chars([[2], [2]])
        sheet2 = make_sheet_from_chars([[2], [2]])
        doc = align_document(source, [sheet1, sheet2])
        self.assertEqual(doc.sheets[0].cursor_final, 2)
        self.assertEqual(doc.sheets[1].cursor_inicial, 2)
        self.assertEqual(doc.sheets[1].cursor_final, 5)
        omitted = [r for r in doc.sheets[1].alignment.records
                   if r.state == 'omitido']
        self.assertEqual(len(omitted), 1)
        self.assertEqual(omitted[0].source_text, 'b2longword')

    # -------- 19. Renglón omitido entre hojas --------
    def test_doc_line_omitted_between_sheets(self):
        source = ["a1", "a2", "xomittedlong", "b1", "b2"]
        sheet1 = make_sheet_from_chars([[2], [2]])
        sheet2 = make_sheet_from_chars([[2], [2]])
        doc = align_document(source, [sheet1, sheet2])
        self.assertEqual(doc.sheets[0].cursor_final, 2)
        self.assertEqual(doc.sheets[1].cursor_inicial, 2)
        self.assertEqual(doc.sheets[1].cursor_final, 5)
        omitted = [r for r in doc.sheets[1].alignment.records
                   if r.state == 'omitido']
        self.assertEqual(len(omitted), 1)
        self.assertEqual(omitted[0].source_text, 'xomittedlong')

    # -------- 20. Resto final no_cubierto solo al terminar --------
    def test_doc_final_remainder_not_covered(self):
        source = ["a1", "a2", "b1", "b2", "c1", "c2"]
        sheet1 = make_sheet_from_chars([[2], [2]])
        doc = align_document(source, [sheet1])
        self.assertEqual(doc.total_consumed, 2)
        self.assertEqual(doc.total_not_covered, 4)
        self.assertEqual(doc.total_source_lines, 6)

    # -------- 21. Frase repetida elige ocurrencia temprana --------
    def test_doc_repeated_phrase_earliest(self):
        source = ["hello", "world", "hello", "world"]
        sheet1 = make_sheet_from_chars([[5], [5]])
        sheet2 = make_sheet_from_chars([[5], [5]])
        doc = align_document(source, [sheet1, sheet2])
        self.assertEqual(doc.sheets[0].cursor_inicial, 0)
        self.assertEqual(doc.sheets[0].cursor_final, 2)
        self.assertEqual(doc.sheets[1].cursor_inicial, 2)
        self.assertEqual(doc.sheets[1].cursor_final, 4)

    # -------- 22. Hoja vacía no consume --------
    def test_doc_empty_sheet_no_consume(self):
        source = ["a1", "a2"]
        sheet1 = []
        sheet2 = make_sheet_from_chars([[2], [2]])
        doc = align_document(source, [sheet1, sheet2])
        self.assertEqual(doc.sheets[0].cursor_inicial, 0)
        self.assertEqual(doc.sheets[0].cursor_final, 0)
        self.assertEqual(doc.sheets[1].cursor_inicial, 0)
        self.assertEqual(doc.sheets[1].cursor_final, 2)

    # -------- 23. Abreviatura al final de una hoja no consume la siguiente --------
    def test_doc_abbreviation_at_sheet_boundary(self):
        source = ["resuelto", "siguiente"]
        sheet1 = make_sheet_from_chars([[3]])
        sheet2 = make_sheet_from_chars([[9]])
        doc = align_document(source, [sheet1, sheet2])
        self.assertEqual(doc.sheets[0].cursor_final, 1)
        self.assertEqual(doc.sheets[1].cursor_inicial, 1)
        self.assertEqual(doc.sheets[1].cursor_final, 2)

    # -------- 24. JSON ida y vuelta del reporte por documento --------
    def test_doc_json_round_trip(self):
        source = ["a1", "a2", "b1", "b2"]
        sheet1 = make_sheet_from_chars([[2], [2]])
        sheet2 = make_sheet_from_chars([[2], [2]])
        doc = align_document(source, [sheet1, sheet2])
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            save_document_report(doc, path)
            loaded = load_document_report(path)
            self.assertEqual(len(loaded.sheets), len(doc.sheets))
            self.assertEqual(loaded.total_consumed, doc.total_consumed)
            self.assertEqual(loaded.total_not_covered, doc.total_not_covered)
            self.assertEqual(loaded.total_source_lines, doc.total_source_lines)
        finally:
            os.unlink(path)

    # -------- 25. Transcripción corregida y bigramas de documento --------
    def test_doc_corrected_transcript_and_bigrams(self):
        source = ["hello", "world"]
        sheet1 = make_sheet_from_chars([[5], [5]])
        doc = align_document(source, [sheet1])
        corrected = document_corrected_transcript(doc)
        self.assertEqual(len(corrected), 1)
        self.assertEqual(corrected[0], [["hello"], ["world"]])
        bigrams = document_eligible_bigrams(doc)
        bigram_strings = [b[0] for b in bigrams]
        self.assertIn("he", bigram_strings)
        self.assertIn("wo", bigram_strings)

    # -------- 26. Bigramas no cruzan fronteras de hoja --------
    def test_doc_bigrams_no_cross_sheet(self):
        source = ["ab", "cd"]
        sheet1 = make_sheet_from_chars([[2]])
        sheet2 = make_sheet_from_chars([[2]])
        doc = align_document(source, [sheet1, sheet2])
        bigrams = document_eligible_bigrams(doc)
        bigram_strings = [b[0] for b in bigrams]
        self.assertIn("ab", bigram_strings)
        self.assertIn("cd", bigram_strings)
        self.assertNotIn("bc", bigram_strings)


if __name__ == "__main__":
    unittest.main()