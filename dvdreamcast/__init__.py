"""DVDreamcast: DVD-Video ISO -> self-contained Dreamcast disc (GDI / CDI)."""
__version__ = "1.0.2"

import os as _os
# Must be set before numpy is loaded. Only small matrices are multiplied here (subtitle scaling); on a busy PC BLAS threads
# mostly wait for each other: 4 to 6 times slower than one thread.
_os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
