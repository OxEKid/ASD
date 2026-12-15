"""Подсветка оригинального текста с сохранением пересекающихся пометок."""


def previews(text, spans, notes):
    if not text:
        return []
    quotes, symbols = notes.get("quotes", []), notes.get("symbols", [])
    windows = [[0, min(len(text), 20000)]]
    for left, right in sorted([start, end] for start, end, *_ in [*spans, *symbols]):
        start, end = max(0, left-100), min(len(text), right+100)
        if start <= windows[-1][1]:
            windows[-1][1] = max(windows[-1][1], end)
        else:
            windows.append([start, end])

    cuts = {point for seq in (windows, spans, quotes, symbols)
            for entry in seq for point in entry[:2]}
    win = match = quote = symbol = 0
    result = [[] for _ in windows]
    boundaries = sorted(cuts)
    for start, end in zip(boundaries, boundaries[1:]):
        while win < len(windows) and windows[win][1] <= start:
            win += 1
        if win == len(windows) or start < windows[win][0]:
            continue
        while match < len(spans) and spans[match][1] <= start:
            match += 1
        while quote < len(quotes) and quotes[quote][1] <= start:
            quote += 1
        while symbol < len(symbols) and symbols[symbol][1] <= start:
            symbol += 1
        matched = match < len(spans) and spans[match][0] <= start
        citation = quotes[quote][2] if matched and quote < len(quotes) and quotes[quote][0] <= start else ""
        unusual = symbols[symbol][2] if symbol < len(symbols) and symbols[symbol][0] <= start else ""
        piece = text[start:end]
        previous = result[win][-1] if result[win] else None
        new_quote = bool(citation and (not previous or previous["citation"] != citation))
        result[win].append(dict(text=piece, match=matched, citation=citation, new_quote=new_quote, symbol=unusual,
                                point=f"U+{ord(piece[0]):04X}" if unusual else ""))
    return result
