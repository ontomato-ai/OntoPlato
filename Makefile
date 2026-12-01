# Thin forwarding Makefile at repository root; build targets live in platform/.
.DEFAULT_GOAL := build

.PHONY: build workbench data-engine agent-runtime gateway praxis
build workbench data-engine agent-runtime gateway praxis:
	$(MAKE) -C platform $@
