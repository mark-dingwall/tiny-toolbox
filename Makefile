BIN ?= $(HOME)/.local/bin

.PHONY: test install uninstall

test:
	/usr/bin/env python3 -m unittest discover -s tests -v

install:
	mkdir -p $(BIN)
	ln -sf "$(CURDIR)/prex" "$(BIN)/prex"
	@echo "Linked $(BIN)/prex -> $(CURDIR)/prex"

uninstall:
	rm -f "$(BIN)/prex"
