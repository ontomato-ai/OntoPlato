NODE ?= node
HOST_ARCH := $(shell $(NODE) -p "process.arch === 'x64' ? 'amd64' : process.arch")
ARCH ?= $(HOST_ARCH)
PROMPT_LANG ?= en

include scripts/product-targets.mk

.PHONY: praxis workbench data-engine agent-runtime gateway data-gov-api sync-engine data-gov-dag
build: praxis

praxis:
	$(NODE) apps/praxis/build.mjs --arch $(ARCH)

workbench:
	$(NODE) apps/workbench/build.mjs --arch $(ARCH)

data-engine:
	$(NODE) apps/data-engine/build.mjs --arch $(ARCH) --prompt-lang $(PROMPT_LANG)

agent-runtime:
	$(NODE) apps/agent-runtime/build.mjs --arch $(ARCH)

gateway:
	$(NODE) apps/gateway/build.mjs --arch $(ARCH)

data-gov-api:
	$(NODE) services/data-gov-api/build.mjs --arch $(ARCH)

sync-engine:
	$(NODE) services/sync-engine/build.mjs --arch $(ARCH)

data-gov-dag:
	$(NODE) services/sync-engine/build.mjs --arch $(ARCH) --image data-gov-dag
