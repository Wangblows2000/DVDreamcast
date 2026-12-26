# DVDreamcast player. Needs KallistiOS (". /opt/toolchains/kos/environ.sh" first).
#   make            build/player.elf, build/player.bin
#   make install    copies player.bin to dvdreamcast/data/ (the binary the converter puts on every disc)
#   make test       build/player-test.elf/.bin with the disc-change test hook (tests/, never shipped)
#   make assets     regenerates assets/assets.c (Python with Pillow, DejaVu fonts)
B ?= build
SRC = $(filter-out $(OMIT),$(wildcard src/*.c src/*.S)) assets/assets.c
OBJ = $(patsubst %,$(B)/%.o,$(basename $(notdir $(SRC))))
CFLAGS = -Wall -Wextra -Wno-sign-compare -O2 -std=gnu17 -Iinclude $(DEF)
WRAP = -Wl,--wrap=yuv_begin,--wrap=yuv_mbs,--wrap=yuv_row_end,--wrap=yuv_end
VPATH = src assets
.PHONY: all install test assets clean
all: $(B)/player.elf $(B)/player.bin
$(B)/%.o: %.c $(wildcard src/*.h include/*.h)
	@mkdir -p $(B)
	kos-cc $(CFLAGS) $(if $(filter m1v,$*),-O3) -c $< -o $@
$(B)/%.o: %.S $(wildcard src/*.h include/*.h)
	@mkdir -p $(B)
	kos-cc $(CFLAGS) -c $< -o $@
$(B)/player.elf: $(OBJ)
	kos-cc $(WRAP) -o $@ $^
$(B)/player.bin: $(B)/player.elf
	kos-objcopy -R .stack -O binary $< $@
install: all
	cp $(B)/player.bin ../dvdreamcast/data/player.bin
test:
	$(MAKE) B=build/test DEF=-DDVDC_TEST_SWAP
assets:
	python3 assets/gen_assets.py
clean:
	rm -rf build
