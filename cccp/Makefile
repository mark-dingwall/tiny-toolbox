BIN ?= $(HOME)/.local/bin

.PHONY: test install uninstall

test:
	/usr/bin/env python3 -m unittest discover -s tests -v

install:
	mkdir -p $(BIN)
	ln -sf "$(CURDIR)/cccp" "$(BIN)/cccp"
	@echo "Linked $(BIN)/cccp -> $(CURDIR)/cccp"

uninstall:
	rm -f "$(BIN)/cccp"
