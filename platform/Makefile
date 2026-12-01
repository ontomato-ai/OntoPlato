NODE ?= node
HOST_ARCH := $(shell $(NODE) -p "process.arch === 'x64' ? 'amd64' : process.arch")
ARCH ?= $(HOST_ARCH)
PROMPT_LANG ?= zh

include ../ontomato/scripts/product-targets.mk

.PHONY: praxis workbench data-engine agent-runtime gateway
build: praxis

praxis:
	$(NODE) packages/praxis/build.mjs --arch $(ARCH)

workbench:
	$(NODE) apps/workbench/build.mjs --arch $(ARCH)

data-engine:
	$(NODE) apps/data-engine/build.mjs --arch $(ARCH) --prompt-lang $(PROMPT_LANG)

agent-runtime:
	$(NODE) ../ontomato/apps/agent-runtime/build.mjs --arch $(ARCH)

gateway:
	$(NODE) ../ontomato/apps/gateway/build.mjs --arch $(ARCH)
