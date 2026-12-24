"""Compressors. Importing this package fills the registry in `base`.

Nothing here may import from `ctxlayer.eval`: a compressor must not be able to see the probes.
"""

from ctxlayer.compressors import baselines as _baselines  # noqa: F401  (registers itself)
from ctxlayer.compressors import extractive as _extractive  # noqa: F401  (registers itself)
from ctxlayer.compressors import ledger as _ledger  # noqa: F401  (registers itself)
from ctxlayer.compressors import lingua as _lingua  # noqa: F401  (registers itself)
from ctxlayer.compressors import summary as _summary  # noqa: F401  (registers itself)
