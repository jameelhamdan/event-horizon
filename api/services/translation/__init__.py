"""
Local English→Arabic translation (MarianMT). Generates the 'ar' translation
block that ArticleAnalyzer attaches to its LLM output.

Helsinki-NLP/opus-mt-en-ar is a small dedicated seq2seq translation model — a much
better fit for this narrow task than asking a general LLM to translate, and it runs
comfortably CPU-only. Loaded lazily and cached (mirrors services.processing.finbert).

Uses the tokenizer/model pair directly (tokenize → generate → decode) rather than
``transformers.pipeline()`` — transformers 5.x dropped the generic "translation"/
"text2text-generation" pipeline task, so there's no ``pipeline("translation", ...)``
shortcut for a seq2seq model anymore.
"""

import logging

from settings.model_names import TRANSLATION_MODEL_NAME as _MODEL_NAME
from services.processing._lazy import lazy_loader

logger = logging.getLogger(__name__)
# MarianMT truncates around 512 tokens; cap input chars to keep batching cheap
# and translations focused on the title/summary (not full article bodies).
_MAX_CHARS = 1000
_MAX_NEW_TOKENS = 512
# Texts decoded together. Beam search holds a cache for every text x 4 beams
# until the longest one ends, so one batch for a whole chunk is a memory spike.
_BATCH_SIZE = 4


def _max_new_tokens(input_tokens: int) -> int:
    """Output cap for a batch *input_tokens* wide. Without it, one text the model
    starts repeating itself on keeps the whole batch decoding to 512 tokens."""
    return min(_MAX_NEW_TOKENS, 2 * input_tokens + 32)


def _build_model():
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(_MODEL_NAME)
    model = AutoModelForSeq2SeqLM.from_pretrained(_MODEL_NAME)
    return tokenizer, model


# Opt-out via TRANSLATION_ENABLED (default on).
_get_model = lazy_loader('translation', 'TRANSLATION_ENABLED', _build_model)


def translate_en_ar_batch(texts: list[str]) -> list[str | None]:
    """Batch-translate English texts to Arabic. Returns a list aligned with the
    input (None per item on failure or for empty/blank input)."""
    if not texts:
        return []
    loaded = _get_model()
    if loaded is None:
        return [None] * len(texts)
    tokenizer, model = loaded

    # Preserve position; only feed non-blank strings to the model.
    idxs = [i for i, t in enumerate(texts) if t and t.strip()]
    if not idxs:
        return [None] * len(texts)
    # Similar lengths together: less padding, and short texts get a tight cap.
    idxs.sort(key=lambda i: len(texts[i]))

    out: list[str | None] = [None] * len(texts)
    for start in range(0, len(idxs), _BATCH_SIZE):
        batch = idxs[start:start + _BATCH_SIZE]
        try:
            inputs = tokenizer(
                [texts[i][:_MAX_CHARS] for i in batch],
                return_tensors='pt', padding=True, truncation=True, max_length=512,
            )
            outputs = model.generate(**inputs, max_new_tokens=_max_new_tokens(inputs['input_ids'].shape[1]))
            decoded = tokenizer.batch_decode(outputs, skip_special_tokens=True)
        except Exception:
            logger.exception('[translation] batch translation failed (%d text(s))', len(batch))
            continue
        for i, text in zip(batch, decoded):
            out[i] = text.strip() or None
    return out
