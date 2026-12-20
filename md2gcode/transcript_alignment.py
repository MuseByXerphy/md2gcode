"""md2gcode.transcript_alignment — alineación transcripción fuente vs escaneo.

Sin OCR: la abreviatura se infiere por longitud estimada. La etiqueta conserva
el token fuente original.

Dos modos de uso:
- align_lines(source_lines, scan_lines): una hoja aislada (legado).
- align_document(source_lines, sheets): documento completo con cursor monótono
  entre hojas. La hoja k empieza donde terminó la k-1, nunca retrocede ni
  reinicia. La fuente posterior a lo consumido queda pendiente para las hojas
  siguientes. Solo se marca omitido lo saltado dentro del tramo consumido o
  entre hojas (con ancla posterior que lo confirma). Al terminar el documento,
  el resto no consumido se reporta como total_not_covered (distinguido de
  omitido en conteos).
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import List, Optional, Tuple, Dict, Any
import json
import unicodedata

__all__ = [
    "ScanWord", "ScanLine",
    "from_segmented_page", "normalize_for_compare", "estimate_written_chars",
    "AlignmentRecord", "AlignmentResult", "WordAlignResult",
    "SheetAlignment", "DocumentAlignmentResult",
    "align_words", "align_lines", "align_document",
    "corrected_transcript", "eligible_bigrams",
    "document_corrected_transcript", "document_eligible_bigrams",
    "save_alignment_report", "load_alignment_report",
    "save_corrected_transcript", "load_corrected_transcript",
    "save_document_report", "load_document_report",
    "OMIT_LINE_COST", "EXTRA_LINE_COST", "MERGE_LINE_COST", "SPLIT_LINE_COST",
    "OMIT_WORD_COST", "EXTRA_WORD_COST", "MERGE_WORD_COST", "SPLIT_WORD_COST",
    "SUBS_COST", "ABBREV_UNIT_COST", "EXACT_TOLERANCE_RATIO",
    "ABBREV_RATIO_THRESHOLD",
    "CHAR_WIDTH_RATIO", "CHAR_COMPONENT_RATIO",
    "CHAR_WIDTH_WEIGHT", "CHAR_COMPONENT_WEIGHT", "TINY_TIE_COST",
]

# --------------------------------------------------------------------------
# Constantes configurables
# --------------------------------------------------------------------------
OMIT_LINE_COST = 1.0
EXTRA_LINE_COST = 1.0
MERGE_LINE_COST = 1.0
SPLIT_LINE_COST = 1.0

OMIT_WORD_COST = 1.0
EXTRA_WORD_COST = 1.0
MERGE_WORD_COST = 1.0
SPLIT_WORD_COST = 1.0

SUBS_COST = 1.5
ABBREV_UNIT_COST = 0.3
EXACT_TOLERANCE_RATIO = 0.15
ABBREV_RATIO_THRESHOLD = 0.7

CHAR_WIDTH_RATIO = 0.6
CHAR_COMPONENT_RATIO = 1.0
CHAR_WIDTH_WEIGHT = 0.7
CHAR_COMPONENT_WEIGHT = 0.3
TINY_TIE_COST = 0.01


# --------------------------------------------------------------------------
# Dataclasses de entrada
# --------------------------------------------------------------------------
@dataclass
class ScanWord:
    line_index: int
    word_index: int
    bbox: Tuple[int, int, int, int]
    n_components: int
    width_px: float
    x_height: float


@dataclass
class ScanLine:
    index: int
    bbox: Tuple[int, int, int, int]
    baseline_y: float
    x_height: float
    words: List[ScanWord] = field(default_factory=list)


# --------------------------------------------------------------------------
# Salida
# --------------------------------------------------------------------------
@dataclass
class AlignmentRecord:
    source_line: Optional[int]
    source_word: Optional[int]
    source_text: Optional[str]
    scan_line: Optional[int]
    scan_word: Optional[int]
    state: str
    confidence: float
    estimated_chars: int
    estimated_text: Optional[str]
    omitted_chars: List[int] = field(default_factory=list)


@dataclass
class WordAlignResult:
    records: List[AlignmentRecord] = field(default_factory=list)
    total_cost: float = 0.0


@dataclass
class AlignmentResult:
    records: List[AlignmentRecord] = field(default_factory=list)
    counts: Dict[str, int] = field(default_factory=dict)
    version: str = "1.0"
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class SheetAlignment:
    label: str
    alignment: AlignmentResult
    cursor_inicial: int
    cursor_final: int
    source_lines_consumed: int
    n_scan_lines: int = 0


@dataclass
class DocumentAlignmentResult:
    sheets: List[SheetAlignment] = field(default_factory=list)
    total_consumed: int = 0
    total_not_covered: int = 0
    total_source_lines: int = 0
    version: str = "1.0"


# --------------------------------------------------------------------------
# Adaptador desde SegmentedPage (solo getattr)
# --------------------------------------------------------------------------
def from_segmented_page(page) -> List[ScanLine]:
    lines_out: List[ScanLine] = []
    lines = getattr(page, 'lines', None) or []
    for i, line in enumerate(lines):
        bbox = getattr(line, 'bbox', None) or (0, 0, 0, 0)
        baseline = getattr(line, 'baseline_y', 0) or 0
        xh = getattr(line, 'x_height', 0) or 1.0
        words_out: List[ScanWord] = []
        words = getattr(line, 'words', None) or []
        for j, w in enumerate(words):
            wb = getattr(w, 'bbox', None) or (0, 0, 0, 0)
            comps = getattr(w, 'components', None) or []
            n_comp = len(comps) if hasattr(comps, '__len__') else 0
            width_px = 0
            try:
                if len(wb) >= 4:
                    width_px = wb[2] - wb[0]
            except TypeError:
                width_px = 0
            words_out.append(ScanWord(
                line_index=i, word_index=j, bbox=tuple(wb),
                n_components=int(n_comp),
                width_px=float(width_px),
                x_height=float(xh),
            ))
        lines_out.append(ScanLine(
            index=i, bbox=tuple(bbox), baseline_y=float(baseline),
            x_height=float(xh), words=words_out,
        ))
    return lines_out


# --------------------------------------------------------------------------
# Normalización y estimación
# --------------------------------------------------------------------------
def normalize_for_compare(token: str) -> str:
    if not token:
        return ""
    t = token.strip()
    while t and not t[0].isalnum():
        t = t[1:]
    while t and not t[-1].isalnum():
        t = t[:-1]
    t = t.lower()
    t = unicodedata.normalize('NFD', t)
    t = ''.join(c for c in t if unicodedata.category(c) != 'Mn')
    return t


def estimate_written_chars(sw: ScanWord) -> float:
    xh = max(sw.x_height, 1e-6)
    est_w = sw.width_px / (CHAR_WIDTH_RATIO * xh) if sw.width_px > 0 else 0.0
    est_c = sw.n_components / CHAR_COMPONENT_RATIO if sw.n_components > 0 else 0.0
    if est_w <= 0 and est_c <= 0:
        return 0.0
    if est_w <= 0:
        return est_c
    if est_c <= 0:
        return est_w
    return CHAR_WIDTH_WEIGHT * est_w + CHAR_COMPONENT_WEIGHT * est_c


# --------------------------------------------------------------------------
# Costo de match
# --------------------------------------------------------------------------
def _match_cost(src_norm: str, sw: ScanWord) -> Tuple[float, str, float, int]:
    L = len(src_norm)
    if L == 0:
        return (EXTRA_WORD_COST, 'extra', 0.0, 0)
    est = estimate_written_chars(sw)
    est = max(1, int(round(est)))

    tol = max(1, int(round(EXACT_TOLERANCE_RATIO * L)))
    if abs(est - L) <= tol:
        return (abs(est - L) * TINY_TIE_COST, 'exacto', 0.9, L)

    if est < L * ABBREV_RATIO_THRESHOLD:
        ratio = est / L
        cost = (L - est) * ABBREV_UNIT_COST
        conf = 0.4 + 0.4 * (1.0 - ratio)
        return (cost, 'abreviado', conf, est)

    return (SUBS_COST, 'dudoso', 0.3, min(est, L))


# --------------------------------------------------------------------------
# Alineación de palabras
# --------------------------------------------------------------------------
def align_words(src_tokens: List[Tuple[int, int, str]],
                scn_words: List[ScanWord]) -> WordAlignResult:
    n = len(src_tokens)
    m = len(scn_words)
    src_norms = [normalize_for_compare(t[2]) for t in src_tokens]

    INF = float('inf')
    dp = [[INF] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0

    for i in range(n + 1):
        for j in range(m + 1):
            if i == 0 and j == 0:
                continue
            best = INF
            best_op = None

            if i >= 1:
                c = dp[i - 1][j] + OMIT_WORD_COST
                if c < best:
                    best = c; best_op = ('omit',)

            if j >= 1:
                c = dp[i][j - 1] + EXTRA_WORD_COST
                if c < best:
                    best = c; best_op = ('extra',)

            if i >= 1 and j >= 1:
                cost, state, conf, chars = _match_cost(
                    src_norms[i - 1], scn_words[j - 1])
                c = dp[i - 1][j - 1] + cost
                if c < best:
                    best = c; best_op = ('match', state, conf, chars)

            if i >= 2 and j >= 1:
                merged = src_norms[i - 2] + src_norms[i - 1]
                cost, state, conf, chars = _match_cost(
                    merged, scn_words[j - 1])
                c = dp[i - 2][j - 1] + cost + MERGE_WORD_COST
                if c < best:
                    best = c; best_op = ('merge', state, conf, chars)

            if i >= 1 and j >= 2:
                sw1, sw2 = scn_words[j - 2], scn_words[j - 1]
                combined_w = sw1.width_px + sw2.width_px
                combined_c = sw1.n_components + sw2.n_components
                xh = sw2.x_height
                pseudo = ScanWord(
                    line_index=sw2.line_index, word_index=sw2.word_index,
                    bbox=(0, 0, int(combined_w), int(xh)),
                    n_components=combined_c,
                    width_px=combined_w, x_height=xh,
                )
                cost, state, conf, chars = _match_cost(
                    src_norms[i - 1], pseudo)
                c = dp[i - 1][j - 2] + cost + SPLIT_WORD_COST
                if c < best:
                    best = c; best_op = ('split', state, conf, chars)

            dp[i][j] = best
            back[i][j] = best_op

    ops = []
    i, j = n, m
    while i > 0 or j > 0:
        op = back[i][j]
        if op is None:
            break
        kind = op[0]
        if kind == 'match':
            ops.append(('match', i - 1, j - 1, op)); i -= 1; j -= 1
        elif kind == 'omit':
            ops.append(('omit', i - 1, None, None)); i -= 1
        elif kind == 'extra':
            ops.append(('extra', None, j - 1, None)); j -= 1
        elif kind == 'merge':
            ops.append(('merge', (i - 2, i - 1), j - 1, op)); i -= 2; j -= 1
        elif kind == 'split':
            ops.append(('split', i - 1, (j - 2, j - 1), op)); i -= 1; j -= 2
    ops.reverse()

    records: List[AlignmentRecord] = []
    for op in ops:
        kind = op[0]
        if kind == 'match':
            idx, jdx, details = op[1], op[2], op[3]
            state, conf, chars = details[1], details[2], details[3]
            sl, sw_i, stxt = src_tokens[idx]
            sw = scn_words[jdx]
            omitted: List[int] = []
            est_text: Optional[str] = stxt
            if state == 'abreviado':
                est_text = stxt[:chars]
                omitted = list(range(chars, len(stxt)))
            elif state == 'dudoso':
                est_text = None
                omitted = list(range(chars, len(stxt))) if chars < len(stxt) else []
            records.append(AlignmentRecord(
                source_line=sl, source_word=sw_i, source_text=stxt,
                scan_line=sw.line_index, scan_word=sw.word_index,
                state=state, confidence=conf,
                estimated_chars=chars, estimated_text=est_text,
                omitted_chars=omitted,
            ))
        elif kind == 'omit':
            idx = op[1]
            sl, sw_i, stxt = src_tokens[idx]
            records.append(AlignmentRecord(
                source_line=sl, source_word=sw_i, source_text=stxt,
                scan_line=None, scan_word=None,
                state='omitido', confidence=0.9,
                estimated_chars=0, estimated_text=None,
                omitted_chars=list(range(len(stxt))),
            ))
        elif kind == 'extra':
            jdx = op[2]
            sw = scn_words[jdx]
            records.append(AlignmentRecord(
                source_line=None, source_word=None, source_text=None,
                scan_line=sw.line_index, scan_word=sw.word_index,
                state='extra', confidence=0.9,
                estimated_chars=max(1, int(round(estimate_written_chars(sw)))),
                estimated_text=None, omitted_chars=[],
            ))
        elif kind == 'merge':
            idxs, jdx, details = op[1], op[2], op[3]
            conf, chars = details[2], details[3]
            sl1, sw1_i, stxt1 = src_tokens[idxs[0]]
            sl2, sw2_i, stxt2 = src_tokens[idxs[1]]
            sw = scn_words[jdx]
            combined = stxt1 + stxt2
            est_text = combined[:chars]
            records.append(AlignmentRecord(
                source_line=sl1, source_word=sw1_i, source_text=combined,
                scan_line=sw.line_index, scan_word=sw.word_index,
                state='fusionado', confidence=conf,
                estimated_chars=chars, estimated_text=est_text,
                omitted_chars=[],
            ))
        elif kind == 'split':
            idx, jdxs, details = op[1], op[2], op[3]
            conf = details[2]
            sl, sw_i, stxt = src_tokens[idx]
            sw1 = scn_words[jdxs[0]]; sw2 = scn_words[jdxs[1]]
            est1 = estimate_written_chars(sw1)
            est2 = estimate_written_chars(sw2)
            total = max(1e-6, est1 + est2)
            n1 = max(1, min(len(stxt) - 1,
                            int(round(len(stxt) * est1 / total))))
            part1 = stxt[:n1]; part2 = stxt[n1:]
            records.append(AlignmentRecord(
                source_line=sl, source_word=sw_i, source_text=stxt,
                scan_line=sw1.line_index, scan_word=sw1.word_index,
                state='partido', confidence=conf,
                estimated_chars=n1, estimated_text=part1,
                omitted_chars=[],
            ))
            records.append(AlignmentRecord(
                source_line=sl, source_word=sw_i, source_text=stxt,
                scan_line=sw2.line_index, scan_word=sw2.word_index,
                state='partido', confidence=conf,
                estimated_chars=len(stxt) - n1, estimated_text=part2,
                omitted_chars=[],
            ))

    return WordAlignResult(records=records, total_cost=dp[n][m])


# --------------------------------------------------------------------------
# Alineación de líneas (hoja aislada; legado)
# --------------------------------------------------------------------------
def align_lines(source_lines: List[str],
                scan_lines: List[ScanLine]) -> AlignmentResult:
    if source_lines is None:
        source_lines = []
    if scan_lines is None:
        scan_lines = []
    source_lines = list(source_lines)
    scan_lines = list(scan_lines)

    source_tokens_per_line: List[List[Tuple[int, int, str]]] = []
    for li, line in enumerate(source_lines):
        tokens = line.split() if line else []
        source_tokens_per_line.append(
            [(li, wi, tok) for wi, tok in enumerate(tokens)])

    n = len(source_tokens_per_line)
    m = len(scan_lines)
    INF = float('inf')
    dp = [[INF] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0

    for i in range(n + 1):
        for j in range(m + 1):
            if i == 0 and j == 0:
                continue
            best = INF
            best_op = None

            if i >= 1:
                c = dp[i - 1][j] + OMIT_LINE_COST
                if c < best:
                    best = c; best_op = ('omit_line', i - 1, None, None)

            if j >= 1:
                c = dp[i][j - 1] + EXTRA_LINE_COST
                if c < best:
                    best = c; best_op = ('extra_line', None, j - 1, None)

            if i >= 1 and j >= 1:
                wr = align_words(source_tokens_per_line[i - 1],
                                 scan_lines[j - 1].words)
                c = dp[i - 1][j - 1] + wr.total_cost
                if c < best:
                    best = c; best_op = ('match', i - 1, j - 1, wr)

            if i >= 2 and j >= 1:
                combined = (source_tokens_per_line[i - 2]
                            + source_tokens_per_line[i - 1])
                wr = align_words(combined, scan_lines[j - 1].words)
                c = dp[i - 2][j - 1] + wr.total_cost + MERGE_LINE_COST
                if c < best:
                    best = c; best_op = ('merge_lines', (i - 2, i - 1), j - 1, wr)

            if i >= 1 and j >= 2:
                combined_words = (list(scan_lines[j - 2].words)
                                  + list(scan_lines[j - 1].words))
                wr = align_words(source_tokens_per_line[i - 1],
                                 combined_words)
                c = dp[i - 1][j - 2] + wr.total_cost + SPLIT_LINE_COST
                if c < best:
                    best = c; best_op = ('split_lines', i - 1, (j - 2, j - 1), wr)

            dp[i][j] = best
            back[i][j] = best_op

    ops = []
    i, j = n, m
    while i > 0 or j > 0:
        op = back[i][j]
        if op is None:
            break
        kind = op[0]
        if kind == 'match':
            ops.append(op); i -= 1; j -= 1
        elif kind == 'omit_line':
            ops.append(op); i -= 1
        elif kind == 'extra_line':
            ops.append(op); j -= 1
        elif kind == 'merge_lines':
            ops.append(op); i -= 2; j -= 1
        elif kind == 'split_lines':
            ops.append(op); i -= 1; j -= 2
    ops.reverse()

    records: List[AlignmentRecord] = []
    for op in ops:
        kind = op[0]
        if kind in ('match', 'merge_lines', 'split_lines'):
            wr = op[3]
            for r in wr.records:
                records.append(r)
        elif kind == 'omit_line':
            li = op[1]
            for (sl, sw_i, tok) in source_tokens_per_line[li]:
                records.append(AlignmentRecord(
                    source_line=sl, source_word=sw_i, source_text=tok,
                    scan_line=None, scan_word=None,
                    state='omitido', confidence=0.9,
                    estimated_chars=0, estimated_text=None,
                    omitted_chars=list(range(len(tok))),
                ))
        elif kind == 'extra_line':
            jdx = op[2]
            for sw in scan_lines[jdx].words:
                records.append(AlignmentRecord(
                    source_line=None, source_word=None, source_text=None,
                    scan_line=sw.line_index, scan_word=sw.word_index,
                    state='extra', confidence=0.9,
                    estimated_chars=max(1, int(round(estimate_written_chars(sw)))),
                    estimated_text=None, omitted_chars=[],
                ))

    counts: Dict[str, int] = {}
    for r in records:
        counts[r.state] = counts.get(r.state, 0) + 1

    return AlignmentResult(records=records, counts=counts)


# --------------------------------------------------------------------------
# Alineación por documento con cursor monótono
# --------------------------------------------------------------------------
_CONSUMED_STATES = ('exacto', 'abreviado', 'fusionado', 'partido', 'dudoso')


def _trim_and_shift(result: AlignmentResult, cursor: int
                    ) -> Tuple[AlignmentResult, int]:
    """Recorta omisiones de cola (quedan pendientes) y desplaza source_line
    a índices de documento. Devuelve (resultado, nuevo_cursor)."""
    last_consumed = -1
    for r in result.records:
        if r.source_line is not None and r.state in _CONSUMED_STATES:
            if r.source_line > last_consumed:
                last_consumed = r.source_line

    if last_consumed < 0:
        trimmed = [r for r in result.records if r.state == 'extra']
        new_cursor = cursor
    else:
        cutoff = last_consumed + 1
        trimmed = [r for r in result.records
                   if r.source_line is None or r.source_line < cutoff]
        new_cursor = cursor + cutoff

    shifted: List[AlignmentRecord] = []
    for r in trimmed:
        if r.source_line is not None:
            shifted.append(AlignmentRecord(
                source_line=r.source_line + cursor,
                source_word=r.source_word,
                source_text=r.source_text,
                scan_line=r.scan_line,
                scan_word=r.scan_word,
                state=r.state,
                confidence=r.confidence,
                estimated_chars=r.estimated_chars,
                estimated_text=r.estimated_text,
                omitted_chars=list(r.omitted_chars),
            ))
        else:
            shifted.append(r)

    counts: Dict[str, int] = {}
    for r in shifted:
        counts[r.state] = counts.get(r.state, 0) + 1

    return AlignmentResult(records=shifted, counts=counts), new_cursor


def align_document(source_lines: List[str],
                   sheets: List[Any],
                   window_lines: int = 20,
                   search_margin: int = 10) -> DocumentAlignmentResult:
    """Alinea secuencialmente hojas contra la fuente con cursor monótono.

    sheets: lista ordenada de hojas. Cada hoja puede ser:
    - list[ScanLine], o
    - tupla (label: str, list[ScanLine]).
    """
    if source_lines is None:
        source_lines = []
    source_lines = list(source_lines)
    if sheets is None:
        sheets = []
    sheets = list(sheets)

    n_source = len(source_lines)
    cursor = 0
    sheet_alignments: List[SheetAlignment] = []
    effective_window = max(1, window_lines) + max(0, search_margin)

    for idx, sheet in enumerate(sheets):
        if (isinstance(sheet, tuple) and len(sheet) == 2
                and isinstance(sheet[0], str)):
            label, scan_lines = sheet
        else:
            label = f"hoja_{idx + 1:02d}"
            scan_lines = sheet
        scan_lines = list(scan_lines) if scan_lines else []
        n_scan = len(scan_lines)

        cursor_inicial = cursor
        window_end = min(cursor + effective_window, n_source)
        window = source_lines[cursor:window_end]

        raw = align_lines(window, scan_lines)
        result, cursor_final = _trim_and_shift(raw, cursor)

        sheet_alignments.append(SheetAlignment(
            label=label,
            alignment=result,
            cursor_inicial=cursor_inicial,
            cursor_final=cursor_final,
            source_lines_consumed=cursor_final - cursor_inicial,
            n_scan_lines=n_scan,
        ))
        cursor = cursor_final

    return DocumentAlignmentResult(
        sheets=sheet_alignments,
        total_consumed=cursor,
        total_not_covered=n_source - cursor,
        total_source_lines=n_source,
    )


# --------------------------------------------------------------------------
# Transcripción corregida y bigramas
# --------------------------------------------------------------------------
def corrected_transcript(alignment: AlignmentResult,
                         n_scan_lines: Optional[int] = None,
                         min_confidence: float = 0.5
                         ) -> List[List[str]]:
    by_scan: Dict[int, List[Tuple[int, str]]] = {}
    max_scan = -1
    for r in alignment.records:
        if r.scan_line is None:
            continue
        if r.scan_line > max_scan:
            max_scan = r.scan_line
        if r.confidence < min_confidence:
            continue
        if r.estimated_text is None:
            continue
        sw_idx = r.scan_word if r.scan_word is not None else 0
        by_scan.setdefault(r.scan_line, []).append((sw_idx, r.estimated_text))
    if n_scan_lines is None:
        n_scan_lines = max_scan + 1 if max_scan >= 0 else 0
    result: List[List[str]] = []
    for sl in range(n_scan_lines):
        words = sorted(by_scan.get(sl, []), key=lambda x: x[0])
        result.append([w for _, w in words])
    return result


def eligible_bigrams(corrected: List[List[str]]
                     ) -> List[Tuple[str, int, int]]:
    out: List[Tuple[str, int, int]] = []
    for li, words in enumerate(corrected):
        for wi, word in enumerate(words):
            norm = normalize_for_compare(word)
            for k in range(len(norm) - 1):
                out.append((norm[k:k + 2], li, wi))
    return out


def document_corrected_transcript(doc: DocumentAlignmentResult,
                                  min_confidence: float = 0.5
                                  ) -> List[List[List[str]]]:
    """Transcripción corregida por hoja (lista de hojas). Cada hoja es
    lista de renglones; cada renglón es lista de palabras escritas."""
    result: List[List[List[str]]] = []
    for sheet in doc.sheets:
        result.append(corrected_transcript(
            sheet.alignment, n_scan_lines=sheet.n_scan_lines,
            min_confidence=min_confidence))
    return result


def document_eligible_bigrams(doc: DocumentAlignmentResult,
                              min_confidence: float = 0.5
                              ) -> List[Tuple[str, int, int]]:
    """Bigramas elegibles del documento: solo dentro de palabras escritas y
    dentro de una hoja (no cruzan fronteras de hoja ni omisiones)."""
    bigrams: List[Tuple[str, int, int]] = []
    for sheet in doc.sheets:
        corrected = corrected_transcript(
            sheet.alignment, n_scan_lines=sheet.n_scan_lines,
            min_confidence=min_confidence)
        bigrams.extend(eligible_bigrams(corrected))
    return bigrams


# --------------------------------------------------------------------------
# JSON versionado
# --------------------------------------------------------------------------
def save_alignment_report(alignment: AlignmentResult, path: str) -> None:
    data = {
        "version": alignment.version,
        "records": [asdict(r) for r in alignment.records],
        "counts": alignment.counts,
        "metadata": alignment.metadata,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def load_alignment_report(path: str) -> AlignmentResult:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    records = [AlignmentRecord(**r) for r in data.get("records", [])]
    return AlignmentResult(
        records=records,
        counts=data.get("counts", {}),
        version=data.get("version", "1.0"),
        metadata=data.get("metadata", {}),
    )


def save_corrected_transcript(corrected: List[List[str]], path: str) -> None:
    data = {"version": "1.0", "lines": corrected}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def load_corrected_transcript(path: str) -> List[List[str]]:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return [list(line) for line in data.get("lines", [])]


def _alignment_to_dict(a: AlignmentResult) -> Dict[str, Any]:
    return {
        "version": a.version,
        "records": [asdict(r) for r in a.records],
        "counts": a.counts,
        "metadata": a.metadata,
    }


def _alignment_from_dict(d: Dict[str, Any]) -> AlignmentResult:
    records = [AlignmentRecord(**r) for r in d.get("records", [])]
    return AlignmentResult(
        records=records,
        counts=d.get("counts", {}),
        version=d.get("version", "1.0"),
        metadata=d.get("metadata", {}),
    )


def save_document_report(doc: DocumentAlignmentResult, path: str) -> None:
    data = {
        "version": doc.version,
        "sheets": [
            {
                "label": s.label,
                "alignment": _alignment_to_dict(s.alignment),
                "cursor_inicial": s.cursor_inicial,
                "cursor_final": s.cursor_final,
                "source_lines_consumed": s.source_lines_consumed,
                "n_scan_lines": s.n_scan_lines,
            }
            for s in doc.sheets
        ],
        "total_consumed": doc.total_consumed,
        "total_not_covered": doc.total_not_covered,
        "total_source_lines": doc.total_source_lines,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def load_document_report(path: str) -> DocumentAlignmentResult:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    sheets = [
        SheetAlignment(
            label=s["label"],
            alignment=_alignment_from_dict(s["alignment"]),
            cursor_inicial=s["cursor_inicial"],
            cursor_final=s["cursor_final"],
            source_lines_consumed=s["source_lines_consumed"],
            n_scan_lines=s.get("n_scan_lines", 0),
        )
        for s in data.get("sheets", [])
    ]
    return DocumentAlignmentResult(
        sheets=sheets,
        total_consumed=data.get("total_consumed", 0),
        total_not_covered=data.get("total_not_covered", 0),
        total_source_lines=data.get("total_source_lines", 0),
        version=data.get("version", "1.0"),
    )