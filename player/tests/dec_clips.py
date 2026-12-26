"""Makefile.dec helper: C source that links the given clips (path:width:height[:crc]) into the benchmark."""
import os, sys
print('#include <stdint.h>\ntypedef struct { const char *name; const uint8_t *data, *end; uint16_t w, h, crc; } clip;')
rows = []
for i, a in enumerate(sys.argv[1:]):
    f = a.split(':'); p = os.path.abspath(f[0])
    print('__asm__(".section .rodata\\n.balign 32\\n_clip%d:\\n.incbin \\"%s\\"\\n_clipe%d:\\n.balign 32\\n.previous");' % (i, p, i))
    print('extern const uint8_t clip%d[], clipe%d[];' % (i, i))
    rows.append('{"%s",clip%d,clipe%d,%s,%s,%d}' % (os.path.basename(p).rsplit('.', 1)[0], i, i, f[1], f[2], 'crc' in f))
print('extern const clip clips[]; extern const int clip_count;\nconst clip clips[] = {%s};\nconst int clip_count = %d;' % (',\n'.join(rows), len(rows)))
