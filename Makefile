TOOLS := cccp claude-mv prex
PYTHON ?= python3

.PHONY: test install uninstall

test:
	@set -e; for d in shared $(TOOLS); do \
		echo "== $$d"; (cd $$d && $(PYTHON) -m unittest discover -s tests); \
	done

install uninstall:
	@set -e; for d in $(TOOLS); do $(MAKE) -C $$d $@; done
