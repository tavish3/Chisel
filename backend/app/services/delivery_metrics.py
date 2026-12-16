import re
from difflib import SequenceMatcher
from typing import Any

from app.schemas.report import VoiceDeliveryMetrics
from app.services.presets import ROUND_CONFIGS

UNCONDITIONAL_FILLER_SINGLES: frozenset[str] = frozenset({"um", "uh", "basically", "literally"})
UNCONDITIONAL_FILLER_BIGRAMS: frozenset[tuple[str, str]] = frozenset(
    {
        ("you", "know"),
        ("sort", "of"),
        ("kind", "of"),
        ("so", "yeah"),
    }
)
CONDITIONAL_FILLERS: frozenset[str] = frozenset({"like", "actually"})

PAUSE_FILLER_THRESHOLD_MS = 250
LONG_SILENCE_THRESHOLD_MS = 2500
_NON_WORD_RE = re.compile(r"[^\w]")
_TOKEN_SPAN_RE = re.compile(r"\S+")
_CLAUSE_PUNCT_SUFFIXES = (",", ".", ";", "—", "...", "…", "--")


def normalize_token(token: str) -> str:
    """Lowercase and strip punctuation from a word token."""
    cleaned = _NON_WORD_RE.sub("", token.lower())
    return cleaned or token.lower().strip()


def _has_edge_clause_punct(raw_token: str) -> bool:
    s = raw_token.strip()
    if not s:
        return False
    return any(s.startswith(p) or s.endswith(p) for p in _CLAUSE_PUNCT_SUFFIXES)


