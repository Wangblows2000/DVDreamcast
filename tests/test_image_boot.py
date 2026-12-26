"""Boot both image types in headless Flycast with a KallistiOS program that reads files from /cd and prints CRCs.
Skipped without the toolchain and emulator. The real BIOS run needs DVDC_DC_BIOS (default ~/dc_bios.bin)."""
import os, random, shutil, subprocess, sys, zlib
from pathlib import Path
import pytest
from dvdreamcast import image

ROOT = Path(__file__).resolve().parent.parent
ENV = Path("/opt/toolchains/kos/environ.sh")
FE = Path(os.path.expanduser("~/.cache/dvdreamcast/flycast-headless"))
BIOS = Path(os.environ.get("DVDC_DC_BIOS", os.path.expanduser("~/dc_bios.bin")))
pytestmark = pytest.mark.skipif(os.name != "posix" or not ENV.exists() or not FE.exists(),
                                reason="needs the Dreamcast toolchain and the headless emulator")

PROGRAM = r"""
#include <kos.h>
#include <stdio.h>
static void one(const char *path) {
    static unsigned char buf[32768] __attribute__((aligned(32)));
    unsigned crc = 0xffffffffu, total = 0; int n, i, k;
    file_t f = fs_open(path, O_RDONLY);
    if(f < 0) { printf("MISSING %s\n", path); return; }
    while((n = fs_read(f, buf, sizeof(buf))) > 0) {
        for(i = 0; i < n; i++)
            for(crc ^= buf[i], k = 0; k < 8; k++) crc = (crc >> 1) ^ (0xedb88320u & -(crc & 1));
        total += n;
    }
    fs_close(f);
    printf("CRC %s %u %08x\n", path, total, crc ^ 0xffffffffu);
}
int main(void) {
    one("/cd/T001_01.DCV"); one("/cd/PROJECT.DCM");
    printf("IMGTEST done\n");
    fflush(stdout);
    for(;;) thd_sleep(100);
}
"""
DATA = {"T001_01.DCV": random.Random(1).randbytes(3000001), "PROJECT.DCM": random.Random(2).randbytes(5000)}


@pytest.fixture(scope="module")
def images(tmp_path_factory):
    d = tmp_path_factory.mktemp("boot")
    (d / "crc.c").write_text(PROGRAM)
    subprocess.run(["bash", "-c", f"export SATURNCAST_HOME=/opt; . {ENV}; kos-cc crc.c -o crc.elf && "
                    "sh-elf-objcopy -R .stack -O binary crc.elf crc.bin"], cwd=d, check=True)
    files = [("1ST_READ.BIN", d / "crc.bin"), *DATA.items()]
    yield {"gdi": image.make_gdi(files, d, "t", "Image test"), "cdi": image.make_cdi(files, d / "t.cdi", "Image test")}
    shutil.rmtree(d, ignore_errors=True)


@pytest.mark.parametrize("bios", ["hle", "real"])
@pytest.mark.parametrize("kind", ["gdi", "cdi"])
def test_boots(images, tmp_path, kind, bios):
    sys.path.insert(0, str(ROOT / "tools"))
    import emu
    opts, system = [], None
    if bios == "real":
        if not BIOS.exists():
            pytest.skip("no Dreamcast BIOS")
        system = str(tmp_path / "system")
        os.makedirs(system + "/dc")
        shutil.copy(BIOS, system + "/dc/dc_boot.bin")
        opts = ["reicast_hle_bios=disabled"]
    out = str(tmp_path / "run")
    emu.run(str(images[kind]), out, ["S 3000 s IMGTEST done", "X"], fields=4000, wall=90, system=system, opts=opts)
    serial = Path(out, "serial.txt").read_text(errors="replace")
    for name, data in DATA.items():
        assert f"CRC /cd/{name} {len(data)} {zlib.crc32(data):08x}" in serial, serial[-2000:]
