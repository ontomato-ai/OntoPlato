# Thin forwarding Makefile at repository root; build targets live in platform/.
.DEFAULT_GOAL := build

.PHONY: build workbench data-engine agent-runtime gateway praxis identity-plugin-ldap
build workbench data-engine agent-runtime gateway praxis identity-plugin-ldap:
	$(MAKE) -C platform $@
