BIN ?= $(HOME)/.local/bin

.PHONY: test install uninstall

test:
	/usr/bin/env python3 -m unittest discover -s tests -v

install:
	mkdir -p $(BIN)
	ln -sf "$(CURDIR)/claude-mv" "$(BIN)/claude-mv"
	@echo "Linked $(BIN)/claude-mv -> $(CURDIR)/claude-mv"

uninstall:
	rm -f "$(BIN)/claude-mv"
