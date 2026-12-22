# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Standalone numerical worker, launched by Blender's own Python in isolated mode."""
from pathlib import Path
import json
import sys


def main(folder):
    import numpy as np
    import os
    from concurrent.futures import ThreadPoolExecutor
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import l4_kernel

    def update(value):
        # A transient sharing violation on Windows should only skip one progress tick.
        try:
            (folder / 'progress').write_text(str(value), encoding='ascii')
        except OSError:
            pass
    meta = json.loads((folder / 'request.json').read_text(encoding='utf8'))
    diagnostics = {}
    # Pool exists only inside this standalone process. No Blender API or
    # background threads in the host. Leave headroom for viewport interaction.
    workers = max(1, min(4, (os.cpu_count() or 2) // 2))
    with np.load(folder / 'input.npz', allow_pickle=False) as data, ThreadPoolExecutor(workers) as pool:
        guides = [dict(props, pts=data['guide%d' % i]) for i, props in enumerate(meta['guides'])]
        result = l4_kernel.generate(data['pts'], data['tris'], data.get('wall'), guides,
                                    **meta['params'], progress=update, diagnostics=diagnostics, pool=pool)
    (folder / 'stats.json').write_text(json.dumps(diagnostics), encoding='utf8')
    np.save(folder / 'height.npy', result, allow_pickle=False)
    update(99)


if __name__ == '__main__':
    main(Path(sys.argv[1]))