def _align_words_to_verbatim_spans(
    word_timestamps: list[dict[str, Any]],
    verbatim_text: str,
) -> list[tuple[int, int] | None]:
    """Map each word_timestamps index to its character span (start, end) in verbatim_text."""
    if not verbatim_text or not word_timestamps:
        return [None] * len(word_timestamps)

    v_spans = [
        (m.start(), m.end(), normalize_token(m.group(0)))
        for m in _TOKEN_SPAN_RE.finditer(verbatim_text)
    ]
    if not v_spans:
        return [None] * len(word_timestamps)

    w_norms = [normalize_token(str(w.get("word") or "")) for w in word_timestamps]
    v_norms = [item[2] for item in v_spans]

    mapped: list[tuple[int, int] | None] = [None] * len(word_timestamps)
    sm = SequenceMatcher(None, w_norms, v_norms, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                span = v_spans[j1 + offset]
                mapped[i1 + offset] = (span[0], span[1])
        elif tag == "replace" and (i2 - i1) == (j2 - j1):
            for offset in range(i2 - i1):
                if w_norms[i1 + offset] == v_norms[j1 + offset]:
                    span = v_spans[j1 + offset]
                    mapped[i1 + offset] = (span[0], span[1])
    return mapped


def _has_adjacent_clause_punctuation(
    idx: int,
    word_timestamps: list[dict[str, Any]],
    verbatim_text: str,
    verbatim_spans: list[tuple[int, int] | None],
) -> bool:
    """Return True if word at idx has adjacent clause/sentence punctuation in Pass 2 text."""
    raw_word = str(word_timestamps[idx].get("word") or "")
    if _has_edge_clause_punct(raw_word):
        return True

    if idx >= len(verbatim_spans) or verbatim_spans[idx] is None:
        return False

    c_start, c_end = verbatim_spans[idx]  # type: ignore[misc]
    token_slice = verbatim_text[c_start:c_end]
    if _has_edge_clause_punct(token_slice):
        return True

    before = verbatim_text[:c_start].rstrip()
    if before and any(before.endswith(p) for p in _CLAUSE_PUNCT_SUFFIXES):
        return True

    after = verbatim_text[c_end:].lstrip()
    if after and any(after.startswith(p) for p in _CLAUSE_PUNCT_SUFFIXES):
        return True

    return False


def count_fillers_in_turn(
    word_timestamps: list[dict[str, Any]],
    verbatim_text: str = "",
) -> dict[str, int]:
    """Count unconditional fillers and deterministic Pause+Punctuation 'like'/'actually' fillers."""
    counts: dict[str, int] = {}

    if not word_timestamps:
        # Fallback if no word timestamps were produced (e.g., empty/muted mic or text-only fallback)
        if not verbatim_text.strip():
            return counts
        v_tokens = [m.group(0) for m in _TOKEN_SPAN_RE.finditer(verbatim_text)]
        v_norms = [normalize_token(tok) for tok in v_tokens]
        i = 0
        n = len(v_norms)
        while i < n:
            if i + 1 < n and (v_norms[i], v_norms[i + 1]) in UNCONDITIONAL_FILLER_BIGRAMS:
                phrase = f"{v_norms[i]} {v_norms[i + 1]}"
                counts[phrase] = counts.get(phrase, 0) + 1
                i += 2
                continue
            if v_norms[i] in UNCONDITIONAL_FILLER_SINGLES:
                counts[v_norms[i]] = counts.get(v_norms[i], 0) + 1
            elif v_norms[i] in CONDITIONAL_FILLERS:
                is_edge = i == 0 or i == n - 1
                has_punct = _has_edge_clause_punct(v_tokens[i])
                if is_edge or has_punct:
                    counts[v_norms[i]] = counts.get(v_norms[i], 0) + 1
            i += 1
        return counts

    norms = [normalize_token(str(w.get("word") or "")) for w in word_timestamps]
    verbatim_spans = _align_words_to_verbatim_spans(word_timestamps, verbatim_text)
    n = len(word_timestamps)
    i = 0

    while i < n:
        if i + 1 < n and (norms[i], norms[i + 1]) in UNCONDITIONAL_FILLER_BIGRAMS:
            phrase = f"{norms[i]} {norms[i + 1]}"
            counts[phrase] = counts.get(phrase, 0) + 1
            i += 2
            continue

        tok = norms[i]
        if tok in UNCONDITIONAL_FILLER_SINGLES:
            counts[tok] = counts.get(tok, 0) + 1
        elif tok in CONDITIONAL_FILLERS:
            is_first_or_last = i == 0 or i == n - 1
            preceded_pause = (
                i > 0
                and (int(word_timestamps[i]["start_ms"]) - int(word_timestamps[i - 1]["end_ms"]))
                >= PAUSE_FILLER_THRESHOLD_MS
            )
            followed_pause = (
                i < n - 1
                and (int(word_timestamps[i + 1]["start_ms"]) - int(word_timestamps[i]["end_ms"]))
                >= PAUSE_FILLER_THRESHOLD_MS
            )
            has_punct = _has_adjacent_clause_punctuation(
                i, word_timestamps, verbatim_text, verbatim_spans
            )
            if is_first_or_last or preceded_pause or followed_pause or has_punct:
                counts[tok] = counts.get(tok, 0) + 1
        i += 1

    return counts


def compute_turn_speaking_duration_sec(turn: dict[str, Any]) -> float:
    """Compute per-turn speaking span (last.end_ms - first.start_ms, fallback ffprobe)."""
    wt = turn.get("word_timestamps") or []
    if len(wt) >= 2:
        span_ms = int(wt[-1]["end_ms"]) - int(wt[0]["start_ms"])
        if span_ms > 0:
            return span_ms / 1000.0
    return max(0.0, float(turn.get("duration_sec") or 0.0))


def compute_voice_delivery_metrics(
    core_candidate_turns: list[dict[str, Any]],
    *,
    round_type: str,
    time_limit_sec: int | None = None,
    verbatim_texts_by_turn: dict[int, str] | None = None,
) -> VoiceDeliveryMetrics:
    """Deterministically compute WPM, fillers, silences, and rambling flags across core turns."""
    round_cfg = ROUND_CONFIGS.get(round_type)
    conciseness_window = round_cfg.conciseness_window_sec if round_cfg else 120
    # Assumption note (see plan.md): GRACE_BUFFER hard-caps timed answers at time_limit_sec + 8s,
    # so time_limit_sec itself (or timed_out=True) is the rambling threshold when timed.
    rambling_limit_sec = (
        float(time_limit_sec) if time_limit_sec is not None else 2.5 * float(conciseness_window)
    )

    total_words = 0
    total_speaking_sec = 0.0
    filler_breakdown: dict[str, int] = {}
    long_silences: list[dict[str, Any]] = []
    rambling_turn_indices: list[int] = []

    for turn in core_candidate_turns:
        if turn.get("phase") != "core" or turn.get("speaker") != "candidate":
            continue

        turn_idx = int(turn["turn_index"])
        wt = turn.get("word_timestamps") or []
        turn_speaking_sec = compute_turn_speaking_duration_sec(turn)
        total_speaking_sec += turn_speaking_sec

        if wt:
            total_words += len(wt)
        else:
            tx = str(turn.get("transcript") or "").strip()
            total_words += len(tx.split()) if tx else 0

        verbatim_text = (
            (verbatim_texts_by_turn or {}).get(turn_idx)
            or str(turn.get("verbatim_transcript") or "")
            or str(turn.get("transcript") or "")
        )
        turn_fillers = count_fillers_in_turn(wt, verbatim_text=verbatim_text)
        for filler_key, cnt in turn_fillers.items():
            filler_breakdown[filler_key] = filler_breakdown.get(filler_key, 0) + cnt

        for idx in range(1, len(wt)):
            gap_ms = int(wt[idx]["start_ms"]) - int(wt[idx - 1]["end_ms"])
            if gap_ms > LONG_SILENCE_THRESHOLD_MS:
                long_silences.append(
                    {
                        "turn_index": turn_idx,
                        "start_ms": int(wt[idx - 1]["end_ms"]),
                        "duration_ms": gap_ms,
                    }
                )

        if turn_speaking_sec > rambling_limit_sec or bool(turn.get("timed_out")):
            rambling_turn_indices.append(turn_idx)

    if total_speaking_sec > 0.0:
        average_wpm = round(total_words / (total_speaking_sec / 60.0))
        total_filler_count = sum(filler_breakdown.values())
        fillers_per_minute = round(total_filler_count / (total_speaking_sec / 60.0), 2)
    else:
        average_wpm = 0
        total_filler_count = sum(filler_breakdown.values())
        fillers_per_minute = 0.0

    if average_wpm < 115:
        pace_assessment = "dragging"
    elif average_wpm <= 165:
        pace_assessment = "optimal"
    else:
        pace_assessment = "rushing"

    if total_speaking_sec == 0.0 or total_words == 0:
        summary = (
            "No spoken core audio was detected (muted microphone or empty responses), "
            "so pacing metrics defaulted safely."
        )
    else:
        pace_label = (
            "optimal conversational pacing (115–165 WPM)"
            if pace_assessment == "optimal"
            else "rushing (>165 WPM) — pause briefly between key points"
            if pace_assessment == "rushing"
            else "deliberate/dragging pace (<115 WPM) — tighten transitions"
        )
        summary = (
            f"Averaged {average_wpm} WPM ({pace_label}) with {total_filler_count} filler"
            f"{'' if total_filler_count == 1 else 's'} ({fillers_per_minute:.1f}/min), "
            f"{len(long_silences)} long silence(s) > 2.5s, and "
            f"{len(rambling_turn_indices)} rambling/timed-out response(s)."
        )

    return VoiceDeliveryMetrics(
        average_wpm=average_wpm,
        pace_assessment=pace_assessment,
        total_filler_count=total_filler_count,
        fillers_per_minute=fillers_per_minute,
        filler_breakdown=filler_breakdown,
        long_silences=long_silences,
        rambling_turn_indices=rambling_turn_indices,
        summary=summary,
    )


def align_segment_timestamps(
    segment_text: str,
    word_timestamps: list[dict[str, Any]] | None,
    pass1_transcript: str,
    duration_sec: float | None,
) -> tuple[int | None, int | None]:
    """Deterministically align Pass 1 segment text to Pass 2 timestamps or duration fallback."""
    seg = (segment_text or "").strip()
    if not seg:
        return None, None

    wt = word_timestamps or []
    seg_tokens = [normalize_token(tok) for tok in seg.split() if normalize_token(tok)]

    if wt and seg_tokens:
        w_norms = [normalize_token(str(w.get("word") or "")) for w in wt]
        n = len(w_norms)
        m = len(seg_tokens)

        # 1. Exact contiguous normalized subsequence match
        if m <= n:
            for i in range(n - m + 1):
                if w_norms[i : i + m] == seg_tokens:
                    return int(wt[i]["start_ms"]), max(
                        int(wt[i]["start_ms"]), int(wt[i + m - 1]["end_ms"])
                    )

        # 2. Fuzzy token-sequence sliding window (handles Pass 1 vs Pass 2 spelling diffs)
        slack = max(2, m // 2)
        w_min = max(1, min(n, m - slack))
        w_max = max(w_min, min(n, m + slack))
        seg_joined = "".join(seg_tokens)

        best_score = 0.0
        best_span: tuple[int, int] | None = None

        if n <= 200:
            candidate_starts: Any = range(n)
        else:
            blocks = SequenceMatcher(
                None, seg_tokens, w_norms, autojunk=False
            ).get_matching_blocks()
            starts_set: set[int] = set()
            for block in blocks:
                if block.size == 0:
                    continue
                center = max(0, block.b - block.a)
                for offset in range(-slack, slack + 1):
                    pos = center + offset
                    if 0 <= pos < n:
                        starts_set.add(pos)
            candidate_starts = sorted(starts_set) if starts_set else range(0, n, 3)

        for i in candidate_starts:
            for win in range(w_min, w_max + 1):
                j = i + win
                if j > n:
                    break
                slice_tokens = w_norms[i:j]
                tok_ratio = SequenceMatcher(None, seg_tokens, slice_tokens, autojunk=False).ratio()
                char_ratio = SequenceMatcher(
                    None, seg_joined, "".join(slice_tokens), autojunk=False
                ).ratio()
                score = 0.35 * tok_ratio + 0.65 * char_ratio
                if score > best_score:
                    best_score = score
                    best_span = (i, j)

        if best_score >= 0.50 and best_span is not None:
            i, j = best_span
            start_ms = int(wt[i]["start_ms"])
            end_ms = max(start_ms, int(wt[j - 1]["end_ms"]))
            return start_ms, end_ms

    # 3. Proportional character-offset fallback across ffprobe duration_sec
    total_ms = 0
    if duration_sec is not None and duration_sec > 0:
        total_ms = round(float(duration_sec) * 1000.0)
    elif wt:
        total_ms = max(0, int(wt[-1]["end_ms"]))

    if total_ms <= 0 or not pass1_transcript:
        return None, None

    char_start = pass1_transcript.find(seg)
    if char_start == -1:
        char_start = pass1_transcript.lower().find(seg.lower())
    if char_start == -1:
        char_start = 0
    char_end = min(len(pass1_transcript), char_start + len(seg))
    total_chars = max(1, len(pass1_transcript))

    start_ms = max(0, min(total_ms, round((char_start / total_chars) * total_ms)))
    end_ms = max(start_ms, min(total_ms, round((char_end / total_chars) * total_ms)))
    return start_ms, end_ms
