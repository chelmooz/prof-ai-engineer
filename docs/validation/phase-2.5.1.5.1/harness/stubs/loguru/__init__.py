import logging


class _Logger:
    _l = logging.getLogger("loguru-stub")

    def debug(self, m, *a, **k): self._l.debug(m)
    def info(self, m, *a, **k): self._l.info(m)
    def success(self, m, *a, **k): self._l.info(m)
    def warning(self, m, *a, **k): self._l.warning(m)
    def error(self, m, *a, **k): self._l.error(m)
    def exception(self, m, *a, **k): self._l.exception(m)


logger = _Logger()
