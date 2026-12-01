NODE ?= node
HOST_ARCH := $(shell $(NODE) -p "process.arch === 'x64' ? 'amd64' : process.arch")
ARCH ?= $(HOST_ARCH)
PROMPT_LANG ?= en

include scripts/product-targets.mk

.PHONY: workbench data-engine agent-runtime gateway

workbench:
	$(NODE) apps/workbench/build.mjs --arch $(ARCH)

data-engine:
	$(NODE) apps/data-engine/build.mjs --arch $(ARCH) --prompt-lang $(PROMPT_LANG)

agent-runtime:
	$(NODE) apps/agent-runtime/build.mjs --arch $(ARCH)

gateway:
	$(NODE) apps/gateway/build.mjs --arch $(ARCH)
