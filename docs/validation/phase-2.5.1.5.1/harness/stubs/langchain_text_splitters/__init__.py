class RecursiveCharacterTextSplitter:
    """SUBSTITUT : découpe par mots, bornée par length_function (sans overlap)."""

    def __init__(self, chunk_size, chunk_overlap=0, separators=None, length_function=len):
        self.n, self.f = chunk_size, length_function

    def split_text(self, text):
        out, cur = [], ""
        for word in text.split():
            cand = f"{cur} {word}".strip()
            if cur and self.f(cand) > self.n:
                out.append(cur)
                cur = word
            else:
                cur = cand
        return out + ([cur] if cur else [])
