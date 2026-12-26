import pytest
from dvdreamcast import image, model
from dvdreamcast.image import ipbin


@pytest.mark.parametrize("path, want", [
    ("/home/x/nanacast.iso", "nanacast DVDreamcast"), ("E:\\Documents\\Bonus Disc.ISO", "Bonus Disc DVDreamcast"),
    ("/x/Mr. Film v1.5.iso", "Mr. Film v1.5 DVDreamcast"), ("/x/My Film/VIDEO_TS", "My Film DVDreamcast"), ("/x/My.Film", "My.Film DVDreamcast")])
def test_disc_title(path, want):
    p = model.Project(name="VOLUME", source=model.Source(path=path))
    assert p.disc_title() == want


def test_title_in_boot_sector():
    assert ipbin.make_ip("nanacast DVDreamcast", True)[0x80:0x100].rstrip() == b"nanacast DVDreamcast"
